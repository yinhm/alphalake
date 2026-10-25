// 仅显式真实网页性能验收使用；按文档在独立1GiB服务中运行。
import {chromium} from 'playwright';
import fs from 'node:fs/promises';
import {performance} from 'node:perf_hooks';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
const workspace=process.env.ALPHALAKE_WORKSPACE ?? fileURLToPath(new URL('../../../workspace/', import.meta.url));
const root=path.join(workspace,'derived','stock');
const base=(process.env.ALPHALAKE_WEB_URL ?? 'http://127.0.0.1:8080').replace(/\/$/, '');
const ticker=process.env.ALPHALAKE_STOCK_TICKER ?? 'SZSE:300866';
await fs.mkdir(root,{recursive:true});
const browser=await chromium.launch({headless:true});
const samples=[];const issues=[];
for(let i=0;i<5;i++){
 const context=await browser.newContext({viewport:{width:1440,height:1000}});
 const page=await context.newPage();
 page.on('pageerror',error=>issues.push(String(error)));
 const cdp=await context.newCDPSession(page);
 await cdp.send('Network.enable');
 await cdp.send('Network.setCacheDisabled',{cacheDisabled:true});
 await cdp.send('Network.emulateNetworkConditions',{offline:false,latency:100,downloadThroughput:1250000,uploadThroughput:1250000});
 await cdp.send('Emulation.setCPUThrottlingRate',{rate:4});
 const started=performance.now();
 await page.goto(`${base}/stock/${encodeURIComponent(ticker)}`,{waitUntil:'domcontentloaded'});
 await page.locator('.stock-card').first().waitFor({state:'visible',timeout:45000});
 await page.locator('.stock-chart .recharts-rectangle').first().waitFor({state:'visible',timeout:45000});
 await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
 samples.push(Math.round(performance.now()-started));
 if(i===0){
  await page.screenshot({path:root+'/desktop.png'});
  const basics=await page.locator('.stock-card').allTextContents();
  await fs.writeFile(root+'/actual-cards.json',JSON.stringify(basics,null,2));
  if(await page.locator('.stock-card').count()!==8)throw Error('cards missing');
  if(!(await page.locator('.stock-company-header').textContent()).includes(ticker))throw Error('company missing');
 }
 await context.close();
}
const slow=await browser.newContext({viewport:{width:1440,height:1000}});const slowPage=await slow.newPage();const session=await slow.newCDPSession(slowPage);
await session.send('Network.enable');await session.send('Network.setCacheDisabled',{cacheDisabled:true});
await session.send('Network.emulateNetworkConditions',{offline:false,latency:100,downloadThroughput:187500,uploadThroughput:187500});
const slowStart=performance.now();await slowPage.goto(`${base}/stock/${encodeURIComponent(ticker)}`,{waitUntil:'domcontentloaded'});await slowPage.locator('.stock-chart .recharts-rectangle').first().waitFor({timeout:60000});const slowMs=Math.round(performance.now()-slowStart);await slow.close();
const mobile=await browser.newContext({viewport:{width:360,height:800}});const mp=await mobile.newPage();await mp.goto(`${base}/stock/${encodeURIComponent(ticker)}`);await mp.locator('.stock-card').first().waitFor();
const overflow=await mp.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1);await mp.screenshot({path:root+'/mobile.png'});await mobile.close();
const unrelated=await browser.newContext();const p=await unrelated.newPage();const requests=[];p.on('request',r=>requests.push(r.url()));await p.goto(`${base}/research`);await p.getByRole('heading',{name:'研究报告',exact:true}).waitFor();
const eagerCharts=requests.filter(url=>/StockPage|BarChart/.test(url));await unrelated.close();
await browser.close();
const result={ticker,base_url:base,desktop_samples_ms:samples,desktop_p95_ms:[...samples].sort((a,b)=>a-b)[samples.length-1],target_p95_ms:2500,desktop_target_met:Math.max(...samples)<=2500,profile:'1440x1000; empty HTTP cache; 10Mbps/100ms; CPU 4x',slow_1_5mbps_ms:slowMs,mobile_horizontal_overflow:overflow,research_eager_chart_requests:eagerCharts,page_errors:issues};
await fs.writeFile(root+'/browser-performance.json',JSON.stringify(result,null,2));console.log(JSON.stringify(result));
if(issues.length||overflow||eagerCharts.length)process.exitCode=1;
