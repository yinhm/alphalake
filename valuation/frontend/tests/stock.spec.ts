import { expect, test, type Page } from '@playwright/test';
import type { StockDetail, StockFinancials, StockSeries } from '../src/types/stock';

const detail: StockDetail = { release: { release_id: 'stock-test', scope_count: 3, information_as_of: '2026-10-25T00:00:00Z', built_at: '2026-10-25T00:00:00Z', statement_scope: 'provider_default', report_rows: 10 },
  company: { ticker: '300866.SZ', name: '合成消费公司', industry: '消费电子', financial: 0, latest_report_period: '2026-06-30', stock_price: '123.45', quote_date: '2026-10-22', total_shares: '500000000', share_date: '2026-06-30', financial_status: 'partial', source_identity_status: 'active' } };
const metrics = [
  ['revenue', '营业收入', 'CNY'], ['net_income_parent', '归母净利润', 'CNY'], ['adjusted_net_income', '扣非净利润', 'CNY'],
  ['operating_cash_flow', '经营现金净流量', 'CNY'], ['gross_margin', '毛利率', 'fraction'], ['operating_margin', '营业利润率', 'fraction'],
  ['research_expense_ratio', '研发费用率', 'fraction'], ['asset_liability_ratio', '期末资产负债率', 'fraction'],
  ['net_margin', '净利率', 'fraction'], ['net_income', '净利润', 'CNY'], ['research_and_development_expense', '研发费用', 'CNY'],
  ['capital_expenditure_cash', '购建长期资产支付现金', 'CNY'], ['total_assets', '总资产', 'CNY'], ['total_liabilities', '总负债', 'CNY'],
  ['total_equity', '总权益', 'CNY'], ['accounts_receivable', '应收账款', 'CNY'], ['inventories', '存货', 'CNY'], ['contract_liabilities', '合同负债', 'CNY'],
];

function financials(basis: string): StockFinancials {
  const ends = basis === 'annual' ? ['2023-12-31', '2024-12-31', '2025-12-31'] : ['2025-06-30', '2026-03-31', '2026-06-30'];
  const series: StockSeries[] = metrics.map(([id, name, unit], i) => ({ metric_id: id, field: id, name, unit, period_basis: id.startsWith('total_') || id === 'asset_liability_ratio' ? 'instant' : basis === 'annual' ? 'ytd' : basis, term_id: null, source_fields: [id],
    points: ends.map((end, j) => ({ period_end: end, value: j === 1 ? null : unit === 'fraction' ? '0.25' : id === 'operating_cash_flow' ? '-200000000' : id === 'adjusted_net_income' ? '0' : id === 'capital_expenditure_cash' ? '250000' : String((i + 1) * 100000000), status: j === 1 ? 'missing_component' : 'derived', warning: null, yoy: j === 1 ? null : '0.1', change: '10000000', comparison_status: 'derived' })) }));
  return { ticker: detail.company.ticker, release_id: detail.release.release_id, basis, view: 'overview',
    periods: ends.map(end => ({ start: end, end, label: basis === 'annual' ? end.slice(0, 4) + '年度' : end === '2026-06-30' ? '2026Q2' : end })), series, cards: series.slice(0, 8), reports: [], limitations: [], statement_scope: 'provider_default', status_labels: { derived: '按完整组成计算', missing_component: '缺少计算组成' } };
}

async function mock(page: Page, stale = false) {
  const queries: URLSearchParams[] = [];
  const unexpected: string[] = [];
  let changed = stale;
  await page.route(/^http:\/\/127\.0\.0\.1:4173\/api\//, async route => {
    const url = new URL(route.request().url());
    if (url.pathname.startsWith('/api/admin/')) return route.fulfill({ json: { configured: false } });
    if (url.pathname === '/api/knowledge/index') return route.fulfill({ json: { status: 'ready', release_id: 'test', schema_version: 1, terms: [] } });
    if (url.pathname === '/api/stock') return route.fulfill({ json: { release_id: 'stock-test', total: 1, scope_count: 3, offset: 0, limit: 50, status_labels: financials('quarter').status_labels,
      results: [{ ...detail.company, quarter: Object.fromEntries(financials('quarter').cards.map(s => [s.metric_id, s.points.at(-1)])) }] } });
    if (decodeURIComponent(url.pathname) === '/api/stock/300866.SZ') return route.fulfill({ json: detail });
    if (decodeURIComponent(url.pathname) === '/api/stock/300866.SZ/financials') {
      queries.push(url.searchParams);
      if (changed) { changed = false; return route.fulfill({ status: 409, json: { detail: { reason: 'release_changed' } } }); }
      return route.fulfill({ json: { ...financials(url.searchParams.get('basis') ?? 'quarter'), view: url.searchParams.get('view') ?? 'overview' } });
    }
    unexpected.push(url.pathname);
    return route.fulfill({ status: 500, json: { detail: 'unexpected' } });
  });
  return { queries, unexpected };
}

test('stock directory and company load without valuation; cards, charts, tables and source periods', async ({ page }) => {
  const { queries, unexpected } = await mock(page);
  await page.goto('/stock');
  await expect(page.getByRole('heading', { name: '个股财务', exact: true })).toBeVisible();
  const table = page.getByRole('table', { name: '最新单季财务指标' });
  await expect(table.locator('.stock-dot')).toHaveCount(0);
  await expect(page.locator('.stock-directory-key .stock-dot')).toHaveCount(2);
  await expect(table.locator('tbody td')).toHaveText(['报告期2026Q2','营业收入1','营收同比+10%','归母净利2','净利同比+10%','扣非净利0','经营现金流-2','毛利率25%','收盘价 (元)123.45','申万行业消费电子','营业利润率25%','研发费用率25%','资产负债率25%']);
  await page.getByRole('link', { name: '合成消费公司', exact: true }).click();
  await expect(page.getByRole('heading', { name: /合成消费公司 \d{6}\.SZ/ })).toBeVisible();
  await expect(page.getByText('2026半年报（2026-06-30）', { exact: true })).toBeVisible();
  await expect(page.locator('.stock-card')).toHaveCount(8);
  await expect(page.locator('.stock-card').filter({ hasText: '扣非净利润' }).locator('strong')).toHaveText('0亿元');
  await expect(page.locator('.stock-card').filter({ hasText: '经营现金净流量' }).locator('strong')).toHaveText('-2亿元');
  await expect(page.locator('.stock-chart')).toHaveCount(8);
  await expect(page.locator('.stock-chart').first().locator('.recharts-wrapper')).toHaveCount(2);
  expect(await page.locator('.stock-charts .recharts-wrapper').count()).toBeLessThan(10);
  await expect(page.locator('.stock-chart').first().locator('.recharts-line-curve')).toHaveAttribute('d', /M/);
  for (const chart of await page.locator('.stock-chart').all()) {
    await chart.scrollIntoViewIfNeeded();
    await expect(chart.locator('.recharts-wrapper').first()).toBeVisible();
  }
  await expect(page.locator('.stock-charts .recharts-wrapper')).toHaveCount(10);
  const research = page.locator('.stock-chart').filter({ has: page.getByRole('heading', { name: '研发费用与费用率', exact: true }) });
  await expect(research.locator('.recharts-wrapper')).toHaveCount(2);
  const investment = page.locator('.stock-chart').filter({ has: page.getByRole('heading', { name: '造血与长期资产支出', exact: true }) });
  await investment.getByText('查看数据', { exact: true }).click();
  await expect(investment.getByRole('cell', { name: '0.0025亿元', exact: true }).first()).toBeVisible();
  await page.getByRole('button', { name: '滚动一年', exact: true }).click();
  await expect(page).toHaveURL(/basis=ttm/);
  await expect.poll(() => queries.at(-1)?.get('basis')).toBe('ttm');
  await page.getByRole('button', { name: '近20季', exact: true }).click();
  await expect.poll(() => queries.at(-1)?.get('limit')).toBe('20');
  await page.getByRole('button', { name: '近40季', exact: true }).click();
  await expect.poll(() => queries.at(-1)?.get('limit')).toBe('40');
  await page.getByRole('button', { name: '资产负债表', exact: true }).click();
  await expect.poll(() => queries.at(-1)?.get('view')).toBe('balance');
  await page.getByRole('button', { name: '年度', exact: true }).click();
  await expect.poll(() => queries.at(-1)?.get('limit')).toBe('10');
  await expect(page.locator('.stock-chart').first().getByRole('application').first()).toContainText('2025年');
  await expect(page.locator('.stock-chart').first().getByRole('application').first()).not.toContainText('25Q4');
  await expect(page.locator('.stock-sources')).toContainText('不是严格历史PIT');
  expect(unexpected).toEqual([]);
});

test('stock publication change retries coherently; keyboard legend and mobile layout', async ({ page }) => {
  const { unexpected } = await mock(page, true);
  await page.setViewportSize({ width: 360, height: 800 });
  await page.goto('/stock/300866.SZ');
  await expect(page.locator('.stock-card')).toHaveCount(8);
  await page.locator('.stock-chart').first().scrollIntoViewIfNeeded();
  const toggle = page.locator('.stock-chart').first().getByRole('button', { name: '营业收入', exact: true });
  await toggle.focus(); await page.keyboard.press('Enter');
  await expect(toggle).toHaveAttribute('aria-pressed', 'false');
  await page.keyboard.press('Enter');
  await expect(toggle).toHaveAttribute('aria-pressed', 'true');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
  await page.locator('.stock-chart').first().getByText('查看数据', { exact: true }).click();
  await expect(page.locator('.stock-chart').first().getByRole('table')).toBeVisible();
  expect(unexpected).toEqual([]);
});

test('个股目录分屏无内部滚动，展开保留全部指标', async ({ page }) => {
  await mock(page);
  await page.goto('/stock');
  const panel = page.locator('.stock-directory');
  const toggle = panel.getByRole('button', { name: '合成消费公司全部指标' });
  for (const width of [1600, 1280, 960, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 800 });
    await expect(panel.getByText('归母净利', { exact: true }).first()).toBeVisible();
    for (const expanded of [false, true]) {
      if (expanded) await toggle.click();
      expect(await panel.evaluate(n => n.scrollWidth <= n.clientWidth && n.scrollHeight <= n.clientHeight)).toBe(true);
    }
    await expect(panel.locator('tbody td:visible')).toHaveCount(13);
    await toggle.click();
  }
});
