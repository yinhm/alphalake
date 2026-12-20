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
                 SourceRecordID='sz300866:2026-12-18:1:abc')
    item = dict(**row, status='review_events', events=[event], history_records=3,
                checked_at='2026-12-20T01:00:00Z')
    assert read(item)['events'] == [event]
    for bad in (dict(item, close_date='2026-12-19'), dict(item, status='no_event_observed'),
                dict(item, events=[dict(event, SourceRecordID='sh600019:2026-12-18:1:abc')]),
                dict(item, events=[dict(event, ActionDate='2026-09-30T00:00:00Z')])):
        with pytest.raises(ValueError):
            read(bad)


def test_rate_sensitivity_requires_exact_economic_replay(monkeypatch):
    inputs = dict(macro_inputs=dict(risk_free_rate=.01), company_metrics=dict(cost_of_capital=.09))
    request = dict(inputs=inputs)
    saved = dict(ticker='SHSE:600019', inputs=inputs, cost_of_capital=dict(wacc=.09),
                 dcf=dict(terminal_wacc=.08, terminal_growth=.01, terminal_roic=.09,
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
    assert result['delta_per_share'] == -1 and result['changed_paths'] == ['discount_factors']
    assert len(calls) == 2 and inputs['macro_inputs']['risk_free_rate'] == .01
    changed = deepcopy(saved)
    changed['dcf']['fcff_projections'][0] += 1
    monkeypatch.setattr(audit, 'calculate', lambda *args: changed)
    result = audit.replay(None, row, dict(native_rf=.02))
    assert result['status'] == 'replay_changed' and result['changed_modules'] == ['dcf']
    assert 'sensitivity' not in result
