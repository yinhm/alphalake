from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from tools import story_maintenance as audit


def test_capital_window_keeps_unknown_and_rejects_wrong_company_or_date(tmp_path):
    row = dict(ticker='SZSE:300866', share_date='2026-09-30', close_date='2026-12-18')
    path = tmp_path / 'events.jsonl'
    def read(entry):
        path.write_text(json.dumps(entry))
        return audit.events_by_ticker(path, [row])[row['ticker']]
    assert read(dict(**row, status='unknown', reason='timeout'))['status'] == 'unknown'
    event = dict(ActionDate='2026-12-18T00:00:00Z', Source='tdx',
                 SourceCategory=1, RawC1=1, RawC2=0, RawC3=0, RawC4=0,
                 SourceRecordID='sz300866:2026-12-18:1:3ff0000000000000:'+':'.join(['0'*16]*3))
    item = dict(**row, status='review_events', events=[event], history_records=3,
                checked_at='2026-12-20T01:00:00Z')
    assert read(item)['events'] == [event]
    for bad in (dict(item, events=[event, event]), dict(item, events=[dict(event, RawC1=2)]),
                dict(item, close_date='2026-12-19'), dict(item, status='no_event_observed'),
                dict(item, events=[dict(event, SourceRecordID='sh600019:2026-12-18:1:abc')]),
                dict(item, events=[dict(event, ActionDate='2026-09-30T00:00:00Z')])):
        with pytest.raises(ValueError):
            read(bad)


def test_rate_sensitivity_requires_exact_economic_replay(monkeypatch):
    inputs = dict(macro_inputs=dict(risk_free_rate=.01), company_metrics=dict(cost_of_capital=.09))
    request = dict(inputs=inputs)
    saved = dict(ticker='SHSE:600019', inputs=inputs, cost_of_capital=dict(wacc=.09, cost_of_debt_pretax=.03),
                 dcf=dict(terminal_reinvestment=2, terminal_fcff=10, terminal_wacc=.08, terminal_growth=.01, terminal_roic=.09,
                          forecast_parameters=dict(cost_of_capital_stable_override=dict(source='explicit_input'),
                                                   growth_perpetuity_rate=dict(source='explicit_stable_capped')),
                          pv_cash_flows_sum=10, pv_terminal_value=20, fcff_projections=[11],
                          reinvestment_projections=[4], discount_factors=[.91],
                          revenue_projections=[100], ebit_projections=[20]),
                 final=dict(value_per_share=30))
    row = dict(ticker=saved['ticker'], report_id='test', condition_value_cny_per_share=30,
               research=dict(files=dict(request='req', result='out'), stages={}),
               model_source=dict(sha256='sha'))
    monkeypatch.setattr(audit, 'read_report', lambda _: None)
    monkeypatch.setattr(audit, 'registered_json', lambda _, k:
                        (request if k == 'req' else saved, SimpleNamespace(sha256='sha')))
    calls = []
    def calculate(client, req, meta):
        calls.append(req)
        body = deepcopy(saved)
        body['inputs'] = deepcopy(req['inputs'])
        if req != request:
            body['final']['value_per_share'] = 29
            body['dcf']['discount_factors'] = [.90]
        return body
    monkeypatch.setattr(audit, 'calculate', calculate)
    result = audit.replay(None, row, dict(native_rf=.02))
    assert result['sensitivity']['terminal_wacc_source'] == 'explicit_input'
    assert result['delta_per_share'] == -1 and result['changed_paths'] == ['discount_factors']
    assert len(calls) == 2 and inputs['macro_inputs']['risk_free_rate'] == .01
    changed = deepcopy(saved)
    changed['dcf']['fcff_projections'][0] += 1
    monkeypatch.setattr(audit, 'calculate', lambda *args: changed)
    result = audit.replay(None, row, dict(native_rf=.02))
    assert result['status'] == 'replay_changed' and result['changed_modules'] == ['dcf']
    assert 'sensitivity' not in result


@pytest.mark.parametrize('raw,expected', [
    ((10, 100, 20, 100), 'float_only'),
    ((10, 100, 10, 100), 'unchanged_at_source_precision'),
    ((10, 100, 10, 101), 'total_increase'),
    ((10, 100, 10, 99), 'total_decrease'),
    ((10, 100, 20, 0), 'unresolved'),
    ((0, 100, 10, 100), 'unresolved'),
])
def test_share_structure(raw, expected):
    event = dict(ActionType='share_capital_change', SourceCategory=5,
                 RawC1=raw[0], RawC2=raw[1], RawC3=raw[2], RawC4=raw[3])
    assert audit.effects(event) == [expected]


def test_combined_distribution_keeps_both_effects():
    event = dict(ActionType='distribution', SourceCategory=1, RawC1=2.5, RawC2=0, RawC3=3, RawC4=0,
                 CashDividendPer10=2.5, RightsPrice=0, BonusOrSplitPer10=3, RightsPer10=0)
    assert audit.effects(event) == ['cash_dividend', 'bonus_or_split']
    with pytest.raises(ValueError):
        audit.effects(dict(event, CashDividendPer10=0))


def test_capital_review_never_approves_comparison():
    row = dict(share_date='2026-09-30', close_date='2026-12-18')
    market = dict(status='reported_share_price_proxy', share_period=row['share_date'],
                  known_foreign_share_classes=[])
    current = dict(market=market, ttm=dict(shares_outstanding=21782.085632))
    anchor = dict(date='2026-06-05', total_shares=21782085000, conflict=False)
    item = dict(status='no_event_observed', base=anchor, latest=anchor)
    review = audit.capital_review(row, current, item)
    assert review['share_match'] == 'within_precision'
    assert review['status'] == 'manual_confirmation_required'
    market['known_foreign_share_classes'] = ['listed_h_shares']
    assert audit.capital_review(row, current, item)['reasons'] == ['foreign_class_proxy']
    anchor['total_shares'] += 1000000
    assert audit.capital_review(row, current, item)['share_match'] == 'conflict'
    anchor['conflict'] = True
    assert audit.capital_review(row, current, item)['share_match'] == 'unknown'
    anchor.update(date='2026-10-01', conflict=False)
    with pytest.raises(ValueError):
        audit.capital_review(row, current, item)


def test_same_share_count_does_not_cancel_cash_or_rights():
    row = dict(share_date='2026-09-30', close_date='2026-12-18')
    current = dict(market=dict(status='reported_share_price_proxy', share_period=row['share_date']),
                   ttm=dict(shares_outstanding=10))
    base = dict(date='2026-09-30', total_shares=10000000, conflict=False)
    event = dict(ActionDate='2026-11-02', ActionType='distribution', SourceCategory=1, RawC1=2, RawC2=5, RawC3=0, RawC4=1,
                 CashDividendPer10=2, RightsPrice=5, BonusOrSplitPer10=0, RightsPer10=1)
    item = dict(status='review_events', base=base, latest=base, events=[event])
    result = audit.capital_review(row, current, item)
    assert result['status'] == 'reconcile'
    assert result['reasons'] == ['cash_dividend', 'rights']
    with pytest.raises(ValueError, match='无事件'):
        audit.capital_review(row, current, dict(status='no_event_observed', base=base,
                                               latest=dict(base, total_shares=10000001)))


def test_financing_origin_respects_even_equal_explicit_inputs(monkeypatch):
    ticker = 'SHSE:600019'
    key = 'cost_of_capital_stable_override'
    terminal = 'valuation_assumptions.' + key
    credit = 'methodology_choices.kd_direct_input'
    main = dict(annual_forecast=[], annual_net_reinvestment=[], stable_growth_rate=.01, roic_stable_override=None)
    request = dict(inputs=dict(ticker=ticker, prepared_ttm=dict(period_end='2026-09-30'),
                               valuation_assumptions=dict(main, debt_tax_shield=None, **{key: .08}),
                               methodology_choices=dict(cost_of_capital_approach='detailed', kd_approach='direct',
                                                        kd_direct_input=.03, wacc_level_shift_bps=0)))
    saved = dict(ticker=ticker, cost_of_capital=dict(wacc=.08), reference_snapshot=dict(id='old'))
    prep = dict(ticker=ticker, status='prepared', overrides={}, database_request=dict(ticker=ticker),
                reference_snapshot=dict(id='old'), source_metadata=dict.fromkeys(
                    [terminal, credit, 'macro_inputs.risk_free_rate'], '人民币融资初值v1；'))
    conditions = dict(ticker=ticker, financial_period='2026-09-30', main=main)
    protocol = dict(requests=[dict(ticker=ticker, sha256='req')], override_source=None, reported_credit_policy=None)
    docs = {'preparation': prep, 'conditions': conditions, 'delivery-protocol': protocol}
    report = SimpleNamespace(files=[SimpleNamespace(id=k) for k in docs])
    monkeypatch.setattr(audit, 'registered_json', lambda _, k: (docs[k], SimpleNamespace(sha256=k)))
    args = report, request, SimpleNamespace(sha256='req'), saved
    assert audit.financing_origin(*args)['origin'] == 'native_initialization'
    main[key] = .08
    assert audit.financing_origin(*args)['origin'] == 'explicit_terminal'
    del main[key]
    conditions['reference_overrides'] = {terminal: .08, credit: .03}
    monkeypatch.setattr(audit, 'measures', lambda body: body)
    result = audit.financing_check(None, *args, {}, {})
    assert result['origin'] == 'explicit_terminal' and result['status'] == 'preserved_explicit'
    conditions['reference_overrides'][credit] = .04
    with pytest.raises(ValueError, match='原请求'):
        audit.financing_origin(*args)
    del conditions['reference_overrides']
    prep['overrides'] = {'unknown': 1}
    assert audit.financing_origin(*args)['origin'] == 'unverified'
    report.files.clear()
    assert audit.financing_origin(*args)['origin'] == 'unverified'


def test_financing_bridge_rejects_unrelated_changes(monkeypatch):
    monkeypatch.setattr(audit, 'measures', lambda body: body['final'])
    base = dict(inputs=dict(methodology_choices=dict(kd_direct_input=.03), company_metrics=dict(cost_of_capital=.08),
                            valuation_assumptions=dict(cost_of_capital_stable_override=.08)),
                dcf=dict(revenue_projections=[5], ebit_projections=[3], reinvestment_projections=[1],
                         fcff_projections=[2]), final=dict(value_per_share=10))
    debt = deepcopy(base)
    debt['inputs']['methodology_choices']['kd_direct_input'] = .02
    debt['inputs']['company_metrics']['cost_of_capital'] = .07
    debt.update(cost_of_capital=dict(wacc=.07), final=dict(value_per_share=11))
    result = deepcopy(debt)
    result['inputs']['valuation_assumptions']['cost_of_capital_stable_override'] = .07
    result['final']['value_per_share'] = 13
    args = dict(origin='native_initialization'), base, debt, result, {}, .02
    bridge = audit.financing_bridge(*args)
    assert bridge['debt_delta'] == 1 and bridge['terminal_delta'] == 2
    with pytest.raises(ValueError, match='其他输入'):
        audit.financing_bridge(dict(origin='explicit_terminal'), *args[1:])
    result['dcf']['fcff_projections'] = [3]
    with pytest.raises(ValueError, match='经营现金流'):
        audit.financing_bridge(*args)


def test_review_tasks_preserve_overlaps_and_require_evidence():
    row = dict(mode='story', admission='review', financial_admission='ready', close_date='2026-12-18', review_flags=[])
    record = dict(status='rf_sensitivity', triggers=['calculation', 'risk_free'], changed_paths=['discount_factors'])
    assert audit.review_tasks(row, record) == ['verify_financing', 'verify_capital']
    record.update(capital_review=dict(status='manual_confirmation_required'), financing=dict(status='conditional_only'))
    assert audit.review_tasks(row, record) == ['review_financing']
    record['financing']['status'] = 'preserved_explicit'
    assert audit.review_tasks(row, record) == ['review_financing']
    assert audit.review_tasks(row, dict(record, changed_paths=['fcff_projections']))[0] == 'review_story'
    assert audit.review_tasks(dict(row, review_flags=['capital_release_requires_recoverability_basis']), record)[0] == 'review_story'
    record['triggers'] += ['guidance', 'model_reference', 'share_basis']
    assert audit.review_tasks(row, record) == ['review_story', 'verify_reference', 'verify_capital', 'review_financing']
    assert audit.review_tasks(dict(row, mode='diagnostic'), record) == ['diagnostic']
    assert audit.review_tasks(dict(row, mode='pending'), record) == ['not_calculated']
    assert audit.review_tasks(row, dict(record, status='replay_changed'))[0] == 'verify_replay'
    assert audit.review_tasks(dict(row, admission='outdated', financial_admission='blocked_required_inputs'),
                              dict(record, status='excluded_outdated', triggers=['new_report'])) == ['verify_inputs', 'review_story']


def test_capital_bridge_handles_multiple_dates_and_excludes_mixed_or_uncertain_cash():
    row = dict(share_date='2026-09-30', close_date='2026-12-18')
    market = dict(status='reported_share_price_proxy', share_period=row['share_date'])
    current = dict(market=market, ttm=dict(shares_outstanding=10))
    anchor = dict(date='2026-09-30', total_shares=10000000, conflict=False)
    event = dict(ActionDate='2026-11-02', ActionType='distribution', SourceCategory=1,
                 RawC1=2.5, RawC2=0, RawC3=0, RawC4=0, CashDividendPer10=2.5, RightsPrice=0,
                 BonusOrSplitPer10=0, RightsPer10=0)
    item = dict(status='review_events', base=anchor, latest=anchor, events=[event, dict(event, ActionDate='2026-10-10')])
    def review():
        return audit.capital_review(row, current, item)
    assert review()['bridge']['cash_only_cny_per_share'] == .5
    assert review()['status'] == 'reconcile'
    market['known_foreign_share_classes'] = ['listed_h_shares']
    assert review()['bridge']['cash_only_cny_per_share'] is None
    del market['known_foreign_share_classes']
    item['events'][1].update(ActionDate=event['ActionDate'], RawC1=3, CashDividendPer10=3)
    assert 'same_day_distributions' in review()['reasons']
    assert review()['bridge']['cash_only_cny_per_share'] is None
    item['events'] = [dict(event, RawC3=3, BonusOrSplitPer10=3),
                      dict(ActionDate=event['ActionDate'], ActionType='transfer_share_listing',
                           SourceCategory=9, RawC1=10, RawC2=10000000, RawC3=13, RawC4=13000000)]
    item['latest'] = dict(anchor, date=event['ActionDate'], total_shares=13000000)
    bridge = review()['bridge']
    assert bridge['net_share_change'] == 3000000 and bridge['share_chain'] == 'continuous'
    assert bridge['cash_only_cny_per_share'] is None


def test_share_chain_detects_intermediate_gap_and_same_day_ambiguity():
    first = dict(ActionDate='2026-10-01', ActionType='share_capital_change',
                 SourceCategory=5, RawC1=10, RawC2=100.5, RawC3=15, RawC4=120)
    last = dict(first, ActionDate='2026-11-02', RawC2=120, RawC4=101)
    item = dict(events=[last, first], latest=dict(date=last['ActionDate']))
    totals = dict(base=101, latest=101)
    counts, bridge = audit.capital_bridge(item, totals)
    assert counts == {'total_increase': 1, 'total_decrease': 1}
    assert bridge['share_chain'] == 'continuous' and bridge['net_share_change'] == 0
    last['RawC2'] = 121
    assert audit.capital_bridge(item, totals)[1]['share_chain'] == 'discontinuous'
    first['ActionDate'] = last['ActionDate']
    assert audit.capital_bridge(item, totals)[1]['share_chain'] == 'ambiguous_order'
    assert audit.capital_bridge(item, {})[1]['net_share_change'] is None


def test_screen_renewal_replays_prior_and_preserves_noncomparable_rows():
    original = dict(ticker='SHSE:600019', mode='story', admission='review', financial_admission='ready',
                    review_flags=[], financial_period='2026-09-30', share_date='2026-09-30',
                    condition_value_cny_per_share=10, close_cny=8, close_date='2026-12-18',
                    run_id='original', research={}, assumptions={'first_year_growth_rate': .1})
    capital = dict(reasons=[], status='manual_confirmation_required', foreign_classes=[],
                   bridge=dict(net_share_change=0, cash_only_cny_per_share=None))
    saved = dict(economic_sha256='before', value_per_share=10)
    result = dict(value_per_share=12, wacc=.08, terminal_growth=.01, terminal_wacc=.09, pv_terminal=60, pv_fcff=40)
    financing = dict(origin='explicit_terminal', status='conditional_only', financing_step=result,
                     debt_explicit=False, debt_delta=.5, terminal_delta=0)
    record = dict(status='rf_sensitivity', triggers=['risk_free'], capital_review=capital, notices={}, reasons=[],
                  request_sha256='request', result_sha256='result', changed_paths=['discount_factors'],
                  tasks=['review_financing'], replay=saved, saved=saved, delta_per_share=1.5, financing=financing)
    def run(evidence=record, **changes):
        row = deepcopy(dict(original, **changes))
        audit.renew_row(row, evidence, original['close_date'], 'engine')
        return row
    row = run()
    assert row['grade'] == 'B' and row['descriptive_difference_pct'] == 50
    assert row['renewal']['previous_run'] == 'original' and row['run_id'] == run()['run_id'] != 'original'
    assert row['assumptions']['terminal_pv_share_rate'] == .6 and row['assumptions']['first_year_growth_rate'] == .1
    for rejected in (run(close_date=None), run(close_date='2026-12-17'), run(review_flags=['risk']),
                     run(dict(record, triggers=['guidance'])), run(dict(record, tasks=['verify_capital'])),
                     run(dict(record, capital_review=dict(capital, reasons=['cash_dividend'])))):
        assert rejected['grade'] == 'C' and rejected['condition_value_cny_per_share'] == 10
        assert rejected['descriptive_difference_pct'] is None
    assert run(mode='diagnostic', condition_value_cny_per_share=None)['grade'] == 'D'
    with pytest.raises(ValueError, match='未闭合'):
        run(dict(record, delta_per_share=3))
    with pytest.raises(ValueError, match='未核实'):
        run(dict(record, changed_paths=['fcff_projections']))


def test_explicit_cash_path_retains_drawdown_releases_and_unknown_split():
    rows = [dict(year=i, nopat_million_cny=profit, reinvestment_million_cny=net,
                 fcff_million_cny=profit-net)
            for i, (profit, net) in enumerate([(2, 5), (-2, -1), (10, 2)], 1)]
    model = dict(unit='million_CNY', forecast=rows, economic_checks=dict(
        terminal_transition=dict(fcff_rule_change_million_cny=-3)))
    path = audit.capital_requirements(model)
    assert (path['invested'], path['released'], path['net']) == (7, 1, 6)
    assert path['first_research'] is None and path['first_other'] is None
    assert (path['trough_year'], path['cumulative_shortfall'], path['cumulative_fcff']) == (2, 4, 4)
    rows[0].update(research_net_investment_million_cny=7, implied_nonresearch_net_reinvestment_million_cny=-2,
                   research_expense_million_cny=9, research_amortization_million_cny=2)
    assert audit.capital_requirements(model)['first_other'] == -2
    rows[1]['fcff_million_cny'] = 4
    with pytest.raises(ValueError, match='FCFF'):
        audit.capital_requirements(model)
    rows[0]['research_expense_million_cny'] = 6
    with pytest.raises(ValueError, match='研发'):
        audit.capital_requirements(model)


def test_audit_unpublished_story_without_switching_default(monkeypatch):
    live = {'current': 'live'}
    batches = {'live': {'story_base': 'original'}, 'candidate': {}, 'legacy': {'build_version': 'other'}}
    monkeypatch.setattr(audit, 'registry', lambda: live)
    monkeypatch.setattr(audit, 'load_dataset', lambda k: (
        {'dataset': {'build_version': 'story-screen-v1', **batches[k]}}, None, None))
    assert audit.story_base('candidate') == 'candidate'
    assert audit.story_base() == 'original'
    with pytest.raises(ValueError):
        audit.story_base('legacy')
    assert live == {'current': 'live'}
