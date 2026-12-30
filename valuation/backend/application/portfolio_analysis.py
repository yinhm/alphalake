"""组合贡献按期初净值链接。交易按实际成交，转仓按当日收盘在账户间对消。"""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal as D
from math import sqrt
from statistics import correlation, covariance, mean, stdev

from application import ledger
from application import portfolio as p


def marks(row, books, ids):
    positions = {}
    for aid in ids:
        for s, pos in books[aid]['positions'].items():
            positions[aid, s] = D(row['prices'][s]['close']) * int(pos['shares'])
        for ccy, amount in books[aid]['cash'].items():
            positions[aid, 'cash:' + ccy] = D(amount)
    return positions


def ccy(s):
    return s[5:] if s.startswith('cash:') else ledger.native(s)


def parts(before, after, row, old, events, ids):
    from application.portfolio_returns import rate

    result = defaultdict(D)
    for aid, s in sorted(before.keys() | after.keys()):
        a, b = before.get((aid, s), D(0)), after.get((aid, s), D(0))
        if (a or b) and ccy(s) == 'HKD' and not rate(row, 'HKD'):
            return None
        if a and ccy(s) == 'HKD':
            result[aid, s, '汇兑'] += a * (rate(row, 'HKD') - rate(old, 'HKD'))
        if not s.startswith('cash:') and a != b:
            result[aid, s, '价差'] += (b - a) * rate(row, ccy(s))
    for e in events:
        aid, kind = e['account_id'], e['kind']
        if aid not in ids:
            continue
        s = e.get('symbol') or 'cash:' + e['currency']
        currency = e.get('currency') or ccy(s)
        fx = rate(row, currency)
        if not fx:
            return None
        fee = D(e['fee']) + D(e.get('tax', 0))
        if fee:
            result[aid, s, '税费'] -= fee * fx
        if kind in ('buy', 'sell'):
            result[aid, s, '价差'] += (D(e['cash_delta']) + fee) * fx
        elif kind == 'transfer':
            close = row['prices'].get(s, {}).get('close')
            if not close:
                return None
            amount = D(close) * e['shares'] * fx
            result[aid, s, '价差'] += amount
            result[e['target_id'], s, '价差'] -= amount
        elif kind == 'dividend':
            result[aid, s, '分红'] += D(e['amount']) * fx
        elif kind == 'fx':
            other = rate(row, 'HKD' if currency == 'CNY' else 'CNY')
            if not other:
                return None
            result[aid, s, '换汇'] += D(e['received']) * other - D(e['amount']) * fx
    return result


def attribute(history, daily, prices, names, profit, twr):
    if len(daily) != len(history) - 1 or profit is None or twr is None or any(x is None for x in daily):
        return None
    quotes = p.quotes(dict(prices=prices))
    totals = defaultdict(lambda: [D(0), D(0)])
    curve = []
    cumulative = defaultdict(D)
    for row, (breakdown, factor) in zip(history[1:], daily):
        for key, money in breakdown.items():
            if not money:
                continue
            points = money * factor
            totals[key][0] += money
            totals[key][1] += points
            cumulative[key[2]] += points
        curve.append(dict(day=row['day'], **{k: float(v) for k, v in cumulative.items()}))
    if (
        p.money(sum((a for a, _ in totals.values()), D(0))) != profit
        or p.money(sum(cumulative.values(), D(0))) != twr
    ):
        return None
    rows = []
    for (aid, s, k), (amount, points) in totals.items():
        q = quotes.get(s) or {}
        cash = s.startswith('cash:')
        code = s
        issuer = 'company:' + str(q['company_id']) if q.get('company_id') else code
        market = '现金' if cash else '港股' if s.endswith('.HK') else 'A股'
        rows.append(
            dict(
                account=names[aid],
                ticker=code,
                name=q.get('name') or code,
                market=market,
                issuer=issuer,
                kind=k,
                amount=float(amount),
                points=float(points),
            )
        )
    return dict(rows=rows, curve=curve)


def stages(points):
    last = date.fromisoformat(points[-1]['day'])
    dates = {
        '当日': last - timedelta(days=1),
        '本周': last - timedelta(days=last.weekday() + 1),
        '本月': last.replace(day=1) - timedelta(days=1),
        '今年': last.replace(month=1, day=1) - timedelta(days=1),
    }
    for n in (1, 3, 6, 12):
        y, m = divmod(last.year * 12 + last.month - 1 - n, 12)
        if y > 0:
            d = date(y, m + 1, 1) + timedelta(days=last.day - 1)
            dates[f'近{n}月'] = d if d.month == m + 1 else d.replace(day=1) - timedelta(days=1)
    byday = {r['day']: r for r in points}
    end = points[-1]['nav']
    return [
        dict(
            label=k,
            start=d.isoformat(),
            value=p.money((D(end) / D(start) - 1) * 100) if end and start and D(start) else None,
        )
        for k, d in dates.items()
        for start in [byday.get(d.isoformat(), {}).get('nav')]
    ]


def statistics(points, rf, blend, keys=('sh000300','hkHSI')):
    if not points or points[0]['day'] < '0002-01-01':
        return None
    peak = last_close = 1.
    peak_day = points[0]['day']
    low = duration = 0
    monthly = defaultdict(float)
    returns = []
    for i, r in enumerate(points):
        if r['nav'] is None:
            return None
        nav = float(r['nav'])
        if nav >= peak:
            peak, peak_day = nav, r['day']
        r['drawdown'] = 100 * (nav / peak - 1)
        low = min(low, r['drawdown'])
        duration = max(duration, (date.fromisoformat(r['day']) - date.fromisoformat(peak_day)).days)
        if blend and all(r[k] is not None or not w for k, w in zip(keys, blend)):
            r['blend'] = sum(float(r[k] or 0) * w / 10000 for k, w in zip(keys, blend))
        if i:
            prev = float(points[i - 1]['nav'])
            if not prev:
                return None
            month = r['day'][:7]
            monthly[month] = (1 + monthly[month]) * nav / prev - 1
            if r['session']:
                returns.append(nav / last_close - 1)
                last_close = nav
    vol = stdev(returns) * sqrt(252) if len(returns) >= 60 else None
    return dict(
        stages=stages(points),
        drawdown=low,
        duration=duration,
        current=points[-1]['drawdown'],
        monthly={k: 100 * v for k, v in monthly.items()},
        sessions=len(returns),
        volatility=None if vol is None else 100 * vol,
        downside=100 * sqrt(252 * mean(min(0, x) ** 2 for x in returns)) if vol is not None else None,
        sharpe=(mean(returns) * 252 - rf / 10000) / vol
        if vol and len(returns) >= 120 and rf is not None
        else None,
    )


def risk(view, body, window, mode):
    """固定当前权重的历史情景。只取各地同步开市区间，跳过公司行动及缺价。"""
    if not view['total'] or not D(view['total']):
        p.fail('完整计价且有资产后才可分析风险')
    cash = {'cash:HKD', 'cash:CNY'}
    groups = defaultdict(list)
    instruments = {}
    for r in view['lines']:
        s = r['symbol'] if r['issuer'] else r['ticker']
        if D(r['quantity']):
            key = r['issuer'] if mode == 'issuer' and r['issuer'] else r['ticker']
            groups[key].append(r)
            instruments[s] = r.get('instrument_id')
    if not instruments.keys() - cash:
        p.fail('没有证券持仓')
    if len(groups) > 100:
        p.fail('相关矩阵最多展示 100 组持仓')
    actions = {
        x['action_date']
        for x in body.get('actions') or []
        if x['symbol'] in instruments and (p.check_shares(x) or x['action_type'] == 'distribution')
    }
    amounts = {s: sum(D(r['value']) for r in rows) for s, rows in groups.items()}
    keys = sorted(groups, key=amounts.get, reverse=True)
    weights = [float(amounts[k] / sum(amounts.values())) for k in keys]
    observations = []
    previous = None
    for row in body['history'] or []:
        prices = row['prices']

        def mark(s, row=row, prices=prices):
            fx = 1 if ccy(s) == 'CNY' else row['fx']
            if s in cash:
                return fx
            q = prices.get(s)
            if q and q['instrument_id'] == instruments[s] and q.get('tradeday') and q['close'] and fx:
                return D(q['close']) * D(fx)

        if not any(q.get('tradeday') for q in prices.values()):
            if row['day'] in actions:
                previous = None
            continue
        marks = {s: mark(s) for s in instruments}
        if not all(marks.values()):
            previous = None
            continue
        if previous and row['day'] not in actions:
            changes = {s: D(v) / D(previous[s]) - 1 for s, v in marks.items()}
            returns = [
                float(sum(D(r['value']) * changes[r.get('symbol') or r['ticker']] for r in groups[k]) / amounts[k])
                for k in keys
            ]
            observations.append((row['day'], returns))
        previous = marks
    observations = observations[-window:]
    n = len(observations)
    out = dict(
        count=n,
        window=window,
        start=observations[0][0] if n else None,
        end=observations[-1][0] if n else None,
        effective=1 / sum(w * w for w in weights),
        rows=[],
        pairs=[],
    )
    if n < 30:
        return out
    returns = list(zip(*(r for _, r in observations)))
    portfolio = [sum(x * w for x, w in zip(r, weights)) for _, r in observations]
    pressure = [i for i in sorted(range(n), key=portfolio.__getitem__) if portfolio[i] < 0][: n // 5]
    calm = sorted(set(range(n)) - set(pressure))
    variance = stdev(portfolio) ** 2
    loss = sum(portfolio[i] for i in pressure)
    for j, k in enumerate(keys):
        series = returns[j]
        w = weights[j]
        out['rows'].append(
            dict(
                key=k,
                name=groups[k][0]['name'],
                weight=100 * w,
                vol=100 * stdev(series) * sqrt(252) if n >= 60 else None,
                risk=100 * w * covariance(series, portfolio) / variance if variance else None,
                stress=100 * w * sum(series[i] for i in pressure) / loss if len(pressure) >= 5 else None,
            )
        )

    def corr(x, y, idx):
        a = [x[i] for i in idx]
        b = [y[i] for i in idx]
        return correlation(a, b) if len(a) >= 5 and max(a) > min(a) and max(b) > min(b) else None

    out.update(
        pressure=len(pressure),
        vol=100 * sqrt(252 * variance) if n >= 60 else None,
        loss=100 * loss / len(pressure) if len(pressure) >= 5 else None,
    )
    for label, idx in [('full', range(n)), ('stress', pressure), ('calm', calm)]:
        matrix = [[corr(x, y, idx) for y in returns] for x in returns]
        out[label] = matrix
    out['pairs'] = sorted(
        [(out['full'][i][j], i, j) for i in range(len(keys)) for j in range(i) if out['full'][i][j] is not None],
        reverse=True,
    )[:5]
    out['rolling'] = [
        dict(day=observations[t-1][0], **{
            str(k):corr(returns[i], returns[j], range(t-30,t))
            for k, (_,i,j) in enumerate(out['pairs'][:3])
        }) for t in range(30,n+1)
    ]
    return out


def daily_result(db, owner, pid, day, prior, body):
    from fastapi import HTTPException

    from application.portfolio_returns import Period, external, net_assets, period_data

    history = body.get('history') or []
    if len(history) != 2 or not prior:
        return None
    try:
        ids, books, changes = period_data(db, owner, pid, Period(start=history[0]['day'], day=day))
    except HTTPException:
        return None
    old, row = history
    events = changes.get(day, [])
    start, _ = net_assets(old, books, ids, {})
    if start is None:
        return None
    opening = marks(old, books, ids)
    for e in events:
        ledger.apply(db, owner, books, e)
    end, _ = net_assets(row, books, ids, {})
    inc, out = external(row, events, ids)
    if end is None or inc is None or not start + inc:
        return None
    pieces = parts(opening, marks(row, books, ids), row, old, events, ids)
    profit = end - start - inc + out
    contributions = defaultdict(D)
    if pieces is not None and sum(pieces.values(), D(0)) == profit:
        for (_, s, _), x in pieces.items():
            contributions[s] += x
    return dict(
        profit=p.money(profit),
        change=p.weight(profit, start + inc),
        contribution={k: p.weight(x, start + inc) for k, x in contributions.items()},
    )


def ratio(num, den, scale=100):
    return float(num / den * scale) if num is not None and den and den > 0 else None


def capital_data(day):
    import sqlite3
    from contextlib import closing

    path = p.get_db_path()
    if not path.is_file():
        return {}
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            return {
                code: (period, D(str(profit)), D(str(capital)), D(str(debt)) if debt is not None else None)
                for code, period, profit, capital, debt in db.execute(
                    """
                SELECT c.ticker, c.period_date_quarterly, t.ebit*(1-c.effective_tax_rate),
                q.bv_equity+q.bv_debt+q.minority_interests-q.cash_and_marketable_securities,
                t.bv_debt-t.cash_and_marketable_securities
                FROM companies c JOIN financials_ttm t USING(ticker)
                JOIN financials_quarterly q USING(ticker)
                WHERE q.fq_offset=4 AND c.data_as_of<=? AND c.filing_currency='CNY'
                AND c.effective_tax_rate BETWEEN 0 AND 1""",
                    (day,),
                )
                if profit is not None and capital and capital > 0
            }
    except sqlite3.Error:
        return {}


def hk_history(rows, result):
    """同一财年体系内拼 TTM。资产负债表和现金流表可落后于利润表。"""
    if not rows or rows[0]['source_layout'] != 'NORMAL_HK':
        result['gap'] = '特殊报表未覆盖' if rows else '当日无可用富途财报'
        return {}
    current = rows[0]
    result.update(currency=current['currency'], shares_date=current['effective_date'])
    rows = [r for r in rows if r['currency'] == current['currency'] and r['source_layout'] == 'NORMAL_HK']
    by_key = {(r['statement_type'], r['fiscal_year'], r['fiscal_period']): r for r in rows}

    def ttm(r, key):
        n = r.get(key)
        if n is None or r['fiscal_period'] == 'FY':
            return n
        t, y = r['statement_type'], r['fiscal_year'] - 1
        fy, prior = by_key.get((t, y, 'FY')), by_key.get((t, y, r['fiscal_period']))
        if not fy or not prior or None in (fy.get(key), prior.get(key), r['accounting_standards']):
            return None
        if not fy['accounting_standards'] == prior['accounting_standards'] == r['accounting_standards']:
            return None
        end = date.fromisoformat(r['report_period'])
        annual = date.fromisoformat(fy['report_period'])
        months = {'Q1': 3, 'H1': 6, '9M': 9}[r['fiscal_period']]
        if ((end.year - annual.year) * 12 + end.month - annual.month != months
                or prior['report_period'] != f'{end.year - 1}{end.isoformat()[4:]}'):
            return None
        return n + fy[key] - prior[key]

    def previous(r):
        prev = by_key.get((r['statement_type'], r['fiscal_year'] - 1, r['fiscal_period']))
        if prev and (prev['accounting_standards'] != r['accounting_standards']
                     or prev['report_period'] != str(int(r['report_period'][:4]) - 1) + r['report_period'][4:]):
            prev = None
        return prev

    history = {}
    latest = {}
    for r in rows:
        kind = r['statement_type']
        end = r['report_period']
        if kind in latest or kind == 'balance' and r['equity'] is None:
            continue
        latest[kind] = r
        result[kind + '_period'] = end
        prev = previous(r)
        for offset, row in enumerate((r, prev)):
            if not row:
                continue
            item = history.setdefault(offset, [current['total_shares'], None, None, None, None, None, None])
            if kind == 'income':
                item[1], item[3], item[4] = (ttm(row, k) for k in ('income', 'sales', 'op'))
            elif kind == 'balance':
                item[2] = row['equity']
            else:
                item[5] = ttm(row, 'ocf')
    if not history:
        return {}
    # 单独选取最近可复算购建支出的期间，不能用更新一期的经营现金流相减。
    cutoff = str(int(current['report_period'][:4]) - 1) + current['report_period'][4:]
    for r in rows:
        if r['statement_type'] != 'cashflow' or r['report_period'] <= cutoff:
            continue
        fixed = ttm(r, 'fixed_flow')
        if fixed is None or fixed > 0:
            continue
        intangible = ttm(r, 'intangible_flow')
        if intangible is not None and intangible > 0:
            continue
        capex = -fixed if intangible is None else -fixed - intangible
        result.update(capex_period=r['report_period'], fixed_only=intangible is None)
        history[0][6] = capex
        prev = previous(r)
        result['_matched_ocf'] = ttm(r, 'ocf')
        if prev:
            history.setdefault(1, [None] * 7)
            old_fixed = ttm(prev, 'fixed_flow')
            old_intangible = ttm(prev, 'intangible_flow')
            if old_fixed is not None and old_fixed <= 0:
                if intangible is None:
                    history[1][6] = -old_fixed
                elif old_intangible is not None and old_intangible <= 0:
                    history[1][6] = -old_fixed - old_intangible
        break
    # 债务是报表明确列出的融资项目合计，不用总负债替代有息债务。
    debt = capital_base = nopat = None
    for r in rows:
        if r['statement_type'] != 'balance' or r['report_period'] <= cutoff:
            continue
        if r.get('cash') is None or r.get('disclosed_debt') is None:
            continue
        debt = r['disclosed_debt'] - r['cash']
        result['debt_period'] = r['report_period']
        opening = previous(r)
        inc = by_key.get(('income', r['fiscal_year'], r['fiscal_period']))
        if not inc or not opening or inc['report_period'] != r['report_period']:
            break
        if not inc['accounting_standards'] or inc['accounting_standards'] != r['accounting_standards']:
            break
        if None in (opening['total_equity'], opening['cash'], opening['disclosed_debt']):
            break
        base = opening['total_equity'] + opening['disclosed_debt'] - opening['cash']
        op, pretax, tax = (ttm(inc, k) for k in ('op', 'pretax', 'tax'))
        if base > 0 and None not in (op, pretax, tax) and pretax > 0 and 0 <= tax <= pretax:
            nopat, capital_base = op * (1 - D(tax) / pretax), base
            result['roic_period'] = r['report_period']
        elif pretax is not None and pretax <= 0:
            result['roic_gap'] = '税前利润非正'
        else:
            result['roic_gap'] = '期初资本或有效税率不可用'
        break
    result['_capital'] = nopat, capital_base, debt
    if not current['total_shares'] or not current['fx']:
        result['gap'] = '缺发行股数或汇率'
    elif history[0][1] is None:
        result['gap'] = '归母 TTM 缺项或准则不一致'
    if not current['fx']:
        history[0][0] = None
    result['period'] = result.get('income_period', current['report_period'])
    prior_end = str(int(result['period'][:4]) - 1) + result['period'][4:]
    return {result['period'] if i == 0 else prior_end: row for i, row in history.items()}


def fundamentals(v, body):
    hk = defaultdict(list)
    for row in body.get('reports') or []:
        hk[row['symbol'], row['instrument_id']].append(row)

    from data_sources.stock import pages

    day = v['pricing_date']
    capital = capital_data(day)
    lines = {r['ticker']: r for r in v['lines'] if r['issuer'] and not r['issue']}
    records = {}
    mainland_codes = {}
    warning = None
    try:
        with pages.snapshot() as (db, _):
            for code, line in lines.items():
                if line.get('instrument_type') != 'equity':
                    continue
                target, ident = code, line['instrument_id']
                if not pages.TICKER.fullmatch(code):
                    reports = hk[line['symbol'], ident]
                    if not reports or not reports[0].get('mainland_id'):
                        continue
                    ident = reports[0]['mainland_id']
                    matches = db.execute('SELECT ticker FROM stock_company WHERE instrument_id=?', (ident,)).fetchall()
                    if len(matches) != 1:
                        continue
                    target = matches[0][0]
                    mainland_codes[code] = target
                data = db.execute(
                    """SELECT f.report_period,f.total_shares,f.net_income_parent_ttm,
                    f.equity_parent,f.revenue_ttm,f.operating_profit_ttm,f.operating_cash_flow_ttm,
                    f.capital_expenditure_cash_ttm FROM stock_financials f JOIN stock_company c USING(ticker)
                    WHERE f.ticker=? AND c.instrument_id=? AND c.financial=0 AND f.report_period<=?
                    AND datetime(CASE WHEN substr(f.available_at,-3)='+00' THEN f.available_at||':00' ELSE f.available_at END,'+8 hours') < datetime(?,'+1 day')
                    ORDER BY f.report_period DESC LIMIT 6""",
                    (target, ident, day, day),
                )
                records[code] = {end: tuple(D(x) if x is not None else None for x in r) for end, *r in data}
    except pages.StockError as e:
        warning = str(e)
    totals = defaultdict(lambda: [D(0), D(0), D(0)])
    rows = []
    owners = defaultdict(list)

    def field(k, n, d, scale=100):
        if portion and n is not None and d is not None:
            a = totals[k]
            a[0] += n * portion
            a[1] += d * portion
            a[2] += amount
        return ratio(n, d, scale)

    for g in v['securities']:
        code = g['key']
        line = lines.get(code)
        if g['fund']:
            continue
        if not line or g['issue']:
            rows.append(dict(code=code, name=g['name'], weight=g['weight'], price=None, date=None))
            continue
        price = D(line['close'])
        qty = sum(D(x['quantity']) for x in v['lines'] if x['ticker'] == code)
        amount = qty * price * D(line['fx_cny'])
        portion = amount / price
        events = [
            x
            for x in body.get('actions') or []
            if x['symbol'] == line['symbol'] and x['action_type'] == 'distribution'
        ]
        result = dict(code=code, name=g['name'], weight=g['weight'], price=float(price), date=line['price_date'])
        rows.append(result)
        if events and all(
            not p.check_shares(e) and e.get('distribution_currency') == line['currency'] for e in events
        ):
            div = (
                sum(
                    D(e.get('cash_dividend_per_10') or 0) + D(e.get('special_dividend_per_10') or 0)
                    for e in events
                )
                / 10
            )
            result['dividend'] = field('dividend', div, price)
        history = records.get(code)
        fx = D(1)
        if code.endswith('.HK'):
            data = hk[line['symbol'], line['instrument_id']]
            history = hk_history(data, result)
            if data:
                fx = D(data[0]['fx'] or 0)
            # 同一发行人整套使用同期境内合并表，不跨准则拼接单个流量。
            mainland = records.get(code, {})
            end = result.get('income_period')
            if (end in mainland and history[end][1] is None and mainland[end][1] is not None
                    and data[0]['currency'] == 'CNY' and data[0]['total_shares']):
                history = {k: (data[0]['total_shares'], *r[1:]) for k, r in mainland.items() if k <= end}
                result.update(balance_period=end, cashflow_period=end, mainland=True)
                result.pop('gap', None)
                for key in ('capex_period', 'fixed_only', '_matched_ocf', '_capital', 'debt_period', 'roic_period'):
                    result.pop(key, None)
        if not history:
            continue
        end = next(iter(history))
        shares, income, equity, sales, op, ocf, capex = history[end]
        portion = qty * fx / shares if shares and shares > 0 and fx > 0 else None
        size = amount / portion if portion else None
        prior = history.get(str(int(end[:4]) - 1) + end[4:])
        if portion:
            # 固定当前权益份额与汇率，剔除持仓、股本和币种换算变化。
            for key,index in [('收入',3),('营业利润',4),('归母净利',1),('经营现金流',5),('购建支出',6)]:
                if index in (5,6) and result.get('cashflow_period',end)!=end:
                    continue
                if index==6 and (result.get('fixed_only') or result.get('capex_period',end)!=end):
                    continue
                now = history[end][index]
                if now is None:
                    continue
                old = prior[index]*portion if prior and prior[index] is not None else None
                owners[key].append((code,amount,now*portion,old))
        matched_ocf = result.pop('_matched_ocf', ocf)
        if capex is not None:
            result['purchases'] = float(capex / 10**8)
        result.update(
            period=end,
            earnings=float(income / 10**8) if income is not None else None,
            pe=field('pe', size, income, 1),
            pb=field('pb', size, equity, 1),
            margin=field('margin', op, sales),
            fcf=field('fcf', matched_ocf - capex if None not in (matched_ocf, capex) else None, size),
        )
        if prior:
            _, _, eq, s0, o0, c0, k0 = prior
            result['comparison'] = {}
            for k, x, y in [('growth', sales, s0), ('profit', op, o0), ('cash', ocf, c0), ('capex', capex, k0)]:
                result['comparison'][k] = [float(n / 10**8) if n is not None else None for n in (y, x)]
                result[k] = field(k, x - y if None not in (x, y) else None, y)
            if eq and equity and min(eq, equity) > 0 and result.get('balance_period', end) == end:
                result['roe'] = field('roe', income, (eq + equity) / D(2))
            if None not in (op, sales, s0, o0) and min(sales, s0) > 0:
                result['prior_margin'] = ratio(o0, s0)
                field('matched_margin', op, sales)
                field('prior_margin', o0, s0)
        issuer = mainland_codes[code] if result.get('mainland') else code
        if issuer in capital and capital[issuer][0] == end:
            _, nopat, base, debt = capital[issuer]
            # 原生快照金额为百万，富途为报表原币。组合合计前统一到元。
            nopat, base, debt = (n * 10**6 if n is not None else None for n in (nopat, base, debt))
        elif '_capital' in result:
            nopat, base, debt = result.pop('_capital')
        else:
            continue
        if base is not None and nopat is not None:
            result.update(nopat=float(nopat / 10**8), invested=float(base / 10**8))
        if debt is not None:
            result['net_debt_amount'] = float(debt / 10**8)
        result['roic'] = field('roic', nopat, base)
        result['netDebt'] = field('netDebt', debt, size)
    summary = {
        k: dict(
            value=ratio(n, d, 1 if k in ('pe', 'pb') else 100),
            coverage=ratio(w, D(v['stock_total'])) if v['stock_total'] else None,
        )
        for k, (n, d, w) in totals.items()
    }
    lookthrough = []
    for key, values in owners.items():
        paired = [r for r in values if r[3] is not None]
        prior = sum(r[3] for r in paired)
        change = sum(r[2]-r[3] for r in paired)
        def coverage(group):
            return ratio(sum(r[1] for r in group),D(v['stock_total'])) if v['stock_total'] else None
        lookthrough.append(dict(label=key,value=p.money(sum(r[2] for r in values)),coverage=coverage(values),
            prior=p.money(prior) if paired else None,matched=coverage(paired),change=p.money(change) if paired else None,
            growth=ratio(change,prior) if prior>0 else None,
            drivers=sorted([dict(symbol=r[0],amount=p.money(r[2]-r[3])) for r in paired],
                           key=lambda x: -abs(D(x['amount'])))))
    return dict(rows=rows, summary=summary, warning=warning, lookthrough=lookthrough)
