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
from application import ledger as l, portfolio as p, portfolio_returns as perf, store
from tools import portfolio_setup

DAY = '2026-12-28'
NEXT = '2026-12-29'
OWNER = 'local'


def prices(day, symbols, since, history=None, *, fundamentals=False):
    fx = dict(value='0.85507', fixing_date=day, release_id=1, age_days=0)
    rows = []
    for i, (symbol, price, company) in enumerate([
        ('600941.SH', '106.25', 13), ('300866.SZ', '125', None),
        ('00941.HK', '79.20', 13), ('00700.HK', '351.8', None)], 1):
        if symbol not in symbols:
            continue
        hk = symbol.endswith('.HK')
        rows.append(dict(symbol=symbol, price_status='same_day', name=symbol, instrument_id=i,
                         price_date=day, list_code='test', close=D(price), company_id=company,
                         exchange_mic='XHKG' if hk else 'XSHG' if symbol.endswith('.SH') else 'XSHE',
                         currency='HKD' if hk else 'CNY', fx_cny=D(fx['value']) if hk else D(1)))
    body = dict(day=day, hkd=fx, prices=rows, actions=[])
    if history:
        body['history'] = [dict(day=d, fx=fx['value'], fixing_date=d, prices={r['symbol']: r for r in rows}) for d in (history, day)]
    return body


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
        ids = [p.add_account(db, OWNER, pid, p.NewAccount(day=DAY, alias=alias, region=region))['id']
               for alias, region in [('内地','mainland'), ('香港','hongkong')]]
    def balance(i, cash, positions):
        return p.Balance(id=ids[i], previous_id=None, cash=cash,
                         positions=[p.Holding(symbol=s, shares=n) for s, n in positions])
    return pid, p.Batch(day=DAY, accounts=[
        balance(0, {'CNY': '20000'}, [('600941.SH', '500'), ('300866.SZ', '400')]),
        balance(1, {'HKD': '5000'}, [('00941.HK', '1000'), ('00700.HK', '200')])])


def confirm(pid, r):
    with store.connect() as db:
        for a in r.accounts:
            old = p.snapshot(db, OWNER, a.id, r.day)
            a.previous_id = old and old['id']
    return p.confirm(OWNER, pid, r)['saved']


def value(pid, day=DAY):
    return p.view(OWNER, pid, day)


def test_portfolio_daily_view_and_revisions(demo, monkeypatch):
    pid, r = demo
    assert confirm(pid, r) == 2 and p.confirm(OWNER, pid, r)['saved'] == 0
    v = value(pid)
    assert v == value(pid)
    assert (v['total'], v['hkd']) == ('255284.62', '51.77')
    assert sorted(a['total'] for a in v['accounts']) == ['123125.00', '132159.62']
    markets = {m['key']: m for m in v['markets']}
    assert set(markets) == {'CN_A', 'XHKG'}
    assert markets['CN_A']['codes'] == ['300866.SZ', '600941.SH']
    assert (markets['CN_A']['amount'], markets['CN_A']['weight']) == ('103125.00', '40.40')
    assert v['top5'] == '90.49' and v['fund_weight'] == '0.00'
    assert {g['key'] for g in v['issuers'] if not g['fund']} == {
        'company:13', 'single:300866.SZ', 'single:00700.HK'}
    assert len(v['issuers']) == 3 and v['issuers'][0]['weight'] == '47.34'
    for price, fx, result in [(-1000, 0, '-12084.65'), (0, -500, '-6607.98'), (-1000, -500, '-18354.03')]:
        assert p.view(OWNER, pid, DAY, p.Shock(day=DAY, digest=v['digest'], issuer='company:13', price_bp=price, hkd_bp=fx))['change'] == result
    limit = p.Limit(subject='company:13', max_bp=4000, digest=v['digest'], reason='两地持仓合计', day=DAY)
    p.view(OWNER, pid, DAY, limit)
    with pytest.raises(HTTPException, match='刷新'):
        p.view(OWNER, pid, DAY, limit)
    assert value(pid)['limits'][0]['points'] == '7.34'
    carried = value(pid, NEXT)
    assert carried['total'] == v['total']
    assert all(a['source']=='carried' and a['date']==DAY for a in carried['accounts'])
    r.day = NEXT
    r.accounts[0].cash['CNY'] = '20003.33'
    assert confirm(pid, r) == 2
    assert value(pid, NEXT)['difference']['balance'] == '3.33'
    with store.connect() as db:
        assert db.execute('SELECT count(*) FROM reconciliation_position').fetchone()[0] == 4
        assert db.execute('SELECT count(*) FROM reconciliation_cash').fetchone()[0] == 3
    with pytest.raises(HTTPException, match='重新确认'):
        perf.performance(OWNER,pid,perf.Period(start=DAY,day=NEXT))
    assert value(pid, DAY)['total'] == v['total']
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
        p.view(OWNER, pid, DAY, p.Shock(day=DAY, digest=missing['digest'], issuer='', price_bp=0, hkd_bp=-500))


def test_edit_conflict_and_explicit_removal(demo):
    pid, r = demo
    stale = r.model_copy(deep=True)
    stale.accounts[0].positions[0].shares = '450'
    assert confirm(pid, r) == 2
    with pytest.raises(HTTPException) as exc:
        p.confirm(OWNER, pid, stale)
    assert exc.value.status_code == 409
    r.accounts[0].positions.pop()
    assert confirm(pid, r) == 1
    r.accounts[0].positions *= 2
    with pytest.raises(HTTPException, match='重复证券'):
        confirm(pid, r)
    with pytest.raises(ValidationError):
        p.Holding(symbol='00941.HK', shares='1手')
    with pytest.raises(ValidationError):
        p.Holding(symbol='80941.HK', shares='200')
    with pytest.raises(ValidationError):
        p.Batch.model_validate(dict(day=DAY, accounts=[dict(r.accounts[0].model_dump(), cash={'CNY': '-1'})]))
    with store.connect() as db:
        assert db.execute('SELECT count(*) FROM reconciliation').fetchone()[0] == 3


def test_cash_only_zero_and_unverified(demo):
    pid, r = demo
    for a in r.accounts:
        a.positions.clear()
    assert confirm(pid, r) == 2
    assert value(pid)['total'] == '24275.35'
    r.accounts[0].cash = {}
    assert confirm(pid, r) == 1
    v = value(pid)
    assert v['total'] == v['known'] == '4275.35' and not v['missing']
    for a in r.accounts:
        a.cash = {'CNY': '0'}
    assert confirm(pid, r) == 2
    zero = value(pid)
    assert zero['total'] == '0.00' and zero['hkd'] is None
    r.accounts[0].positions = [p.Holding(symbol='600123.SH', shares='100')]
    assert confirm(pid, r) == 1
    assert value(pid)['issues'] == 1


def test_events_and_ownership(demo, monkeypatch):
    pid, r = demo
    confirm(pid, r)
    event = dict(symbol='00941.HK', action_date=NEXT, action_type='scale')
    def events(*args):
        return dict(prices(*args), actions=[event])
    monkeypatch.setattr(p, 'market', events)
    assert value(pid, NEXT)['issues'] == 1
    event.update(action_type='distribution', cash_dividend_per_10=10)
    assert value(pid, NEXT)['total'] == '255284.62'
    event['source_action_types'] = ['DIVIDEND', 'ALLOT']
    assert value(pid, NEXT)['issues'] == 1
    r.day = NEXT
    confirm(pid, r)
    assert value(pid, NEXT)['total'] == '255284.62'
    aid = r.accounts[0].id
    with store.connect(write=True) as db:
        other = p.create(db, OWNER, '第二组合')['id']
        assert not p.members(db, OWNER, other, DAY)
        with pytest.raises(HTTPException, match='账户不存在'):
            p.edit_account(db, OWNER, other, aid, p.AccountEdit(alias='新名称',region='mainland',
                           previous_alias='内地',previous_region='mainland'))
        with pytest.raises(HTTPException) as exc:
            p.view('other', pid, DAY)
        assert exc.value.status_code == 404
        with pytest.raises(HTTPException, match='之后'):
            p.close_account(db, OWNER, pid, aid, p.Day(day=NEXT))
        p.close_account(db, OWNER, pid, aid, p.Day(day='2026-12-30'))
        assert len(p.scope(db, OWNER, pid, '2026-12-30')) == 1
    with pytest.raises(HTTPException, match='没有有效账户'):
        value(other)
    with pytest.raises(HTTPException, match='账户不在'):
        confirm(other, r)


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


V6_BALANCES = """
CREATE TABLE account_snapshot (
    id INTEGER PRIMARY KEY, owner_id TEXT NOT NULL, account_id TEXT NOT NULL, as_of TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0), confirmed_at TEXT NOT NULL, source_sha256 TEXT NOT NULL,
    positions_complete INTEGER NOT NULL CHECK(positions_complete IN (0,1)),
    cash_complete INTEGER NOT NULL CHECK(cash_complete IN (0,1)),
    UNIQUE(owner_id,account_id,as_of,revision),
    FOREIGN KEY(owner_id,account_id) REFERENCES account
);
CREATE TABLE position (
    snapshot_id INTEGER REFERENCES account_snapshot, ticker TEXT NOT NULL,
    shares INTEGER NOT NULL CHECK(typeof(shares)='integer' AND shares>0),
    PRIMARY KEY(snapshot_id,ticker)
);
CREATE TABLE cash_balance (
    snapshot_id INTEGER REFERENCES account_snapshot, currency TEXT NOT NULL CHECK(currency IN ('CNY','HKD')),
    cents INTEGER NOT NULL CHECK(typeof(cents)='integer' AND cents>=0),
    PRIMARY KEY(snapshot_id,currency)
);
"""


def old_schema():
    return store.SCHEMA.replace(store.WATCH_DDL, "").replace(store.DECISION_DDL, "").replace(store.LEDGER_DDL,V6_BALANCES+portfolio_setup.PORTFOLIO_DDL+portfolio_setup.LEDGER_DDL)


OLD_ACCOUNTS = """
CREATE TABLE account(owner_id TEXT,id TEXT,alias TEXT,PRIMARY KEY(owner_id,id));
CREATE TABLE portfolio_account(owner_id TEXT,portfolio_id TEXT,account_id TEXT,start_date TEXT,end_date TEXT,
    FOREIGN KEY(owner_id,account_id) REFERENCES account,
    FOREIGN KEY(owner_id,portfolio_id) REFERENCES portfolio);
"""


@pytest.mark.parametrize('version', [1, 2, 3, 4])
def test_upgrade_preserves_owners(tmp_path, monkeypatch, version):
    monkeypatch.setenv('ALPHALAKE_WORKSPACE', str(tmp_path))
    monkeypatch.setattr(portfolio_setup, 'KEY', tmp_path / 'key')
    with sqlite3.connect(store.database_path()) as db:
        schema = old_schema().replace(store.ACCOUNT_DDL, OLD_ACCOUNTS)
        if version < 4:
            schema = schema.replace(portfolio_setup.LEDGER_DDL, '')
        if version < 3:
            schema = schema.replace(store.SESSION_DDL, '')
        if version == 1:
            schema = schema.replace(portfolio_setup.PORTFOLIO_DDL, '')
        db.executescript(schema + f'PRAGMA user_version={version};')
        db.execute("INSERT INTO portfolio VALUES('prior','main','原组合')")
        db.execute("INSERT INTO account VALUES('prior','a','旧账户')")
        db.execute("INSERT INTO portfolio_account VALUES('prior','main','a','2026-12-01',NULL)")
        db.execute("""INSERT INTO account_snapshot(owner_id,account_id,as_of,revision,confirmed_at,
                   source_sha256,positions_complete,cash_complete) VALUES('prior','a',?,1,'t','h',1,1)""",(DAY,))
        if version == 4:
            db.execute("""INSERT INTO position(snapshot_id,ticker,shares,cost) VALUES(1,'SHSE:600941',3,
                          '{"amount":"10.00","currency":"CNY","basis":"remaining","source":"确认","fees":true}')""")
    portfolio_setup.setup()
    backup = tmp_path/'derived/application-migration/previous.sqlite'
    assert backup.stat().st_mode & 0o777 == 0o600
    with sqlite3.connect(backup) as old:
        assert old.execute('PRAGMA user_version').fetchone()[0] == version
        assert old.execute('SELECT alias FROM account').fetchone()[0] == '旧账户'
    inode = backup.stat().st_ino
    portfolio_setup.setup()
    assert backup.stat().st_ino == inode
    with store.connect() as db:
        assert p.require(db, 'prior', 'main') == '原组合'
        account = p.scope(db,'prior','main',DAY)[0]
        assert account['alias']=='旧账户' and account['region'] is None
        if version == 4:
            cost = account['snapshot']['positions'][0]['cost']
            assert cost['unit_amount']=='3.333333333333333' and cost['amount']=='10.00'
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
        db.execute("INSERT INTO research_security VALUES('sample','600941.SH')")
    row = dict(ticker='600941.SH', grade='B', report_id='sample', admission='ready',
               comparison_display_status='capital_date_proxy', close_cny=106.25,
               close_date=DAY, share_date='2026-09-30', financial_period='2026-09-30', descriptive_difference_pct=9.5)
    monkeypatch.setattr(p, 'file_digest', lambda path: 'snapshot')
    meta = dict(sqlite_sha256='snapshot', built_at='2026-12-28T12:00:00+08:00', information_as_of='2026-12-26T03:00:00+08:00')
    def dataset(*args):
        return dict(dataset=meta, rows=[row, dict(row, ticker='00941.HK')]), None, 'hash'
    monkeypatch.setattr(p, 'read_dataset', dataset)
    v = value(pid)
    assert set(v['research']) == {'600941.SH'}
    assert v['research']['600941.SH']['difference'] == 9.5
    assert v['comparable'] == v['linked'] == '23.00'
    meta.update(sqlite_sha256='different')
    stale = value(pid)
    assert stale['comparable'] == '0.00' and stale['research']['600941.SH']['historical']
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
    r.accounts[1].positions.append(p.Holding(symbol='300866.SZ', shares='75'))
    r.accounts[1].cash['CNY'] = '3.05'
    confirm(pid, r)
    v = value(pid)
    assert v['total'] == '264662.67'
    assert next(a['amount'] for a in v['securities'] if a['key'] == '300866.SZ') == '59375.00'
    def change(*args):
        with store.connect(write=True) as db:
            p.add_account(db, OWNER, pid, p.NewAccount(day=DAY, alias='新成员',region='hongkong'))
        return prices(*args)
    monkeypatch.setattr(p, 'market', change)
    with pytest.raises(HTTPException, match='计价期间'):
        value(pid)
    with store.connect() as db:
        assert 'history' not in p.detail(db, OWNER, pid, DAY)
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='portfolio_view'").fetchone()



def entry(aid, kind, ref, day=DAY, **values):
    return dict(account_id=aid, kind=kind, external_id=ref, day=day, **values)


def post(pid, *rows, **kw):
    change = l.Post(entries=list(rows), **kw)
    preview = l.post(OWNER, pid, change)
    change.digest = preview['digest']
    return l.post(OWNER, pid, change)


def get_book(pid, day=NEXT):
    with store.connect() as db:
        return l.journal(db, OWNER, pid, day)


def test_ledger_book_costs_actions_void_and_replay(demo):
    pid, batch = demo
    a, b = [r.id for r in batch.accounts]
    s = '600941.SH'
    changes = [entry(a, 'opening', 'o'), entry(b, 'opening', 'o'),
               entry(a, 'deposit', 'cash', currency='CNY', amount='5000'),
               entry(a, 'buy', 'b1', symbol=s, shares=10, price='95', fee='2'),
               entry(a, 'buy', 'b2', symbol=s, shares=10, price='105', fee='3'),
               entry(a, 'sell', 's1', NEXT, symbol=s, shares=3, price='110', fee='1'),
               entry(a, 'transfer', 't', NEXT, target_id=b, symbol=s, shares=4),
               entry(a, 'dividend', 'd', NEXT, symbol=s, currency='CNY', amount='50', tax='9', fee='1'),
               entry(a, 'fx', 'fx', NEXT, currency='CNY', amount='850', received='1000', fee='2'),
               entry(a, 'cash_transfer', 'c', NEXT, currency='HKD', target_id=b, amount='100'),
               entry(b, 'withdraw', 'w', NEXT, currency='HKD', amount='80')]
    req = l.Post(entries=changes, source='test')
    token = l.post(OWNER, pid, req)['digest']
    assert not get_book(pid)['entries']
    req.digest = token
    result = l.post(OWNER, pid, req)
    assert result['saved'] == len(changes)
    assert l.post(OWNER, pid, req)['skipped'] == len(changes)
    book = get_book(pid)
    assert len(book['entries']) == len(changes)
    assert book['balances'][a]['cash'] == {'CNY':'2512.00', 'HKD':'900.00'}
    assert book['balances'][b]['cash']['HKD'] == '20.00'
    sale = next(x for x in book['entries'] if x['kind'] == 'sell')
    assert sale['realized'] == '28.25'
    assert book['balances'][a]['results']['CNY'] == dict(realized='28.25', dividends='40.00')
    view = value(pid, NEXT)
    assert view['total'] == p.money(D('2512') + D(920)*D('.85507') + 17*D('106.25'))
    pos = {x['account_id']:x for x in view['lines'] if x['issuer']}
    assert pos[a]['cost']['amount'] == '1303.25' and pos[b]['cost']['amount'] == '401.00'
    assert pos[a]['cost_delta'] == '78.00'
    assert get_book(pid, DAY)['balances'][a]['cash'] == {'CNY':'2995.00'}
    with pytest.raises(HTTPException, match='冲突'):
        post(pid, dict(changes[2], amount='2000'), source='test')
    with pytest.raises(HTTPException, match='现金不足'):
        post(pid, void_id=changes_id(book, 'cash'), reason='上游撤销')
    with pytest.raises(HTTPException, match='持仓不足'):
        post(pid, entry(a, 'sell', 'bad', symbol=s, shares=21, price='100'))
    assert get_book(pid) == book
    post(pid, void_id=sale['id'], reason='重复成交')
    updated = value(pid, NEXT)
    assert updated['digest'] != view['digest'] and updated['total'] != view['total']
    assert value(pid, DAY)['total'] == p.money(D('2995') + 20 * D('106.25'))
    assert next(x for x in get_book(pid)['entries'] if x['id']==sale['id'])['void_reason'] == '重复成交'


def changes_id(book, ref):
    return next(x['id'] for x in book['entries'] if x['external_id'] == ref)


def test_opening_and_independent_reconciliation(demo):
    pid, batch = demo
    confirm(pid, batch)
    a, b = [r.id for r in batch.accounts]
    with store.connect() as db:
        openings = [entry(k, 'opening', 'start', snapshot_id=p.snapshot(db, OWNER, k, DAY)['id']) for k in (a,b)]
    post(pid, *openings)
    assert value(pid, DAY)['total'] == '255284.62'
    assert all(a['source']=='ledger' for a in value(pid, DAY)['accounts'])
    sale = entry(a, 'sell', 's', symbol='600941.SH', shares=100, price='101')
    with pytest.raises(HTTPException, match='次日'):
        post(pid, sale)
    req = l.Post(entries=[dict(sale,day=NEXT)])
    req.digest = l.post(OWNER, pid, req)['digest']
    post(pid, entry(a, 'deposit', 'flow', NEXT, amount='1', currency='CNY'))
    with pytest.raises(HTTPException, match='重新预览'):
        l.post(OWNER, pid, req)
    result = post(pid, dict(sale,day=NEXT))
    assert result['entries'][0]['realized'] is None
    batch.day = NEXT
    confirm(pid, batch)
    gap = get_book(pid)['balances'][a]['reconciliation']
    assert {x['key'] for x in gap['differences']} == {'600941.SH','CNY'}
    assert get_book(pid)['balances'][a]['cash']['CNY'] == '30101.00'
    with pytest.raises(HTTPException):
        l.post('stranger', pid, req)


def test_ledger_http_contract(local, demo):
    pid, batch = demo
    a = batch.accounts[0].id
    origin = 'http://127.0.0.1:8080'
    client = TestClient(app, base_url=origin, client=('127.0.0.1', 5400))
    url = '/api/portfolios/' + pid
    data = dict(entries=[entry(a,'opening','new')])
    client.headers['Origin'] = origin
    assert client.post(url+'/entries', json=data).status_code == 401
    assert client.post('/api/portfolios/session',headers={'Authorization':'Bearer '+local.read_text().strip()}).status_code == 200
    for invalid in [dict(owner_id='x'), dict(entries=[dict(data['entries'][0], price='1')])]:
        assert client.post(url+'/entries', json={**data,**invalid}).status_code == 422
    result = client.post(url+'/entries', json=data)
    assert result.status_code == 200
    assert client.post(url+'/entries', json=dict(data, digest=result.json()['digest'])).json()['saved'] == 1
    body = client.get(url+'?day='+DAY)
    assert body.headers['cache-control'] == 'private, no-store'
    assert body.json()['ledger']['balances'][a]['opening'] == DAY
    assert client.post(url+'/performance', json=dict(day=NEXT,start=DAY)).status_code == 422


def test_performance_flows_benchmarks_and_partial(demo, monkeypatch):
    pid, batch = demo
    a, b = [r.id for r in batch.accounts]
    s = '600941.SH'
    post(pid, entry(a,'opening','begin'), entry(b,'opening','begin'),
        entry(a,'deposit','c',currency='CNY',amount='1000'),
        entry(a,'buy','b',symbol=s,shares=10,price='100'),
        entry(a,'transfer','t',NEXT,target_id=b,symbol=s,shares=2),
        entry(b,'deposit','h',NEXT,currency='HKD',amount='200'),
        entry(b,'cash_transfer','move',NEXT,currency='HKD',amount='20',target_id=a),
        entry(a,'withdraw','draw',NEXT,currency='HKD',amount='10'))
    hist = [dict(day=day, fx=fx, prices={s:dict(close=close,instrument_id=1),
                'sh000300':dict(close=hs),'hkHSI':dict(close=100)})
            for day,fx,close,hs in [(DAY,'0.8',100,3000),(NEXT,'0.9',110,3030)]]
    body = dict(history=hist, actions=[])
    monkeypatch.setattr(p,'market',lambda *args,**kwargs:body)
    period = perf.Period(start=DAY,day=NEXT)
    result = perf.performance(OWNER,pid,period)
    last = result['points'][-1]
    assert last['total']=='1271.00' and last['incoming']=='180.00' and last['outgoing']=='9.00'
    assert result['profit']=='100.00' and result['twr']=='8.47'
    assert result['hold']['total']==last['total'] and result['hold']['twr']==result['twr']
    assert sum(x['amount'] for x in result['attribution']['rows'])==100
    assert len(result['attribution']['rows'])==1
    assert last['sh000300']=='1.00' and last['hkHSI']=='12.50'
    assert result['benchmarks']['HSIGTR']['value'] is None
    for row, level in zip(hist,[100,110]):
        row['prices']['HSIGTR']=dict(close=level)
    result=perf.performance(OWNER,pid,perf.Period(start=DAY,day=NEXT,total_return=True,cn_bp=0,hk_bp=10000),save=False)
    assert result['points'][-1]['blend']==23.75
    assert result['benchmarks']['HSIGTR']['excess']=='-15.28'
    body['actions'] = [dict(action_date=NEXT,action_type='scale',symbol=s)]
    assert perf.performance(OWNER,pid,period)['twr'] is None
    body['actions'] = []
    hist[-1]['prices'][s]['close'] = None
    missing = perf.performance(OWNER,pid,period)
    assert missing['twr'] is missing['xirr'] is missing['profit'] is None
    assert missing['points'][-1]['issues']
    with store.connect() as db:
        assert db.execute('SELECT count(*) FROM portfolio_daily').fetchone()[0] == 2
        assert db.execute('SELECT total_cents FROM portfolio_daily WHERE day=?',(NEXT,)).fetchone()[0] is None
    post(pid, entry(a,'deposit','new',NEXT,currency='CNY',amount='1'))
    with store.connect() as db:
        assert not db.execute('SELECT 1 FROM portfolio_daily').fetchone()
    assert perf.xirr({'2025-01-01':-100,'2026-01-01':110})=='10.00'
    assert perf.xirr({'2025-01-01':-100,'2026-01-01':90})=='-10.00'
    assert perf.xirr({'2023-01-01':-100,'2024-01-01':230,'2024-12-31':-132}) is None
    assert perf.xirr({'2025-01-01':0,'2026-01-01':20}) is None


def test_share_verification_and_unmatched_cash_flow(demo, monkeypatch):
    pid, batch = demo
    a, b = [r.id for r in batch.accounts]
    s = '00941.HK'
    opening = entry(a,'opening','start')
    post(pid,opening,entry(b,'opening','start'),
         entry(a,'deposit','amount',currency='HKD',amount='2000'),
         entry(a,'buy','trade',symbol=s,shares=10,price='100',fee='1'))
    with pytest.raises(HTTPException, match='重复设置'):
        post(pid,dict(opening,external_id='again'))
    with pytest.raises(HTTPException, match='现金不足'):
        post(pid,entry(a,'withdraw','oops',NEXT,currency='HKD',amount='1999'),
             entry(a,'deposit','late',NEXT,currency='HKD',amount='2000'))
    assert len(get_book(pid)['entries']) == 4

    def action(day,symbols,since,history=None):
        out=prices(day,symbols,since,history)
        if since < NEXT <= day:
            out['actions'] = [dict(action_date=NEXT,action_type='scale',symbol=s)]
        return out
    monkeypatch.setattr(p,'market',action)
    assert value(pid, NEXT)['total'] is None
    post(pid,entry(a,'adjust','check',NEXT,symbol=s,shares=20,note='拆股后股数'))
    current = value(pid, NEXT)
    assert current['total'] is not None
    assert next(x for x in current['lines'] if x['issuer'])['cost']['amount']=='1001.00'
    post(pid,entry(a,'sell','exit',NEXT,symbol=s,shares=20,price='55',fee='5'))
    closed=get_book(pid)['balances'][a]
    assert not closed['positions'] and closed['cash']['HKD']=='2094.00'
    assert closed['results']['HKD']['realized']=='94.00'


def test_no_silent_performance_for_membership_change(demo):
    pid, batch = demo
    with store.connect(write=True) as db:
        p.close_account(db,OWNER,pid,batch.accounts[0].id,p.Day(day=NEXT))
    with pytest.raises(HTTPException, match='成员'):
        perf.performance(OWNER,pid,perf.Period(day=NEXT,start=DAY))
    with pytest.raises(HTTPException, match='两个日期'):
        perf.performance(OWNER,pid,perf.Period(day=NEXT,start=NEXT))


def test_account_edit_and_exclusive_portfolio(local, demo):
    pid, batch = demo
    aid = batch.accounts[0].id
    origin = 'http://127.0.0.1:8080'
    client = TestClient(app, base_url=origin, client=('127.0.0.1', 5400))
    client.headers['Origin'] = origin
    url = '/api/portfolios'
    client.post(url+'/session', headers={'Authorization':'Bearer '+local.read_text().strip()}).raise_for_status()
    other = client.post(url, json={'name':'独立组合'}).json()['id']
    assert 'accounts' not in client.get(url).json()
    account = dict(alias='内地', day=DAY, region='mainland')
    assert client.post(f'{url}/{pid}/accounts', json=account).status_code == 409
    path = f'{url}/{other}/accounts'
    target = client.post(path, json=account).json()['id']
    assert target != aid
    assert client.post(path, json=dict(account, id=aid)).status_code == 422
    edit = dict(previous_alias='内地', previous_region='mainland', alias='长期', region='hongkong')
    assert client.post(path+'/'+aid, json=edit).status_code == 404
    assert client.post(path+'/'+aid+'/close', json=dict(day=NEXT)).status_code == 422
    with pytest.raises(HTTPException, match='同一组合'):
        post(pid, entry(aid,'cash_transfer','x',target_id=target,amount='1',currency='CNY'))
    path = f'{url}/{pid}/accounts/{aid}'
    assert client.post(path, json=dict(edit, portfolio_id=other)).status_code == 422
    assert client.post(path, json=edit).json() == {'id':aid}
    assert client.post(path, json=edit).status_code == 409
    assert client.post(path+'/close', json=dict(day=NEXT)).status_code == 200
    with store.connect() as db:
        assert p.members(db, OWNER, other, NEXT)[0]['alias'] == '内地'
        assert p.members(db, OWNER, pid, DAY)[0]['alias'] == '长期'
        assert aid not in [a['id'] for a in p.members(db, OWNER, pid, NEXT)]


def test_cost_per_share_and_account_routes(demo):
    pid, batch = demo
    pos = batch.accounts[0].positions[0]
    pos.shares = '3'
    pos.cost = p.Cost(unit_amount='78.1250', currency='CNY')
    with pytest.raises(ValidationError):
        p.Holding(**pos.model_dump(), channel='hongkong')
    with pytest.raises(ValidationError):
        p.Cost(**pos.cost.model_dump(), amount='78')
    assert confirm(pid, batch) == 2
    pos.cost.unit_amount = '78.125'
    assert confirm(pid, batch) == 0
    old = value(pid)
    line = next(i for i in old['lines'] if i.get('symbol') == pos.symbol)
    assert (line['cost']['unit_amount'], line['cost']['amount'], line['cost_delta']) == ('78.125','234.38','84.37')
    assert line['channel'] == 'mainland'
    with store.connect(write=True) as db:
        p.edit_account(db, OWNER, pid, batch.accounts[0].id, p.AccountEdit(
            alias='新名称', region='hongkong', previous_alias='内地', previous_region='mainland'))
    lines = {i['symbol']: i['channel'] for i in value(pid)['lines'] if i.get('symbol')}
    assert lines == {'600941.SH':'sh_connect', '300866.SZ':'sz_connect', '00941.HK':'hongkong', '00700.HK':'hongkong'}
    assert value(pid)['total'] == old['total']
    pos.cost.unit_amount = '99999999999999'
    with pytest.raises(HTTPException, match='总成本'):
        confirm(pid, batch)


def test_transfer_and_dividend_use_account_channel(demo):
    pid, batch = demo
    a, b = [r.id for r in batch.accounts]
    symbol = '00941.HK'
    dividend = entry(a, 'dividend', 'div', symbol=symbol, currency='HKD', amount='100', fee='2')
    with pytest.raises(ValidationError):
        l.Entry(**dividend)
    post(pid, entry(a,'opening','o'), entry(b,'opening','o'),
         entry(a,'deposit','cash',currency='HKD',amount='5000'),
         entry(a,'buy','stock',symbol=symbol,shares=50,price='80'),
         entry(a,'transfer','move',symbol=symbol,shares=20,target_id=b), dict(dividend, tax='20'))
    book = get_book(pid)
    assert book['balances'][a]['cash']['HKD'] == '1078.00'
    assert book['balances'][a]['results']['HKD']['dividends'] == '78.00'
    transfer = next(e for e in book['entries'] if e['kind']=='transfer')
    assert (transfer['channel'], transfer['target_channel']) == ('southbound', 'hongkong')
    for aid, channel, cost in [(a,'southbound','2400.00'), (b,'hongkong','1600.00')]:
        pos = book['balances'][aid]['positions'][0]
        assert (pos['channel'], pos['cost']['unit_amount'], pos['cost']['amount']) == (channel,'80',cost)
    with store.connect(write=True) as db:
        p.edit_account(db, OWNER, pid, a, p.AccountEdit(alias='复核', region='hongkong',
                       previous_alias='内地', previous_region='mainland'))
    revised = get_book(pid)
    assert revised['balances'][a]['positions'][0]['channel'] == 'hongkong'
    assert revised['entries'] == book['entries']


def test_upgrade_rejects_shared_accounts_atomically(tmp_path, monkeypatch):
    monkeypatch.setenv('ALPHALAKE_WORKSPACE', str(tmp_path))
    with sqlite3.connect(store.database_path()) as db:
        db.executescript(old_schema().replace(store.ACCOUNT_DDL, OLD_ACCOUNTS) + 'PRAGMA user_version=4;')
        db.execute("INSERT INTO account VALUES('prior','a','旧账户')")
        for pid in ('left', 'right'):
            db.execute("INSERT INTO portfolio VALUES('prior',?,?)", (pid,pid))
            db.execute("INSERT INTO portfolio_account VALUES('prior',?,'a',?,NULL)", (pid,DAY))
    with pytest.raises(ValueError, match='多重归属'):
        portfolio_setup.setup()
    with sqlite3.connect(store.database_path()) as db:
        assert db.execute('PRAGMA user_version').fetchone()[0] == 4
        assert db.execute('SELECT count(*) FROM portfolio_account').fetchone()[0] == 2
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='new_account'").fetchone()


def test_date_view_mixes_sources_without_lookahead_or_double_counting(demo):
    pid, batch = demo
    a, b = batch.accounts
    confirm(pid, batch)
    with store.connect() as db:
        sid = p.snapshot(db, OWNER, a.id, DAY)['id']
    post(pid, entry(a.id,'opening','o',snapshot_id=sid),
         entry(a.id,'sell','s',NEXT,symbol='600941.SH',shares=100,price='101'))
    assert value(pid, DAY)['total'] == '255284.62'
    next_view = value(pid, NEXT)
    assert next_view['total'] == '254759.62'
    assert [(a['source'], a['date']) for a in next_view['accounts']] == [('ledger',NEXT),('carried',DAY)]
    assert next_view['difference']['net'] == '-525.00'
    # 对账单与账簿冲突时不能把账簿持仓覆盖回去。
    batch.day = NEXT
    batch.accounts = [a]
    assert confirm(pid, batch) == 1
    assert value(pid, NEXT)['total'] == next_view['total']
    with store.connect(write=True) as db:
        c = p.add_account(db, OWNER, pid, p.NewAccount(day=DAY, alias='后来确认',region='mainland'))['id']
    batch.accounts = [p.Balance(id=c, previous_id=None, cash={'CNY':'50'}, positions=[])]
    assert confirm(pid, batch) == 1
    early = value(pid)
    assert early['total'] is None and early['known']=='255284.62'
    assert early['accounts'][-1]['source']=='missing'
    assert value(pid, NEXT)['difference'] is None
    assert value(pid, NEXT)['total']=='254809.62'


def test_previous_holdings_cannot_block_current_view(demo, monkeypatch):
    pid, batch = demo
    confirm(pid, batch)
    batch.day = NEXT
    batch.accounts[0].positions.pop()
    confirm(pid, batch)
    monkeypatch.setattr(p, 'MAX_SYMBOLS', 3)
    def limited(day, symbols, since, history=None):
        assert len(symbols) == 3 and history is None
        return prices(day, symbols, since)
    monkeypatch.setattr(p, 'market', limited)
    v = value(pid, NEXT)
    assert v['difference'] is None and v['total'] == '205284.62'


def test_date_view_http_read_only_and_stale_action(local, demo, monkeypatch):
    pid, batch = demo
    confirm(pid, batch)
    origin = 'http://127.0.0.1:8080'
    client = TestClient(app, base_url=origin, client=('127.0.0.1',5400), headers={'Origin':origin})
    url = f'/api/portfolios/{pid}'
    path = url+'/view?day='+DAY
    assert client.get(path).status_code==401
    client.post('/api/portfolios/session',headers={'Authorization':'Bearer '+local.read_text().strip()}).raise_for_status()
    with store.connect() as db:
        check = db.execute('PRAGMA data_version').fetchone()[0]
        v = client.get(path).json()
        assert 'version' not in v and v['pricing_date']==DAY and 'history' not in client.get(url+'?day='+DAY).json()
        assert client.get(path).json()==v
        assert db.execute('PRAGMA data_version').fetchone()[0]==check
    assert client.get(url+'/view?day=2099-12-31').status_code==422
    assert client.post(url+'/views',json={'day':DAY,'mode':'confirmed'}).status_code in (404,405)
    shock = dict(day=DAY,digest=v['digest'],issuer='company:13',price_bp=-1000,hkd_bp=0)
    assert client.post(url+'/stress',json=shock).json()['change']=='-12084.65'
    def repriced(*args):
        data = prices(*args)
        data['prices'][0]['close'] += 1
        return data
    monkeypatch.setattr(p,'market',repriced)
    assert client.get(path).json()['total']=='255784.62'
    assert client.post(url+'/stress',json=shock).status_code==409
    assert client.post(url+'/limits',json=dict(day=DAY,digest=v['digest'],subject='company:13',
                       max_bp=4000,reason='单一发行人')).status_code==409
    with store.connect() as db:
        assert not p.active_limits(db, OWNER, pid, DAY)


@pytest.mark.parametrize('version',[5,6])
def test_upgrade_keeps_cash_and_trades(tmp_path,monkeypatch,version):
    monkeypatch.setenv('ALPHALAKE_WORKSPACE',str(tmp_path))
    monkeypatch.setattr(portfolio_setup,'KEY',tmp_path/'key')
    with sqlite3.connect(store.database_path()) as db:
        db.executescript(old_schema()+f'PRAGMA user_version={version};')
        db.execute("INSERT INTO portfolio VALUES('local','p','测试')")
        db.execute("INSERT INTO account VALUES('local','a','p','账户','mainland',?,NULL)",(DAY,))
        db.execute("INSERT INTO account_snapshot VALUES(1,'local','a',?,1,'t','sha',1,1,'')",(DAY,))
        db.execute("INSERT INTO cash_balance VALUES(1,'CNY',12000)")
        db.execute('CREATE TABLE portfolio_view (version INTEGER, result TEXT)')
        for i,e in enumerate([entry('a','opening','o',snapshot_id=1),entry('a','deposit','d',NEXT,currency='CNY',amount='88')],1):
            payload=l.Entry(**e).model_dump(exclude_none=True)
            db.execute("""INSERT INTO account_entry VALUES(?,'local','a',NULL,?,?,?,'manual',?,?,'t',NULL,NULL)""",
                (i,e['day'],e['kind'],e.get('snapshot_id'),e['external_id'],p.dump(payload)))
    portfolio_setup.setup()
    portfolio_setup.setup()
    with store.connect() as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='portfolio_view'").fetchone()
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        assert db.execute('SELECT cents FROM cash_balance').fetchone()[0]==20800
        assert l.rolled(db,OWNER,'p',DAY)[0]['snapshot']['cash']=={'CNY':'120.00'}
        assert db.execute("SELECT amount FROM account_entry WHERE id=2").fetchone()[0]=='88'


def test_fund_positions_and_untracked_warnings(demo, monkeypatch):
    pid, batch = demo
    account = batch.accounts[0]
    account.positions = [p.Holding(symbol=s, shares='1000') for s in ('161130.SZ', '511880.SH')]
    account.cash = {'CNY': '0'}
    batch.accounts = [account]
    with pytest.raises(ValidationError):
        p.Holding(symbol='511880.SZ', shares='1')
    with pytest.raises(ValidationError):
        p.Holding(symbol='161130.SH', shares='1')
    def funds(day, symbols, since, history=None):
        body = prices(day, symbols, since, history)
        for i, (code, close) in enumerate([('161130.SZ','4.528'),('511880.SH','100.045')], 10):
            body['prices'].append(dict(symbol=code, instrument_id=i, instrument_type='etf', name=code,
                list_code='portfolio_funds', price_status='same_day', currency='CNY', fx_cny=D(1), close=D(close)))
        return body
    monkeypatch.setattr(p, 'market', funds)
    assert not p.confirm(OWNER,pid,batch)['warnings']
    confirm(pid, batch)
    v = value(pid)
    assert all(g['fund'] for g in v['issuers']) and v['top5'] is None
    assert v['known'] == '104573.00' and len(v['issuers']) == 2 and not v['research']
    with store.connect() as db:
        sid = p.snapshot(db,OWNER,account.id,DAY)['id']
    post(pid,entry(account.id,'opening','fund-open',snapshot_id=sid),
         entry(account.id,'sell','fund-sale',NEXT,symbol='161130.SZ',shares=100,price='4.5'))
    assert value(pid,NEXT)['known']=='104570.20'
    account.positions.append(p.Holding(symbol='160000.SZ',shares='1'))
    account.previous_id = sid
    warnings = p.confirm(OWNER,pid,batch)['warnings']
    assert len(warnings)==1 and '160000.SZ' in warnings[0] and '暂不计价' in warnings[0]


def test_latest_price_and_later_identity_are_view_only(demo, monkeypatch):
    pid, r = demo
    def unknown(*args):
        body = prices(*args)
        body['prices'] = body['prices'][:-1]
        return body
    monkeypatch.setattr(p, 'market', unknown)
    confirm(pid, r)
    pending = value(pid)
    assert pending['total'] is pending['top5'] is None
    assert any('证券身份待核' in (g['issue'] or '') for g in pending['issuers'])

    def delayed(*args):
        body = prices(*args)
        body['prices'][-1].update(verified_from=first, price_status='last_available',
                                 price_date='2026-12-24')
        return body

    monkeypatch.setattr(p, 'market', delayed)
    first = DAY
    v = value(pid)
    assert v['total'] == '255284.62'
    assert next(line for line in v['lines'] if line['symbol'] == '00700.HK')['price_date'] == '2026-12-24'
    first = NEXT
    assert value(pid)['total'] is None
    with store.connect() as db:
        assert db.execute("SELECT instrument_id FROM position WHERE ticker='00700.HK'").fetchone()[0] is None


def test_initial_diluted_cost_sale_and_void(demo):
    pid, batch = demo
    a = batch.accounts[0]
    a.positions[0].cost = p.Cost(unit_amount='10', currency='CNY')
    confirm(pid, batch)
    post(pid, entry(a.id, 'sell', 'partial', NEXT, symbol='600941.SH', shares=100, price='101', fee='5'))
    book = get_book(pid)
    sale = next(e for e in book['entries'] if e['kind'] == 'sell')
    assert sale['realized'] is None
    assert book['balances'][a.id]['cash']['CNY'] == '30095.00'
    with store.connect() as db:
        assert tuple(db.execute("SELECT shares,cost_cents,basis FROM position WHERE account_id=? AND cost_cents IS NOT NULL",
                                (a.id,)).fetchone()) == (400, -509500, 'diluted')
    assert get_book(pid, DAY)['balances'][a.id]['cash']['CNY'] == '20000.00'
    post(pid, void_id=sale['id'], reason='重复')
    restored = get_book(pid)['balances'][a.id]
    assert not restored['traded']
    assert next(x for x in restored['positions'] if x['symbol']=='600941.SH')['cost']['amount']=='5000.00'


def test_top_five_includes_standalone_stocks_and_skips_larger_fund(demo, monkeypatch):
    pid, batch = demo
    a, b = batch.accounts
    a.cash = {'CNY':'100'}
    b.cash = {}
    a.positions = [p.Holding(symbol='511880.SH', shares='100')]
    a.positions.extend(p.Holding(symbol=f'60000{i}.SH', shares=str(i)) for i in range(1,7))
    b.positions = [p.Holding(symbol='600006.SH', shares='1')]

    def market(day, symbols, since, history=None):
        body = prices(day, [], since, history)
        body['prices'] = [dict(symbol=s, instrument_id=i, name=s, price_status='same_day',
            instrument_type='etf' if s=='511880.SH' else 'equity', exchange_mic='XSHG',
            list_code='test', currency='CNY', fx_cny=D(1), close=D(10))
            for i,s in enumerate(sorted(symbols),1)]
        return body

    monkeypatch.setattr(p, 'market', market)
    confirm(pid, batch)
    v = value(pid)
    assert v['total'] == '1320.00'
    assert v['fund_weight'] == '75.76'
    assert v['top5'] == '15.91'  # (7 + 5 + 4 + 3 + 2) × 10 / 1320
    first = next(g for g in v['issuers'] if not g['fund'])
    assert first['key'] == 'single:600006.SH' and first['amount'] == '70.00'


def test_decision_targets_and_history(demo):
    pid, r = demo
    confirm(pid, r)

    def record(day=DAY, **kwargs):
        return p.view(
            OWNER,
            pid,
            day,
            p.Decision(
                day=day, digest=value(pid, day)['digest'], subject='company:13', reason='两地合并', **kwargs
            ),
        )

    record(action='设置目标', target_bp=2500)
    assert value(pid)['targets'] == {'company:13': 2500} and not value(pid)['limits']
    with pytest.raises(HTTPException, match='成交'):
        record(action='持有', entries=[123])
    record(NEXT, action='撤销目标')
    assert not value(pid, NEXT)['targets']
    assert value(pid)['decisions'][0]['weight'] == '47.34'
    assert len(value(pid)['decisions']) == 1


def test_v8_upgrade(local, demo):
    pid, r = demo
    confirm(pid, r)
    before = value(pid)
    with store.connect(write=True) as db:
        for table in ('watch_member', 'watch_group', 'watch_item'):
            db.execute('DROP TABLE '+table)
        db.executescript('DROP TABLE decision_entry; DROP TABLE portfolio_decision; PRAGMA user_version=8;')
    portfolio_setup.setup()
    portfolio_setup.setup()
    assert value(pid) == before


def test_contributions_cash_fx_sale_fees_and_linking(demo, monkeypatch):
    pid, batch = demo
    a, b = [r.id for r in batch.accounts]
    s = '00941.HK'
    end = '2026-12-30'
    post(
        pid,
        entry(a, 'opening', 'open'),
        entry(b, 'opening', 'begin'),
        entry(a, 'deposit', 'money', currency='HKD', amount='1000'),
        entry(a, 'buy', 'buy', NEXT, symbol=s, shares=10, price='80', fee='2'),
        entry(a, 'dividend', 'div', NEXT, symbol=s, currency='HKD', amount='20', tax='3'),
        entry(a, 'sell', 'sell', end, symbol=s, shares=10, price='91', fee='1'),
    )
    hist = [
        dict(
            day=d,
            fx=fx,
            prices={
                s: dict(close=q, instrument_id=3, tradeday=True),
                'sh000300': dict(close=100),
                'hkHSI': dict(close=100),
            },
        )
        for d, fx, q in [(DAY, '0.8', 80), (NEXT, '0.9', 90), (end, '0.9', 92)]
    ]
    monkeypatch.setattr(p, 'market', lambda *a, **kw: dict(history=hist, actions=[]))
    result = perf.performance(OWNER, pid, perf.Period(start=DAY, day=end, cn_bp=5000, hk_bp=4000), save=False)
    assert result['profit'] == '211.60'
    assert result['points'][-1]['blend'] == 5
    assert result['stats']['volatility'] is None and result['stats']['sharpe'] is None
    rows = result['attribution']['rows']
    assert {r['kind']: r['amount'] for r in rows} == {'汇兑': 100, '价差': 99, '税费': -5.4, '分红': 18}
    assert sum(r['points'] for r in rows) == pytest.approx(26.45)
    with store.connect() as db:
        assert not db.execute('select * from portfolio_daily').fetchone()


def test_risk_drops_closed_days_and_distributions(demo):
    from application.portfolio_analysis import risk
    from datetime import date, timedelta

    pid, batch = demo
    confirm(pid, batch)
    v = value(pid)
    history = [
        dict(
            day=str(date(2026, 1, 1) + timedelta(days=i)),
            fx='0.9',
            prices={
                x['symbol']: dict(
                    close=100 + (i % 5),
                    tradeday=i != 3 or x['symbol'] != '600941.SH',
                    instrument_id=x['instrument_id'],
                )
                for x in v['lines']
                if x['issuer']
            },
        )
        for i in range(41)
    ]
    data = risk(
        v,
        dict(
            history=history,
            actions=[dict(symbol='600941.SH', action_type='distribution', action_date='2026-01-10')],
        ),
        60,
        'issuer',
    )
    assert data['count'] == 37
    assert len(data['rolling']) == 8 and data['rolling'][-1]['day'] == data['end']
    for k in ('weight', 'risk', 'stress'):
        assert sum(r[k] for r in data['rows']) == pytest.approx(100)
    assert len(data['rows']) == 5
    assert all(x is None for x in data['full'][-1])


def test_stage_drawdown_months_and_short_history():
    from application.portfolio_analysis import statistics

    points = [
        dict(day=d, nav=n, session=True)
        for d, n in [('2026-11-30', '1'), ('2026-12-01', '0.8'), ('2026-12-02', '0.9')]
    ]
    stats = statistics(points, None, None)
    assert stats['drawdown'] == pytest.approx(-20)
    assert stats['current'] == pytest.approx(-10)
    assert stats['duration'] == 2
    assert stats['monthly']['2026-12'] == pytest.approx(-10)
    assert [r['value'] for r in stats['stages'][:4]] == ['12.50', None, '-10.00', None]


def test_fundamentals_period_and_basis(demo, monkeypatch):
    from contextlib import contextmanager
    from application import portfolio_analysis as analysis
    from data_sources.stock import pages

    @contextmanager
    def sample():
        db = sqlite3.connect(':memory:')
        db.executescript("""
          CREATE TABLE stock_company(ticker,instrument_id,financial);
          INSERT INTO stock_company VALUES('300866.SZ',2,0);
          CREATE TABLE stock_financials(ticker,report_period,available_at,total_shares,net_income_parent_ttm,
            equity_parent,revenue_ttm,operating_profit_ttm,operating_cash_flow_ttm,capital_expenditure_cash_ttm);
          INSERT INTO stock_financials VALUES
            ('300866.SZ','2026-09-30','2026-12-28 16:00:00+00',10,300,800,60,20,50,5),
            ('300866.SZ','2026-06-30','2026-08-30 16:00:00+00',10,50,500,120,20,40,5),
            ('300866.SZ','2025-06-30','2025-08-30 16:00:00+00',10,40,300,100,10,30,6);
        """)
        yield db, {}
        db.close()

    monkeypatch.setattr(pages, 'snapshot', sample)
    pid, batch = demo
    confirm(pid, batch)
    v = value(pid)
    for line in v['lines']:
        line['instrument_type'] = 'equity'
    result = analysis.fundamentals(v, {})
    profit = next(x for x in result['lookthrough'] if x['label']=='归母净利')
    assert profit['growth']==25 and D(profit['change'])==D(profit['prior'])/4
    assert result['summary']['pe']['value'] == 25
    pair = next(x for x in result['rows'] if x['code']=='300866.SZ')['comparison']['cash']
    assert pair == [30/10**8,40/10**8]
    assert result['summary']['growth']['value'] == 20
    assert result['summary']['roe']['value'] == 12.5
    assert result['summary']['pe']['coverage'] < 100
    assert not any('pe' in x for x in result['rows'] if x['code'].endswith('.HK'))


def test_daily_profit_excludes_deposit_and_opening(demo):
    pid, batch = demo
    confirm(pid, batch)
    assert value(pid)['daily'] is None
    a = batch.accounts[0].id
    post(pid, entry(a, 'deposit', 'in', NEXT, amount='400', currency='CNY'))
    assert value(pid, NEXT)['daily']['profit'] == '0.00'


def test_trade_decision_exit_and_private_review(demo):
    from tools.portfolio_review import review

    pid, batch = demo
    a, b = [r.id for r in batch.accounts]
    post(
        pid,
        entry(a, 'opening', 'start'),
        entry(b, 'opening', 'start'),
        entry(a, 'deposit', 'money', currency='CNY', amount='1000'),
        entry(a, 'buy', 'buy', symbol='300866.SZ', shares=1, price='99'),
        entry(a, 'sell', 'sell', NEXT, symbol='300866.SZ', shares=1, price='100'),
    )
    with store.connect() as db:
        ids = [r['id'] for r in l.entries(db, OWNER, pid) if r['kind'] in ('buy', 'sell')]
    v = value(pid, NEXT)
    assert v['exited'][0]['symbol'] == '300866.SZ'
    p.view(
        OWNER,
        pid,
        NEXT,
        p.Decision(
            day=NEXT, digest=v['digest'], subject='300866.SZ', action='清仓', entries=ids, reason='论点被推翻'
        ),
    )
    result = review(pid, NEXT, DAY)
    assert result['performance']['profit'] == '-25.00'
    assert len(result['decisions'][0]['entries']) == 2
    assert 'risk_gap' in result


def test_session_stats_threshold_and_nonzero_variance():
    from application.portfolio_analysis import statistics
    from datetime import date, timedelta

    rows = [
        dict(day=str(date(2024, 1, 1) + timedelta(days=i)), session=True, nav=str(1 + i % 3 / 100))
        for i in range(121)
    ]
    assert statistics(rows[:60], 100, None)['volatility'] is None
    assert statistics(rows[:61], 100, None)['volatility'] > 0
    assert statistics(rows[:120], 100, None)['sharpe'] is None
    assert statistics(rows, 100, None)['sharpe'] is not None


def test_hk_fiscal_ttm_currency_and_incomplete_reports(demo):
    from application import portfolio_analysis as analysis
    pid, batch = demo
    confirm(pid, batch)
    v = value(pid)
    hk = next(x for x in v['lines'] if x['symbol'] == '00700.HK')
    data = []
    for year, period, end, income in [
        (2027, 'H1', '2026-09-30', 40), (2026, 'FY', '2026-03-31', 100),
        (2026, 'H1', '2025-09-30', 20), (2025, 'FY', '2025-03-31', 90),
        (2025, 'H1', '2024-09-30', 10),
    ]:
        row = dict(symbol=hk['symbol'], instrument_id=hk['instrument_id'], fiscal_year=year,
                   fiscal_period=period, report_period=end, currency='USD', fx='7', effective_date=DAY,
                   total_shares=1000, source_layout='NORMAL_HK', accounting_standards='UAS')
        data.append(dict(row, statement_type='income', income=income, sales=income*10, op=income*2))
        data.append(dict(row, statement_type='balance', equity=income*10))
    def result():
        r = analysis.fundamentals(v, dict(reports=data))
        return next(x for x in r['rows'] if x['code']=='00700.HK'), r['summary']

    x, summary = result()
    assert x['pe'] == pytest.approx(351.8 * 0.85507 * 1000 / (120 * 7))
    assert x['pb'] == pytest.approx(351.8 * 0.85507 * 1000 / (400 * 7))
    assert x['roe'] == 40 and x['growth'] == 20 and x['cash'] is None
    assert summary['pe']['value'] == pytest.approx(x['pe'])
    data[2]['accounting_standards'] = 'IAS'
    assert result()[0]['pe'] is None
    data[2]['accounting_standards'] = 'UAS'
    data[0]['fx'] = None
    x, summary = result()
    assert x['pe'] is None and x['margin'] == 20 and 'margin' not in summary
    data[0]['source_layout'] = 'BANK_HK'
    assert 'pe' not in result()[0]


def test_hk_capital_periods_loss_and_units(demo):
    from application import portfolio_analysis as analysis
    pid, batch = demo
    confirm(pid, batch)
    v = value(pid)
    for line in v['lines']:
        line['instrument_type'] = 'equity'
    rows = []
    for year, period, end in [(2026, 'H1', '2026-06-30'), (2025, 'FY', '2025-12-31'),
                              (2025, 'H1', '2025-06-30'), (2024, 'FY', '2024-12-31')]:
        common = dict(symbol='00700.HK', instrument_id=4, fiscal_year=year, fiscal_period=period,
                      report_period=end, currency='USD', fx='7', total_shares=1000,
                      effective_date=DAY, source_layout='NORMAL_HK', accounting_standards='UAS')
        rows.extend([
            dict(common, statement_type='income', income=120, sales=800, op=200, pretax=120, tax=30),
            dict(common, statement_type='balance', equity=850, total_equity=900, cash=100, disclosed_debt=200),
            dict(common, statement_type='cashflow', ocf=500 if year==2026 else 100,
                 fixed_flow=None if period=='H1' else -30, intangible_flow=-10),
        ])
    def read():
        result = analysis.fundamentals(v, dict(reports=rows))
        return next(r for r in result['rows'] if r['code']=='00700.HK'), result['summary']

    r, summary = read()
    size = 1000 * 351.8 * 0.85507 / 7
    assert r['roic'] == 15 and r['netDebt'] == pytest.approx(10000 / size)
    assert r['fcf'] == pytest.approx(6000 / size) and r['capex_period']=='2025-12-31'
    assert r['cashflow_period']=='2026-06-30' and not r['fixed_only']
    assert summary['roic']['value'] == 15
    rows[0]['pretax'] = -20
    rows[5]['intangible_flow'] = None
    r, _ = read()
    assert r['roic'] is None and r['roic_gap']=='税前利润非正'
    assert r['fixed_only'] and r['fcf'] == pytest.approx(7000 / size)
    for row in rows:
        row['disclosed_debt'] = None
    assert read()[0]['netDebt'] is None


def test_v9_symbol_upgrade(local, demo):
    pid, batch = demo
    confirm(pid, batch)
    before = value(pid)
    with store.connect(write=True) as db:
        for table in ('watch_member', 'watch_group', 'watch_item'):
            db.execute('DROP TABLE '+table)
        for table in ('position', 'reconciliation_position'):
            db.execute(f"""UPDATE {table} SET ticker=CASE substr(ticker,-2)
                       WHEN 'HK' THEN 'HKEX:' WHEN 'SZ' THEN 'SZSE:' ELSE 'SHSE:' END
                       ||substr(ticker,1,instr(ticker,'.')-1)""")
        db.execute('PRAGMA user_version=9')
    portfolio_setup.setup()
    portfolio_setup.setup()
    assert value(pid) == before
    with pytest.raises(ValidationError):
        p.Holding(symbol='HKEX:00700', shares='1')


def test_hold_vs_sale(demo, monkeypatch):
    pid, batch = demo
    a, b = [r.id for r in batch.accounts]
    s = '600941.SH'
    end = '2026-12-30'
    post(pid, entry(a,'opening','a'), entry(b,'opening','b'),
         entry(a,'deposit','cash',currency='CNY',amount='1000'),
         entry(a,'buy','start',symbol=s,shares=100,price='10'),
         entry(a,'sell','cut',NEXT,symbol=s,shares=50,price='12',fee='2'))
    hist = [dict(day=d,fx=None,prices={s:dict(close=q,instrument_id=1,tradeday=True)})
            for d,q in [(DAY,10),(NEXT,12),(end,11)]]
    body = dict(history=hist, actions=[])
    monkeypatch.setattr(p,'market',lambda *args,**kwargs:body)
    def run():
        return perf.performance(OWNER,pid,perf.Period(start=DAY,day=end),save=False)
    r = run()
    assert r['points'][-1]['total']=='1148.00' and r['hold']['total']=='1100.00'
    assert r['hold']['twr']=='10.00' and r['twr']=='14.80'
    assert r['difference'][0]['parts']=={'价差':50,'税费':-2}
    assert r['difference'][0]['points']==pytest.approx(4.8)
    assert r['hold']['drawdown']==pytest.approx(-100/12)
    hist[-1]['prices'][s]['close'] = None
    assert run()['hold']['gap'].startswith(end)
    hist[-1]['prices'][s]['close'] = 11
    body['actions'] = [dict(action_date=end,symbol=s,action_type='scale',scale_factor=2)]
    assert run()['hold']['total']=='2200.00'


def test_entitlement_before_sale(demo, monkeypatch):
    pid, batch = demo
    a, b = [r.id for r in batch.accounts]
    s, end = '600941.SH','2026-12-30'
    post(pid, entry(a,'opening','a'), entry(b,'opening','b'),
         entry(a,'deposit','cash',currency='CNY',amount='1000'),
         entry(a,'buy','start',symbol=s,shares=100,price='10'),
         entry(a,'sell','exit',NEXT,symbol=s,shares=100,price='9'))
    post(pid,
         entry(a,'dividend','div',end,symbol=s,currency='CNY',amount='100',tax='10'))
    hist = [dict(day=d,fx=None,prices={s:dict(close=q,instrument_id=1,tradeday=True)})
            for d,q in [(DAY,10),(NEXT,9),(end,10)]]
    event = dict(action_date=NEXT,symbol=s,action_type='distribution',cash_dividend_per_10=10,payable_date=end)
    body = dict(history=hist,actions=[event])
    monkeypatch.setattr(p,'market',lambda *args,**kwargs:body)
    def run():
        return perf.performance(OWNER,pid,perf.Period(start=DAY,day=end),save=False)
    r = run()
    assert r['hold']['total']=='1090.00' and r['profit']=='-10.00'
    event['distribution_currency']='CNY'
    claim, = run()['receivables']
    assert claim['shares']==100 and claim['gross']=='100.00' and claim['net']=='90.00'
    body['actions'].append(event.copy())
    assert all('net' not in x for x in run()['receivables'])
    body['actions'].pop()
    assert r['archive'][0]['final']==0 and r['difference'][0]['amount']==-100
    assert r['intervals']['episodes'][0]['recovery'] is None
    assert r['intervals']['episodes'][0]['drivers']==[dict(symbol=s, points=-10)]
    event['action_date']=end
    assert '股息数量' in run()['hold']['gap']


def test_rolling_and_recovery():
    from datetime import date, timedelta
    from application.portfolio_compare import intervals
    points = [dict(day=str(date(2025,1,1)+timedelta(days=i)),session=True,nav=str(n))
              for i,n in enumerate([1,.75,.8,1,1.1]+[1.1]*59)]
    stats = intervals(points)
    assert stats['episodes']==[dict(drivers=[],start='2025-01-01',bottom='2025-01-02',recovery='2025-01-04',drop=-25,fall=1,duration=3)]
    assert [w['count'] for w in stats['windows']]==[43,1]
    assert points[-1]['rolling']==pytest.approx(10) and points[-1]['rolling_vol']>0
    points[1]['nav']=None
    assert intervals(points) is None


def test_target_replay_lags_close_and_preserves_cash(demo, monkeypatch):
    pid, batch = demo
    a,b=[r.id for r in batch.accounts]
    s = '600941.SH'
    end='2026-12-30'
    post(pid,entry(a,'opening','a'),entry(b,'opening','b'),
         entry(a,'deposit','cash',currency='CNY',amount='1000'),
         entry(a,'buy','start',symbol=s,shares=100,price='10'))
    with store.connect(write=True) as db:
        db.execute("""INSERT INTO portfolio_decision(owner_id,portfolio_id,day,subject,name,action,target_bp,reason,invalidation,recorded_at)
          VALUES(?,?,?,?,?,'设置目标',5000,'test','',?)""",(OWNER,pid,DAY,s,s,NEXT+'T16:00:00+08:00'))
    hist=[dict(day=d,fx=None,prices={s:dict(close=q,instrument_id=1,tradeday=True)})
          for d,q in [(DAY,10),(NEXT,12),(end,11)]]
    monkeypatch.setattr(p,'market',lambda *args,**kwargs:dict(history=hist,actions=[]))
    def run(lot):
        return perf.performance(OWNER,pid,perf.Period(start=DAY,day=end,
            policy=dict(mode='once',lots={s:lot},band_bp=300,fee_bp=10)),save=False)
    r=run(10)
    assert r['hold']['total']=='1100.00' and r['target']['total']=='1099.45'
    fill,=r['target']['fills']
    assert (fill['signal'],fill['day'],fill['shares'])==(NEXT,end,-50)
    assert run(100)['target']['fills']==[]
    hist[-1]['prices'][s]['tradeday']=False
    assert run(10)['target']['pending']==[s]
    with pytest.raises(ValidationError):
        run(0)


def test_target_calendar_band_and_southbound():
    from application.portfolio_compare import simulate, Rebalance
    s='00700.HK'
    books={'a':dict(cash={'HKD':'1000'},positions={s:dict(symbol=s,instrument_id=3,shares='100',channel='southbound',verified_day=DAY)})}
    records=[dict(day=DAY,recorded_at=DAY+'T12:00:00+08:00',subject=s,target_bp=5000)]
    days=[DAY,NEXT,'2026-12-30','2027-01-04','2027-01-05']
    history=[dict(day=d,fx='1',southbound_open=i!=2,prices={s:dict(close=10 if not i else 20,instrument_id=3,tradeday=True)}) for i,d in enumerate(days)]
    def run(mode):
        cfg=perf.Policy(mode=mode,lots={s:5},fee_bp=10,band_bp=300)
        return simulate(dict(history=history),{'a'},books,{},dict(a='账户'),Rebalance(cfg,records,books,{'a'}))
    assert run('once')['fills']==[]
    assert run('band')['fills'][0]['day']==days[3]
    for mode in ('month','quarter','year'):
        r=run(mode)
        assert r['fills'][0]['day']==days[4] and r['fills'][0]['shares']==-25
        assert r['total']=='2999.50'
    assert books['a']['positions'][s]['shares']=='100'


def test_missing_cash_only_interrupts_counterfactual(demo,monkeypatch):
    pid,batch=demo
    a,b=[x.id for x in batch.accounts]
    s='600941.SH'
    post(pid,entry(a,'opening','a'),entry(b,'opening','b'),
         entry(a,'deposit','cash',currency='CNY',amount='1000'),
         entry(a,'buy','buy',symbol=s,shares=100,price='10'),
         entry(a,'sell','sell',NEXT,symbol=s,shares=50,price='12'),
         entry(a,'withdraw','out',NEXT,amount='500',currency='CNY'))
    r=perf.performance(OWNER,pid,perf.Period(start=DAY,day=NEXT),save=False)
    assert r['twr'] is not None and '现金不足' in r['hold']['gap'] and r['difference'] is None


def test_independent_portfolios_and_distribution(monkeypatch):
    from application import portfolio_compare as c
    s='300866.SZ'
    data=dict(history=[dict(day=d,prices={s:dict(instrument_id=2,close=q,tradeday=True)})
                       for d,q in [(DAY,10),(NEXT,8)]],
              actions=[dict(symbol=s,action_date=NEXT,action_type='distribution',source='tdx',cash_dividend_per_10=10)])
    monkeypatch.setattr(p,'market',lambda *a:data)
    req=c.Simulation(start=DAY,day=NEXT,mixes=[dict(name='甲',weights={s:10000}),dict(name='乙',weights={s:5000})])
    data['actions'].append(dict(symbol=s,action_date=NEXT,action_type='share_capital_change',source='tdx'))
    first,second=c.sandbox(req)
    assert first['twr']=='-10.00' and second['twr']=='-5.00'
    assert second['stats']['drawdown']==pytest.approx(-5)
    assert first['components'][0]['contribution']==-10
    data['history'][-1]['prices'][s]['close']=None
    assert 'gap' in c.sandbox(req)[0]
    req.mixes[0].weights[s]=10001
    with pytest.raises(HTTPException):
        c.sandbox(req)


def test_watchlist_is_separate_and_user_managed(local, monkeypatch):
    monkeypatch.setattr("application.market.market", prices)
    origin = 'http://127.0.0.1:8080'
    client = TestClient(app, base_url=origin, client=('127.0.0.1', 5400))
    url = '/api/watchlist'
    client.headers.update({'Origin': origin})
    assert client.get('/api/portfolios').status_code == 401
    assert client.get(url).json() == {'items': [], 'groups': []}
    codes = ['600941.SH','00941.HK']
    for name in ['一组','二组']:
        gid = client.post(url+'/groups', json={'name': name}).json()['id']
        assert client.post(url+'/add',json={'tickers':codes*2,'group':gid}).status_code == 200
    facts = client.post(url+"/facts", json={"tickers":codes}).json()["rows"]
    assert facts[codes[1]]["currency"] == "HKD" and facts[codes[0]]["price"] == 106.25
    assert client.post(url+'/add',json={'tickers':['99999.HK','300866.SZ']}).status_code == 422
    assert client.post(url+'/note',json={'ticker':codes[0],'note':'跟踪现金'}).status_code == 200
    assert client.post(url+'/groups/1/delete').is_success
    assert client.post(url+'/remove',json={'tickers':[codes[1]], 'group':gid}).is_success
    items = {r['ticker']:r for r in client.get(url).json()['items']}
    assert len(items)==2 and items[codes[0]]['groups']==[gid] and not items[codes[1]]['groups']
    assert items[codes[0]]['note']=='跟踪现金'
    assert client.post(url+'/remove',json={'tickers':codes}).is_success
    portfolio_setup.setup()
    assert not client.get(url).json()['items']
    with store.connect() as db:
        assert db.execute('SELECT count(*) FROM portfolio').fetchone()[0] == 0
        assert not db.execute('SELECT * FROM watch_member').fetchall()
    local.unlink()
    assert client.get(url).is_success
    assert client.post(url+'/session').status_code in (404, 405)
    assert client.post(url+'/groups', json={'name':'三组'}, headers={'Origin':'https://other.example'}).status_code == 403
    assert client.post(url+'/groups', json={'name':'三组'}).is_success


def test_upgrade_v11_and_watchlist_batch(local, monkeypatch, capsys):
    from tools import watchlist
    monkeypatch.setattr('application.market.market', prices)
    with store.connect(write=True) as db:
        for table in ('watch_member', 'watch_group', 'watch_item'):
            db.execute('DROP TABLE '+table)
        db.execute('PRAGMA user_version=11')
        db.execute("INSERT INTO portfolio VALUES('local','one','组合')")
    portfolio_setup.setup()
    assert watchlist.listing() == {'items': [], 'groups': []}
    monkeypatch.setattr('sys.argv', ['watchlist','--add','600941.SH','00941.HK'])
    watchlist.main()
    watchlist.main()
    assert len(watchlist.listing()['items']) == 2
    capsys.readouterr()
    monkeypatch.setattr('sys.argv', ['watchlist','--tdx-symbols'])
    watchlist.main()
    assert capsys.readouterr().out.strip() == 'sh600941'
    monkeypatch.setattr('sys.argv', ['watchlist','--hk-symbols'])
    watchlist.main()
    assert capsys.readouterr().out.strip() == '00941.HK'
    with store.connect() as db:
        assert db.execute('SELECT name FROM portfolio').fetchone()[0] == '组合'
