"""分部风险必须覆盖完整输入分母，未知权重不等于零。"""
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.data_dictionary import (AdjustedFinancials, BusinessSegment, GeographicSegment,
    IndustryData, InvalidValuationInput, MacroInputs, MethodologyChoices, SegmentResolution)
from engine.module_2_risk import (_multi_business_ev_weighted_beta, _multi_location_weighted_erp,
    compute_cost_of_capital)


def location(name='Known', revenue=60, erp=.05, **resolution):
    return GeographicSegment(name=name, revenue=revenue,
        resolution=SegmentResolution(raw_name=name, mapped_kind='country', erp=erp, **resolution))


def lookup(name, region):
    return IndustryData(industry_name=name, region=region, beta_u=1 if name == 'A' else 2,
        ev_sales=2 if name == 'A' else 1) if name in {'A', 'B'} else None


def test_complete_business_weighting_keeps_original_ev_denominator():
    segments = [BusinessSegment(name='one', revenue=60, industry_us='A'),
        BusinessSegment(name='two', revenue=40, industry_us='B'), BusinessSegment(name='zero', revenue=0)]
    beta, warnings = _multi_business_ev_weighted_beta(segments, False, lookup)
    assert beta == pytest.approx((120 * 1 + 40 * 2) / 160)
    assert not warnings


@pytest.mark.parametrize('segment', [dict(name='no industry', revenue=40),
    dict(name='bad industry', revenue=40, industry_us='Unknown'), dict(name='no weight', industry_us='A')])
def test_partial_business_cannot_renormalize(segment):
    with pytest.raises(InvalidValuationInput):
        _multi_business_ev_weighted_beta([BusinessSegment(name='known', revenue=60, industry_us='A'),
            BusinessSegment(**segment)], False, lookup)


def test_complete_geography_and_zero_weight_keep_denominator():
    segments = [location(), location('Other', 40, .10), GeographicSegment(name='zero unresolved', revenue=0)]
    erp, warnings = _multi_location_weighted_erp(segments)
    assert erp == pytest.approx(.07) and not warnings
    assert len(segments) == 3


@pytest.mark.parametrize('segments', [[], [GeographicSegment(name='unknown', revenue=100)],
    [location(), GeographicSegment(name='unknown', revenue=40)],
    [location(), GeographicSegment(name='unknown')],
    [location(), GeographicSegment(name='unresolved', revenue=40, resolution=SegmentResolution(raw_name='x', erp=.1))],
    [location().model_copy(update={'pct': .6})]])
def test_missing_geography_never_falls_back_or_reweights(segments):
    with pytest.raises(InvalidValuationInput):
        _multi_location_weighted_erp(segments)


@pytest.mark.parametrize('beta_approach', ['multi_business_us', 'multi_business_global'])
def test_zero_beta_is_a_valid_result_not_a_fallback(beta_approach):
    industry = IndustryData(industry_name='Zero', beta_u=0, ev_sales=1)
    m = MethodologyChoices(beta_approach=beta_approach, business_segments=[BusinessSegment(
        name='zero risk', revenue=100, industry_us='Zero', industry_global='Zero')],
        erp_approach='operating_countries', geographic_segments=[location(revenue=100, erp=0)])
    result = compute_cost_of_capital(AdjustedFinancials(adjusted_ebit=10),
        MacroInputs(risk_free_rate=.03, equity_risk_premium=.05, tax_rate_marginal=.25),
        IndustryData(industry_name='Fallback', beta_u=2, cost_of_debt_pretax=.04), 100,
        m, book_debt=0, industry_lookup=lambda *_: industry)
    assert result.beta_u == 0 and result.equity_risk_premium == 0
    assert result.beta_branch_used == beta_approach and result.erp_branch_used == 'operating_countries'


def test_composite_resolver_preserves_missing_member_and_cannot_normalize(monkeypatch):
    from engine import segment_resolver as resolver
    monkeypatch.setattr(resolver, '_load_aliases', lambda: dict(composite_definitions={'mix': dict(composition=[
        dict(to='Known', kind='country', weight=.6), dict(to='Missing', kind='country', weight=.4)])}))
    store = SimpleNamespace(_country_risk={'Known': {'total_equity_risk_premium': .05}})
    resolution = resolver.resolve_segment('mix', store)
    assert resolution['erp'] is None and len(resolution['members']) == 2
    assert resolution['members'][1]['erp'] is None
    with pytest.raises(InvalidValuationInput):
        _multi_location_weighted_erp([GeographicSegment(name='mix', revenue=100,
            resolution=SegmentResolution(**resolution))])


def test_incomplete_risk_patch_keeps_existing_session_and_allows_explicit_choice(monkeypatch):
    from api import routes, session_store
    from api.main import app
    monkeypatch.setattr(session_store, '_sessions', {})
    monkeypatch.setattr(routes, '_get_damodaran_store', lambda: SimpleNamespace(reference_snapshot={'id': 'test'}))
    monkeypatch.setattr(routes, '_build_industry_lookup', lambda _: lookup)
    body = dict(inputs=dict(ticker='MIX', raw_financials=[dict(fiscal_year=2025, revenues=100, ebit=20,
        bv_equity=60, bv_debt=0, mv_equity=100, shares_outstanding=10)],
        macro_inputs=dict(risk_free_rate=.03, equity_risk_premium=.05, tax_rate_marginal=.25),
        industry_data=dict(industry_name='A', beta_u=1, cost_of_debt_pretax=.04)))
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post('/api/valuation', json=body)
        assert response.status_code == 200, response.text
        baseline = response.json()
        url = '/api/valuation/' + baseline['id']
        override = {'methodology_choices.erp_approach': 'operating_countries',
            'methodology_choices.geographic_segments': [location().model_dump(),
                GeographicSegment(name='Unknown', revenue=40).model_dump()]}
        assert client.patch(url, json={'overrides': override}).status_code == 422
        assert client.get(url).json() == baseline
        override.update({'methodology_choices.erp_approach': 'direct', 'methodology_choices.erp_direct_input': .07})
        explicit = client.patch(url, json={'overrides': override})
        assert explicit.status_code == 200, explicit.text
        assert len(explicit.json()['inputs']['methodology_choices']['geographic_segments']) == 2
        assert explicit.json()['cost_of_capital']['equity_risk_premium'] == .07
