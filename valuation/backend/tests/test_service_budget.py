"""公开计算的有限预算；限制不是估值方法或预测期限建议。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import BoundedSemaphore
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from api import routes, session_store
from api.main import app
from engine.data_dictionary import CompanyValuationInput, InvalidValuationInput, ValuationAssumptions
from engine.module_1_adjustments import capitalize_operating_leases
from engine.orchestrator import ValuationReport, run_full_valuation


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(session_store, '_sessions', {})
    monkeypatch.setattr(session_store, '_reserved', 0)
    monkeypatch.setattr(session_store, '_calculations', BoundedSemaphore(4))
    monkeypatch.setattr(routes, '_get_damodaran_store', lambda: SimpleNamespace(reference_snapshot={'id': 'test'}))
    monkeypatch.setattr(routes, '_build_industry_lookup', lambda _: None)
    with TestClient(app, raise_server_exceptions=False) as value:
        yield value


def body():
    return dict(inputs=dict(ticker='BUDGET', raw_financials=[],
        macro_inputs=dict(risk_free_rate=.03, equity_risk_premium=.05, tax_rate_marginal=.25),
        industry_data=dict(industry_name='Test', beta_u=1)))


def test_forecast_budget_rejects_before_engine_and_failed_patch_keeps_session(client, monkeypatch):
    accepted = client.post('/api/valuation', json=body())
    assert accepted.status_code == 200
    baseline = accepted.json()
    url = '/api/valuation/' + baseline['id']
    monkeypatch.setattr(routes, 'run_full_valuation', lambda *args, **kwargs: pytest.fail('over-budget calculation started'))
    over = body()
    over['inputs']['valuation_assumptions'] = {'projection_years': 1000000000}
    assert client.post('/api/valuation', json=over).status_code == 422
    assert client.patch(url, json={'overrides': {'valuation_assumptions.projection_years': 101}}).status_code == 422
    assert client.get(url).json() == baseline
    assert len(session_store.list_sessions()) == 1
    assert session_store._reserved == 0


def test_actual_paths_and_mutation_cannot_bypass_year_budget():
    assert ValuationAssumptions(projection_years=100).projection_years == 100
    with pytest.raises(ValidationError):
        ValuationAssumptions(projection_years=100, annual_forecast=[dict(growth=0, margin=.1, tax=.25)] * 101)
    inputs = CompanyValuationInput(**body()['inputs'])
    inputs.valuation_assumptions.projection_years = 10**9
    with pytest.raises(InvalidValuationInput):
        run_full_valuation(inputs)
    with pytest.raises(InvalidValuationInput, match='lease.*budget'):
        capitalize_operating_leases([1] * 5 + [10**100], .05)
    assert capitalize_operating_leases([1] * 5 + [100], 0) == (105, 100, 105)


def test_full_session_capacity_rejects_before_fetch_and_reclaims_only_expired(client, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(session_store, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(session_store, 'MAX_SESSIONS', 2)
    ids = [client.post('/api/valuation', json=body()).json()['id'] for _ in range(2)]
    for sid in ids:
        session_store._sessions[sid].last_access = 0
    original = routes._get_damodaran_store
    monkeypatch.setattr(routes, '_get_damodaran_store', lambda: pytest.fail('full store started work'))
    for path, payload in [('/api/valuation', body()), ('/api/valuation/fetch', {'ticker': 'X'}),
                          ('/api/valuation/from-database', {'ticker': 'X'})]:
        assert client.post(path, json=payload).status_code == 503
    assert client.post('/api/valuation/fetch-from-file', files={'file': ('test.xlsx', b'bad')}).status_code == 503
    assert session_store.list_sessions() == ids
    clock[0] = session_store.SESSION_IDLE_SECONDS - 1
    assert session_store.get_session(ids[0]) is not None  # keep the active session
    clock[0] = session_store.SESSION_IDLE_SECONDS
    assert session_store.get_session(ids[1]) is None
    assert session_store.list_sessions() == [ids[0]]
    monkeypatch.setattr(routes, '_get_damodaran_store', original)
    assert client.post('/api/valuation', json=body()).status_code == 200
    assert len(session_store.list_sessions()) == 2


def test_reservations_bound_concurrent_creates(client, monkeypatch):
    monkeypatch.setattr(session_store, 'MAX_SESSIONS', 1)
    reserved = contextmanager(session_store.new_session_slot)
    with reserved():
        with ThreadPoolExecutor(max_workers=1) as workers:
            response = workers.submit(client.post, '/api/valuation', json=body()).result()
        assert response.status_code == 503
    assert session_store._reserved == 0
    assert client.post('/api/valuation', json=body()).status_code == 200
    with pytest.raises(HTTPException):
        session_store.create_session(CompanyValuationInput(**body()['inputs']), ValuationReport('X'),
            reference_store=SimpleNamespace())


def test_busy_calculation_returns_503_and_releases_capacity(client, monkeypatch):
    slot = contextmanager(session_store.calculation_slot)
    monkeypatch.setattr(session_store, '_calculations', BoundedSemaphore(1))
    with slot():
        assert client.post('/api/valuation', json=body()).status_code == 503
        assert client.post('/api/valuation/from-alphalake', json={}).status_code == 503
    assert client.post('/api/valuation', json=body()).status_code == 200


def test_request_size_is_bounded_before_parsing_or_computation(client, monkeypatch):
    monkeypatch.setattr(routes, '_get_damodaran_store', lambda: pytest.fail('oversize request started work'))
    chunks = iter([b'x' * 1024 * 1024] * 3)
    assert client.post('/api/valuation', content=chunks).status_code == 413
    assert not session_store.list_sessions()


def priced_body():
    request = body()
    request['inputs']['raw_financials'] = [dict(fiscal_year=2025, revenues=100, ebit=20,
        bv_equity=60, bv_debt=0, mv_equity=100, shares_outstanding=10,
        cash_and_marketable_securities=0, cross_holdings=0, minority_interests=0)]
    return request


def test_maximum_forecast_runs_actual_hundred_year_path(client):
    request = priced_body()
    request['inputs']['valuation_assumptions'] = {'projection_years': 100}
    response = client.post('/api/valuation', json=request)
    assert response.status_code == 200, response.text
    assert len(response.json()['dcf']['fcff_projections']) == 100


@pytest.mark.parametrize('incomplete', ['positions', 'revenues', 'ebit'])
def test_ltm_missing_inputs_return_422_for_create_and_patch_and_keep_session(client, incomplete):
    response = client.post('/api/valuation', json=priced_body())
    assert response.status_code == 200, response.text
    baseline = response.json()
    url = '/api/valuation/' + baseline['id']
    quarters = [dict(fiscal_year=i, revenues=25, ebit=5) for i in range(6)]
    if incomplete == 'positions': quarters.pop()
    else: quarters[0][incomplete] = None
    request = priced_body()
    request['inputs'].update(quarterly_financials=quarters, quarters_since_10k=2)
    assert client.post('/api/valuation', json=request).status_code == 422
    assert client.patch(url, json={'overrides': {'quarterly_financials': quarters, 'quarters_since_10k': 2}}).status_code == 422
    assert client.get(url).json() == baseline
    assert len(session_store.list_sessions()) == 1
