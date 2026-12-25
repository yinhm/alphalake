from copy import deepcopy
import hashlib
import json

import pytest

from tools.research_budget import reconcile


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    monkeypatch.setenv('ALPHALAKE_WORKSPACE', str(tmp_path))
    (tmp_path/'notes.md').write_bytes(b'cash')
    source = dict(id='notes', kind='research_judgment', file='notes.md', locator='一',
                  explanation='设备支出条件', sha256=hashlib.sha256(b'cash').hexdigest())
    plan = dict(ticker='SHSE:600011', request_sha256='a'*64, unit='million_CNY', sources=[source],
                wc_scope='存货', wc_kind='assets_only', opening_wc=8,
                years=[dict(end=f'{year}-09-30', expansion=1, renewal=2, depreciation=4,
                closing_wc=wc, wc_non_cash=0, other_net=0, evidence=['notes'], basis='更新付款', revisit='看转固和回款')
                for year, wc in [(2027, 5), (2028, 7)]])
    inputs = dict(prepared_ttm=dict(period_end='2026-09-30', currency='CNY'),
                  valuation_assumptions=dict(annual_net_reinvestment=[4, 5], research_tax=dict(expenses=[4, 2])))
    result = dict(ticker=plan['ticker'], inputs=inputs, ltm_financials=dict(revenues=40),
                  dcf=dict(research_amortization_projections=[3, 3], terminal_reinvestment=3, terminal_revenue=66))
    review = dict(economic_checks=dict(terminal_transition={}),
                  terminal=dict(research_capital=dict(net_investment_million_cny=1)),
                  forecast=[dict(year=i, revenue_million_cny=40+i*10, reinvestment_million_cny=i+3,
                            nopat_million_cny=8+rd, economic_ebit_million_cny=10+rd,
                            fcff_million_cny=8+rd-(i+3), research_net_investment_million_cny=rd)
                            for i, rd in enumerate([1, -1], 1)])
    return plan, result, review, 'a'*64


def test_steady_budget_uses_independent_opening_not_implied_or_scaled_last(inputs):
    plan, result, review, _ = inputs
    result['dcf'].update(terminal_nopat=9, terminal_growth=.03, terminal_wacc=.09)
    plan['steady'] = dict(plan['years'][-1], end='2029-09-30', closing_wc=11, wc_non_cash=1, renewal=3)
    out = reconcile(*inputs)
    assert out['years'][-1]['implied']['closing_wc'] == 19
    assert out['annual_net_reinvestment'] == [-3, 0]
    point = out['terminal']['budget']
    assert point['change_wc'] == 11-7-1
    assert point['net_research'] == 1 and point['non_wc_net'] == 0
    assert point['total'] == 4 and point['budget_less_model'] == 1
    assert point['gross_capacity'] == 3
    assert point['required_marginal_roic'] == pytest.approx(.0675)
    assert point['required_spread'] == pytest.approx(-.0225)
    plan['steady'].update(expansion=None, renewal=None, gross_spend=2)
    assert reconcile(*inputs)['terminal']['budget']['budget_less_model'] == -1
    plan['steady'].update(gross_spend=None, depreciation=None, other_net=None, non_wc_net=-4)
    zero = reconcile(*inputs)['terminal']['budget']
    assert zero['total'] == 0 and zero['required_marginal_roic'] is None
    plan['steady'].update(non_wc_net=-3)
    result['dcf']['terminal_growth'] = -.01
    assert reconcile(*inputs)['terminal']['budget']['required_marginal_roic'] is None
    result['dcf']['terminal_growth'] = .03
    plan['years'][-1]['closing_wc'] = None
    partial = reconcile(*inputs)['terminal']['budget']
    assert partial['total'] is partial['change_wc'] is partial['required_spread'] is None
    plan['years'][-1]['closing_wc'] = 7
    result['inputs']['valuation_assumptions']['research_tax'] = None
    assert reconcile(*inputs)['terminal']['budget']['budget_less_model'] is None


def test_exhausted_assets_do_not_support_implied_return(inputs):
    plan, result = inputs[:2]
    result['dcf'].update(terminal_nopat=10, terminal_wacc=.09, terminal_growth=.02)
    plan.update(asset_scope='生产设备', opening_assets=2)
    for row in plan['years']:
        row['asset_adjustment'] = 0
    plan['steady'] = dict(row, end='2029-09-30', closing_wc=9)
    out = reconcile(*inputs)
    assert out['conflicts'] == [dict(end='2029-09-30', field='closing_assets', value=-1)]
    assert out['terminal']['budget']['total'] == 2
    assert out['terminal']['budget']['required_marginal_roic'] is None


@pytest.mark.parametrize('change', [dict(end='2030-09-30'), dict(evidence=['missing']),
                                    dict(closing_wc=-1), dict(gross_spend=1), dict(non_wc_net=0)])
def test_steady_requires_period_sources_scope_and_non_overlapping_amounts(inputs, change):
    plan = inputs[0]
    plan['steady'] = {**plan['years'][-1], 'end': '2029-09-30', **change}
    with pytest.raises(ValueError):
        reconcile(*inputs)
    plan['years'].pop()
    with pytest.raises(ValueError):
        reconcile(*inputs)


def test_reconciles_releases_and_includes_research_once(inputs):
    computed = reconcile(*inputs)
    assert computed['annual_net_reinvestment'] == [-3, 0]
    assert [row['change'] for row in computed['years']] == [-7, -5]
    first, last = computed['years']
    assert computed['opening']['wc_to_sales'] == .2
    assert first['implied'] == pytest.approx(dict(change_wc=4, closing_wc=12, wc_to_sales=.24, remaining_after_wc=6,
                                                 gross_capacity=10, renewal_capacity=9, pre_da_margin=.28))
    assert last['implied']['closing_wc'] == 19
    assert last['implied']['gross_capacity'] == 8
    assert computed['terminal']['remaining_after_wc'] == pytest.approx(.1)
    assert inputs[1]['inputs']['valuation_assumptions']['annual_net_reinvestment'] == [4, 5]
    inputs[0]['years'].pop()
    partial = reconcile(*inputs)
    assert partial['annual_net_reinvestment'] is partial['terminal'] is None


def test_missing_components_do_not_become_zero(inputs):
    inputs[0]['years'][0].update(closing_wc=None, other_net=None)
    inputs[1]['inputs']['valuation_assumptions']['research_tax'] = None
    result = reconcile(*inputs)
    assert result['annual_net_reinvestment'] is None
    first, last = result['years']
    assert first['total'] is last['change'] is None
    assert first['missing'] == ['change_wc', 'net_research', 'other_net']
    assert last['missing'] == ['change_wc', 'net_research']
    assert last['implied']['closing_wc'] is result['terminal']['nonresearch'] is None


def test_lower_additions_still_accumulate_and_no_inferred_input_is_adopted(inputs):
    for i, year in enumerate(inputs[0]['years']):
        year.update(expansion=None, renewal=None, depreciation=None, other_net=None,
                    closing_wc=None, non_wc_net=[0, 4][i])
    result = reconcile(*inputs)
    first, last = result['years']
    assert [row['operating_after_tax'] for row in result['years']] == [8, 8]
    assert [row['implied']['change_wc'] for row in result['years']] == [3, 2]
    assert last['implied']['wc_to_sales'] > result['opening']['wc_to_sales']
    assert last['implied']['closing_wc'] == 13
    assert first['implied']['gross_capacity'] is result['annual_net_reinvestment'] is None


def test_non_cash_perimeter_change_is_not_a_cash_outlay(inputs):
    inputs[0]['years'][0]['wc_non_cash'] = 20
    first, last = reconcile(*inputs)['years']
    assert first['parts']['change_wc'] == -23
    assert first['implied']['closing_wc'] == 32
    assert last['parts']['change_wc'] == 2 and last['implied']['closing_wc'] == 39
    inputs[0]['years'][0]['wc_non_cash'] = None
    first, last = reconcile(*inputs)['years']
    assert first['parts']['change_wc'] is last['implied']['closing_wc'] is None
    assert last['parts']['change_wc'] == 2


def test_production_stock_requires_separate_cash_to_book_bridge(inputs):
    plan = inputs[0]
    plan.update(asset_scope='在建与投产设备净额', opening_assets=20)
    a, b = plan['years']
    # 设备应付款先增加 6，次年付清。在建转固仍在同一合计内。
    a.update(asset_adjustment=6)
    b.update(asset_adjustment=-6)
    out = reconcile(*inputs)
    assert out['opening']['assets_to_sales'] == .5
    assert [r['closing_assets'] for r in out['years']] == [25, 18]
    assert [r['assets_to_sales'] for r in out['years']] == [.5, .3]
    assert out['annual_net_reinvestment'] == [-3, 0]
    a.update(expansion=None, renewal=None, gross_spend=3)
    combined = reconcile(*inputs)
    assert combined['years'][0]['gross_gap'] == -7
    assert combined['years'][0]['implied']['renewal_capacity'] is None
    assert combined['years'][1]['closing_assets'] == 18
    assert combined['annual_net_reinvestment'] is None
    a['asset_adjustment'] = None
    assert all(r['closing_assets'] is None for r in reconcile(*inputs)['years'])
    del plan['asset_scope']
    with pytest.raises(ValueError, match='期初余额'):
        reconcile(*inputs)


def test_independent_axes_and_negative_headroom(inputs):
    inputs[0]['years'][0].update(renewal=None, closing_wc=19)
    inputs[2]['forecast'][0]['revenue_million_cny'] = 0
    out = reconcile(*inputs)
    first, last = out['years']
    assert first['wc_to_sales'] is first['implied']['pre_da_margin'] is None
    assert first['implied']['gross_capacity'] == -4
    assert first['implied']['renewal_capacity'] == -5
    assert last['implied']['closing_wc'] is out['terminal']['remaining_after_wc'] is None
    assert last['parts']['change_wc'] == -12
    assert out['annual_net_reinvestment'] is None


def test_negative_asset_exposes_incompatible_conditions_without_clamping_net_credit(inputs):
    plan = inputs[0]
    plan['years'][0]['expansion'] = 14
    out = reconcile(*inputs)
    assert out['conflicts'] == [dict(end='2027-09-30', field='implied.closing_wc', value=-1)]
    assert out['years'][0]['implied']['closing_wc'] == -1
    assert out['terminal']['remaining_after_wc'] is None
    assert out['annual_net_reinvestment'] == [10, 0]  # 独立预算本身仍可核算
    plan['years'][0]['closing_wc'] = -1
    with pytest.raises(ValueError, match='纯资产'):
        reconcile(*inputs)
    plan.update(wc_kind='net', wc_scope='存货减应付')
    out = reconcile(*inputs)
    assert out['conflicts'] == []
    assert out['terminal']['remaining_after_wc'] is not None
    plan.update(opening_assets=1, asset_scope='净设备')
    plan['years'][0].update(asset_adjustment=-15)
    out = reconcile(*inputs)
    assert out['conflicts'] == [dict(end='2027-09-30', field='closing_assets', value=-2)]
    assert out['annual_net_reinvestment'] is None


def test_residual_after_turnover_does_not_imply_gross_investment(inputs):
    inputs[0]['years'][0].update(depreciation=None, other_net=None)
    implied = reconcile(*inputs)['years'][0]['implied']
    assert implied['remaining_after_wc'] == 6
    assert implied['gross_capacity'] is implied['renewal_capacity'] is implied['closing_wc'] is None


def test_budget_review_rejects_changed_review_and_wrong_input_hash(inputs, monkeypatch):
    from tools import story_contrast, review_native_policy
    plan, result, review, sha = inputs
    expected = deepcopy(review)
    monkeypatch.setattr(review_native_policy, 'review_report', lambda _: expected)
    monkeypatch.setattr(story_contrast, 'loaded', lambda *_: (None, result, review, {'main-request': sha}))
    assert story_contrast.budget_review('report', 'main', plan)['years'] == reconcile(*inputs)['years']
    with pytest.raises(ValueError, match='请求'):
        story_contrast.budget_review('report', 'main', dict(plan, request_sha256='b'*64))
    review['forecast'][1]['nopat_million_cny'] += 1
    with pytest.raises(ValueError, match='重放'):
        story_contrast.budget_review('report', 'main', plan)
    with pytest.raises(ValueError, match='前缀'):
        story_contrast.budget_review('draft', '../main', plan, draft=True)


def test_draft_binds_three_files_and_reports_unknown_stable_turnover(inputs, tmp_path, monkeypatch):
    from tools import story_contrast, story_revision, review_native_policy
    plan, result, review, _ = inputs
    plan['opening_wc'] = None
    files = {'request': {'inputs': result['inputs']}, 'result': result, 'review': review}
    hashes = {}
    for key, data in files.items():
        path = tmp_path / f'down-{key}.json'
        path.write_text(json.dumps(data))
        hashes[path.stem] = hashlib.sha256(path.read_bytes()).hexdigest()
    plan['request_sha256'] = hashes['down-request']

    def verified(ticker, period, items):
        assert ticker == plan['ticker'] and period is None
        assert [data for data, _ in items] == list(files.values())
        return result, hashes['down-result']
    monkeypatch.setattr(story_revision, 'verified_model', verified)
    monkeypatch.setattr(review_native_policy, 'review_report', lambda _: review)
    out = story_contrast.budget_review(tmp_path, 'down', plan, draft=True)
    assert out['sha256'] == hashes
    assert out['terminal']['change_wc_at_last_implied_ratio'] is None
    assert out['terminal']['nonresearch'] == 2
    assert out['annual_net_reinvestment'] is None


def test_rejects_wrong_source_or_model(inputs, tmp_path):
    with pytest.raises(ValueError, match='请求'):
        reconcile(*inputs[:3], 'b'*64)
    inputs[2]['forecast'][0]['research_net_investment_million_cny'] = 0
    with pytest.raises(ValueError, match='摊销'):
        reconcile(*inputs)
    (tmp_path/'notes.md').write_bytes(b'edited')
    with pytest.raises(ValueError, match='hash'):
        reconcile(*inputs)


@pytest.mark.parametrize('edit', [dict(end='2027-12-31'), dict(expansion=-1), dict(renewal=True),
                                  dict(other_net=float('inf')), dict(research=1), dict(evidence=['wrong']),
                                  dict(non_wc_net=0), dict(wc_non_cash=True), dict(gross_spend=3)])
def test_rejects_misaligned_years_and_unexpected_inputs(inputs, edit):
    inputs[0]['years'][0].update(edit)
    with pytest.raises(ValueError):
        reconcile(*inputs)
