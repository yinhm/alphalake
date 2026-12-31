import { Fragment, useEffect, useRef, useState } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import { apiErrorMessage, fetchScreenCatalog, fetchScreenResults } from '../api/client';
import type { ScreenCatalog, ScreenResults, ScreenRow } from '../types/screen';
import './screen.css';
import { Watchlist } from './Watchlist';

const money = (value: number | null) => value === null ? '—' : value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const percent = (value: number | null, scale = 100) => value === null ? '—' : `${money(value * scale)}%`;
const date = (value: string | null) => value ?? '未知';
const signed = (value: number | null) => value === null ? '—' : value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2, signDisplay: 'exceptZero' });
const differenceBands = [
  ['negative-large', '≤−50%'], ['negative-medium', '−50%～−20%'], ['negative-small', '−20%～0%'],
  ['flat', '0%'], ['positive-small', '0%～+20%'], ['positive-medium', '+20%～+50%'], ['positive-large', '≥+50%'],
];
function differenceBand(value: number | null, nonpositive: boolean) {
  if (value === null) return 'unavailable';
  if (nonpositive) return 'nonpositive';
  if (value <= -50) return 'negative-large';
  if (value <= -20) return 'negative-medium';
  if (value < 0) return 'negative-small';
  if (value === 0) return 'flat';
  if (value < 20) return 'positive-small';
  if (value < 50) return 'positive-medium';
  return 'positive-large';
}
const fields: Record<string, string> = {
  revenues: '营业收入', ebit: '息税前利润', bv_debt: '账面债务', cash_and_marketable_securities: '现金与有价证券',
  cross_holdings: '金融投资', minority_interests: '少数股东权益', mv_equity_listing: '挂牌市值', shares_outstanding: '总股本',
  r_and_d_expense: '研发费用', r_and_d_history: '历史研发',
};
const ranges = [
  { key: 'difference', label: '描述性价差（%）', suffix: '_pct', scale: 1 },
  { key: 'wacc', label: '初始WACC（%）', suffix: '_rate', scale: 100 },
  { key: 'growth', label: '首年收入增长（%）', suffix: '_rate', scale: 100 },
  { key: 'margin', label: '首年调整利润率（%）', suffix: '_rate', scale: 100 },
  { key: 'capital_ratio', label: '首年资金安排资本倍率（倍）', suffix: '', scale: 1 },
];
const grades = { A: '已核对', B: '代理比较', C: '待核条件', D: '无主值' };
const taskNames: Record<string, string> = {
  verify_replay: '复现差异', verify_inputs: '原生准入', review_story: '经营故事', verify_reference: '参考数据',
  verify_financing: '融资来源', verify_capital: '期后资本', review_financing: '融资条件', manual_confirmation: '人工确认',
  diagnostic: '仅诊断', not_calculated: '尚未计算',
};
const capitalReasons: Record<string, string> = {
  cash_dividend: '现金分派归属', foreign_class_proxy: '多股类代理', anchor_total_changed: '总股本变化',
  total_increase: '股本增加', total_decrease: '股本减少', share_basis_conflict: '股本口径冲突',
  different_share_period: '基期不同', share_basis_unknown: '股本待核', bonus_or_split: '送转', rights: '配股',
  other_event: '其他事件', share_chain_discontinuous: '股本记录未衔接', share_chain_ambiguous_order: '同日股本顺序不明',
};
const extraColumns = [
  ['first_year_growth_rate', '首年增长'], ['first_year_adjusted_margin_rate', '首年调整利润率'],
  ['first_year_funding_sales_to_capital', '首年资金安排资本倍率'], ['terminal_growth_rate', '永续增长'],
  ['terminal_wacc_rate', '稳态WACC'], ['terminal_pv_share_rate', '终值现值占经营价值'],
];
const primaryAssumptions = extraColumns.slice(0, 2);
const additionalAssumptions = extraColumns.slice(2);

export default function ScreenPage() {
  const [params] = useSearchParams();
  const watch = params.has('watch');
  return <>
    <nav className="watch-nav" aria-label="选股栏目">
      <Link aria-current={watch ? 'page' : undefined} to="/screen?watch">我的自选</Link>
      <Link aria-current={!watch ? 'page' : undefined} to="/screen">估值筛选</Link>
    </nav>
    {watch ? <Watchlist /> : <Results />}
  </>;
}

function Results() {
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const dataset = params.get('dataset') ?? '';
  const [attempt, setAttempt] = useState(0);
  const [catalog, setCatalog] = useState<ScreenCatalog | null>(null);
  const [catalogError, setCatalogError] = useState('');
  const [result, setResult] = useState<{ key: string; data?: ScreenResults; error?: string } | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const immediate = useRef(false);
  const [composition, setComposition] = useState<string | null>(null);
  const query = new URLSearchParams(params);
  query.delete('dataset'); query.delete('assumptions');
  const queryString = query.toString();
  const requestKey = `${dataset}?${queryString}#${attempt}`;
  const data = result?.data?.dataset.id === dataset ? result.data : undefined;
  const progress = data?.dataset.progress;
  const error = result?.key === requestKey ? result.error : undefined;
  const pending = !!dataset && result?.key !== requestKey;
  const showAssumptions = params.get('assumptions') === '1';

  useEffect(() => {
    const controller = new AbortController();
    void fetchScreenCatalog(controller.signal).then(body => {
      if (!controller.signal.aborted) { setCatalog(body); setCatalogError(''); }
    }).catch(reason => { if (!controller.signal.aborted) setCatalogError(apiErrorMessage(reason)); });
    return () => controller.abort();
  }, [attempt]);

  useEffect(() => {
    if (!dataset && catalog?.current) {
      setParams(previous => { const next = new URLSearchParams(previous); next.set('dataset', catalog.current!); return next; }, { replace: true });
    }
  }, [catalog, dataset, setParams]);

  useEffect(() => {
    if (!dataset) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      void fetchScreenResults(dataset, new URLSearchParams(queryString), controller.signal).then(body => {
        if (!controller.signal.aborted) setResult({ key: requestKey, data: body });
      }).catch(reason => {
        if (!controller.signal.aborted) setResult({ key: requestKey, error: apiErrorMessage(reason) });
      });
    }, immediate.current ? 0 : 250);
    immediate.current = false;
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [dataset, queryString, requestKey]);

  useEffect(() => {
    if (result?.key === requestKey && data && data.offset !== Number(params.get('offset') ?? 0)) {
      setParams(previous => { const next = new URLSearchParams(previous); next.set('offset', String(data.offset)); return next; }, { replace: true });
    }
  }, [data, params, setParams, requestKey, result?.key]);

  const update = (key: string, value: string | null, page = false) => {
    const next = new URLSearchParams(params);
    if (key === 'dataset') for (const filter of ['admission', 'industry', 'comparison', 'flag']) next.delete(filter);
    if (value === null || value === '') next.delete(key); else next.set(key, value);
    if (!page && key !== 'assumptions') next.delete('offset');
    setParams(next);
  };
  const toggle = (key: string, value: string) => {
    const selected = params.getAll(key);
    const next = new URLSearchParams(params); next.delete(key); next.delete('offset');
    (selected.includes(value) ? selected.filter(item => item !== value) : [...selected, value]).forEach(item => next.append(key, item));
    setParams(next);
  };
  const sort = (key: string) => {
    const next = new URLSearchParams(params);
    next.set('sort', key); next.set('direction', params.get('sort') === key && params.get('direction') !== 'desc' ? 'desc' : 'asc');
    next.delete('offset'); setParams(next);
  };
  const heading = (key: string, title: string, className = '') => {
    const active = (params.get('sort') ?? 'ticker') === key;
    const descending = params.get('direction') === 'desc';
    return <th className={className} scope="col" aria-sort={active ? descending ? 'descending' : 'ascending' : undefined}>
      <button type="button" onClick={() => sort(key)}>{title}<span aria-hidden="true"> {active ? descending ? '↓' : '↑' : '↕'}</span></button>
    </th>;
  };

  return <section className="screen-page">
    <header className="screen-header"><h1>选股</h1>
      <p>条件价值与收盘价对照 · 人民币元／股</p></header>
    <div className="screen-toolbar">
      <label>研究批次<select value={dataset} onChange={event => update('dataset', event.target.value)}>
        {!dataset && <option value="">选择已发布批次</option>}
        {dataset && !catalog?.datasets.some(item => item.id === dataset) && <option value={dataset}>{dataset}</option>}
        {catalog?.datasets.map(item => <option key={item.id} value={item.id}>{item.research_date ?? '日期未知'} · {item.title}</option>)}
      </select></label>
      <form role="search" onSubmit={event => { event.preventDefault(); immediate.current = true; setAttempt(value => value + 1); }}>
        <label>搜索公司<input type="search" value={composition ?? params.get('q') ?? ''} maxLength={160}
          onCompositionStart={e => setComposition(e.currentTarget.value)}
          onCompositionEnd={e => { setComposition(null); update('q', e.currentTarget.value); }}
          placeholder="公司名、六位代码或完整证券代码" onChange={event => composition === null ? update('q', event.target.value) : setComposition(event.target.value)} /></label>
        <button type="submit">搜索</button>
      </form>
      <button type="button" onClick={() => setParams(dataset ? { dataset } : {})}>重置筛选</button>
    </div>
    {catalogError && <div className="screen-message" role="alert">{catalogError}<button onClick={() => setAttempt(value => value + 1)}>重试读取</button></div>}
    {!dataset && !catalogError && <p role="status">{catalog ? catalog.datasets.length ? '请选择已发布的研究批次。' : '尚未发布估值结果表。' : '正在读取批次…'} <Link to="/research">阅读研究报告</Link></p>}
    {error && <div className="screen-message" role="alert">{error}<button onClick={() => setAttempt(value => value + 1)}>重试读取</button></div>}
    {pending && <p role="status">{data ? '正在更新筛选；下表仍为上次已完成查询结果。' : '正在读取选股结果…'}</p>}
    {data && <>
      {progress && <div className="screen-progress" aria-label="研究覆盖进度">
        {progress.filing_count !== undefined && <div><strong>{progress.filing_count} / {data.universe_count}</strong> 原文研究
          <small>已关联年报、中报和三季报的研究</small></div>}
        <div><strong>{(progress.roles.story ?? 0) + (progress.roles.diagnostic ?? 0)} / {data.universe_count}</strong> 已计算
          <small>含历史条件和诊断，未计算 {progress.roles.pending ?? 0} 家</small></div>
        <div><strong>{(data.admission_counts.ready ?? 0) + (data.admission_counts.quote_only ?? 0) + (data.admission_counts.review ?? 0)}</strong> 本期故事主值
          <small>其中 {data.admission_counts.review ?? 0} 家待核，过期条件另列</small></div>
        {data.dataset.grades && <div><strong>{(data.dataset.grades.A ?? 0) + (data.dataset.grades.B ?? 0)}</strong> 可比较价差
          <small>其中 {data.dataset.grades.B ?? 0} 家采用股本基期代理</small></div>}
        <div><strong>{progress.native.ready ?? 0}</strong> 原生基线可计算
          <small>另有 {progress.native.requires_scope_review ?? 0} 家待分类、{progress.native.blocked_required_inputs ?? 0} 家缺输入、{progress.native.outside_product_scope ?? 0} 家范围外</small></div>
      </div>}
      {data.dataset.grades && <div className="screen-counts" aria-label="估值分级">
        {Object.entries(grades).map(([key, label]) => <span key={key}>{key} · {label} <strong>{data.dataset.grades?.[key as keyof typeof grades] ?? 0}</strong></span>)}
        <button type="button" aria-pressed={params.getAll('comparison').includes('capital_date_proxy')}
          onClick={() => toggle('comparison', 'capital_date_proxy')}>筛选代理价差</button>
        <small>D 级含 {data.admission_counts.diagnostic ?? 0} 家仅诊断、{data.admission_counts.outdated ?? 0} 家过期、{data.admission_counts.not_calculated ?? 0} 家未计算。C、D 级不参与比较。</small>
      </div>}
      <details className="screen-snapshot">
        <summary>数据与口径 · 财务基期 {date(data.dataset.financial_period)} · 研究快照不随行情更新</summary>
        <dl><div><dt>财务基期</dt><dd>{date(data.dataset.financial_period)}</dd></div>
          <div><dt>股本基期（家数）</dt><dd>{Object.entries(data.dataset.share_dates).map(([key, count]) => `${key === 'unknown' ? '未知' : key}（${count}）`).join('；')}</dd></div>
          <div><dt>报价交易日（家数）</dt><dd>{Object.entries(data.dataset.quote_dates).map(([key, count]) => `${key === 'unknown' ? '无合格报价' : key}（${count}）`).join('；')}</dd></div>
          <div><dt>财务输入信息截止</dt><dd>{date(data.dataset.information_as_of)}</dd></div>
          {progress ? <>
            <div><dt>最近研究 · 各财务期家数</dt><dd>{progress.latest} · {Object.entries(progress.research_periods).map(([p,n]) => p+'（'+n+'）').join(' / ')}</dd></div>
            <div><dt>人民币十年期国债 · 预告覆盖期</dt><dd>{progress.yield_date} · {data.dataset.guidance_hashes ? Object.keys(data.dataset.guidance_hashes).join(' / ') : progress.guidance ?? '未核'}</dd></div>
            <div><dt>宏观最新统计期 · <Link to="/macro">网页统计期</Link></dt><dd>{progress.macro ?? '未核'} · {progress.macro_page ?? '未发布'}</dd></div>
            <div><dt>维护收据 · 索引生成（UTC）</dt><dd>{progress.maintenance?.slice(0,10) ?? '未核'} · {data.dataset.built_at.slice(0,10)}</dd></div>
          </> : <div><dt>研究冻结</dt><dd>{date(data.dataset.research_frozen_at)}</dd></div>}</dl>
        <p>批次：{data.dataset.id} · {data.dataset.research_date ?? '研究日期未知'}。{data.dataset.condition_type}。此表沿冻结研究快照，财务库刷新不会自动重估；资本基期代理价差不代表预期收益。</p>
        <div className="screen-links"><Link to={data.dataset.report_url}>{progress ? '查看覆盖范围' : '阅读批次说明'}</Link>{dataset !== catalog?.current && catalog?.current && <Link to="/screen">返回当前覆盖</Link>}{data.dataset.csv_url && <a href={data.dataset.csv_url}>下载来源完整CSV</a>}</div>
      </details>
      <div className="screen-counts" aria-label="完整批次状态">
        <span>全部 <strong>{data.universe_count.toLocaleString()}</strong></span>
        {Object.entries(data.labels.admission).map(([key, title]) => <button key={key} type="button" aria-pressed={params.getAll('admission').includes(key)}
          onClick={() => toggle('admission', key)}>{title} <strong>{(data.admission_counts[key] ?? 0).toLocaleString()}</strong></button>)}
      </div>
      <div className="screen-filters">
        {(['industry', 'admission', 'flag', 'comparison'] as const).map(key => <details key={key}>
          <summary>{{ industry: '估值参考行业', admission: progress ? '研究状态' : '计算状态', flag: '审阅提示', comparison: '价格比较状态' }[key]}{params.getAll(key).length ? `（${params.getAll(key).length}）` : ''}</summary>
          <div className="screen-options">{Object.entries(data.facets[key]).sort(([a], [b]) => a.localeCompare(b)).map(([value, count]) => <label key={value}>
            <input type="checkbox" checked={params.getAll(key).includes(value)} onChange={() => toggle(key, value)} />
            {key === 'industry' ? value || '未知行业' : data.labels[key][value] ?? value}<small>{count}</small></label>)}</div>
        </details>)}
      </div>
      <details className="screen-ranges"><summary>数值范围筛选</summary>
        <form key={queryString} onSubmit={event => {
          event.preventDefault(); const form = new FormData(event.currentTarget); const next = new URLSearchParams(params);
          for (const range of ranges) for (const bound of ['min', 'max']) {
            const key = `${range.key}_${bound}${range.suffix}`; const value = String(form.get(key) ?? '').trim();
            if (value) next.set(key, String(Number(value) / range.scale)); else next.delete(key);
          }
          next.delete('offset'); setParams(next);
        }}>
          {ranges.map(range => <fieldset key={range.key}><legend>{range.label}</legend>{['min', 'max'].map(bound => {
            const key = `${range.key}_${bound}${range.suffix}`; const value = params.get(key);
            return <label key={key}>{bound === 'min' ? '下限' : '上限'}<input aria-label={`${range.label}${bound === 'min' ? '下限' : '上限'}`} name={key} type="number" step="any"
              defaultValue={value === null ? '' : Number(value) * range.scale} /></label>;
          })}</fieldset>)}<button type="submit">应用数值范围</button>
        </form>
      </details>
      {Object.keys(data.range_unknown_counts).length > 0 && <p className="screen-muted">各条件排除的未知值（重叠不相加）：{Object.entries(data.range_unknown_counts).map(([key, count]) => `${ranges.find(range => range.key === key)?.label ?? key} ${count}家`).join('；')}</p>}
      <div className="screen-table-tools"><p aria-live="polite">匹配 <strong>{data.filtered_count.toLocaleString()}</strong> 家 / 完整批次 {data.universe_count.toLocaleString()} 家</p>
        <label>排序<select value={params.get('sort') ?? 'ticker'} onChange={event => sort(event.target.value)}>
          {[['ticker','公司代码'],['value','每股价值'],['close','收盘价'],['difference','价差'], ...extraColumns, ['initial_wacc_rate','初始WACC']].map(([key,label]) => <option key={key} value={key}>{label}</option>)}
        </select></label>
        <button type="button" onClick={() => sort(params.get('sort') ?? 'ticker')}>{params.get('direction') === 'desc' ? '降序 ↓' : '升序 ↑'}</button>
        <label className="screen-show-more"><input type="checkbox" checked={showAssumptions} onChange={event => update('assumptions', event.target.checked ? '1' : null)} /> 显示更多假设</label>
        <label>每页<select value={params.get('limit') ?? '50'} onChange={event => update('limit', event.target.value)}>{[25, 50, 100].map(value => <option key={value}>{value}</option>)}</select></label>
      </div>
      <div className="screen-difference-legend" aria-label="价差底色说明"><span>价差底色</span>{differenceBands.map(([band, label]) => <span key={band} className={`screen-gap-${band}`}>{label}</span>)}<span className="screen-gap-nonpositive">权益非正</span><span className="screen-gap-unavailable">未比较</span></div>
      <p className="screen-muted screen-difference-note">{progress && '仅使用已登记的故事条件。待复核值沿原假设，需重研或仅诊断的金额见详情。未核对股本和报价可比性时不显示价差。'}每股差额＝条件价值－收盘价；百分比沿已保存结果。底色只表示数值区间，不代表预期收益或置信度；默认比较为资本基期代理。悬浮查看完整内容，点击行内＋展开。</p>
      {data.issues.map((item, index) => <p key={index} role="status">{item.message}</p>)}
      {!data.rows.length ? <p className="screen-message" role="status">没有匹配的公司，请调整或重置筛选条件。</p> : <div className="screen-scroll" tabIndex={0} role="region" aria-busy={pending} aria-label="选股结果表" data-more={showAssumptions}>
        <table><caption className="sr-only">冻结批次条件估值。表头按钮可排序；金额为人民币元每股，非实时行情。</caption>
          <thead><tr>{heading('ticker', '公司／代码', 'screen-company')}<th scope="col" className="screen-industry">估值参考行业</th><th scope="col" className="screen-status">{progress ? '研究状态' : '计算状态'}</th>{progress && <th className="screen-period">研究基期</th>}
            {heading('value', progress ? '故事值／股' : '每股条件价值', 'screen-value')}{heading('close', '来源收盘价')}<th className="screen-amount" scope="col" title="每股条件价值减来源收盘价；仅在来源已允许比较时显示">每股差额</th>{heading('difference', '描述性价差')}
            {primaryAssumptions.map(([key, title]) => <Fragment key={key}>{heading(key, title, 'screen-assumption')}</Fragment>)}{heading('initial_wacc_rate', '初始WACC', 'screen-wacc')}
            <th scope="col" className="screen-review">审阅提示</th>{showAssumptions && additionalAssumptions.map(([key, title]) => <Fragment key={key}>{heading(key, title, 'screen-more')}</Fragment>)}</tr></thead>
          <tbody>{data.rows.map(row => {
            const nonpositive = row.condition_value_cny_per_share !== null && row.condition_value_cny_per_share <= 0;
            const comparable = row.comparison_display_status === 'capital_date_proxy' && row.descriptive_difference_pct !== null
              && row.condition_value_cny_per_share !== null && row.close_cny !== null && row.close_cny > 0;
            const difference = comparable ? row.descriptive_difference_pct : null;
            const amount = comparable ? row.condition_value_cny_per_share! - row.close_cny! : null;
            const gapClass = `screen-number screen-gap-${differenceBand(difference, nonpositive)}`;
            const comparison = `${data.labels.comparison[row.comparison_display_status] ?? '不支持的比较状态'}：${row.comparison_display_reason}${nonpositive ? '；条件权益非正，不代表股票可交易的负价格或确定亏损。' : ''}`;
            const reviews = row.review_flags.map(flag => data.labels.flag[flag]);
            if (row.capital_path && row.capital_path.cumulative_fcff < 0) reviews.push('预测期累计 FCFF 为负');
            const review = reviews.join('；');
            const quote = `收盘交易日：${date(row.close_date)}${row.close_date && row.close_date < Object.keys(data.dataset.quote_dates).filter(key => key !== 'unknown').sort().at(-1)! ? ' · 较旧报价' : ''}`;
            return <Fragment key={row.ticker}><tr>
            <td className="screen-company"><div className="screen-company-heading"><small title={row.ticker}><Link title={`${row.name}研究与条件估值`} aria-label={`${row.name}研究`} to={row.url} state={{ screenReturn: location.pathname + location.search }}>{row.ticker}</Link></small><Link title={`${row.name} · ${row.ticker} · 个股财务`} to={`/stock/${row.ticker}`}>{row.name}</Link>
              <button type="button" aria-label={`详情${expanded === row.ticker ? ' −' : ' ＋'}`} title={expanded === row.ticker ? '收起详情' : '展开完整数据与适用边界'} aria-expanded={expanded === row.ticker} onClick={() => setExpanded(expanded === row.ticker ? null : row.ticker)}>{expanded === row.ticker ? '−' : '＋'}</button></div></td>
            <td className="screen-industry"><span className="screen-ellipsis" title={row.reference_industry ?? '未知'}>{row.reference_industry ?? '未知'}</span></td><td className="screen-status" data-state={row.admission} title={`${data.labels.admission[row.admission]}：${row.reason}`}>{row.grade ? row.grade+' '+(row.grade === 'D' ? data.labels.admission[row.admission] : grades[row.grade]) : data.labels.admission[row.admission]}</td>
            {progress && <td className="screen-period" title={`研究日期 ${row.research?.date} · ${row.reason}`}>{row.financial_period}</td>}
            <td className={`screen-number screen-value ${nonpositive ? 'screen-caution' : ''}`} title={`每股条件价值：${money(row.condition_value_cny_per_share)} 元${nonpositive ? '；条件权益非正' : ''}`}>{money(row.condition_value_cny_per_share)}</td>
            <td className="screen-number" title={quote}>{money(row.close_cny)}{quote.includes('较旧报价') && <span className="screen-old-quote" aria-label="较旧报价">旧</span>}</td>
            <td className={gapClass + " screen-amount"} title={`每股差额：${signed(amount)} 元；${comparison}`}>{signed(amount)}</td>
            <td className={gapClass} title={comparison}>{difference === null ? <span className="screen-ellipsis">{data.labels.comparison[row.comparison_display_status] ?? '未比较'}</span> : `${signed(difference)}%`}</td>
            {primaryAssumptions.map(([key]) => <td className="screen-number screen-assumption" key={key} title={row.assumption_missing_reasons[key]}>{percent(row.assumptions[key])}</td>)}
            <td className="screen-number screen-wacc" title={row.assumption_missing_reasons.initial_wacc_rate}>{percent(row.assumptions.initial_wacc_rate)}</td>
            <td className="screen-review">{review ? <button className="screen-ellipsis screen-review-summary" title={review} onClick={() => setExpanded(row.ticker)}>{reviews[0]}{reviews.length > 1 ? ` +${reviews.length - 1}` : ''}</button> : '—'}</td>
            {showAssumptions && additionalAssumptions.map(([key]) => <td className="screen-number screen-more" key={key} title={row.assumption_missing_reasons[key]}>{key === 'first_year_funding_sales_to_capital' ? money(row.assumptions[key]) : percent(row.assumptions[key])}</td>)}
          </tr>{expanded === row.ticker && <tr><td colSpan={11 + Number(!!progress) + (showAssumptions ? additionalAssumptions.length : 0)}><RowDetails row={row} data={data} amount={amount} difference={difference} /></td></tr>}</Fragment>;
          })}</tbody>
        </table>
      </div>}
      <nav className="screen-pagination" aria-label="选股分页"><button disabled={data.offset === 0} onClick={() => update('offset', String(Math.max(0, data.offset - data.limit)), true)}>上一页</button>
        <span>第 {Math.floor(data.offset / data.limit) + 1} / {Math.max(1, Math.ceil(data.filtered_count / data.limit))} 页</span>
        <button disabled={data.offset + data.limit >= data.filtered_count} onClick={() => update('offset', String(data.offset + data.limit), true)}>下一页</button></nav>
    </>}
  </section>;
}

function RowDetails({ row, data, amount, difference }: { row: ScreenRow; data: ScreenResults; amount: number | null; difference: number | null }) {
  const location = useLocation();
  const research = row.research;
  const {renewal, monitor, capital_path: capital} = row;
  const stages = research?.stages ?? data.dataset.runtime_stages;
  const facts = { 证券代码: row.ticker, 估值参考行业: row.reference_industry ?? '未知', 每股条件价值: money(row.condition_value_cny_per_share), 来源收盘价: money(row.close_cny), 每股差额: signed(amount), 描述性价差: percent(difference, 1), 报价交易日: date(row.close_date), 初始WACC: percent(row.assumptions.initial_wacc_rate),
    ...Object.fromEntries(extraColumns.map(([key, label]) => [label, key === 'first_year_funding_sales_to_capital' ? money(row.assumptions[key]) : percent(row.assumptions[key])])),
    财务基期: row.financial_period, 股本基期: date(row.share_date), 信息截止: row.information_as_of,
    ...(research ? { 研究日期: research.date, 登记时间: research.published_at, 研究原报价: money(research.source_price),
      当前财务基期: research.current_period, 预告公告日: research.notice ?? '维护窗口无记录或未核',
      原生基线仅供对照: money(research.native_value), 原生准入: ({ready:'可计算', blocked_required_inputs:'缺财务输入', requires_scope_review:'待分类', outside_product_scope:'范围外'} as Record<string,string>)[row.financial_admission ?? ''] ?? '未知',
      原生基线参考版本: data.dataset.reference_snapshot_id,
    } : { 研究冻结: row.research_frozen_at, 条件类型: row.mode ? data.dataset.condition_type : '未生成估值' }),
    参考版本: renewal ? data.dataset.reference_snapshot_id : research?.reference_id ?? data.dataset.reference_snapshot_id,
    ...(renewal ? { 原研究版本: renewal.previous_run, 原研究参考: research?.reference_id, 复算结果摘要: renewal.updated.economic_sha256 } : {}),
    计算版本: renewal?.calculation ?? stages.calculation, 原审阅版本: stages.review,
    'run ID': row.run_id, 模型文件哈希: row.model_source.sha256 };
  return <div className="screen-row-detail"><strong>{row.name} · 输入与适用边界</strong>
    <p>{data.labels.admission[row.admission]}{row.reason && ' · ' + row.reason}{row.missing_fields.length > 0 ? `：${row.missing_fields.map(key => fields[key] ?? key).join('、')}` : ''}</p>
    {renewal && <section className="screen-renewal">
      <strong>融资条件更新 · {money(renewal.original.value_per_share)} → {money(renewal.updated.value_per_share)} 元／股</strong>
      <p>依次改变无风险利率 {signed(renewal.rf_delta)}、债务成本 {signed(renewal.debt_delta)}、终值联动 {signed(renewal.terminal_delta)} 元／股。各项按显示精度取整。</p>
      <p>预测期经营路径保持原版。{renewal.debt_explicit ? '保留指定债务成本。' : '债务成本随人民币参考更新。'}
        {renewal.origin === 'native_initialization' ? '稳态沿用更新后的初始 WACC，可能同时改变再投资。' : '保留研究指定的稳态 WACC。'}永续增长按原模型上限约束。</p>
      <dl>{([['risk_free','无风险利率'],['pretax_debt_cost','税前债务成本'],['wacc','初始 WACC'],
        ['terminal_growth','永续增长'],['terminal_wacc','稳态 WACC'],['terminal_roic','稳态 ROIC']] as const).map(([key,label]) =>
          <div key={key}><dt>{label}</dt><dd>{percent(renewal.original[key])} → {percent(renewal.updated[key])}</dd></div>)}</dl>
      <Link to={'/screen?dataset='+data.dataset.story_base+'&q='+encodeURIComponent(row.ticker)}>对照原故事版本</Link>
    </section>}
    {capital && <section className="screen-capital">
      <strong>{row.grade === 'D' ? '历史或诊断路径，不作主值' : '研究条件'} · 投入与现金流（百万元）</strong>
      <p>首年税后经营利润 {money(capital.first_nopat)}，减净投入 {money(capital.first_net)}，剩余 FCFF {money(capital.first_fcff)}。
        {capital.first_research === null ? '研发投入未拆分。' :
          <>净投入已含净研发 {money(capital.first_research)}，非研发余量 {money(capital.first_other)}。</>}</p>
      <p>{capital.years} 年累计投入 {money(capital.invested)}，释放 {money(capital.released)}，净额 {money(capital.net)}，累计 FCFF {money(capital.cumulative_fcff)}。
        {capital.trough_year === null ? '各年末累计 FCFF 均非负。' :
          <>第 {capital.trough_year} 年末累计 FCFF 缺口最大，为 {money(capital.cumulative_shortfall)}。未计期初资金和融资。</>}</p>
      {capital.cumulative_fcff < 0 && <p className="screen-caution">预测期累计 FCFF 为负。请核对资金来源、稳态投入回落依据和终值依赖。</p>}
      {renewal && <p>预测期 FCFF 现值 {money(renewal.updated.pv_fcff)}，终值现值 {money(renewal.updated.pv_terminal)}。
        {renewal.updated.pv_terminal + renewal.updated.pv_fcff <= 0
          ? '经营价值非正，终值占比不宜解读。'
          : renewal.updated.pv_fcff < 0 && '预测期折现后为负，经营价值依赖终值抵补。'}</p>}
      <p>末年净投入 {money(capital.last_net)}。{renewal
        ? <>融资复算后稳态净投入 {money(renewal.updated.terminal_reinvestment)}，稳态 FCFF {money(renewal.updated.terminal_fcff)}。</>
        : <>原研究切换稳态资本规则对 FCFF 的影响 {signed(capital.terminal_rule_effect)}。</>}</p>
    </section>}
    {monitor && <>
      <p>复核事项 · {monitor.tasks.map(k => taskNames[k] ?? k).join('、')}。{monitor.reasons.map(k => capitalReasons[k] ?? k).join('、')}</p>
      <p>区间股数净变化 {monitor.net_shares?.toLocaleString('zh-CN') ?? '待核'} 股
        {monitor.cash !== null && ' · 每股派息 '+monitor.cash.toFixed(4)+' 元，归属待核，未抵扣估值'}
        {monitor.foreign_classes?.length ? ' · '+monitor.foreign_classes.map(k => k === 'listed_h_shares' ? 'H 股' : k === 'listed_b_shares' ? 'B 股' : k).join('、') : ''}</p>
      <p>预告公告日 · {Object.entries(monitor.notices).map(([period, day]) => period+' 期 '+(day ?? '窗口未见')).join(' ／ ')}</p>
    </>}
    {research && <>
      <p>{research.summary}</p>
      {research.counterevidence && <p>可能推翻故事的证据 · {research.counterevidence}</p>}
      {renewal && <p>以下附件和情景均来自原研究，未随融资条件重算。</p>}
      <div className="screen-links">
        <Link to={row.url}>公司故事</Link>
        {research.filing_id && <Link to={'/research/' + research.filing_id}>三期原文研究</Link>}
        <Link to={'/research?q='+encodeURIComponent(row.ticker)}>相关研究</Link>
        {Object.entries({story:'经营依据', request:'年度输入', result:'计算结果', review:'现金流核对'}).map(([key,title]) =>
          research.files[key] && <a key={key} href={`/api/research/${row.report_id}/files/${research.files[key]}?download=true`}>{title} ↓</a>)}
      </div>
      {Object.keys(research.scenarios).length > 0 && <p>原研究情景对照（元／股，仅供分析） · {Object.entries(research.scenarios).map(([key,v]) => key+' '+money(v)).join(' ／ ')}</p>}
      {research.archived_value !== null && <p><b>{row.mode === 'diagnostic' ? '仅诊断' : '历史故事值'} · {money(research.archived_value)} 元／股</b>，不参与主估值比较。</p>}
      {research.reasons.length > 0 && <p>复核依据 · {research.reasons.join('；')}</p>}
      <p>{research.limitations.join('；')}</p>
      <div className="screen-links">
        {research.previous_id && <Link to={'/research/'+research.previous_id}>报告前版</Link>}
        {research.history.filter(item => item.id !== research.previous_id).map(item => <Link key={item.id} to={'/research/'+item.id}>{item.period} · {item.date} 版</Link>)}
      </div>
    </>}
    <p>{row.comparison_display_reason}</p>
    {row.review_flags.length > 0 && <ul>{row.review_flags.map(flag => <li key={flag}>{data.labels.flag[flag]}</li>)}</ul>}
    {Object.entries(row.assumption_missing_reasons).length > 0 && <p>假设缺项：{Object.entries(row.assumption_missing_reasons).map(([key, reason]) => `${key === 'initial_wacc_rate' ? '初始WACC' : extraColumns.find(([id]) => id === key)?.[1] ?? key}：${reason}`).join('；')}</p>}
    <dl>{Object.entries(facts).map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value ?? '未记录'}</dd></div>)}</dl>
    <p>原价格比较状态：{data.labels.comparison[row.price_comparison_status] ?? row.price_comparison_status}。{row.price_comparison_reason}</p>
    <Link to={row.url} state={{ screenReturn: location.pathname + location.search }}>阅读完整研究报告 →</Link>
  </div>;
}
