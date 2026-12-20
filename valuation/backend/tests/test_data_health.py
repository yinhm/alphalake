import hashlib

import pytest

from tools import data_health as health


def test_cache_is_only_a_local_check(tmp_path,monkeypatch):
    monkeypatch.setenv('ALPHALAKE_WORKSPACE',str(tmp_path))
    root = tmp_path/'tdx-cache'
    root.mkdir()
    data = root/'gpcw20260930.zip'
    data.write_bytes(b'abc')
    manifest = root/'gpcw.txt'
    line = f'{data.name},{hashlib.md5(b"abc").hexdigest()},3\n'
    manifest.write_text(line)
    assert not health.financial_package('2026-09-30')['upstream_checked']
    data.write_bytes(b'bad')
    with pytest.raises(ValueError,match='不符'):
        health.financial_package('2026-09-30')
    manifest.write_text(line*2)
    with pytest.raises(ValueError,match='重名'):
        health.financial_package('2026-09-30')


def test_failed_domain_cannot_hide_other_errors(monkeypatch):
    monkeypatch.setattr(health,'query',lambda *args: {'schema_supported':False})
    monkeypatch.setattr(health,'native',lambda: (_ for _ in ()).throw(ValueError('receipt')))
    monkeypatch.setattr(health,'macro',lambda: {'changed_series':['cn_cpi_yoy']})
    result = health.inspect()
    assert result['status']=='failed' and set(result['errors'])=={'database','native','tdx'}
    assert result['warnings'] and not result['upstream_checked']


def test_guidance_changes_use_each_tickers_latest_notice(monkeypatch):
    data = dict(period='2026-09-30', is_reported_actual=False, companies=[{},{}], scope_companies=2,
                observations=[dict(ticker='SZSE:000001',announcement_date=d,verification='linked')
                              for d in ('2026-10-08','2026-10-01',None)])
    monkeypatch.setattr(health,'query',lambda *args:data)
    assert health.guidance(data['period'])['notices']=={'SZSE:000001':'2026-10-08'}
    data['is_reported_actual']=True
    with pytest.raises(ValueError):
        health.guidance(data['period'])


def test_available_stock_may_only_have_an_older_report(monkeypatch):
    period = '2026-09-30'
    monkeypatch.setattr(health, 'query', lambda *args: {
        'schema_supported': True, 'latest_financial': {'period': period}})
    monkeypatch.setattr(health, 'financial_package', lambda period: {})
    monkeypatch.setattr(health, 'native', lambda: (
        {'report_period': period, 'information_as_of': '2026-11-01'}, {'a', 'b'}))
    monkeypatch.setattr(health, 'stock', lambda *args: {
        'statuses': {'available': 2}, 'periods': {period: 1, '2026-06-30': 1}})
    monkeypatch.setattr(health, 'screen', lambda *args: {'changed_guidance': []})
    for domain in ('macro', 'guidance', 'next_guidance'):
        monkeypatch.setattr(health, domain, lambda *args: {})
    monkeypatch.setattr(health, 'freshness_report', lambda *args: {
        'quotes': [], 'references': {'releases': [], 'wacc_releases': []}})
    result = health.inspect()
    assert result['status'] == 'attention'
    assert result['warnings'] == ['个股页有 1 家未覆盖网页基期 2026-09-30']


def test_same_day_guidance_revision_and_link_changes(tmp_path, monkeypatch):
    import json
    monkeypatch.setenv('ALPHALAKE_WORKSPACE', str(tmp_path))
    root = tmp_path / 'derived' / 'daily-maintenance'
    run = root / 'one'
    run.mkdir(parents=True)
    (root/'current.json').write_text(json.dumps(dict(run='derived/daily-maintenance/one')))
    (run/'completion.json').write_text(json.dumps(dict(finished_at='v1')))
    period = '2026-09-30'
    meta = dict(report_period=period, progress=dict(guidance=period, maintenance='v1'))
    row = dict(ticker='SHSE:600019', announcement_date='2026-10-03', event_key='one',
               content_hash='a', verification='unlinked')
    saved = dict(period=period, observations=[row], contract_version='earnings-guidance-context-v1',
                 is_reported_actual=False)
    (run/'guidance-verified.json').write_text(json.dumps(saved))
    def changed(**kwargs):
        return health.changed_guidance(meta, health.notice_signatures([{**row, **kwargs}]), {row['ticker']})
    assert changed(ingest_run_id=2) == []
    assert changed(content_hash='b') == changed(verification='linked') == [row['ticker']]
    meta['progress']['maintenance'] = 'v2'
    assert changed() is None


@pytest.mark.parametrize('period, expected', [('2026-09-30', '2026-12-31'), ('2026-12-31', '2027-03-31')])
def test_next_guidance_is_independent_of_current_report_period(period, expected, monkeypatch):
    monkeypatch.setattr(health, 'guidance', lambda p: dict(period=p, notices={}, signatures={}, observations=0))
    assert health.next_guidance(period) == dict(period=expected, observations=0, signature=health.digest_value({}))
