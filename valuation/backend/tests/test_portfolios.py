"""私有组合不依赖运行机器的持仓、凭据或行情。"""
from decimal import Decimal as D
import sqlite3

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from api import portfolios
from api.main import app
from application import portfolio as p, store
from tools import portfolio_setup

DAY = '2026-12-28'
NEXT = '2026-12-29'
OWNER = 'local'


def prices(day, symbols, since):
    fx = dict(value='0.85507', fixing_date=day, release_id=1, age_days=0)
    rows = []
    for i, (symbol, price, company) in enumerate([
        ('sh600941', '106.25', 13), ('sz300866', '125', None),
        ('HK.00941', '79.20', 13), ('HK.00700', '351.8', None)], 1):
        if symbol not in symbols:
            continue
        hk = symbol.startswith('HK')
        rows.append(dict(symbol=symbol, price_status='same_day', name=symbol, instrument_id=i,
                         price_date=day, list_code='test', close=D(price), company_id=company,
                         currency='HKD' if hk else 'CNY', fx_cny=D(fx['value']) if hk else D(1)))
    return dict(day=day, hkd=fx, prices=rows, actions=[])


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv('ALPHALAKE_WORKSPACE', str(tmp_path))
    key = tmp_path / 'test.token'
    monkeypatch.setattr(portfolio_setup, 'KEY', key)
    monkeypatch.setattr(portfolios, 'KEY', key)
    monkeypatch.setattr(p, 'market', prices)
    portfolio_setup.setup()
    return key


@pytest.fixture
def demo(local):
    with store.connect(write=True) as db:
        pid = p.create(db, OWNER, '测试组合')['id']
        ids = [p.membership(db, OWNER, pid, p.Member(day=DAY, alias=alias))['id'] for alias in ('内地', '香港')]
    def balance(i, cash, positions):
        return p.Balance(id=ids[i], positions_complete=True, cash_complete=True, cash=cash,
                         positions=[p.Holding(symbol=s, shares=n) for s, n in positions])
    return pid, p.Batch(day=DAY, accounts=[
        balance(0, {'CNY': '20000'}, [('sh600941', '500'), ('sz300866', '400')]),
        balance(1, {'HKD': '5000'}, [('HK.00941', '1000'), ('HK.00700', '200')])])


def confirm(pid, r):
    r.digest = None
    r.digest = p.confirm(OWNER, pid, r)['digest']
    return p.confirm(OWNER, pid, r)['saved']


def value(pid, day=DAY, mode='confirmed'):
    return p.price(OWNER, pid, p.Price(day=day, mode=mode))


def test_portfolio_valuation_and_revisions(demo, monkeypatch):
    pid, r = demo
    assert confirm(pid, r) == 2 and p.confirm(OWNER, pid, r)['saved'] == 0
    v = value(pid)
    assert v == value(pid)
    assert (v['total'], v['hkd']) == ('255284.62', '51.77')
    assert sorted(a['total'] for a in v['accounts']) == ['123125.00', '132159.62']
    assert len(v['issuers']) == 3 and v['issuers'][0]['weight'] == '47.34'
    for price, fx, result in [(-1000, 0, '-12084.65'), (0, -500, '-6607.98'), (-1000, -500, '-18354.03')]:
        assert p.stress(v, p.Shock(issuer='company:13', price_bp=price, hkd_bp=fx))['change'] == result
    with store.connect(write=True) as db:
        p.set_limit(db, OWNER, pid, p.Limit(subject='company:13', max_bp=4000, version=v['version'],
                                           reason='两地持仓合计', day=DAY))
    assert value(pid)['limits'][0]['points'] == '7.34'
    partial = value(pid, NEXT)
    assert partial['known'] is partial['total'] is None
    assert value(pid, NEXT, 'estimate')['total'] == v['total']
    r.day = NEXT
    r.accounts[0].cash['CNY'] = '20003.33'
    assert confirm(pid, r) == 2
    assert value(pid, NEXT)['difference']['balance'] == '3.33'
    with store.connect() as db:
        assert p.read_view(db, OWNER, pid, v['version']) == v
    def gap(*args):
        body = prices(*args)
        body['prices'][2].update(price_status='open_day_missing', close=None)
        return body
    monkeypatch.setattr(p, 'market', gap)
    missing = value(pid)
    assert missing['known'] == '187563.08' and missing['total'] is missing['hkd'] is None
    assert all(row['weight'] is None for row in missing['lines'])
    assert missing['issuers'][0]['issue'] and missing['stock_total'] is None
    with pytest.raises(HTTPException):
        p.stress(missing, p.Shock(issuer='', price_bp=0, hkd_bp=-500))


def test_edit_conflict_and_explicit_removal(demo):
    pid, r = demo
    stale = r.model_copy(deep=True)
    stale.accounts[0].positions[0].shares = '450'
    stale.digest = p.confirm(OWNER, pid, stale)['digest']
    assert confirm(pid, r) == 2
    with pytest.raises(HTTPException) as exc:
        p.confirm(OWNER, pid, stale)
    assert exc.value.status_code == 409
    r.accounts[0].positions.pop()
    with pytest.raises(HTTPException, match='移除'):
        confirm(pid, r)
    r.remove = True
    with pytest.raises(HTTPException, match='原因'):
        confirm(pid, r)
    r.reason = '口径修正'
    assert confirm(pid, r) == 1
    r.accounts[0].positions *= 2
    with pytest.raises(HTTPException, match='重复证券'):
        confirm(pid, r)
    with pytest.raises(ValidationError):
        p.Holding(symbol='HK.00941', shares='1手')
    with pytest.raises(ValidationError):
        p.Holding(symbol='HK.80941', shares='200')
    with pytest.raises(ValidationError):
        p.Batch.model_validate(dict(day=DAY, accounts=[dict(r.accounts[0].model_dump(), cash={'CNY': '-1'})]))
    with store.connect() as db:
        assert db.execute('SELECT count(*) FROM account_snapshot').fetchone()[0] == 3


def test_cash_only_zero_and_unverified(demo):
    pid, r = demo
    for a in r.accounts:
        a.positions.clear()
    assert confirm(pid, r) == 2
    assert value(pid)['total'] == '24275.35'
    r.reason = '待确认'
    r.remove = True
    r.accounts[0].cash = {}
    r.accounts[0].cash_complete = False
    assert confirm(pid, r) == 1
    v = value(pid)
    assert v['total'] is None and v['known'] == '4275.35' and v['missing']
    for a in r.accounts:
        a.cash_complete = True
        a.cash = {'CNY': '0'}
    assert confirm(pid, r) == 2
    zero = value(pid)
    assert zero['total'] == '0.00' and zero['hkd'] is None
    r.accounts[0].positions = [p.Holding(symbol='sh600123', shares='100')]
    assert confirm(pid, r) == 1
    assert value(pid)['issues'] == 1


def test_events_and_ownership(demo, monkeypatch):
    pid, r = demo
    confirm(pid, r)
    event = dict(symbol='HK.00941', action_date=NEXT, action_type='scale')
    def events(*args):
        return dict(prices(*args), actions=[event])
    monkeypatch.setattr(p, 'market', events)
    assert value(pid, NEXT, 'estimate')['issues'] == 1
    event.update(action_type='distribution', cash_dividend_per_10=10)
    assert value(pid, NEXT, 'estimate')['total'] == '255284.62'
    event['source_action_types'] = ['DIVIDEND', 'ALLOT']
    assert value(pid, NEXT, 'estimate')['issues'] == 1
    r.day = NEXT
    confirm(pid, r)
    assert value(pid, NEXT)['total'] == '255284.62'
    aid = r.accounts[0].id
    with store.connect(write=True) as db:
        other = p.create(db, OWNER, '第二组合')['id']
        p.membership(db, OWNER, other, p.Member(day=DAY, account_id=aid))
        with pytest.raises(HTTPException, match='重叠'):
            p.membership(db, OWNER, other, p.Member(day=DAY, account_id=aid))
        for who, group in [('other', pid), (OWNER, other)]:
            with pytest.raises(HTTPException) as exc:
                p.read_view(db, who, group, 1)
            assert exc.value.status_code == 404
        p.membership(db, OWNER, pid, p.Member(day=NEXT, account_id=aid, leave=True))
        assert len(p.scope(db, OWNER, pid, NEXT)) == 1
    assert value(other)['total'] == '123125.00'


def test_api_private_access(local):
    url = '/api/portfolios'
    origin = 'http://127.0.0.1:8080'
    headers = {'Authorization': 'Bearer ' + local.read_text().strip(), 'Origin': origin}
    client = TestClient(app, base_url=origin, client=('127.0.0.1', 5400))
    for kwargs, code in [({}, 401), ({'headers': {'X-Admin-Token': 'local'}}, 401),
                         ({'headers': dict(headers, Origin='http://localhost:8081')}, 403),
                         ({'headers': dict(headers, Host='elsewhere')}, 403),
                         ({'headers': dict(headers, Forwarded='for=test')}, 403),
                         ({'headers': headers}, 401)]:
        response = client.get(url, **kwargs)
        assert response.status_code == code
        assert response.headers['cache-control'] == 'private, no-store'
        assert 'access-control-allow-origin' not in response.headers
    assert TestClient(app, base_url=origin, client=('192.0.2.1', 8)).get(url, headers=headers).status_code == 403
    assert client.options(url, headers=headers).status_code == 403
    assert client.post(url + '/session', headers=headers).status_code == 200
    headers = {'Origin': origin}
    assert client.get(url).status_code == 200
    assert client.post(url, headers=headers, json={'name': '测试', 'owner_id': 'foreign'}).status_code == 422
    create = client.post(url, headers=headers, json={'name': '测试'})
    assert create.status_code == 200
    pid = create.json()['id']
    assert client.post(url, headers=headers, json={'name': '测试'}).status_code == 409
    assert client.get(f'{url}/{pid}/views/999', headers=headers).status_code == 404
    local.chmod(0o644)
    assert client.get(url, headers=headers).status_code == 503


def test_only_trusted_proxy_can_supply_https_scheme(local):
    service = ProxyHeadersMiddleware(app, trusted_hosts=['127.0.0.1'])
    headers = {'Origin': 'https://portfolio.example', 'X-Forwarded-Proto': 'https',
               'X-Forwarded-For': '192.0.2.1', 'Authorization': 'Bearer ' + local.read_text().strip()}
    for peer, status in [('192.0.2.1', 403), ('127.0.0.1', 200)]:
        client = TestClient(service, base_url='http://portfolio.example', client=(peer, 1234))
        response = client.post('/api/portfolios/session', headers=headers)
        assert response.status_code == status
        assert ('Secure' in response.headers.get('set-cookie', '')) == (status == 200)


def test_remote_session_is_private_and_revocable(local):
    url = '/api/portfolios'
    origin = 'https://portfolio.example'
    key = local.read_text().strip()
    auth = {'Authorization': 'Bearer ' + key, 'Origin': origin}
    first, second = [TestClient(app, base_url=origin, client=('192.0.2.1', 443)) for _ in range(2)]
    http = TestClient(app, base_url='http://portfolio.example')
    assert http.post(url + '/session', headers={**auth, 'X-Forwarded-Proto': 'https'}).status_code == 403
    assert first.post(url + '/session', headers={'Authorization': auth['Authorization']}).status_code == 403
    assert first.post(url + '/session', headers=dict(auth, Authorization='Bearer wrong')).status_code == 401
    assert first.get(url).status_code == 401
    response = first.post(url + '/session', headers=auth)
    assert response.status_code == 200 and response.json() == {'ok': True}
    cookie = response.headers['set-cookie'].lower()
    assert all(flag in cookie for flag in ('httponly', 'secure', 'samesite=strict', 'path=' + url, 'max-age=2592000'))
    assert 'domain=' not in cookie and key.lower() not in cookie
    assert response.headers['cache-control'] == 'private, no-store'
    token = first.cookies[portfolios.COOKIE]
    with store.connect() as db:
        digest = db.execute('SELECT digest FROM portfolio_session').fetchone()[0]
        assert digest != token and digest != key
    assert first.get(url).status_code == 200
    assert second.get(url).status_code == 401
    assert first.get(url, headers={'Sec-Fetch-Site': 'cross-site'}).status_code == 403
    assert first.post(url, headers={'Origin': 'https://other.example'}, json={'name': '拒绝'}).status_code == 403
    replay = {'Cookie': f'{portfolios.COOKIE}={token}'}
    assert TestClient(app, base_url='https://other.example').get(url, headers=replay).status_code == 401
    assert second.post(url + '/session', headers=auth).status_code == 200
    assert first.post(url + '/logout', headers={'Origin': origin}).status_code == 200
    assert portfolios.COOKIE not in first.cookies
    assert first.get(url, headers=replay).status_code == 401
    assert second.get(url).status_code == 200
    with store.connect(write=True) as db:
        db.execute('UPDATE portfolio_session SET expires_at=0')
    assert second.get(url).status_code == 401
    assert second.post(url + '/session', headers=auth).status_code == 200
    local.write_text('k' * 43)
    assert second.get(url).status_code == 401


@pytest.mark.parametrize('version', [1, 2])
def test_upgrade_preserves_owners(tmp_path, monkeypatch, version):
    monkeypatch.setenv('ALPHALAKE_WORKSPACE', str(tmp_path))
    monkeypatch.setattr(portfolio_setup, 'KEY', tmp_path / 'key')
    with sqlite3.connect(store.database_path()) as db:
        schema = store.SCHEMA.replace(store.SESSION_DDL, '')
        if version == 1:
            schema = schema.replace(store.PORTFOLIO_DDL, '')
        db.executescript(schema + f'PRAGMA user_version={version};')
        db.execute("INSERT INTO portfolio VALUES('prior','main','原组合')")
    portfolio_setup.setup()
    portfolio_setup.setup()
    with store.connect() as db:
        assert p.require(db, 'prior', 'main') == '原组合'
        assert db.execute('SELECT count(*) FROM portfolio_session').fetchone()[0] == 0
        assert not db.execute('PRAGMA foreign_key_check').fetchall()


def test_review_uses_matching_batch_security_and_date_only(demo, monkeypatch):
    pid, r = demo
    confirm(pid, r)
    with store.connect(write=True) as db:
        db.execute("INSERT INTO screen_dataset VALUES('frozen','hash','{}',1)")
        db.execute("INSERT INTO screen_selection VALUES(1,'frozen',NULL)")
        db.execute("""INSERT INTO research_report VALUES('sample','initial_coverage',?,
                    '2026-12-27T10:30:00+08:00',NULL,'','{}','sha')""", (DAY,))
        db.execute("INSERT INTO research_security VALUES('sample','SHSE:600941')")
    row = dict(ticker='SHSE:600941', grade='B', report_id='sample', admission='ready',
               comparison_display_status='capital_date_proxy', close_cny=106.25,
               close_date=DAY, share_date='2026-09-30', financial_period='2026-09-30', descriptive_difference_pct=9.5)
    monkeypatch.setattr(p, 'file_digest', lambda path: 'snapshot')
    meta = dict(sqlite_sha256='snapshot', built_at='2026-12-28T12:00:00+08:00', information_as_of='2026-12-26T03:00:00+08:00')
    def dataset(*args):
        return dict(dataset=meta, rows=[row, dict(row, ticker='HKEX:00941')]), None, 'hash'
    monkeypatch.setattr(p, 'read_dataset', dataset)
    v = value(pid)
    assert set(v['research']) == {'SHSE:600941'}
    assert v['research']['SHSE:600941']['difference'] == 9.5
    assert v['comparable'] == v['linked'] == '23.00'
    meta.update(sqlite_sha256='different')
    stale = value(pid)
    assert stale['comparable'] == '0.00' and stale['research']['SHSE:600941']['historical']
    meta.update(sqlite_sha256='snapshot')
    for level in ('C', 'D'):
        row.update(grade=level)
        assert value(pid)['comparable'] == '0.00'
    row.update(grade='A', close_date='2026-12-27')
    assert value(pid)['comparable'] == '0.00'
    meta.update(built_at='2026-12-29T01:00:00+08:00')
    assert value(pid)['research'] == {}


def test_repeated_security_aggregates_cash_once_and_rejects_race(demo, monkeypatch):
    pid, r = demo
    r.accounts[1].positions.append(p.Holding(symbol='sz300866', shares='75'))
    r.accounts[1].cash['CNY'] = '3.05'
    confirm(pid, r)
    v = value(pid)
    assert v['total'] == '264662.67'
    assert next(a['amount'] for a in v['securities'] if a['key'] == 'SZSE:300866') == '59375.00'
    def change(*args):
        with store.connect(write=True) as db:
            p.membership(db, OWNER, pid, p.Member(day=DAY, alias='新成员'))
        return prices(*args)
    monkeypatch.setattr(p, 'market', change)
    with pytest.raises(HTTPException, match='计价期间'):
        value(pid)
    with store.connect() as db:
        assert p.read_view(db, OWNER, pid, 1) == v
        assert len(p.detail(db, OWNER, pid, DAY)['history']) == 1
