"""定位公司原文和研究版本，验证并登记正式交付，不执行估值或复制源 PDF。"""
import argparse
from datetime import datetime
import json
from pathlib import Path

from data_sources.cninfo_documents import read_reference
from data_sources.operating_events import calendar, frozen_basis, record_event
from data_sources.paths import workspace_path
from data_sources.research_reports import catalog, publish, read_report, verified_file
from data_sources.stock.pages import TICKER
from data_sources.valuation_results import load_dataset, registry


def sources(ticker, filing_id, period=None):
    """只给原文位置和经营日历。旧研究观点与估值不进入作者材料。"""
    from tools.valuation_results import registered_json

    if not filing_id:
        raise ValueError('未关联原文研究，请核对登记范围或指定 --filing-id')
    filing = read_report(filing_id)
    if (filing.tickers != [ticker] or filing.status != 'complete' or not filing.financial_period
            or (period and str(filing.financial_period) != period)):
        raise ValueError('原文研究的证券、状态或基期不符')
    evidence, entry = registered_json(filing, 'evidence')
    if evidence['ticker'] != ticker or not isinstance(evidence['documents'], dict) or not evidence['documents']:
        raise ValueError('原文索引证券不符或缺少文件')
    documents = {}
    for key, doc in evidence['documents'].items():
        if not isinstance(doc['title'], str) or not doc['title'].strip():
            raise ValueError('缺原文标题：' + key)
        record = read_reference(doc['url'], doc['sha256'])
        if not record or record['local_path'] != doc['path'] or record['sha256'] != doc['sha256']:
            raise ValueError('原文归档与登记不符：' + key)
        pages = doc['pages']
        if (not isinstance(pages, list) or not pages or type(doc['page_count']) is not int
                or not all(type(p) is int and 1 <= p <= doc['page_count'] for p in pages)):
            raise ValueError('原文页码超出登记范围：' + key)
        documents[key] = dict(title=doc['title'], pages=pages, page_count=doc['page_count'],
                              url=record['url'], path=record['local_path'], sha256=record['sha256'],
                              fetched_at=record['fetched_at'])
    return dict(filing_id=filing.id, financial_period=str(filing.financial_period),
                information_as_of=filing.information_as_of.isoformat() if filing.information_as_of else None,
                evidence_sha256=entry.sha256, documents=documents,
                operating_calendar=calendar(ticker, str(filing.financial_period), filing.information_as_of))


def packet(ticker, filing, period=None):
    from tools.operating_bridge import review

    origin = sources(ticker, filing, period)
    facts = review(ticker)
    if (origin['financial_period'] != facts['latest'] or origin['operating_calendar'] != facts['operating_calendar']
            or not origin['information_as_of']
            or datetime.fromisoformat(origin['information_as_of']) > datetime.fromisoformat(facts['information_as_of'])):
        raise ValueError('财报定位与经营底稿期间、截止或事件范围不一致')
    return dict(documents=origin['documents'], operating=facts)


def history(tickers, dataset, rows):
    companies = {}
    keys = ('report_id', 'run_id', 'mode', 'admission', 'financial_period')
    for ticker in tickers:
        row = rows.get(ticker)
        screen = {k: row.get(k) for k in keys} if row else None
        companies[ticker] = dict(screen=screen, reports=[])
    page = catalog(query=tickers[0] if len(tickers) == 1 else '', limit=None)
    for item in page['reports']:
        if len(item['tickers']) != 1 or item['kind'] in ('narrative_batch', 'quarterly_review'):
            continue
        ticker = item['tickers'][0]
        if ticker not in companies:
            continue
        report = read_report(item['id'])
        if report.tickers != [ticker]:
            raise ValueError('查询期间证券发生变化')
        hashes = {f.id: f.sha256 for f in report.files if f.id in ('main-request', 'main-result')}
        companies[ticker]['reports'].append(dict(
            report.model_dump(mode='json', exclude={'files', 'summary', 'title', 'limitations', 'tickers', 'contract'}),
            registered_hashes=hashes))
    return dict(dataset=dataset, companies=companies, catalog_issues=page['issues'])


def lookup(args):
    tickers = set(args.tickers)
    if not all(TICKER.fullmatch(t) for t in tickers) or len(tickers) != len(args.tickers):
        raise ValueError('请提供不重复的规范沪深证券 ID')
    if args.filing_id and len(tickers) != 1:
        raise ValueError('--filing-id 仅供单家公司使用')
    dataset = None if args.filing_id else args.dataset or registry()['current']
    rows = {}
    if dataset:
        for row in load_dataset(dataset)[0]['rows']:
            ticker = row['ticker']
            if ticker in tickers:
                if ticker in rows:
                    raise ValueError('选股证券重复：' + ticker)
                rows[ticker] = row
    if args.command == 'history':
        return history(args.tickers, dataset, rows)
    companies, errors = {}, {}
    for ticker in args.tickers:
        row = rows.get(ticker, {})
        try:
            filing = args.filing_id or (row.get('research') or {}).get('filing_id')
            if args.command == 'freeze':
                body = packet(ticker, filing, row.get('financial_period'))
                path, digest = frozen_basis(body, create=True)
                companies[ticker] = dict(path=path.relative_to(workspace_path()).as_posix(), sha256=digest)
            else:
                companies[ticker] = sources(ticker, filing, row.get('financial_period'))
        except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
            errors[ticker] = str(exc)
    return dict(dataset=dataset, companies=companies, errors=errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    create = commands.add_parser('publish')
    create.add_argument('directory', type=Path)
    create.add_argument('--metadata', type=Path, required=True)
    validate = commands.add_parser('validate')
    validate.add_argument('directory', type=Path)
    event = commands.add_parser('record-event', help='登记已核实的经营日历及原始公告网页')
    event.add_argument('metadata', type=Path)
    event.add_argument('--source', type=Path, required=True)
    for name, help_text in [('sources', '核验巨潮原文位置，不输出旧研判及估值'),
                            ('freeze', '冻结财报定位、经营日历与财务底稿，供独立作者共用'),
                            ('history', '查单公司报告、登记哈希和选股引用，不自动选版')]:
        command = commands.add_parser(name, help=help_text, description=help_text)
        command.add_argument('tickers', nargs='+', metavar='TICKER')
        options = command.add_mutually_exclusive_group()
        options.add_argument('--dataset', help='选股批次 ID，默认当前批次')
        if name != 'history':
            options.add_argument('--filing-id', help='直接指定单公司原文研究 ID，独立于选股批次')
    parser.set_defaults(filing_id=None)
    args = parser.parse_args()
    try:
        if args.command == 'record-event':
            row = record_event(json.loads(args.metadata.read_text()), args.source.read_bytes())
            print(json.dumps(row, ensure_ascii=False))
            return
        if args.command in ('sources', 'freeze', 'history'):
            result = lookup(args)
            print(json.dumps(result, ensure_ascii=False))
            if result.get('errors') or result.get('catalog_issues'):
                parser.exit(1)
            return
        if args.command == 'publish':
            report = publish(args.directory, json.loads(args.metadata.read_text()))
        else:
            if args.directory.resolve() != workspace_path('research', args.directory.name).resolve():
                raise ValueError('canonical research directory required')
            report = read_report(args.directory.name)
            for entry in report.files:
                verified_file(report, entry.id)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        parser.exit(1, str(exc) + '\n')
    print(json.dumps(dict(contract=report.contract, id=report.id, status='published' if args.command == 'publish'
                          else 'verified', files=len(report.files), url='/research/' + report.id), ensure_ascii=False))


if __name__ == '__main__':
    main()
