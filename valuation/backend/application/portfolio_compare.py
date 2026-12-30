"""私有组合的只读对照。期初收盘建账，现金分派按可核对的实收条件处理。"""
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal as D

from pydantic import Field
from application import portfolio as p, portfolio_analysis as analysis


def quantity(books, aid, symbol):
    return int(books[aid]['positions'].get(symbol, {}).get('shares', 0))


def schedules(history, actions, changes, ids, books):
    """除权前一收盘锁定实际权益。晚于期初的股息不能按到账日持股复制。"""
    actual = {(a, s): quantity(books, a, s) for a in ids for s in books[a]['positions']}
    events = defaultdict(list)
    for e in actions:
        events[e['action_date']].append(e)
    timeline = {}
    for row in history[1:]:
        day = row['day']
        for event in events.get(day, ()):
            s = event['symbol']
            for a in ids:
                timeline[a, s, day] = actual.get((a, s), 0)
        for e in changes.get(day, ()):
            a, s = e['account_id'], e.get('symbol')
            if not s or a not in ids:
                continue
            k = e['kind']
            if k == 'adjust':
                actual[a, s] = e['shares']
            if k in ('buy', 'sell', 'transfer'):
                actual[a, s] = actual.get((a, s), 0) + e['shares'] * (1 if k == 'buy' else -1)
                if k == 'transfer':
                    b = e['target_id']
                    actual[b, s] = actual.get((b, s), 0) + e['shares']
    return events, timeline


def cash(book, currency, amount):
    balances = book['cash']
    after = D(balances.get(currency, 0)) + amount
    if after < 0:
        raise ValueError(currency + ' 现金不足以出金')
    balances[currency] = p.money(after)


def distributions(day, events, timeline, books, ids, pending):
    for e in events:
        s = e['symbol']
        for aid in ids:
            pos = books[aid]['positions'].get(s)
            n = quantity(books, aid, s)
            if e['action_type'] == 'distribution' and (e.get('cash_dividend_per_10') or e.get('special_dividend_per_10')):
                actual = timeline[aid, s, day]
                if actual or n:
                    pending[aid, s].append((actual, n, e.get('payable_date'), day))
            if not n or not p.check_shares(e):
                continue
            factor = None
            if e['action_type'] == 'scale':
                factor = e.get('scale_factor')
            elif e['action_type'] == 'distribution' and e.get('bonus_or_split_per_10') and not e.get('rights_per_10'):
                factor = 1 + D(e['bonus_or_split_per_10']) / 10
            if not factor or factor <= 0 or n * D(factor) % 1:
                raise ValueError(s + ' 股数变化或零股处理待核')
            pos.update(shares=str(int(n * D(factor))), verified_day=day)


def simulate(body, ids, original, changes, names, plan=None):
    from application.portfolio_returns import external, net_assets

    history = body['history']
    books = {a: deepcopy(original[a]) for a in ids}
    events, timeline = schedules(history, body.get('actions') or [], changes, ids, books)
    pending = defaultdict(list)
    daily, points = [], []
    nav = peak = D(1)
    net = low = D(0)
    result = dict(points=points)
    for e in body.get('actions') or []:
        if e['action_date'] <= history[0]['day'] and p.check_shares(e):
            for a in ids:
                pos = books[a]['positions'].get(e['symbol'])
                if pos and pos['verified_day'] < e['action_date']:
                    return dict(result, gap=history[0]['day']+' · '+e['symbol']+' 期初股数待核')
    for i, row in enumerate(history):
        day = row['day']
        entries = []
        try:
            if i:
                if plan and any(e['symbol'] in plan.orders and p.check_shares(e) for e in events[day]):
                    raise ValueError('待执行指令跨股数调整，请分段模拟')
                distributions(day, events[day], timeline, books, ids, pending)
                for e in sorted(changes.get(day, ()), key=lambda x: x['kind'] == 'withdraw'):
                    aid, kind = e['account_id'], e['kind']
                    if aid in ids and kind == 'cash_transfer':
                        cash(books[aid], e['currency'], -D(e['amount']))
                        cash(books[e['target_id']], e['currency'], D(e['amount']))
                    if aid not in ids or kind not in ('deposit', 'withdraw', 'dividend'):
                        continue
                    if kind == 'dividend':
                        s = e['symbol']
                        matches = pending[aid, s]
                        if len(matches) != 1:
                            raise ValueError(s + ' 股息权益日期待核')
                        actual, n, payable, ex = matches.pop()
                        if not n:
                            continue
                        if actual != n or (payable and payable > day):
                            raise ValueError(s + ' 股息数量或派付条件不同')
                    entries.append(e)
                    amount = D(e['amount']) * (-1 if e['kind'] == 'withdraw' else 1)
                    cash(books[e['account_id']], e['currency'], amount - D(e['fee']) - D(e.get('tax', 0)))
                for (_, s), payouts in pending.items():
                    if any(n and actual != n and ((due and due <= day) or (not due and day == history[-1]['day']))
                           for actual, n, due, _ in payouts):
                        raise ValueError(s + ' 缺少可核对的股息到账条件')
                if plan:
                    entries.extend(plan.execute(row, books))
            inc, out = external(row, entries, ids)
            value, issues = net_assets(row, books, ids, {})
            if issues or inc is None:
                raise ValueError('、'.join(sorted(issues)) or '出入金缺汇率')
            closing = analysis.marks(row, books, ids)
            net += inc - out
            if not i:
                first = value
            else:
                pieces = analysis.parts(opening, closing, row, history[i-1], entries, ids)
                if pieces is None or sum(pieces.values(), D(0)) != value - previous - inc + out:
                    raise ValueError('损益明细未对平')
                capital = previous + inc
                if not capital and value + out:
                    raise ValueError('期初无可投资本金')
                daily.append((pieces, nav * 100 / capital if capital else D(0)))
                if capital:
                    nav *= (value + out) / capital
            previous, opening = value, closing
            peak = max(peak, nav)
            low = min(low, 100 * (nav / peak - 1))
            points.append(dict(day=day, nav=str(nav.quantize(D('.00000001'))), total=p.money(value)))
            if plan:
                plan.observe(row, books, value, result)
        except ValueError as error:
            return dict(result, gap=day + ' · ' + str(error))
    result['unpaid'] = [dict(symbol=s, day=ex, due=due, shares=n) for (_, s), payouts in pending.items()
                        for _, n, due, ex in payouts if n]
    profit, twr = p.money(value - first - net), p.money((nav - 1) * 100)
    attr = analysis.attribute(history, daily, body.get('prices') or [], names, profit, twr)
    return dict(result, total=p.money(value), net=p.money(net), profit=profit, twr=twr,
                drawdown=float(low), rows=attr['rows'] if attr else None)


def difference(actual, hold):
    if not actual or hold.get('rows') is None:
        return None
    rows = {}
    for sign, group in [(1, actual['rows']), (-1, hold['rows'])]:
        for r in group:
            s = r['ticker']
            item = rows.setdefault(s, dict(ticker=s, name=r['name'], amount=0, points=0, parts=defaultdict(float)))
            item['parts'][r['kind']] += sign * r['amount']
            item['amount'] += sign * r['amount']
            item['points'] += sign * r['points']
    return sorted(rows.values(), key=lambda r: -abs(r['amount']))


def intervals(points, daily=None):
    """按日净值识别不重叠的回撤，按交易日观察完整滚动窗口。"""
    from datetime import date
    from statistics import median, stdev
    from math import sqrt

    episodes, windows, sessions = [], [], []
    peak = trough = points[0]
    peak_idx = trough_idx = 0
    complete = daily is not None and len(daily) == len(points)-1 and all(x is not None for x in daily)
    for i, point in enumerate(points):
        if point['nav'] is None:
            return None
        if not i or point['session']:
            sessions.append(point)
        if D(point['nav']) < D(trough['nav']):
            trough, trough_idx = point, i
        recovered = D(point['nav']) >= D(peak['nav'])
        if recovered or i == len(points) - 1:
            if trough is not peak:
                start = date.fromisoformat(peak['day'])
                bottom = date.fromisoformat(trough['day'])
                stop = date.fromisoformat(point['day'])
                drivers = defaultdict(D)
                if complete:
                    for pieces, factor in daily[peak_idx:trough_idx]:
                        for (_, symbol, _), amount in pieces.items():
                            drivers[symbol] += amount * factor / D(peak['nav'])
                episodes.append(dict(drivers=[dict(symbol=s, points=float(v)) for s, v in
                                     sorted(drivers.items(), key=lambda x:x[1]) if v],
                                     start=peak['day'], bottom=trough['day'], recovery=point['day'] if recovered else None,
                                     drop=float(100 * (D(trough['nav']) / D(peak['nav']) - 1)),
                                     fall=(bottom-start).days, duration=(stop-start).days))
            peak = trough = point
            peak_idx = trough_idx = i
    for width in (21, 63, 126, 252, 756, 1260):
        if len(sessions) <= width:
            break
        returns = [(float(b['nav']) / float(a['nav']) - 1) * 100
                   for a, b in zip(sessions, sessions[width:]) if float(a['nav'])]
        if returns:
            windows.append(dict(width=width, count=len(returns), worst=min(returns), best=max(returns),
                                median=median(returns), positive=100*sum(v > 0 for v in returns)/len(returns)))
    daily = []
    for a, b in zip(sessions, sessions[1:]):
        if not float(a['nav']):
            break
        daily.append(float(b['nav']) / float(a['nav']) - 1)
        if len(daily) >= 63:
            b['rolling'] = 100 * (float(b['nav']) / float(sessions[len(daily)-63]['nav']) - 1)
            b['rolling_vol'] = 100 * stdev(daily[-63:]) * sqrt(252)
    return dict(episodes=sorted(episodes,key=lambda x:x['drop']), windows=windows)


class Rebalance:
    """按收盘信号锁定股数，下一个可交易日收盘模拟。未指定目标的证券保持股数。"""

    def __init__(self, config, records, books, ids):
        self.config = config
        self.signals = defaultdict(list)
        self.targets, self.orders, self.routing, self.fills = {}, {}, {}, []
        for a in sorted(ids):
            for s, pos in books[a]['positions'].items():
                self.routing.setdefault(s, []).append((a, pos.copy()))
        for record in records:
            day = max(record['day'], p.report_day(record['recorded_at']))
            self.signals[day].append((record['subject'], record['target_bp'], record['day']))
        self.last = None
        self.latest = {}

    def execute(self, row, books):
        trades = []
        for s, (signal, delta) in sorted(list(self.orders.items()), key=lambda item: (item[1][1], item[0])):
            aid, original = self.routing[s][0]
            q = row['prices'].get(s)
            if not q or not q.get('tradeday') or not q.get('close'):
                continue
            if original['channel'] == 'southbound' and not row.get('southbound_open'):
                continue
            if original['channel'] not in ('mainland', 'southbound', 'hongkong'):
                raise ValueError(s + ' 缺少渠道交易日历')
            if q['instrument_id'] != original['instrument_id']:
                raise ValueError(s + ' 证券身份变化')
            unit = self.config.lots[s]
            ccy = analysis.ccy(s)
            price = D(q['close'])
            fee_rate = D(self.config.fee_bp) / 10000
            available = D(books[aid]['cash'].get(ccy, 0))
            held = quantity(books, aid, s)
            n = min(delta, int(available / (price * (1+fee_rate))) // unit * unit) if delta > 0 else max(delta, -(held//unit)*unit)
            while n:
                gross = D(p.money(price * n))
                fee = D(p.money(abs(gross) * fee_rate))
                if gross + fee <= available:
                    break
                n -= unit
            del self.orders[s]
            self.fills.append(dict(symbol=s, signal=signal, day=row['day'], requested=delta, shares=n,
                                   price=str(price), fee=p.money(fee) if n else '0.00'))
            if not n:
                continue
            cash(books[aid], ccy, -gross-fee)
            positions = books[aid]['positions']
            if held + n:
                positions[s] = dict(original, shares=str(held+n), verified_day=row['day'])
            else:
                positions.pop(s)
            trades.append(dict(account_id=aid, symbol=s, kind='buy' if n>0 else 'sell', fee=str(fee),
                               cash_delta=str(-gross-fee), currency=ccy))
        return trades

    def observe(self, row, books, value, result):
        from application.portfolio_returns import rate
        day = row['day']
        old = self.targets.copy()
        for stamp in sorted(k for k in self.signals if k <= day):
            for s, bp, effective in self.signals.pop(stamp):
                if effective < self.latest.get(s, ''):
                    continue
                self.latest[s] = effective
                if bp is None:
                    self.targets.pop(s, None)
                else:
                    self.targets[s] = bp
        if sum(self.targets.values()) > 10000:
            raise ValueError('证券目标合计超过 100%')
        result.update(fills=self.fills, drift=[], pending=[])
        if self.targets and 'first_signal' not in result:
            result['first_signal'] = day
        session = any(q.get('tradeday') for q in row['prices'].values())
        boundary = int(day[:4])*12 + int(day[5:7])-1
        stride = {'month':1,'quarter':3,'year':12}.get(self.config.mode)
        trigger = old != self.targets or bool(session and stride and self.last is not None and boundary//stride != self.last//stride)
        if session:
            self.last = boundary
        proposals = {}
        for s, bp in self.targets.items():
            if len(self.routing.get(s, ())) != 1:
                raise ValueError(s + ' 需唯一的期初证券账户')
            if s not in self.config.lots:
                raise ValueError(s + ' 请填写交易单位')
            q = row['prices'].get(s)
            fx = rate(row, analysis.ccy(s))
            if not q or not q.get('close') or not fx or not value:
                raise ValueError(s + ' 缺少调仓计价依据')
            price = D(q['close'])*fx
            held = quantity(books,self.routing[s][0][0],s)
            weight = 10000*held*price/value
            unit = self.config.lots[s]
            delta = int((value*bp/10000/price-held)/unit)*unit
            result['drift'].append(dict(symbol=s, target=bp/100, weight=float(weight/100)))
            if self.config.mode=='band' and session and abs(weight-bp)>=self.config.band_bp:
                trigger = True
            if delta:
                proposals[s] = (day,delta)
        if trigger:
            if old != self.targets:
                self.orders = proposals
            else:
                for s, proposal in proposals.items():
                    self.orders.setdefault(s, proposal)
        result['pending'] = sorted(self.orders)


def receivables(body, ids, books, changes, names):
    events, timeline = schedules(body['history'], body.get('actions') or [], changes, ids, books)
    rows = []
    credits = [x for group in changes.values() for x in group if x['kind'] == 'dividend']
    for (aid, symbol, day), shares in sorted(timeline.items()):
        if not shares:
            continue
        for e in events[day]:
            if e['symbol'] != symbol or e['action_type'] != 'distribution':
                continue
            per10 = sum(D(e.get(k) or 0) for k in ('cash_dividend_per_10','special_dividend_per_10'))
            if per10 <= 0:
                continue
            currency = e.get('distribution_currency') or ('CNY' if e.get('source') == 'tdx' else None)
            due = e.get('payable_date')
            gross = p.money(per10 * shares / 10) if currency else None
            candidates = [x for x in credits if x['account_id'] == aid and x['symbol'] == symbol
                          and x['day'] >= max(day, due or day) and x['currency'] == currency
                          and D(x['amount']) == D(gross)]
            rows.append(dict(account=names[aid],symbol=symbol,day=day,due=due,shares=shares,
                             currency=currency,gross=gross,candidates=candidates))
    for row in rows:
        matches = row['candidates']
        if len(matches)==1 and sum(matches[0] in x['candidates'] for x in rows)==1:
            x = matches[0]
            row.update(received=x['day'],tax=x['tax'],fee=x['fee'],
                       net=p.money(D(x['amount'])-D(x['tax'])-D(x['fee'])))
    for row in rows:
        row.pop('candidates')
    return rows


class Mix(p.Input):
    name: p.Label
    weights: dict[p.Symbol, int] = Field(max_length=100)


class Simulation(p.Day):
    start: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    mixes: list[Mix] = Field(min_length=2,max_length=3)


def sandbox(req):
    """无账户的期初权重实验。每份初值一元，允许分数份额，税前股息除息日留原币。"""
    from datetime import date
    from application.portfolio_returns import rate

    req.validate_day()
    p.Day(day=req.start).validate_day()
    days = (date.fromisoformat(req.day)-date.fromisoformat(req.start)).days+1
    if not 2 <= len(req.mixes) <= 3 or len({x.name for x in req.mixes}) != len(req.mixes):
        p.fail('请给两到三组方案分别命名')
    symbols = set()
    for mix in req.mixes:
        w = mix.weights
        if not w or min(w.values()) <= 0 or sum(w.values()) > 10000:
            p.fail('每组至少一项正权重，合计不超过 100%')
        symbols.update(w)
    if not 2 <= days <= 3660 or len(symbols)>100 or days*(len(symbols)+4)>120000:
        p.fail('请选择 2 至 3660 日、最多 100 只证券及 12 万证券日以内')
    body = p.market(req.day,symbols,req.start,req.start)
    history = body.get('history') or []
    if len(history)!=days or any(date.fromisoformat(x['day']).toordinal()!=date.fromisoformat(req.start).toordinal()+i
                                for i,x in enumerate(history)):
        p.fail('缺少完整的区间行情日历',503)
    events = defaultdict(list)
    for e in body.get('actions') or []:
        events[e['action_date'],e['symbol']].append(e)

    def simulate_mix(mix):
        units, paid, ids = {}, defaultdict(D), {}
        points = []
        cash_weight = D(1)-D(sum(mix.weights.values()))/10000
        for i,row in enumerate(history):
            day = row['day']
            amounts = {}
            for s,bp in mix.weights.items():
                q = row['prices'].get(s) or {}
                fx = rate(row,analysis.ccy(s))
                if (not q.get('instrument_id') or ids.setdefault(s,q['instrument_id'])!=q['instrument_id']
                        or not q.get('close') or not fx):
                    return dict(name=mix.name,gap=day+' · '+s+' 行情、身份或汇率缺失')
                if not i:
                    units[s] = D(bp)/10000/(D(q['close'])*fx)
                for e in events[day,s]:
                    if e['action_type']=='scale' and e.get('scale_factor'):
                        units[s] *= D(e['scale_factor'])
                    elif p.check_shares(e):
                        return dict(name=mix.name,gap=day+' · '+s+' 股数事件待核')
                    elif e['action_type']=='distribution':
                        currency = e.get('distribution_currency') or ('CNY' if e.get('source')=='tdx' else None)
                        if currency!=analysis.ccy(s):
                            return dict(name=mix.name,gap=day+' · '+s+' 分派币种待核')
                        paid[s] += units[s]*sum(D(e.get(k) or 0) for k in ('cash_dividend_per_10','special_dividend_per_10'))/10
                amounts[s]=(units[s]*D(q['close'])+paid[s])*fx
            nav = cash_weight+sum(amounts.values())
            points.append(dict(day=day,nav=str(nav),session=any(q.get('tradeday') for q in row['prices'].values())))
        stats = analysis.statistics(points,None,None)
        return dict(name=mix.name,points=[dict(day=r['day'],nav=float(r['nav'])) for r in points],
                    twr=p.money(100*(nav-1)),stats=stats,
                    components=[dict(symbol=s,initial=w/100,final=float(100*v/nav),
                                      contribution=float(100*v-D(w)/100)) for s,w in mix.weights.items() for v in [amounts[s]]])
    return [simulate_mix(mix) for mix in req.mixes]
