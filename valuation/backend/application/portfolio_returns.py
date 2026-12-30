"""按自然日收盘重放。区间取期初日收盘后到期末日收盘。"""
from collections import defaultdict
from datetime import date
from decimal import Decimal as D, localcontext
from math import exp, expm1, fsum

from typing import Annotated, Literal
from pydantic import Field

from application import ledger as l, portfolio as p
from application import portfolio_analysis as analysis
from application.store import connect
from application import portfolio_compare as compare


class Policy(p.Input):
    mode: Literal['once','month','quarter','year','band']
    lots: dict[p.Symbol, Annotated[int, Field(gt=0, le=1000000)]] = Field(max_length=600)
    fee_bp: int = Field(ge=0, le=1000)
    band_bp: int = Field(ge=1, le=10000)


class Period(p.Day):
    total_return: bool = False
    policy: Policy | None = None
    rf_bp: int | None = Field(default=None, ge=-10000, le=100000)
    cn_bp: int | None = Field(default=None, ge=0, le=10000)
    hk_bp: int | None = Field(default=None, ge=0, le=10000)
    start: str = Field(pattern=r'^\d{4}-\d\d-\d\d$')


def xirr(flows):
    """以 log(1+r) 求根，避免折现因子在负利率时溢出。"""
    values = sorted((date.fromisoformat(k), float(v)) for k, v in flows.items() if v)
    if len(values) < 2 or not min(x for _, x in values) < 0 < max(x for _, x in values):
        return None
    terms = [((d-values[0][0]).days/365, v) for d, v in values]

    def npv(rate):
        origin = terms[-1][0] if rate < 0 else 0
        return fsum(value * exp(-rate * (years-origin)) for years, value in terms)

    # 出入金多次变号时，分段检查多个根，不按初始猜测选收益率。
    changes = sum((a[1] > 0) != (b[1] > 0) for a, b in zip(terms, terms[1:]))
    steps = 320 if changes > 1 else 1
    left, prev, roots = -16, npv(-16), []
    for i in range(1, steps + 1):
        right = -16 + i * 32 / steps
        value = npv(right)
        if value == 0 or value * prev < 0:
            lo, hi = left, right
            if value:
                for _ in range(64):
                    mid = (lo + hi) / 2
                    if prev * npv(mid) > 0:
                        lo = mid
                    else:
                        hi = mid
            roots.append(hi)
        left, prev = right, value
    return p.money(D(str(expm1(roots[0]))) * 100) if len(roots) == 1 else None


def mark(row, pos, actions):
    s = pos['symbol']
    price = row['prices'].get(s)
    if not price or not price['close'] or price['instrument_id'] != pos['instrument_id']:
        return None
    if s in actions and actions[s] > pos['verified_day']:
        return None
    return D(price['close']) * int(pos['shares'])


def rate(row, ccy):
    return D(1) if ccy == 'CNY' else D(row['fx']) if row['fx'] else None


def net_assets(row, books, ids, actions):
    issues = set()
    value = D(0)
    for aid in ids:
        book = books[aid]
        for pos in book['positions'].values():
            s = pos['symbol']
            amount = mark(row, pos, actions)
            fx = rate(row, l.native(s))
            if amount is None:
                issues.add(s + (' 须确认股数' if actions.get(s, '') > pos['verified_day'] else ' 缺价或身份待核'))
            elif fx:
                value += amount * fx
            else:
                issues.add('缺港元汇率')
        for ccy, amount in book['cash'].items():
            if D(amount):
                fx = rate(row, ccy)
                if fx:
                    value += D(amount) * fx
                else:
                    issues.add('缺港元汇率')
    return (None if issues else value), issues


def external(row, events, ids):
    incoming = outgoing = D(0)
    for e in events:
        inside = e['account_id'] in ids
        if e['kind'] in ('deposit', 'withdraw') and inside:
            inward = e['kind'] == 'deposit'
            amount = D(e['amount'])
        else:
            continue
        fx = rate(row, e['currency'])
        if not fx or amount is None:
            return None, None
        if inward:
            incoming += amount * fx
        else:
            outgoing += amount * fx
    return incoming, outgoing


def period_data(db, owner, pid, req):
    members = p.members(db, owner, pid, req.day)
    ids = {a['id'] for a in members}
    if not ids or any(a['start_date'] > req.start for a in members) or db.execute(
            """SELECT 1 FROM account WHERE owner_id=? AND portfolio_id=?
            AND end_date>? AND end_date<=?""", (owner, pid, req.start, req.day)).fetchone():
        p.fail('区间内组合成员有变动或为空，请按成员稳定的区间分别查看')
    rows = [e for e in l.entries(db, owner, pid, req.day) if not e['voided_at']]
    books = l.replay(db, owner, [e for e in rows if e['day'] <= req.start])
    if not ids <= books.keys():
        p.fail('请先为所有账户设置期初，起始日不能早于最晚期初')
    changes = defaultdict(list)
    for e in rows:
        if e['day'] > req.start:
            if e['account_id'] in ids and e['kind'] in ('balance','opening'):
                p.fail('区间内重新确认了期初余额，无法区分收益和资金变动。请选择最近期初之后的区间')
            changes[e['day']].append(e)
    return ids, books, changes


def performance(owner, pid, req, *, save=True):
    blend = None
    if req.cn_bp is not None or req.hk_bp is not None:
        if req.cn_bp is None or req.hk_bp is None or req.cn_bp + req.hk_bp > 10000:
            p.fail('混合基准需同时填写两地比例，合计不得超过100%')
        blend = (req.cn_bp, req.hk_bp)
    req.validate_day()
    p.Day(day=req.start).validate_day()
    count = (date.fromisoformat(req.day) - date.fromisoformat(req.start)).days + 1
    if not 2 <= count <= 3660:
        p.fail('请选择至少两个日期，单次不超过 3,660 天')
    with connect() as db:
        ids, books, changes = period_data(db, owner, pid, req)
        frozen = p.digest([sorted(ids), books, changes])
    symbols = {s for key in ids for s in books[key]['positions']}
    symbols.update(
        e['symbol']
        for group in changes.values()
        for e in group
        if e.get('symbol') and (e['account_id'] in ids or e.get('target_id') in ids)
    )
    if count * (len(symbols) + 4) > 120000:
        p.fail('本次计价超过 12 万个证券日，请缩短区间')
    since = min([req.start, *[pos['verified_day'] for k in ids for pos in books[k]['positions'].values()]])
    body = p.market(req.day, symbols, since, history=req.start)
    history = body.get('history') or []
    if len(history) != count or any(
        date.fromisoformat(row['day']).toordinal() != date.fromisoformat(req.start).toordinal() + i
        for i, row in enumerate(history)
    ):
        p.fail('缺少完整的区间行情日历', 503)
    with connect(write=save) as db, localcontext() as ctx:
        ctx.prec = 60
        current, state, updated = period_data(db, owner, pid, req)
        if p.digest([sorted(current), state, updated]) != frozen:
            p.fail('流水或成员发生变化，请重新计算', 409)
        quotes = p.quotes(dict(prices=body.get('prices') or []))
        def holdings(ledger):
            totals = defaultdict(int)
            for a in ids:
                for s, pos in ledger[a]['positions'].items():
                    totals[s] += int(pos['shares'])
            return totals

        initial = holdings(books)
        actions = {}
        pending = iter(e for e in body.get('actions') or [] if p.check_shares(e))
        action = next(pending, None)
        flows, base, points = defaultdict(D), {}, []
        names = {a['id']: a['alias'] for a in p.members(db, owner, pid, req.day)}
        dues = compare.receivables(body, ids, state, changes, names)
        hold = compare.simulate(body, ids, state, changes, names)
        target = None
        if req.policy:
            records = db.execute("""SELECT day, recorded_at, subject, target_bp FROM portfolio_decision
                WHERE owner_id=? AND portfolio_id=? AND day<=? AND (target_bp IS NOT NULL OR action='撤销目标')
                AND subject NOT LIKE 'company:%' AND subject NOT LIKE 'cash:%'
                ORDER BY day,id""", (owner,pid,req.day))
            plan = compare.Rebalance(req.policy, records, state, ids)
            target = compare.simulate(body, ids, state, changes, names, plan)
            if not target.get('first_signal') and not target.get('gap'):
                target = dict(gap='区间内没有当时已登记的证券目标，请在目标与调仓中按证券设置')
        daily = []
        traded = D(0)
        nav = D(1)
        previous = first = net = D(0)
        for i, row in enumerate(history):
            day = row['day']
            while action and action['action_date'] <= day:
                actions[action['symbol']] = action['action_date']
                action = next(pending, None)
            events = changes.get(day, [])
            for e in events:
                l.apply(db, owner, books, e)
            value, issues = net_assets(row, books, ids, actions)
            inc, out = external(row, events, ids)
            if i == 0:
                first = value
                if value is not None:
                    flows[day] -= value
            if inc is None:
                issues.add('出入金缺汇率')
                net = None
            else:
                flows[day] += out - inc
                if net is not None:
                    net += inc - out
            if i and nav is not None and value is not None and inc is not None:
                closing = analysis.marks(row, books, ids)
                pieces = analysis.parts(opening, closing, row, history[i - 1], events, ids)
                if pieces is not None and sum(pieces.values(), D(0)) == value - previous - inc + out:
                    daily.append((pieces, nav * 100 / (previous + inc) if previous + inc else D(0)))
                else:
                    daily.append(None)
                for e in events:
                    if e['account_id'] in ids and e['kind'] in ('buy', 'sell') and traded is not None:
                        fx = rate(row, l.native(e['symbol']))
                        traded = traded + abs(D(e['cash_delta']) + D(e['fee'])) * fx if fx else None
            elif not i and value is not None:
                closing = analysis.marks(row, books, ids)
            if value is None or inc is None:
                nav = None
            elif i and nav is not None:
                if previous + inc:
                    nav *= (value + out) / (previous + inc)
                elif value + out:
                    nav = None
                    issues.add('期初无可投资本金')
            if nav is not None:
                opening = closing
            previous = value
            point = dict(
                day=day,
                total=p.money(value),
                incoming=p.money(inc),
                outgoing=p.money(out),
                nav=str(nav.quantize(D('.00000001'))) if nav is not None else None,
                twr=p.money((nav - 1) * 100) if nav is not None else None,
                issues=sorted(issues),
                session=any(q.get('tradeday') for q in row['prices'].values()),
                fx_date=row.get('fixing_date'),
            )
            for s, ccy in [('sh000300', 'CNY'), ('hkHSI', 'HKD'), ('H00300','CNY'), ('HSIGTR','HKD')]:
                close = row['prices'].get(s, {}).get('close')
                fx = rate(row, ccy)
                price = D(close) * fx if close and fx else None
                if not i:
                    base[s] = price
                point[s] = p.money((price / base[s] - 1) * 100) if price and base[s] else None
            points.append(point)
        valid = first is not None and value is not None and net is not None
        if valid:
            flows[req.day] += value
        # NAV is relative to the requested starting close. Never serve old marks as new prices.
        if save:
            signature = p.digest([frozen, history, body.get('actions')])
            stamp = p.now()
            db.execute('DELETE FROM portfolio_daily WHERE owner_id=? AND portfolio_id=?', (owner, pid))
            db.executemany(
                'INSERT INTO portfolio_daily VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                [
                    (
                        owner,
                        pid,
                        req.start,
                        r['day'],
                        p.cents(r['total']),
                        r['nav'],
                        r['twr'],
                        p.cents(r['incoming']),
                        p.cents(r['outgoing']),
                        signature,
                        stamp,
                    )
                    for r in points
                ],
            )
        profit = p.money(value - first - net) if valid else None
        attr = analysis.attribute(history, daily, body.get('prices') or [], names, profit, points[-1]['twr'])
        keys = ('H00300','HSIGTR') if req.total_return else ('sh000300','hkHSI')
        stats = analysis.statistics(points, req.rf_bp, blend, keys)
        if stats:
            avg = sum(D(r['total']) for r in points) / count
            stats['turnover'] = p.money(50 * traded / avg) if avg and traded is not None else None
        final = holdings(books)
        paths = defaultdict(list)
        for row in history:
            for s, q in row['prices'].items():
                if s in symbols and q.get('tradeday'):
                    paths[s].append(dict(day=row['day'], close=q['close']))
        linked = defaultdict(list)
        decisions = []
        for record in p.decisions(db, owner, pid, req.day)[0]:
            effective = max(record['day'],p.report_day(record['recorded_at']))
            codes = {record['subject'], *(e['symbol'] for e in record['entries'] if not e['voided_at'])} & symbols
            if not req.start <= effective <= req.day:
                continue
            for s in sorted(codes):
                linked[s].append({k:record[k] for k in ('day','action','reason','report_id')})
            index = (date.fromisoformat(effective)-date.fromisoformat(req.start)).days
            value = None
            if codes and attr and effective < req.day:
                value = sum((amount for parts,_ in daily[index:] for (_,ticker,_),amount in parts.items()
                             if ticker in codes), D(0))
            decisions.append(dict(id=record['id'],effective=effective,amount=p.money(value),symbols=sorted(codes)))
        benchmarks = {}
        for k in ('H00300','HSIGTR','sh000300','hkHSI','blend'):
            end = points[-1].get(k)
            if k=='blend' and not blend:
                continue
            benchmarks[k] = dict(value=end, days=sum(r.get(k) is not None for r in points),
                excess=p.money(D(points[-1]['twr'])-D(str(end))) if end is not None and points[-1]['twr'] else None)
        archive = [dict(symbol=s, name=(quotes.get(s) or {}).get('name') or s,
                        initial=initial[s], final=final[s], prices=paths[s], decisions=linked[s]) for s in sorted(symbols)]
        return dict(
            archive=archive, receivables=dues, reviews=decisions, benchmarks=benchmarks,
            actions=[e for e in body.get('actions') or [] if e['action_date'] > req.start],
            intervals=compare.intervals(points, daily),
            points=points,
            hold=hold,
            target=target,
            difference=compare.difference(attr, hold),
            net=p.money(net),
            profit=profit,
            attribution=attr,
            stats=stats,
            xirr=xirr(flows) if valid else None,
            twr=points[-1]['twr'],
            currency='CNY',
        )
