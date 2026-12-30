"""手工收盘余额和交易统一入账；交易开始后的核对不改变账簿。"""
from datetime import date
from decimal import Decimal as D, localcontext
from typing import Literal

from pydantic import Field, model_validator

from application import portfolio as p
from application.store import connect

FIELDS = {
    'opening': set(), 'deposit': {'currency', 'amount'}, 'withdraw': {'currency', 'amount'},
    'buy': {'symbol', 'shares', 'price'}, 'sell': {'symbol', 'shares', 'price'},
    'dividend': {'symbol', 'currency', 'amount'}, 'fx': {'currency', 'amount', 'received'},
    'transfer': {'target_id', 'symbol', 'shares'}, 'cash_transfer': {'target_id', 'currency', 'amount'},
    'adjust': {'symbol', 'shares'},
}


class Entry(p.Day):
    kind: Literal['opening', 'deposit', 'withdraw', 'buy', 'sell', 'dividend', 'fx', 'transfer', 'cash_transfer', 'adjust']
    account_id: p.Label
    external_id: str = Field(pattern=r'^[A-Za-z0-9_.:/-]{1,100}$')
    snapshot_id: int | None = Field(default=None, gt=0)
    target_id: p.Label | None = None
    symbol: p.Symbol | None = None
    shares: int | None = Field(default=None, gt=0, lt=10**12)
    price: str | None = Field(default=None, pattern=r'^(0|[1-9][0-9]{0,7})(\.[0-9]{1,6})?$')
    currency: p.Currency | None = None
    amount: p.Money | None = None
    received: p.Money | None = None
    fee: p.Money = '0'
    tax: p.Money | None = None
    note: str = Field(default='', max_length=200)

    @model_validator(mode='after')
    def fields(self):
        data = self.model_dump(exclude_none=True)
        if {k for k in ('target_id','symbol','shares','price','currency','amount','received') if k in data} != FIELDS[self.kind]:
            raise ValueError('流水字段不匹配')
        if self.target_id == self.account_id or (self.snapshot_id and self.kind != 'opening'):
            raise ValueError('账户或期初无效')
        if any(D(data[k]) <= 0 for k in ('price','amount','received') if k in data):
            raise ValueError('必须为正数')
        if D(self.fee) and self.kind not in ('buy','sell','dividend','fx'):
            raise ValueError('费用字段不适用')
        if (self.kind == 'dividend') != (self.tax is not None):
            raise ValueError('分红须明确实扣税额，无扣税填 0')
        if self.kind == 'adjust' and not self.note.strip():
            raise ValueError('股数调整须注明依据')
        return self


class Post(p.Input):
    source: str = Field(default='manual', pattern=r'^[a-z][a-z0-9_.-]{0,39}$')
    entries: list[Entry] = Field(default_factory=list, max_length=500)
    void_id: int | None = Field(default=None, gt=0)
    reason: str = Field(default='', max_length=200)
    digest: str | None = Field(default=None, pattern='^[0-9a-f]{64}$')


def trading(rows, aid, day):
    return any(not r['voided_at'] and r['day'] <= day and r['kind'] != 'balance'
               and aid in (r['account_id'], r.get('target_id')) for r in rows)


def balance_entry(db, owner, aid, day, sid, stamp):
    db.execute("""INSERT INTO account_entry(owner_id,account_id,day,kind,snapshot_id,source,external_id,fee,note,recorded_at)
                  VALUES(?,?,?,'balance',?,'reconciliation',?,'0','收盘余额',?)""",
               (owner, aid, day, sid, str(sid), stamp))


def entry_data(row):
    return {k:v for k,v in dict(row).items() if k!='owner_id' and (v is not None or k in ('voided_at','void_reason'))}


def insert_entry(db, owner, e, source, stamp, eid=None, voided=None, reason=None):
    return db.execute("""INSERT INTO account_entry
        (id,owner_id,account_id,target_id,day,kind,snapshot_id,source,external_id,symbol,instrument_id,name,
        channel,target_channel,shares,price,currency,amount,received,fee,tax,note,recorded_at,voided_at,void_reason)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (eid,owner,e['account_id'],e.get('target_id'),e['day'],e['kind'],e.get('snapshot_id'),source,
         e['external_id'],e.get('symbol'),e.get('instrument_id'),e.get('name'),e.get('channel'),
         e.get('target_channel'),e.get('shares'),e.get('price'),e.get('currency'),e.get('amount'),
         e.get('received'),e['fee'],e.get('tax'),e['note'],stamp,voided,reason)).lastrowid


def rebuild(db, owner, pid):
    """Rebuild only this portfolio, inside the write transaction (including both transfer legs)."""
    rows = entries(db, owner, pid)
    books = replay(db, owner, rows)
    db.execute('DELETE FROM portfolio_daily WHERE owner_id=? AND portfolio_id=?', (owner,pid))
    db.execute("""DELETE FROM account_balance WHERE owner_id=? AND account_id IN
               (SELECT id FROM account WHERE owner_id=? AND portfolio_id=?)""", (owner,owner,pid))
    for aid, b in books.items():
        db.execute('INSERT INTO account_balance VALUES(?,?,?,?,?,?,?)',
                   (owner,aid,b['day'],b['opening'],b['snapshot_id'],b['updated'],b['traded']))
        for v in b['positions'].values():
            cost = v['cost'] or {}
            db.execute('INSERT INTO position VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                       (owner,aid,p.ticker(v['symbol']),v['instrument_id'],v['shares'],v['verified_day'],v['channel'],
                        *p.cost_fields(v),cost.get('basis'),cost.get('source')))
        db.executemany('INSERT INTO cash_balance VALUES(?,?,?,?)',
                       [(owner,aid,k,p.cents(v)) for k,v in b['cash'].items()])


def current_books(db, owner, pid, day):
    args = (owner,pid)
    balances = db.execute("""SELECT b.* FROM account_balance b JOIN account a
          ON a.id=b.account_id AND a.owner_id=b.owner_id WHERE b.owner_id=? AND a.portfolio_id=?""",args).fetchall()
    if any(b['day'] > day for b in balances):
        return replay(db,owner,entries(db,owner,pid,day))
    books = {}
    for b in balances:
        aid = b['account_id']
        positions = {}
        for row in db.execute('SELECT * FROM position WHERE owner_id=? AND account_id=? ORDER BY ticker',(owner,aid)):
            v = p.read_position(row)
            positions[v['symbol']] = dict(v, verified_day=row['verified_day'])
        cash = {k:p.money(D(c)/100) for k,c in db.execute(
            'SELECT currency,cents FROM cash_balance WHERE owner_id=? AND account_id=?',(owner,aid))}
        books[aid] = dict(b,positions=positions,cash=cash)
    return books


def entries(db, owner, pid, end=None):
    rows = db.execute("""SELECT e.* FROM account_entry e
                       JOIN account a ON a.owner_id=e.owner_id AND a.id=e.account_id
                       WHERE e.owner_id=? AND a.portfolio_id=? AND (? IS NULL OR e.day<=?)
                       ORDER BY e.day,e.id""", (owner, pid, end, end))
    return [entry_data(r) for r in rows]


def native(symbol):
    return 'HKD' if symbol.startswith('HK.') else 'CNY'


def basis(pos):
    cost = pos['cost']
    if cost and cost['currency'] == native(pos['symbol']):
        return D(cost['amount'])


def cash(book, ccy, delta):
    balance = D(book['cash'].get(ccy, 0)) + delta
    if balance < 0:
        p.fail(f'{ccy} 现金不足，差 {p.money(-balance)}')
    if balance >= 10**14:
        p.fail('现金超出记账范围')
    book['cash'][ccy] = p.money(balance)


def add(book, e, cost, verified, diluted=False):
    s = e['symbol']
    old = book['positions'].get(s)
    n = e['shares']
    if old:
        if old['instrument_id'] != e['instrument_id']:
            p.fail('同代码证券身份冲突')
        n += int(old['shares'])
        diluted = diluted or bool(old['cost'] and old['cost']['basis'] == 'diluted')
        prev = basis(old)
        cost = prev + cost if prev is not None and cost is not None else None
        verified = min(verified, old['verified_day'])
    if n >= 10**12 or (cost is not None and abs(cost) >= 10**14):
        p.fail('股数或成本超出记账范围')
    book['positions'][s] = dict(symbol=s, instrument_id=e['instrument_id'], shares=str(n),
        channel=e.get('target_channel') or e.get('channel') or (old and old['channel']), verified_day=verified,
        cost=None if cost is None else dict(amount=p.money(cost), unit_amount=p.unit_amount(cost, n), currency=native(s),
            basis='diluted' if diluted else 'remaining', source='流水摊薄' if diluted else '流水移动加权'))


def apply(db, owner, books, e):
    aid, day, kind = e['account_id'], e['day'], e['kind']
    if kind in ('opening', 'balance'):
        sid = e.get('snapshot_id')
        snap = p.snapshot(db, owner, aid, day, sid) if sid else None
        if aid in books and books[aid]['traded']:
            p.fail('补录交易跨越已确认的收盘余额，请先核对起始日期')
        if sid and (not snap or snap['as_of'] != day or (kind == 'opening' and not (
                snap['cash_complete'] and snap['positions_complete']))):
            p.fail('期初须为该账户当日已完整确认的快照')
        for v in snap['positions'] if snap else ():
            if v['cost']:
                v['cost'].update(basis='diluted', source='券商摊薄')
        books[aid] = dict(opening=day, snapshot_id=sid, traded=kind=='opening',
            complete=not snap or bool(snap['cash_complete'] and snap['positions_complete']), cash=snap['cash'] if snap else {'CNY':'0.00'},
            positions={v['symbol']: dict(v, verified_day=day) for v in snap['positions']} if snap else {}, ids=[])
    for key in [aid] + ([e['target_id']] if e.get('target_id') else []):
        if key not in books:
            p.fail(f'{day} 流水缺少期初，请先启用相关账户')
        b = books[key]
        if kind not in ('opening','balance'):
            if not b['complete']:
                p.fail('请先完整确认期初持仓和现金')
            b['traded'] = True
        if kind not in ('opening','balance') and b['snapshot_id'] and day == b['opening']:
            p.fail('快照为收盘余额，只能从次日起记账')
        b['ids'].append(e['id'])
        b['updated'] = e['recorded_at']
        b['day'] = day
    book = books[aid]
    if kind in ('opening','balance'):
        return
    s, n = e.get('symbol'), e.get('shares')
    ccy = e.get('currency') or native(s)
    amt, fee = D(e.get('amount', 0)), D(e['fee']) + D(e.get('tax', 0))
    if kind in ('deposit', 'withdraw', 'dividend', 'fx', 'cash_transfer'):
        if kind == 'dividend' and fee > amt:
            p.fail('股息扣税费用不能超过税前金额')
        delta = (amt if kind in ('deposit','dividend') else -amt) - fee
        cash(book, ccy, delta)
        if kind == 'fx':
            cash(book, 'HKD' if ccy == 'CNY' else 'CNY', D(e['received']))
        if kind == 'cash_transfer':
            cash(books[e['target_id']], ccy, amt)
        e['cash_delta'] = p.money(delta)
        return
    if kind in ('buy','sell'):
        gross = D(p.money(D(e['price']) * n))
        if not gross:
            p.fail('成交金额不足一分')
        delta = (-gross if kind == 'buy' else gross) - fee
        cash(book, ccy, delta)
        e['cash_delta'] = p.money(delta)
    if kind == 'buy':
        add(book, e, -delta, day)
        return
    pos = book['positions'].get(s)
    if not pos or pos['instrument_id'] != e['instrument_id']:
        p.fail(f'{day} {s} 无匹配持仓，须核实期初股数和身份')
    if kind == 'adjust':
        pos.update(shares=str(n), verified_day=day)
        if pos['cost']:
            pos['cost']['unit_amount'] = p.unit_amount(pos['cost']['amount'], n)
        return
    held = int(pos['shares'])
    if n > held:
        p.fail(f'{day} {s} 持仓不足，当前 {held} 股')
    diluted = bool(pos['cost'] and pos['cost']['basis'] == 'diluted')
    total = basis(pos)
    moved = D(p.money(total * n / held)) if total is not None else None
    if kind == 'transfer':
        add(books[e['target_id']], e, moved, pos['verified_day'], diluted)
    else:
        e['realized'] = p.money(delta - moved) if moved is not None and not diluted else None
    if held == n:
        del book['positions'][s]
    else:
        pos['shares'] = str(held - n)
        if moved is not None:
            left = total - (delta if diluted and kind == 'sell' else moved)
            if abs(left) >= 10**14:
                p.fail('成本超出记账范围')
            pos['cost'].update(amount=p.money(left), unit_amount=p.unit_amount(left, held - n),
                               source='流水摊薄' if diluted else '流水移动加权')
        else:
            pos['cost'] = None


def replay(db, owner, rows):
    books = {}
    with localcontext() as ctx:
        ctx.prec = 60
        for e in rows:
            if not e['voided_at']:
                apply(db, owner, books, e)
    return books


def balance(book, region):
    positions = [dict(pos, channel=p.channel(region, s)) if region else pos
                 for s, pos in book['positions'].items()]
    return dict(opening=book['opening'], positions=positions, cash=book['cash'],
                snapshot_id=book['snapshot_id'], sha256=p.digest(book))


def rolled(db, owner, pid, day):
    accounts = p.members(db, owner, pid, day)
    books = current_books(db,owner,pid,day)
    for a in accounts:
        b = books.get(a['id'])
        if not b:
            a.update(snapshot=None, source='missing')
            continue
        confirmed = None
        if b['snapshot_id']:
            confirmed = db.execute("SELECT * FROM reconciliation WHERE id=? AND owner_id=? AND account_id=?",
                                   (b['snapshot_id'],owner,a['id'])).fetchone()
        a['source'] = 'ledger' if b['traded'] else ('confirmed' if b['day']==day else 'carried')
        a['snapshot'] = dict(positions=sorted(b['positions'].values(),key=lambda x:p.ticker(x['symbol'])),
            cash=b['cash'], as_of=day if b['traded'] else b['day'], opening=b['opening'],
            positions_complete=bool(not confirmed or confirmed['positions_complete']),
            cash_complete=bool(not confirmed or confirmed['cash_complete']), confirmed_at=b['updated'],
            reason='交易流水' if b['traded'] else confirmed['reason'])
    return accounts


def journal(db, owner, pid, day):
    members = p.members(db, owner, pid, day)
    regions = {a['id']: a['region'] for a in members}
    rows = entries(db, owner, pid, day)
    books = replay(db, owner, rows)
    balances = {}
    for aid in regions.keys() & books.keys():
        b = books[aid]
        if not b['complete']:
            continue
        data = dict(balance(b, regions[aid]), traded=b['traded'])
        data['results'] = {}
        for ccy in ('CNY', 'HKD'):
            active = [e for e in rows if not e['voided_at'] and e['account_id'] == aid
                      and e['kind'] in ('sell','dividend') and (e.get('currency') or native(e['symbol'])) == ccy]
            sales = [e['realized'] for e in active if e['kind'] == 'sell']
            data['results'][ccy] = dict(
                realized=None if None in sales else p.money(sum(map(D, sales), D(0))),
                dividends=p.money(sum((D(e['cash_delta']) for e in active if e['kind'] == 'dividend'), D(0))))
        actual = p.snapshot(db, owner, aid, day)
        if actual and actual['id'] != b['snapshot_id'] and actual['as_of'] >= b['opening']:
            when = actual['as_of']
            then = b if when == day else replay(db, owner, [r for r in rows if r['day'] <= when])[aid]
            held = {v['symbol']: int(v['shares']) for v in actual['positions']}
            expected = {k: int(v['shares']) for k, v in then['positions'].items()}
            diff = [dict(key=k, actual=held.get(k, 0), expected=expected.get(k, 0))
                    for k in sorted(held.keys() | expected.keys()) if held.get(k, 0) != expected.get(k, 0)]
            for k in ('CNY', 'HKD'):
                value = actual['cash'].get(k, '0.00')
                want = then['cash'].get(k, '0.00')
                if value != want:
                    diff.append(dict(key=k, actual=value, expected=want))
            complete = bool(actual['positions_complete'] and actual['cash_complete'])
            data['reconciliation'] = dict(day=when, revision=actual['revision'], complete=complete,
                                          differences=diff if complete else [])
        balances[aid] = data
    return dict(balances=balances, entries=[r for r in reversed(rows)
                if r['account_id'] in regions or r.get('target_id') in regions])


def check_member(db, owner, pid, e):
    for field in ('account_id', 'target_id'):
        if field not in e:
            continue
        account = db.execute("""SELECT alias,region FROM account WHERE owner_id=? AND portfolio_id=?
            AND id=? AND start_date<=? AND (end_date IS NULL OR end_date>?)""",
            (owner, pid, e[field], e['day'], e['day'])).fetchone()
        if not account:
            p.fail('流水涉及的账户须在当日属于同一组合', 404)
        if 'symbol' in e:
            e['channel' if field=='account_id' else 'target_channel'] = p.channel(account['region'], e['symbol'])


def post(owner, pid, req):
    if (not req.entries and not req.void_id) or (req.void_id and not req.reason.strip()):
        p.fail('请提交流水，撤销须填写原因')
    records = []
    with connect() as db:
        p.require(db, owner, pid)
        for row in req.entries:
            row.validate_day()
            e = row.model_dump(exclude_none=True)
            check_member(db, owner, pid, e)
            records.append(e)
    symbols = {e['symbol'] for e in records if 'symbol' in e}
    if symbols:
        dates = [e['day'] for e in records if 'symbol' in e]
        first, last = min(dates), max(dates)
        if first == last:
            prices = p.quotes(p.market(last, symbols, last))
            daily = {}
        else:
            days = (date.fromisoformat(last) - date.fromisoformat(first)).days + 1
            if days > 3660 or days * (len(symbols) + 2) > 120000:
                p.fail('跨日导入过大，请分批提交')
            body = p.market(last, symbols, first, history=first)
            prices = p.quotes(body)
            daily = {r['day']: r['prices'] for r in body['history'] or []}
        for e in records:
            if 'symbol' in e:
                q = prices.get(e['symbol'])
                row = daily.get(e['day'], {}).get(e['symbol'])
                if (not q or q['price_status'] == 'before_listing'
                        or (first != last and (not row or row['instrument_id'] != q['instrument_id']))):
                    p.fail(e['symbol'] + ' 缺少明确证券身份')
                e.update(instrument_id=q['instrument_id'], name=q['name'])
    with connect(write=True) as db:
        before = entries(db, owner, pid)
        original = replay(db, owner, before)
        db.execute('SAVEPOINT preview')
        affected, added = set(), []
        if req.source == 'reconciliation':
            p.fail('保留的对账来源')
        if req.void_id:
            old = next((e for e in before if e['id'] == req.void_id), None)
            if not old:
                p.fail('找不到该笔流水', 404)
            if old['kind']=='balance':
                p.fail('请通过账户与持仓更正收盘余额')
            if old['voided_at']:
                p.fail('该流水已撤销', 409)
            affected.update([old['account_id'], old.get('target_id')])
            db.execute('UPDATE account_entry SET voided_at=?,void_reason=? WHERE owner_id=? AND id=?',
                       (p.now(), req.reason.strip(), owner, req.void_id))
        for e in records:
            check_member(db, owner, pid, e)
            aid = e['account_id']
            prev = db.execute("""SELECT * FROM account_entry
                WHERE owner_id=? AND account_id=? AND source=? AND external_id=?""",
                (owner, aid, req.source, e['external_id'])).fetchone()
            if prev:
                item = {k:v for k,v in entry_data(prev).items() if k not in ('id','source','recorded_at','voided_at','void_reason')}
                derived = dict(name=None, channel=None, target_channel=None)
                if prev['voided_at'] or dict(item, **derived) != dict(e, **derived):
                    p.fail('来源流水号已撤销或内容冲突，请核对原记录', 409)
                continue
            if e['kind'] == 'opening':
                snap = p.snapshot(db, owner, aid, e['day'])
                if (snap and snap['id'] != e.get('snapshot_id')) or (not snap and e.get('snapshot_id')):
                    p.fail('已有确认余额，请选择其业务日期和最新版本作为期初', 409)
                if db.execute("""SELECT 1 FROM account_entry WHERE owner_id=? AND account_id=?
                                  AND kind='opening' AND voided_at IS NULL""", (owner, aid)).fetchone():
                    p.fail('该账户已启用流水，请勿重复设置期初', 409)
            affected.update([aid, e.get('target_id')])
            added.append(insert_entry(db, owner, e, req.source, p.now()))
        after = entries(db, owner, pid)
        books = replay(db, owner, after)
        affected.discard(None)
        if not req.digest:
            db.execute('ROLLBACK TO preview')
        accounts = [dict(row) for row in db.execute("""SELECT id,alias,region,start_date,end_date FROM account
                    WHERE owner_id=? AND portfolio_id=? ORDER BY id""", (owner, pid))]
        regions = {a['id']: a['region'] for a in accounts}
        token = p.digest([owner, pid, before, req.model_dump(exclude={'digest'}), records, accounts])
        if req.digest and affected and req.digest != token:
            p.fail('流水记录或预览内容已变化，请重新预览', 409)
        if req.digest and affected:
            rebuild(db,owner,pid)
        changes = [dict(id=k, before=balance(original[k], regions[k]) if k in original else None,
                        after=balance(books[k], regions[k]) if k in books else None) for k in sorted(affected)]
        return dict(saved=len(added) if req.digest else 0, skipped=len(records)-len(added),
                    digest=token, changes=changes, entries=[r for r in after if r['id'] in added])
