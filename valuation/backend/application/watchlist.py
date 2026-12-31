"""单用户自选。分组只存引用，不自动恢复已移除的证券。"""
from datetime import datetime
from fastapi import HTTPException

from application import market as market_data
from application.store import connect
from data_sources.stock import pages
from data_sources.valuation_results import read_dataset


def add(db, tickers, group=None):
    stamp = datetime.now(market_data.CNY_ZONE).isoformat(timespec='seconds')
    db.executemany('INSERT INTO watch_item(ticker,added_at) VALUES(?,?) ON CONFLICT DO NOTHING',
                   [(t, stamp) for t in tickers])
    if group is not None:
        db.executemany('INSERT INTO watch_member VALUES(?,?) ON CONFLICT DO NOTHING',
                       [(group, t) for t in tickers])


def listing():
    with connect() as db:
        groups = [dict(r) for r in db.execute('SELECT * FROM watch_group ORDER BY id')]
        items = {r['ticker']: dict(r, groups=[]) for r in db.execute(
            'SELECT * FROM watch_item ORDER BY added_at DESC,ticker')}
        for gid, ticker in db.execute('SELECT group_id,ticker FROM watch_member'):
            items[ticker]['groups'].append(gid)
    return dict(groups=groups, items=list(items.values()))


def prices(tickers, *, changes=False):
    day = datetime.now(market_data.CNY_ZONE).date().isoformat()
    start = market_data.lookback(day, 10) if changes else day
    body = market_data.market(day, tickers, start, start if changes else None)
    quotes = market_data.quotes(body)
    history = {r['day']: r['prices'] for r in body.get('history') or []}
    for t, q in quotes.items():
        if not q or not q.get('close') or q.get('price_date') not in history:
            continue
        old = history.get(market_data.lookback(q['price_date'], 1), {}).get(t)
        if old and old.get('close') and old['instrument_id'] == q['instrument_id']:
            q['change'] = float(q['close']) / float(old['close']) - 1
    return quotes


def facts(tickers):
    rows = {t: {} for t in tickers}
    warnings = []
    try:
        quotes = prices(tickers, changes=True)
    except HTTPException:
        quotes = {}
        warnings.append('本地行情暂不可读，保留自选和已有快照价格')
    for t, row in rows.items():
        q = quotes.get(t)
        if q:
            row.update(name=q['name'], price=q['close'], date=q['price_date'] if q['close'] else None,
                       currency=q['currency'], change=q.get('change'))
    try:
        with pages.snapshot() as (db, _):
            for r in db.execute("""SELECT c.ticker,c.name,c.industry,c.stock_price,c.quote_date,
                    c.latest_report_period,c.total_shares,f.net_income_parent_ttm,f.equity_parent,
                    f.gross_margin_ttm,f.revenue_quarter_yoy,f.net_income_parent_quarter_yoy
                    FROM stock_company c LEFT JOIN stock_financials f
                    ON c.ticker=f.ticker AND c.latest_report_period=f.report_period
                    WHERE c.ticker IN (""" + ','.join('?' for _ in tickers) + ')', tickers):
                row = rows[r['ticker']]
                row.update(stock=True, name=r['name'], industry=r['industry'], period=r['latest_report_period'],
                           revenue=r['revenue_quarter_yoy'], profit=r['net_income_parent_quarter_yoy'],
                           margin=r['gross_margin_ttm'], currency='CNY')
                if r['stock_price'] and (r['quote_date'] or '') > (row.get('date') or ''):
                    row.update(price=r['stock_price'], date=r['quote_date'], change=None)
                if row.get('price') and r['total_shares']:
                    value = float(row['price']) * float(r['total_shares'])
                    row['cap'] = value / 1e8
                    for key, field in [('pe','net_income_parent_ttm'), ('pb','equity_parent')]:
                        base = float(r[field] or 0)
                        if base > 0:
                            row[key] = value / base
    except pages.StockError:
        warnings.append('个股财务快照暂不可用')
    with connect() as db:
        current = db.execute('SELECT current FROM screen_selection').fetchone()
        if current and current[0]:
            data = read_dataset(db, current[0])[0]
            for r in data['rows']:
                if r['ticker'] in rows:
                    row = rows[r['ticker']]
                    comparable = (r.get('grade') in ('A', 'B') and r.get('close_date') == row.get('date')
                                  and r.get('close_cny') is not None and row.get('price') is not None
                                  and float(r['close_cny']) == float(row['price']))
                    row.update(value=r.get('condition_value_cny_per_share'), grade=r.get('grade'),
                               report=r.get('report_id'), compared_on=r.get('close_date'),
                               difference=r.get('descriptive_difference_pct') if comparable else None)
    return dict(rows=rows, warnings=warnings)
