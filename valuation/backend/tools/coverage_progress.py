"""只读复核批次断点。退出码 0 整批已验收，1 尚有工作，2 证据冲突。"""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime
import json
import re

from data_sources.operating_events import read_snapshot
from data_sources.paths import workspace_path
from data_sources.research_reports import IDENTIFIER, file_digest, read_report, verified_file
from data_sources.valuation_results import load_dataset, read_json
from tools.research_feedback import company_watch, watch_rows


def require(ok, message):
    if not ok:
        raise ValueError(message)


def registered(identifier, digest):
    report = read_report(identifier)
    require(file_digest(workspace_path('research', identifier, 'research.json')) == digest
            and report.status != 'archived', '登记版本不符')
    return report


def stage(folder, ticker, row, started):
    if isinstance(row, dict) and row.get('role') == 'outside':
        require(str(row.get('reason') or '').strip(), '范围外缺原因')
        return 'outside'
    if not (folder / 'decision.json').exists():
        require(row == '未交付' and not (folder / 'replay.json').exists()
                and not (folder / 'browser.json').exists(), '缺研究决策')
        return '研究'
    decision, _ = read_json(folder / 'decision.json')
    role = decision['role']
    require(role in ('story', 'diagnostic', 'pending') and decision['basis'].strip()
            and decision['summary'].strip() and (folder / 'draft.md').read_text().strip(), '底稿或决策不全')
    if role == 'story':
        digest = decision.get('packet_sha256', '')
        packet = read_snapshot(digest, ticker)
    if role != 'pending':
        if not (folder / 'replay.json').exists():
            require(row == '未交付' and not (folder / 'model-review.md').exists(), '缺计算收据')
            return '计算'
        replay, _ = read_json(folder / 'replay.json')
        require(replay['ticker'] == ticker and replay['run'] and replay['local_and_web'] is True
                and replay['rows'], '重放身份或结果不符')
        if not (folder / 'model-review.md').exists():
            require(row == '未交付', '缺作者复核')
            return '作者复核'
        require((folder / 'model-review.md').read_text().strip(), '复核为空')
    if row == '未交付':
        return '审稿登记'
    report = registered(row['report'], row['manifest'])
    require(report.tickers == [ticker] and report.published_at >= started and row['role'] == role
            and (role == 'pending' and not report.run_ids or
                 role != 'pending' and replay['run'] == row['run'] and row['run'] in report.run_ids)
            and (role != 'story' or report.status == 'complete'), '报告与本轮研究不符')
    if role == 'story':
        require(packet['operating']['latest'] == str(report.financial_period), '冻结事实基期不符')
        if any(item.id == 'story-revision' for item in report.files):
            _, path = verified_file(report, 'story-revision')
            require(read_json(path)[0]['binding']['packet_sha256'] == digest, '研究与修订使用了不同事实')
    require(row['api'] == len(report.files), '附件验收数量不符')
    required = {'draft': 'draft.md', 'decision': 'decision.json'}
    if role != 'pending':
        required.update({'model-review': 'model-review.md', 'replay': 'replay.json'})
    require(required.keys() <= {f.id for f in report.files}, '缺本轮交接材料')
    company_watch(report)
    for item in report.files:
        if item.id == 'watch':
            continue
        verified_file(report, item.id)
        if item.id in required:
            require(file_digest(folder / required[item.id]) == item.sha256, '交接材料已变更')
    if not (folder / 'browser.json').exists():
        return '页面验收'
    page, _ = read_json(folder / 'browser.json')
    require(page['t'] == ticker and page['report'] == report.id and page['widths']
            and page['images'] == sum(f.path.endswith('.png') for f in report.files), '页面验收不符')
    return role


def closing(folder, scope_hash, progress_hash, progress, started):
    receipt, _ = read_json(folder / 'delivery.json')
    require(receipt['scope_sha256'] == scope_hash and receipt['progress_sha256'] == progress_hash,
            '整批收据版本不符')
    report = registered(receipt['report'], receipt['manifest'])
    require(report.kind == 'narrative_batch' and report.status == 'complete' and report.published_at >= started
            and set(report.tickers) == set(progress) and len(report.tickers) == len(progress), '综述范围不符')
    verified_file(report, report.report_file)
    watch_rows(report, {t: r['report'] for t, r in progress.items() if r['role'] != 'outside'})
    _, matrix = verified_file(report, 'matrix')
    with matrix.open(encoding='utf-8-sig', newline='') as stream:
        table = list(csv.DictReader(stream))
    tickers = [r['证券'] for r in table]
    require(len(tickers) == len(progress) and set(tickers) == set(progress), '下载表范围不符')
    for r in table:
        record = progress[r['证券']]
        if record['role'] != 'outside':
            require(r['本次链接'] == '/research/' + record['report'], '下载表未关联本轮报告')
    data, _, digest = load_dataset(receipt['dataset'])
    require(receipt['dataset_sha256'] == digest and receipt['web_verified'] is True, '选股或网页验收不符')
    rows = {r['ticker']: r for r in data['rows']}
    require(rows.keys() == progress.keys() and len(rows) == len(data['rows']), '选股范围不符')
    for ticker, record in progress.items():
        row = rows[ticker]
        if record['role'] == 'outside':
            require(row['admission'] == 'outside_product_scope', ticker + ' 范围外状态不符')
        else:
            require(row['report_id'] == record['report'] and row.get('run_id') == record.get('run')
                    and row['mode'] == record['role'], ticker + ' 选股引用不符')


def inspect(batch):
    require(re.fullmatch(IDENTIFIER, batch), '无效批次')
    folder = workspace_path('derived', batch)
    scope, scope_hash = read_json(folder / 'scope.json')
    progress, progress_hash = read_json(folder / 'progress.json')
    source = workspace_path(scope['scope_source']).resolve()
    require(source.is_relative_to(workspace_path().resolve()), '名单路径越界')
    original, digest = read_json(source)
    tickers = [x['ticker'] for x in scope['companies']]
    require(scope['batch'] == batch and digest == scope['scope_sha256'] and tickers
            and all(re.fullmatch(r'(SHSE|SZSE):[0-9]{6}', t) for t in tickers)
            and len({t[-6:] for t in tickers}) == len(tickers) == len(original)
            and set(tickers) == {x['ticker'] for x in original} == set(progress), '冻结名单或进度分母不符')
    started = datetime.fromisoformat(scope['at'])
    counts, queues, errors = Counter(), defaultdict(list), {}
    for ticker in tickers:
        try:
            state = stage(folder / ticker[-6:], ticker, progress[ticker], started)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            errors[ticker] = str(exc)
            state = '核对证据'
        counts[state] += 1
        if state not in ('story', 'diagnostic', 'pending', 'outside'):
            queues[state].append(ticker)
    actions = [k for k in ('页面验收', '审稿登记', '作者复核', '计算', '研究', '核对证据') if queues.get(k)]
    if not actions:
        if not (folder / 'delivery.json').exists():
            actions.append('汇总及验收')
        else:
            closing(folder, scope_hash, progress_hash, progress, started)
    return dict(batch=batch, total=len(tickers), counts=counts, complete=not actions,
                next_actions=actions, queues=queues, errors=errors,
                scope_sha256=scope_hash, progress_sha256=progress_hash)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('batch')
    try:
        result = inspect(parser.parse_args().batch)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        result = dict(complete=False, errors={'batch': str(exc)})
    print(json.dumps(result, ensure_ascii=False))
    return 2 if result['errors'] else int(not result['complete'])


if __name__ == '__main__':
    raise SystemExit(main())
