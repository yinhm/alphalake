from datetime import date
from types import SimpleNamespace

import pytest

from tools import story_contrast as sc


def test_contrast_reports_joint_changes_and_rejects_mixed_facts(monkeypatch):
    report = SimpleNamespace(tickers=['SHSE:688018'], financial_period=date(2026, 9, 30),
                             information_as_of='cutoff', limitations=['只作诊断'])
    monkeypatch.setattr(sc, 'read_report', lambda _: report)

    def model(rate, value):
        return dict(reference_snapshot=dict(id='r'), inputs=dict(prepared_ttm=dict(revenue=10),
                    valuation_assumptions=dict(rate=rate)), cost_of_capital=dict(wacc=rate),
                    final=dict(value_per_share=value), dcf=dict(revenue_projections=[10],
                    nopat_projections=[2], reinvestment_projections=[1], fcff_projections=[1],
                    terminal_growth=0, terminal_wacc=rate, terminal_roic=rate, terminal_nopat=2,
                    terminal_reinvestment=0, terminal_fcff=2, pv_cash_flows_sum=1,
                    pv_terminal_value=value-1, value_as_going_concern=value, value_of_equity=value))

    cases = {'a': model(.08, 12), 'b': model(.09, 10)}
    monkeypatch.setattr(sc, 'scenario', lambda report, key: (cases[key], {}, {}))
    out = sc.contrast('report', 'a', 'b')
    assert out['delta']['value_per_share'] == -2
    assert out['delta']['terminal_roic'] == pytest.approx(.01)
    assert out['inputs_changed'][0]['path'] == '/valuation_assumptions/rate'
    assert out['limitations'] == report.limitations
    cases['b']['dcf']['pv_terminal_value'] = 8
    with pytest.raises(ValueError, match='衔接'):
        sc.contrast('report', 'a', 'b')
    cases['b']['inputs']['prepared_ttm']['revenue'] = 11
    with pytest.raises(ValueError, match='跨基期'):
        sc.contrast('report', 'a', 'b')
    cases['b']['reference_snapshot']['id'] = 'x'
    with pytest.raises(ValueError, match='参考版本'):
        sc.contrast('report', 'a', 'b')


def test_return_path_separates_book_and_marginal_returns():
    dcf = dict(discount_factors=[1/1.1, 1/1.1/1.08], implied_roic_projections=[None, .14],
               implied_roic_terminal=.12, terminal_roic=.08, terminal_wacc=.08)
    rows = [dict(year=i, implied_book_roic=value,
                 incremental_return_bridge=dict(status='not_inferred_from_explicit_budget', funded_year=None))
            for i, value in enumerate([None, .14], 1)]
    review = dict(forecast=rows, terminal=dict(implied_book_roic=.12, assumed_marginal_roic=.08),
                  economic_checks=dict(terminal_transition={}))
    result = dict(dcf=dcf)
    path = sc.return_path(result, review)
    assert path['years'][0]['book_spread'] is None
    assert path['years'][1]['book_spread'] == pytest.approx(.06)
    assert path['years'][1]['incremental_nopat_per_reinvestment'] is None
    assert path['terminal']['book_spread'] == pytest.approx(.04)
    assert path['terminal']['marginal_spread'] == 0
    rows[0]['incremental_return_bridge'].update(status='computed', funded_year=2,
                                               incremental_nopat_per_reinvestment=0)
    assert sc.return_path(result, review)['years'][0]['incremental_nopat_per_reinvestment'] == 0
    dcf['terminal_roic'] = .12
    with pytest.raises(ValueError, match='终值资本回报'):
        sc.return_path(result, review)
    dcf['discount_factors'][1] = 0
    with pytest.raises(ValueError, match='折现因子'):
        sc.return_path(result, review)
