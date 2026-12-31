"""选股使用真实登记文件和临时workspace；不读取主库、不重新估值。"""
from collections import Counter
import asyncio
from copy import deepcopy
import json
import zlib
from types import SimpleNamespace
from weakref import WeakSet

from fastapi import FastAPI
import httpx
import pytest

from api.valuation_results import router
from data_sources import valuation_results as source
from data_sources.research_reports import file_digest, publish
from tools import valuation_results as tool


def save(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body, ensure_ascii=False, allow_nan=False))


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv('ALPHALAKE_WORKSPACE', str(tmp_path))
    source._load.cache_clear()
    return tmp_path


def register(root, identifier, files, tickers=None):
    folder = root / 'research' / identifier
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'report.md').write_text('# 合成研究\n')
    entries = [('report', folder / 'report.md'), *files]
    return publish(folder, dict(contract='alphalake-research-v1', id=identifier, title='合成研究批次', summary='合成条件',
        kind='research_note', status='partial', tickers=tickers or [], research_date='2026-10-21',
        files=[dict(id=key, label=key, path=path.relative_to(root).as_posix()) for key, path in entries]))


def fixture_batch(root):
    period, cutoff = '2026-06-30', '2026-10-20T00:00:00Z'
    states = ['ready'] * 4 + ['blocked_required_inputs', 'outside_product_scope', 'requires_scope_review']
    protocol = dict(contract='initial-coverage-protocol-v2', sqlite_sha256='a' * 64, reference_snapshot_id='ref-test',
        financial_report_period=period, information_as_of=cutoff, frozen_at=cutoff,
        runtime=dict(stages=dict(calculation='frozen-calc', review='frozen-review')), companies=[])
    for index, state in enumerate(states):
        ticker = f'60000{index + 1}.SH'
        request = dict(inputs=dict(ticker=ticker, adjustment_inputs=dict(has_r_and_d=index == 0), valuation_assumptions={}))
        diagnostic = dict(status=state)
        protocol['companies'].append(dict(ticker=ticker, name=f'合成公司{index + 1}', admission=state,
            financial_admission='ready' if state == 'ready' else 'blocked_required_inputs',
            missing_fields=[] if state == 'ready' else ['revenues'], reason=state,
            quote_date=period if index != 6 else None, stock_price_listing=10 if index != 6 else None,
            inputs_sha256=tool.digest_value(request['inputs']), diagnostic_sha256=tool.digest_value(diagnostic)))
    protocol_path = root / 'derived' / 'protocol.json'
    save(protocol_path, protocol)
    protocol_hash = file_digest(protocol_path)
    rows, risks = [], Counter()
    for index, frozen in enumerate(protocol['companies']):
        ticker, state = frozen['ticker'], frozen['admission']
        ready = state == 'ready'
        identifier = f'company-{index + 1}'
        model = dict(contract='initial-coverage-calculation-v2', ticker=ticker, admission=state,
            protocol_sha256=protocol_hash, financial_input_snapshot=protocol['sqlite_sha256'],
            runtime=protocol['runtime'], run_id='run-' + ticker,
            request=dict(inputs=dict(ticker=ticker, adjustment_inputs=dict(has_r_and_d=index == 0), valuation_assumptions={})),
            diagnostic=dict(status=state), api_verified=True)
        value = [0, -5, 30, 20][index] if ready else None
        if ready:
            model.update(response=dict(ticker=ticker, inputs=model['request']['inputs'], reference_snapshot=dict(id='ref-test'),
                final=dict(value_per_share=value), ltm_financials=dict(stock_price_reporting=10),
                cost_of_capital=dict(wacc=[0, .1, .08, .06][index])),
                review=dict(forecast=[dict(growth=None if index == 1 else .2, adjusted_operating_margin=2 if index == 0 else .2,
                    capital_funding=dict(sales_to_capital=None if index == 1 else 2))],
                    terminal=dict(growth=.02, wacc=.08, value_share=.6),
                    economic_checks=dict(capital_release=dict(gross_release_million_cny=10 if index == 0 else 0,
                        gross_nonresearch_release_million_cny=0))))
        model_path = root / 'research' / identifier / 'valuation.json'
        save(model_path, model)
        register(root, identifier, [('valuation', model_path)], [ticker])
        comparison = 'unreconciled_post_period_capital_change' if index == 2 else 'capital_date_proxy'
        difference = None if not ready or index == 2 else (value / 10 - 1) * 100
        rows.append(dict(**{key: frozen[key] for key in ('ticker','name','admission','financial_admission','missing_fields','reason')},
            reference_industry='Synthetic' if index < 6 else None, report_id=identifier, url='/research/' + identifier,
            mode='native_baseline_with_operating_context' if ready else None, condition_value_cny_per_share=value,
            close_cny=frozen['stock_price_listing'], close_date=frozen['quote_date'], descriptive_difference_pct=difference,
            price_comparison_status=comparison, price_comparison_reason='合成资本比较边界', financial_period=period,
            information_as_of=cutoff, research_frozen_at=cutoff, share_date=period if ready else None, run_id=model['run_id']))
        risks.update(tool.model_review_flags(model))
    summary = dict(contract='initial-coverage-all-v1', count=len(rows), source_universe=len(rows), results=rows,
        protocol_sha256=protocol_hash, sqlite_sha256=protocol['sqlite_sha256'], report_period=period,
        valuation_information_as_of=cutoff, research_frozen_at=cutoff, company_evidence_acquired_at=cutoff,
        admissions=dict(Counter(states)), risk_and_diagnostic_counts=dict(risks))
    folder = root / 'research' / 'all-test'
    save(folder / 'results.json', summary)
    (folder / 'results.csv').write_text('ticker,value\nsynthetic,0\n')
    register(root, 'all-test', [('results', folder / 'results.json'), ('csv', folder / 'results.csv'), ('protocol', protocol_path)])
    return summary


@pytest.fixture
def published(workspace):
    summary = fixture_batch(workspace)
    result = tool.build('all-test', 'first', activate=True)
    return summary, result


@pytest.fixture
def client(workspace):
    app = FastAPI()
    app.include_router(router, prefix='/api')
    async def get(path, **kwargs):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as session:
            return await session.get(path, **kwargs)
    return SimpleNamespace(get=lambda path, **kwargs: asyncio.run(get(path, **kwargs)))


def test_empty_catalog_is_read_only(workspace, client):
    assert client.get('/api/valuation-results/datasets').json()['datasets'] == []
    assert client.get('/api/valuation-results/missing').status_code == 404
    assert not (workspace / 'derived').exists()


def test_projection_keeps_zero_negative_missing_and_frozen_versions(workspace, published):
    summary, receipt = published
    body, _, _ = source.load_dataset('first')
    assert receipt['count'] == 7 and body['admission_counts'] == summary['admissions']
    assert [r['condition_value_cny_per_share'] for r in body['rows']] == [0, -5, 30, 20, None, None, None]
    assert body['rows'][0]['assumptions']['initial_wacc_rate'] == 0
    assert body['rows'][1]['assumptions']['first_year_funding_sales_to_capital'] is None
    assert body['rows'][2]['descriptive_difference_pct'] is None
    assert body['rows'][4]['close_cny'] == 10 and body['rows'][4]['comparison_display_status'] == 'not_calculated'
    assert body['dataset']['runtime_stages']['calculation'] == 'frozen-calc'
    assert body['review_flag_counts'] == summary['risk_and_diagnostic_counts']
    assert tool.build('all-test', 'first', activate=True)['sha256'] == receipt['sha256']


@pytest.mark.parametrize('total,component,flagged', [
    (0, 12, True), (10, 0, True), (10, 12, True), (10, None, True),
    (None, 12, True), (0, None, False), (None, None, False)])
def test_release_flag_includes_nonresearch_component_without_double_counting(total, component, flagged):
    model=dict(admission='ready',response=dict(final=dict(value_per_share=1)),
        request=dict(inputs=dict(adjustment_inputs=dict(has_r_and_d=False))),
        review=dict(forecast=[],economic_checks=dict(capital_release=dict(
            gross_release_million_cny=total,gross_nonresearch_release_million_cny=component))))
    assert tool.model_review_flags(model)==(['capital_release_requires_recoverability_basis'] if flagged else [])


def imported_projection(root):
    body = tool.project('all-test', 'imported')
    report = tool.read_report('all-test')
    entry = next(entry for entry in report.files if entry.id == 'results')
    body['dataset']['source_files'] = [dict(report_id=report.id, file_id=entry.id, sha256=entry.sha256)]
    return body


def test_import_current_snapshot_preserves_sources_versions_and_current_choice(workspace, published):
    body = imported_projection(workspace)
    path = workspace / 'derived' / 'snapshot.json'
    save(path, body)
    result = tool.import_snapshot(path)
    assert result['current'] == 'first'
    actual, _, _ = source.load_dataset('imported')
    assert actual == body
    assert tool.import_snapshot(path)['sha256'] == result['sha256']
    assert {item['id'] for item in source.datasets()['datasets']} == {'first', 'imported'}
    assert actual['rows'][0]['condition_value_cny_per_share'] == 0
    assert actual['dataset']['runtime_stages']['calculation'] == 'frozen-calc'


def test_large_import_releases_company_metadata_after_validation(workspace, published, monkeypatch):
    body = imported_projection(workspace)
    template = body['rows'][4]
    body['rows'] = []
    for index in range(1000):
        identifier = f'generated-{index}'
        row = deepcopy(template)
        row.update(ticker=f'{600000 + index}.SH', report_id=identifier, url='/research/' + identifier,
                   model_source=dict(path=None, sha256=None))
        body['rows'].append(row)
    body['universe_count'] = len(body['rows'])
    body['admission_counts'] = dict(Counter(row['admission'] for row in body['rows']))
    body['review_flag_counts'] = {}
    for field, key in [('share_dates', 'share_date'), ('quote_dates', 'close_date')]:
        body['dataset'][field] = dict(Counter(row[key] or 'unknown' for row in body['rows']))
    path = workspace / 'derived' / 'large-snapshot.json'
    save(path, body)
    real_read = tool.read_report
    live, seen = WeakSet(), set()
    peak = 0

    class Report:
        def __init__(self, identifier):
            self.id, self.tickers = identifier, []

    def read(identifier):
        nonlocal peak
        if not identifier.startswith('generated-'):
            return real_read(identifier)
        report = Report(identifier)
        seen.add(identifier)
        live.add(report)
        peak = max(peak, len(live))
        return report

    monkeypatch.setattr(tool, 'read_report', read)
    monkeypatch.setattr(tool, 'publish_projection', lambda verified, activate: verified['universe_count'])
    assert tool.import_snapshot(path) == 1000
    assert len(seen) == 1000
    assert peak <= 64, '一次性公司元数据不得随全市场证券数持续驻留'


@pytest.mark.parametrize('change', [
    lambda body: body['dataset']['source_files'][0].update(sha256='0' * 64),
    lambda body: body.update(universe_count=99),
    lambda body: body['rows'][1].update(ticker=body['rows'][0]['ticker']),
    lambda body: body['rows'][0].update(admission='not_calculated'),
    lambda body: body['rows'][0].update(comparison_display_status='unreconciled_post_period_capital_change'),
    lambda body: body['rows'][0].update(url='/research/wrong'),
    lambda body: body['rows'][0]['model_source'].update(sha256='0' * 64),
])
def test_import_rejects_changed_sources_denominators_and_invalid_comparisons(workspace, published, change):
    body = imported_projection(workspace)
    change(body)
    path = workspace / 'derived' / 'bad-snapshot.json'
    save(path, body)
    with pytest.raises(ValueError):
        tool.import_snapshot(path)
    assert source.registry()['current'] == 'first'
    assert 'imported' not in source.registry()['datasets']


def test_queries_use_only_published_projection_and_do_not_mutate_cache(published, client, monkeypatch):
    monkeypatch.setattr(tool, 'registered_json', lambda *args: pytest.fail('查询不得重新扫描模型'))
    result = client.get('/api/valuation-results/first?q=６００００１').json()
    assert [row['ticker'] for row in result['rows']] == ['600001.SH']
    assert client.get('/api/valuation-results/first?q=合成公司2').json()['filtered_count'] == 1
    a = source.query_results('first', source.ResultQuery(q='600001'))
    a['rows'][0]['assumptions']['initial_wacc_rate'] = 123
    assert source.query_results('first', source.ResultQuery(q='600001'))['rows'][0]['assumptions']['initial_wacc_rate'] == 0
    assert client.get('/api/valuation-results/datasets').json()['current'] == 'first'


def test_cross_filters_numeric_units_unknown_counts_and_stable_paging(published, client):
    prefix = '/api/valuation-results/first'
    page = client.get(prefix + '?sort=value&direction=desc&limit=2').json()
    assert [r['condition_value_cny_per_share'] for r in page['rows']] == [30,20]
    tail = client.get(prefix + '?sort=value&direction=desc&limit=2&offset=999').json()
    assert tail['offset'] == 6 and tail['rows'][0]['condition_value_cny_per_share'] is None
    all_rows = [r['ticker'] for offset in range(0,7,2) for r in client.get(prefix + f'?limit=2&offset={offset}').json()['rows']]
    assert len(all_rows) == len(set(all_rows)) == 7
    result = client.get(prefix + '?wacc_max_rate=0&admission=ready').json()
    assert [r['ticker'] for r in result['rows']] == ['600001.SH']
    result = client.get(prefix + '?wacc_max_rate=0.1').json()
    assert result['filtered_count'] == 4 and result['range_unknown_counts']['wacc'] == 3
    result = client.get(prefix + '?difference_min_pct=20&wacc_max_rate=0.1').json()
    assert [r['ticker'] for r in result['rows']] == ['600004.SH']
    result = client.get(prefix + '?admission=ready&admission=blocked_required_inputs&flag=nonpositive_equity_condition').json()
    assert result['filtered_count'] == 2 and result['universe_count'] == 7
    assert result['facets']['admission']['outside_product_scope'] == 0
    result = client.get(prefix + '?q=不匹配').json()
    assert result['filtered_count'] == 0 and result['offset'] == 0


@pytest.mark.parametrize('query', ['unknown=1','sort=arbitrary','direction=random','admission=bad','flag=bad',
    'industry=not-known','limit=101','offset=-1','wacc_min_rate=NaN','wacc_max_rate=Infinity',
    'growth_min_rate=0.3&growth_max_rate=0.1'])
def test_invalid_query_is_rejected(published, client, query):
    assert client.get('/api/valuation-results/first?' + query).status_code == 422


def test_etag_scoped_to_query_and_tampering_invalidates_cache(workspace, published, client):
    url = '/api/valuation-results/first'
    response = client.get(url)
    etag = response.headers['etag']
    assert client.get(url,headers={'If-None-Match':etag}).status_code == 304
    assert client.get(url+'?q=600001',headers={'If-None-Match':etag}).status_code == 200
    with source.connect(write=True) as db:
        data = json.loads(db.execute("SELECT payload FROM screen_row WHERE ordinal=0").fetchone()[0])
        data['condition_value_cny_per_share'] += 1
        db.execute("UPDATE screen_row SET payload=? WHERE ordinal=0", (source.encoded(data),))
    assert client.get(url).status_code == 503
    with pytest.raises(ValueError,match='摘要字节发生变化'):
        tool.build('all-test','first',activate=True)


def test_bad_sources_and_failed_publication_preserve_previous_pointer(workspace, published, monkeypatch):
    before = source.registry()
    original = tool.save_selection
    def fail_pointer(db, body):
        original(db, body)
        raise OSError('synthetic pointer failure')
    monkeypatch.setattr(tool,'save_selection',fail_pointer)
    with pytest.raises(OSError): tool.build('all-test','next',activate=True)
    assert source.registry() == before
    monkeypatch.setattr(tool,'save_selection',original)
    tool.build('all-test','next',activate=True)
    tool.activate('first')
    assert source.registry()['current'] == 'first'
    corrupt('company-1', 'valuation')
    with pytest.raises(ValueError): tool.build('all-test','corrupt',activate=True)
    assert source.registry()['current'] == 'first'


def corrupt(report, identifier):
    with source.connect(write=True) as db:
        changed = db.execute("UPDATE research_document SET body=? WHERE sha256=("
                             "SELECT sha256 FROM research_file WHERE report_id=? AND id=?)", (zlib.compress(b"{}"), report, identifier))
        assert changed.rowcount == 1


def test_resigned_numeric_mismatch_still_rejected(workspace, published):
    path = workspace/'research/all-test/results.json'
    value = json.loads(path.read_text());value['results'][0]['condition_value_cny_per_share'] = 1
    save(path,value)
    report = tool.read_report('all-test')
    with source.connect(write=True) as db:
        sha = file_digest(path)
        next(f for f in report.files if f.id == 'results').sha256 = sha
        db.execute("UPDATE research_report SET manifest_sha256=? WHERE id='all-test'", (tool.manifest_digest(report),))
        db.execute("INSERT INTO research_document VALUES(?,?)", (sha, zlib.compress(path.read_bytes())))
        db.execute("UPDATE research_file SET sha256=?,document_sha256=?,size_bytes=? WHERE id='results' AND report_id='all-test'",
                   (sha, sha, path.stat().st_size))
    with pytest.raises(ValueError,match='数值或报价不一致'): tool.build('all-test','bad',activate=True)
    assert source.registry()['current'] == 'first'


def test_alias_paths_and_invalid_ids_rejected(workspace, published, client):
    path = workspace/'alphalake.sqlite'
    alias = path.with_name('source.json');path.rename(alias);path.symlink_to(alias)
    assert client.get('/api/valuation-results/first').status_code == 503
    with pytest.raises(ValueError): tool.project('all-test','../outside')


def test_story_refresh_distinguishes_input_revision_from_price_or_reference():
    from tools.story_screen import freshness
    facts = dict(revenues=100, shares_outstanding=5)
    current = dict(ttm=facts, period='2026-09-30', admission='ready')
    def state(period='2026-09-30', notice='', changes=()):
        return freshness(period, facts, current, notice, '2026-10-30', changes)[0]
    assert state() == 'ready'
    assert state(notice='2026-10-30') == state(changes={'model_reference':'参考变化'}) == 'review'
    assert state('2026-06-30') == 'outdated'
    current['ttm'] = dict(facts, revenues=101)
    assert state() == 'outdated'
    assert list(freshness(current['period'], facts, current, '2026-10-30', '2026-10-30',
                     {'risk_free':'参考变化'})[1]) == ['revised_inputs', 'guidance', 'risk_free']
    current['ttm'] = {}
    assert state() == 'review'


def test_new_diagnostic_cannot_fall_back_to_prior_value_or_native(monkeypatch):
    from datetime import datetime, timezone
    from tools import story_screen as story
    dt = datetime(2026, 11, 1, tzinfo=timezone.utc)
    def version(name, period):
        return SimpleNamespace(id=name, financial_period=period, published_at=dt, information_as_of=dt,
            report_file='report', run_ids=['run'], share_date=period, research_date=dt.date(),
            summary='研究', limitations=[], previous_id=None), {'role':'diagnostic'}
    new = version('new', dt.date())
    old = version('old', dt.date().replace(month=6))
    monkeypatch.setattr(story, 'verified_file', lambda *args: None)
    def model(report, spec, seed):
        assert report.id == 'new'
        return dict(role='diagnostic', value=100, run_id='run', industry='test', source={},
                    flags=[], files={}, scenarios={}, stages={}, reference={'id':'test'}, facts={})
    monkeypatch.setattr(story, 'model', model)
    current = dict(name='test', admission='ready', missing_fields=[], value=200, market={}, period='2026-11-01')
    row, triggers = story.build_row(dict(ticker='600001.SH'), [old,new], current, '', {})
    assert row['admission'] == 'diagnostic' and not triggers
    assert row['condition_value_cny_per_share'] is row['descriptive_difference_pct'] is None
    assert row['research']['native_value'] == 200 and row['research']['archived_value'] == 100
    assert row['research']['history'][0]['id'] == 'old'
    with pytest.raises(ValueError, match='同时间研究冲突'):
        story.build_row(dict(ticker='600001.SH'), [new,new], current, '', {})


def test_story_state_filters_are_isolated_from_frozen_batches(published, client):
    body = deepcopy(source.load_dataset('first')[0])
    body['dataset'].update(id='stories-test',progress={'native':{'ready':1}})
    body['rows'][0]['admission'] = 'review'
    tool.publish_projection(body)
    assert client.get('/api/valuation-results/first?admission=review').status_code == 422
    result = client.get('/api/valuation-results/stories-test?admission=review').json()
    assert result['filtered_count'] == 1 and result['labels']['admission']['review'] == '待复核'


def test_screen_story_requires_explicit_evidence_and_registered_hashes(workspace):
    from tools.story_screen import candidates, rank
    save(workspace/'derived/coverage-universe/story-bindings.json', {})
    ticker = '600001.SH'
    seed = {ticker:dict(report_id='base', financial_period='2026-06-30', admission='ready')}
    def register_story(name, period, previous=None):
        folder = workspace/'research'/name
        folder.mkdir(parents=True)
        (folder/'report.md').write_text('# 经营证据')
        files = [dict(id='report', label='正文', path=f'research/{name}/report.md')]
        if previous:
            spec = dict(contract='screen-story-v1', ticker=ticker, run_id='current', period=period,
                        role='story', thesis='渠道扩展需要资本', counterevidence='存货积压')
            for key in ('story','request','result','review','receipt','screen-story'):
                path = folder/(key+'.json')
                save(path, spec if key=='screen-story' else {'key':key})
                spec[key] = key
                spec[key+'_sha256'] = file_digest(path)
                files.append(dict(id=key, label=key, path=path.relative_to(workspace).as_posix()))
        return publish(folder, dict(contract='alphalake-research-v1', id=name, title=name, summary=name,
            status='complete', kind='initial_coverage', financial_period=period, share_date=period,
            information_as_of='2026-11-01T00:00:00Z', research_date='2026-11-02', previous_id=previous,
            tickers=[ticker], run_ids=['current'], files=files))
    register_story('base','2026-06-30')
    register_story('update','2026-09-30','base')
    assert max(candidates(seed)[ticker], key=rank)[0].id == 'update'
    corrupt('update','screen-story')
    with pytest.raises(ValueError,match='哈希与登记不一致'):
        candidates(seed)


def test_pending_research_binds_filing_without_borrowing_a_value(workspace):
    from tools.story_screen import candidates, build_row

    ticker = '600001.SH'
    period = '2026-09-30'
    save(workspace/'derived/coverage-universe/story-bindings.json', {})

    def note(name, status, kind, **items):
        folder = workspace/'research'/name
        folder.mkdir(parents=True)
        (folder/'report.md').write_text('# 经营证据')
        files = [dict(id='report', label='正文', path=f'research/{name}/report.md')]
        for key, item in items.items():
            save(folder/(key+'.json'), item)
            files.append(dict(id=key, label=key, path=f'research/{name}/{key}.json'))
        publish(folder, dict(contract='alphalake-research-v1', id=name, title=name, summary=name,
            status=status, kind=kind, financial_period=period, share_date=period,
            information_as_of='2026-11-01T00:00:00Z', research_date='2026-11-02',
            tickers=[ticker], files=files))

    note('base', 'complete', 'initial_coverage')
    note('filing', 'complete', 'research_note',
         evidence=dict(ticker=ticker, documents={k:dict(pages=[1]) for k in ('FY','H1','Q3')}))
    manifest = tool.manifest_digest(tool.read_report('filing'))
    note('pending', 'partial', 'research_note', **{'screen-pending': dict(
        contract='screen-pending-v1', role='pending', ticker=ticker, period=period,
        thesis='未算', counterevidence='研发不足', filing_id='filing', filing_sha256=manifest)})
    seed = {ticker:dict(ticker=ticker, report_id='base', financial_period=period, admission='ready', reference_industry='test')}
    current = dict(name='test', admission='ready', missing_fields=[], value=200, market={}, period=period)
    row, _ = build_row(seed[ticker], candidates(seed)[ticker], current, '', {})
    assert row['admission'] == 'not_calculated' and row['research']['filing_id'] == 'filing'
    assert row['condition_value_cny_per_share'] is row['run_id'] is None
    with source.connect(write=True) as db:
        db.execute("UPDATE research_report SET manifest_sha256='changed' WHERE id='filing'")
    with pytest.raises(ValueError, match='研究登记或哈希无效'):
        candidates(seed)


def test_story_replacement_checks_evidence_on_both_switch_paths(workspace, monkeypatch):
    from tools import story_revision as rev
    from data_sources.operating_events import frozen_basis

    ticker, period, cutoff = '300866.SZ', '2026-09-30', '2026-12-01T00:00:00Z'
    point = dict(revenue_growth=.1, current=dict(revenue=22), prior=dict(revenue=20), change=dict(revenue=2))
    facts = dict(ticker=ticker, latest=period, information_as_of=cutoff, operating_calendar=dict(events=[]),
                 quarter=point, two_quarters=point, ytd=point, ttm_revenue=1000000)
    bundle = dict(documents={}, operating=facts)
    monkeypatch.setattr(rev, 'packet', lambda *args: bundle)
    monkeypatch.setattr(rev, 'validate_path', lambda *args: None)
    monkeypatch.setattr(rev, 'review_report', lambda *args: None)

    def model(rate, value):
        return dict(ticker=ticker, reference_snapshot={'id':'ref'}, ltm_financials=dict(shares_outstanding=2),
                    inputs=dict(valuation_assumptions=dict(annual_forecast=[dict(growth=rate)]),
                                prepared_ttm=dict(period_end=period, information_as_of=cutoff, money_unit='million_reporting_currency', financials=dict(revenues=1))),
                    final=dict(value_per_share=value),
                    dcf=dict(pv_cash_flows_sum=10, pv_terminal_value=2*value-10,
                             terminal_roic=.09, terminal_growth=.01, terminal_wacc=.09, terminal_fcff=1))

    def projection(name, result, receipt=None):
        directory = workspace/'research'/name
        directory.mkdir(parents=True)
        (directory/'report.md').write_text('合成')
        docs = dict(request={}, result=result, review={'unit':'million_CNY'})
        if name == 'original':
            docs['decision'] = dict(packet_sha256=rev.frozen_basis(bundle, create=True)[1])
        if receipt:
            docs['story-revision'] = receipt
        files = [dict(id='report', label='报告', path=f'research/{name}/report.md')]
        for key, doc in docs.items():
            path = directory/(key+'.json')
            save(path, doc)
            files.append(dict(id=key, label=key, path=path.relative_to(workspace).as_posix()))
        publish(directory, dict(contract='alphalake-research-v1', id=name, title=name, summary=name,
                kind='initial_coverage', status='complete', information_as_of=cutoff, financial_period=period,
                tickers=[ticker], previous_id=None if name == 'original' else 'original', files=files))
        row = dict(ticker=ticker, name='合成', financial_period=period, report_id=name, mode='story',
                   condition_value_cny_per_share=result['final']['value_per_share'],
                   research=dict(files={k:k for k in ('request','result','review')}, filing_id='filing'),
                   model_source=dict(sha256=file_digest(directory/'result.json')))
        return dict(contract=source.CONTRACT, dataset=dict(id=name, build_version='story-screen-v1', built_at=cutoff),
                    universe_count=1, rows=[row], admission_counts={'ready':1}, review_flag_counts={})

    a, b = model(.1, 12), model(.08, 10)
    old, proposal = projection('original', a), projection('alternative', b)
    tool.publish_projection(old, True)
    tool.publish_projection(proposal)
    facts['release_id'] = 'other-source-release'
    before = source.registry()
    with pytest.raises(ValueError, match='缺少同版事实'):
        tool.activate('alternative')
    frozen_basis(bundle, create=True)
    with pytest.raises(ValueError, match='story-revision'):
        tool.activate('alternative')
    with pytest.raises(ValueError, match='story-revision'):
        tool.publish_projection(proposal, True)
    assert source.registry() == before
    changed = deepcopy(old)
    changed['dataset']['id'] = 'changed'
    row = changed['rows'][0]
    row['condition_value_cny_per_share'] = 99
    with pytest.raises(ValueError, match='相同研究'):
        tool.publish_projection(changed, True)
    renewal = dict(original=dict(value_per_share=12), updated=dict(value_per_share=13))
    row.update(renewal=renewal, run_id=tool.digest_value([ticker, renewal]))
    with pytest.raises(ValueError, match='融资复核'):
        tool.publish_projection(changed, True)
    row['condition_value_cny_per_share'] = 13
    tool.publish_projection(changed, True)
    tool.activate('original', rollback_from='changed')

    def sha(body):
        return body['rows'][0]['model_source']['sha256']
    result, _ = rev.revision('original', (a,sha(old)), (b,sha(proposal)), 'filing')
    assert result['groups'] == ['growth'] and result['delta_per_share']['terminal'] == -2
    assert result['inputs_changed'][0]['path'].endswith('/0/growth')
    receipt = dict(binding=result['binding'], grounds={})
    with pytest.raises(ValueError, match='逐组解释'):
        tool.publish_projection(projection('incomplete', b, receipt), True)
    receipt['grounds']['growth'] = dict(reason='correction', explanation='改用两季合计同比', source='old-report')
    with pytest.raises(ValueError, match='有效的经营事实'):
        tool.publish_projection(projection('unverified', b, receipt), True)
    receipt['grounds']['growth']['source'] = 'two_quarters.revenue_growth'
    receipt['grounds']['growth']['reason'] = 'new_evidence'
    with pytest.raises(ValueError, match='不可重复'):
        tool.publish_projection(projection('duplicate', b, receipt), True)
    receipt['grounds']['growth']['reason'] = 'correction'
    approved = projection('approved', b, receipt)
    tool.publish_projection(approved)
    facts['release_id'] = 'changed'
    frozen_basis(bundle, create=True)
    with pytest.raises(ValueError, match='重新复核'):
        tool.activate('approved')
    facts['release_id'] = 'other-source-release'
    tool.activate('approved')
    assert source.registry()['current'] == 'approved'
    with pytest.raises(ValueError, match='上一次'):
        tool.activate('alternative', rollback_from='approved')
    tool.activate('original', rollback_from='approved')
    assert source.registry()['current'] == 'original'
    with pytest.raises(ValueError, match='相同条件'):
        rev.compare(a, model(.1, 13))
