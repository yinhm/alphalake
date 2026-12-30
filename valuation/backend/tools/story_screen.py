"""离线核对公司经营研究与发布快照，构建固定覆盖池的选股索引。"""
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
from decimal import Decimal
import json
import math
import sqlite3

from engine.data_dictionary import CompanyValuationInput
from data_sources.paths import workspace_path
from data_sources.research_reports import archive_symbols, catalog, file_digest, source_manifest, read_report, verified_file
from data_sources.us_cn_hk_db import input_contexts
from data_sources.valuation_results import ASSUMPTIONS, CONTRACT, load_dataset, read_json
from tools.initial_coverage_report import model_review_flags
from tools.valuation_results import checked, digest_value, number, publish_projection, registered_json


def candidates(seed):
    """只认已审核批次及显式登记的修订，普通笔记和旧全市场批次不参与晋级。"""
    pool = defaultdict(list)
    bindings = workspace_path('derived', 'coverage-universe', 'story-bindings.json')
    frozen = read_json(bindings)[0]
    for ticker, row in seed.items():
        report = read_report(row['report_id'])
        checked(report.tickers == [ticker] and report.kind == 'initial_coverage'
                and report.financial_period.isoformat() == row['financial_period']
                and (report.status == 'complete') == (row['admission'] == 'ready'),
                '批次和报告不一致：' + ticker)
        pool[ticker].append((report, None))
    for entry in catalog(limit=None)['reports']:
        report = read_report(entry['id'])
        if (report.status == 'archived' or report.kind not in ('research_note', 'initial_coverage')
                or len(report.tickers) != 1 or report.tickers[0] not in seed):
            continue
        ticker = report.tickers[0]
        if report.id == seed[ticker]['report_id']:
            continue
        files = {f.id: f for f in report.files}
        checked(not {'screen-pending', 'screen-story'} <= files.keys(), '研究用途冲突：' + report.id)
        if 'screen-story' in files:
            spec, _ = registered_json(report, 'screen-story')
            checked(spec['contract'] == 'screen-story-v1' and spec['period'] == report.financial_period.isoformat()
                    and spec['story_sha256'] == files[spec['story']].sha256
                    and spec['request_sha256'] == files[spec['request']].sha256
                    and spec['result_sha256'] == files[spec['result']].sha256
                    and all(isinstance(spec[k], str) and spec[k].strip() for k in ('thesis','counterevidence')),
                    '公司证据、反证或运行绑定不完整：' + report.id)
        elif 'screen-pending' in files:
            spec, _ = registered_json(report, 'screen-pending')
            checked(spec['contract'] == 'screen-pending-v1' and spec['ticker'] == ticker
                    and spec['period'] == report.financial_period.isoformat()
                    and spec['role'] == 'pending' and not report.run_ids and report.status == 'partial'
                    and spec.get('filing_id') and spec['thesis'].strip() and spec['counterevidence'].strip(),
                    '未计算研究登记不完整：' + report.id)
        elif report.id in frozen:
            binding = frozen.pop(report.id)
            checked(binding['manifest_sha256'] == source_manifest(report), '历史登记已变化：' + report.id)
            spec = binding['spec']
        else:
            continue
        if spec.get('filing_id'):
            filing = read_report(spec['filing_id'])
            checked(filing.tickers == [ticker] and filing.financial_period == report.financial_period
                    and filing.status == 'complete' and filing.information_as_of and report.information_as_of
                    and filing.information_as_of <= report.information_as_of
                    and source_manifest(filing) == spec['filing_sha256'],
                    '原文研究与证券或基期不符：' + report.id)
            verified_file(filing, filing.report_file)
            evidence, _ = registered_json(filing, 'evidence')
            checked(evidence.get('ticker') == ticker and all(
                evidence.get('documents', {}).get(k, {}).get('pages') for k in ('FY', 'H1', 'Q3')),
                '缺原文定位：' + report.id)
        if 'screen-pending' not in files:
            checked(spec['role'] in ('story', 'diagnostic') and spec['ticker'] == ticker
                    and spec['run_id'] in report.run_ids and all(spec[key] in files for key in
                        ('story','request','review','result','receipt')), '无效研究声明：' + report.id)
        checked(report.financial_period and report.information_as_of and report.research_date
                and report.share_date and (spec['role'] != 'story' or report.status == 'complete'),
                '研究登记不完整：' + report.id)
        if report.previous_id:
            checked(read_report(report.previous_id).tickers == [ticker], '前版证券不匹配')
        pool[ticker].append((report, spec))
    checked(not frozen, '已有修订缺失，不能回退历史版：' + ','.join(frozen))
    return pool


def rank(item):
    report = item[0]
    return report.financial_period, report.information_as_of, report.published_at


def validate_path(ticker, period, request, result, review):
    inputs = result['inputs']
    ttm = inputs['prepared_ttm']
    actual = CompanyValuationInput.model_validate(request['inputs']).model_dump(mode='json')
    requested = actual['prepared_ttm']
    # 原生响应以本次计算的 WACC 更新派生指标，不能继承请求中上次的指标。
    actual = {**actual, 'company_metrics': {**actual['company_metrics'], 'cost_of_capital': result['cost_of_capital']['wacc']}}
    checked(result['ticker'] == inputs['ticker'] == review['ticker'] == ticker
            and inputs['reporting_currency'] == 'CNY' and inputs['stock_price_currency'] == 'CNY' and ttm['period_end'] == period
            and datetime.fromisoformat(ttm['information_as_of']) == datetime.fromisoformat(requested['information_as_of'])
            and inputs == {**actual, 'prepared_ttm': {**requested, 'information_as_of': ttm['information_as_of']}},
            ticker + '：实际请求、证券、币种或财务基期不符')
    va = inputs['valuation_assumptions']
    years = va['projection_years']
    path, forecast = va['annual_forecast'], review['forecast']
    capital = va['annual_net_reinvestment'] or va['annual_sales_to_capital']
    checked(years > 0 and path and capital and len(path) == len(capital) == len(forecast) == years,
            ticker + '：缺完整年度经营路径')
    dcf = result['dcf']
    checked(len(dcf['fcff_projections']) == len(dcf['revenue_projections']) == len(dcf['reinvestment_projections']) == years
            and review['terminal']['growth'] == dcf['terminal_growth']
            and review['terminal']['wacc'] == dcf['terminal_wacc'], ticker + '：预测或终值不匹配')
    for i, (plan, row) in enumerate(zip(path, forecast)):
        checked(row['year'] == i + 1 and all(math.isclose(number(a), number(b), abs_tol=1e-9) for a,b in (
            (plan['growth'], row['growth']), (plan['margin'], row['adjusted_operating_margin']),
            (plan['tax'], row['tax_base_rate']), (row['fcff_million_cny'], dcf['fcff_projections'][i]),
            (row['revenue_million_cny'], dcf['revenue_projections'][i]),
            (row['reinvestment_million_cny'], dcf['reinvestment_projections'][i]))),
            f'{ticker}：第{i+1}年条件与复核不符')
    checked(number(result['final']['value_per_share']) is not None, ticker + '：缺每股值')


def model(report, spec, seed):
    ticker = report.tickers[0]
    files = {f.id: f for f in report.files}
    if spec is None:
        prefix = 'main-' if 'main-result' in files else ''
        spec = dict(role='story' if seed['admission'] == 'ready' else 'diagnostic',
                    run_id=report.run_ids[0], result=prefix+'result', review=prefix+'review',
                    receipt='delivery-summary' if prefix else 'delivery', request=prefix+'request', story='judgment' if prefix else 'assumptions')
    _, story_file = verified_file(report, spec['story'])
    checked(len(story_file) > 0 and len({spec[k] for k in ('story','request','review','result','receipt')}) == 5,
            '故事或附件不完整：' + report.id)
    result, source = registered_json(report, spec['result'])
    request, _ = registered_json(report, spec['request'])
    review, _ = registered_json(report, spec['review'])
    validate_path(ticker, report.financial_period.isoformat(), request, result, review)
    checked(datetime.fromisoformat(result['inputs']['prepared_ttm']['information_as_of']) <= report.information_as_of,
            report.id + '：模型信息晚于研究截止')
    value = result['final']['value_per_share']
    run = spec['run_id']
    if report.id == seed['report_id'] and spec['role'] == 'story':
        checked(seed['model_source']['sha256'] == source.sha256 and seed['run_id'] == run
                and seed['condition_value_cny_per_share'] == value, ticker + '：已审结果发生变化')
    if 'root-review' in files:
        approval, _ = registered_json(report, 'root-review')
        checked(approval['reviewed'] and approval['ticker'] == ticker and approval['result_sha256'] == source.sha256
                and approval.get('report_status', report.status) == report.status, report.id + '：审核不匹配')
    delivery, _ = registered_json(report, spec['receipt'])
    if 'protocol' in delivery:
        stages = delivery['protocol']['runtime']['stages']
        checked(delivery['run_id'] == run and any(r['ticker'] == ticker
                and r['scenarios']['user_explicit']['value_per_share'] == value for r in delivery['results']), report.id)
    elif 'runs' in delivery:
        checked(delivery['runs']['main'] == run, report.id)
        stages = delivery['runtime']
    else:
        checked(delivery['main_run_id'] == run and delivery['main_per_share'] == value, report.id)
        stages = dict(calculation=delivery['engine_commit'])
    scenarios = {}
    for label, default, evidence in [('经营承压','operating-stress-result','evidence-3'),
                                      ('风险上移','risk-plus-100bp-result','evidence-6')]:
        key = default if default in files else evidence
        if key not in files or (key == evidence and files[key].label != label + ' · 计算结果'):
            continue
        scenario, _ = registered_json(report, key)
        checked(scenario['ticker'] == ticker and scenario['inputs']['prepared_ttm']['period_end']
                == report.financial_period.isoformat(), '情景身份或期间不一致：'+ticker)
        scenarios[label] = number(scenario['final']['value_per_share'])
    first, terminal = review['forecast'][0], review['terminal']
    assumptions = dict(initial_wacc_rate=result['cost_of_capital']['wacc'], first_year_growth_rate=first['growth'],
        first_year_adjusted_margin_rate=first['adjusted_operating_margin'],
        first_year_funding_sales_to_capital=first['capital_funding'].get('sales_to_capital'),
        terminal_growth_rate=terminal['growth'], terminal_wacc_rate=terminal['wacc'],
        terminal_pv_share_rate=terminal['value_share'])
    return dict(scenarios=scenarios, files={k:spec[k] for k in ('story','request','result','review')},
        role=spec['role'], value=value, run_id=run, stages=stages, reference=result['reference_snapshot'],
        assumptions=assumptions, facts=result['inputs']['prepared_ttm']['financials'],
        risk_free=result['inputs']['macro_inputs']['risk_free_rate'],
        industry=result['inputs']['industry_data']['industry_name'], source=dict(path=source.path, sha256=source.sha256),
        flags=model_review_flags(dict(admission='ready', request=request, response=result, review=review)))


def releases(rows):
    return {r['dataset']: r['sha256'] for r in rows}


def signals():
    latest = defaultdict(str)
    info = {}
    pointer = workspace_path('derived', 'daily-maintenance', 'current.json')
    if pointer.exists():
        root = workspace_path(read_json(pointer)[0]['run']).resolve()
        checked(root.is_relative_to(pointer.parent.resolve()), '维护收据越界')
        info['maintenance'] = read_json(root/'completion.json')[0]['finished_at']
        if (root/'guidance-verified.json').is_file():
            data, _ = read_json(root/'guidance-verified.json')
            checked(data['contract_version'] == 'earnings-guidance-context-v1', '预告契约不匹配')
            info['guidance'] = data['period']
            for item in data['observations']:
                t = archive_symbols(item['ticker'])
                latest[t] = max(latest[t], item.get('announcement_date') or '')
        if (root/'macro-final.json').is_file():
            data, _ = read_json(root/'macro-final.json')
            info['macro'] = max((r['period_end'] for r in data['observations']), default=None)
    from data_sources.macro_pages import catalog
    data = catalog()
    if data['current_id']:
        info['macro_page'] = next((p['latest_statistical_period'] for p in data['publications']
                                   if p['id'] == data['current_id']), None)
    return latest, info


def freshness(period, facts, current, notice, cutoff, changed):
    stale, review = {}, {}
    if current['period'] > period and current['ttm']:
        stale['new_report'] = '已有更新财报'
    elif current['period'] != period or not current['ttm']:
        review['financial_unverified'] = '当前同口径财务不可核'
    else:
        differences = [k for k, v in current['ttm'].items() if facts.get(k) != v]
        if differences:
            stale['revised_inputs'] = '同期间输入变化：' + '、'.join(differences)
    if facts.get('shares_outstanding') is None or facts.get('shares_outstanding') != current['ttm'].get('shares_outstanding'):
        review['share_basis'] = '股本变化或未知，未衔接'
    if notice and notice >= cutoff:
        review['guidance'] = '同日或更新预告 ' + notice
    review.update(changed)
    if current['admission'] != 'ready':
        review['native_blocked'] = '当前原生输入未准入'
    reasons = {**stale, **review}
    return ('outdated' if stale else 'review' if review else 'ready'), reasons


def build_row(seed, versions, current, notice, meta):
    ordered = sorted(versions, key=rank, reverse=True)
    report, spec = ordered[0]
    checked(len(ordered) == 1 or rank(ordered[0]) != rank(ordered[1]), '同时间研究冲突：' + report.id)
    period = report.financial_period.isoformat()
    ticker = seed['ticker']
    verified_file(report, report.report_file)
    checked(report.run_ids or (spec and spec['role'] == 'pending') or (spec is None and seed['admission']=='blocked_required_inputs'), report.id + '：缺运行')
    m = model(report, spec, seed) if report.run_ids else None
    role = m['role'] if m else 'pending'
    status = 'diagnostic' if m else 'not_calculated'
    reasons = {}
    quote = current['market'].get('quote') or {}
    price = float(quote['close']) if quote.get('close') is not None else None
    checked(price is None or (number(price) > 0 and quote['adjustment'] == 'unadjusted'
            and quote['trade_date'] <= meta['information_as_of'][:10]), '行情不合格：' + ticker)
    if role == 'story':
        changed = {}
        if releases(m['reference']['releases']) != meta['releases']:
            changed['reference_release'] = '行业或国家参考来源变化'
        if m['risk_free'] != meta['native_rf']:
            changed['risk_free'] = f"研究无风险利率 {m['risk_free']:.3%}，当前人民币参考 {meta['native_rf']:.3%}"
        if m['reference']['model_reference_hashes'] != meta['model_reference_hashes']:
            changed['model_reference'] = '模型参考来源变化'
        if m['stages'].get('calculation') != meta['runtime_stages']['calculation']:
            changed['calculation'] = '计算版本变化或不可直接比对'
        status, reasons = freshness(period, m['facts'], current, notice,
            report.information_as_of.astimezone(timezone(timedelta(hours=8))).date().isoformat(), changed)
        if status == 'ready' and not price:
            status, reasons = 'review', {'quote': '无合格收盘价'}
        if status == 'ready' and quote['trade_date'] > report.information_as_of.astimezone(timezone(timedelta(hours=8))).date().isoformat():
            status = 'quote_only'
    main = role == 'story' and status != 'outdated'
    value = m['value'] if main else None
    assumptions = m['assumptions'] if main else dict.fromkeys(ASSUMPTIONS)
    reason = '；'.join(reasons.values()) or (report.summary if spec else seed['reason'])
    # 跨时点价差需要对这份研究与具体报价的资本范围另行核验。
    comparison = 'not_compared' if main else 'not_calculated'
    comparison_reason = '最新收盘仅供参照，未核对期后资本及股类' if main else '无本期故事主估值'
    if not price:
        comparison, comparison_reason = 'missing_price', '当前快照无合格收盘价'
    gap = None
    if main and status in ('ready','quote_only') and price and spec and spec.get('comparison'):
        proof, _ = registered_json(report, spec['comparison'])
        if (proof.get('ticker') == ticker and proof.get('run_id') == m['run_id']
                and proof.get('quote_date') == quote['trade_date'] and proof.get('close') == price
                and proof.get('share_date') == report.share_date.isoformat()
                and proof.get('status') == 'capital_date_proxy' and proof.get('reason')):
            gap = (value / price - 1) * 100
            comparison, comparison_reason = 'capital_date_proxy', proof['reason']
    return dict(ticker=ticker, name=current['name'], reference_industry=m['industry'] if m else seed['reference_industry'],
        admission=status, financial_admission=current['admission'], missing_fields=current['missing_fields'],
        reason=reason, report_id=report.id, url='/research/'+report.id, mode=role,
        condition_value_cny_per_share=value, close_cny=price, close_date=quote.get('trade_date'),
        descriptive_difference_pct=gap, price_comparison_status=comparison, price_comparison_reason=comparison_reason,
        comparison_display_status=comparison, comparison_display_reason=comparison_reason,
        financial_period=period, share_date=report.share_date.isoformat() if report.share_date else None,
        information_as_of=report.information_as_of.isoformat(), research_frozen_at=None,
        run_id=m['run_id'] if m else None, assumptions=assumptions,
        assumption_missing_reasons={k:'未供主条件或该项不适用' for k,v in assumptions.items() if v is None},
        review_flags=m['flags'] if m else [], model_source=m['source'] if m else dict(path=None,sha256=None),
        research=dict(filing_id=spec.get('filing_id') if spec else None, files=m['files'] if m else {}, scenarios=m['scenarios'] if m else {},
            summary=spec.get('thesis', report.summary) if spec else report.summary,
            counterevidence=spec.get('counterevidence') if spec else None, date=report.research_date.isoformat(),
            published_at=report.published_at.isoformat(), previous_id=report.previous_id,
            history=[dict(id=r.id, period=r.financial_period.isoformat(), date=r.research_date.isoformat())
                     for r,_ in ordered[1:]], limitations=report.limitations,
            stages=m['stages'] if m else {}, reference_id=m['reference']['id'] if m else None,
            source_price=m['facts'].get('stock_price_reporting') if m else None,
            archived_value=m['value'] if m and not main else None, native_value=current['value'],
            notice=notice or None, reasons=list(reasons.values()), current_period=current['period'])), list(reasons)


def native(scope):
    db = workspace_path('valuation.sqlite')
    receipt = workspace_path('derived','system-delivery','valuation.sqlite.delivery.json')
    delivery, digest = read_json(receipt, 256*1024*1024)
    checked(delivery['contract']=='alphalake-native-delivery-v2' and file_digest(db)==delivery['published_sha256'],
            '原生发布收据与快照不匹配')
    rows = {r['ticker']:dict(admission=r['admission'], missing_fields=r['missing_fields'],
            value=(r['final'] or {}).get('value_per_share')) for r in delivery['check']['results'] if r['ticker'] in scope}
    checked(rows.keys()==scope.keys(), '覆盖范围与原生发布不一致')
    with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as conn:
        conn.row_factory = sqlite3.Row
        metadata = dict(conn.execute("SELECT key,value FROM metadata WHERE key IN ('information_as_of','reference_snapshot_id','report_period')"))
        for context in input_contexts(conn):
            ticker = context['ticker']
            if ticker in rows:
                checked(context['instrument_id']==scope[ticker] and context['report_period']==metadata['report_period'],
                        '证券身份或基期冲突：' + ticker)
                rows[ticker].update(market=context['market'], period=context['report_period'])
        for r in conn.execute('SELECT c.company_name,c.ticker AS code,t.* FROM companies c LEFT JOIN financials_ttm t USING(ticker)'):
            if r['code'] in rows:
                rows[r['code']].update(name=r['company_name'], ttm={k:r[k] for k in r.keys()
                    if k not in ('company_name','code','ticker')} if r['ticker'] else {})
        packet = json.loads(conn.execute('SELECT packet_json FROM reference_wacc').fetchone()[0])
        curve, = [r for r in packet['yield_curve'] if r['currency']=='CNY' and r['tenor_months']==120]
        spread, = [r for r in packet['country_risk'] if r['subject_code']=='CN' and r['metric_code']=='sovereign_default_spread']
        metadata['yield_date'] = curve['observation_date']
        metadata['native_rf'] = float(Decimal(curve['value']) - Decimal(spread['value']))
        metadata['model_reference_hashes'] = json.loads(conn.execute(
            "SELECT value FROM metadata WHERE key='reference_header'").fetchone()[0])['model_reference_hashes']
        metadata['releases'] = releases(conn.execute('SELECT dataset,sha256 FROM reference_release'))
    metadata.update(sqlite_sha256=delivery['published_sha256'],runtime_stages=delivery['runtime_identity']['stages'])
    return rows, metadata, digest


def projection():
    pointer = workspace_path('derived','coverage-universe','current.json')
    universe, signature = read_json(pointer)
    scope, digest = registered_json(read_report(universe['research_id']), 'scope')
    ids = {r['ticker']:r['instrument_id'] for r in scope}
    checked(digest.sha256 == universe.get('source_scope_sha256', universe['scope_sha256'])
            and file_digest(workspace_path(universe['scope_file'])) == universe['scope_sha256']
            and scope == read_json(workspace_path(universe['scope_file']))[0] and len(ids)==len(scope)==universe['formal_count']
            and len(set(ids.values())) == len(ids), '固定覆盖范围不一致')
    base, _, source = load_dataset(universe['screen_dataset_id'])
    seed = {r['ticker']:r for r in base['rows']}
    checked(seed.keys()==ids.keys() and len(seed)==len(base['rows']) and
            base['dataset']['source_report_id']==universe['research_progress_report_id'], '审核基线范围不一致')
    pool = candidates(seed)
    current, meta, receipt = native(ids)
    notices, info = signals()
    rows = []
    for t in sorted(ids):
        row, triggers = build_row(seed[t], pool[t], current[t], notices[t], meta)
        current[t]['triggers'] = triggers
        rows.append(row)
    counts = Counter(r['admission'] for r in rows)
    progress = dict(info, filing_count=sum(bool(r['research']['filing_id']) for r in rows), native=Counter(r['financial_admission'] for r in rows),
        roles=Counter(r['mode'] for r in rows), research_periods=Counter(r['financial_period'] for r in rows),
        latest=max(r['research']['date'] for r in rows), yield_date=meta.pop('yield_date'),
        approved_seed=universe['screen_dataset_id'], seed_hash=source, scope_hash=universe['scope_sha256'])
    meta.pop('releases')
    meta.pop('model_reference_hashes')
    dataset = dict(**meta, title='公司故事与估值 · 固定覆盖池', source_report_id=universe['research_id'],
        report_url=universe['report_url'], csv_url=None, research_date=progress['latest'],
        financial_period=meta['report_period'], research_frozen_at=None, company_evidence_acquired_at=None,
        share_dates=Counter(r['share_date'] or 'unknown' for r in rows),
        quote_dates=Counter(r['close_date'] or 'unknown' for r in rows),
        condition_type='故事主条件按公司独立核验；原生基线与诊断仅供对照', progress=progress,
        build_version='story-screen-v1', limitations=['研究范围与原生准入分别统计，不认证预测准确性'])
    dataset['id'] = 'stories-' + digest_value([dataset,rows])[:24]
    dataset['built_at'] = datetime.now(timezone.utc).isoformat()
    checked(file_digest(pointer)==signature and file_digest(workspace_path('derived','system-delivery',
            'valuation.sqlite.delivery.json'))==receipt, '构建期间发布版本变化')
    checked(file_digest(workspace_path('valuation.sqlite'))==meta['sqlite_sha256'], '原生数据已切换')
    return dict(contract=CONTRACT, dataset=dataset, rows=rows, universe_count=len(rows),
        admission_counts=counts, review_flag_counts=Counter(f for r in rows for f in r['review_flags']), issues=[]), current


def build(activate=False):
    body, _ = projection()
    return publish_projection(body, activate)
