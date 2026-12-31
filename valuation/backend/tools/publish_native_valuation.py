"""更新标准财务并验收、原子发布原生网页SQLite；所有运行记录写入workspace。"""
import argparse
from contextlib import ExitStack
from datetime import date, datetime, timedelta, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import sqlite3
import sys
import tarfile
import tempfile
import time
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from tools.export_alphalake_sqlite import (CONTRACT, READ_ONLY_SOURCES, digest, validate_dates,
                                           completed_market_date, export_runtime_files)
from data_sources.us_cn_hk_db import publication_scope
from tools.delivery_retention import finish_migration, inventory, retire_checks
from tools.check_native_sqlite import value_digest, economic_payload
from tools.refresh_valuate_alphalake import execute, reference_commands, timestamp


def save(path, value):
    pending = path.with_suffix(path.suffix + '.tmp')
    with pending.open('w') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n'); stream.flush(); os.fsync(stream.fileno())
    os.replace(pending, path)
    sync_directory(path.parent)


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def snapshot(path):
    """稳定逐表内容签名；不将生成时间/主库物理哈希当作业务变化。"""
    if any(Path(str(path)+suffix).exists() for suffix in ('-wal', '-journal')):
        raise ValueError('snapshot has a write journal: '+str(path))
    with sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True) as conn:
        if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('invalid SQLite snapshot')
        metadata = dict(conn.execute("SELECT key,value FROM metadata WHERE key < 'input_context:' OR key >= 'input_context;'"))
        if metadata.get('contract') != CONTRACT:
            raise ValueError('current SQLite contract required')
        tickers = [r[0] for r in conn.execute('SELECT ticker FROM companies ORDER BY ticker')]
        if not tickers or any(not t.endswith(('.SH', '.SZ')) for t in tickers):
            raise ValueError('nonempty SH/SZ universe required')
        tables = {}
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        for name in names:
            if name == 'metadata':
                continue
            quoted = '"'+name.replace('"','""')+'"'
            columns = len(conn.execute('PRAGMA table_info('+quoted+')').fetchall())
            order = ','.join(str(i+1) for i in range(columns))
            h = hashlib.sha256()
            for row in conn.execute('SELECT * FROM '+quoted+' ORDER BY '+order):
                h.update(json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()+b'\n')
            tables[name] = h.hexdigest()
        h = hashlib.sha256()
        for row in conn.execute("SELECT key,value FROM metadata WHERE key LIKE 'input_context:%' ORDER BY key"):
            h.update(json.dumps(row,ensure_ascii=False,separators=(',',':')).encode()+b'\n')
        tables['input_context'] = h.hexdigest()
        semantic_metadata = {k:v for k,v in metadata.items() if k not in (
            'exported_at', 'source_database_sha256', 'exporter_sha256', 'alphalake_binary_sha256',
            'scope_receipt', 'scope_sha256', 'source_input_signature')}
        signature = hashlib.sha256(json.dumps([tables, semantic_metadata], sort_keys=True).encode()).hexdigest()
        from data_sources.us_cn_hk_db import input_contexts
        identities = sorted({r['instrument_id'] for r in input_contexts(conn)})
        return dict(sha256=digest(path), content_sha256=signature, tables=tables, metadata=metadata, tickers=tickers, instrument_ids=identities)


def validate_check(summary, expected):
    rows = summary['results']
    if sorted(r['ticker'] for r in rows) != expected or summary['companies'] != len(expected):
        raise ValueError('native API check universe mismatch')
    for row in rows:
        if row['admission'] == 'ready':
            if row['http_status'] != 200 or not isinstance(row.get('final'), dict):
                raise ValueError('ready company failed calculation: '+row['ticker'])
            value = row['final'].get('value_per_share')
            if not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError('nonfinite/missing valuation: '+row['ticker'])
        elif row['admission'] not in ('blocked_required_inputs','blocked_reference_inputs','outside_product_scope','requires_scope_review') or row['http_status'] != 422:
            raise ValueError('unexpected native rejection: '+row['ticker'])


def freshness_report(path, asof, financial_source=None, sync_references=False):
    """按发布实际证据报告日期；年龄不冒充来源过期政策，不修改准入。"""
    cutoff = datetime.fromisoformat(asof)
    quote_end = completed_market_date(cutoff)
    quotes, releases = [], []
    with sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True) as conn:
        from data_sources.us_cn_hk_db import input_contexts
        for context in input_contexts(conn):
            ticker = context['ticker']
            evidence = context['market']
            status = evidence['status']
            quote = evidence.get('quote')
            day = date.fromisoformat(quote['trade_date']) if quote else None
            age = (quote_end-day).days if day else None
            if age is not None and not 0 <= age <= 14:
                raise ValueError('quote outside existing 14-day contract: '+ticker)
            quotes.append(dict(ticker=ticker, status=status, trade_date=day.isoformat() if day else None,
                calendar_age_days=age, recency='missing' if day is None else 'window_end' if age==0 else 'earlier_within_contract',
                acquisition_started_at=quote.get('acquisition_started_at') if quote else None,
                run_finished_at=quote.get('run_finished_at') if quote else None,
                share_period=evidence['share_period']))
        for release, dataset, version, available, first_seen, sha in conn.execute('SELECT release_id,dataset,source_version,available_at,first_seen_at,sha256 FROM reference_release ORDER BY release_id'):
            dates = [r[0] for r in conn.execute('SELECT DISTINCT observation_date FROM reference_value WHERE release_id=? ORDER BY observation_date',(release,))]
            releases.append(dict(release_id=release, dataset=dataset, source_version=version, sha256=sha,
                available_at=available, first_seen_at=first_seen, observation_dates=dates,
                observation_calendar_ages_days=[(cutoff.date()-date.fromisoformat(d)).days for d in dates]))
        from data_sources.alphalake_wacc import ReferenceSnapshot
        packet = conn.execute('SELECT packet_json FROM reference_wacc WHERE singleton=1').fetchone()
        if packet is None:
            raise ValueError('published WACC reference packet missing')
        wacc = ReferenceSnapshot.model_validate_json(packet[0])
        wacc_releases = []
        for release in wacc.releases:
            dates = sorted({r['observation_date'] for group in ('country_risk','industry_stats','yield_curve','credit_spreads')
                            for r in getattr(wacc,group) if r['release_id']==release['release_id']})
            wacc_releases.append(dict(release, observation_dates=dates,
                observation_calendar_ages_days=[(cutoff.date()-date.fromisoformat(d)).days for d in dates]))
    return dict(contract='alphalake-delivery-freshness-v1', information_as_of=asof,
        quote_window_end=quote_end.isoformat(), quote_window_calendar_days=14, companies=len(quotes), quotes=quotes,
        financial=dict(status='not_checked_this_run' if financial_source is None else
            'local_or_fallback_not_upstream_verified' if financial_source.get('offline') or financial_source['cache_fallbacks'] else
            'selected_packages_manifest_checked', selected_packages=financial_source.get('selected_packages') if financial_source else None),
        references=dict(refresh_requested=sync_references, releases=releases, wacc_releases=wacc_releases,
            boundary='取得日、可用日和观察日分别保留；未定义自动过期阈值，查询截止不证明本次上游更新。'),
        boundary='报价沿用既有14自然日窗口；较早收盘不推断停牌或退市；金融、参考、行情分别报告，不自动认证经济合理性。')


def compare_checks(before, after):
    old = {r['ticker']:r for r in before['results']} if before else {}
    result = []
    for row in after['results']:
        previous = old.get(row['ticker'], {})
        fields = sorted(k for k in previous.keys() | row.keys()
                        if (k in previous) != (k in row) or previous.get(k) != row.get(k))
        if fields:
            result.append(dict(ticker=row['ticker'], changed_fields=fields,
                before={k:previous[k] for k in fields if k in previous},
                after={k:row[k] for k in fields if k in row}))
    return result


def verify_web(url, summary, calculate=True):
    """确认真实服务加载候选数据；HTTP422也是保留分母的一种结果。"""
    def request(path, body=None, method=None):
        req = Request(url.rstrip('/')+path,
                      data=json.dumps(body).encode() if body else None,
                      headers={'Content-Type':'application/json'}, method=method)
        try:
            with urlopen(req, timeout=60) as response:
                return response.status, None if response.status == 204 else json.load(response)
        except HTTPError as error:
            return error.code, json.load(error)
    checked = []
    for row in summary['results']:
        ticker = row['ticker']
        status, diagnostic = request('/api/database/compatibility/'+ticker)
        if status != 200 or diagnostic.get('status') != row['admission'] or value_digest(diagnostic) != row['diagnostic_sha256']:
            raise ValueError('live admission differs: '+ticker)
        if not calculate:
            checked.append(dict(ticker=ticker, admission=row['admission'], calculation='reused_verified_inputs'))
            continue
        status, result = request('/api/valuation/from-database', dict(ticker=ticker, risk_free_rate=summary['risk_free_rate']))
        if status == 200:
            session_id = result.get('id')
            if not isinstance(session_id, str) or request('/api/valuation/'+session_id, method='DELETE')[0] != 204:
                raise ValueError('failed to release live verification session: '+ticker)
        if status != row['http_status'] or (status == 200 and (result.get('final') != row['final'] or value_digest(result.get('inputs')) != row['inputs_sha256'] or value_digest(result.get('unresolved_fields')) != row['unresolved_sha256']
                or value_digest(economic_payload(result)) != row['economic_report_sha256'])):
            raise ValueError('live valuation differs: '+ticker)
        checked.append(dict(ticker=ticker, http_status=status))
    return checked


def keep_previous(target, backup, journal):
    previous = journal.parent/(target.name+'.previous')
    if previous.exists() and previous.samefile(backup):
        backup.unlink()
    else:
        os.replace(backup, previous)
    sync_directory(previous.parent)


def recover(target, journal):
    """未提交的切换一律回滚；外部修改不猜测、不覆盖。"""
    if not journal.exists():
        return None
    record = json.loads(journal.read_text())
    backup = Path(record['backup'])
    actual = digest(target) if target.exists() else None
    if record['status'] != 'prepared':
        if backup.exists():
            if record['status'] != 'published' or actual != record['candidate_sha256'] or digest(backup) != record['before_sha256']:
                raise ValueError('unrecognized leftover publication backup')
            if backup == journal.parent/(target.name+'.delivery-backup'):
                keep_previous(target, backup, journal)
        return None
    if actual not in (record['before_sha256'], record['candidate_sha256']):
        raise ValueError('publication interrupted and target changed externally')
    if actual == record['before_sha256']:
        if backup.exists():
            if digest(backup) != record['before_sha256']:
                raise ValueError('rollback backup was changed externally')
            backup.unlink()
    elif record['before_sha256'] is None:
        target.unlink(missing_ok=True)
    else:
        if not backup.exists() or digest(backup) != record['before_sha256']:
            raise ValueError('publication rollback evidence missing/corrupt')
        os.replace(backup, target)
    sync_directory(backup.parent)
    sync_directory(target.parent)
    record.update(status='rolled_back', recovered_at=timestamp())
    save(journal, record)
    return record


def publish(candidate, target, journal, verify):
    before = digest(target) if target.exists() else None
    backup = journal.parent/(target.name+'.delivery-backup')
    if backup.exists():
        raise ValueError('unresolved previous backup: '+str(backup))
    record = dict(status='prepared', target=str(target), backup=str(backup),
                  rollback=str(journal.parent/(target.name+'.previous')) if before else None,
                  before_sha256=before, candidate_sha256=digest(candidate), prepared_at=timestamp())
    save(journal, record)
    try:
        if target.exists():
            # 同一文件系统硬链接保留旧快照，不复制整库。
            os.link(target, backup)
            sync_directory(backup.parent)
        os.replace(candidate, target)
        sync_directory(candidate.parent)
        sync_directory(target.parent)
        record['web_checks'] = verify()
        record.update(status='published', published_at=timestamp())
        save(journal, record)
    except BaseException:
        recover(target, journal)
        raise
    if before is not None:
        keep_previous(target, backup, journal)
    return record


def runtime_identity(workspace):
    """完整追溯与实际执行依赖分别签名，研究工具不使原生发布失效。"""
    from api.alphalake import runtime_versions
    backend = Path(__file__).resolve().parents[1]
    aliases = backend.parent/'knowledge_base'/'segment_aliases.json'
    files = sorted(p for p in backend.rglob('*.py') if 'tests' not in p.relative_to(backend).parts) + sorted((backend/'data_sources').glob('*.json'))
    hashes = {str(p):digest(p) for p in files}
    # Industry/geography resolution reads this outside the Python package.
    if aliases.is_file():
        hashes[str(aliases)] = digest(aliases)
    versions = runtime_versions()
    readers = READ_ONLY_SOURCES | {'api/stock.py', 'api/knowledge.py', 'api/research.py',
                                   'api/macro.py', 'api/valuation_results.py', 'api/frontend.py'}
    core = {str(p):hashes[str(p)] for p in files
            if p.relative_to(backend).parts[0] in ('api', 'engine', 'data_sources')
            and p.relative_to(backend).parts[:2] != ('data_sources', 'stock')
            and p.relative_to(backend).as_posix() not in readers}
    if str(aliases) in hashes:
        core[str(aliases)] = hashes[str(aliases)]
    export = export_runtime_files(backend)
    review = core | {str(p):hashes[str(p)] for p in files
        if p.relative_to(backend).as_posix() in ('tools/check_native_sqlite.py','tools/review_native_policy.py')}
    delivery = export | review | {str(p):hashes[str(p)] for p in files
        if p.relative_to(backend).as_posix() in ('tools/publish_native_valuation.py','tools/refresh_valuate_alphalake.py','tools/delivery_retention.py')}
    stages = {name:value_digest(dict(versions=versions,files=group))
              for name,group in (('export',export),('calculation',core),('review',review),('delivery',delivery))}
    return dict(versions=versions, files=hashes, stages=stages)


def accept_financial_report(path, exit_code, codes):
    report = json.loads(path.read_text())
    if report['contract'] != 'alphalake-financial-sync-v1' or report['pending_complete'] is not True:
        raise ValueError('incomplete financial source receipt')
    if exit_code not in (0, 1) or report['error'] or report['package_failures'] or report['master_failures'] or report['selected_packages'] < 1:
        raise ValueError('financial source failed; published snapshot retained')
    pending = report['pending_all']
    if len(pending) < report['unresolved_selected'] or (exit_code and report['unresolved_selected'] < 1):
        raise ValueError('financial exit status not explained by pending evidence')
    selected = report['pending_selected']
    if len(selected) != report['unresolved_selected']:
        raise ValueError('incomplete selected pending source records')
    for row in selected:
        code, instrument = row.get('code'), row['instrument_id']
        if (not isinstance(code, str) or not re.fullmatch(r'[0-9]{6}', code)
                or (instrument is not None and (type(instrument) is not int or instrument <= 0))):
            raise ValueError('invalid pending source code or identity')
    affected = sorted({row['code'] for row in selected} & set(codes))
    if affected:
        raise ValueError('requested companies have unresolved source records: '+','.join(affected))
    return report


def accept_quote_report(path, exit_code, symbols, quote_date):
    report = json.loads(path.read_text())
    result = report['result']
    failures = result['failures']
    failed_symbols = [message.split(':', 1)[0] for message in failures]
    if (report['contract'] != 'alphalake-quote-sync-v1' or report['date'] != quote_date
        or report['symbols'] != symbols or result['companies'] != len(symbols)
        or result['complete'] is not True or result['run_id'] <= 0 or result['observations_written'] < 0
        or len(set(failed_symbols)) != len(failed_symbols) or set(failed_symbols)-set(symbols)
        or len(failures) >= len(symbols) or report['run_status'] != ('partial' if failures else 'completed')
        or exit_code != (1 if failures else 0)):
        raise ValueError('incomplete or inconsistent quote source receipt')
    return dict(report, status='partial' if failures else 'completed',
                boundary='逐证券失败保留旧有效观测及缺项；完整候选仍须原生API验收，不称报价全部刷新。')


def archive_check(directory):
    """压缩逐证券完整响应；逐文件复核后才删除展开副本。"""
    files = sorted(directory.glob('*.json'))
    if not files or not (directory/'summary.json').is_file():
        raise ValueError('native check summary/evidence missing')
    expected = {p.name:digest(p) for p in files}
    archive = directory.with_suffix('.tar.gz')
    with tarfile.open(archive, 'x:gz', compresslevel=1) as stream:
        for path in files:
            stream.add(path, arcname=path.name, recursive=False)
    actual = {}
    with tarfile.open(archive, 'r|gz') as stream:
        for member in stream:
            if not member.isfile():
                raise ValueError('non-file native check evidence')
            h = hashlib.sha256()
            with stream.extractfile(member) as body:
                for block in iter(lambda:body.read(1<<20), b''):
                    h.update(block)
            actual[member.name] = h.hexdigest()
    if actual != expected:
        raise ValueError('native check archive differs from original evidence')
    record = dict(path=str(archive), sha256=digest(archive), bytes=archive.stat().st_size, files=expected)
    save(directory.with_suffix('.archive.json'), record)
    for path in files:
        if path.name != 'summary.json':
            path.unlink()
    return record


def run(args, root):
    codes = sorted(set(args.code))
    ledger = dict(status='running', started_at=timestamp(), stages=[], database=str(args.database),
                  output=str(args.output), report_period=args.period, source_mode=args.source_mode,
                  requested_codes=codes, requested_companies=len(codes), sync_references=args.sync_references,
                  freshness='local_evidence_only_not_upstream_verified' if args.source_mode != 'online' else 'see_source_logs_and_cache_fallbacks',
                  risk_free_rate=dict(value=args.risk_free_rate, basis='published_native_initial_condition' if args.risk_free_rate is None else 'explicit_acceptance_assumption_not_observed_rate'))
    started = time.monotonic()
    workspace = args.database.parent
    state = workspace/'derived/system-delivery'
    state.mkdir(parents=True, exist_ok=True)
    candidate = state/(args.output.name+'.next')
    journal = state/(args.output.name+'.publication.json')
    receipt = state/(args.output.name+'.delivery.json')

    def stage(name, command, allow_partial=False):
        entry = dict(name=name, command=command, started_at=timestamp(), log=str(root/(name+'.log')))
        ledger['stages'].append(entry); save(root/'run.json', ledger)
        print(json.dumps(dict(stage=name, status='running', log=entry['log'])), flush=True)
        code = execute(command, Path(entry['log']), args.stage_timeout)
        entry.update(exit_code=code, finished_at=timestamp())
        save(root/'run.json', ledger)
        print(json.dumps(dict(stage=name, status='completed' if code == 0 else 'partial_or_failed', exit_code=code)), flush=True)
        if code and not allow_partial:
            raise ValueError(name+' failed; see '+entry['log'])
        return code

    try:
        (root/'codes.txt').write_text('\n'.join(codes)+'\n')
        ledger['scope'] = dict(file=str(root/'codes.txt'), sha256=digest(root/'codes.txt'), companies=len(codes))
        ledger['recovery'] = recover(args.output, journal)
        if candidate.exists():
            ledger['discarded_candidate'] = dict(path=str(candidate), sha256=digest(candidate), reason='unpublished_candidate_rebuild')
            candidate.unlink()
        if args.source_mode != 'local':
            extra = ['--offline'] if args.source_mode == 'offline' else []
            report = root/'financial-source.json'
            code = stage('sync-financial', [str(args.alphalake), 'sync-financial', str(args.database), '--latest', str(args.latest), '--through', args.period, '--report', str(report), *extra], allow_partial=True)
            ledger['financial_source'] = accept_financial_report(report, code, codes)
            ledger['freshness'] = ('local_or_fallback_not_upstream_verified' if args.source_mode == 'offline' or ledger['financial_source']['cache_fallbacks'] else 'selected_financial_packages_checked_against_upstream_manifest')
            if args.source_mode == 'online':
                if args.filings_start:
                    filing_code = stage('sync-filings', [str(args.alphalake), 'sync-filings', str(args.database),
                        '--start', args.filings_start, '--end', args.filings_end, '--metadata-only', '--codes-file', str(root/'codes.txt')], allow_partial=True)
                    ledger['filing_metadata'] = dict(required_for_current_values=False, exit_code=filing_code)
                else:
                    ledger['filing_metadata'] = dict(required_for_current_values=False, status='not_requested')
                # 沿用现有证券身份，不按代码前缀猜交易所。
                if not args.output.exists():
                    raise ValueError('online quote sync needs an existing reviewed SH/SZ snapshot; bootstrap with local mode')
                with sqlite3.connect(args.output.resolve().as_uri()+'?mode=ro', uri=True) as connection:
                    by_code = {t[:6]:t for t, in connection.execute('SELECT ticker FROM companies')}
                if any(c not in by_code for c in codes):
                    raise ValueError('quote identities missing from published snapshot')
                symbols = [('sh' if by_code[c].endswith('.SH') else 'sz')+c for c in codes]
                ledger['quote_window_end'] = args.quote_date
                quote_report = root/'quote-source.json'
                quote_exit = stage('sync-quotes', [str(args.alphalake), 'sync-valuation-quotes', str(args.database),
                    '--symbols', ','.join(symbols), '--date', args.quote_date, '--report', str(quote_report)], allow_partial=True)
                ledger['quote_source'] = accept_quote_report(quote_report, quote_exit, symbols, args.quote_date)
            stage('materialize', [str(args.alphalake), 'materialize-fundamentals', str(args.database)])
        if args.sync_references:
            if args.source_mode == 'local':
                raise ValueError('local mode does not synchronize references')
            ledger['reference_source'] = dict(status='running', mode=args.source_mode, completed_datasets=[])
            for name, command in reference_commands(args.alphalake, args.database, args.source_mode == 'offline'):
                stage(name, command)
                ledger['reference_source']['completed_datasets'].append(name)
            ledger['reference_source']['status'] = 'completed'
        asof = args.as_of or timestamp()
        ledger['information_as_of'] = asof
        identity = runtime_identity(workspace)
        save(root/'runtime-inputs.json', identity)
        previous_receipt = json.loads(receipt.read_text()) if receipt.exists() else None
        if previous_receipt and previous_receipt.get('contract') != 'alphalake-native-delivery-v2':
            save(root/'previous-delivery-receipt.json', previous_receipt)
            ledger['receipt_rebuild'] = '新分阶段依赖契约：保存旧收据，完整重验后建立新基线'
            previous_receipt = None
        validate_dates(date.fromisoformat(args.period), datetime.fromisoformat(asof))
        command = [sys.executable, '-m', 'tools.export_alphalake_sqlite', '--database', str(args.database),
            '--output', str(candidate), '--period', args.period, '--as-of', asof, '--alphalake', str(args.alphalake)]
        if args.scope_file:
            command += ['--scope-file',str(args.scope_file)]
        else:
            for code in codes:
                command += ['--code', code]
        if args.output.exists():
            command += ['--reuse-from',str(args.output)]
        request_identity = dict(source_sha256=digest(args.database), binary_sha256=digest(args.alphalake),
                                codes=codes, scope_sha256=digest(args.scope_file) if args.scope_file else None, period=args.period, as_of=asof)
        export_reused = (previous_receipt is not None and args.output.exists()
                         and previous_receipt['request_identity'] == request_identity
                         and previous_receipt['runtime_identity']['stages']['export'] == identity['stages']['export']
                         and previous_receipt['published_sha256'] == digest(args.output))
        if export_reused:
            current = snapshot(args.output)
            ledger['export_reused'] = True
        else:
            stage('export', command)
            current = snapshot(candidate)
        if sorted(t[:6] for t in current['tickers']) != codes:
            raise ValueError('exported universe differs from requested codes')
        if ledger.get('financial_source'):
            pending_ids = {r['instrument_id'] for r in ledger['financial_source']['pending_selected']}
            if pending_ids.intersection(current['instrument_ids']):
                raise ValueError('pending source record resolves to a requested security identity')
        previous = snapshot(args.output) if args.output.exists() else None
        ledger['candidate'] = current
        ledger['previous'] = previous
        ledger['publication_quality'] = json.loads(current['metadata'].get('publication_quality', '{}'))
        unchanged = bool(previous and previous['content_sha256'] == current['content_sha256']
                         and previous['metadata'].get('source_input_signature') == current['metadata'].get('source_input_signature'))
        reuse = (previous_receipt is not None
                 and 'methodology' in previous_receipt['check']
                 and previous_receipt['content_sha256'] == current['content_sha256']
                 and previous_receipt['runtime_identity']['stages']['review'] == identity['stages']['review']
                 and previous_receipt['risk_free_rate'] == args.risk_free_rate)
        if reuse:
            checked = previous_receipt['check']
            ledger['calculation_reused'] = True
        else:
            stage('check-candidate', [sys.executable, '-m', 'tools.check_native_sqlite', '--database', str(args.output if unchanged else candidate),
                  '--output', str(root/'candidate-check'), '--review-methodology'] + ([] if args.risk_free_rate is None else ['--risk-free-rate',str(args.risk_free_rate)]))
            checked = json.loads((root/'candidate-check/summary.json').read_text())
        validate_check(checked, current['tickers'])
        before = None
        if unchanged:
            # One full check of the file that will stay live, even if the runtime changed.
            before = checked
        elif previous:
            if previous_receipt and 'methodology' in previous_receipt['check'] and previous_receipt['published_sha256'] == previous['sha256'] and previous_receipt['runtime_identity']['stages']['review'] == identity['stages']['review'] and previous_receipt['risk_free_rate'] == args.risk_free_rate:
                before = previous_receipt['check']
            else:
                stage('check-previous', [sys.executable, '-m', 'tools.check_native_sqlite', '--database', str(args.output),
                    '--output', str(root/'previous-check'), '--review-methodology'] + ([] if args.risk_free_rate is None else ['--risk-free-rate',str(args.risk_free_rate)]))
                before = json.loads((root/'previous-check/summary.json').read_text())
            validate_check(before, previous['tickers'])
        ledger['source_freshness'] = freshness_report(args.output if export_reused else candidate, asof,
            ledger.get('financial_source'), args.sync_references)
        ledger['source_freshness']['quote_source'] = ledger.get('quote_source', {'status':'not_requested'})
        ledger['source_freshness']['reference_source'] = ledger.get('reference_source', {'status':'not_requested'})
        save(root/'freshness.json', ledger['source_freshness'])
        save(root/'comparison.json', dict(changed_companies=compare_checks(before, checked),
            removed_tickers=sorted(set(previous['tickers'])-set(current['tickers'])) if previous else [],
            changed_tables=[k for k,v in current['tables'].items() if not previous or previous['tables'].get(k)!=v]))
        ledger['evidence_archives'] = [archive_check(root/name) for name in ('candidate-check','previous-check') if (root/name).exists()]
        if runtime_identity(workspace)['stages']['delivery'] != identity['stages']['delivery']:
            raise ValueError('runtime/reference inputs changed during validation')
        if digest(args.database) != request_identity['source_sha256']:
            raise ValueError('source database changed after export')
        if (digest(args.output) if args.output.exists() else None) != (previous['sha256'] if previous else None):
            raise ValueError('published snapshot changed during validation')
        if unchanged:
            ledger['web_checks'] = verify_web(args.web_url, before, calculate=not reuse)
            checked = before
            ledger['status'] = 'unchanged'
            candidate.unlink(missing_ok=True)
        else:
            ledger['publication'] = publish(candidate, args.output, journal, lambda: verify_web(args.web_url, checked, calculate=not reuse))
            ledger['status'] = 'published'
        ledger['admission'] = checked['admission']
        ledger['methodology'] = checked['methodology']
        ledger['published_sha256'] = digest(args.output)
        prior = (previous_receipt or {}).get('retention', {})
        retention = dict(prior)
        if not reuse:
            retention['evidence'] = root.name
        if not unchanged:
            retention.update(switch=root.name, previous=prior.get('evidence'),
                             previous_switch=prior.get('switch'))
        ledger['retention'] = retention
        save(receipt, dict(retention=retention, contract='alphalake-native-delivery-v2', published_sha256=ledger['published_sha256'], content_sha256=current['content_sha256'],
            runtime_identity=identity, request_identity=request_identity, risk_free_rate=args.risk_free_rate, check=checked, report=str(root/'run.json')))
    except (Exception, KeyboardInterrupt) as error:
        ledger.update(status='failed', error=str(error), error_type=type(error).__name__)
    finally:
        ledger.update(finished_at=timestamp(), elapsed_seconds=time.monotonic()-started)
        save(root/'run.json', ledger)
    if ledger['status'] in ('published', 'unchanged'):
        try:
            ledger['managed_files'] = inventory(root, ledger['evidence_archives'])
            save(root/'retention.json', ledger['managed_files'])
            cleanup = retire_checks(state, root, set(retention.values()), save)
        except (OSError, ValueError) as error:
            cleanup = dict(status='attention', warnings=[str(error)])
        try:
            migration = finish_migration(state, args.database, request_identity['source_sha256'], save)
            if migration:
                cleanup['migration'] = migration
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
            cleanup['status'] = 'attention'
            cleanup.setdefault('warnings', []).append(str(error))
        ledger['cleanup'] = cleanup
        try:
            save(root/'run.json', ledger)
        except OSError as error:
            cleanup['status'] = 'attention'
            cleanup.setdefault('warnings', []).append(str(error))
    print(json.dumps(dict(status=ledger['status'], cleanup=ledger.get('cleanup'), source_status=ledger.get('financial_source', {}).get('status', 'not_synchronized'), quote_status=ledger.get('quote_source', {}).get('status','not_requested'), reference_status=ledger.get('reference_source', {}).get('status','not_requested'), freshness=ledger.get('freshness', 'existing_local_standard_facts'), publication_quality=ledger.get('publication_quality'), admission=ledger.get('admission'), error=ledger.get('error'), report=str(root/'run.json')), ensure_ascii=False), flush=True)
    return 0 if ledger['status'] in ('published', 'unchanged') else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--period', required=True)
    parser.add_argument('--as-of')
    parser.add_argument('--quote-date', help='online必须明确最近已完成交易日；不猜休市日历')
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument('--code', action='append')
    scope.add_argument('--codes-file', type=Path, help='每行一个六位证券代码；明确固定验收分母')
    scope.add_argument('--published-scope', action='store_true', help='锁内读取现行发布SQLite的完整证券范围并冻结，不按估值成功筛选')
    parser.add_argument('--source-mode', choices=['online', 'offline', 'local'], required=True,
                        help='online刷新源；offline重放财务缓存；local仅发布既有标准事实')
    parser.add_argument('--filings-start')
    parser.add_argument('--filings-end', default=datetime.now(timezone(timedelta(hours=8))).date().isoformat())
    parser.add_argument('--latest', type=int, default=6)
    parser.add_argument('--sync-references', action='store_true', help='将已接入参考刷新至同一主库；导出时绑定参考发布')
    parser.add_argument('--risk-free-rate', type=float, help='optional explicit assumption; omit to use the published native CNY initial condition')
    parser.add_argument('--web-url', required=True, help='读取output的本地原生服务URL；切换后逐公司复验')
    parser.add_argument('--stage-timeout', type=int, default=3600)
    parser.add_argument('--alphalake', type=Path, default=Path(__file__).resolve().parents[3]/'alphalake')
    args = parser.parse_args()
    args.scope_file = None
    workspace = Path(os.environ.get('ALPHALAKE_WORKSPACE', Path(__file__).resolve().parents[3]/'workspace')).resolve()
    args.database = args.database.resolve(strict=True)
    args.alphalake = args.alphalake.resolve(strict=True)
    args.output = args.output.resolve()
    if args.database != workspace/'alphalake.duckdb' or args.output != workspace/'valuation.sqlite':
        parser.error('use workspace/alphalake.duckdb and workspace/valuation.sqlite')
    if args.codes_file:
        args.code = args.codes_file.read_text().split()
    if args.latest < 1 or args.stage_timeout < 1 or (args.risk_free_rate is not None and (not math.isfinite(args.risk_free_rate) or not 0 <= args.risk_free_rate < 1)):
        parser.error('positive limits and risk-free rate in [0,1) required')
    if args.filings_start and (args.source_mode != 'online' or date.fromisoformat(args.filings_start)>date.fromisoformat(args.filings_end)):
        parser.error('filings date range requires online mode and start <= end')
    if args.source_mode == 'online':
        if not args.quote_date or not 0 <= (completed_market_date(datetime.fromisoformat(args.as_of or timestamp()))-date.fromisoformat(args.quote_date)).days <= 14:
            parser.error('online needs --quote-date within the completed 14-calendar-day window')
    elif args.quote_date:
        parser.error('--quote-date requires online mode')
    validate_dates(date.fromisoformat(args.period), datetime.fromisoformat(args.as_of or timestamp()))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    root = workspace/'derived/system-delivery'; root.mkdir(parents=True, exist_ok=True)
    # ponytail: 单机排他锁；不实现分布式调度。直接调用底层命令的操作者仍须遵守串行约定。
    with ExitStack() as stack:
        for name in (root/(args.database.name+'.valuation.lock'), root/(args.output.name+'.lock')):
            lock = stack.enter_context(open(name, 'a'))
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.published_scope:
            if not args.output.is_file():
                parser.error('--published-scope requires an existing published snapshot')
            with sqlite3.connect(args.output.as_uri()+'?mode=ro', uri=True) as connection:
                if dict(connection.execute("SELECT key,value FROM metadata WHERE key < 'input_context:' OR key >= 'input_context;'")).get('contract') != CONTRACT:
                    parser.error('current published SQLite contract required')
                try:
                    frozen_scope = publication_scope(connection)
                except ValueError as error:
                    parser.error(str(error))
            args.code = [s['ticker'][:6] for s in frozen_scope]
        if not args.code or len(set(args.code)) != len(args.code):
            parser.error('nonempty scope without duplicate codes required')
        if any(len(c)!=6 or not c.isascii() or not c.isdigit() for c in args.code):
            parser.error('six-digit codes required')
        root = Path(tempfile.mkdtemp(prefix='run-', dir=root))
        if args.published_scope:
            args.scope_file = root/'scope.json'
            save(args.scope_file, frozen_scope)
        def cancel(*_):
            raise KeyboardInterrupt
        signal.signal(signal.SIGTERM, cancel)
        return run(args, root)


if __name__ == '__main__':
    raise SystemExit(main())
