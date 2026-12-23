"""匿名三季报滚动复验与已登记经营主张的披露复核。"""
import argparse
import csv
import hashlib
import json
import math
from datetime import date, datetime, timezone
from pathlib import Path
from statistics import mean, median

from data_sources.paths import workspace_path
from data_sources.research_reports import read_report, verified_file
from data_sources.stock.metrics import quarter
from data_sources.stock.pages import METRICS as STOCK_METRICS, point_state, snapshot
from data_sources.valuation_results import load_dataset

FIELDS = ('revenue', 'operating_profit', 'operating_cash_flow', 'capital_expenditure_cash')
METRICS = ('growth', 'margin', 'cash', 'capex')
YEARS = (2023, 2024, 2025)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def save(path, content):
    with path.open('x', encoding='utf8') as stream:
        json.dump(content, stream, ensure_ascii=False, indent=2, allow_nan=False)
    return digest(path.read_bytes())


def checked(path, expected):
    data = path.read_bytes()
    if digest(data) != expected:
        raise ValueError(f'冻结资料发生变化 {path.name}')
    return json.loads(data)


def sample(rows, seed):
    if len(rows) != 500 or len({r['ticker'] for r in rows}) != 500:
        raise ValueError('固定池身份不完整')
    selected = {}
    for pool, size, dev in [('core', 24, 16), ('expansion', 6, 4)]:
        names = sorted((r['ticker'] for r in rows if r['pool'] == pool),
                       key=lambda t: digest(f'{seed}/{t}'.encode()))
        if len(names) != size * 500 // 30:
            raise ValueError('固定池分层不符')
        selected.update({t: 'dev' if i < dev else 'holdout' for i, t in enumerate(names[:size])})
    return selected


def ratio(n, d):
    return None if n is None or d is None or d <= 0 else 100 * n / d


def history(conn, ticker, start, end):
    cols = {m.id+'_'+b: m.column(b) for b in ('ttm', 'quarter') for m in STOCK_METRICS if m.id in FIELDS}
    data = {}
    for record in conn.execute(f"""SELECT report_period,status_json,{','.join(cols.values())}
        FROM stock_financials WHERE ticker=? AND report_period BETWEEN ? AND ?
        AND substr(report_period,6)='09-30'""", (ticker, f'{start}-09-30', f'{end}-09-30')):
        row = dict(record)
        states = json.loads(row['status_json'])
        data[int(row['report_period'][:4])] = {
            name: float(row[col]) for name, col in cols.items() if point_state(row, col, states) in ('derived', 'reported')
            and col not in states.get('quarter_difference_conflict', [])}
    return data


def values(data, year, basis='ttm'):
    rev, *flows = [data.get(year, {}).get(f'{f}_{basis}') for f in FIELDS]
    base = data.get(year-1, {}).get('revenue_' + basis)
    growth = ratio(rev, base)
    return [None if growth is None else growth-100, *(ratio(x, rev) for x in flows)]


def prepare(root, seed):
    pointer = json.loads(workspace_path('derived/coverage-universe/current.json').read_text())
    rows = checked(workspace_path(pointer['coverage_file']), pointer['coverage_sha256'])['formal']
    selected = sample(rows, seed)
    sectors = {r['ticker']: r['sw1'] for r in rows}
    plan = dict(seed=seed, coverage=pointer['coverage_sha256'], split=selected, keys={}, files={},
                created=datetime.now(timezone.utc).isoformat(), metrics=METRICS,
                protocol='每股三次下一年Q3 TTM。四项分别比较同格MAE、绝对误差中位数、预测减实际、严格胜数。'
                         '收入零增长及其他比率持平为主基准，另比最近值、完整三期中位数。'
                         '保留缺项，不调参。先封全部初稿，再看开发组，复验组仅揭示一次。'
                         '当期成分及后取修订数据，仅简化回溯。')
    root.mkdir(parents=True, exist_ok=False)
    with snapshot() as (conn, release):
        plan['release'] = release['release_id']
        for i, year in enumerate(YEARS):
            pack = {}
            for ticker, group in selected.items():
                key = digest(f'{ticker}/{year}/{seed}'.encode())[:10]
                plan['keys'][key] = [ticker, year, group]
                data = history(conn, ticker, year-3, year)
                pack[key] = [sectors[ticker], *[[None if x is None else round(x, 2) for x in values(data, y, b)]
                             for y, b in [(year-2, 'ttm'), (year-1, 'ttm'), (year, 'ttm'), (year, 'quarter')]]]
            name = f'pack{i}.json'
            plan['files'][name] = save(root/name, dict(sorted(pack.items())))
    print(save(root/'plan.json', plan))


def forecasts(pack, rows):
    if set(rows) != set(pack):
        raise ValueError('预测范围变化')
    for key, row in rows.items():
        if (not isinstance(row, list) or len(row) != 5 or not isinstance(row[-1], str)
                or not row[-1].strip() or any(x is not None and
                (type(x) not in (int, float) or not math.isfinite(x)) for x in row[:4])):
            raise ValueError(f'预测或依据无效 {key}')
    return rows


def inputs(root, plan):
    packs = [checked(root/f, h) for f, h in plan['files'].items()]
    if set().union(*packs) != set(plan['keys']) or sum(map(len, packs)) != 90:
        raise ValueError('匿名键缺失或重复')
    return packs


def freeze(root, plan_hash):
    plan = checked(root/'plan.json', plan_hash)
    predictions = {}
    for i, pack in enumerate(inputs(root, plan)):
        predictions.update(forecasts(pack, json.loads((root/f'draft{i}.json').read_bytes())))
    print(save(root/'locked.json', dict(plan=plan_hash, predictions=predictions,
                                        frozen=datetime.now(timezone.utc).isoformat())))


def stats(rows, field):
    delta = [r[field]-r['actual'] for r in rows]
    return dict(n=len(delta), mae=mean(map(abs, delta)), median=median(map(abs, delta)), bias=mean(delta))


def compare(rows, candidate, reference):
    eligible = [r for r in rows if r['actual'] is not None and r[reference] is not None]
    pairs = [r for r in eligible if r[candidate] is not None]
    out = dict(eligible=len(eligible), n=len(pairs), passed=False)
    if not pairs:
        return out

    def gap(r):
        return abs(r[candidate]-r['actual']) - abs(r[reference]-r['actual'])

    companies = {r['ticker'] for r in pairs}
    worst = max((mean(gap(r) for r in pairs if r['ticker'] != t)
                 for t in companies if len(companies) > 1), default=None)
    by_year = {y: mean(gap(r) for r in pairs if r['origin'] == y) for y in {r['origin'] for r in pairs}}
    new, base = stats(pairs, candidate), stats(pairs, reference)
    wins = sum(gap(r) < 0 for r in pairs)
    passed = (len(eligible) == len(pairs) and wins*2 > len(pairs) and worst is not None and worst < 0
              and new['mae'] < base['mae'] and new['median'] < base['median'])
    return dict(out, forecast=new, benchmark=base, wins=wins, worst_excluding_company=worst,
                annual_mae_delta=by_year, companies=len(companies), passed=passed)


def summarize(rows):
    pairs = [('forecast', name) for name in ('flat', 'last', 'median3')]
    if rows and 'revised' in rows[0]:
        pairs.append(('revised', 'forecast'))
    return dict(total=len(rows), missing_actual=sum(r['actual'] is None for r in rows),
                abstain=sum(r['forecast'] is None for r in rows),
                comparisons={b: compare(rows, a, b) for a, b in pairs})


def challenge(root, dev_hash):
    dev = checked(root/'dev.json', dev_hash)
    lock = checked(root/'locked.json', dev['lock'])
    plan = checked(root/'plan.json', lock['plan'])
    p = lock['predictions']
    files = {}
    for i, pack in enumerate(inputs(root, plan)):
        name = f'challenge{i}.json'
        files[name] = save(root/name, {k: [v, p[k]] for k, v in pack.items() if plan['keys'][k][-1] == 'holdout'})
    print(save(root/'rule.json',dict(dev=dev_hash, files=files,
        decision='复验初稿相对主基准，同时独立试验对同稿做一次反方审阅。逐项同时要求同格MAE和绝对误差中位数下降、严格胜过半、逐公司剔除后平均改善仍在、无额外弃答，才列候选。公布分年反例，不再调参，不自动进模型。',
        challenge='增长反问零增长是否更可辩护，利润率区分单季与滚动口径，现金与资本支出对照滚动与单季，判断资金缺口是否有重复性。无证据不改。')))


def refreeze(root, rule):
    policy = checked(root/'rule.json', rule)
    revised = {}
    for i, (name, h) in enumerate(policy['files'].items()):
        pack = checked(root/name, h)
        revised.update(forecasts(pack, json.loads((root/f'revised{i}.json').read_bytes())))
    print(save(root/'second.json', dict(rule=rule, predictions=revised,
                                        frozen=datetime.now(timezone.utc).isoformat())))


def score(root, lock_hash, group, second=None):
    lock = checked(root/'locked.json', lock_hash)
    plan = checked(root/'plan.json', lock['plan'])
    pack = {k: v for p in inputs(root, plan) for k, v in p.items()}
    predictions = forecasts(pack, lock['predictions'])
    revised = {}
    if group == 'holdout':
        review = checked(root/'second.json', second)
        rule = review['rule']
        revised = forecasts({k for k, (_, _, g) in plan['keys'].items() if g == group}, review['predictions'])
        policy = checked(root/'rule.json', rule)
        dev = checked(root/'dev.json', policy['dev'])
        if dev['lock'] != lock_hash or not policy['decision'].strip():
            raise ValueError('开发结论未冻结')
    rows = []
    with snapshot(expected=plan['release']) as (conn, _):
        for key, (ticker, year, split) in plan['keys'].items():
            if split != group:
                continue
            actual = values(history(conn, ticker, year, year+1), year+1)
            for i, metric in enumerate(METRICS):
                series = [v[i] for v in pack[key][1:4]]
                rows.append(dict(key=key, ticker=ticker, origin=year, metric=metric,
                                 forecast=predictions[key][i], actual=actual[i],
                                 **({'revised': revised[key][i]} if revised else {}),
                                 flat=0 if i == 0 else series[-1], last=series[-1],
                                 median3=median(series) if None not in series else None))
    summary = {m: summarize([r for r in rows if r['metric'] == m]) for m in METRICS}
    if len(rows) != (240 if group == 'dev' else 120):
        raise ValueError('复验分母错误')
    print(save(root/f'{group}.json', dict(lock=lock_hash, second=second, summary=summary, rows=rows,
                                         scored=datetime.now(timezone.utc).isoformat())))


def remaining_growth(base, growth, actual, prior):
    """已过去的季度以合计额代入，增长均用小数。"""
    if None in (base, growth, actual, prior) or base <= 0 or base <= prior:
        return None
    return (base * (1 + growth) - actual) / (base - prior) - 1


def progress(report_id, period, output):
    """按原主请求和已披露季度核算剩余要求，季度不完整时保留缺项。"""
    report = read_report(report_id)
    item, path = verified_file(report, 'main-request')
    req = json.loads(path.read_bytes())['inputs']
    ticker = req['ticker']
    origin = report.financial_period
    if ticker not in report.tickers or not origin or period not in [quarter(origin, -n) for n in (1, 2, 3, 4)]:
        raise ValueError('须选择原报告首年内的季度末')
    if (req.get('period_date_10q') or req.get('period_date_10k')) != origin.isoformat():
        raise ValueError('报告与请求期间不符')
    base = req['prepared_ttm']['financials']['revenues'] * 1e6
    growth = req['valuation_assumptions']['annual_forecast'][0]['growth']
    if req['reporting_currency'] != 'CNY' or not all(math.isfinite(x) for x in (base, growth)):
        raise ValueError('仅支持人民币百万口径的显式首年路径')
    ends = [quarter(origin, -i) for i in range(1, 5) if quarter(origin, -i) <= period]
    prior = [quarter(end, 4) for end in ends]
    with snapshot() as (conn, release):
        rows = {r['report_period']: dict(r) for r in conn.execute(
            """SELECT report_period,revenue_ttm,revenue,status_json,artifact_sha256
               FROM stock_financials WHERE ticker=? AND report_period BETWEEN ? AND ?""",
            (ticker, prior[0].isoformat(), period.isoformat()))}

    def amount(end, col):
        row = rows.get(end.isoformat(), {})
        states = json.loads(row.get('status_json', '{}'))
        if point_state(row, col, states) in ('reported', 'derived') and col not in states.get('quarter_difference_conflict', []):
            return float(row[col])

    current = amount(origin, 'revenue_ttm')
    amounts = [amount(d, 'revenue') for d in ends+prior]
    result = dict(report=report_id, request=item.sha256, ticker=ticker, period=period.isoformat(),
                  release=release['release_id'], base_cny=base, first_growth=growth, remaining_growth=None,
                  artifacts={k: v['artifact_sha256'] for k, v in rows.items()},
                  quarterly_cny={d.isoformat(): v for d, v in zip(ends+prior, amounts)})
    if current is None or not math.isclose(current, base, rel_tol=1e-6):
        result['status'] = '原基期待核'
    elif len(ends) == 4:
        actual = amount(period, 'revenue_ttm')
        if actual is None or base <= 0:
            result['status'] = '目标滚动年缺项或基期不可比'
        else:
            result.update(status='首年到期', actual_growth=actual/base-1,
                          error_pp=100*(growth-(actual/base-1)))
    elif None in amounts:
        result['status'] = '季度缺项'
    else:
        need = remaining_growth(base, growth, sum(amounts[:len(ends)]), sum(amounts[len(ends):]))
        result.update(remaining_growth=need, status='余期条件' if need is not None else '基数不可比')
    print(save(output, result))


def target(label):
    if len(label) == 10 and label[4] == '-':
        end = date.fromisoformat(label)
        if end == quarter(end) and end.isoformat() == label:
            return label
    year = label.removeprefix('截至')[:4]
    if year.isdigit():
        if label in [year+s for s in ('年全年', '年报', '年末', '年第四季度')]:
            return year+'-12-31'
        if label in ['截至'+year+s for s in ('年9月30日的滚动十二个月', '年三季度的十二个月', '年三季度的滚动十二个月')]:
            return year+'-09-30'
        prefix = f'{year}年三季度末对比{int(year)-1}年三季度末'
        if label in (prefix, prefix+'，收入取各自滚动十二个月'):
            return year+'-09-30'
    raise ValueError(f'观察期须显式映射 {label}')


def adjudicate(version, review):
    if review is None:
        return '披露待核' if version else '等待披露'
    if not isinstance(review, dict) or not review.get('version'):
        raise ValueError('复核须绑定披露版本')
    if not version or review.get('version') != version:
        return '证据变化待复核'
    if review.get('decision') not in ('支持', '推翻', '不可比', '未披露'):
        raise ValueError('未知复核结论')
    for k in ('locator', 'reason', 'action', 'reviewer'):
        if not isinstance(review.get(k), str) or not review[k].strip():
            raise ValueError(f'缺少复核依据 {k}')
    if review['decision'] in ('支持', '推翻') and not (isinstance(review.get('actual'), str) and review['actual'].strip()):
        raise ValueError('缺实际值和单位')
    return review['decision']


WATCH_FIELDS = dict(metric='指标', period='观察期', source='来源', test='验证条件', consequence='处理')


def company_watch(report):
    _, evidence = verified_file(report, 'watch')
    claims = json.loads(evidence.read_bytes())
    if not isinstance(claims, list) or not claims:
        raise ValueError(report.id + ' 原始研究不符，观察项须为非空数组')
    seen = set()
    for claim in claims:
        if (not isinstance(claim, dict) or claim.keys() != WATCH_FIELDS.keys()
                or not all(isinstance(v, str) and v.strip() for v in claim.values())):
            raise ValueError(report.id + ' 观察项内容不全')
        target(claim['period'])
        key = tuple(claim[k] for k in WATCH_FIELDS)
        if key in seen:
            raise ValueError(report.id + ' 重复跟踪项')
        seen.add(key)
    return claims


def watch_rows(report, expected=None):
    """先核对登记，不读取行情、财务或预告。整批验收另要求逐项覆盖本轮公司。"""
    item, path = verified_file(report, 'watch')
    with path.open(encoding='utf-8-sig', newline='') as f:
        table = csv.DictReader(f)
        headers = table.fieldnames or []
        required = {'证券', '名称', '本次链接', *WATCH_FIELDS.values()}
        if not required.issubset(headers) or len(set(headers)) != len(headers):
            raise ValueError('观察清单列不完整或重复')
        rows = list(table)
    if not rows and expected != {}:
        raise ValueError('空清单')
    originals, pending = {}, {}
    for row in rows:
        if None in row or not all((row[k] or '').strip() for k in required):
            raise ValueError('观察清单缺内容或列错位')
        ticker = row['证券']
        identifier = row['本次链接'].removeprefix('/research/')
        if (row['本次链接'] != '/research/' + identifier or (report.tickers and ticker not in report.tickers)
                or (expected is not None and expected.get(ticker) != identifier)):
            raise ValueError(ticker + ' 观察清单未关联本轮报告')
        if ticker not in originals:
            source = read_report(identifier)
            if source.tickers != [ticker]:
                raise ValueError(ticker + ' 原始研究证券不符')
            originals[ticker] = (identifier, company_watch(source))
        source_id, claims = originals[ticker]
        claim = {k: row[label] for k, label in WATCH_FIELDS.items()}
        key = digest(json.dumps([item.sha256, ticker, claim]).encode())[:16]
        if key in pending:
            raise ValueError('重复跟踪项')
        if source_id != identifier or claim not in claims:
            raise ValueError(ticker + ' 跟踪清单与原始研究不符')
        claims.remove(claim)
        pending[key] = dict(ticker=ticker, name=row['名称'], source=identifier,
                            claim=claim, target=target(claim['period']))
    if expected is not None and (originals.keys() != expected.keys() or any(c for _, c in originals.values())):
        raise ValueError('观察清单遗漏公司或已登记观察项')
    return item, pending


def screen_rows(dataset):
    """按选股索引逐家公司取原件，其他公司的换稿不应使本公司的复核失效。"""
    from tools.valuation_results import digest_value

    data, _, signature = load_dataset(dataset)
    if data['dataset']['build_version'] != 'story-screen-v1':
        raise ValueError('仅支持已登记的公司故事批次')
    pending, seen = {}, set()
    for row in data['rows']:
        ticker, identifier = row['ticker'], row.get('report_id')
        if ticker in seen or not identifier or row.get('url') != '/research/' + identifier:
            raise ValueError(ticker + ' 选股证券重复或缺报告链接')
        seen.add(ticker)
        report = read_report(identifier)
        mode, run = row.get('mode'), row.get('run_id')
        renewal = row.get('renewal')
        if renewal is not None:
            if mode != 'story' or run != digest_value([ticker, renewal]):
                raise ValueError(ticker + ' 选股融资复核版本不符')
            run = renewal['previous_run']
        if (report.tickers != [ticker] or report.status == 'archived'
                or str(report.financial_period) != row['financial_period']
                or report.published_at != datetime.fromisoformat(row['research']['published_at'])
                or not (mode == 'pending' and not run and not report.run_ids
                        or mode in ('story', 'diagnostic') and run and run in report.run_ids)):
            raise ValueError(ticker + ' 选股与登记报告版本或运行不符')
        for claim in company_watch(report):
            key = digest(json.dumps([ticker, identifier, run, claim], sort_keys=True).encode())[:16]
            if key in pending:
                raise ValueError('重复跟踪项')
            pending[key] = dict(ticker=ticker, name=row['name'], source=identifier,
                                claim=claim, target=target(claim['period']))
    if not pending:
        raise ValueError('空清单')
    return signature, pending


def watch(report_id, output, reviews, screen=False):
    from tools.data_health import guidance

    if screen:
        signature, pending = screen_rows(report_id)
        source = dict(dataset=report_id, dataset_sha256=signature,
                      watch_sha256=digest(json.dumps(pending, sort_keys=True).encode()))
    else:
        item, pending = watch_rows(read_report(report_id))
        source = dict(source=report_id, watch_sha256=item.sha256)
    if not isinstance(reviews, dict):
        raise ValueError('复核须按登记键提交')
    periods = {row['target'] for row in pending.values()}
    notices = {p: guidance(p) for p in periods if p.endswith('-12-31')}
    result = {}
    with snapshot() as (conn, release):
        for key, row in pending.items():
            ticker, period = row['ticker'], row['target']
            year = int(period[:4])
            records = [dict(r) for r in conn.execute("""SELECT report_period,artifact_sha256,
                       available_at,source_record_id FROM stock_financials WHERE ticker=?
                       AND report_period BETWEEN ? AND ? ORDER BY report_period""",
                       (ticker, f'{year-2}-09-30', period))]
            version = None
            if records and records[-1]['report_period'] == period and records[-1]['artifact_sha256']:
                version = digest(json.dumps([key, release['metrics_version'], records]).encode())
            notice = notices.get(period, {})
            review = reviews.get(key)
            result[key] = dict(**row,
                               notice=notice.get('notices', {}).get(ticker),
                               guidance=notice.get('signatures', {}).get(ticker), version=version,
                               disclosure=records[-1] if version else None,
                               status=adjudicate(version, review), review=review)
    if set(reviews)-set(result):
        raise ValueError('未知复核项')
    print(save(output, dict(**source, release=release['release_id'],
                            as_of=release['information_as_of'], checked_at=datetime.now(timezone.utc).isoformat(),
                            guidance={p: {k: x[k] for k in ('latest','stale','scope')} for p,x in notices.items()},
                            rows=result)))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(required=True)
    for name, func, args in (
        ('prepare', prepare, ('root', 'seed')), ('freeze', freeze, ('root', 'plan_hash')),
        ('dev', lambda root, lock: score(root, lock, 'dev'), ('root', 'lock')),
        ('challenge', challenge, ('root', 'dev_hash')), ('refreeze', refreeze, ('root', 'rule')),
        ('holdout', lambda root, lock, second: score(root, lock, 'holdout', second), ('root', 'lock', 'second')),
        ('progress', progress, ('report_id', 'period', 'output')),
        ('watch', watch, ('report_id', 'output'))):
        cmd = sub.add_parser(name)
        cmd.set_defaults(func=func)
        for arg in args:
            cmd.add_argument(arg, type={'period': date.fromisoformat, 'root': Path, 'output': Path}.get(arg, str))
        if name == 'watch':
            cmd.add_argument('--screen', action='store_true', help='首个参数改传已登记的选股批次 ID，按逐股报告取观察项')
            cmd.add_argument('--reviews', type=lambda p: json.loads(Path(p).read_bytes()), default={})
    kwargs = vars(cli.parse_args())
    kwargs.pop('func')(**kwargs)


if __name__ == '__main__':
    main()
