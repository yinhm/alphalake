import {test, expect} from '@playwright/test';

test('自选跨市场批量加入、分组、备注及移除不访问持仓', async ({page})=>{
  let locked=true;
  const groups:{id:number;name:string}[]=[];
  const items:{ticker:string;groups:number[];note:string;added_at:string}[]=[];
  const calls:string[]=[];
  await page.route('http://127.0.0.1:4173/api/**', async route=>{
    const req=route.request(), path=new URL(req.url()).pathname;
    calls.push(path);
    const data=req.method()==='POST'?req.postDataJSON():{};
    if(path==='/api/watchlist/session') locked=false;
    if(path==='/api/watchlist' && locked)return route.fulfill({status:401,json:{}});
    if(path==='/api/watchlist')return route.fulfill({json:{items,groups}});
    if(path==='/api/watchlist/groups')groups.push({id:1,name:data.name});
    if(path==='/api/watchlist/add')for(const ticker of data.tickers)
      items.push({ticker,groups:[data.group],note:'',added_at:'2026-12-31'});
    if(path==='/api/watchlist/facts')return route.fulfill({json:{warnings:[],rows:{
      '00700.HK':{name:'腾讯控股',currency:'HKD',price:410},'300866.SZ':{name:'安克创新',stock:true,revenue:0.1},
    }}});
    if(path==='/api/watchlist/note')items[0].note=data.note;
    if(path==='/api/watchlist/remove')items[0].groups=[];
    return route.fulfill({json:{ok:true}});
  });
  await page.goto('/screen?watch');
  await page.getByLabel('访问密钥').fill('test');
  await page.getByRole('button',{name:'解锁自选'}).click();
  page.once('dialog',d=>d.accept('观察'));
  await page.getByText('新建分组').click();
  await page.getByLabel('自选分组').selectOption({label:'观察'});
  await page.getByLabel('证券代码').fill('00700.hk，300866.SZ 511880.SH');
  await page.getByText('加入本组').click();
  await expect(page.getByText('腾讯控股')).toBeVisible();
  await expect(page.getByText('511880.SH')).toBeVisible();
  await page.getByLabel('展开 00700.HK').click();
  await page.getByLabel('备注',{exact:true}).fill('观察现金流');
  await page.getByText('保存备注').click();
  await expect(page.getByText('观察现金流')).toBeVisible();
  for(const width of [960,375,320]){
    await page.setViewportSize({width,height:780});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  }
  await page.getByText('移出组').first().click();
  await expect(page.getByText('腾讯控股')).toHaveCount(0);
  await page.getByLabel('自选分组').selectOption('0');
  await page.getByLabel('搜索自选').fill('现金流');
  await expect(page.getByLabel('展开 00700.HK')).toBeVisible();
  expect(calls.some(p=>p.startsWith('/api/portfolios'))).toBe(false);
});
