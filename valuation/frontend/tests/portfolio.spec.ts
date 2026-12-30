import { test, expect } from '@playwright/test';

test('首次解锁后刷新恢复组合，锁定撤销会话，缺价版本不泄露历史金额', async ({page}) => {
  const secret = 'browser-test-only';
  const catalog = {accounts: [{id:'a',alias:'账户一'}], portfolios:[{id:'p',name:'私有样本'}],today:'2026-12-29'};
  const account = {id:'a',alias:'账户一',date:'2026-12-28',revision:1};
  const history = [1,2].map(version => ({version,pricing_date:'2026-12-'+(27+version),
    mode:version===1?'confirmed':'estimate',total:version===1?'31005.85':null}));
  const requests:string[]=[];
  let unlocked=false;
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
    if(path==='/p') return route.fulfill({json:{accounts:[{...account,snapshot:{as_of:account.date,revision:1}}],history}});
    const version=Number(path.split('/').pop());
    const missing=version===2;
    const row={key:'HKEX:00941',name:'持仓样本',amount:missing?null:'31005.85',weight:missing?null:'100.00',
      codes:['HKEX:00941'],issue:missing?'开市缺价':null};
    const mainland={...row,key:'SHSE:600941',codes:['SHSE:600941'],amount:'10000.00',weight:'32.25'};
    const securities=missing?[row]:[mainland,{...row,amount:'21005.85',weight:'67.75'}];
    const issuers=missing?[row]:[{...row,codes:[row.key,mainland.key]}];
    return route.fulfill({json:{...history[version-1],accounts:[account],known:null,lines:[],issuers,
      securities,cash:[],markets:[],issues:missing?1:0,missing:[],fx:{},events:[],research:{},limits:[],benchmarks:[]}});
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
  await expect(page.getByText('开市缺价')).toBeVisible();
  await expect(page.locator('.pf')).not.toContainText('31,005.85');
  const pricing=page.getByRole('button',{name:'计价',exact:true});
  await expect(page.getByLabel('业务日期')).toBeHidden();
  await pricing.click();
  await expect(page.getByLabel('业务日期')).toBeVisible();
  await pricing.click();
  await page.getByLabel('已保存版本').selectOption('1');
  await expect(page.locator('.pf-summary')).toContainText('31,005.85');
  await expect(page.getByText(/当前展示已保存的历史结果/)).toBeVisible();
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
  for(const width of [1366, 920, 390, 320]){
    await page.setViewportSize({width,height:850});
    await expect(row.first()).toBeVisible();
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  }
  expect(await page.locator('main').evaluate(el=>el.scrollWidth<=el.clientWidth)).toBeTruthy();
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

test('无计价版本也能预览和确认流水，收益按指定日期单独请求', async ({page})=>{
  const account={id:'a',alias:'现金账',start_date:'2026-12-01',snapshot:null}
  const balances={a:{opening:account.start_date,cash:{CNY:'100.00'},positions:[],results:{}}}
  const entries:Record<string,unknown>[]=[]
  const day='2026-12-28'
  let body:Record<string,unknown>={}
  await page.route('**/api/admin/whoami',route=>route.fulfill({json:{admin:false}}))
  await page.route('**/api/knowledge/index',route=>route.fulfill({json:{status:'ready',release_id:'test',schema_version:1,terms:[]}}))
  await page.route('**/api/portfolios**',async route=>{
    const req=route.request()
    const path=new URL(req.url()).pathname.slice('/api/portfolios'.length)
    if(!path) return route.fulfill({json:{accounts:[account],portfolios:[{id:'main',name:'组合'}],today:day}})
    if(path==='/main')return route.fulfill({json:{accounts:[account],history:[],ledger:{balances,entries}}})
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
    if(path==='/main/performance'){
      expect(req.postDataJSON()).toEqual({start:account.start_date,day})
      return route.fulfill({json:{points:[account.start_date,day].map(d=>({day:d,issues:[],total:'600',twr:'0',sh000300:null,hkHSI:null,nav:'1'})),
        net:'500',profit:'0',xirr:'0',twr:'0'}})
    }
    throw Error('unexpected private path '+path)
  })
  await page.goto('/portfolio')
  const click=async (name:string)=>page.getByRole('button',{name,exact:true}).click()
  await click('交易流水')
  await page.getByRole('combobox',{name:'业务类型'}).selectOption('deposit')
  await page.getByLabel('金额',{exact:true}).fill('500')
  await click('预览入账')
  await expect(page.getByRole('button',{name:'确认入账'})).toBeVisible()
  expect(entries).toHaveLength(0)
  await click('确认入账')
  await expect(page.locator('.pf-book')).toContainText('600.00')
  await click('收益分析')
  await click('计算至 '+day)
  await expect(page.locator('.pf-metrics')).toContainText('0.00%')
  await click('单位净值')
  await expect(page.getByText('净值 1.0000')).toBeVisible()
  await page.setViewportSize({width:320,height:750})
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
})
