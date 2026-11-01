"""季度综述的可比样本、亏损、期间及行业贡献；不读取外层workspace。"""
from datetime import date
from decimal import Decimal
import json

import pytest

from tools.quarterly_review import aggregate, growth, industry_root, METRICS


@pytest.fixture
def source(tmp_path):
    def save(name, rows):
        (tmp_path / (name + '.jsonl')).write_text(''.join(json.dumps(r) + '\n' for r in rows))
    scope = [dict(instrument_id=i, ticker=f'SZSE:30000{i}', name=f'合成{i}') for i in range(1, 5)]
    save('companies', scope)
    fields = {m.source: ('instant' if m.kind == 'balance' else 'ytd') for m in METRICS}
    fields.update({m.direct: 'quarter' for m in METRICS if m.direct})
    save('fields', [dict(field=f, unit='CNY', period_basis=b, valid_from='1900-01-01', valid_to=None) for f, b in fields.items()])
    save('industry_nodes', [dict(node_id=10, parent_node_id=None, level=1, name='甲行业'),
        dict(node_id=11, parent_node_id=10, level=3, name='甲细分'),
        dict(node_id=20, parent_node_id=None, level=1, name='乙行业')])
    save('industries', [dict(instrument_id=i, industry_memberships=[dict(taxonomy_code='tdx_shenwan_industry', node_id=n)]) for i, n in ((1, 11), (2, 20))])
    records = []
    for i, current, prior in ((1, '100', '50'), (2, '-20', '-10'), (3, '0', '0'), (4, None, '25')):
        for period, amount in (('2025-09-30', prior), ('2026-09-30', current)):
            records.append(dict(instrument_id=i, code=f'30000{i}', period=period, source_record_id=i * 10 + (1 if period.startswith('2026') else 0), net_income_parent=amount))
        if i == 1:
            records[-2].update(net_income_parent_ytd='60', revenue_cumulative='600', total_assets='200', equity_parent='100')
            records[-1].update(net_income_parent_ytd='120', revenue_cumulative='1200', total_assets='400', equity_parent='200')
            records.append(dict(instrument_id=1, code='300001', period='2025-12-31', source_record_id=12,
                net_income_parent_ytd='90', revenue_cumulative='900'))
    save('records', records)
    save('record_states', [])
    save('conflicts', [])
    roles = {s['ticker']: role for s, role in zip(scope, ('nonfinancial', 'nonfinancial', 'financial', 'unknown'))}
    return tmp_path, scope, roles, save, records


def calculate(source):
    directory, scope, roles, _, _ = source
    return aggregate(directory, scope, roles, date(2026, 9, 30), 1)


def profit(result, group):
    return next(r for r in result['aggregates'] if r['group'] == group and r['metric'] == 'net_income_parent' and r['basis'] == 'quarter')


def test_same_company_totals_losses_missing_and_contribution_closure(source):
    result = calculate(source)
    assert result['scope_count'] == 4
    row = profit(result, 'nonfinancial')
    assert (row['current'], row['prior'], row['paired_count'], row['yoy']) == ('80', '40', 2, '1')
    assert profit(result, 'financial')['state'] == 'zero_base'
    missing = profit(result, 'unknown')
    assert missing['state'] == 'missing_pair' and missing['current'] is None
    assert missing['scope_count'] == 1 and missing['paired_count'] == 0
    contributions = {r['group']: r for r in result['contributions']}
    assert Decimal(contributions['industry:10']['contribution_pp']) == 125
    assert Decimal(contributions['industry:20']['contribution_pp']) == -25
    dupont = next(r for r in result['quality'] if r['group'] == 'nonfinancial' and r['kind'] == 'dupont')
    assert dupont['count'] == 1
    assert dupont['components'] == ['150', '1500', '300', '150']
    ratios = {k: Decimal(v) for k, v in dupont['ratios'].items()}
    assert ratios['net_margin'] * ratios['asset_turnover'] * ratios['equity_multiplier'] == ratios['roe']
    equity = next(r for r in result['balance_structure'] if r['group'] == 'nonfinancial' and r['metric'] == 'equity_parent')
    assert equity['count'] == 1 and Decimal(equity['share']) == Decimal('0.5')


def test_conflicts_and_rejected_direct_values_do_not_enter_totals(source):
    _, _, _, save, _ = source
    save('conflicts', [dict(code='300001', period='2026-09-30')])
    save('record_states', [dict(source_record_id=21, rule_code='rejected_test', fields=['net_income_parent'])])
    result = calculate(source)
    assert profit(result, 'nonfinancial')['paired_count'] == 0
    assert result['diagnostics']['conflicting_report'] == 1
    assert result['diagnostics']['rejected_test'] == 1


def test_duplicate_period_and_units_fail_explicitly(source):
    _, _, _, save, records = source
    save('records', [records[0], records[0]])
    with pytest.raises(ValueError, match='重复证券报告期'):
        calculate(source)
    save('fields', [dict(field='net_income_parent', unit='万元', period_basis='quarter')])
    with pytest.raises(ValueError, match='单位或期间'):
        calculate(source)


def test_hierarchy_cycles_missing_parents_and_multiple_roots_are_unresolved():
    member = lambda i: dict(taxonomy_code='tdx_shenwan_industry', node_id=i)
    nodes = {1: dict(level=1, parent_node_id=None, name='甲'), 2: dict(level=1, parent_node_id=None, name='乙'),
             3: dict(level=3, parent_node_id=3, name='循环')}
    assert industry_root([member(3)], nodes) is None
    assert industry_root([member(99)], nodes) is None
    assert industry_root([member(1), member(2)], nodes) is None
    assert industry_root([member(1)], nodes) == (1, '甲')
    assert growth(Decimal(5), Decimal(-10))['state'] == 'turn_profit'
    assert growth(Decimal(-20), Decimal(10))['yoy'] == '-3'
