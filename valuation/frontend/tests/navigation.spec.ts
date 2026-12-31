import { expect, test } from '@playwright/test';

test('全站共享顶部导航，工作表支持键盘和窄屏', async ({page}) => {
  await page.route('**/api/admin/whoami', r => r.fulfill({json:{configured:true}}));
  await page.route('**/api/knowledge/index', r => r.fulfill({json:{status:'ready',release_id:'test',schema_version:1,terms:[]}}));
  await page.route('**/api/portfolios', r => r.fulfill({status:401,json:{}}));
  await page.route('**/api/stock?*', r => r.fulfill({json:{release_id:'stock-test',total:0,scope_count:0,offset:0,limit:50,status_labels:{},results:[]}}));
  await page.goto('/');
  await expect(page).toHaveURL(/\/stock$/);
  await expect(page.getByRole('heading',{name:'个股财务',exact:true})).toBeVisible();
  const nav = page.getByRole('navigation',{name:'主要页面'});
  const menu = nav.locator('summary');
  await expect(nav).toBeVisible();
  await expect(nav.locator(':scope > a:not(.site-brand)')).toHaveText(['个股','宏观','选股','研究报告','投资组合','知识库']);
  for(const width of [1920,1280,1024,1020,960,901,900,768,761,760,641,640,480,390,320]){
    await page.setViewportSize({width,height:800});
    expect(await nav.evaluate(n=>n.scrollWidth<=n.clientWidth), `横向溢出 ${width}px`).toBe(true);
    expect(await nav.evaluate(n=>new Set(Array.from(n.children,c=>c.getBoundingClientRect().top)).size), `导航行数 ${width}px`).toBe(1);
  }
  await expect(nav.locator('a.active')).toHaveText('个股');
  await menu.press('Enter');
  await expect(nav.getByText('数据源管理')).toBeVisible();
  await expect(nav.locator('details a')).toHaveCount(16);
  await expect(nav.getByText('1. Input Sheet')).toHaveAttribute('href','/input');
  await menu.press('Escape');
  await expect(menu).toBeFocused();
  await nav.getByText('投资组合').click();
  await expect(page.getByLabel('组合访问密钥')).toBeVisible();
  await expect(nav.locator('a.active')).toHaveText('投资组合');
  await menu.click();
  await nav.getByText('6. Cost of Capital').click();
  await expect(page).toHaveURL(/\/wacc$/);
  await expect(nav.locator('details')).not.toHaveAttribute('open');
  await expect(nav.locator('details a.active')).toHaveText('6. Cost of Capital');
});
