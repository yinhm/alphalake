import { expect, test, type Page } from '@playwright/test';
import type { ScreenDataset, ScreenResults, ScreenRow } from '../src/types/screen';

const dataset: ScreenDataset = {
  id:'screen-test', title:'合成研究', source_report_id:'batch-test', report_url:'/research/batch-test',
  csv_url:'/api/research/batch-test/files/csv?download=true', research_date:'2026-10-21', financial_period:'2026-06-30',
  information_as_of:'2026-10-20T00:00:00Z', research_frozen_at:'2026-10-21T00:00:00Z', company_evidence_acquired_at:'2026-10-21T00:00:00Z',
  share_dates:{'2026-06-30':65}, quote_dates:{'2026-10-20':65}, condition_type:'合成条件', sqlite_sha256:'a'.repeat(64),
  reference_snapshot_id:'test-reference', runtime_stages:{calculation:'test-calculation',review:'test-review'},
  build_version:'test', built_at:'2026-10-21T01:00:00Z',limitations:[],content_hash:'b'.repeat(64),
};
const rows: ScreenRow[] = Array.from({length:65},(_,index)=>({
  ticker:`${600001+index}.SH`,name:`合成公司${index+1}`,reference_industry:'Synthetic',admission:index===2?'blocked_required_inputs':'ready',
  financial_admission:'ready',missing_fields:index===2?['revenues']:[],reason:'synthetic',report_id:'test-company',url:'/research/test-company',mode:'native_conditions_with_company_story',
  condition_value_cny_per_share:index===2?null:index===0?0:100,close_cny:10,close_date:'2026-10-20',
  descriptive_difference_pct:index===1||index===2?null:index===0?-100:900,price_comparison_status:index===1?'unreconciled_post_period_capital_change':'capital_date_proxy',
  price_comparison_reason:'合成来源边界',financial_period:'2026-06-30',share_date:'2026-06-30',information_as_of:dataset.information_as_of,
  research_frozen_at:dataset.research_frozen_at,run_id:'synthetic-run',
  assumptions:{initial_wacc_rate:.08,first_year_growth_rate:.1,first_year_adjusted_margin_rate:.2,first_year_funding_sales_to_capital:2,terminal_growth_rate:.02,terminal_wacc_rate:.08,terminal_pv_share_rate:.6},
  assumption_missing_reasons:{},review_flags:index===0?['nonpositive_equity_condition']:[],comparison_display_status:index===2?'not_calculated':index===1?'unreconciled_post_period_capital_change':'capital_date_proxy',
  comparison_display_reason:'合成边界',model_source:{path:'research/test-company/valuation.json',sha256:'a'.repeat(64)},
}));
// 覆盖各底色边界；数字是合成展示用例，不是公司预测。
[5, 8, 9, 10, 11, 12, 15].forEach((value, index) => {
  rows[index + 3].condition_value_cny_per_share = value;
  rows[index + 3].descriptive_difference_pct = [-50, -20, -10, 0, 10, 20, 50][index];
});
rows[4].reference_industry = 'Synthetic industry with a very long description that must stay on one line';
const labels = {admission:{ready:'已计算',blocked_required_inputs:'缺财务输入',requires_scope_review:'待范围审核',outside_product_scope:'产品范围外'},
  flag:{nonpositive_equity_condition:'条件权益非正'},comparison:{capital_date_proxy:'资本基期代理',unreconciled_post_period_capital_change:'期后资本变化未衔接',not_calculated:'未计算／未比较'}};

async function mock(page:Page,empty=false) {
  const unexpected:string[]=[];
  const queries:URLSearchParams[]=[];
  await page.route(/^http:\/\/127\.0\.0\.1:4173\/api\//,async route=>{
    const url=new URL(route.request().url());
    if(url.pathname==='/api/knowledge/index')return route.fulfill({json:{status:'ready',release_id:'test',schema_version:1,terms:[]}});
    if(url.pathname.startsWith('/api/admin/'))return route.fulfill({json:{configured:false,admin:false}});
    if(url.pathname==='/api/valuation-results/datasets')return route.fulfill({json:{contract:'alphalake-valuation-results-v1',current:empty?null:dataset.id,datasets:empty?[]:[{...dataset,universe_count:65}]}});
    if(url.pathname===`/api/valuation-results/${dataset.id}`){
      queries.push(url.searchParams);
      if(url.searchParams.get('sort')==='bad')return route.fulfill({status:422,json:{detail:{reason:'未知排序条件'}}});
      const q=(url.searchParams.get('q')??'').normalize('NFKC');
      const selected=rows.filter(row=>(row.name+' '+row.ticker).includes(q));
      if(url.searchParams.get('direction')==='desc')selected.reverse();
      const offset=Number(url.searchParams.get('offset')??0),limit=Number(url.searchParams.get('limit')??50);
      const body:ScreenResults={contract:'alphalake-valuation-results-v1',dataset,universe_count:65,filtered_count:selected.length,
        admission_counts:{ready:64,blocked_required_inputs:1},labels,
        facets:{admission:{ready:64,blocked_required_inputs:1,requires_scope_review:0,outside_product_scope:0},industry:{Synthetic:65},
          flag:{nonpositive_equity_condition:1},comparison:{capital_date_proxy:63,unreconciled_post_period_capital_change:1,not_calculated:1}},
        range_unknown_counts:url.searchParams.has('wacc_max_rate')?{wacc:1}:{},offset,limit,rows:selected.slice(offset,offset+limit),issues:[]};
      return route.fulfill({json:body});
    }
    if(url.pathname==='/api/research/test-company')return route.fulfill({json:{
      report:{contract:'alphalake-research-v1',id:'test-company',title:'合成公司报告',summary:'合成说明',kind:'initial_coverage',status:'complete',tickers:['600001.SH'],published_at:'2026-10-21T00:00:00Z',research_date:'2026-10-21',financial_period:'2026-06-30',information_as_of:dataset.information_as_of,share_date:'2026-06-30',run_ids:[],limitations:[],previous_id:null,report_file:'report'},
      files:[],document:{id:'report',label:'研究正文',path:'research/test-company/report.md',body_md:'## 合成研究正文'},
    }});
    unexpected.push(url.pathname);return route.fulfill({status:500,json:{detail:'unexpected'}});
  });
  return {unexpected,queries};
}

test('screen loads without a company; search, URL restore, pagination and report return',async({page})=>{
  const {unexpected,queries}=await mock(page);
  await page.goto('/screen');
  await expect(page.getByRole('heading',{name:'选股',exact:true})).toBeVisible();
  await expect(page).toHaveURL(/dataset=screen-test/);
  await expect(page.getByRole('table').getByRole('row')).toHaveCount(51);
  const tableSize = await page.locator('.screen-scroll').evaluate(element => ({
    content: element.scrollHeight, visible: element.clientHeight, viewport: window.innerHeight,
  }));
  expect(tableSize.content).toBeLessThanOrEqual(tableSize.visible + 1);
  expect(tableSize.visible).toBeGreaterThan(tableSize.viewport);
  await page.getByRole('button',{name:'下一页',exact:true}).click();
  await expect(page.getByRole('table').getByRole('row')).toHaveCount(16);
  await page.getByRole('searchbox',{name:'搜索公司'}).fill('600001');
  await expect(page.getByRole('table').getByRole('row')).toHaveCount(2);
  expect(queries.at(-1)?.get('q')).toBe('600001');
  await page.reload();
  await expect(page.getByRole('link',{name:'合成公司1',exact:true})).toBeVisible();
  await expect(page.getByRole('link',{name:'合成公司1',exact:true})).toHaveAttribute('href','/stock/600001.SH');
  await page.getByRole('link',{name:'合成公司1研究',exact:true}).click();
  await expect(page.getByRole('heading',{name:'合成公司报告'})).toBeVisible();
  await page.getByRole('link',{name:'返回选股列表'}).click();
  await expect(page.getByRole('searchbox',{name:'搜索公司'})).toHaveValue('600001');
  await expect(page.getByRole('table').getByRole('row')).toHaveCount(2);
  expect(unexpected).toEqual([]);
});

test('numeric percent units, multi filters, assumptions, null comparison and real zero',async({page})=>{
  const {queries,unexpected}=await mock(page);
  await page.goto('/screen?dataset=screen-test');
  await expect(page.getByRole('table')).toBeVisible();
  const zero=page.getByRole('row').filter({has:page.getByRole('link',{name:'合成公司1',exact:true})});
  await expect(zero.getByRole('cell',{name:'0.00',exact:true})).toBeVisible();
  const changed=page.getByRole('row').filter({has:page.getByRole('link',{name:'合成公司2',exact:true})});
  await expect(changed).toContainText('期后资本变化未衔接');
  await expect(changed).not.toContainText('900.00%');
  await page.getByText('数值范围筛选',{exact:true}).click();
  await page.getByRole('spinbutton',{name:'初始WACC（%）上限'}).fill('10');
  await page.getByRole('spinbutton',{name:'描述性价差（%）下限'}).fill('20');
  await page.getByRole('button',{name:'应用数值范围'}).click();
  await expect.poll(()=>queries.at(-1)?.get('wacc_max_rate')).toBe('0.1');
  expect(queries.at(-1)?.get('difference_min_pct')).toBe('20');
  // URL状态通过路由transition提交；检查提交后的复选状态。
  await expect(page.getByRole('columnheader',{name:/首年增长/})).toBeVisible();
  await page.getByLabel('显示更多假设').click();
  await expect(page.getByLabel('显示更多假设')).toBeChecked();
  await expect(page.getByRole('columnheader',{name:/永续增长/})).toBeVisible();
  await page.getByRole('button',{name:/每股条件价值/}).click();
  await expect(page.getByRole('columnheader',{name:/每股条件价值/})).toHaveAttribute('aria-sort','ascending');
  await page.getByRole('button',{name:/每股条件价值/}).click();
  await expect.poll(()=>queries.at(-1)?.get('direction')).toBe('desc');
  await page.getByRole('button',{name:'重置筛选'}).click();
  await expect(page).toHaveURL(/\/screen\?dataset=screen-test$/);
  await page.getByText('计算状态',{exact:true}).first().click();
  await page.getByRole('checkbox',{name:/已计算/}).click();
  await expect(page.getByRole('checkbox',{name:/已计算/})).toBeChecked();
  await page.getByRole('checkbox',{name:/缺财务输入/}).click();
  await expect(page.getByRole('checkbox',{name:/缺财务输入/})).toBeChecked();
  await expect.poll(()=>queries.at(-1)?.getAll('admission').length).toBe(2);
  expect(unexpected).toEqual([]);
});

test('single-line rows show signed gaps, distinct bands and full hover information without inventing comparisons', async ({page}) => {
  await mock(page);
  await page.goto('/screen?dataset=screen-test');
  await expect(page.getByRole('table').getByRole('row')).toHaveCount(51);
  const row = (name: string) => page.getByRole('row').filter({has:page.getByRole('link',{name,exact:true})});
  const zero = row('合成公司1');
  await expect(zero.getByRole('cell',{name:'-10.00',exact:true})).toHaveClass(/screen-gap-nonpositive/);
  await expect(zero.getByRole('cell',{name:'-100.00%',exact:true})).toHaveClass(/screen-gap-nonpositive/);
  await expect(row('合成公司2').getByRole('cell',{name:'期后资本变化未衔接',exact:true})).toHaveClass(/screen-gap-unavailable/);
  await expect(row('合成公司2')).not.toContainText('+90.00');
  await expect(row('合成公司3')).not.toContainText('-10.00');
  for (const [index, band, amount, pct] of [
    [4, 'negative-large', '-5.00', '-50.00%'], [5, 'negative-medium', '-2.00', '-20.00%'],
    [6, 'negative-small', '-1.00', '-10.00%'], [7, 'flat', '0.00', '0.00%'],
    [8, 'positive-small', '+1.00', '+10.00%'], [9, 'positive-medium', '+2.00', '+20.00%'],
    [10, 'positive-large', '+5.00', '+50.00%'],
  ] as const) {
    const cells = row(`合成公司${index}`).locator(`.screen-gap-${band}`);
    await expect(cells).toHaveCount(2);
    await expect(cells.nth(0)).toHaveText(amount);
    await expect(cells.nth(1)).toHaveText(pct);
  }
  await expect(row('合成公司5').locator('.screen-industry span')).toHaveAttribute('title', rows[4].reference_industry!);
  await expect(zero.locator('td').nth(4)).toHaveAttribute('title', '收盘交易日：2026-10-20');
  const geometry = await page.locator('tbody > tr').evaluateAll(elements => elements.map(element => element.getBoundingClientRect().height));
  expect(Math.max(...geometry)).toBeLessThanOrEqual(36);
  expect(await row('合成公司5').locator('.screen-industry span').evaluate(element => element.scrollWidth > element.clientWidth)).toBe(true);
  await zero.getByRole('button',{name:'详情 ＋'}).click();
  await expect(page.locator('.screen-row-detail')).toContainText('报价交易日');
  await expect(page.locator('.screen-row-detail')).toContainText('600001.SH');
});

test('mobile details expose hidden columns, keyboard works, empty/error states are explicit',async({page})=>{
  await page.setViewportSize({width:390,height:844});
  await mock(page);
  await page.goto('/screen?dataset=screen-test&q=600001');
  await expect(page.getByRole('table')).toBeVisible();
  await page.getByRole('button',{name:'详情 ＋'}).focus();
  await page.keyboard.press('Enter');
  await expect(page.getByText('合成公司1 · 输入与适用边界')).toBeVisible();
  await expect(page.locator('.screen-row-detail')).toContainText('初始WACC');
  await expect(page.locator('.screen-row-detail')).toContainText('Synthetic');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true);
  await page.getByRole('searchbox',{name:'搜索公司'}).fill('没有这家公司');
  await expect(page.getByText('没有匹配的公司，请调整或重置筛选条件。')).toBeVisible();
  await page.goto('/screen?dataset=screen-test&sort=bad');
  await expect(page.getByRole('alert')).toContainText('未知排序条件');
});

test('no publication does not trigger a valuation fallback',async({page})=>{
  const {unexpected}=await mock(page,true);
  await page.goto('/screen');
  await expect(page.getByRole('status')).toContainText('尚未发布估值结果表');
  expect(unexpected).toEqual([]);
});

test('story screen keeps diagnostic and native prices out of the main column', async ({page}) => {
  await mock(page);
  await page.route('**/api/valuation-results/screen-test*', route => route.fulfill({ json: {
    contract:'alphalake-valuation-results-v1', dataset:{...dataset,grades:{D:1},progress:{
      filing_count:1,latest:'2026-11-01',native:{ready:1},roles:{diagnostic:1},research_periods:{'2026-09-30':1},yield_date:'2026-10-30'}},
    universe_count:1, filtered_count:1, admission_counts:{diagnostic:1},
    labels:{...labels,admission:{diagnostic:'仅诊断'}},facets:{industry:{},admission:{diagnostic:1},flag:{},comparison:{}},
    range_unknown_counts:{},issues:[],offset:0,limit:50,rows:[{...rows[0],mode:'diagnostic',admission:'diagnostic',
      condition_value_cny_per_share:null,descriptive_difference_pct:null,comparison_display_status:'not_calculated',
      research:{filing_id:'source-report',summary:'经营故事',limitations:[],history:[],reasons:[],files:{request:'main-request'},scenarios:{},
        source_price:30, archived_value:35, native_value:80, stages:{},date:'2026-11-01'}}],
  }}));
  await page.goto('/screen?dataset=screen-test');
  await expect(page.locator('td.screen-value')).toHaveText('—');
  await page.getByRole('button',{name:'详情 ＋'}).click();
  await expect(page.locator('.screen-progress')).toContainText('1 / 1 原文研究');
  await expect(page.locator('.screen-progress')).toContainText('0 本期故事主值');
  await expect(page.getByLabel('估值分级')).toContainText('1 家仅诊断');
  await expect(page.getByRole('link',{name:'三期原文研究'})).toHaveAttribute('href','/research/source-report');
  await expect(page.getByText('仅诊断 · 35.00 元／股')).toBeVisible();
  await expect(page.getByText('80.00',{exact:true})).toBeVisible();
  await expect(page.getByRole('link',{name:'年度输入 ↓'})).toHaveAttribute('href',/files\/main-request/);
});

test('proxy renewal separates prior story and financing attribution', async ({page}) => {
  await mock(page);
  const step = {terminal_reinvestment:4,terminal_fcff:5,pv_fcff:-1,pv_terminal:0.5,value_per_share:10, risk_free:.02, pretax_debt_cost:.04, wacc:.09, terminal_growth:.015, terminal_wacc:.08, terminal_roic:.08};
  await page.route('**/api/valuation-results/screen-test*', route => route.fulfill({json:{
    contract:'alphalake-valuation-results-v1', dataset:{...dataset,grades:{B:1},story_base:'previous',progress:{
      latest:'2026-11-01',native:{ready:1},roles:{story:1},research_periods:{'2026-09-30':1},yield_date:'2026-10-30'}},
    universe_count:1,filtered_count:1,admission_counts:{ready:1},labels,
    facets:{industry:{},admission:{ready:1},flag:{},comparison:{capital_date_proxy:1}},
    range_unknown_counts:{},issues:[],offset:0,limit:50,rows:[{...rows[1],mode:'story',grade:'B',
      condition_value_cny_per_share:12,descriptive_difference_pct:20,comparison_display_status:'capital_date_proxy',
      renewal:{original:step,updated:{...step,value_per_share:12},previous_run:'old',rf_delta:1.5,debt_delta:.5,terminal_delta:0},
      capital_path:{years:2,first_nopat:1,first_net:3,first_research:1,first_other:2,first_fcff:-2,
        invested:3,released:1,net:2,cumulative_shortfall:2,trough_year:1,cumulative_fcff:-1,last_net:-1},
      monitor:{tasks:['review_financing'],reasons:[],notices:{},cash:null,net_shares:0}
    }]
  }}));
  await page.goto('/screen?dataset=screen-test');
  await expect(page.locator('td.screen-status')).toContainText('B 代理比较');
  await page.getByRole('button',{name:'筛选代理价差'}).click();
  await expect(page).toHaveURL(/comparison=capital_date_proxy/);
  await page.getByRole('button',{name:'详情 ＋'}).click();
  await expect(page.locator('.screen-renewal')).toContainText('10.00 → 12.00');
  await expect(page.locator('.screen-renewal')).toContainText('债务成本 +0.50');
  await expect(page.locator('.screen-review-summary')).toContainText('预测期累计 FCFF 为负');
  await expect(page.locator('.screen-capital')).toContainText('第 1 年末累计 FCFF 缺口最大，为 2.00');
  await expect(page.locator('.screen-capital')).toContainText('经营价值非正，终值占比不宜解读');
  await expect(page.locator('.screen-capital')).toContainText('融资复算后稳态净投入 4.00');
  await expect(page.getByText('对照原故事版本')).toHaveAttribute('href', /dataset=previous/);
});

test('选股分屏收列后可排序、展开，输入法组词不发起搜索', async ({page})=>{
  const {queries}=await mock(page);
  await page.goto('/screen?dataset=screen-test');
  await expect(page.locator('.screen-scroll')).toBeVisible();
  const search=page.getByRole('searchbox',{name:'搜索公司'});
  await search.focus();
  const ime=await page.context().newCDPSession(page);
  await ime.send('Input.imeSetComposition',{text:'he',selectionStart:2,selectionEnd:2});
  await expect(search).toHaveValue('he');
  expect(new URL(page.url()).searchParams.has('q')).toBe(false);
  await ime.send('Input.insertText',{text:'合成'});
  await expect.poll(()=>queries.at(-1)?.get('q')).toBe('合成');
  await search.clear();
  await expect.poll(()=>queries.at(-1)?.has('q')).toBe(false);
  await page.locator('.screen-company button[aria-expanded]').first().click();
  await expect(page.locator('.screen-row-detail')).toContainText('每股差额');
  for(const width of [1536,1440,1280,1024,960,820,768,480,390,320]){
    await page.setViewportSize({width,height:820});
    for(const selector of ['main','.screen-scroll']) {
      expect(await page.locator(selector).evaluate(n=>n.scrollWidth<=n.clientWidth),selector+width).toBe(true);
    }
    await expect(page.locator('td.screen-value').first()).toBeVisible();
  }
  await page.getByRole('combobox',{name:'排序'}).selectOption('terminal_growth_rate');
  await expect.poll(()=>queries.at(-1)?.get('sort')).toBe('terminal_growth_rate');
});
