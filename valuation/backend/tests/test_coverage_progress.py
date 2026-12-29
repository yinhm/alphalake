import json

import pytest

from data_sources.research_reports import manifest_digest, file_digest, publish
from tools import coverage_progress as cp


def write(path, data):
    path.write_text(json.dumps(data))
    return file_digest(path)


@pytest.fixture
def batch(tmp_path, monkeypatch):
    monkeypatch.setenv('ALPHALAKE_WORKSPACE', str(tmp_path))
    root = tmp_path / 'derived' / 'trial'
    root.mkdir(parents=True)
    names = ['SHSE:600001', 'SZSE:000002']
    companies = [dict(ticker=t) for t in names]
    digest = write(tmp_path / 'names.json', companies)
    write(root / 'scope.json', dict(batch='trial', at='2026-01-01T00:00:00Z', companies=companies,
                                    scope_source='names.json', scope_sha256=digest))
    write(root / 'progress.json', dict.fromkeys(names, '未交付'))
    return root


def test_replenish_and_check_denominator(batch):
    folder = batch / '600001'
    folder.mkdir()
    (folder / 'draft.md').write_text('经营稿')
    from data_sources.operating_events import frozen_basis
    decision = dict(role='story', basis='依据', summary='判断')
    write(folder / 'decision.json', decision)
    assert '冻结事实' in cp.inspect('trial')['errors']['SHSE:600001']
    for ticker in ['SZSE:000002', 'SHSE:600001']:
        _, decision['packet_sha256'] = frozen_basis({'operating': {'ticker': ticker}}, create=True)
        write(folder / 'decision.json', decision)
        if ticker == 'SZSE:000002':
            assert '证券不符' in cp.inspect('trial')['errors']['SHSE:600001']
    result = cp.inspect('trial')
    assert not result['complete'] and result['next_actions'] == ['计算', '研究']
    write(folder / 'replay.json', dict(ticker='SHSE:600001', run='r', local_and_web=True, rows={'main': {}}))
    assert cp.inspect('trial')['next_actions'] == ['作者复核', '研究']
    (folder / 'model-review.md').write_text('复核')
    assert cp.inspect('trial')['next_actions'] == ['审稿登记', '研究']
    write(batch / 'progress.json', {'SHSE:600001': '未交付'})
    with pytest.raises(ValueError, match='分母'):
        cp.inspect('trial')


def test_batch_requires_matching_report_screen_and_receipts(batch, monkeypatch):
    ticker, other = 'SHSE:600001', 'SZSE:000002'
    folder = batch / '600001'
    folder.mkdir()
    decision = dict(role='pending', basis='缺历史研发', summary='列示缺口')
    write(folder / 'decision.json', decision)
    (folder / 'draft.md').write_text('经营研究')

    def register(name, kind, tickers, contents):
        dest = batch.parents[1] / 'research' / name
        dest.mkdir(parents=True)
        files = []
        for path, text in dict(contents, **{'report.md': '正文'}).items():
            (dest / path).write_text(text)
            files.append(dict(id=path.split('.')[0], path=f'research/{name}/{path}', label=path))
        publish(dest, dict(contract='alphalake-research-v1', id=name, title=name, summary=name,
                           kind=kind, tickers=tickers, files=files, published_at='2026-01-02T00:00:00Z'))
        return dict(report=name, manifest=manifest_digest(cp.read_report(dest.name)))

    claim = dict(metric='收入', period='2027-03-31', source='季报', test='出货增量', consequence='修订')
    company = register('one', 'initial_coverage', [ticker],
                       {'draft.md': '经营研究', 'decision.json': json.dumps(decision),
                        'watch.json': json.dumps([claim, dict(claim, metric='存货')])})
    write(batch / 'progress.json', {ticker: dict(company, role='pending', api=4),
                                    other: dict(role='outside', reason='金融企业')})
    assert cp.inspect('trial')['next_actions'] == ['页面验收']
    write(folder / 'browser.json', dict(t=ticker, report='one', widths=[390, 1440], images=0))
    state = cp.inspect('trial')
    assert state['next_actions'] == ['汇总及验收'] and not state['complete']
    header = '证券,名称,指标,观察期,来源,验证条件,处理,本次链接\n'
    line = f'{ticker},甲,收入,2027-03-31,季报,出货增量,修订,/research/one\n'
    for i, (content, error) in enumerate([
            ('', '空清单'), (line, '遗漏'), (line + line, '重复'),
            (line.replace('/one', '/old'), '未关联'), (line.replace(ticker, other), '未关联'),
            (line.replace('出货增量', '应收增量'), '原始研究不符')]):
        bad = register(f'bad-{i}', 'narrative_batch', [ticker, other], {'watch.csv': header + content})
        with pytest.raises(ValueError, match=error):
            cp.watch_rows(cp.read_report(bad['report']), {ticker: 'one'})
    summary = register('summary', 'narrative_batch', [ticker, other],
                       {'matrix.csv': f'证券,本次链接\n{ticker},/research/one\n{other},\n',
                        'watch.csv': header + line + line.replace('收入', '存货')})
    write(batch / 'delivery.json', dict(summary, scope_sha256=state['scope_sha256'],
          progress_sha256=state['progress_sha256'], dataset='screen', dataset_sha256='hash', web_verified=True))
    rows = [dict(ticker=ticker, report_id='old', mode='pending'),
            dict(ticker=other, admission='outside_product_scope')]
    monkeypatch.setattr(cp, 'load_dataset', lambda _: ({'rows': rows}, None, 'hash'))
    with pytest.raises(ValueError, match='选股引用'):
        cp.inspect('trial')
    rows[0]['report_id'] = 'one'
    assert cp.inspect('trial')['complete']
    (folder / 'draft.md').write_text('登记后篡改')
    state = cp.inspect('trial')
    assert ticker in state['errors'] and not state['complete']
