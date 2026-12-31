import { memo, useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { Bar, BarChart, CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { TooltipContentProps } from 'recharts';
import { apiErrorMessage, fetchStock, fetchStockFinancials, fetchStocks } from '../api/client';
import { Term } from '../knowledge/Term';
import type { StockDetail, StockDirectory, StockFinancials, StockPoint, StockSeries } from '../types/stock';
import './stock.css';
import { WatchButton } from '../screen/Watchlist';

const COLORS = ['#24558c', '#118477', '#b56a27', '#80649a'];
const BASIS: Record<string, string> = { quarter: '单季', ytd: '年初累计', ttm: '滚动一年', annual: '年度', instant: '期末余额' };
const STATE: Record<string, string> = { partial: '部分缺项', missing_source: '暂无核心数据', blocked_security_identity: '证券身份待核验' };
const CARDS = ['revenue', 'net_income_parent', 'adjusted_net_income', 'operating_cash_flow', 'gross_margin', 'operating_margin', 'research_expense_ratio', 'asset_liability_ratio'];

function number(value: unknown): number | null {
  if (value === null || value === undefined || value === '') return null;
  const result = Number(value);
  return Number.isFinite(result) ? result : null;
}

function displayNumber(value: number, digits: number) {
  if (value !== 0 && Math.abs(value) < 10 ** -digits / 2) {
    return Math.abs(value) < 1e-6 ? value.toExponential(2) : value.toLocaleString('zh-CN', { maximumSignificantDigits: 3 });
  }
  return value.toLocaleString('zh-CN', { maximumFractionDigits: digits });
}

function format(value: unknown, unit = 'CNY', compact = false): string {
  const amount = number(value);
  if (amount === null) return '—';
  if (unit === 'fraction') return `${displayNumber(amount * 100, 2)}%`;
  const scale = unit === 'CNY' || unit === 'share' ? 1e8 : 1;
  const suffix = unit === 'share' ? '亿股' : unit === 'CNY' ? '亿元' : '';
  return displayNumber(amount / scale, compact ? 1 : 2) + suffix;
}

function quarterLabel(end: string) { return `${end.slice(2, 4)}Q${Math.ceil(Number(end.slice(5, 7)) / 3)}`; }
function reportLabel(end: string | null) { return end ? `${end.slice(0, 4)}${({ '03': '一季报', '06': '半年报', '09': '三季报', '12': '年报' } as Record<string, string>)[end.slice(5, 7)] ?? ''}（${end}）` : '暂无'; }
function status(point: StockPoint, labels: Record<string, string>) {
  return `${labels[point.status] ?? point.status}${point.warning ? `；${labels[point.warning] ?? point.warning}` : ''}`;
}

function Search({ initial = '', submit }: { initial?: string; submit: (q: string) => void }) {
  const [q, setQ] = useState(initial);
  return <form className="stock-search" onSubmit={e => { e.preventDefault(); submit(q.trim()); }}>
    <label htmlFor="stock-search">查找公司</label><input id="stock-search" value={q} onChange={e => setQ(e.target.value)} placeholder="证券代码或公司名称" maxLength={160} />
    <button type="submit">搜索</button>
  </form>;
}

const directoryColumns = ['报告期', '营业收入', '营收同比', '归母净利', '净利同比', '扣非净利', '经营现金流', '毛利率', '收盘价 (元)', '申万行业', '营业利润率', '研发费用率', '资产负债率'];

const completeness = { partial: '缺项或待核', empty: '暂无数据' };

function DirectoryRow({ co, labels }: { co: StockDirectory['results'][number]; labels: StockDirectory['status_labels'] }) {
  const [expanded, setExpanded] = useState(false);
  const metrics = co.quarter;
  const applicable = Object.values(metrics).filter(p => p.status !== 'not_applicable');
  const missing = applicable.filter(p => p.value === null).length;
  const blocked = co.financial_status === 'blocked_security_identity';
  const state = blocked ? 'partial' : missing === applicable.length ? 'empty'
    : missing || applicable.some(p => p.warning) ? 'partial' : 'full';
  const note = state === 'full' ? undefined : blocked ? STATE.blocked_security_identity :
    `${completeness[state]} · 可用 ${applicable.length - missing}/${applicable.length} 项适用指标（不含同比）`;
  function cell(id: string, type: 'amount' | 'ratio' | 'growth' = 'amount') {
    const p = metrics[id];
    const growth = type === 'growth';
    const value = number(growth ? p.yoy : p.value);
    const reason = growth && p.comparison_status ? labels[p.comparison_status] ?? p.comparison_status : status(p, labels);
    const text = value === null ? '—' : type === 'amount' ? displayNumber(value / 1e8, 2) : format(value, 'fraction');
    const shown = (growth && value !== null && value > 0 ? '+' : '') + text + (p.warning && !growth ? '※' : '');
    return { text: shown, title: `${shown} · ${reason}`, trend: growth && value ? value > 0 ? 'up' : 'down' : undefined };
  }
  const cells = [
    { text: co.latest_report_period ? co.latest_report_period.slice(0, 2) + quarterLabel(co.latest_report_period) : '—', title: reportLabel(co.latest_report_period) },
    cell('revenue'), cell('revenue', 'growth'), cell('net_income_parent'), cell('net_income_parent', 'growth'),
    cell('adjusted_net_income'), cell('operating_cash_flow'), cell('gross_margin', 'ratio'),
    { text: number(co.stock_price)?.toFixed(2) ?? '—', title: co.quote_date ?? '报价未知' },
    { text: co.industry ?? '—', title: co.industry ?? '未关联' },
    cell('operating_margin', 'ratio'), cell('research_expense_ratio', 'ratio'), cell('asset_liability_ratio', 'ratio'),
  ];
  return <tr className={expanded ? 'stock-expanded' : undefined}>
    <th scope="row">
      <button type="button" aria-expanded={expanded} aria-label={`${co.name}全部指标`} onClick={() => setExpanded(!expanded)}>{expanded ? '−' : '+'}</button>
      {note ? <span className="stock-dot" data-state={state} role="img" aria-label={note} title={note}/> : <span aria-hidden="true"/>}
      <Link to={`/stock/${co.ticker}`} title={co.name}>{co.name}</Link> <small>{co.ticker}</small>
    </th>
    {cells.map((item, i) => <td key={directoryColumns[i]} title={item.title} data-trend={'trend' in item ? item.trend : undefined}>
      <span>{directoryColumns[i]}</span>{item.text}
    </td>)}
  </tr>;
}

function Directory() {
  const [params, setParams] = useSearchParams();
  const q = params.get('q') ?? '';
  const parsed = Number(params.get('offset') ?? 0);
  const offset = Number.isSafeInteger(parsed) && parsed >= 0 ? parsed : 0;
  const [attempt, setAttempt] = useState(0);
  const key = JSON.stringify([q, offset, attempt]);
  const [response, setResponse] = useState<{ key: string; data?: StockDirectory; error?: string }>();
  const data = response?.key === key ? response.data : undefined;
  const error = response?.key === key ? response.error : undefined;
  useEffect(() => {
    const controller = new AbortController();
    void fetchStocks(q, offset, controller.signal).then(data => {
      if (!controller.signal.aborted) setResponse({ key, data });
    }).catch(e => { if (!controller.signal.aborted) setResponse({ key, error: apiErrorMessage(e) }); });
    return () => controller.abort();
  }, [q, offset, key]);
  const update = (query: string, page = 0) => {
    const next = new URLSearchParams();
    if (query) next.set('q', query);
    if (page) next.set('offset', String(page));
    setParams(next);
  };
  return <div className="stock-page">
    <header className="stock-directory-head"><h1>个股财务</h1>
      {data && <span>沪深 {data.scope_count.toLocaleString()} 只{q && ` · 匹配 ${data.total} 只`}</span>}
      <Search key={q} initial={q} submit={query => update(query)} />
    </header>
    {error ? <div role="alert" className="stock-message">{error} <button onClick={() => setAttempt(attempt + 1)}>重试</button></div> : !data ? <p role="status">正在读取证券目录…</p> : <>
      <div className="stock-directory-key"><span>最新单季 · 金额单位为亿元 · 负债率取期末</span>
        <div title="按八项财务指标中的适用项统计，不含同比；※ 表示单季来源与累计差分有偏差">
          {Object.entries(completeness).map(([key, label]) => <span key={key}><i className="stock-dot" data-state={key}/>{label}</span>)}
        </div>
      </div>
      <div className="stock-directory"><table aria-label="最新单季财务指标"><thead><tr>
        <th>公司 / 代码</th>{directoryColumns.map(label => <th key={label}>{label}</th>)}
      </tr></thead><tbody>
        {data.results.map(co => <DirectoryRow key={co.ticker} co={co} labels={data.status_labels} />)}
      </tbody></table></div>
      {!data.total && <p role="status">没有匹配证券，请调整代码或公司名称。</p>}
      <nav className="stock-pagination" aria-label="证券目录分页"><button disabled={!offset} onClick={() => update(q, Math.max(0, offset - data.limit))}>上一页</button>
        <span>第 {Math.floor(offset / data.limit) + 1} / {Math.max(1, Math.ceil(data.total / data.limit))} 页</span><button disabled={offset + data.limit >= data.total} onClick={() => update(q, offset + data.limit)}>下一页</button></nav>
    </>}
  </div>;
}

function DataTable({ series, labels, caption, annual = false }: { series: StockSeries[]; labels: Record<string, string>; caption: string; annual?: boolean }) {
  const periods = series[0]?.points.map(p => p.period_end).toReversed() ?? [];
  return <div className="stock-table-wrap" tabIndex={0} role="region" aria-label={caption}><table><caption>{caption} · 金额：亿元，股本：亿股</caption><thead><tr><th>项目</th>{periods.map(p => <th key={p}>{p}</th>)}</tr></thead><tbody>
    {series.map(s => <tr key={s.metric_id}><th><Term termId={s.term_id ?? undefined}>{s.name}</Term><small>{s.period_basis === 'instant' ? BASIS.instant : annual ? BASIS.annual : BASIS[s.period_basis]}</small></th>{s.points.toReversed().map(p =>
      <td key={p.period_end} title={`${p.value === null ? '' : `原值：${p.value} ${s.unit}；`}${status(p, labels)}`} data-status={p.status}>{format(p.value, s.unit)}</td>)}</tr>)}
  </tbody></table></div>;
}

function DeferredFinancialContent({ children, height }: { children: ReactNode; height: number }) {
  const element = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) { setVisible(true); observer.disconnect(); }
    }, { rootMargin: '120px' });
    if (element.current) observer.observe(element.current);
    return () => observer.disconnect();
  }, []);
  return <div ref={element} style={{ minHeight: height }}>{visible ? children : <button type="button" onClick={() => setVisible(true)}>显示图表／数据</button>}</div>;
}

function ChartData({ series, labels, title, annual }: { series: StockSeries[]; labels: Record<string, string>; title: string; annual: boolean }) {
  const [open, setOpen] = useState(false);
  return <details onToggle={event => setOpen(event.currentTarget.open)}><summary>查看数据</summary>{open && <DataTable series={series} labels={labels} caption={title} annual={annual} />}</details>;
}

interface ChartRow { period: string; original: Record<string, StockPoint>; [key: string]: unknown }

function ChartTooltip({ active, payload, label, metrics, labels }: Partial<TooltipContentProps<number, string>> & { metrics: StockSeries[]; labels: Record<string, string> }) {
  if (!active || !payload?.length) return null;
  const row = payload[0]?.payload as ChartRow | undefined;
  return <div className="stock-tooltip" role="status" aria-live="polite"><strong>{String(label)} 报告期</strong>{metrics.map(s => {
    const p = row?.original[s.metric_id];
    return p ? <div key={s.metric_id}><span>{s.name}</span><b>{format(p.value, s.unit)}</b><small>{status(p, labels)}{p.value !== null ? ` · 原值 ${p.value} ${s.unit}` : ''}</small></div> : null;
  })}</div>;
}

function Plot({ series, type, sync, labels, height = 250, annual = false }: { series: StockSeries[]; type: 'bar' | 'line'; sync: string; labels: Record<string, string>; height?: number; annual?: boolean }) {
  const [hidden, setHidden] = useState<string[]>([]);
  if (!series.length || !series.some(s => s.points.some(p => p.value !== null))) return <p className="stock-empty">当前无可绘制值；缺项或口径不适用原因见数据表。</p>;
  const data: ChartRow[] = series[0].points.map((p, index) => ({ period: p.period_end,
    original: Object.fromEntries(series.map(s => [s.metric_id, s.points[index]])),
    ...Object.fromEntries(series.map(s => [s.metric_id, number(s.points[index]?.value)])) }));
  const colors = series.map((s, i) => s.metric_id === 'operating_cash_flow' ? '#118477' : s.metric_id === 'capital_expenditure_cash' ? '#b56a27' : COLORS[i % COLORS.length]);
  const common = { data, syncId: sync, syncMethod: 'value' as const, margin: { top: 10, right: 12, bottom: 8, left: 0 }, accessibilityLayer: true };
  const axes = <><CartesianGrid stroke="#e7edf3" strokeDasharray="3 3" vertical={false} /><XAxis dataKey="period" tickFormatter={annual ? end => String(end).slice(0, 4) + '年' : quarterLabel} tick={{ fontSize: 11 }} minTickGap={12} />
    <YAxis width={62} tick={{ fontSize: 11 }} tickFormatter={v => format(v, series[0].unit, true)} domain={type === 'bar' ? [min => Math.min(0, min), max => Math.max(0, max)] : ['auto', 'auto']} />
    <Tooltip content={<ChartTooltip metrics={series.filter(s => !hidden.includes(s.metric_id))} labels={labels} />} />
    <ReferenceLine y={0} stroke="#8fa2b3" /></>;
  return <><div className="stock-legend" role="group" aria-label="显示图表序列">{series.map((s, i) => <button key={s.metric_id} type="button" aria-pressed={!hidden.includes(s.metric_id)} style={{ color: colors[i] }} onClick={() => setHidden(hidden.includes(s.metric_id) ? hidden.filter(id => id !== s.metric_id) : [...hidden, s.metric_id])}>{s.name}</button>)}</div><ResponsiveContainer width="100%" height={height} minWidth={0}>{type === 'bar' ? <BarChart {...common}>{axes}
    {series.map((s, i) => <Bar key={s.metric_id} dataKey={s.metric_id} name={s.name} fill={colors[i]} hide={hidden.includes(s.metric_id)} maxBarSize={25} isAnimationActive={false} />)}
  </BarChart> : <LineChart {...common}>{axes}{series.map((s, i) => <Line key={s.metric_id} dataKey={s.metric_id} name={s.name} stroke={colors[i]} hide={hidden.includes(s.metric_id)} type="linear" strokeWidth={2} dot={false} connectNulls={false} isAnimationActive={false} />)}</LineChart>}</ResponsiveContainer></>;
}

const Charts = memo(function Charts({ data }: { data: StockFinancials }) {
  const select = (ids: string[]) => ids.map(id => data.series.find(s => s.metric_id === id)).filter((s): s is StockSeries => Boolean(s));
  const charts: { title: string; note: string; ids: string[]; type: 'bar' | 'line' }[] = [
    { title: '营业收入与同比', note: '收入与同比各用自己的坐标轴，保持同一报告期。', ids: ['revenue'], type: 'bar' },
    { title: '归母与扣非利润', note: '观察经常经营和特殊损益，不将重叠的利润相加。', ids: ['net_income_parent', 'adjusted_net_income'], type: 'bar' },
    { title: '利润率的三个层次', note: '净利率使用来源报表整体净利润；不是归母净利率。', ids: ['gross_margin', 'operating_margin', 'net_margin'], type: 'line' },
    { title: '净利润与经营现金流', note: '使用来源报表整体净利润，区分利润确认与现金收付。', ids: ['net_income', 'operating_cash_flow'], type: 'bar' },
    { title: '研发费用与费用率', note: '利润表费用化研发，不等于研发总投入；费用率使用同期间营业收入。', ids: ['research_and_development_expense'], type: 'bar' },
    { title: '造血与长期资产支出', note: '经营现金流与购建长期资产付现；二者之差不是FCFF。', ids: ['operating_cash_flow', 'capital_expenditure_cash'], type: 'bar' },
    { title: '资产、负债与权益', note: '均为期末余额，不随流量开关变成累计或TTM。', ids: ['total_assets', 'total_liabilities', 'total_equity'], type: 'line' },
    { title: '经营资金占用', note: '期末应收、存货与合同负债，不代表完整非现金营运资本。', ids: ['accounts_receivable', 'inventories', 'contract_liabilities'], type: 'line' },
  ];
  const sync = `stock-${data.release_id}-${data.ticker}-${data.basis}`;
  return <div className="stock-charts">{charts.map(chart => {
    const series = select(chart.ids);
    const revenue = chart.ids[0] === 'revenue' ? series[0] : undefined;
    const growth = revenue ? { ...revenue, metric_id: 'revenue_yoy', name: '营业收入同比', unit: 'fraction', points: revenue.points.map(p => ({ ...p, value: p.yoy, status: p.comparison_status ?? 'missing_component' })) } : undefined;
    const secondary = growth ?? (chart.ids[0] === 'research_and_development_expense' ? select(['research_expense_ratio'])[0] : undefined);
    return <section className="stock-chart" key={chart.title} aria-label={chart.title}><header><h3>{chart.title}</h3><small>{series[0]?.period_basis === 'instant' ? BASIS.instant : BASIS[data.basis]} · {series[0]?.unit === 'fraction' ? '%' : '亿元'}</small></header>
      <DeferredFinancialContent height={secondary ? 448 : 277}><Plot series={series} type={chart.type} sync={sync} labels={data.status_labels} annual={data.basis === 'annual'} />
        {secondary && <Plot series={[secondary]} type="line" sync={sync} labels={data.status_labels} height={145} annual={data.basis === 'annual'} />}</DeferredFinancialContent>
      <p>{chart.note}</p><ChartData series={secondary ? [...series, secondary] : series} labels={data.status_labels} title={chart.title} annual={data.basis === 'annual'} />
    </section>;
  })}</div>;
});

function Company({ ticker }: { ticker: string }) {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const basis = Object.hasOwn(BASIS, params.get('basis') ?? '') && params.get('basis') !== 'instant' ? params.get('basis')! : 'quarter';
  const limit = basis === 'annual' ? 10 : ['20', '40'].includes(params.get('window') ?? '') ? Number(params.get('window')) : 12;
  const tab = ['income', 'balance', 'cashflow'].includes(params.get('tab') ?? '') ? params.get('tab')! : 'income';
  const [attempt, setAttempt] = useState(0);
  const key = JSON.stringify([ticker, basis, limit, tab, attempt]);
  const [result, setResult] = useState<{ key: string; detail?: StockDetail; overview?: StockFinancials; table?: StockFinancials; error?: string }>();
  const current = result;
  const pending = result?.key !== key;
  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      for (let retry = 0; retry < 2; retry++) {
        try {
          const detail = await fetchStock(ticker, controller.signal);
          const [overview, table] = await Promise.all([
            fetchStockFinancials(ticker, 'overview', basis, limit, detail.release.release_id, controller.signal),
            fetchStockFinancials(ticker, tab, basis, limit, detail.release.release_id, controller.signal),
          ]);
          if (!controller.signal.aborted) setResult({ key, detail, overview, table });
          return;
        } catch (e) {
          const code = (e as { response?: { status?: number } }).response?.status;
          if (code === 409 && retry === 0 && !controller.signal.aborted) continue;
          if (!controller.signal.aborted) setResult({ key, error: apiErrorMessage(e) });
          return;
        }
      }
    }
    void load();
    return () => controller.abort();
  }, [key, ticker, basis, limit, tab]);
  const update = (name: string, value: string) => { const next = new URLSearchParams(params); next.set(name, value); setParams(next); };
  const co = current?.detail?.company;
  const overview = current?.overview;
  return <div className="stock-page"><nav className="stock-breadcrumb"><Link to="/stock">个股财务</Link><span>／ {ticker}</span><Link to={'/screen?q='+encodeURIComponent(ticker ?? '')}>估值覆盖表</Link></nav>
    <Search submit={q => navigate(`/stock?q=${encodeURIComponent(q)}`)} />
    {current?.error ? <div className="stock-message" role="alert">{current.error} <button onClick={() => setAttempt(attempt + 1)}>重试</button></div> : !co || !overview ? <div className="stock-loading" role="status">正在读取公司财务与季度图表…</div> : <>
      <header className="stock-company-header"><div><h1>{co.name} <small>{co.ticker}</small> <WatchButton key={co.ticker} ticker={co.ticker} /></h1><p>申万：{co.industry ?? '未关联'}{co.financial ? ' · 金融企业，仅作事实阅读' : ''}</p>
        <p>最新正式报告期：<strong>{reportLabel(co.latest_report_period)}</strong>{co.financial_status !== 'available' && <span> · {STATE[co.financial_status] ?? co.financial_status}</span>}</p></div>
        <div className="stock-price"><span>未复权收盘价</span><strong>{co.stock_price === null ? '—' : `${number(co.stock_price)?.toFixed(2)}元`}</strong><small>交易日 {co.quote_date ?? '未知'}</small></div></header>
      <div className="stock-toolbar"><div role="group" aria-label="期间口径">{['quarter', 'ytd', 'ttm', 'annual'].map(b => <button key={b} aria-pressed={overview.basis === b} onClick={() => update('basis', b)}>{BASIS[b]}</button>)}</div>
        {basis !== 'annual' && <div role="group" aria-label="历史窗口">{[12, 20, 40].map(w => <button key={w} aria-pressed={limit === w} onClick={() => update('window', String(w))}>近{w}季</button>)}</div>}
        <span>当前流量：{overview.periods.at(-1)?.label ?? '无数据'} · {BASIS[overview.basis]}</span></div>
      {pending && <p role="status" className="stock-muted">正在更新口径，当前仍显示上一批完整数据…</p>}
      <div className="stock-cards">{CARDS.map(id => {
        const series = overview.cards.find(s => s.metric_id === id);
        const p = series?.points.at(-1);
        const ratio = series?.unit === 'fraction';
        return <section className="stock-card" key={id}><h2><Term termId={series?.term_id ?? undefined}>{series?.name ?? id}</Term></h2>
          <strong title={p?.value === null ? status(p, overview.status_labels) : `原值 ${p?.value ?? '未知'} ${series?.unit}`}>{format(p?.value, series?.unit)}</strong>
          <span>{series?.period_basis === 'instant' ? BASIS.instant : BASIS[overview.basis]} · {p?.period_end ?? '未知'}</span>
          <small>{p?.yoy !== null && p?.yoy !== undefined ? ratio ? `同比变化 ${displayNumber(Number(p.yoy) * 100, 2)}个百分点` : `同比 ${format(p.yoy, 'fraction')}` : p?.comparison_status === 'incomparable_base' ? `上期非正；同比变化 ${format(p.change, series?.unit)}` : '同比：缺可比组成'}</small>
          {p && <small className={p.warning ? 'stock-warning' : ''}>{status(p, overview.status_labels)}</small>}
        </section>;
      })}</div>
      <Charts key={`${ticker}-${overview.basis}-${overview.periods.length}`} data={overview} />
      <section className="stock-statements" aria-busy={pending}><h2>三表核心项目</h2><div className="stock-toolbar" role="group" aria-label="财务报表">{[['income', '利润表'], ['balance', '资产负债表'], ['cashflow', '现金流量表']].map(([id, name]) => <button key={id} aria-pressed={current.table?.view === id} onClick={() => update('tab', id)}>{name}</button>)}</div>
        {current?.table && <DeferredFinancialContent height={400}><DataTable series={current.table.series} labels={current.table.status_labels} caption={`${co.name} · ${BASIS[current.table.basis]} · 核心项目`} annual={current.table.basis === 'annual'} /></DeferredFinancialContent>}
      </section>
      <section className="stock-sources"><h2>数据与口径</h2><p>来源：TDX标准财务；金额为元、页面按亿元显示。单季优先使用合格直接值，否则以完整累计差分；TTM＝本期累计＋上年全年−上年同期累计。期末余额不做流量转换。</p>
        <p>报表范围：来源默认，未经全市场逐公司PDF认证。当前取得版本，不是严格历史PIT。图表空档与真实零分别保留，预告不当实绩；股本 {format(co.total_shares, 'share')}，基期 {co.share_date ?? '未知'}。</p>
        <p>发布版本：<code>{current.detail?.release.release_id}</code> · 信息截止 {current.detail?.release.information_as_of}。财务与研究可能不同期，新财务发布不自动重估已有研究。</p>
        <details><summary>报告来源与取得时间</summary><div className="stock-table-wrap"><table><thead><tr><th>报告期</th><th>可用时点</th><th>日期来源</th><th>源取得时间</th><th>归档摘要</th></tr></thead><tbody>{overview.reports.toReversed().map(r => <tr key={r.report_period}><td>{r.report_period}</td><td>{r.available_at ?? '未知，不阻断当前数值'}</td><td>{({ tdx: 'TDX公告日期', cninfo: '巨潮公告日期', unknown: '未知' } as Record<string, string>)[r.announcement_source] ?? r.announcement_source}</td><td>{r.source_observed_at ?? '未知'}</td><td title={r.artifact_sha256}>{r.artifact_sha256.slice(0, 12)}</td></tr>)}</tbody></table></div></details>
      </section>
      <nav className="stock-links"><Link to={`/research?q=${encodeURIComponent(co.ticker)}`}>查找公司研究与条件估值 →</Link><Link to="/">进入原生估值流程 →</Link><Link to="/knowledge">财务与估值知识库 →</Link></nav>
    </>}
  </div>;
}

export default function StockPage() {
  const { ticker } = useParams();
  return ticker ? <Company key={ticker} ticker={ticker} /> : <Directory />;
}
