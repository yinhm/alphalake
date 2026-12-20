"""只读检查本地数据、消费快照与研究版本，不触发采集、发布或重估。"""
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess

from data_sources import macro_pages, valuation_results
from data_sources.paths import workspace_path
from data_sources.stock.pages import snapshot
from data_sources.stock.metrics import quarter
from tools.valuation_results import digest_value
from tools.publish_native_valuation import digest, freshness_report, validate_check, runtime_identity

BINARY = Path(__file__).resolve().parents[3]/'alphalake'


def query(command, *args):
    result = subprocess.run([BINARY, command, workspace_path('alphalake.duckdb'), *args],
                            capture_output=True, check=True, timeout=120)
    return json.loads(result.stdout)


def read(*parts):
    return json.loads(workspace_path('derived', *parts).read_bytes())


def financial_package(period):
    cache = workspace_path('tdx-cache')
    name = 'gpcw'+period.replace('-', '')+'.zip'
    matches = [line.split(',') for line in (cache/'gpcw.txt').read_text().splitlines()
               if line.startswith(name+',')]
    if len(matches) != 1:
        raise ValueError('本地清单缺包或重名')
    _, expected, size = matches[0]
    with (cache/name).open('rb') as f:
        if (cache/name).stat().st_size != int(size) or hashlib.file_digest(f,'md5').hexdigest() != expected.lower():
            raise ValueError('本地源包与清单不符')
    return dict(package=name, md5=expected, upstream_checked=False)


def native():
    db = workspace_path('valuation.sqlite')
    delivery = read('system-delivery','valuation.sqlite.delivery.json')
    if delivery['contract'] != 'alphalake-native-delivery-v2' or delivery['published_sha256'] != digest(db):
        raise ValueError('原生快照与发布收据不一致')
    with sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True) as conn:
        meta = dict(conn.execute("SELECT key,value FROM metadata WHERE key IN ('report_period','information_as_of','reference_snapshot_id')"))
        scope = {r[0] for r in conn.execute('SELECT ticker FROM companies')}
        count = conn.execute('SELECT count(*) FROM financials_ttm').fetchone()[0]
    validate_check(delivery['check'], sorted(scope))
    admission = Counter(r['admission'] for r in delivery['check']['results'])
    if admission != delivery['check']['admission']:
        raise ValueError('原生准入统计不符')
    info = dict(**meta, companies=len(scope), ttm_rows=count, admission=admission,
                sqlite_sha256=delivery['published_sha256'], calculation=delivery['runtime_identity']['stages']['calculation'])
    if runtime_identity(workspace_path())['stages']['calculation'] != info['calculation']:
        raise ValueError('计算代码与发布验收版本不同')
    return info, scope


def stock(scope, period):
    with snapshot() as (db, release):
        rows = list(db.execute('SELECT ticker,financial_status,latest_report_period FROM stock_company'))
        api = read('stock','api-validation.json')
        statuses = Counter(r[1] for r in rows)
        if (release['release_id'] != api['release_id'] or api['scope_count'] != len(rows)
                or api['statuses'] != statuses or release['upper_report_period'] != period
                or {r[0] for r in rows} != scope):
            raise ValueError('个股投影与验收收据、证券范围或期间不符')
        return dict(release=release['release_id'], companies=len(rows), statuses=statuses,
                    periods=Counter(r[2] or 'missing' for r in rows))


def macro():
    current = macro_pages.Snapshot.model_validate(query('export-macro'))
    page = macro_pages.read_page(macro_pages.catalog()['current_id'])
    def series(s):
        return {v.series_code:v for v in s.series}
    before, after = series(page.snapshot), series(current)
    changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    return dict(page=page.id, changed_series=changed, series=len(after),
                latest={k:max(v.points[-1].period_end.isoformat() for v in after.values() if v.dataset==k)
                        for k in sorted({s.dataset for s in after.values()})})


def notice_signatures(rows):
    groups = defaultdict(list)
    for row in rows:
        # 公告同日也可能修订；运行 ID、抓取时间变化不属于内容变化。
        keys = ('event_key', 'content_hash', 'announcement_date', 'normalization_version',
                'period_basis', 'semantic_status', 'lifecycle', 'identity_status',
                'verification', 'source_filing_id', 'filing_id', 'linked_disclosure')
        groups[row['ticker']].append(json.dumps([row.get(k) for k in keys]))
    return {k: sorted(v) for k, v in groups.items()}


def guidance(period):
    data = query('earnings-guidance','--workspace',workspace_path(),'--period',period,
                 '--scope-file',workspace_path('derived','earnings-guidance','scope.json'))
    rows = data['observations']
    if data['period'] != period or data['is_reported_actual'] or len(data['companies']) != data['scope_companies']:
        raise ValueError('业绩预告期间或范围不一致')
    notices = {}
    for row in rows:
        if row.get('announcement_date'):
            t = row['ticker']
            notices[t] = max(notices.get(t,''),row['announcement_date'])
    return dict(notices=notices, signatures=notice_signatures(rows), period=period, scope=data['scope_companies'], observations=len(rows),
                companies=len({r['ticker'] for r in rows}), verification=Counter(r['verification'] for r in rows),
                latest=max((r['announcement_date'] for r in rows if r.get('announcement_date')),default=None),
                stale=sum(bool(r.get('source_stale')) for r in rows))


def next_guidance(period):
    summary = guidance(quarter(date.fromisoformat(period), -1).isoformat())
    summary.pop('notices')
    summary['signature'] = digest_value(summary.pop('signatures'))
    return summary


def changed_guidance(meta, signatures, scope):
    if signatures is None:
        return None
    root = workspace_path('derived', 'daily-maintenance').resolve()
    pointer = root / 'current.json'
    if not pointer.exists():
        return None
    run = workspace_path(json.loads(pointer.read_bytes())['run']).resolve()
    if not run.is_relative_to(root):
        raise ValueError('维护收据越界')
    path = run / 'guidance-verified.json'
    if not path.is_file():
        return None
    previous = json.loads(path.read_bytes())
    if (json.loads((run/'completion.json').read_bytes())['finished_at'] != meta['progress'].get('maintenance')
            or previous['period'] != meta['report_period'] or previous['period'] != meta['progress'].get('guidance')
            or previous['contract_version'] != 'earnings-guidance-context-v1' or previous['is_reported_actual']):
        return None
    saved = notice_signatures(previous['observations'])
    return sorted(t for t in scope if saved.get(t) != signatures.get(t))


def screen(info, notices, signatures, upcoming):
    data, _, _ = valuation_results.load_dataset(valuation_results.registry()['current'])
    meta = data['dataset']
    universe = read('coverage-universe','current.json')
    scope = workspace_path(universe['scope_file'])
    rows = data['rows']
    if (meta.get('build_version') != 'story-screen-v1' or meta['sqlite_sha256'] != info['sqlite_sha256']
            or meta['runtime_stages']['calculation'] != info['calculation']
            or digest(scope) != universe['scope_sha256'] or meta['progress']['scope_hash'] != universe['scope_sha256']
            or len(rows) != universe['formal_count']
            or {r['ticker'] for r in rows} != {r['ticker'] for r in json.loads(scope.read_bytes())}):
        raise ValueError('选股范围、运行版本或财务快照待重新核验')
    if Counter(r['admission'] for r in rows) != data['admission_counts']:
        raise ValueError('选股分类统计不符')
    if 'guidance_hashes' in meta:
        hashes = {info['report_period']: digest_value(signatures), upcoming['period']: upcoming['signature']}
        changed = [p for p, value in hashes.items() if meta['guidance_hashes'].get(p) != value]
        if Counter(r['grade'] for r in rows) != meta['grades'] or any(
                (r['grade'] in ('A','B')) != (r['descriptive_difference_pct'] is not None) for r in rows):
            raise ValueError('选股等级或价差不符')
    else:
        changed = changed_guidance(meta, signatures, {r['ticker'] for r in rows})
    return dict(id=meta['id'], count=len(rows), admission=data['admission_counts'],
                changed_guidance=changed, grades=meta.get('grades'),
                comparable=sum(r['descriptive_difference_pct'] is not None for r in rows),
                changed_notices=[r['ticker'] for r in rows if notices.get(r['ticker']) != r['research']['notice']] if notices is not None else None,
                review_reasons=Counter(reason for r in rows for reason in r['research']['reasons']))


def inspect():
    report = dict(contract='alphalake-health-v1', checked_at=datetime.now(timezone.utc).isoformat(),
                  errors={}, warnings=[], upstream_checked=False)
    def run(domain, check):
        try:
            report[domain] = check()
        except (OSError, ValueError, TypeError, KeyError, IndexError, sqlite3.Error, subprocess.SubprocessError) as exc:
            report['errors'][domain] = str(exc)
    run('database', lambda: query('status','--json'))
    if not report.get('database',{}).get('schema_supported'):
        report['errors'].setdefault('database','主库版本不受支持')
    run('macro',macro)
    if report.get('macro',{}).get('changed_series'):
        report['warnings'].append('宏观阅读与当前主库存在差异')
    latest = report.get('database',{}).get('latest_financial',{})
    if latest.get('period'):
        run('tdx',lambda:financial_package(latest['period']))
    else:
        report['errors']['tdx'] = '无已解析沪深财报期间'
    run('native',native)
    if 'native' in report:
        info,scope = report['native']
        report['native'] = info
        period = info['report_period']
        if latest.get('period') and latest['period'] != period:
            report['warnings'].append('主库最新来源期间与网页基期不同')
        if latest.get('source_instruments') != latest.get('projected_instruments'):
            report['warnings'].append('最新期部分来源证券没有标准宽行')
        run('stock',lambda:stock(scope,period))
        if 'stock' in report:
            missing = len(scope) - report['stock']['periods'].get(period, 0)
            if missing:
                report['warnings'].append(f'个股页有 {missing} 家未覆盖网页基期 {period}')
        run('guidance',lambda:guidance(period))
        run('next_guidance', lambda: next_guidance(period))
        upcoming = report.get('next_guidance', {})
        if upcoming.get('observations') == 0:
            report['warnings'].append(f"{upcoming['period']} 预告在本地无观测，需核对采集窗口")
        elif upcoming.get('stale'):
            report['warnings'].append('下一报告期预告含过期来源')
        notices = report.get('guidance',{}).pop('notices', None)
        signatures = report.get('guidance', {}).pop('signatures', None)
        run('screen',lambda:screen(info, notices, signatures, upcoming))
        if 'screen' in report:
            changed = report['screen'].get('changed_guidance')
            if changed is None:
                report['warnings'].append('选股预告来源未能与同版维护收据核对')
            elif changed:
                report['warnings'].append('选股预告内容或公告关联有变化')
        if report.get('screen',{}).get('changed_notices'):
            report['warnings'].append('选股索引与主库预告日期不符')
        run('freshness',lambda:freshness_report(workspace_path('valuation.sqlite'),info['information_as_of']))
        if 'freshness' in report:
            fresh = report.pop('freshness')
            report['quotes'] = Counter(q['trade_date'] or 'missing' for q in fresh['quotes'])
            report['references'] = {r['dataset']:dict(id=r['release_id'],dates=r['observation_dates'])
                for group in ('releases','wacc_releases') for r in fresh['references'][group]}
            if report['quotes']['missing']:
                report['warnings'].append('部分证券无报价')
            if report.get('database',{}).get('latest_tdx_quote','') > max((q['trade_date'] or '' for q in fresh['quotes']), default=''):
                report['warnings'].append('主库有比网页更新的行情，需核对收盘时点及范围')
    if report.get('guidance',{}).get('stale'):
        report['warnings'].append('业绩预告含过期来源')
    report['status'] = 'failed' if report['errors'] else 'attention' if report['warnings'] else 'checked'
    return report


if __name__ == '__main__':
    result = inspect()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(int(bool(result['errors'])))
