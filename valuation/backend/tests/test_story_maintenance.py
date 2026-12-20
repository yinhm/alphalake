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
    saved = dict(ticker='SHSE:600019', inputs=inputs, cost_of_capital=dict(wacc=.09),
                 dcf=dict(terminal_wacc=.08, terminal_growth=.01, terminal_roic=.09,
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
    event = dict(ActionType='distribution', SourceCategory=1, RawC1=2, RawC2=5, RawC3=0, RawC4=1,
                 CashDividendPer10=2, RightsPrice=5, BonusOrSplitPer10=0, RightsPer10=1)
    item = dict(status='review_events', base=base, latest=base, events=[event])
    result = audit.capital_review(row, current, item)
    assert result['status'] == 'reconcile'
    assert result['reasons'] == ['cash_dividend', 'rights']
    with pytest.raises(ValueError, match='无事件'):
        audit.capital_review(row, current, dict(status='no_event_observed', base=base,
                                               latest=dict(base, total_shares=10000001)))
