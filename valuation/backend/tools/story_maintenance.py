"""复核已发布故事的原请求与人民币利率敏感性。只生成审阅收据，不发布或采纳。"""
import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import struct
import tempfile

from data_sources.paths import workspace_path
from data_sources.research_reports import file_digest, read_report
from data_sources.us_cn_hk_db import get_db_path
from data_sources.valuation_results import load_dataset, registry
from tools.check_native_sqlite import economic_payload
from tools.csi300_valuation import check_cashflows
from tools.evaluate_native_policy import calculate_request
from tools.publish_native_valuation import runtime_identity
from tools.story_screen import projection
from tools.valuation_results import atomic_json, checked, digest_value, registered_json


def measures(body):
    dcf = body['dcf']
    params = dcf['forecast_parameters']
    return dict(value_per_share=body['final']['value_per_share'],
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


def replay(client, row, meta):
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
    counts = Counter(k for event in item.get('events', []) for k in effects(event))
    reasons.extend(sorted(counts.keys() - {'float_only', 'unchanged_at_source_precision'}))
    return dict(share_match=match, effects=counts, reasons=reasons,
                reported_shares=round(reported * 1_000_000) if reported else None,
                base=item.get('base'), latest=item.get('latest'),
                status='reconcile' if reasons else 'manual_confirmation_required')


def audit(events_path=None):
    from api.main import app
    from fastapi.testclient import TestClient

    db = workspace_path('valuation.sqlite')
    checked(get_db_path().resolve() == db.resolve(), '原生数据库路径不同')
    active = registry()['current']
    screen, _, signature = load_dataset(active)
    rebuilt, current = projection()
    meta = screen['dataset']
    rebuilt['dataset']['built_at'] = meta['built_at']
    checked(screen == rebuilt, '已有新研究或发布变化，先核对并刷新故事索引')
    runtime = runtime_identity(workspace_path())['stages']['calculation']
    checked(meta['runtime_stages']['calculation'] == runtime, '当前运行版本未经原生发布验收')
    event_hash = file_digest(events_path) if events_path else None
    events = events_by_ticker(events_path, screen['rows']) if events_path else {}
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
                    record.update(replay(client, row, meta))
                except ValueError as exc:
                    record.update(status='replay_failed', reason=str(exc))
    checked(registry()['current'] == active and load_dataset(active)[2] == signature
            and file_digest(db) == meta['sqlite_sha256']
            and (not events_path or file_digest(events_path) == event_hash), '核验期间输入切换')
    return dict(contract='story-maintenance-v2', checked_at=datetime.now(timezone.utc).isoformat(),
                dataset=active, index_sha256=signature, calculation=runtime,
                sqlite_sha256=meta['sqlite_sha256'], information_as_of=meta['information_as_of'],
                reference_snapshot=meta['reference_snapshot_id'], risk_free=meta['native_rf'],
                yield_date=meta['progress']['yield_date'], capital_sha256=event_hash,
                automatic_adoption=False, price_comparison=False,
                capital_effect_companies=Counter(k for r in rows for k in r.get('capital_review', {}).get('effects', {})),
                capital_reasons=Counter(k for r in rows for k in r.get('capital_review', {}).get('reasons', [])),
                counts=Counter(r['status'] for r in rows), capital=Counter(r['capital'] for r in rows),
                rows=rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--windows', action='store_true', help='输出当前选股股本日和报价日')
    group.add_argument('--events', type=Path, help='只读资本事件核对 JSONL')
    args = parser.parse_args()
    if args.windows:
        data = load_dataset(registry()['current'])[0]
        checked(data['dataset']['build_version'] == 'story-screen-v1', '需使用故事版选股')
        print(json.dumps(windows(data['rows'])))
    else:
        result = audit(args.events)
        root = workspace_path('derived', 'story-maintenance')
        root.mkdir(parents=True, exist_ok=True)
        target = Path(tempfile.mkdtemp(dir=root, prefix='run-')) / 'audit.json'
        atomic_json(target, result)
        print(json.dumps(dict(receipt=str(target), counts=result['counts'], capital=result['capital'])))
        if any(result['counts'][k] for k in ('replay_failed', 'replay_changed', 'sensitivity_rejected')):
            raise SystemExit(1)
