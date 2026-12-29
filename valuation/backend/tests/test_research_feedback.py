import json
import sqlite3
import pytest

from tools import research_feedback as f


def test_separate_companies_and_frozen_inputs(tmp_path):
    rows = [dict(ticker=str(i), pool='core' if i<400 else 'expansion') for i in range(500)]
    selected = f.sample(rows, 1)
    assert len(selected)==30 and list(selected.values()).count('holdout')==10
    assert selected == f.sample(rows[::-1], 1)
    p = tmp_path/'lock'
    h = f.save(p, selected)
    with pytest.raises(FileExistsError):
        f.save(p, {})
    p.write_text('{}')
    with pytest.raises(ValueError):
        f.checked(p, h)
    for bad in ({}, {'a':[1,2,3,False,'凭据']}, {'a':[1,2,3,float('nan'),'凭据']}):
        with pytest.raises(ValueError):
            f.forecasts({'a'}, bad)


def test_asof_and_conflict():
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    cols = [m.column(b) for b in ('ttm','quarter') for m in f.STOCK_METRICS if m.id in f.FIELDS]
    db.execute(f"create table stock_financials(ticker, report_period, status_json, {','.join(cols)})")
    for year in range(2022,2026):
        db.execute('insert into stock_financials values (?,?,?,?,?,?,?,?,?,?,?)',
                   ('t',f'{year}-09-30',json.dumps({'quarter_difference_conflict':['revenue']}),
                    *[str(100*(year-2021)) if col=='revenue_ttm' else '0' for col in cols]))
    data = f.history(db,'t',2022,2023)
    assert set(data)=={2022,2023} and f.values(data,2023)==[100,0,0,0]
    assert f.values(data,2023,'quarter')==[None]*4


def test_paired_comparisons_keep_abstentions_and_company_clusters():
    rows = [dict(ticker=t, origin=2025, actual=3, forecast=2, flat=0) for t in 'aab']
    assert f.compare(rows,'forecast','flat')['passed']
    assert not f.compare(rows[:2],'forecast','flat')['passed']
    rows[1]['forecast']=None
    result=f.compare(rows,'forecast','flat')
    assert not result['passed'] and result['n']==2 and result['eligible']==3


def test_watch_reopens_on_revision_and_never_judges_from_notice():
    assert f.target('2027-06-30') == '2027-06-30'
    with pytest.raises(ValueError):
        f.target('2027-06-29')
    assert f.target('2026年第四季度')=='2026-12-31'
    assert f.target('截至2027年三季度的滚动十二个月')=='2027-09-30'
    with pytest.raises(ValueError):
        f.target('2026年第四季度预告')
    assert f.adjudicate(None,None)=='等待披露'
    assert f.adjudicate('v',None)=='披露待核'
    r=dict(version='v',reviewer='甲',locator='合并表p8',reason='低于阈值',action='重审产量',decision='推翻')
    with pytest.raises(ValueError):
        f.adjudicate('v',r)
    r['actual']='0元'
    assert f.adjudicate('v',r)=='推翻'
    assert f.adjudicate('w',r)=='证据变化待复核'


def test_remaining_year_compares_like_for_like():
    assert f.remaining_growth(100, .10, 20, 30)==pytest.approx(90/70-1)
    assert f.remaining_growth(100, .10, None, 30) is None
    assert f.remaining_growth(100, .10, 10, 100) is None


def test_watch_cycle(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from tools import data_health

    registry = tmp_path/'watch.csv'
    registry.write_text('证券,名称,指标,观察期,来源,验证条件,处理,本次链接\n'
                        'SHSE:600001,甲,收入,2026年报,年报,增长,修订,/research/company\n')
    claim = tmp_path/'watch.json'
    claim.write_text(json.dumps([dict(metric='收入', period='2026年报', source='年报',
                                      test='增长', consequence='修订')]))
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.execute('create table stock_financials(ticker,report_period,artifact_sha256,available_at,source_record_id)')

    @contextmanager
    def snapshot():
        yield db, dict(metrics_version=1, release_id='s', information_as_of='cutoff')

    monkeypatch.setattr(f, 'snapshot', snapshot)
    monkeypatch.setattr(f, 'read_report', lambda id: SimpleNamespace(id=id, tickers=['SHSE:600001']))
    monkeypatch.setattr(f, 'verified_file', lambda r, _: (
        SimpleNamespace(sha256='registered'), (registry if r.id=='batch' else claim).read_bytes()))
    monkeypatch.setattr(data_health, 'guidance', lambda p: dict(
        latest='2027-01-01', stale=0, scope=1, notices={'SHSE:600001':'2027-01-01'}))

    def run(step, decisions=None):
        path = tmp_path/step
        f.watch('batch', path, decisions or {})
        return next(iter(json.loads(path.read_bytes())['rows'].items()))

    key, pending = run('pending')
    assert pending['notice'] and pending['status']=='等待披露'
    db.execute("insert into stock_financials values('SHSE:600001','2026-12-31','a',null,1)")
    _, due = run('due')
    assert due['status']=='披露待核'
    reviews = {key:dict(version=due['version'], decision='推翻', reviewer='甲', locator='表1',
                        reason='未增长', actual='0%', action='修订')}
    assert run('done', reviews)[1]['status']=='推翻'
    db.execute("update stock_financials set artifact_sha256='b'")
    assert run('again', reviews)[1]['status']=='证据变化待复核'
    original = json.loads(claim.read_bytes())[0]
    for invalid, message in [([original, original], '重复'), ([dict(original, test=' ')], '内容不全')]:
        claim.write_text(json.dumps(invalid))
        with pytest.raises(ValueError, match=message):
            run('invalid')
    claim.write_text('[]')
    with pytest.raises(ValueError, match='原始研究不符'):
        run('conflict')


def test_progress_two_quarters(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace

    req = tmp_path/'req'
    req.write_text(json.dumps(dict(inputs=dict(ticker='t', reporting_currency='CNY',
        period_date_10q='2025-09-30', prepared_ttm=dict(financials=dict(revenues=100)),
        valuation_assumptions=dict(annual_forecast=[dict(growth=.10)])))))
    report = SimpleNamespace(tickers=['t'], financial_period=f.date(2025,9,30))
    monkeypatch.setattr(f, 'read_report', lambda _: report)
    monkeypatch.setattr(f, 'verified_file', lambda *_: (SimpleNamespace(sha256='x'), req.read_bytes()))
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.execute('create table stock_financials(ticker,report_period,revenue_ttm,revenue,status_json,artifact_sha256)')
    for end, amt in [('2024-12-31',20),('2025-03-31',30),('2025-09-30',20),('2025-12-31',28),('2026-03-31',32)]:
        db.execute("insert into stock_financials values('t',?,1e8,?,'{}','a')",(end,amt*1e6))

    @contextmanager
    def snapshot():
        yield db, dict(release_id='s')

    monkeypatch.setattr(f, 'snapshot', snapshot)
    f.progress('r',f.date(2026,3,31),tmp_path/'first')
    assert json.loads((tmp_path/'first').read_text())['remaining_growth']==pytest.approx(0)
    db.execute("delete from stock_financials where report_period='2025-03-31'")
    f.progress('r',f.date(2026,3,31),tmp_path/'missing')
    assert json.loads((tmp_path/'missing').read_text())['remaining_growth'] is None
    db.execute("insert into stock_financials values('t','2026-09-30',1.12e8,null,'{}','b')")
    f.progress('r',f.date(2026,9,30),tmp_path/'final')
    assert json.loads((tmp_path/'final').read_text())['error_pp']==pytest.approx(-2)
    with pytest.raises(ValueError):
        f.progress('r',f.date(2026,12,31),tmp_path/'invalid')


def test_screen_tracks_exact_report_without_invalidating_unrelated_reviews(monkeypatch):
    from datetime import datetime
    from types import SimpleNamespace

    rows = [dict(ticker=t, name=t, report_id=t, url='/research/'+t, mode='story', run_id=t,
                 financial_period='2026-09-30', research={'published_at':'2026-12-21T00:00:00Z'})
            for t in ('a', 'b')]
    data = dict(rows=rows, dataset=dict(build_version='story-screen-v1'))
    monkeypatch.setattr(f, 'load_dataset', lambda i: (data, None, i))
    reports = {t:SimpleNamespace(tickers=[t], status='complete', financial_period='2026-09-30',
               published_at=datetime.fromisoformat('2026-12-21T00:00:00Z'), run_ids=[t]) for t in ('a','b')}
    monkeypatch.setattr(f, 'read_report', reports.__getitem__)
    monkeypatch.setattr(f, 'company_watch', lambda r: [{'period':'2026-12-31'}])
    _, old = f.screen_rows('first')
    rows[1].update(report_id='new', url='/research/new', mode='pending', run_id=None)
    reports['new'] = SimpleNamespace(**{**vars(reports['b']), 'run_ids':[]})
    signature, new = f.screen_rows('second')
    assert signature == 'second' and len(new) == 2
    assert [new[k]['ticker'] for k in old.keys() & new.keys()] == ['a']
    for change in ({'ticker':'a'}, {'url':'/research/b'}, {'run_id':'b'},
                   {'mode':'diagnostic'}, {'financial_period':'2026-06-30'}):
        original = rows[1]
        rows[1] = original | change
        with pytest.raises(ValueError, match='选股'):
            f.screen_rows('second')
        rows[1] = original
    from tools.valuation_results import digest_value

    rows[0]['renewal'] = dict(previous_run='a')
    rows[0]['run_id'] = digest_value(['a', rows[0]['renewal']])
    assert f.screen_rows('financing')[1] == new
    rows[0]['renewal']['previous_run'] = 'b'
    with pytest.raises(ValueError, match='融资'):
        f.screen_rows('financing')
