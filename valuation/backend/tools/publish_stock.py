"""从DuckDB标准宽表批量构建、核验及原子发布个股财务投影。"""
import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import date, datetime, timezone
from decimal import Decimal, localcontext
import fcntl
import hashlib
import itertools
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time

from data_sources.paths import workspace_path
from data_sources.stock.metrics import (BASE_FIELDS, BASES, CARDS, COLUMNS, FLOWS, IMPLICIT_DERIVED, SUPPORT_QUARTERS,
    BALANCES, METRICS, VERSION, catalog, decimal, derive, quarter, rate, text)
from data_sources.stock.pages import CONTRACT, SCHEMA, TICKER, snapshot
from data_sources.us_cn_hk_db import CONTRACT as NATIVE_CONTRACT, input_contexts, publication_scope
from tools.publish_frontend import atomic_write


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()


def lines(path):
    with path.open() as stream:
        for line in stream:
            yield json.loads(line)


def frozen_scope(native):
    if any(Path(str(native)+suffix).exists() for suffix in ('-wal','-journal')):
        raise ValueError('原生发布快照存在未完成写日志')
    with sqlite3.connect(native.resolve(strict=True).as_uri()+'?mode=ro', uri=True) as conn:
        if conn.execute("SELECT value FROM metadata WHERE key='contract'").fetchone() != (NATIVE_CONTRACT,):
            raise ValueError('需要当前原生发布契约')
        scope = publication_scope(conn)
        financial = {c['ticker']: c['model_scope']['status'] == 'outside_financial_scope' for c in input_contexts(conn)}
    return scope, financial


def checked_definitions(directory):
    expected = {m.source: (m.unit, 'instant' if m.kind == 'balance' else 'ytd') for m in FLOWS + BALANCES}
    expected.update({m.direct: (m.unit, 'quarter') for m in FLOWS if m.direct})
    actual = defaultdict(list)
    for row in lines(directory/'fields.jsonl'):
        field = row['field']
        if field not in expected or (row['unit'], row['period_basis']) != expected[field]:
            raise ValueError('标准字段单位或期间不匹配：'+field)
        actual[field].append((row['valid_from'], row['valid_to']))
    if set(actual) != set(BASE_FIELDS):
        raise ValueError('标准映射不完整：'+','.join(sorted(set(BASE_FIELDS)-set(actual))))
    for field, periods in actual.items():
        ordered = sorted(periods, key=lambda p:p[0] or '')
        for previous, current in zip(ordered, ordered[1:]):
            if previous[1] is None or current[0] is None or previous[1] > current[0]:
                raise ValueError('标准映射有效期重叠：'+field)


def insert_rows(conn, ticker, records, rejected, financial, row_hash, coverage):
    computed = {p: derive(date.fromisoformat(p), records, rejected, financial) for p in records}
    columns = ('ticker','report_period','available_at','announcement_source','source_observed_at','source_record_id','artifact_sha256','status_json',*COLUMNS)
    statement = 'INSERT INTO stock_financials VALUES ('+','.join('?' for _ in columns)+')'
    batch = []
    populated = 0
    with localcontext() as context:
        context.prec = 64
        for period, record in sorted(records.items()):
            end = date.fromisoformat(period)
            values, states = computed[period]
            previous = computed.get(end.replace(year=end.year-1).isoformat())
            for metric in METRICS:
                if metric.id not in CARDS:
                    continue
                for basis in (('instant',) if metric.kind == 'balance' else BASES):
                    column = metric.column(basis)
                    prefix = metric.id+'_'+basis
                    current = decimal(values.get(column))
                    prior = decimal(previous[0].get(column)) if previous else None
                    change = current-prior if current is not None and prior is not None else None
                    values[prefix+'_change'] = text(change)
                    if metric.unit == 'fraction':
                        values[prefix+'_yoy'] = text(rate(change))
                    else:
                        values[prefix+'_yoy'] = text(rate(change/prior)) if change is not None and prior > 0 else None
                    if current is not None and values[prefix+'_yoy'] is None and prior is not None and prior <= 0:
                        states.setdefault('incomparable_base', []).append(prefix+'_yoy')
            for field in BASE_FIELDS:
                number = record.get(field)
                if number is not None:
                    coverage[(period, field, 'zero' if decimal(number) == 0 else 'nonzero')] += 1
                else:
                    coverage[(period, field, 'missing')] += 1
            states = {state:sorted(set(fields) - (IMPLICIT_DERIVED if state in ('derived','missing_component') else set()))
                      for state,fields in states.items()}
            states = {state:fields for state,fields in states.items() if fields}
            row = (ticker,period,record.get('available_at'),record.get('announcement_source') or 'unknown',record.get('source_observed_at'),
                   str(record['source_record_id']),record['artifact_sha256'],encoded(states).decode(),
                   *(values.get(c) for c in COLUMNS))
            row_hash.update(encoded(row)+b'\n')
            populated += sum(value is not None for value in row[8:])
            batch.append(row)
    conn.executemany(statement, batch)
    return len(batch), populated


def build(directory, output, scope, financial, information_as_of, upper_period, input_signature=None):
    """消费一次批量宽行导出；内存只保留一个证券的短窗口。"""
    checked_definitions(directory)
    if output.exists():
        raise ValueError('候选文件必须不存在')
    by_id = {s['instrument_id']:s for s in scope}
    if len(by_id) != len(scope) or len({s['ticker'] for s in scope}) != len(scope):
        raise ValueError('发布范围存在重复身份')
    if any(not TICKER.fullmatch(s['ticker']) for s in scope):
        raise ValueError('发布范围仅限已核实沪深证券')
    companies = {c['instrument_id']:c for c in lines(directory/'companies.jsonl')}
    if set(companies) != set(by_id):
        raise ValueError('导出证券范围漏行或串股')
    memberships = {}
    for r in lines(directory/'industries.jsonl'):
        memberships[r['instrument_id']] = ' / '.join(sorted({i['node_name'] for i in r['industry_memberships']
            if i.get('taxonomy_code') == 'tdx_shenwan_industry'})) or None
    conflicts = {(r['code'],r['period']) for r in lines(directory/'conflicts.jsonl')}
    reasons = defaultdict(dict)
    for r in lines(directory/'record_states.jsonl'):
        reasons[r['source_record_id']].update({f:r['rule_code'] for f in r['fields']})
    row_hash = hashlib.sha256(encoded({'version':VERSION,'metrics':catalog(),'input_signature':input_signature}))
    coverage = Counter()
    row_count, non_null_cells, latest, seen = 0, 0, {}, set()
    with sqlite3.connect(output) as conn:
        conn.execute('PRAGMA journal_mode=DELETE')
        conn.execute('PRAGMA synchronous=FULL')
        conn.execute('PRAGMA user_version='+str(SCHEMA))
        conn.execute('CREATE TABLE stock_release(payload TEXT NOT NULL)')
        conn.execute('''CREATE TABLE stock_company(ticker TEXT PRIMARY KEY,instrument_id INTEGER UNIQUE NOT NULL,
            name TEXT NOT NULL,industry TEXT,financial INTEGER NOT NULL,source_identity_status TEXT,
            latest_report_period TEXT,stock_price TEXT,quote_date TEXT,total_shares TEXT,share_date TEXT,
            financial_status TEXT NOT NULL) WITHOUT ROWID''')
        # 宽行使用普通表，避免WITHOUT ROWID的小本地载荷触发大量溢出页。
        conn.execute('''CREATE TABLE stock_financials(ticker TEXT NOT NULL,report_period TEXT NOT NULL,
            available_at TEXT,announcement_source TEXT NOT NULL,source_observed_at TEXT,source_record_id TEXT NOT NULL,artifact_sha256 TEXT NOT NULL,
            status_json TEXT NOT NULL,'''+','.join('"'+c+'" TEXT' for c in COLUMNS)+
            ',PRIMARY KEY(ticker,report_period))')
        for instrument, group in itertools.groupby(lines(directory/'records.jsonl'), key=lambda r:r['instrument_id']):
            if instrument not in by_id or instrument in seen:
                raise ValueError('源记录身份不在范围内或没有按证券连续排序')
            seen.add(instrument)
            identity = by_id[instrument]
            records, rejected = {}, {}
            for r in group:
                p = date.fromisoformat(r['period'])
                if p != quarter(p) or p > upper_period or r['code'] != identity['ticker'][:6]:
                    raise ValueError('源记录证券或报告期不匹配')
                if any(r.get(f) is not None and not isinstance(r[f],str) for f in BASE_FIELDS):
                    raise ValueError('标准金额必须为十进制字符串')
                if r['period'] in records:
                    raise ValueError('重复证券报告期')
                if (r['code'],r['period']) in conflicts:
                    for f in BASE_FIELDS:
                        r[f] = None
                        rejected[(r['period'],f)] = 'conflicting'
                for f, reason in reasons.get(r['source_record_id'], {}).items():
                    rejected[(r['period'],f)] = reason
                if not any(r.get(f) is not None for f in BASE_FIELDS) and not any(k[0] == r['period'] for k in rejected):
                    rejected.update({(r['period'],f):'not_materialized' for f in BASE_FIELDS})
                records[r['period']] = r
            count, populated = insert_rows(conn,identity['ticker'],records,rejected,financial.get(identity['ticker'],False),row_hash,coverage)
            row_count += count
            non_null_cells += populated
            if records:
                latest[instrument] = records[max(records)]
        for instrument, identity in sorted(by_id.items(), key=lambda p:p[1]['ticker']):
            raw = companies[instrument]
            period = latest.get(instrument, {})
            quote = raw.get('quote') or {}
            core = sum(period.get(f) is not None for f in ('revenue_cumulative','net_income_parent_ytd','total_assets'))
            status = ('missing_source','partial','partial','available')[core]
            if raw.get('financial_status') == 'blocked_security_identity':
                status = 'blocked_security_identity'
            share_period = next((r for r in conn.execute('SELECT report_period,total_shares FROM stock_financials WHERE ticker=? AND total_shares IS NOT NULL ORDER BY report_period DESC LIMIT 1',(identity['ticker'],))), None)
            row = (identity['ticker'],instrument,identity['name'],memberships.get(instrument),
                int(financial.get(identity['ticker'],False)),raw.get('source_identity_status','active'),
                period.get('period'),quote.get('close'),quote.get('trade_date'),
                share_period[1] if share_period else None,share_period[0] if share_period else None,status)
            conn.execute('INSERT INTO stock_company VALUES ('+','.join('?' for _ in row)+')',row)
            row_hash.update(encoded(row)+b'\n')
        content = row_hash.hexdigest()
        release = dict(contract=CONTRACT,schema_version=SCHEMA,metrics_version=VERSION,
            release_id='stock-'+content[:24],content_signature=content,
            scope_signature=hashlib.sha256(encoded(scope)).hexdigest(),scope_count=len(scope),
            input_signature=input_signature,
            information_as_of=information_as_of,upper_report_period=upper_period.isoformat(),
            built_at=datetime.now(timezone.utc).isoformat(),report_rows=row_count,non_null_cells=non_null_cells,
            statement_scope='provider_default',source='tdx',price_basis='unadjusted_completed_close',
            financial_vintage='current_standard_snapshot_not_historical_pit')
        conn.execute('INSERT INTO stock_release VALUES (?)',(encoded(release).decode(),))
        conn.commit()
        if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('候选SQLite完整性失败')
    audit = [dict(period=p,field=f,zero=coverage[(p,f,'zero')],nonzero=coverage[(p,f,'nonzero')],missing=coverage[(p,f,'missing')])
             for p,f in sorted({(p,f) for p,f,_ in coverage})]
    return release, audit


def verify(path, scope):
    with snapshot(path) as (conn, release):
        if {r[0] for r in conn.execute('SELECT ticker FROM stock_company')} != {s['ticker'] for s in scope}:
            raise ValueError('候选范围验收失败')
        if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('候选完整性验收失败')
        invalid = ' OR '.join('"'+field+'" IN (\'NaN\',\'Infinity\',\'-Infinity\')' for field in COLUMNS)
        if conn.execute('SELECT 1 FROM stock_financials WHERE '+invalid+' LIMIT 1').fetchone():
            raise ValueError('候选含无效金额')
        return release


def check_pending(output, receipt_dir):
    pending = receipt_dir/'previous.pending'
    if pending.is_symlink() or (pending.exists() and (not output.exists() or not pending.samefile(output))):
        raise ValueError('上次个股切换中断，先核对 previous.pending 和当前发布')
    if pending.exists():
        pending.unlink()  # 上次只完成了在线文件的硬链接，尚未切换。


def publish(candidate, output, scope, receipt_dir):
    release = verify(candidate,scope)
    output.parent.mkdir(parents=True,exist_ok=True)
    if any(Path(str(output)+suffix).exists() for suffix in ('-wal','-journal')):
        raise ValueError('发布目标存在写日志，不能替换')
    check_pending(output, receipt_dir)
    previous = None
    if output.exists():
        with snapshot(output) as (_, old):
            if old['content_signature'] == release['content_signature']:
                return dict(status='unchanged',release_id=old['release_id'],snapshot_bytes=output.stat().st_size)
        previous = receipt_dir/'previous.pending'
        os.link(output,previous)
    try:
        os.replace(candidate,output)
        verify(output,scope)
        descriptor=os.open(output.parent,os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        if previous is not None:
            os.replace(previous,receipt_dir/'previous.sqlite')
    except BaseException:
        if previous is not None:
            if output.exists() and previous.samefile(output):
                previous.unlink()
            else:
                os.replace(previous,output)
        else:
            output.unlink(missing_ok=True)
        raise
    return dict(status='published',release_id=release['release_id'],snapshot_bytes=output.stat().st_size)


def input_signature(directory, scope, financial):
    h=hashlib.sha256(encoded(dict(metrics=catalog(),version=VERSION,scope=scope,financial=financial)))
    for name in ('companies.jsonl','industries.jsonl','fields.jsonl','records.jsonl','conflicts.jsonl','record_states.jsonl'):
        with (directory/name).open('rb') as stream:
            h.update(hashlib.file_digest(stream,'sha256').digest())
    backend=Path(__file__).resolve().parents[1]
    for relative in ('tools/publish_stock.py','tools/check_stock.py','api/stock.py','data_sources/stock/metrics.py','data_sources/stock/pages.py'):
        h.update((backend/relative).read_bytes())
    return h.hexdigest()


def run(database, native, output, binary, period=None, asof=None):
    if output.resolve() in (database.resolve(),native.resolve()):
        raise ValueError('个股投影不得覆盖主库或原生估值快照')
    asof = asof or datetime.now(timezone.utc)
    if asof.utcoffset() is None:
        raise ValueError('信息截止需要时区')
    day = asof.date()
    period = period or (quarter(day) if quarter(day) <= day else quarter(day,1))
    if period != quarter(period) or period > day:
        raise ValueError('报告期必须为截止前的季度末')
    receipt_dir = workspace_path('derived','stock')
    receipt_dir.mkdir(parents=True,exist_ok=True)
    locks = [workspace_path('derived','system-delivery',database.name+'.valuation.lock'),receipt_dir/'publish.lock']
    started = time.monotonic()
    with ExitStack() as stack:
        for p in locks:
            p.parent.mkdir(parents=True,exist_ok=True)
            lock = stack.enter_context(p.open('a'))
            fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        check_pending(output, receipt_dir)
        scope, financial = frozen_scope(native)
        with tempfile.TemporaryDirectory(prefix='candidate-',dir=receipt_dir) as temporary:
            root = Path(temporary)
            scope_file = root/'scope.json'
            scope_file.write_bytes(encoded(scope))
            directory, candidate = root/'inputs', root/'stock'/'stock.sqlite'
            candidate.parent.mkdir()
            command = [str(binary.resolve()),'export-financial-snapshot',str(database.resolve()),
                '--output',str(directory),'--scope-file',str(scope_file),'--fields',','.join(BASE_FIELDS),
                '--from',quarter(period,SUPPORT_QUARTERS).isoformat(),'--period',period.isoformat(),'--as-of',asof.isoformat()]
            completed = subprocess.run(command,check=True,capture_output=True,text=True,timeout=900)
            if completed.stderr:
                atomic_write(receipt_dir/'export.stderr.log',completed.stderr.encode())
            signature=input_signature(directory,scope,financial)
            if output.exists():
                with snapshot(output) as (conn,previous):
                    if previous.get('input_signature') == signature and conn.execute('PRAGMA quick_check').fetchone()[0] == 'ok':
                        result=dict(status='unchanged',release_id=previous['release_id'],scope_count=len(scope),
                                    snapshot_bytes=output.stat().st_size,seconds=round(time.monotonic()-started,3),
                                    source='same_consumed_inputs_and_runtime_no_network')
                        atomic_write(receipt_dir/'current.json',encoded(result)+b'\n')
                        return result
            release, coverage = build(directory,candidate,scope,financial,asof.isoformat(),period,signature)
            verified=subprocess.run([sys.executable,'-m','tools.check_stock','--workspace',str(root)],check=True,
                                    capture_output=True,text=True,timeout=600)
            api_validation=json.loads(verified.stdout)
            if api_validation['scope_count'] != len(scope) or api_validation['release_id'] != release['release_id']:
                raise ValueError('候选API验收范围或版本不一致')
            result = publish(candidate,output,scope,receipt_dir)
            result.update(scope_count=len(scope),report_rows=release['report_rows'],
                          seconds=round(time.monotonic()-started,3),standard_fields=len(BASE_FIELDS),
                          non_null_cells=release['non_null_cells'],source_export_bytes=sum(p.stat().st_size for p in directory.iterdir() if p.is_file()),
                          source='existing_local_standard_facts_no_network')
            atomic_write(receipt_dir/'coverage.json',encoded(coverage)+b'\n')
            atomic_write(receipt_dir/'api-validation.json',encoded(api_validation)+b'\n')
            atomic_write(receipt_dir/'current.json',encoded(result)+b'\n')
            return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database',type=Path,default=workspace_path('alphalake.duckdb'))
    parser.add_argument('--native',type=Path,default=workspace_path('valuation.sqlite'))
    parser.add_argument('--output',type=Path,default=workspace_path('stock','stock.sqlite'))
    parser.add_argument('--alphalake',type=Path,default=Path(__file__).resolve().parents[3]/'alphalake')
    parser.add_argument('--period',type=date.fromisoformat)
    parser.add_argument('--as-of',type=datetime.fromisoformat)
    args = parser.parse_args()
    try:
        result = run(args.database,args.native,args.output,args.alphalake,args.period,args.as_of)
    except (OSError,ValueError,sqlite3.Error,subprocess.SubprocessError) as error:
        parser.exit(1,str(error)+'\n')
    print(json.dumps(result,ensure_ascii=False))


if __name__ == '__main__':
    main()
