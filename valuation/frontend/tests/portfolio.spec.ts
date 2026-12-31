import { test, expect } from '@playwright/test';

test('首次解锁后刷新恢复组合，锁定撤销会话，切换日期不串用旧金额', async ({page}) => {
  const secret = 'browser-test-only';
  const catalog = {portfolios:[{id:'p',name:'私有样本'}],today:'2026-12-29'};
  const account = {id:'a',alias:'账户一',region:'hongkong',source:'confirmed',date:'2026-12-28',revision:1};
  const requests:string[]=[];
  let unlocked=false;
  let waitForView = Promise.resolve();
  const context=page.context();
  await context.route('**/api/admin/whoami', route => route.fulfill({json:{admin:false}}));
  await context.route('**/api/knowledge/index', route => route.fulfill({json:{status:'ready',release_id:'test',schema_version:1,terms:[]}}));
  await context.route('**/api/portfolios**',async route=>{
    const request = route.request();
    const path = new URL(request.url()).pathname.slice('/api/portfolios'.length);
    requests.push(path);
    expect(request.url()).not.toContain(secret);
    if(path==='/session'){
      expect(request.method()).toBe('POST');
      expect(request.headers().authorization).toBe('Bearer '+secret);
      unlocked=true;
      return route.fulfill({json:{ok:true}});
    }
    expect(request.headers().authorization).toBeUndefined();
    if(!unlocked) return route.fulfill({status:401,json:{detail:'请验证密钥'}});
    if(path==='/logout'){
      expect(request.method()).toBe('POST');
      unlocked=false;
      return route.fulfill({json:{ok:true}});
    }
    if(!path) return route.fulfill({json:catalog});
    const day=new URL(request.url()).searchParams.get('day')
    if(path==='/p')return route.fulfill({json:{accounts:[account],ledger:{balances:{a:{opening:day,positions:[{symbol:'00941.HK',shares:310}]}},entries:[]}}})
    if(path==='/p/risk'){
      const rows=Array.from({length:6},(_,i)=>({name:'样本风险'+i,key:'test'+i,weight:100/6,risk:100/6,stress:100/6,vol:13}))
      const matrix=rows.map((_,i)=>rows.map((_,j)=>i===j?1:0))
      return route.fulfill({json:{count:60,window:60,rows,effective:6,pairs:[],full:matrix,calm:matrix,stress:matrix,pressure:12}})
    }
    if(path==='/p/fundamentals')return route.fulfill({json:{summary:{pb:{value:1.23,coverage:32.25}},rows:[{code:'00700.HK',name:'腾讯控股',period:'2026-09-30',date:'2026-12-24',price:123.45,currency:'CNY',balance_period:'2026-06-30',cashflow_period:'2026-06-30',earnings:123,pe:18,capex_period:'2026-06-30',fixed_only:true,roic_gap:'税前利润非正'},{code:'00001.HK',name:'跨年样本',period:'2025-12-31'} ]}})
    if(path==='/p/decisions'){
      expect(request.postDataJSON()).toMatchObject({action:'设置目标',target_bp:2000,reason:'复盘验证'})
      return route.fulfill({json:{id:1}})
    }
    expect(path).toBe('/p/view')
    await waitForView
    expect(request.method()).toBe('GET')
    const missing=day==='2026-12-29'
    const row={key:'00941.HK',name:'持仓样本',amount:missing?null:'31005.85',weight:missing?null:'100.00',
      codes:['00941.HK'],issue:missing?'开市缺价':null};
    const mainland={...row,key:'600941.SH',codes:['600941.SH'],amount:'10000.00',weight:'32.25'};
    const securities=missing?[row]:[mainland,{...row,amount:'21005.85',weight:'67.75'}];
    const issuers=missing?[row]:[{...row,codes:[row.key,mainland.key]}];
    return route.fulfill({json:{pricing_date:day,total:missing?null:'31005.85',accounts:[{...account,source:missing?'carried':'confirmed'}],known:null,lines:missing?[]:[{account_id:'a',ticker:row.key,issuer:row.key,symbol:'00941.HK',
      price_status:'last_available',price_date:'2026-12-24',close:'79.20',currency:'HKD',quantity:'310'},
      {account_id:'a',ticker:mainland.key,issuer:row.key,symbol:'600941.SH',price_status:'same_day',price_date:day,close:'100',currency:'CNY',quantity:'100',change:'1.25'}],issuers,
      securities,cash:[],markets:missing?[]:[{...mainland,key:'CN_A'},{...securities[1],key:'XHKG'}],issues:missing?1:0,missing:[],fx:{},events:[],benchmarks:[],
      research:missing?{}:{[mainland.key]:{grade:'C',reason:'计算版本变化',report_id:'sample'}},
      limits:missing?[]:[{id:1,subject:mainland.key,name:mainland.name,over:true,max_bp:3000,points:'2.25'}]}});
  });
  await page.setViewportSize({width:390,height:850});
  await page.goto('/portfolio');
  await expect(page.getByRole('button',{name:'解锁组合'})).toBeVisible();
  expect(requests.every(path=>path==='')).toBeTruthy();
  await expect(page.getByRole('alert')).toHaveCount(0);
  await page.getByLabel('组合访问密钥').fill(secret);
  await page.getByRole('button',{name:'解锁组合'}).click();
  await expect(page.getByText('已定价部分 · CNY')).toBeVisible();
  await page.reload();
  await expect(page.getByText('已定价部分 · CNY')).toBeVisible();
  expect(requests.filter(path=>path==='/session')).toHaveLength(1);
  expect(requests).not.toContain('/p');
  await expect(page.getByText('开市缺价')).toBeVisible();
  await expect(page.locator('.pf-donut')).toHaveCount(0)
  await expect(page.locator('.pf')).not.toContainText('31,005.85');
  await expect(page.getByLabel('业务日期')).toBeVisible()
  await expect(page.getByLabel('已保存版本')).toHaveCount(0)
  await expect(page.getByText('计价并保存')).toHaveCount(0)
  await page.getByRole('button',{name:'前一天'}).click()
  await expect(page.getByLabel('业务日期')).toHaveValue('2026-12-28')
  await expect(page.locator('.pf-summary')).toContainText('31,005.85')
  await expect(page.getByText(/1 只证券沿用最近有效收盘价/)).toContainText('2026-12-24')
  await expect(page.locator('.pf-summary')).toContainText('估算总资产')
  await expect(page.getByRole('heading',{name:/账户持仓/})).toHaveCount(0)
  await expect(page.locator('.pf-donut')).toContainText('香港67.75%')
  await expect(page.locator('.pf-donut')).toHaveCSS('background-image',/conic-gradient/)
  await expect(page.locator('.pf-rail .pf-stat')).toHaveCount(2)
  await expect(page.locator('.pf-table summary')).toHaveCount(2)
  await expect(page.locator('.pf-signals button')).toHaveText(['持仓样本 高于观察线 2.25 个百分点'])
  const openTab=async(name:string)=>page.getByRole('button',{name,exact:true}).click()
  await openTab('风险')
  await openTab('计算风险')
  await expect(page.locator('.pf-matrix')).toContainText('样本风险')
  const nextGroup=page.getByRole('button',{name:'下一组',exact:true})
  await expect(nextGroup).toBeEnabled()
  for(let i=0;i<6 && await nextGroup.isEnabled();i++) await nextGroup.click()
  await expect(page.locator('.pf-matrix thead th').last()).toHaveText('6')
  expect(await page.locator('.pf-matrix').evaluate(n=>n.scrollWidth<=n.clientWidth)).toBe(true)
  await openTab('压力期')
  await openTab('基本面')
  await expect(page).toHaveURL(/portfolio\/fundamentals$/)
  await expect(page.locator('.pf-facts')).toContainText('1.23×')
  const cells=page.locator('.pf-scroll tbody tr').first().locator('td')
  expect(await cells.nth(2).innerText()).toBe('123.45')
  expect(await cells.nth(3).innerText()).toMatch(/^09-30\s*\*$/)
  await expect(page.locator('.pf-scroll tbody tr').last().locator('td').nth(3)).toHaveText('2025-12-31')
  await page.getByLabel('显示明细').check()
  await expect(page.locator('.pf-scroll')).toContainText('富途 · CNY')
  await expect(page.locator('.pf-scroll')).toContainText('仅固定资产 2026-06-30')
  await expect(page.locator('.pf-scroll')).toContainText('税前利润非正')
  await expect(page.locator('.pf-scroll')).toContainText('权益 2026-06-30')
  await expect(page.locator('a[href*=".HK"]')).toHaveCount(0)
  for (const width of [1440,960,768,390,320]) {
    await page.setViewportSize({width,height:850})
    for(const selector of ['.pf-scroll','.pf-business','main']) {
      expect(await page.locator(selector).first().evaluate(n=>n.scrollWidth<=n.clientWidth), selector+width).toBe(true)
    }
  }
  await expect(cells.nth(3)).toHaveAttribute('data-label','报告期')
  await openTab('经营变化')
  await expect(page.locator('.pf-scroll')).toContainText('现金流 2026-06-30')
  await openTab('目标')
  await page.getByLabel('目标仓位 (%)').fill('20')
  await page.getByLabel('决策理由').fill('复盘验证')
  await openTab('保存决策')
  await page.getByRole('button',{name:'研究',exact:true}).click()
  await expect(page.locator('.pf-review').first()).toContainText('计算版本变化')
  await page.getByRole('button',{name:'概览',exact:true}).click()
  await page.getByRole('button',{name:'发行人',exact:true}).click()
  const row=page.locator('.pf-table summary');
  await expect(row).toBeVisible();
  await expect(row).toContainText('31,005.85');
  await page.getByLabel('筛选持仓').fill('没有的证券');
  await expect(page.getByText(/未找到匹配项/)).toBeVisible();
  await page.getByLabel('筛选持仓').fill('00941');
  await expect(row).toContainText('31,005.85');
  await page.getByRole('button',{name:'证券',exact:true}).click();
  await expect(row).toHaveCount(1);
  await expect(row).toContainText('21,005.85');
  await page.getByLabel('筛选持仓').fill('0941');
  await expect(row).toHaveCount(2);
  await page.getByLabel('筛选持仓').clear();
  await page.getByRole('button',{name:'账户',exact:true}).click();
  await expect(row).toContainText('账户一');
  await page.getByRole('button',{name:'证券',exact:true}).click();
  const tabs=page.getByRole('navigation',{name:'组合业务'}).getByRole('button')
  await expect(tabs).toHaveText('概览 持仓 收益 风险 事件 基本面 研究 模拟 目标 交易 管理'.split(' '))
  for(const width of [1366, 960, 920, 768, 390, 320]){
    await page.setViewportSize({width,height:850});
    if(width===960||width===920||width===768)
      expect(await tabs.evaluateAll(items=>new Set(items.map(item=>item.getBoundingClientRect().top)).size)).toBe(1)
    await expect(row.first()).toBeVisible();
    await expect(page.locator('.pf-caption .pf-move')).toHaveText('日涨幅')
    await expect(row.locator('.pf-move')).toHaveText(['+1.25%','—'])
    if(width>820)await expect(row.first().locator('.pf-extra').first()).toHaveText('100')
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  }
  expect(await page.locator('main').evaluate(el=>el.scrollWidth<=el.clientWidth)).toBeTruthy();
  await page.getByLabel('持仓排序').selectOption('amount')
  await expect(row.first()).toContainText('00941.HK')
  let releaseView!: () => void
  waitForView = new Promise<void>(resolve => {releaseView=resolve})
  await row.first().locator('.pf-ticker').click()
  await expect(page).toHaveURL(/holdings\/00941.HK$/)
  await expect(page.locator('.pf-archive')).toContainText('账户与交易')
  await page.goBack()
  await expect(page).toHaveURL(/\/portfolio$/)
  releaseView()
  await expect(page.locator('.pf-table')).toBeVisible()
  await page.getByRole('button',{name:'今天'}).click()
  await expect(page.getByLabel('业务日期')).toHaveValue('2026-12-29')
  await expect(page.locator('.pf-summary')).toContainText('已定价部分')
  await expect(page.locator('.pf-donut')).toHaveCount(0)
  await expect(page.locator('.pf')).not.toContainText('31,005.85')
  await expect(page.getByRole('button',{name:'后一天'})).toBeDisabled()
  await expect(page.locator('.pf')).toContainText('账户一（2026-12-28）')
  const other=await context.newPage();
  await other.goto('/portfolio');
  await expect(other.getByText('已定价部分 · CNY')).toBeVisible();
  await page.getByRole('button',{name:'锁定',exact:true}).click();
  await expect(other.getByLabel('组合访问密钥')).toBeVisible();
  await expect(page.getByRole('button',{name:'解锁组合'})).toBeEnabled();
  expect(unlocked).toBeFalsy();
  await page.reload();
  await expect(page.getByLabel('组合访问密钥')).toBeVisible();
  await expect(page.locator('.pf')).not.toContainText('私有样本');
  expect(await page.evaluate(()=>JSON.stringify([localStorage,sessionStorage]))).not.toContain(secret);
});

test('交易入账后持仓自动反映账面余额，收益按指定日期单独请求', async ({page})=>{
  const account={id:'a',alias:'现金账',region:'mainland',start_date:'2026-12-01',snapshot:null}
  const balances={a:{opening:account.start_date,cash:{CNY:'100.00'},positions:[],results:{}}}
  const entries:Record<string,unknown>[]=[]
  const day='2026-12-28'
  let body:Record<string,unknown>={}
  await page.route('**/api/admin/whoami',route=>route.fulfill({json:{admin:false}}))
  await page.route('**/api/knowledge/index',route=>route.fulfill({json:{status:'ready',release_id:'test',schema_version:1,terms:[]}}))
  await page.route('**/api/portfolios**',async route=>{
    const req=route.request()
    const path=new URL(req.url()).pathname.slice('/api/portfolios'.length)
    if(!path) return route.fulfill({json:{portfolios:[{id:'main',name:'组合'}],today:day}})
    if(path==='/main')return route.fulfill({json:{accounts:[account],ledger:{balances,entries}}})
    if(path==='/main/view')return route.fulfill({json:{pricing_date:day,total:balances.a.cash.CNY,accounts:[{...account,source:'ledger'}],
      lines:[],issuers:[],securities:[],cash:[],markets:[],issues:0,missing:[],fx:{},events:[],research:{},limits:[],benchmarks:[]}})
    if(path==='/main/entries'){
      const data=req.postDataJSON()
      expect(data.entries[0]).toMatchObject({kind:'deposit',day,account_id:'a',currency:'CNY',amount:'500'})
      expect(data.entries[0].external_id).toBeTruthy()
      if(!data.digest){
        body=data
        return route.fulfill({json:{digest:'verified',entries:[],changes:[]}})
      }
      expect(data).toEqual({...body,digest:'verified'})
      balances.a.cash.CNY='600.00'
      entries.push({...data.entries[0],id:1,cash_delta:'500',source:'manual'})
      return route.fulfill({json:{saved:1}})
    }
    if(path==='/simulate'){
      const {mixes}=req.postDataJSON()
      expect(mixes[1].weights).toEqual({'00700.HK':5000})
      return route.fulfill({json:mixes.map((x:{name:string})=>({...x,twr:'5',components:[],points:[{day,nav:1.05}]}))})
    }
    if(path==='/main/performance'){
      const request=req.postDataJSON()
      const policy={mode:'band',band_bp:300,fee_bp:5,lots:{}}
      expect(request).toEqual({start:account.start_date,day,...request.policy?{policy}:{}})
      const target=request.policy?{gap:'区间内没有当时已登记的证券目标'}:null
      return route.fulfill({json:{target,hold:{total:'600',twr:'0',net:'500',profit:'0',drawdown:0,points:[{nav:'1'},{nav:'1'}]},archive:[],actions:[],intervals:{episodes:[],windows:[]},difference:[],points:[account.start_date,day].map(d=>({day:d,issues:[],total:'600',twr:'0',sh000300:null,hkHSI:null,nav:'1'})),
        attribution:{rows:[{ticker:'现金',name:'现金',kind:'汇兑',amount:0,points:0}],curve:[{day,汇兑:0}]},
        stats:{stages:[],sessions:2,monthly:{'2026-12':0},duration:0},net:'500',profit:'0',xirr:'0',twr:'0'}})
    }
    throw Error('unexpected private path '+path)
  })
  await page.goto('/portfolio')
  const click=async (name:string)=>page.getByRole('button',{name,exact:true}).click()
  await expect(page.locator('.pf-summary')).toContainText('100.00')
  await click('交易')
  await page.getByRole('combobox',{name:'业务类型'}).selectOption('deposit')
  await page.getByLabel('金额',{exact:true}).fill('500')
  await click('预览入账')
  await expect(page.getByRole('button',{name:'确认入账'})).toBeVisible()
  expect(entries).toHaveLength(0)
  await click('确认入账')
  await expect(page.locator('.pf-book')).toContainText('600.00')
  await click('查看持仓')
  await expect(page.locator('.pf-summary')).toContainText('600.00')
  await click('收益')
  await expect(page.locator('.pf-metrics').first()).toContainText('0.00%')
  await expect(page.locator('.pf-comparison')).toContainText('600.00')
  await page.setViewportSize({width:320,height:750})
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await page.getByText('目标模拟',{exact:true}).click()
  await page.getByLabel('再平衡',{exact:true}).selectOption('band')
  await page.getByLabel('单边综合费率').fill('5')
  await page.getByLabel('偏离 (百分点)').fill('3')
  await click('计算至 '+day)
  await expect(page.getByText(/目标模拟中断/)).toBeVisible()
  await expect(page.locator('.pf-comparison')).toContainText('600.00')
  await click('回撤与滚动')
  await expect(page.getByText(/不足 21 个完整交易日/)).toBeVisible()
  await click('持仓档案')
  await expect(page.getByText('股息与派付 · 全组合')).toBeVisible()
  await click('收益归因')
  await expect(page.getByText('盈亏构成 · 元')).toBeVisible()
  await click('单位净值')
  await expect(page.getByText('净值 1.0000')).toBeVisible()
  await page.setViewportSize({width:320,height:750})
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await click('事件')
  await expect(page.getByText('应收核对 · 除息前持股')).toBeVisible()
  await click('模拟')
  await expect(page).toHaveURL(/\/portfolio\/simulator$/)
  await page.reload()
  await page.getByLabel('期初收盘日').fill(account.start_date)
  await page.getByLabel('证券 1',{exact:true}).fill('00700.HK')
  await page.getByLabel('方案甲名称').fill('低波动')
  await expect(page.getByLabel('低波动 权重 1').locator('..')).toHaveAttribute('data-label','低波动')
  await page.getByLabel('方案甲名称').fill('方案甲')
  await page.getByLabel('方案甲 权重 1').fill('100')
  await page.getByLabel('方案乙 权重 1').fill('50')
  await click('对比至 '+day)
  await expect(page.getByText('5.00%',{exact:true})).toHaveCount(2)
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
})

test('旧账户确认地区并改名，按每股成本提交，渠道由服务端认定',async({page})=>{
  const day='2026-12-28'
  const account={id:'a',alias:'原名称',region:null as string|null,start_date:day,snapshot:null}
  await page.route('**/api/admin/whoami',r=>r.fulfill({json:{admin:false}}))
  await page.route('**/api/knowledge/index',r=>r.fulfill({json:{status:'ready',release_id:'test',schema_version:1,terms:[]}}))
  await page.route('**/api/portfolios**',r=>{
    const req=r.request()
    const path=new URL(req.url()).pathname.slice('/api/portfolios'.length)
    if(!path)return r.fulfill({json:{today:day,portfolios:[{id:'p',name:'组合'}]}})
    if(path==='/p')return r.fulfill({json:{accounts:[account],ledger:{balances:{},entries:[]}}})
    if(path==='/p/view')return r.fulfill({status:503,json:{detail:'行情暂不可用'}})
    if(path==='/p/accounts/a'){
      const edit=req.postDataJSON()
      expect(edit).toEqual({alias:'长期',region:'mainland',previous_alias:'原名称',previous_region:null})
      account.alias=edit.alias
      account.region=edit.region
      return r.fulfill({json:{id:'a'}})
    }
    if(path==='/p/snapshots'){
      const [balance]=req.postDataJSON().accounts
      const cost={unit_amount:'78.125',currency:'HKD'}
      expect(balance.positions).toEqual([{symbol:'00941.HK',shares:'3',cost}])
      expect(balance).toEqual({id:'a',previous_id:null,cash:{},positions:[{symbol:'00941.HK',shares:'3',cost}]})
      return r.fulfill({json:{saved:1,warnings:[]}})
    }
    throw Error('unexpected private path '+path)
  })
  await page.goto('/portfolio')
  const click=(name:string)=>page.getByRole('button',{name,exact:true}).click()
  await expect(page.getByRole('alert')).toContainText('行情暂不可用')
  await click('管理账户')
  await click('修改账户')
  await page.getByLabel('账户名称').fill('长期')
  await page.getByLabel('开户地区').selectOption('mainland')
  await click('保存账户')
  await expect(page.locator('.pf-accounts')).toContainText('长期')
  await click('添加持仓')
  await page.getByLabel('证券代码 1').fill('00941')
  await page.getByLabel('总股数 1').fill('3')
  await expect(page.locator('.pf-route')).toContainText('港股通')
  await click('记录成本')
  await expect(page.getByLabel(/成本来源|包含费用|口径/)).toHaveCount(0)
  await page.getByLabel('券商摊薄单价（每股）').fill('78.125')
  await click('保存持仓')
  await expect(page.getByText('持仓与现金已保存。')).toBeVisible()
  await page.setViewportSize({width:360,height:760})
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(360)
})

test('基金按份录入，错误定位到字段，修正后保留其他行并提示行情缺口',async({page})=>{
  let calls=0
  const day='2026-12-30'
  await page.route('**/api/admin/whoami',r=>r.fulfill({json:{admin:false}}))
  await page.route('**/api/knowledge/index',r=>r.fulfill({json:{status:'ready',release_id:'test',schema_version:1,terms:[]}}))
  await page.route('**/api/portfolios**',async r=>{
    const path=new URL(r.request().url()).pathname.slice('/api/portfolios'.length)
    if(!path)return r.fulfill({json:{today:day,portfolios:[{id:'p',name:'基金'}]}})
    if(path==='/p/view')return r.fulfill({status:422,json:{detail:'没有有效账户'}})
    if(path==='/p')return r.fulfill({json:{accounts:[{id:'a',alias:'普通',region:'mainland',start_date:day,snapshot:null}],ledger:{balances:{},entries:[]}}})
    expect(path).toBe('/p/snapshots')
    const [a]=r.request().postDataJSON().accounts
    expect(a.positions.map((x:{symbol:string})=>x.symbol)).toEqual(['161130.SZ','511880.SH'])
    expect(a.positions[0].shares).toBe('1000')
    expect(a.positions[0].cost.unit_amount).toBe('-4.51')
    calls++
    return r.fulfill({json:{saved:1,warnings:['511880.SH · 开市缺价。']}})
  })
  await page.setViewportSize({width:360,height:800})
  await page.goto('/portfolio')
  const click=(name:string)=>page.getByRole('button',{name,exact:true}).click()
  await click('管理账户')
  await click('添加持仓')
  const code=page.getByLabel('证券代码 1')
  await code.fill('123')
  await click('保存持仓')
  await expect(code).toBeFocused()
  await expect(code).toHaveAccessibleDescription(/沪深股票或基金/)
  await code.fill('161130')
  await page.getByLabel('总份数 1').fill('0')
  await click('记录成本')
  await page.getByLabel('券商摊薄单价（每份）').fill('-1.2.3')
  await click('添加持仓')
  await page.getByLabel('证券代码 2').fill('161130.SZ')
  await page.getByLabel('总份数 2').fill('200')
  await expect(page.getByRole('checkbox')).toHaveCount(0)
  await click('保存持仓')
  await expect(page.getByLabel('总份数 1')).toBeFocused()
  await expect(page.getByText(/与第 1 行重复/)).toBeVisible()
  await expect(page.getByText(/填写券商单价/)).toBeVisible()
  expect(calls).toBe(0)
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(360)
  await page.getByLabel('总份数 1').fill('1000')
  await page.getByLabel('券商摊薄单价（每份）').fill('-4.51')
  await page.getByLabel('证券代码 2').fill('511880')
  await page.getByLabel('CNY 现金').fill('0')
  await click('保存持仓')
  await expect(page.getByText(/持仓与现金已保存。.*开市缺价/)).toBeVisible()
  expect(calls).toBe(1)
})
