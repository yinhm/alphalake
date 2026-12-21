"""复核已发布故事的原请求与人民币利率敏感性。默认只生成收据，显式候选不切换当前批次。"""
import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone, timedelta
import json
import math
from pathlib import Path
import struct
import tempfile

from data_sources.paths import workspace_path
from data_sources.stock.metrics import quarter
from data_sources.research_reports import file_digest, read_report
from data_sources.us_cn_hk_db import get_db_path
from data_sources.valuation_results import load_dataset, registry
from tools.check_native_sqlite import economic_payload
from tools.csi300_valuation import check_cashflows
from tools.evaluate_native_policy import calculate_request
from tools.publish_native_valuation import runtime_identity
from tools.story_screen import projection
from tools.operating_bridge import capital_requirements
from tools.data_health import guidance
from tools.valuation_results import atomic_json, checked, digest_value, registered_json, publish_projection


def measures(body):
    dcf = body['dcf']
    params = dcf['forecast_parameters']
    return dict(value_per_share=body['final']['value_per_share'],
                pretax_debt_cost=body['cost_of_capital']['cost_of_debt_pretax'],
                terminal_reinvestment=dcf['terminal_reinvestment'], terminal_fcff=dcf['terminal_fcff'],
                terminal_wacc_source=params['cost_of_capital_stable_override']['source'],
                terminal_growth_source=params['growth_perpetuity_rate']['source'],
                risk_free=body['inputs']['macro_inputs']['risk_free_rate'],
                wacc=body['cost_of_capital']['wacc'], terminal_wacc=dcf['terminal_wacc'],
                terminal_growth=dcf['terminal_growth'], terminal_roic=dcf['terminal_roic'],
                pv_fcff=dcf['pv_cash_flows_sum'], pv_terminal=dcf['pv_terminal_value'],
                economic_sha256=digest_value(economic_payload(body)))


def calculate(client, request, meta):
    body, detail = calculate_request(client, request, meta)
    if body is None:
        raise ValueError(str(detail['reason'])[:400])
    check_cashflows(body)
    return body


def financing_origin(report, request, source, saved):
    """原生响应中的 explicit_input 不能区分公司指定和取数时写入的融资初值。"""
    ids = ('preparation', 'conditions', 'delivery-protocol')
    if not set(ids) <= {f.id for f in report.files}:
        return dict(origin='unverified', reason='缺少同契约融资取数或条件附件')
    (prep, p), (conditions, c), (protocol, d) = [registered_json(report, k) for k in ids]
    hashes = {k: f.sha256 for k, f in zip(ids, (p, c, d))}
    ticker = saved['ticker']
    main = conditions['main']
    inputs = request['inputs']
    va = inputs['valuation_assumptions']
    key = 'cost_of_capital_stable_override'
    overrides = conditions.get('reference_overrides', {})
    terminal = 'valuation_assumptions.' + key
    credit = 'methodology_choices.kd_direct_input'
    explicit = key in main or terminal in overrides
    checked(prep['ticker'] == conditions['ticker'] == inputs['ticker'] == ticker
            and conditions['financial_period'] == inputs['prepared_ttm']['period_end']
            and prep['reference_snapshot']['id'] == saved['reference_snapshot']['id']
            and [r['sha256'] for r in protocol['requests'] if r['ticker'] == ticker] == [source.sha256]
            and all(main[k] == va[k] for k in ('annual_forecast', 'annual_net_reinvestment',
                                               'stable_growth_rate', 'roic_stable_override'))
            and (terminal not in overrides or overrides[terminal] == va[key])
            and (credit not in overrides or overrides[credit] == inputs['methodology_choices']['kd_direct_input'])
            and (key not in main or main[key] == va[key]), '公司条件、参考或原请求不一致')
    sources = prep['source_metadata']
    paths = ['macro_inputs.risk_free_rate', 'methodology_choices.kd_direct_input',
             'valuation_assumptions.' + key]
    method = inputs['methodology_choices']
    if (prep['status'] != 'prepared' or prep['overrides'] or prep['database_request'] != {'ticker': ticker}
            or protocol['override_source'] or protocol['reported_credit_policy']
            or not all(sources.get(k, '').startswith('人民币融资初值v1；') for k in paths)
            or method['cost_of_capital_approach'] != 'detailed' or method['kd_approach'] != 'direct'
            or method['wacc_level_shift_bps'] or va['debt_tax_shield'] is not None
            or set(main) - {key, 'annual_forecast', 'annual_net_reinvestment', 'research_expense_ratios',
                            'roic_stable_override', 'stable_growth_rate', 'terminal_margin'}
            or any(k in overrides for k in ('methodology_choices', 'valuation_assumptions',
                                            'macro_inputs', 'macro_inputs.risk_free_rate'))
            or (not explicit and (overrides or va[key] != saved['cost_of_capital']['wacc']))):
        return dict(origin='unverified', evidence=hashes, reason='无法确认融资初值继承或存在独立覆盖')
    return dict(origin='explicit_terminal' if explicit else 'native_initialization',
                debt_explicit=credit in overrides, evidence=hashes)


def financing_check(client, report, request, source, saved, updated, meta):
    from api.database import _initialize_native_cny_financing
    from api.routes import _get_damodaran_store
    from engine.data_dictionary import CompanyValuationInput

    evidence = financing_origin(report, request, source, saved)
    if evidence['origin'] == 'unverified':
        return evidence
    if evidence['debt_explicit']:
        return dict(evidence, status='preserved_explicit', financing_step=measures(updated),
                    debt_delta=0, terminal_delta=0)
    store = _get_damodaran_store()
    original = CompanyValuationInput.model_validate(request['inputs'])
    kd = original.methodology_choices.kd_direct_input
    prior, _ = _initialize_native_cny_financing(original, store, original.macro_inputs.risk_free_rate)
    if (not prior or original.methodology_choices.kd_direct_input != kd or
            saved['reference_snapshot']['model_reference_hashes'] != store.reference_snapshot['model_reference_hashes']):
        return dict(evidence, status='reference_review', reason='原信用成本或模型参考无法按同口径复现')
    sources, _ = _initialize_native_cny_financing(original, store, None)
    checked(original.macro_inputs.risk_free_rate == meta['native_rf'], '人民币参考不一致')
    condition = deepcopy(request)
    inputs = condition['inputs']
    inputs['macro_inputs']['risk_free_rate'] = meta['native_rf']
    inputs['methodology_choices']['kd_direct_input'] = original.methodology_choices.kd_direct_input
    debt = calculate(client, condition, meta)
    result = debt
    if evidence['origin'] == 'native_initialization':
        inputs['valuation_assumptions']['cost_of_capital_stable_override'] = debt['cost_of_capital']['wacc']
        result = calculate(client, condition, meta)
    return financing_bridge(evidence, updated, debt, result, sources, inputs['methodology_choices']['kd_direct_input'])


def financing_bridge(evidence, updated, debt, result, sources, kd):
    expected = deepcopy(updated['inputs'])
    expected['methodology_choices']['kd_direct_input'] = kd
    for step, body in enumerate((debt, result)):
        if step and evidence['origin'] == 'native_initialization':
            expected['valuation_assumptions']['cost_of_capital_stable_override'] = debt['cost_of_capital']['wacc']
        expected['company_metrics']['cost_of_capital'] = body['cost_of_capital']['wacc']
        checked(body['inputs'] == expected and body['cost_of_capital']['wacc'] == debt['cost_of_capital']['wacc'],
                '融资对照改变了其他输入或初始资本成本')
        checked(all(body['dcf'][k] == updated['dcf'][k] for k in
                    ('revenue_projections', 'ebit_projections', 'reinvestment_projections', 'fcff_projections')),
                '融资对照改变经营现金流，不能单独归因')
    return dict(evidence, status='conditional_only', sources=sources, debt_step=measures(debt),
                financing_step=measures(result),
                debt_delta=debt['final']['value_per_share'] - updated['final']['value_per_share'],
                terminal_delta=result['final']['value_per_share'] - debt['final']['value_per_share'])


def replay(client, row, meta, financing=False):
    report = read_report(row['report_id'])
    files = row['research']['files']
    request, source = registered_json(report, files['request'])
    saved, result = registered_json(report, files['result'])
    checked(result.sha256 == row['model_source']['sha256'] and saved['ticker'] == row['ticker']
            and saved['final']['value_per_share'] == row['condition_value_cny_per_share'],
            '选股与研究结果不一致')
    before = measures(saved)
    audit = dict(saved=before, request_sha256=source.sha256, result_sha256=result.sha256,
                 previous_calculation=row['research']['stages'].get('calculation'))
    actual = calculate(client, request, meta)
    audit['replay'] = measures(actual)
    if before['economic_sha256'] != audit['replay']['economic_sha256']:
        left, right = economic_payload(saved), economic_payload(actual)
        return dict(audit, status='replay_changed', changed_modules=sorted(
            k for k in left.keys() | right.keys() if k not in left or k not in right or digest_value(left[k]) != digest_value(right[k])))
    if before['risk_free'] == meta['native_rf']:
        return dict(audit, status='reproduced')
    # 只扰动一个输入，显式债务成本和终值覆盖仍按原故事，禁止把结果当作完整再定价。
    condition = deepcopy(request)
    condition['inputs']['macro_inputs']['risk_free_rate'] = meta['native_rf']
    try:
        updated = calculate(client, condition, meta)
    except ValueError as exc:
        return dict(audit, status='sensitivity_rejected', reason=str(exc))
    inputs = deepcopy(actual['inputs'])
    inputs['macro_inputs']['risk_free_rate'] = meta['native_rf']
    inputs['company_metrics']['cost_of_capital'] = updated['cost_of_capital']['wacc']
    checked(inputs == updated['inputs'], '利率以外的输入发生变化')
    after = measures(updated)
    if financing:
        try:
            audit['financing'] = financing_check(client, report, request, source, saved, updated, meta)
        except (KeyError, ValueError) as exc:
            audit['financing'] = dict(status='rejected', reason=str(exc))
    return dict(audit, status='rf_sensitivity', sensitivity=after,
                delta_per_share=after['value_per_share'] - before['value_per_share'],
                changed_paths=[k for k in ('revenue_projections', 'ebit_projections',
                    'reinvestment_projections', 'fcff_projections', 'discount_factors')
                    if actual['dcf'][k] != updated['dcf'][k]])


def windows(rows):
    return [{k: row[k] for k in ('ticker', 'share_date', 'close_date')} for row in rows]


def events_by_ticker(path, rows):
    events = {}
    for line in path.read_text().splitlines():
        entry = json.loads(line)
        ticker = entry['ticker']
        checked(ticker not in events, '资本事件重复证券')
        events[ticker] = entry
    checked(events.keys() == {r['ticker'] for r in rows} and len(events) == len(rows), '资本事件分母不完整')
    for window in windows(rows):
        item = events[window['ticker']]
        checked(all(item[k] == v for k, v in window.items()), '资本事件窗口已变化')
        if item['status'] == 'unknown':
            checked(item.get('reason') and not item.get('events'), '未知情况缺原因')
            continue
        records = item.get('events', [])
        checked(item['status'] == ('review_events' if records else 'no_event_observed')
                and item['history_records'] >= max(1, len(records))
                and window['share_date'] and window['close_date']
                and window['share_date'] <= window['close_date'] <= item['checked_at'][:10],
                '资本事件返回状态错误')
        prefix = {'SHSE': 'sh', 'SZSE': 'sz'}[window['ticker'][:4]] + window['ticker'][5:] + ':'
        checked(len({e['SourceRecordID'] for e in records}) == len(records), '资本事件重复')
        for event in records:
            date = datetime.fromisoformat(event['ActionDate']).date().isoformat()
            checked(all(type(event[f'RawC{i}']) in (float, int) and math.isfinite(event[f'RawC{i}'])
                        for i in range(1, 5)), '资本事件数值无效')
            bits = ':'.join(struct.pack('>d', event['RawC' + str(i)]).hex() for i in range(1, 5))
            checked(window['share_date'] < date <= window['close_date']
                    and event['SourceRecordID'] == f"{prefix}{date}:{event['SourceCategory']}:{bits}"
                    and event['Source'] == 'tdx', '资本事件证券或日期错误')
    return events


def share_match(reported, observed):
    """两份 float32 记录的舍入区间能否重叠，仅用于冲突筛查。"""
    if not reported or reported <= 0 or not observed or observed <= 0:
        return 'unknown'
    # 财报原单位股，GBBQ 原单位万股，后者还经过一次整数股舍入。
    def half_step(value):
        bits, = struct.unpack('>I', struct.pack('>f', value))
        return 2.0 ** ((bits >> 23) - 127 - 24)
    error = half_step(reported) + half_step(observed / 10000) * 10000 + 0.5
    return 'within_precision' if abs(reported - observed) <= error else 'conflict'


def effects(event):
    kind = event['ActionType']
    category = event['SourceCategory']
    a, b, c, d = (event['RawC' + str(i)] for i in range(1, 5))
    if category == 1:
        checked(kind == 'distribution' and [a,b,c,d] == [event[k] for k in
                ('CashDividendPer10','RightsPrice','BonusOrSplitPer10','RightsPer10')],
                '分派字段与来源不一致')
        if min(a,b,c,d) < 0 or (b and not d):
            return ['unresolved']
        return [k for k, v in (('cash_dividend', a), ('bonus_or_split', c), ('rights', d)) if v] or ['unresolved']
    if category == 5:
        checked(kind == 'share_capital_change', '股本变动类别不一致')
        if min(b, d) <= 0 or not (0 <= a <= b and 0 <= c <= d):
            return ['unresolved']
        if b != d:
            return ['total_increase' if d > b else 'total_decrease']
        if min(a, c) <= 0:
            return ['unresolved']
        return ['float_only' if a != c else 'unchanged_at_source_precision']
    # 上市、回购等事件只提示核对，不与同日分派再次加总。
    return ['other_event']


def capital_bridge(item, totals):
    """逐笔对账。分派条款不另计入股本变动，事件前后股数沿用 GBBQ 的整数股舍入。"""
    distributions, movements, counts = [], [], Counter()
    for e in sorted(item.get('events', []), key=lambda e: e['ActionDate']):
        kinds = effects(e)
        counts.update(kinds)
        day = e['ActionDate'][:10]
        if e['SourceCategory'] == 1:
            if 'unresolved' not in kinds:
                distributions.append(dict(date=day, cash_cny_per_share=e['CashDividendPer10'] / 10,
                                          bonus_per_ten=e['BonusOrSplitPer10'], rights_per_ten=e['RightsPer10'],
                                          rights_price=e['RightsPrice']))
        elif e['SourceCategory'] in (2, 3, 5, 7, 8, 9, 10):
            before, after = (int(e[k] + .5) for k in ('RawC2', 'RawC4'))
            movements.append(dict(date=day, before=before, after=after, change=after-before))

    status = 'unknown'
    if len(totals) == 2:
        previous = totals['base']
        status = 'continuous' if movements else 'no_share_record'
        if len({m['date'] for m in movements}) != len(movements):
            status = 'ambiguous_order'
        else:
            for m in movements:
                if m['before'] != previous or m['after'] <= 0:
                    status = 'discontinuous'
                    break
                previous = m['after']
            last = movements[-1]['date'] if movements else item['base']['date']
            if previous != totals['latest'] or last != item['latest']['date']:
                status = 'discontinuous'
    return counts, dict(share_chain=status, movements=movements, distributions=distributions,
                        net_share_change=totals['latest'] - totals['base'] if len(totals) == 2 else None)


def capital_review(row, current, item):
    market = current['market']
    reasons = []
    if market.get('known_foreign_share_classes') or market['status'] == 'a_share_total_share_proxy':
        reasons.append('foreign_class_proxy')
    elif market['status'] != 'reported_share_price_proxy':
        reasons.append('market_basis_unknown')
    if market.get('source_identity_status', 'active') != 'active':
        reasons.append('inactive_identifier')
    reported = current['ttm'].get('shares_outstanding')
    if row['share_date'] != market['share_period']:
        reported = None
        reasons.append('different_share_period')
    totals = {}
    for name, cutoff in [('base', row['share_date']), ('latest', row['close_date'])]:
        anchor = item.get(name) or {}
        if item['status'] == 'unknown' or not anchor.get('date') or anchor.get('conflict'):
            reasons.append(name + '_unverified')
            continue
        checked(datetime.fromisoformat(anchor['date']).date().isoformat() <= cutoff
                and type(anchor['total_shares']) is int, '股本记录日期或数量无效')
        if anchor['total_shares'] <= 0:
            reasons.append(name + '_unverified')
            continue
        totals[name] = anchor['total_shares']
    match = share_match(reported * 1_000_000 if reported else None, totals.get('base'))
    if match != 'within_precision':
        reasons.append('share_basis_' + match)
    if item['status'] == 'no_event_observed':
        checked(item.get('base') == item.get('latest'), '无事件但股本记录发生变化')
    if len(totals) == 2 and totals['base'] != totals['latest']:
        reasons.append('anchor_total_changed')
    counts, bridge = capital_bridge(item, totals)
    reasons.extend(sorted(counts.keys() - {'float_only', 'unchanged_at_source_precision'}))
    if bridge['share_chain'] in ('ambiguous_order', 'discontinuous'):
        reasons.append('share_chain_' + bridge['share_chain'])
    distributions = bridge['distributions']
    if len({d['date'] for d in distributions}) != len(distributions):
        reasons.append('same_day_distributions')
    bridge['cash_only_cny_per_share'] = (sum(d['cash_cny_per_share'] for d in distributions)
                                         if reasons == ['cash_dividend'] else None)
    return dict(share_match=match, effects=counts, reasons=reasons, bridge=bridge,
                share_date=row['share_date'], close_date=row['close_date'],
                foreign_classes=market.get('known_foreign_share_classes'),
                reported_shares=round(reported * 1_000_000) if reported else None,
                base=item.get('base'), latest=item.get('latest'),
                status='reconcile' if reasons else 'manual_confirmation_required')


def review_tasks(row, record):
    """首项用于互斥计数，其余事项保留，任何分组都不授权采纳。"""
    if row['mode'] != 'story':
        return ['diagnostic' if row['mode'] == 'diagnostic' else 'not_calculated']
    tasks = []
    status = record['status']
    changes = set(record['triggers'])
    if status in ('replay_failed', 'replay_changed', 'sensitivity_rejected'):
        tasks.append('verify_replay')
    if row['financial_admission'] != 'ready' or status == 'blocked_inputs' or 'financial_unverified' in changes:
        tasks.append('verify_inputs')
    if (row['admission'] == 'outdated' or 'guidance' in changes or row['review_flags']
            or set(record.get('changed_paths', [])) - {'discount_factors'}):
        tasks.append('review_story')
    if changes & {'model_reference', 'reference_release'}:
        tasks.append('verify_reference')
    if status == 'rf_sensitivity':
        financing = record.get('financing', {})
        if financing.get('status') not in ('conditional_only', 'preserved_explicit'):
            tasks.append('verify_financing')
    if ('share_basis' in changes or not row['close_date']
            or record.get('capital_review', {}).get('status') != 'manual_confirmation_required'):
        tasks.append('verify_capital')
    if status == 'rf_sensitivity' and 'verify_financing' not in tasks:
        tasks.append('review_financing')
    return tasks or ['manual_confirmation']


def story_base(dataset=None):
    selected = dataset if dataset is not None else registry()['current']
    meta = load_dataset(selected)[0]['dataset']
    checked(meta['build_version'] == 'story-screen-v1', '需使用故事版选股')
    return meta.get('story_base', selected)


def audit(events_path=None, financing=False, candidate=False, dataset=None):
    from api.main import app
    from fastapi.testclient import TestClient

    db = workspace_path('valuation.sqlite')
    checked(get_db_path().resolve() == db.resolve(), '原生数据库路径不同')
    active = registry()['current']
    source = story_base(dataset)
    screen, _, signature = load_dataset(source)
    rebuilt, current = projection()
    meta = screen['dataset']
    rebuilt['dataset']['built_at'] = meta['built_at']
    checked(screen == rebuilt, '已有新研究或发布变化，先核对并刷新故事索引')
    runtime = runtime_identity(workspace_path())['stages']['calculation']
    checked(meta['runtime_stages']['calculation'] == runtime, '当前运行版本未经原生发布验收')
    event_hash = file_digest(events_path) if events_path else None
    events = events_by_ticker(events_path, screen['rows']) if events_path else {}
    periods = [meta['report_period'], quarter(datetime.fromisoformat(meta['report_period']).date(), -1).isoformat()]
    signals = [guidance(p) for p in periods] if candidate else []
    rows = []
    with TestClient(app, raise_server_exceptions=False) as client:
        for row in screen['rows']:
            t = row['ticker']
            record = dict(ticker=t, report_id=row['report_id'], run_id=row['run_id'],
                          admission=row['admission'], reasons=row['research']['reasons'],
                          capital=events.get(t, {}).get('status', 'unchecked'),
                          events=Counter(e['ActionType'] for e in events.get(t, {}).get('events', [])))
            if events_path:
                record['capital_review'] = capital_review(row, current[t], events[t])
            rows.append(record)
            if row['mode'] != 'story' or row['admission'] == 'outdated':
                record['status'] = 'excluded_' + row['admission']
            elif (row['financial_admission'] != 'ready'
                  or row['financial_period'] != row['research']['current_period']):
                record['status'] = 'blocked_inputs'
            else:
                try:
                    record.update(replay(client, row, meta, financing))
                except ValueError as exc:
                    record.update(status='replay_failed', reason=str(exc))
            record.update(name=row['name'], financial_period=row['financial_period'],
                          financial_admission=row['financial_admission'], missing_fields=row['missing_fields'],
                          triggers=current[t]['triggers'], review_flags=row['review_flags'])
            if signals:
                cutoff = datetime.fromisoformat(row['information_as_of']).astimezone(timezone(timedelta(hours=8))).date().isoformat()
                record['notices'] = {g['period']: g['notices'].get(t) for g in signals}
                if any(d and d >= cutoff for d in record['notices'].values()) and 'guidance' not in record['triggers']:
                    record['triggers'].append('guidance')
                    record['reasons'] = [*record['reasons'], '同日或更新的经营预告待核']
            record['tasks'] = review_tasks(row, record)
    checked(registry()['current'] == active and load_dataset(source)[2] == signature
            and file_digest(db) == meta['sqlite_sha256']
            and (not events_path or file_digest(events_path) == event_hash), '核验期间输入切换')
    report = dict(contract='story-maintenance-v5', checked_at=datetime.now(timezone.utc).isoformat(),
                dataset=source, index_sha256=signature, calculation=runtime,
                sqlite_sha256=meta['sqlite_sha256'], information_as_of=meta['information_as_of'],
                reference_snapshot=meta['reference_snapshot_id'], risk_free=meta['native_rf'],
                yield_date=meta['progress']['yield_date'], capital_sha256=event_hash,
                automatic_adoption=False, price_comparison=False, financing_requested=financing,
                report_period=meta['report_period'], guidance_period=meta['progress'].get('guidance'),
                primary_tasks=Counter(r['tasks'][0] for r in rows),
                all_tasks=Counter(task for r in rows for task in r['tasks']),
                financing_counts=Counter(r['financing'].get('status', 'unverified') for r in rows if 'financing' in r),
                capital_effect_companies=Counter(k for r in rows for k in r.get('capital_review', {}).get('effects', {})),
                capital_reasons=Counter(k for r in rows for k in r.get('capital_review', {}).get('reasons', [])),
                counts=Counter(r['status'] for r in rows), capital=Counter(r['capital'] for r in rows),
                rows=rows)
    if signals:
        checked(all(g['observations'] and not g['stale'] and guidance(g['period']) == g for g in signals),
                '预告窗口缺失、过期或发生变化')
        report['guidance_hashes'] = {g['period']: digest_value(g['signatures']) for g in signals}
    return report


def renew(report):
    """只消费本进程刚完成的复核。保留完整原版，候选不覆盖报告或网页默认。"""
    source, _, signature = load_dataset(report['dataset'])
    checked(signature == report['index_sha256'] and report['capital_sha256'] and report['guidance_hashes'],
            '候选缺少同版故事、资本或预告')
    body = deepcopy(source)
    meta = body['dataset']
    latest = max((d for d in meta['quote_dates'] if d != 'unknown'), default=None)
    for row, record in zip(body['rows'], report['rows'], strict=True):
        checked(all(row[k] == record[k] for k in ('ticker', 'report_id', 'run_id', 'admission')),
                '复核与候选证券或研究版本不符')
        renew_row(row, record, latest, report['calculation'])
        if row['mode'] != 'pending':
            review, source_file = registered_json(read_report(row['report_id']), row['research']['files']['review'])
            checked(review['ticker'] == row['ticker'], '研究附件与证券不一致')
            row['capital_path'] = dict(review_sha256=source_file.sha256, **capital_requirements(review))
    grades = Counter(r['grade'] for r in body['rows'])
    body['admission_counts'] = Counter(r['admission'] for r in body['rows'])
    meta.update(story_base=report['dataset'], title='公司故事 · 投入与现金流复核',
                condition_type='融资条件复算，经营路径保持原版。B 级采用资本基期代理，不代表预期收益。',
                grades=grades, guidance_hashes=report['guidance_hashes'], capital_sha256=report['capital_sha256'])
    meta['id'] = 'stories-' + digest_value([meta, body['rows']])[:24]
    meta['built_at'] = report['checked_at']
    return body


def renew_row(row, record, latest, calculation):
    capital = record['capital_review']
    row['grade'] = 'C' if row['condition_value_cny_per_share'] is not None else 'D'
    row['monitor'] = dict(tasks=record['tasks'], notices=record['notices'], reasons=capital['reasons'],
                          cash=capital['bridge']['cash_only_cny_per_share'],
                          net_shares=capital['bridge']['net_share_change'], foreign_classes=capital['foreign_classes'])
    row['research']['reasons'] = record['reasons']
    if row['grade'] == 'C':
        row['admission'] = 'review'
    row['descriptive_difference_pct'] = None
    row['comparison_display_status'] = 'not_compared' if row['grade'] == 'C' else 'not_calculated'
    row['comparison_display_reason'] = '原条件待核或本期没有主估值，暂不比较'
    if not latest or not row['close_cny'] or row['close_date'] != latest:
        row.update(comparison_display_status='missing_price', comparison_display_reason='无本批最新收盘价')
        return
    if (row['grade'] != 'C' or row['mode'] != 'story' or row['financial_admission'] != 'ready' or row['review_flags']
            or row['share_date'] != row['financial_period'] or capital['reasons']
            or capital['status'] != 'manual_confirmation_required' or capital['bridge']['net_share_change'] != 0
            or set(record['triggers']) - {'risk_free', 'calculation'}):
        return
    if record['tasks'] == ['manual_confirmation'] and record['status'] == 'reproduced':
        if row['price_comparison_status'] == 'capital_date_proxy' and record['admission'] in ('ready', 'quote_only'):
            row.update(grade='B', admission=record['admission'], comparison_display_status='capital_date_proxy',
                       comparison_display_reason=row['price_comparison_reason'],
                       descriptive_difference_pct=(row['condition_value_cny_per_share']/row['close_cny']-1)*100)
        return
    if record['tasks'] != ['review_financing'] or record['status'] != 'rf_sensitivity':
        return
    f = record['financing']
    checked(f['status'] in ('conditional_only', 'preserved_explicit')
            and not set(record['changed_paths']) - {'discount_factors'}, '融资条件或年度现金流未核实')
    old, new = record['saved'], f['financing_step']
    checked(old['economic_sha256'] == record['replay']['economic_sha256']
            and old['value_per_share'] == row['condition_value_cny_per_share']
            and math.isclose(old['value_per_share'] + record['delta_per_share'] + f['debt_delta']
                             + f['terminal_delta'], new['value_per_share'], abs_tol=1e-8), '融资变化未闭合')
    if new['value_per_share'] <= 0:
        row['comparison_display_reason'] = '融资对照后条件权益非正，保留待核原值'
        return
    renewal = dict(previous_run=row['run_id'], original=old, updated=new, origin=f['origin'],
                   debt_explicit=f['debt_explicit'], rf_delta=record['delta_per_share'],
                   debt_delta=f['debt_delta'], terminal_delta=f['terminal_delta'], calculation=calculation)
    pv = new['pv_terminal'] + new['pv_fcff']
    row['assumptions'].update(initial_wacc_rate=new['wacc'], terminal_wacc_rate=new['terminal_wacc'],
                              terminal_growth_rate=new['terminal_growth'],
                              terminal_pv_share_rate=new['pv_terminal']/pv if pv else None)
    renewal['result_sha256'] = record['result_sha256']
    renewal['request_sha256'] = record['request_sha256']
    row.update(renewal=renewal, run_id=digest_value([row['ticker'], renewal]), grade='B', admission='ready',
               reason='已复现原故事并更新融资条件，保留经营假设', condition_value_cny_per_share=new['value_per_share'],
               comparison_display_status='capital_date_proxy',
               comparison_display_reason='B 级参考价差。资本基期代理，未发现需衔接的期后变动；未认证公司信用或预测。',
               descriptive_difference_pct=(new['value_per_share']/row['close_cny']-1)*100)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', help='已登记的故事批次，可在切换前验收候选')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--windows', action='store_true', help='输出当前选股股本日和报价日')
    group.add_argument('--events', type=Path, help='只读资本事件核对 JSONL')
    parser.add_argument('--financing', action='store_true', help='复验已登记人民币融资初值的传导，不发布')
    parser.add_argument('--candidate', action='store_true', help='登记分级选股候选，不切换当前批次')
    args = parser.parse_args()
    if args.candidate and not (args.financing and args.events):
        parser.error('选股候选需同时提供 --financing 和 --events')
    if args.windows and args.financing:
        parser.error('股本窗口与融资复验须分开执行')
    if args.windows:
        data = load_dataset(story_base(args.dataset))[0]
        print(json.dumps(windows(data['rows'])))
    else:
        result = audit(args.events, args.financing, args.candidate, args.dataset)
        root = workspace_path('derived', 'story-maintenance')
        root.mkdir(parents=True, exist_ok=True)
        target = Path(tempfile.mkdtemp(dir=root, prefix='run-')) / 'audit.json'
        atomic_json(target, result)
        print(json.dumps(dict(receipt=str(target), counts=result['counts'], capital=result['capital'],
                              financing=result['financing_counts'], primary_tasks=result['primary_tasks'])))
        if result['financing_counts']['rejected'] or any(result['counts'][k] for k in ('replay_failed', 'replay_changed', 'sensitivity_rejected')):
            raise SystemExit(1)
        if args.candidate:
            print(json.dumps(publish_projection(renew(result)), ensure_ascii=False))
