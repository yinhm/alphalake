"""研究重放必须使用原生计算的同版分部参考，不改风险权重。"""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from engine.data_dictionary import BusinessSegment, CompanyValuationInput
from engine.orchestrator import run_full_valuation
from tests.engine.test_segment_coverage import lookup
from tests.test_native_assumption_selection import sample
from tools.compare_native_capital import compare as compare_capital
from tools.compare_native_growth import compare as compare_growth
from tools.review_native_policy import review_report


@pytest.fixture(params=['multi_business_us', 'multi_business_global'])
def multi_report(monkeypatch, request):
    from api import routes
    monkeypatch.setattr(routes, '_get_damodaran_store', lambda: SimpleNamespace(
        reference_snapshot={'id': 'isolated-multi-reference'}))
    monkeypatch.setattr(routes, '_build_industry_lookup', lambda _: lookup)
    value = CompanyValuationInput.model_validate(sample()['inputs'])
    value.methodology_choices.beta_approach = request.param
    value.methodology_choices.business_segments = [
        BusinessSegment(name='one', revenue=60, industry_us='A', industry_global='A'),
        BusinessSegment(name='two', revenue=40, industry_us='B', industry_global='B')]
    report = run_full_valuation(value, industry_lookup=lookup)
    body = dict(inputs=value.model_dump(mode='json'), reference_snapshot={'id': 'isolated-multi-reference'},
        **{name: getattr(report, name).model_dump(mode='json') for name in
           ('ltm_financials', 'adjusted', 'cost_of_capital', 'cashflow', 'dcf', 'final')})
    return body


def test_review_and_counterfactual_keep_full_reference_denominator(multi_report):
    original = deepcopy(multi_report)
    reviewed = review_report(multi_report)
    assert multi_report['cost_of_capital']['beta_u'] == pytest.approx(1.25)
    assert reviewed['methodology']['applicability']['uncertainty']['status'] == 'calculated'
    assert multi_report == original
    tampered = deepcopy(multi_report)
    tampered['dcf']['fcff_projections'][0] += .01
    with pytest.raises(ValueError, match='does not replay'):
        review_report(tampered)


@pytest.mark.parametrize('reference', [None, {'id': 'another-publication'}])
def test_replay_rejects_changed_reference_publication(multi_report, reference):
    multi_report['reference_snapshot'] = reference
    with pytest.raises(ValueError, match='reference snapshot'):
        review_report(multi_report)


def test_growth_and_capital_comparisons_keep_same_business_risk(multi_report):
    n = multi_report['inputs']['valuation_assumptions']['projection_years']
    growth = compare_growth(multi_report, [dict(name='flat', reason='显式经营对照', growth=[0]*n)])
    assert growth['scenarios'][0]['final']['value_per_share'] is not None
    capital = compare_capital(multi_report)
    assert capital['status'] == 'calculated_conditional'
    assert capital['candidate']['cost_of_capital'] == multi_report['cost_of_capital']
