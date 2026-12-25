from datetime import date
from types import SimpleNamespace

import pytest

from tools import story_contrast as sc


def test_steady_bridge_distinguishes_growth_limit_capital_intensity_and_tax_timing():
    dcf = dict(terminal_revenue=101, terminal_margin=.1, terminal_growth=.01, terminal_nopat=9,
               terminal_roic=.09, terminal_reinvestment=1, terminal_fcff=8,
               terminal_cash_tax=1.1, terminal_first_year_cash_tax=.7,
               forecast_parameters={'growth_perpetuity_rate': dict(value=.01, source='explicit_stable_capped',
                                                                    basis='source')},
               revenue_projections=[100], reinvestment_projections=[4], nopat_projections=[10],
               fcff_projections=[6])
    a = dict(stable_growth_rate=.02, roic_stable_override=None)
    result = dict(inputs=dict(valuation_assumptions=a, macro_inputs=dict(risk_free_rate=.01),
                              adjustment_inputs=dict(has_r_and_d=False)), dcf=dcf)
    review = dict(forecast=[dict(growth=.02)], economic_checks=dict(terminal_transition=dict(
        fcff_change_from_last_year_million_cny=2)))
    point = sc.steady_bridge(result, review, 150)
    assert point['growth_input'] == point['last_growth'] and point['growth_adjustment'] == -.01
    assert point['normal_fcff_change'] == point['lower_investment'] + point['nopat_change'] == 2
    assert point['first_fcff'] == pytest.approx(8.4)
    assert point['linked_to_wacc']
    assert point['turnover_test'] == dict(at_constant_turnover=1.5, last_less_constant=2.5,
                                          constant_less_normal=.5)
    a.update(stable_growth_rate=.01, roic_stable_override=.09)
    point = sc.steady_bridge(result, review, 0)
    assert not point['linked_to_wacc'] and point['growth_adjustment'] == 0
    assert point['turnover_test'] is None
    dcf['reinvestment_projections'] = [.5]
    dcf['fcff_projections'] = [9.5]
    review['economic_checks']['terminal_transition']['fcff_change_from_last_year_million_cny'] = -1.5
    assert sc.steady_bridge(result, review, 50)['lower_investment'] == -.5
    dcf['terminal_fcff'] += .1
    with pytest.raises(ValueError, match='未衔接'):
        sc.steady_bridge(result, review, 50)


def test_draft_return_path_rejects_changed_transition(monkeypatch):
    from tools import review_native_policy
    review = dict(forecast=[], terminal={}, economic_checks=dict(terminal_transition={'value': 1}))
    monkeypatch.setattr(sc, 'draft_model', lambda *_: ({}, review, {}))
    monkeypatch.setattr(review_native_policy, 'review_report', lambda _: dict(
        review, economic_checks=dict(terminal_transition={'value': 2})))
    with pytest.raises(ValueError, match='重放'):
        sc.returns('draft', 'main', draft=True)


def test_budget_bridge_separates_research_and_keeps_unknowns():
    dcf = dict(reinvestment_projections=[100], terminal_growth=.02,
               terminal_reinvestment=60, terminal_nopat=102, terminal_fcff=42)
    transition = dict(continued_explicit_budget_reinvestment_million_cny=102,
                      fcff_rule_change_million_cny=42)
    review = dict(economic_checks=dict(terminal_transition=transition))
    point = sc.budget_bridge(dcf, review, None)
    assert point['split'] is None and point['positive_only_after_switch']
    assert point['fcff_at_continued_budget'] == 0
    review.update(forecast=[dict(research_net_investment_million_cny=0)],
                  terminal=dict(research_capital=dict(net_investment_million_cny=8,
                                nonresearch_net_investment_million_cny=52)))
    split = sc.budget_bridge(dcf, review, {})['split']
    assert split['research_release'] == -8 and split['other_release'] == 50
    review['terminal']['research_capital']['nonresearch_net_investment_million_cny'] = 50
    with pytest.raises(ValueError, match='净研发'):
        sc.budget_bridge(dcf, review, {})
    transition['fcff_rule_change_million_cny'] = 40
    with pytest.raises(ValueError, match='延续预算'):
        sc.budget_bridge(dcf, review, None)


def test_contrast_reports_joint_changes_and_rejects_mixed_facts(monkeypatch):
    report = SimpleNamespace(tickers=['SHSE:688018'], financial_period=date(2026, 9, 30),
                             information_as_of='cutoff', limitations=['只作诊断'])
    monkeypatch.setattr(sc, 'read_report', lambda _: report)

    def model(rate, value):
        return dict(reference_snapshot=dict(id='r'), inputs=dict(prepared_ttm=dict(revenue=10),
                    valuation_assumptions=dict(rate=rate)), cost_of_capital=dict(wacc=rate),
                    final=dict(value_per_share=value), dcf=dict(revenue_projections=[10],
                    ebit_projections=[3], cash_tax_projections=[1], discount_factors=[.9],
                    nopat_projections=[2], reinvestment_projections=[1], fcff_projections=[1],
                    terminal_growth=0, terminal_margin=.3, terminal_wacc=rate, terminal_roic=rate,
                    terminal_revenue=10, terminal_cash_tax=1, terminal_value_firm=(value-.9)/.9,
                    terminal_tax_transition_value=(value-.9)/.9-2/rate,
                    implied_roic_terminal=.2, terminal_nopat=2,
                    terminal_reinvestment=0, terminal_fcff=2, pv_cash_flows_sum=.9,
                    pv_terminal_value=value-.9, value_as_going_concern=value, value_of_equity=value))

    cases = {'a': model(.08, 12), 'b': model(.09, 10)}
    monkeypatch.setattr(sc, 'scenario', lambda report, key: (cases[key], {}, {}))
    out = sc.contrast('report', 'a', 'b')
    assert out['operating_bridge']['pv_effects']['terminal'] == pytest.approx(-2)
    assert sum(out['terminal_drivers']['pv_effects'].values()) == pytest.approx(-2)
    assert out['terminal_drivers']['adjusted_margin_split'] is None
    assert out['investment_path']['base'][0]['net_research'] is None
    assert out['joint_changes'] is None
    assert out['delta']['value_per_share'] == -2
    assert out['delta']['terminal_roic'] == pytest.approx(.01)
    assert out['delta']['terminal_margin'] == 0 and out['base_values']['terminal_margin'] == .3
    assert out['delta']['implied_roic_terminal'] == 0
    cases['b']['dcf'].update(terminal_margin=.27, terminal_cash_tax=.7, implied_roic_terminal=None)
    diff = sc.contrast('report', 'a', 'b')['delta']
    assert diff['terminal_margin'] == pytest.approx(-.03) and diff['implied_roic_terminal'] is None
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


def test_terminal_gap_separates_operating_scale_repricing_and_discount():
    a = dict(revenue_projections=[100], terminal_revenue=100, terminal_growth=0, terminal_margin=.2,
             terminal_cash_tax=4, terminal_reinvestment=0, terminal_fcff=16, terminal_wacc=.1,
             terminal_tax_transition_value=1, terminal_value_firm=161, pv_terminal_value=128.8,
             discount_factors=[.8])
    b = dict(a, revenue_projections=[80], terminal_revenue=84, terminal_growth=.05, terminal_margin=.25,
             terminal_cash_tax=5, terminal_reinvestment=8, terminal_fcff=8, terminal_wacc=.13,
             terminal_tax_transition_value=2, terminal_value_firm=102, pv_terminal_value=71.4,
             discount_factors=[.7])
    effects = sc.terminal_bridge(a, b)['pv_effects']
    assert effects == pytest.approx(dict(revenue=-25.6, margin=33.6, cash_tax=-8, reinvestment=-64,
                                         capitalization=16, tax_transition=.8, discount=-10.2))
    assert sum(sc.terminal_bridge(b, a)['pv_effects'].values()) == pytest.approx(57.4)
    assert sc.terminal_bridge(a, dict(b, discount_factors=[.9, .7])) is None
    assert not any(sc.terminal_bridge(a, a)['pv_effects'].values())
    with pytest.raises(ValueError, match='稳态条件'):
        sc.terminal_bridge(a, dict(b, terminal_growth=.13))
    for field in ['terminal_revenue', 'terminal_tax_transition_value', 'pv_terminal_value']:
        with pytest.raises(ValueError, match='终值现值'):
            sc.terminal_bridge(a, {**b, field: b[field]+1})


def test_terminal_drivers_separate_first_growth_and_reverse_without_order_bias():
    def scenario(last, growth, margin, tax, cost, ret, factor, transition, expense):
        sales = last * (1 + growth)
        earnings = sales * (margin - tax)
        pv = factor * (earnings * (1 - growth/ret) / (cost-growth) + transition)
        policy = dict(terminal_expense=5, terminal_deduction=6)
        return dict(inputs=dict(valuation_assumptions=dict(research_tax=policy)), dcf=dict(
            discount_factors=[factor], revenue_projections=[last], terminal_revenue=sales,
            terminal_growth=growth, terminal_wacc=cost, terminal_roic=ret, terminal_margin=margin,
            terminal_nopat=earnings, terminal_cash_tax=sales*tax, terminal_tax_transition_value=transition,
            terminal_first_year_tax_base=sales*expense-2, terminal_tax_base=sales*expense-1,
            pv_terminal_value=pv))

    a = scenario(100, 0, .2, .05, .1, .1, .8, 0, .18)
    b = scenario(100, .02, .2, .05, .1, .1, .8, 0, .18)
    move = sc.terminal_drivers(a, b)['pv_effects']
    assert move['first_growth'] == pytest.approx(2.4)
    assert move['growth_excess'] == 0
    assert sum(move.values()) == pytest.approx(2.4)
    c = scenario(80, .03, .18, .04, .09, .06, .75, 1, .19)
    change = sc.terminal_drivers(a, c)
    terms = change['pv_effects']
    assert terms['growth_excess'] < 0 and terms['adjusted_margin'] < 0
    assert terms['tax_transition'] == .75
    split = change['adjusted_margin_split']
    assert split['expense_margin'] > 0 and sum(split.values()) == pytest.approx(terms['adjusted_margin'])
    assert sc.terminal_drivers(c, a)['pv_effects'] == pytest.approx({k: -v for k, v in terms.items()})
    c['dcf']['terminal_roic'] = None
    with pytest.raises(ValueError, match='终值驱动'):
        sc.terminal_drivers(a, c)
    assert sc.terminal_drivers(a, scenario(0, 0, .2, .05, .1, .1, .8, 0, .18)) is None
    assert sc.terminal_drivers(a, scenario(100, -.01, .2, .05, 0, .1, .8, 0, .18)) is None
    c['dcf']['terminal_roic'] = .09
    with pytest.raises(ValueError, match='终值驱动'):
        sc.terminal_drivers(a, c)
    c['dcf']['discount_factors'].append(.7)
    assert sc.terminal_drivers(a, c) is None


def test_contrast_cli_accepts_draft_options_in_either_order():
    parser = sc.parser_for_contrast()
    assert sc.parse_args(parser, ['model', '--draft', 'renew']) == sc.parse_args(parser, ['model', 'renew', '--draft'])
    assert sc.parse_args(parser, ['report', '--history', '--peer', 'peer']).peer == ['peer']
    for args in ([], ['--draft'], ['--history', 'renew'], ['--draft', '--candidate', 'model']):
        with pytest.raises(SystemExit):
            sc.parse_args(parser, ['report', *args])


def test_draft_contrast_checks_both_replays_and_binds_ticker(monkeypatch):
    calls = []

    def draft(target, prefix, ticker=None):
        calls.append((prefix, ticker))
        return dict(ticker='SHSE:688018'), prefix, {}

    def verify(result, review):
        if review == 'delay':
            raise ValueError('对照重放失败')

    monkeypatch.setattr(sc, 'draft_model', draft)
    monkeypatch.setattr(sc, 'verify_review', verify)
    with pytest.raises(ValueError, match='不同'):
        sc.contrast('draft', 'main', 'main', draft=True)
    with pytest.raises(ValueError, match='对照重放失败'):
        sc.contrast('draft', 'main', 'delay', draft=True)
    assert calls == [('main', None), ('delay', 'SHSE:688018')]


def test_joint_changes_show_implicit_budget_shift_and_keep_recovery_year():
    def case(expenses):
        return dict(inputs=dict(valuation_assumptions=dict(research_tax=dict(expenses=expenses))),
                    dcf=dict(fcff_projections=[0, 0], research_amortization_projections=[5, 5]))

    base, other = case([10, 10]), case([8, 10])
    years = [dict(year=1, revenue=-20, adjusted_ebit=-6, cash_tax=-1, net_reinvestment=0, fcff=-5),
             dict(year=2, revenue=0, adjusted_ebit=0, cash_tax=0, net_reinvestment=3, fcff=-3)]
    first, second = sc.joint_changes(base, other, years)
    assert first == dict(year=1, research_expense=-2, net_research=-2, expense_ebit=-4,
                         other_net_cost=-14, net_other=2)
    assert second['net_other'] == 3 and second['research_expense'] == 0
    other['dcf']['research_amortization_projections'][1] = 4
    assert sc.joint_changes(base, other, years)[1]['net_other'] == 2
    with pytest.raises(ValueError, match='非研发投入'):
        sc.joint_changes(base, other, [dict(years[0], fcff=0)])
    with pytest.raises(ValueError, match='研发费用'):
        sc.joint_changes(base, case([None, 0]), years)
    other['inputs']['valuation_assumptions']['research_tax'] = None
    assert sc.joint_changes(base, other, years) is None


def test_growth_recovers_before_revenue_and_zero_has_no_growth_base():
    def path(sales):
        return dict(revenue_projections=sales, ebit_projections=[0]*4, cash_tax_projections=[0]*4,
                    nopat_projections=[0]*4, reinvestment_projections=[0]*4, fcff_projections=[0]*4,
                    discount_factors=[1]*4, pv_cash_flows_sum=0, pv_terminal_value=0, value_as_going_concern=0)

    base = path([100, 110, 121, 0])
    first, same, caught, zero = sc.operating_bridge(base, path([80, 88, 121, 0]))['years']
    assert first['growth_delta'] is first['growth_to_base'] is None
    assert same['growth_delta'] == 0 and same['revenue_gap_ratio'] == -.2
    assert same['growth_to_base'] == .375
    assert caught['revenue_gap_ratio'] == 0 and caught['growth_delta'] == pytest.approx(.275)
    assert caught['cumulative_revenue'] == -42
    assert sc.operating_bridge(base, path([80, 130, 121, 0]))['years'][2]['cumulative_revenue'] == 0
    assert zero['revenue_gap_ratio'] is zero['growth_to_base'] is None
    restart = sc.operating_bridge(base, path([0, 88, 121, 0]))['years'][1]
    assert restart['growth_delta'] is restart['growth_to_base'] is None


def test_operating_bridge_separates_sales_margin_tax_release_and_unmatched_years():
    a = dict(revenue_projections=[100], ebit_projections=[20], cash_tax_projections=[4],
             nopat_projections=[16], reinvestment_projections=[5], fcff_projections=[11],
             discount_factors=[.9], pv_cash_flows_sum=9.9, pv_terminal_value=50, value_as_going_concern=59.9)
    b = dict(revenue_projections=[120, 140], ebit_projections=[18, 14], cash_tax_projections=[3, 2],
             nopat_projections=[15, 12], reinvestment_projections=[-1, 2], fcff_projections=[16, 10],
             discount_factors=[.8, .7], pv_cash_flows_sum=19.8, pv_terminal_value=40, value_as_going_concern=59.8)
    result = sc.operating_bridge(a, b)
    year, = result['years']
    assert (year['revenue_at_base_margin'], year['margin_effect']) == (4, -6)
    assert (year['cash_tax'], year['nopat'], year['net_reinvestment'], year['fcff']) == (-1, -1, -6, 5)
    assert result['pv_effects'] == pytest.approx(dict(cashflow=4.5, discount=-1.6, unmatched_years=7, terminal=-10))
    assert sc.operating_bridge(b, a)['pv_effects']['unmatched_years'] == -7
    a['revenue_projections'] = [0]
    assert sc.operating_bridge(a, b)['years'][0]['margin_effect'] is None
    with pytest.raises(ValueError, match='利润'):
        sc.operating_bridge(a, dict(b, cash_tax_projections=[4, 2]))
    with pytest.raises(ValueError, match='现值'):
        sc.operating_bridge(a, dict(b, discount_factors=[.81, .7]))


def test_excess_horizon_preserves_losses_and_separates_growth_and_tax():
    years = [dict(opening_capital=100, economic_profit=-2), dict(economic_profit=3)]
    sources = dict(existing_excess=-12.1, growth_excess=5, tax_transition=-1)
    dcf = dict(discount_factors=[.9, .8], terminal_wacc=.1, value_as_going_concern=92.5)
    result = sc.excess_horizon(dcf, years, sources)
    assert result['explicit_by_year'] == pytest.approx([-1.8, 2.4])
    assert result['block_years'] == 2
    assert result['existing_next_block'] == pytest.approx(-2.1)
    assert result['existing_later'] == pytest.approx(-10)
    assert sc.excess_horizon(dcf, years, None) is None
    dcf['value_as_going_concern'] += 1
    with pytest.raises(ValueError, match='持续经营价值'):
        sc.excess_horizon(dcf, years, sources)


def test_economic_profit_change_keeps_old_capital_repricing_separate():
    first = sc.capital_test(100, 200, 20, .20, .10, None)
    assert first['economic_profit_change'] is None
    prior = dict(first, effective_discount_rate=.10, book_spread=.10)
    # 资本成本下降时，经济利润可上升，即使利润增量未覆盖新增资本占用费。
    point = sc.capital_test(125, 225, 21, 21/125, .08, prior)
    assert point['economic_profit_change'] == pytest.approx(dict(
        capital_change=25, nopat_change=1, capital_charge=2, after_capital_charge=-1,
        rate_effect=2, change=1))
    released = sc.capital_test(80, 0, 19, 19/80, .10, prior)
    assert released['economic_profit_change']['capital_charge'] == pytest.approx(-2)
    assert released['economic_profit_change']['change'] == pytest.approx(1)
    with pytest.raises(ValueError, match='经济利润变动'):
        sc.capital_test(100, 200, 20, .20, .10, dict(prior, nopat=21))


def test_return_path_separates_book_and_marginal_returns():
    dcf = dict(discount_factors=[1/1.1, 1/1.1/1.08], implied_roic_projections=[None, .14],
               research_amortization_projections=[1, 1], ebit_projections=[-2, 2], cash_tax_projections=[0, .6],
               revenue_projections=[10, 20], nopat_projections=[-2, 1.4], reinvestment_projections=[10, 5],
               fcff_projections=[-12, -3.6],
               terminal_revenue=18, terminal_nopat=1.8, implied_roic_terminal=.12, terminal_roic=.08, terminal_wacc=.08,
               terminal_growth=.02, terminal_tax_transition_value=-.5, terminal_value_firm=22,
               terminal_first_year_tax_base=1.3, terminal_tax_base=1.48,
               pv_terminal_value=22/1.1/1.08)
    rows = [dict(year=i, implied_book_roic=value,
                 incremental_return_bridge=dict(status='not_inferred_from_explicit_budget', funded_year=None))
            for i, value in enumerate([None, .14], 1)]
    rows[0].update(research_net_investment_million_cny=0, expense_basis_ebit_million_cny=-2)
    rows[1].update(research_net_investment_million_cny=.5, expense_basis_ebit_million_cny=1.5)
    review = dict(forecast=rows, terminal=dict(implied_book_roic=.12, assumed_marginal_roic=.08),
                  economic_checks=dict(terminal_transition={}))
    policy = dict(expenses=[1, 1.5], terminal_expense=1.5, terminal_deduction=2)
    result = dict(dcf=dcf, inputs=dict(valuation_assumptions=dict(research_tax=policy)),
                  ltm_financials=dict(consolidated_book_equity=3, bv_debt=1,
                  cash_and_marketable_securities=6), adjusted=dict(value_of_research_asset=2,
                                                                  pv_of_operating_leases=0))
    path = sc.return_path(result, review)
    assert path['years'][0]['cash_sources']['net_research'] == 0
    assert path['years'][1]['cash_sources'] == pytest.approx(dict(
        net_research=.5, expense_ebit_less_cash_tax=.9, net_other=4.5, fcff=-3.6))
    dcf['fcff_projections'][1] = -3.1
    with pytest.raises(ValueError, match='扣回净研发'):
        sc.return_path(result, review)
    dcf['fcff_projections'][1] = -3.6
    assert path['budget_bridge'] is None
    assert path['excess_pv'] is None
    assert path['years'][0]['book_spread'] is None
    assert path['years'][1]['book_spread'] == pytest.approx(.06)
    assert path['years'][1]['incremental_nopat_per_reinvestment'] is None
    assert path['terminal']['book_spread'] == pytest.approx(.04)
    assert path['terminal']['marginal_spread'] == 0
    assert path['years'][0]['economic_profit'] is None and path['years'][1]['spread_change'] is None
    assert path['years'][1]['margin_parts'] == pytest.approx(dict(
        adjusted_ebit=.1, expense_ebit=.075, net_research=.025, cash_tax=.03))
    assert path['years'][1]['economic_profit'] == pytest.approx(.6)
    assert path['years'][1]['economic_profit_change'] is None
    assert path['terminal']['economic_profit_change']['capital_charge'] == pytest.approx(.4)
    assert path['terminal']['economic_profit_change']['after_capital_charge'] == pytest.approx(0)
    assert path['terminal']['spread_change'] == pytest.approx(dict(margin=.06, turnover=-.08, discount_rate=0))
    assert path['terminal']['opening_capital'] == 15
    assert path['terminal']['expense_margins'] == pytest.approx(dict(
        last_explicit=.075, first_terminal=.1, normalized=.11))
    assert path['terminal']['pv_sources'] == pytest.approx(dict(
        capital=15/1.1/1.08, existing_excess=7.5/1.1/1.08, growth_excess=0, tax_transition=-.5/1.1/1.08))
    dcf['reinvestment_projections'][1] = -5
    dcf['fcff_projections'][1] = 6.4
    with pytest.raises(ValueError, match='期初资本'):
        sc.return_path(result, review)
    dcf['reinvestment_projections'][1] = 5
    dcf['fcff_projections'][1] = -3.6
    rows[0]['incremental_return_bridge'].update(status='computed', funded_year=2,
                                               incremental_nopat_per_reinvestment=0)
    assert sc.return_path(result, review)['years'][0]['incremental_nopat_per_reinvestment'] == 0
    rows[1].update(research_net_investment_million_cny=1, expense_basis_ebit_million_cny=1)
    with pytest.raises(ValueError, match='净研发'):
        sc.return_path(result, review)
    result['inputs']['valuation_assumptions']['research_tax'] = None
    path = sc.return_path(result, review)
    assert 'net_research' not in path['years'][1]['margin_parts']
    assert path['years'][1]['cash_sources'] is None
    assert path['terminal']['expense_margins'] is None
    dcf['terminal_roic'] = .12
    with pytest.raises(ValueError, match='终值资本回报'):
        sc.return_path(result, review)
    dcf['discount_factors'][1] = 0
    with pytest.raises(ValueError, match='折现因子'):
        sc.return_path(result, review)


def test_terminal_sources_keep_signed_returns_and_reconcile_tax_tail():
    dcf = dict(terminal_wacc=.1, terminal_growth=.04, terminal_roic=.2, terminal_nopat=9,
               terminal_tax_transition_value=2, discount_factors=[.5],
               terminal_value_firm=122, pv_terminal_value=61)
    assert sc.terminal_sources(dcf, 100, -1) == pytest.approx(dict(
        capital=50, existing_excess=-5, growth_excess=15, tax_transition=1))
    assert sc.terminal_sources(dcf, None, None) is None
    assert sc.terminal_sources(dict(dcf, terminal_wacc=0, terminal_growth=-.01), 100, 9) is None
    with pytest.raises(ValueError, match='终值来源'):
        sc.terminal_sources(dict(dcf, terminal_tax_transition_value=0), 100, -1)
    with pytest.raises(ValueError, match='终值来源'):
        sc.terminal_sources(dict(dcf, pv_terminal_value=62), 100, -1)


def test_history_preserves_calendar_gaps_and_comparison_basis(monkeypatch):
    from copy import deepcopy

    raw = [dict(fiscal_year=y, revenues=100, ebit=profit, earnings_before_tax=None,
                total_tax_expense=0) for y, profit in [(2025, 10), (2023, 0), (2022, 12), (2021, -1)]]
    inputs = dict(raw_financials=raw, period_date_10k='2025-12-31',
                  prepared_ttm=dict(financials=dict(revenues=100, ebit=15), period_end='2026-09-30', information_as_of='2026-11-01T00:00:00Z',
                                    provenance={'source_database_sha256': 'test'}),
                  adjustment_inputs=dict(has_operating_leases=False, has_r_and_d=True, amortization_period_n=5))
    cash = dict(historical_margin_by_year=[None]*4, historical_s_c_by_year=[1]*4,
                historical_roic_by_year=[None]*4)
    rows = [dict(year=r['fiscal_year'], research_adjusted_margin=None, research_adjusted_sales_to_capital=1,
                 unavailable_research_cohort_years=[], missing_balance_inputs=[]) for r in raw]
    review = dict(margin_bridge=dict(model_input_margin=.15),
                  capital=dict(historical_adjusted_roic=[None]*4), sustainability_evidence=dict(annual_rows=rows),
                  forecast=[dict(year=1, revenue_million_cny=100, expense_basis_ebit_million_cny=0)])
    peer = deepcopy(inputs)
    peer['raw_financials'][0]['ebit'] = 5

    def load(key, prefix):
        report = SimpleNamespace(tickers=[key], financial_period=date(2026, 9, 30), limitations=[])
        return report, dict(inputs=inputs if key == 'A' else peer, cashflow=cash), review, {}

    monkeypatch.setattr(sc, 'loaded', load)
    # 2024 缺年，2023 有真实零利润，2022 的期初资本来自 2021。
    for i, rate in enumerate([.1, 0, .12, -.01]):
        rows[i]['research_adjusted_margin'] = cash['historical_margin_by_year'][i] = rate
    rows[-1]['research_adjusted_sales_to_capital'] = cash['historical_s_c_by_year'][-1] = 2
    out = sc.history('A', 'main', ['B'])
    assert out['annual'][2025]['sales_to_opening_capital'] is None
    assert out['annual'][2023]['adjusted_ebit_on_opening_capital'] == 0
    assert out['annual'][2022]['adjusted_ebit_on_opening_capital'] == pytest.approx(.24)
    assert out['annual'][2022]['adjusted_roic'] is None
    rows[-1]['research_adjusted_sales_to_capital'] = cash['historical_s_c_by_year'][-1] = -1
    assert sc.history('A', 'main', [])['annual'][2022]['sales_to_opening_capital'] is None
    assert out['ttm_ebit_margin'] == .15
    assert out['annual'][2024] is None and out['annual'][2023]['ebit_margin'] == 0
    assert out['annual'][2023]['missing_ebt'] and not out['annual'][2023]['missing_tax']
    assert out['forecast_tests'][0] == dict(year=1, status='diagnostic', expense_margin=0,
                                            observed=4, reached=3, longest=2)
    assert out['peers'][0]['ebit_margin_gaps'][2025] == pytest.approx(.05)
    assert out['peers'][0]['ebit_margin_gaps'][2024] is None
    with pytest.raises(ValueError, match='重复'):
        sc.history('A', 'main', ['A'])
    peer['prepared_ttm']['provenance']['source_database_sha256'] = 'different'
    with pytest.raises(ValueError, match='财务来源'):
        sc.history('A', 'main', ['B'])
    inputs['adjustment_inputs']['has_operating_leases'] = True
    assert sc.history('A', 'main', [])['forecast_tests'][0]['status'] == 'lease_scope_requires_review'
    assert sc.history('A', 'main', [])['annual'][2022]['sales_to_opening_capital'] is None
    raw[0]['fiscal_year'] = 2022
    with pytest.raises(ValueError, match='重复财年'):
        sc.history('A', 'main', [])


def test_investment_path_keeps_release_and_research_inside_total():
    result = dict(inputs=dict(valuation_assumptions=dict(research_tax=dict(expenses=[5, 4]))),
                  dcf=dict(revenue_projections=[90, 110], reinvestment_projections=[8, -2],
                           fcff_projections=[-3, 7], research_amortization_projections=[2, 5]))
    first, last = sc.investment_path(result)
    assert first['net_other'] == 5
    assert last == dict(year=2, revenue=110, invested=8, released=2, net=6, fcff=4,
                        research_expense=9, net_research=2, net_other=4)
    result['dcf']['research_amortization_projections'].pop()
    with pytest.raises(ValueError, match='研发路径长度'):
        sc.investment_path(result)
