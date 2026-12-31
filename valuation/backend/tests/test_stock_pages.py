"""财务读模型的期间、事实边界、只读API和原子发布回归。"""
import asyncio
from datetime import date
from decimal import Decimal
import json
import sqlite3

from fastapi import FastAPI
import httpx
import pytest

from api.stock import router
from data_sources.stock import pages
from data_sources.stock.metrics import BASE_FIELDS, FLOWS, BALANCES, derive, period_start
from tools.publish_stock import build, publish


def export_fixture(root):
    root.mkdir()
    def write(name, rows):
        (root/name).write_text(''.join(json.dumps(r)+'\n' for r in rows))
    definitions = {m.source:dict(field=m.source,unit=m.unit,period_basis='instant' if m.kind == 'balance' else 'ytd',valid_from=None,valid_to=None) for m in FLOWS+BALANCES}
    definitions.update({m.direct:dict(field=m.direct,unit=m.unit,period_basis='quarter',valid_from=None,valid_to=None) for m in FLOWS if m.direct})
    write('fields.jsonl',definitions.values())
    write('companies.jsonl',[dict(instrument_id=i,quote=None,source_identity_status='active') for i in [1,2,3]])
    write('industries.jsonl',[dict(instrument_id=1,industry_memberships=[dict(taxonomy_code='tdx_shenwan_industry',node_name='消费电子')])])
    write('conflicts.jsonl',[])
    write('record_states.jsonl',[])
    records=[]
    for instrument,code in [(1,'300866'),(2,'600036')]:
        for index,(period,revenue) in enumerate([('2024-12-31','100'),('2025-03-31','25'),('2025-06-30','60'),('2025-12-31','150'),('2026-03-31','40'),('2026-06-30','90')]):
            row={f:None for f in BASE_FIELDS}
            row.update(instrument_id=instrument,code=code,period=period,source_record_id=instrument*100+index,
                artifact_sha256='a'*64,available_at=None,source_observed_at='2026-10-20T00:00:00Z',
                revenue_cumulative=revenue,cost_of_revenue=str(Decimal(revenue)/2),net_income_ytd='20',net_income_parent_ytd='10',
                reported_adjusted_net_income='8',operating_profit_cumulative='30',operating_cash_flow_cumulative='25',
                research_and_development_expense='5',total_assets='200',total_liabilities='80',total_equity='120',total_shares='100000000')
            records.append(row)
    write('records.jsonl',records)
    return [dict(instrument_id=1,ticker='300866.SZ',name='合成消费公司'),dict(instrument_id=2,ticker='600036.SH',name='合成银行'),dict(instrument_id=3,ticker='688001.SH',name='缺数公司')]


@pytest.fixture
def publication(tmp_path,monkeypatch):
    monkeypatch.setenv('ALPHALAKE_WORKSPACE',str(tmp_path))
    directory=tmp_path/'inputs'
    scope=export_fixture(directory)
    candidate=tmp_path/'candidate.sqlite'
    release,audit=build(directory,candidate,scope,{'600036.SH':True},'2026-10-20T00:00:00Z',date(2026,9,30))
    output=tmp_path/'stock'/'stock.sqlite'
    receipts=tmp_path/'receipts';receipts.mkdir()
    publish(candidate,output,scope,receipts)
    return directory,scope,output,release,audit,receipts


def request(path,headers=None):
    app=FastAPI();app.include_router(router,prefix='/api')
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            return await client.get(path,headers=headers)
    return asyncio.run(run())


@pytest.mark.parametrize('basis,end,expected', [('quarter','2026-06-30','50'),('ytd','2026-06-30','90'),('ttm','2026-06-30','180'),('quarter','2026-03-31','40')])
def test_periods_are_exact_and_current_does_not_require_announcement(publication,basis,end,expected):
    result=request('/api/stock/300866.SZ/financials?basis='+basis).json()
    series={s['metric_id']:s for s in result['series']}
    point=next(p for p in series['revenue']['points'] if p['period_end']==end)
    assert Decimal(point['value'])==Decimal(expected)
    assert series['total_assets']['period_basis']=='instant'
    assert series['total_assets']['points'][-1]['value']=='200'
    assert result['reports'][-1]['available_at'] is None
    assert not any('FN' in s['field'] for s in result['series'])


def test_latest_real_period_gaps_financial_and_missing_issuer(publication):
    assert request('/api/stock/300866.SZ').json()['company']['latest_report_period']=='2026-06-30'
    rows=request('/api/stock/300866.SZ/financials').json()['series']
    assert any(p['value'] is None for p in rows[0]['points'])
    bank=request('/api/stock/600036.SH/financials').json()
    margin=next(s for s in bank['series'] if s['metric_id']=='gross_margin')
    assert margin['points'][-1]['value'] is None and margin['points'][-1]['status']=='not_applicable'
    assert next(s for s in bank['series'] if s['metric_id']=='asset_liability_ratio')['points'][-1]['value']=='0.4'
    assert request('/api/stock/688001.SH/financials').json()['periods']==[]
    assert request('/api/stock?q=合成').json()['total']==2
    result=request('/api/stock?q=300866').json()['results'][0]
    assert result['ticker']=='300866.SZ'
    for series in rows:
        if series['metric_id'] in result['quarter']:
            point=result['quarter'][series['metric_id']]
            for key in ('value','status','warning','period_end'):
                assert point[key]==series['points'][-1][key]
    assert result['quarter']['revenue']['value']=='50'
    assert request('/api/stock?q=688001').json()['results'][0]['quarter']['revenue']['value'] is None
    assert request('/api/stock?q=600036').json()['results'][0]['quarter']['gross_margin']['status']=='not_applicable'
    assert request('/api/stock?q=%25').json()['total']==0
    assert request('/api/stock/999999.SH').status_code==404
    assert request('/api/stock/BJSE:920001').status_code==422


def test_versions_etag_query_bounds_and_http_never_starts_process(publication,monkeypatch):
    import subprocess
    monkeypatch.setattr(subprocess,'run',lambda *a,**kw:pytest.fail('HTTP must not start process'))
    first=request('/api/stock')
    assert first.status_code==200
    assert request('/api/stock',{'if-none-match':first.headers['etag']}).status_code==304
    assert request('/api/stock/metrics').json()['metrics']
    assert request('/api/stock?offset=18446744073709551616').status_code==422
    assert request('/api/stock/300866.SZ/financials?release_id=old').status_code==409
    for suffix in ['limit=41','view=raw_sql','basis=unknown','basis=annual&limit=11']:
        assert request('/api/stock/300866.SZ/financials?'+suffix).status_code==422
    annual=request('/api/stock/300866.SZ/financials?basis=annual&limit=5').json()
    assert annual['periods'][-1]['end']=='2025-12-31'
    assert request('/api/stock/300866.SZ/financials?basis=annual').status_code==200
    ten=request('/api/stock/300866.SZ/financials?basis=annual').json()
    assert len(ten['periods'])==10 and ten['periods'][0]['end']=='2016-12-31'
    assert len(request('/api/stock/300866.SZ/financials?limit=40').json()['periods'])==40


def test_zero_negative_missing_and_direct_quarter_policy():
    end=date(2026,6,30)
    records={'2026-06-30':{'revenue_cumulative':'100','revenue':'0','total_assets':'0','net_income_parent_ytd':'-10'},'2026-03-31':{'revenue_cumulative':'100','net_income_parent_ytd':'-5'}}
    values,states=derive(end,records,{})
    assert values['revenue']=='0'
    assert values['net_income_parent']=='-5'
    assert values['gross_margin_quarter'] is None
    assert 'asset_liability_ratio' in states['not_applicable']
    records['2026-06-30']['revenue']='90'
    values,states=derive(end,records,{})
    assert values['revenue']=='90' and 'revenue' in states['quarter_difference_conflict']
    assert values['revenue_ttm'] is None
    assert period_start(end,'quarter')==date(2026,4,1)
    assert period_start(end,'ttm')==date(2025,7,1)


@pytest.mark.parametrize('metric,field', [('net_income_parent','net_income_parent_ytd'),('operating_margin','operating_profit_cumulative')])
@pytest.mark.parametrize('prior', ['0','-10'])
@pytest.mark.parametrize('current', [None,'0','10'])
def test_comparison_requires_current_before_rejecting_nonpositive_base(tmp_path,monkeypatch,metric,field,prior,current):
    monkeypatch.setenv('ALPHALAKE_WORKSPACE',str(tmp_path))
    directory=tmp_path/'inputs'
    scope=export_fixture(directory)
    records=[json.loads(line) for line in (directory/'records.jsonl').read_text().splitlines()]
    # 补齐上年同期TTM组成，使负／零基期不是缺历史造成的假象。
    records.append(dict(records[0],period='2024-06-30',source_record_id=999))
    for row in records:
        if row['instrument_id']==1:
            if row['period']=='2025-06-30':row[field]=prior
            elif row['period']=='2026-06-30':row[field]=current
    (directory/'records.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in sorted(records,key=lambda r:(r['instrument_id'],r['period']))))
    candidate=tmp_path/'candidate.sqlite'
    build(directory,candidate,scope,{'600036.SH':True},'2026-10-20T00:00:00Z',date(2026,9,30))
    receipts=tmp_path/'receipts';receipts.mkdir()
    publish(candidate,tmp_path/'stock'/'stock.sqlite',scope,receipts)
    for basis in ('quarter','ytd','ttm'):
        result=request('/api/stock/300866.SZ/financials?basis='+basis).json()
        points=next(s['points'] for s in result['series'] if s['metric_id']==metric)
        before=next(p for p in points if p['period_end']=='2025-06-30')
        point=next(p for p in points if p['period_end']=='2026-06-30')
        assert before['value'] is not None and Decimal(before['value'])<=0
        if current is None:
            assert point['value'] is None and point['yoy'] is None and point['change'] is None
            assert point['comparison_status']=='missing_component'
        elif metric=='net_income_parent':
            assert point['value'] is not None and point['change'] is not None and point['yoy'] is None
            assert point['comparison_status']=='incomparable_base'
        else:
            assert point['value'] is not None and point['yoy'] is not None and point['change'] is not None
            assert point['comparison_status']=='derived'


def test_existing_direct_quarter_values_do_not_require_cumulative_history():
    for direct, source in [('total_operating_revenue_quarter','total_operating_revenue'),
                            ('cost_of_revenue_quarter','cost_of_revenue')]:
        for amount in ['0','125.5']:
            values, states=derive(date(2024,12,31),{'2024-12-31':{direct:amount}}, {})
            assert values[direct]==amount
            assert values[source] is None
            assert direct not in states.get('missing_component',[])
            assert direct not in states.get('derived',[])


def test_replay_keeps_inode_and_failed_publish_rolls_back(publication,tmp_path,monkeypatch):
    directory,scope,output,release,audit,receipts=publication
    candidate=tmp_path/'repeat.sqlite'
    build(directory,candidate,scope,{'600036.SH':True},'2026-10-21T00:00:00Z',date(2026,9,30))
    inode=output.stat().st_ino
    assert publish(candidate,output,scope,receipts)['status']=='unchanged'
    assert output.stat().st_ino==inode
    with sqlite3.connect(candidate) as conn:
        r=json.loads(conn.execute('SELECT payload FROM stock_release').fetchone()[0]);r['content_signature']='b'*64;r['release_id']='stock-changed'
        conn.execute('UPDATE stock_release SET payload=?',(json.dumps(r),))
    import tools.publish_stock as publisher
    real_verify=publisher.verify
    def fail_after_swap(path,scope):
        if path==output:raise ValueError('synthetic reopen failure')
        return real_verify(path,scope)
    pending=receipts/'previous.pending'
    pending.write_bytes(b'interrupted')
    with pytest.raises(ValueError,match='切换中断'):
        publish(candidate,output,scope,receipts)
    assert pending.read_bytes()==b'interrupted'
    pending.unlink()
    pending.hardlink_to(output)
    (receipts/'previous.sqlite').write_bytes(b'rollback')
    monkeypatch.setattr(publisher,'verify',fail_after_swap)
    with pytest.raises(ValueError,match='synthetic'):
        publish(candidate,output,scope,receipts)
    assert pages.detail('300866.SZ')['release']['release_id']==release['release_id']
    assert (receipts/'previous.sqlite').read_bytes()==b'rollback'
    assert not (receipts/'previous.pending').exists()


def test_changed_units_and_scope_reject_before_publish(publication,tmp_path):
    directory,scope,output,release,_,_=publication
    definitions=[json.loads(r) for r in (directory/'fields.jsonl').read_text().splitlines()]
    definitions[0]['unit']='USD'
    (directory/'fields.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in definitions))
    with pytest.raises(ValueError,match='单位'):
        build(directory,tmp_path/'invalid.sqlite',scope,{},'2026-10-20T00:00:00Z',date(2026,9,30))
    assert pages.detail('300866.SZ')['release']['release_id']==release['release_id']


def test_status_uses_latest_projected_core_not_source(tmp_path):
    folder = tmp_path/'inputs'
    scope = export_fixture(folder)
    companies = folder/'companies.jsonl'
    companies.write_text(''.join(json.dumps(dict(json.loads(line), financial_status='available'))+'\n'
                                 for line in companies.read_text().splitlines()))
    records = folder/'records.jsonl'
    rows = [json.loads(line) for line in records.read_text().splitlines()]
    for r in rows:
        if r['period'] == '2026-06-30':
            r.update(revenue_cumulative='0' if r['instrument_id'] == 1 else None,
                     net_income_parent_ytd=None, total_assets=None)
    records.write_text(''.join(json.dumps(r)+'\n' for r in rows))
    path = tmp_path/'snapshot.sqlite'
    build(folder,path,scope,{},'2026-10-20T00:00:00Z',date(2026,9,30))
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT financial_status FROM stock_company ORDER BY instrument_id').fetchall() == [
            ('partial',), ('missing_source',), ('missing_source',)]


def test_research_bridge_uses_matched_periods_and_preserves_gaps(publication):
    from tools.operating_bridge import review

    result = review('300866.SZ')
    assert result['quarter']['change']['gross_profit'] == Decimal('7.5')
    assert result['basis_sha256'] == review('300866.SZ')['basis_sha256']
    pair = result['two_quarters']
    assert pair['periods'][0] == dict(start='2025-01-01', end='2025-06-30')
    assert pair['revenue_growth'] == Decimal('.5')
    assert pair['current']['operating_margin'] == Decimal(30) / 90
    assert pair['current']['cash_after_purchases'] is None
    assert result['ytd']['scale_at_prior_margin'] == 15
    assert result['ytd']['current']['cash_less_profit'] == 5  # 来源整体净利润，不用归母
    assert result['ytd']['current']['cash_after_purchases'] is None
    assert result['ytd']['unexplained_operating_change'] is None
    for ticker in ('600036.SH', '688001.SH'):
        with pytest.raises(ValueError, match='非金融'):
            review(ticker)


def test_research_bridge_separates_margin_expenses_and_conflicts():
    from tools.operating_bridge import FIELDS, amounts, bridge

    points = {k: dict(value='0', status='reported', warning=None) for k in FIELDS}
    points['revenue']['value'] = '100'
    points['cost_of_revenue']['value'] = '60'
    prior = amounts(points)
    points['revenue']['value'] = '120'
    points['selling_expenses']['value'] = '8'
    points['operating_profit']['value'] = '-2'
    result = bridge(prior, amounts(points))
    assert result['scale_at_prior_margin'] == 8
    assert result['margin_at_current_sales'] == 12
    assert result['unexplained_operating_change'] == -14
    points['cost_of_revenue']['warning'] = 'quarter_difference_conflict'
    assert bridge(prior, amounts(points))['scale_at_prior_margin'] is None
    assert amounts(points)['operating_profit'] == -2
    points['revenue']['value'] = '0'
    points['cost_of_revenue']['warning'] = None
    assert amounts(points)['gross_margin'] is None
    assert amounts(points)['gross_profit'] == -60


def test_operating_comparison_keeps_levels_and_changes_distinct(monkeypatch):
    from tools import operating_bridge as ob

    points = {k: dict(value='0', status='reported', warning=None) for k in ob.FIELDS}
    points['revenue']['value'] = '100'
    points['cost_of_revenue']['value'] = '40'
    points['selling_expenses']['value'] = '10'
    prior = ob.amounts(points)
    points['revenue']['value'] = '120'
    points['selling_expenses']['value'] = '26'
    result = ob.bridge(prior, ob.amounts(points))
    assert result['revenue_growth'] == Decimal('0.2')
    assert result['change']['gross_less_selling'] == 4
    assert result['change']['gross_less_selling_ratio'] == Decimal('-0.05')
    points['selling_expenses']['value'] = None
    assert ob.amounts(points)['gross_less_selling_ratio'] is None
    points['revenue']['value'] = '0'
    assert ob.bridge(ob.amounts(points), prior)['revenue_growth'] is None

    snapshot = dict(release_id='one', latest='2026-09-30', scope='provider_default')
    peer = dict(snapshot)
    monkeypatch.setattr(ob, 'review', lambda t: dict(snapshot if t == 'A' else peer, ticker=t))
    assert ob.compare('A', ['B'])['peers'][0]['ticker'] == 'B'
    with pytest.raises(ValueError, match='重复'):
        ob.compare('A', ['A'])
    for key in snapshot:
        peer = {**snapshot, key: 'different'}
        with pytest.raises(ValueError, match='不一致'):
            ob.compare('A', ['B'])


def test_forecast_margin_requirements_separate_research_and_fixed_costs():
    from tools.operating_bridge import margin_requirements

    base = dict(revenue=Decimal(100), cost_of_revenue=Decimal(60), selling_expenses=Decimal(5),
                administrative_expenses=Decimal(10), research_and_development_expense=Decimal(8))
    bridge = dict(model_input_ebit=Decimal(16), adjusted_ebit=Decimal(20), lease_adjustment=Decimal(0),
                  model_input_margin=Decimal('.16'), adjusted_margin=Decimal('.20'),
                  research_expense=Decimal(8), research_amortization=Decimal(4))
    year = dict(year=1, revenue_million_cny=Decimal(200), revenue_multiple_of_base=Decimal(2),
                economic_ebit_million_cny=Decimal(50), adjusted_operating_margin=Decimal('.25'),
                expense_basis_ebit_million_cny=Decimal(30), research_expense_million_cny=Decimal(40),
                research_amortization_million_cny=Decimal(20))
    model = dict(unit='million_CNY', margin_bridge=bridge, forecast=[year])
    result = margin_requirements(base, model)
    assert result['base']['residual_ratio'] == Decimal('-.01')
    first = result['years'][0]
    assert first['expense_margin'] == Decimal('.15')  # 调整率提高，费用化利润率下降
    assert first['required_gross_margin'] == Decimal('.51')
    assert first['required_other_net_ratio'] == Decimal('.10')
    assert first['required_gross_margin_fixed_admin'] == Decimal('.46')
    assert first['implied_selling_expenses'] == -12
    assert first['selling_only_requires_negative_expense']
    for key in ('revenue', 'selling_expenses', 'research_and_development_expense'):
        with pytest.raises(ValueError):
            margin_requirements(base | {key: None}, model)
    for key in ('revenue_multiple_of_base', 'research_amortization_million_cny', 'year'):
        with pytest.raises(ValueError):
            margin_requirements(base, model | dict(forecast=[year | {key: Decimal(3)}]))
    with pytest.raises(ValueError, match='租赁'):
        margin_requirements(base, model | dict(margin_bridge=bridge | dict(lease_adjustment=Decimal(1))))


def test_independent_authors_share_only_frozen_sources(publication, monkeypatch):
    from data_sources.research_reports import file_digest
    from data_sources.operating_events import frozen_basis
    from tools import research_reports as cli
    from tools.operating_bridge import review

    ticker = '300866.SZ'
    facts = review(ticker)
    origin = dict(financial_period=facts['latest'], information_as_of=facts['information_as_of'],
                  operating_calendar=facts['operating_calendar'], documents={'Q3': {'sha256': 'a'*64}},
                  filing_id='old-report', assumptions={'growth': 0.6}, value=123)
    monkeypatch.setattr(cli, 'sources', lambda *args: origin)
    bundle = cli.packet(ticker, 'old-report')
    path, digest = frozen_basis(bundle, create=True)
    assert file_digest(path) == digest
    assert facts['ttm_revenue'] == 180
    assert set(json.loads(path.read_bytes())) == {'documents', 'operating'}
    assert 'old-report' not in path.read_text() and 'assumptions' not in path.read_text()
    origin.update(value=800, assumptions={'growth': 0.1})
    assert frozen_basis(cli.packet(ticker, 'other'), create=True) == (path, digest)
    path.write_text('{}')
    with pytest.raises(ValueError, match='摘要不符'):
        frozen_basis(bundle)
    origin.update(operating_calendar={'events': []})
    with pytest.raises(ValueError, match='期间、截止或事件范围'):
        cli.packet(ticker, 'other')
