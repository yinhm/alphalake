"""生成组合体检取证包。仅限所有者在本机执行，私有输出不进研究发布目录。"""

import argparse
import os
import stat
import tempfile
from pathlib import Path

from fastapi import HTTPException

from application import portfolio as p
from application import portfolio_analysis as analysis
from application import portfolio_returns as returns
from application.store import connect, database_path


def review(pid, day, start=None, window=60):
    path = database_path().lstat()
    if path.st_uid != os.geteuid() or path.st_mode & 0o077 or not stat.S_ISREG(path.st_mode):
        raise ValueError('需要所有者权限及受限的本机用户库')
    owner = 'local'
    with connect() as db:
        catalog = p.catalog(db, owner)
        if not pid:
            if len(catalog['portfolios']) != 1:
                raise ValueError('请用 --portfolio 指定唯一的组合 ID')
            pid = catalog['portfolios'][0]['id']
        day = day or catalog['today']
        p.require(db, owner, pid)
    v = p.view(owner, pid, day)
    result = {
        k: v[k]
        for k in (
            'pricing_date',
            'issuers',
            'securities',
            'decisions',
            'targets',
            'limits',
            'events',
            'research',
            'top5',
            'markets',
            'cash',
            'batch',
            'comparable',
            'fund_weight',
            'daily',
            'digest',
        )
    }
    result['portfolio_id'] = pid
    result['start'] = start
    result['issues'] = [
        dict(ticker=x['ticker'], issue=x['issue'], date=x.get('price_date'))
        for x in v['lines']
        if x['issue'] or x.get('price_status') == 'last_available'
    ]
    result['missing_accounts'] = len(v['missing'])
    symbols = {x['symbol'] for x in v['lines'] if x['issuer']}
    since = p.lookback(day, 365)
    first = p.lookback(day, window * 2 + 40)
    if symbols and (window * 2 + 41) * (len(symbols) + 2) <= 120000:
        body = p.market(day, symbols, min(first, since), first, fundamentals=True)
        try:
            result['risk'] = analysis.risk(v, body, window, 'issuer')
        except HTTPException as e:
            result['risk_gap'] = e.detail
    else:
        body = p.market(day, symbols, since, fundamentals=True) if symbols else {}
        result['risk_gap'] = '无证券或超过历史查询容量'
    result['fundamentals'] = analysis.fundamentals(
        v, dict(reports=body.get('reports'), actions=[x for x in body.get('actions') or [] if x['action_date'] > since])
    )
    if start:
        try:
            perf = returns.performance(owner, pid, returns.Period(start=start, day=day), save=False)
            perf['gaps'] = [x['day'] for x in perf.pop('points') if x['issues']]
            if perf['attribution']:
                perf['attribution'].pop('curve')
            result['performance'] = perf
        except HTTPException as e:
            result['performance_gap'] = e.detail
    if v['digest'] != p.view(owner, pid, day)['digest']:
        raise ValueError('组合在取证中已变化，请重新读取')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--portfolio')
    parser.add_argument('--day')
    parser.add_argument('--start')
    parser.add_argument('--window', choices=[60, 120, 250], type=int, default=60)
    parser.add_argument('--list', action='store_true')
    args = parser.parse_args()
    if args.list:
        with connect() as db:
            print(p.dump(p.catalog(db, 'local')))
        return
    data = review(args.portfolio, args.day, args.start, args.window)
    parent = p.workspace_path('portfolio', 'reviews')
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=data['pricing_date'] + '-', dir=parent))
    (folder / 'evidence.json').write_text(p.dump(data) + '\n', encoding='utf-8')
    print(folder.relative_to(p.workspace_path()))


if __name__ == '__main__':
    os.umask(0o077)
    main()
