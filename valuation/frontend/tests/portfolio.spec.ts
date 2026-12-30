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
    return route.fulfill({json:{...history[version-1],accounts:[account],known:null,lines:[],issuers:[row],
      securities:[row],cash:[],markets:[],issues:missing?1:0,missing:[],fx:{},events:[],research:{},limits:[],benchmarks:[]}});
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
  await page.getByLabel('已保存版本').selectOption('1');
  await expect(page.locator('.pf-summary')).toContainText('31,005.85');
  await expect(page.getByText(/当前展示已保存的历史结果/)).toBeVisible();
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
