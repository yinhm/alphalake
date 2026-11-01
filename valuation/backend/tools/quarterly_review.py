"""离线准备季度综述的同样本统计；只读标准宽行，不同步或计算估值。"""
import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal, localcontext
import itertools
import json
from pathlib import Path
import sqlite3
import subprocess

from data_sources.paths import workspace_path
from data_sources.research_reports import file_digest
from data_sources.stock.metrics import BY_ID, Metric, flow_value, quarter
from data_sources.us_cn_hk_db import input_contexts, publication_scope, snapshot_metadata
from tools.publish_stock import lines

CONTRACT = 'alphalake-quarterly-review-v1'
FLOW_IDS = ('net_income_parent', 'revenue', 'operating_cash_flow', 'investing_cash_flow',
            'financing_cash_flow', 'capital_expenditure_cash')
BALANCE_IDS = ('total_assets', 'total_liabilities', 'equity_parent', 'current_assets',
               'current_liabilities', 'monetary_funds', 'accounts_receivable', 'inventories',
               'prepayments', 'advance_receipts', 'contract_liabilities', 'accounts_payable',
               'fixed_assets_net', 'construction_in_progress', 'intangible_assets_net')
METRICS = [BY_ID[key] for key in FLOW_IDS] + [Metric(k, k, 'balance', k, kind='balance') for k in BALANCE_IDS]
FIELDS = sorted({f for m in METRICS for f in (m.source, m.direct) if f})
ZERO = Decimal(0)


def number(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError('标准金额须为十进制字符串')
    result = Decimal(value)
    if not result.is_finite():
        raise ValueError('标准金额不能为非有限值')
    return result


def growth(current, prior):
    if prior > 0:
        return dict(yoy=str(current / prior - 1), state='comparable')
    state = 'zero_base' if prior == 0 else ('turn_profit' if current > 0 else
            'loss_narrowing' if current > prior else 'loss_widening' if current < prior else 'loss_unchanged')
    return dict(yoy=None, state=state)


def industry_root(memberships, nodes):
    """沿已存父链解析一级；缺层级、多归属及循环都不猜。"""
    roots = set()
    for member in memberships:
        if member.get('taxonomy_code') != 'tdx_shenwan_industry':
            continue
        node_id, seen = member['node_id'], set()
        while node_id is not None:
            if node_id in seen or node_id not in nodes:
                return None
            seen.add(node_id)
            node = nodes[node_id]
            if node['level'] == 1:
                roots.add((node_id, node['name']))
                break
            node_id = node['parent_node_id']
        else:
            return None
    return next(iter(roots)) if len(roots) == 1 else None


def check_fields(directory):
    expected = {m.source: ('CNY', 'instant' if m.kind == 'balance' else 'ytd') for m in METRICS}
    expected.update({m.direct: ('CNY', 'quarter') for m in METRICS if m.direct})
    seen = defaultdict(list)
    for row in lines(directory / 'fields.jsonl'):
        field = row['field']
        if field not in expected or (row['unit'], row['period_basis']) != expected[field]:
            raise ValueError('字段单位或期间不符：' + field)
        seen[field].append((row['valid_from'], row['valid_to']))
    if set(seen) != set(expected):
        raise ValueError('标准字段目录不完整')
    for field, ranges in seen.items():
        ordered = sorted(ranges, key=lambda p: p[0] or '')
        if any(a[1] is None or b[0] is None or a[1] > b[0] for a, b in zip(ordered, ordered[1:])):
            raise ValueError('字段映射区间重叠：' + field)


def aggregate(directory, scope, roles, end, quarters):
    check_fields(directory)
    identities = {r['instrument_id']: r for r in scope}
    if (len(identities) != len(scope) or len({r['ticker'] for r in scope}) != len(scope)
            or any(not r['ticker'].startswith(('SHSE:', 'SZSE:')) for r in scope)):
        raise ValueError('须为无重复的规范沪深证券范围')
    companies = list(lines(directory / 'companies.jsonl'))
    if len(companies) != len(scope) or {r['instrument_id'] for r in companies} != set(identities):
        raise ValueError('标准导出证券范围漏行或串股')
    blocked = {r['instrument_id'] for r in companies if r.get('financial_status') == 'blocked_security_identity'}
    nodes = {r['node_id']: r for r in lines(directory / 'industry_nodes.jsonl')}
    memberships = {r['instrument_id']: r['industry_memberships'] for r in lines(directory / 'industries.jsonl')}
    conflicts = {(r['code'], r['period']) for r in lines(directory / 'conflicts.jsonl')}
    rejections = defaultdict(dict)
    for row in lines(directory / 'record_states.jsonl'):
        rejections[row['source_record_id']].update({f: row['rule_code'] for f in row['fields']})
    cohorts, group_names, scope_counts = {}, {'all': '全部沪深', 'financial': '金融',
        'nonfinancial': '已分类非金融', 'unknown': '金融适用性待审', 'industry:unclassified': '非金融行业未解析'}, Counter()
    for instrument, identity in identities.items():
        role = roles.get(identity['ticker'], 'unknown')
        if role not in ('financial', 'nonfinancial', 'unknown'):
            raise ValueError('金融适用性分类无效')
        industry = industry_root(memberships.get(instrument, []), nodes)
        groups = ['all', role]
        if role == 'nonfinancial':
            group = 'industry:' + str(industry[0]) if industry else 'industry:unclassified'
            group_names[group] = industry[1] if industry else '非金融行业未解析'
            groups.append(group)
        scope_counts.update(groups)
        cohorts[instrument] = dict(**identity, role=role, industry=industry, groups=groups)
    periods = [quarter(end, i) for i in reversed(range(quarters))]
    sums, quality, comparisons, structure = {}, {}, {}, {}
    diagnostics, seen, current_records = Counter(), set(), set()

    def pair(group, period, metric, basis, current, prior):
        key = (group, period.isoformat(), metric, basis)
        row = sums.setdefault(key, dict(current_count=0, paired_count=0, current_total=ZERO,
                                        current=ZERO, prior=ZERO))
        if current is not None:
            row['current_count'] += 1
            row['current_total'] += current
        if current is not None and prior is not None:
            row['paired_count'] += 1
            row['current'] += current
            row['prior'] += prior

    for instrument, rows in itertools.groupby(lines(directory / 'records.jsonl'), key=lambda r: r['instrument_id']):
        if instrument not in identities or instrument in seen:
            raise ValueError('源记录身份不在范围内或未按证券连续排序')
        seen.add(instrument)
        records = {}
        for row in rows:
            p = date.fromisoformat(row['period'])
            if p != quarter(p) or p > end or row['code'] != identities[instrument]['ticker'].split(':')[1]:
                raise ValueError('证券身份或报告期不匹配')
            if row['period'] in records:
                raise ValueError('重复证券报告期')
            for field in FIELDS:
                number(row.get(field))
            if (row['code'], row['period']) in conflicts:
                diagnostics['conflicting_report'] += 1
                row.update({field: None for field in FIELDS})
            for field, reason in rejections.get(row['source_record_id'], {}).items():
                row[field] = None
                diagnostics[reason] += 1
            records[row['period']] = row
        if instrument in blocked:
            diagnostics['blocked_security_identity'] += 1
            continue
        if end.isoformat() in records:
            current_records.add(instrument)
        groups = cohorts[instrument]['groups']
        cache = {}

        def value(metric, period, basis):
            key = (metric.id, period, basis)
            if key not in cache:
                if metric.kind == 'balance':
                    cache[key] = number(records.get(period.isoformat(), {}).get(metric.source))
                else:
                    result, state, conflict = flow_value(metric, period, basis, records, {})
                    diagnostics[state] += 1
                    if conflict:
                        diagnostics[conflict] += 1
                    cache[key] = result
            return cache[key]

        for period in periods:
            prior = period.replace(year=period.year - 1)
            for metric in METRICS:
                for basis in (('instant',) if metric.kind == 'balance' else ('ytd', 'quarter', 'ttm')):
                    current, previous = value(metric, period, basis), value(metric, prior, basis)
                    for group in groups:
                        pair(group, period, metric.id, basis, current, previous)
                if metric.kind == 'balance':
                    amount = value(metric, period, 'instant')
                    assets = value(BY_ID['total_assets'], period, 'instant')
                    if amount is not None and assets is not None:
                        for group in groups:
                            row = structure.setdefault((group, period.isoformat(), metric.id), [0, ZERO, ZERO])
                            row[0] += 1
                            row[1] += amount
                            row[2] += assets
            # 同季/上季及各自同期四期共同样本，避免把样本变动说成经营加速。
            profit = BY_ID['net_income_parent']
            amounts = [value(profit, p, 'quarter') for p in (period, prior, quarter(period, 1), quarter(prior, 1))]
            if all(v is not None for v in amounts):
                for group in groups:
                    row = comparisons.setdefault((group, period.isoformat()), [0, ZERO, ZERO, ZERO, ZERO])
                    row[0] += 1
                    for i, amount in enumerate(amounts, 1):
                        row[i] += amount
            # ROE与杜邦仅针对已分类非金融；共同范围的原始金额先加总。
            if cohorts[instrument]['role'] != 'nonfinancial':
                continue
            equity = [value(BY_ID['equity_parent'], p, 'instant') for p in (period, prior)]
            assets = [value(BY_ID['total_assets'], p, 'instant') for p in (period, prior)]
            fields = [value(profit, period, 'ttm'), value(BY_ID['revenue'], period, 'ttm'),
                      *(sum(v) / 2 if all(x is not None for x in v) else None for v in (assets, equity)),
                      value(BY_ID['operating_cash_flow'], period, 'ttm'),
                      value(BY_ID['capital_expenditure_cash'], period, 'ttm')]
            for kind, indexes in (('dupont', (0, 1, 2, 3)), ('cash', (1, 4, 5))):
                chosen = [fields[i] for i in indexes]
                if all(v is not None for v in chosen):
                    for group in groups[1:]:
                        row = quality.setdefault((group, period.isoformat(), kind), [0] + [ZERO] * len(chosen))
                        row[0] += 1
                        for i, amount in enumerate(chosen, 1):
                            row[i] += amount
    result = []
    for (group, period, metric, basis), values in sorted(sums.items()):
        count = values['paired_count']
        result.append(dict(group=group, period=period, metric=metric, basis=basis, scope_count=scope_counts[group],
            **{k: (str(v) if (values['current_count'] if k == 'current_total' else count) else None)
               if isinstance(v, Decimal) else v for k, v in values.items()},
            **(growth(values['current'], values['prior']) if count else dict(yoy=None, state='missing_pair'))))
    quality_rows = []
    for (group, period, kind), (count, *amounts) in sorted(quality.items()):
        ratios = {}
        if kind == 'dupont':
            profit, revenue, assets, equity = amounts
            if min(revenue, assets, equity) > 0:
                ratios = dict(roe=profit / equity, net_margin=profit / revenue,
                              asset_turnover=revenue / assets, equity_multiplier=assets / equity)
        else:
            revenue, cfo, capex = amounts
            ratios = dict(cash_observation=cfo - capex)
            if revenue > 0:
                ratios.update(cfo_to_revenue=cfo / revenue, cash_observation_to_revenue=(cfo - capex) / revenue)
        quality_rows.append(dict(group=group, period=period, kind=kind, count=count,
            scope_count=scope_counts[group], components=[str(v) for v in amounts],
            ratios={k: str(v) for k, v in ratios.items()}, state='available' if ratios else 'nonpositive_denominator'))
    margins = []
    for (group, period), (count, a, b, c, d) in sorted(comparisons.items()):
        margins.append(dict(group=group, period=period, count=count, components=list(map(str, (a, b, c, d))),
            change_pp=str(((a / b - 1) - (c / d - 1)) * 100) if b > 0 and d > 0 else None))
    contributions = []
    for period in periods:
        selected = [r for r in result if r['period'] == period.isoformat() and r['metric'] == 'net_income_parent' and r['basis'] == 'quarter']
        total = next((r for r in selected if r['group'] == 'nonfinancial'), None)
        sectors = [r for r in selected if r['group'].startswith('industry:')]
        if total:
            for key in ('current', 'prior'):
                if sum((Decimal(r[key]) for r in sectors if r['paired_count']), ZERO) != (Decimal(total[key]) if total['paired_count'] else ZERO):
                    raise ValueError('行业贡献金额未闭合')
            for r in sectors:
                delta = Decimal(r['current']) - Decimal(r['prior']) if r['paired_count'] else None
                denominator = Decimal(total['prior']) if total['paired_count'] else ZERO
                contributions.append(dict(group=r['group'], period=r['period'], count=r['paired_count'],
                    delta=str(delta) if delta is not None else None,
                    contribution_pp=str(delta / denominator * 100) if delta is not None and denominator > 0 else None))
    return dict(contract=CONTRACT, period=end.isoformat(), periods=[p.isoformat() for p in periods],
        scope_count=len(scope), current_record_count=len(current_records), groups=group_names,
        scope_counts=dict(scope_counts), cohorts=list(cohorts.values()), aggregates=result,
        quality=quality_rows, acceleration=margins, contributions=contributions, diagnostics=dict(diagnostics),
        balance_structure=[dict(group=g, period=p, metric=m, count=n, scope_count=scope_counts[g],
            amount=str(v), assets=str(a), share=str(v/a) if a > 0 else None)
            for (g, p, m), (n, v, a) in sorted(structure.items())])


def prepare(args):
    end = date.fromisoformat(args.period)
    at = datetime.fromisoformat(args.as_of.replace('Z', '+00:00'))
    if end != quarter(end) or at.tzinfo is None or at.date() < end or not 1 <= args.quarters <= 40:
        raise ValueError('须提供季末、带时区截止及1—40季窗口')
    root = workspace_path().resolve()
    output = Path(args.output).resolve()
    if not output.is_relative_to(root / 'derived') or output.exists():
        raise ValueError('输出须为workspace/derived下尚不存在的目录')
    database, native = Path(args.database).resolve(strict=True), Path(args.native).resolve(strict=True)
    if any(Path(str(path) + suffix).exists() for path in (database, native) for suffix in ('.wal', '-wal', '-journal')):
        raise ValueError('来源有未完成写日志，先完成既有发布')
    hashes = {str(path.relative_to(root)): file_digest(path) for path in (database, native)}
    with sqlite3.connect(native.as_uri() + '?mode=ro', uri=True) as conn:
        if snapshot_metadata(conn) is None:
            raise ValueError('须提供当前原生消费快照')
        scope = publication_scope(conn)
        roles = {c['ticker']: ('financial' if c['model_scope']['status'] == 'outside_financial_scope' else
                 'nonfinancial' if c['model_scope']['status'] == 'nonfinancial_by_reference' else 'unknown')
                 for c in input_contexts(conn)}
    output.mkdir(parents=True)
    (output / 'scope.json').write_text(json.dumps(scope, ensure_ascii=False), encoding='utf-8')
    command = [str(Path(args.binary).resolve(strict=True)), 'export-financial-snapshot', str(database),
        '--output', str(output / 'standard'), '--scope-file', str(output / 'scope.json'),
        '--fields', ','.join(FIELDS), '--from', quarter(end, args.quarters + 7).isoformat(),
        '--period', args.period, '--as-of', args.as_of]
    with (output / 'export.log').open('w') as log:
        subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True)
    with localcontext() as context:
        context.prec = 64
        data = aggregate(output / 'standard', scope, roles, end, args.quarters)
    if hashes != {str(p.relative_to(root)): file_digest(p) for p in (database, native)}:
        raise ValueError('读取期间来源发生改变，须重新冻结后运行')
    def save(name, body):
        (output / name).write_text(json.dumps(body, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    save('data.json', data)
    save('module-status.json', dict(core='prepared_not_authored', consensus='local_same_definition_required',
        index_returns='local_same_definition_required', custom_groups='group_policy_missing',
        balance_structure='line_coverage_requires_review_not_automatically_complete',
        forecasts='not_generated', valuation='not_performed'))
    save('sources.json', dict(contract=CONTRACT, information_as_of=args.as_of,
        created_at=datetime.now(timezone.utc).isoformat(), financial_vintage='current_snapshot_not_strict_pit',
        classification_vintage='existing_current_node_hierarchy_and_memberships_as_of_export',
        inputs=hashes, command=command,
        implementation={str(p.relative_to(Path(__file__).resolve().parents[3])): file_digest(p)
                        for p in (Path(__file__).resolve(), Path(__file__).resolve().parents[1] / 'data_sources/stock/metrics.py')},
        files={str(p.relative_to(root)): file_digest(p)
        for p in sorted((output / 'standard').iterdir()) if p.is_file()}))
    save('prepare.json', dict(status='prepared', contract=CONTRACT, period=args.period, scope_count=len(scope),
        current_record_count=data['current_record_count'], data_sha256=file_digest(output / 'data.json')))
    print(json.dumps(dict(status='prepared', directory=str(output), scope_count=len(scope)), ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    command = commands.add_parser('prepare', help='只读冻结范围、标准宽行和同公司统计；不生成结论或自动发布')
    command.add_argument('--database', default=str(workspace_path('alphalake.duckdb')))
    command.add_argument('--native', default=str(workspace_path('valuation.sqlite')))
    command.add_argument('--binary', default='./alphalake')
    command.add_argument('--period', required=True)
    command.add_argument('--as-of', required=True)
    command.add_argument('--quarters', type=int, default=12)
    command.add_argument('--output', required=True)
    args = parser.parse_args()
    prepare(args)


if __name__ == '__main__':
    main()
