import hashlib

import pytest

from tools.research_budget import reconcile


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    monkeypatch.setenv('ALPHALAKE_WORKSPACE', str(tmp_path))
    (tmp_path/'notes.md').write_bytes(b'cash')
    source = dict(id='notes', kind='research_judgment', file='notes.md', locator='一',
                  explanation='设备支出条件', sha256=hashlib.sha256(b'cash').hexdigest())
    plan = dict(ticker='SHSE:600011', request_sha256='a'*64, unit='million_CNY', sources=[source],
                opening_wc=8, years=[dict(end=f'{year}-09-30', expansion=1, renewal=2, depreciation=4,
                closing_wc=wc, other_net=0, evidence=['notes'], basis='更新付款', revisit='看转固和回款')
                for year, wc in [(2027, 5), (2028, 7)]])
    inputs = dict(prepared_ttm=dict(period_end='2026-09-30'),
                  valuation_assumptions=dict(annual_net_reinvestment=[4, 5], research_tax=dict(expenses=[4, 2])))
    result = dict(ticker=plan['ticker'], inputs=inputs, dcf=dict(research_amortization_projections=[3, 3]))
    review = dict(forecast=[dict(year=i, reinvestment_million_cny=i+3, research_net_investment_million_cny=rd)
                            for i, rd in enumerate([1, -1], 1)])
    return plan, result, review, 'a'*64


def test_reconciles_releases_and_includes_research_once(inputs):
    computed = reconcile(*inputs)
    assert computed['annual_net_reinvestment'] == [-3, 0]
    assert [row['change'] for row in computed['years']] == [-7, -5]
    assert inputs[1]['inputs']['valuation_assumptions']['annual_net_reinvestment'] == [4, 5]
    inputs[0]['years'].pop()
    assert reconcile(*inputs)['annual_net_reinvestment'] is None


def test_missing_components_do_not_become_zero(inputs):
    inputs[0]['years'][0].update(closing_wc=None, other_net=None)
    inputs[1]['inputs']['valuation_assumptions']['research_tax'] = None
    result = reconcile(*inputs)
    assert result['annual_net_reinvestment'] is None
    first, last = result['years']
    assert first['total'] is last['change'] is None
    assert first['missing'] == ['change_wc', 'net_research', 'other_net']
    assert last['missing'] == ['change_wc', 'net_research']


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
                                  dict(other_net=float('inf')), dict(research=1), dict(evidence=['wrong'])])
def test_rejects_misaligned_years_and_unexpected_inputs(inputs, edit):
    inputs[0]['years'][0].update(edit)
    with pytest.raises(ValueError):
        reconcile(*inputs)
