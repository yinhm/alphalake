"""按账户确认，按组合聚合。所有金额在汇总前保持原精度。"""
from collections import defaultdict
from datetime import date, datetime, timezone, timedelta
from decimal import Decimal as D, ROUND_HALF_UP, localcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from threading import BoundedSemaphore
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from application.store import connect
from data_sources.paths import workspace_path
from data_sources.research_reports import ResearchError, file_digest
from data_sources.us_cn_hk_db import get_db_path
from data_sources.valuation_results import read_dataset, STORY_STATES

ROOT = Path(__file__).resolve().parents[3]
CNY_ZONE = timezone(timedelta(hours=8))
QUOTE_SLOT = BoundedSemaphore(1)
MAX_SYMBOLS = 2000
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Money = Annotated[str, Field(pattern=r'^(0|[1-9][0-9]{0,13})(\.[0-9]{1,2})?$')]
Symbol = Annotated[str, Field(pattern=r'^(sh(?:6[0-9]{5}|5[012368][0-9]{4}|551[0-9]{3})|sz(?:[03][0-9]{5}|1[56][0-9]{4})|HK\.0[0-9]{4})$')]
Currency = Literal['CNY', 'HKD']
Region = Literal['mainland', 'hongkong']


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Cost(Input):
    unit_amount: str = Field(pattern=r'^-?(0|[1-9][0-9]{0,13})(\.[0-9]{1,15})?$')
    currency: Currency


class Holding(Input):
    symbol: Symbol
    shares: str = Field(pattern=r'^[1-9][0-9]{0,11}$')
    cost: Cost | None = None


class Balance(Input):
    id: Label
    previous_id: int | None = Field(gt=0)
    positions: list[Holding] = Field(max_length=600)
    cash: dict[Currency, Money]


class Day(Input):
    day: str = Field(pattern=r'^\d{4}-\d\d-\d\d$')

    def validate_day(self):
        try:
            d = date.fromisoformat(self.day)
        except ValueError:
            fail('日期格式有误')
        if d > datetime.now(CNY_ZONE).date():
            fail('不能在未来日期确认或计价')


class Batch(Day):
    accounts: list[Balance] = Field(min_length=1, max_length=50)


class NewAccount(Day):
    alias: Label
    region: Region


class AccountEdit(Input):
    alias: Label
    region: Region
    previous_alias: Label
    previous_region: Region | None


class ViewAction(Day):
    digest: str = Field(pattern='^[0-9a-f]{64}$')


class Limit(ViewAction):
    subject: str = Field(min_length=1, max_length=60)
    max_bp: int | None = Field(ge=0, le=10000)
    reason: str = Field(min_length=1, max_length=200)
    report_id: str | None = None


class Shock(ViewAction):
    issuer: str
    price_bp: int = Field(ge=-10000, le=100000)
    hkd_bp: int = Field(ge=-10000, le=100000)


def fail(message, status=422):
    raise HTTPException(status, message)


def dump(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False, default=str)


def digest(value):
    return sha256(dump(value).encode()).hexdigest()


def now():
    return datetime.now(CNY_ZONE).isoformat(timespec='seconds')


def money(amount):
    return str(amount.quantize(D('.01'), rounding=ROUND_HALF_UP)) if amount is not None else None


def ticker(symbol):
    return {'sh': 'SHSE:', 'sz': 'SZSE:', 'HK': 'HKEX:'}[symbol[:2]] + symbol[2:].lstrip('.')


def as_symbol(code):
    market, number = code.split(':')
    return {'SHSE': 'sh', 'SZSE': 'sz', 'HKEX': 'HK.'}[market] + number


def lookback(day, days):
    return date.fromordinal(max(1,date.fromisoformat(day).toordinal()-days)).isoformat()


def market(day, symbols, since, history=None, *, fundamentals=False):
    if len(symbols) > MAX_SYMBOLS:
        fail('本次证券超过批量查询上限')
    if not QUOTE_SLOT.acquire(timeout=3):
        fail('查价繁忙，请稍后再试', 503)
    try:
        result = subprocess.run(
            [ROOT / 'alphalake', 'portfolio-prices', workspace_path('alphalake.duckdb'),
             '--date', day, '--holdings-stdin'], capture_output=True, timeout=25, check=True,
            input=dump(dict(symbols=sorted(symbols), since=since, history=history or '', fundamentals=fundamentals)).encode(),
            env=dict(os.environ, ALPHALAKE_DUCKDB_THREADS='1', ALPHALAKE_DUCKDB_MEMORY_LIMIT='256MiB',
                     GOMAXPROCS='1', GOMEMLIMIT='128MiB'))
        body = json.loads(result.stdout, parse_float=D)
        if body['day'] != day or 'hkd' not in body or 'actions' not in body:
            raise ValueError()
        return body
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        fail('本机行情暂不可读，请稍后刷新。账户记录不受影响', 503)
    finally:
        QUOTE_SLOT.release()


def quotes(body):
    rows = {}
    for row in body['prices'] or []:
        if row['list_code'] != 'benchmark':
            code = row['symbol']
            rows[code] = None if code in rows else row
    return rows


def require(db, owner, pid):
    row = db.execute('SELECT name FROM portfolio WHERE owner_id=? AND id=?', (owner, pid)).fetchone()
    if not row:
        fail('组合不存在', 404)
    return row[0]


def create(db, owner, name):
    pid = uuid4().hex
    db.execute('INSERT INTO portfolio VALUES(?,?,?)', (owner, pid, name))
    return dict(id=pid)


def add_account(db, owner, pid, req):
    require(db, owner, pid)
    req.validate_day()
    aid = uuid4().hex
    db.execute("""INSERT INTO account(owner_id,id,portfolio_id,alias,region,start_date)
                  VALUES(?,?,?,?,?,?)""", (owner, aid, pid, req.alias, req.region, req.day))
    return dict(id=aid)


def edit_account(db, owner, pid, aid, req):
    current = db.execute('SELECT alias,region FROM account WHERE owner_id=? AND portfolio_id=? AND id=?',
                         (owner, pid, aid)).fetchone()
    if not current:
        fail('账户不存在', 404)
    if tuple(current) != (req.previous_alias, req.previous_region):
        fail('账户信息已变化，请刷新后重试', 409)
    db.execute('UPDATE account SET alias=?,region=? WHERE owner_id=? AND portfolio_id=? AND id=?',
               (req.alias, req.region, owner, pid, aid))
    return dict(id=aid)


def close_account(db, owner, pid, aid, req):
    req.validate_day()
    changed = db.execute("""UPDATE account SET end_date=?
        WHERE owner_id=? AND portfolio_id=? AND id=? AND start_date<? AND end_date IS NULL
        AND NOT EXISTS(SELECT 1 FROM account_entry e WHERE e.owner_id=account.owner_id
            AND (e.account_id=account.id OR e.target_id=account.id) AND e.voided_at IS NULL AND e.day>=?)
        AND NOT EXISTS(SELECT 1 FROM reconciliation s WHERE s.owner_id=account.owner_id
            AND s.account_id=account.id AND s.as_of>=?)""", (req.day, owner, pid, aid, req.day, req.day, req.day))
    if not changed.rowcount:
        fail('请选择开户日及最后一笔记录之后的日期，且账户尚未停用')
    return dict(id=aid)


def members(db, owner, pid, day):
    require(db, owner, pid)
    return [dict(r) for r in db.execute("""SELECT id,alias,region,start_date,end_date FROM account
        WHERE owner_id=? AND portfolio_id=? AND start_date<=? AND (end_date IS NULL OR end_date>?)
        ORDER BY rowid""", (owner, pid, day, day))]


def channel(region, symbol):
    if not region:
        fail('请先在账户设置中确认开户地区')
    if symbol.startswith('HK.'):
        return 'southbound' if region == 'mainland' else 'hongkong'
    if region == 'mainland':
        return 'mainland'
    return 'sh_connect' if symbol.startswith('sh') else 'sz_connect'


def unit_amount(total, shares):
    # 旧快照仅含总成本。保留 15 位，按最大股数回算也能精确到分。
    with localcontext() as ctx:
        ctx.prec = 40
        return format(D(total) / D(shares), '.15f').rstrip('0').rstrip('.') or '0'


def cents(value):
    return int(D(value) * 100) if value is not None else None


def cost_fields(item):
    cost = item.get('cost')
    return (cost['unit_amount'], cost['currency'], cents(cost['amount'])) if cost else (None, None, None)


def read_position(row):
    cost = None
    if row['unit_cost'] is not None:
        cost = dict(unit_amount=row['unit_cost'], currency=row['cost_currency'], amount=money(D(row['cost_cents']) / 100))
        if 'basis' in row.keys():
            cost.update(basis=row['basis'], source=row['cost_source'])
    return dict(symbol=as_symbol(row['ticker']), shares=str(row['shares']), channel=row['channel'],
                instrument_id=row['instrument_id'], cost=cost)


def snapshot(db, owner, aid, day, sid=None):
    row = db.execute("""SELECT * FROM reconciliation WHERE owner_id=? AND account_id=? AND as_of<=?
        AND (? IS NULL OR id=?) ORDER BY as_of DESC,revision DESC LIMIT 1""", (owner, aid, day, sid, sid)).fetchone()
    if not row:
        return None
    # Each confirmation references its exact predecessor. A later backfill cannot change that chain.
    chain = """WITH RECURSIVE chain(id,depth) AS (SELECT ?,0 UNION ALL
        SELECT r.parent_id,c.depth+1 FROM chain c JOIN reconciliation r USING(id)
        WHERE r.parent_id IS NOT NULL AND r.owner_id=? AND r.account_id=?) """
    args = row['id'], owner, aid
    positions = [read_position(v) for v in db.execute(chain + """SELECT * FROM (
        SELECT p.*,row_number() OVER(PARTITION BY ticker ORDER BY depth) n
        FROM reconciliation_position p JOIN chain c ON p.reconciliation_id=c.id)
        WHERE n=1 AND shares IS NOT NULL ORDER BY ticker""", args)]
    cash = {k: money(D(v) / 100) for k, v in db.execute(chain + """SELECT currency,cents FROM (
        SELECT p.*,row_number() OVER(PARTITION BY currency ORDER BY depth) n
        FROM reconciliation_cash p JOIN chain c ON p.reconciliation_id=c.id)
        WHERE n=1 AND cents IS NOT NULL""", args)}
    return dict(row, positions=positions, cash=cash)


def record_balance(db, owner, aid, day, rev, stamp, checksum, reason, old, data, sid=None):
    sid = db.execute("""INSERT INTO reconciliation VALUES(?,?,?,?,?,?,?,?,?)""",
        (sid, owner, aid, day, rev, stamp, checksum,
         old and old['id'], reason)).lastrowid
    positions = {v['symbol']:v for v in data['positions']}
    for change in differences(old, data):
        k = change['key']
        if k in ('CNY','HKD'):
            db.execute('INSERT INTO reconciliation_cash VALUES(?,?,?)', (sid,k,cents(change['after'])))
        else:
            v = positions.get(k, {})
            db.execute('INSERT INTO reconciliation_position VALUES(?,?,?,?,?,?,?,?)',
                       (sid,ticker(k),v.get('shares'),v.get('instrument_id'),v.get('channel'),*cost_fields(v)))
    return sid


def scope(db, owner, pid, day):
    return [dict(m, snapshot=snapshot(db, owner, m['id'], day)) for m in members(db, owner, pid, day)]


def catalog(db, owner):
    return dict(portfolios=[dict(r) for r in db.execute(
        'SELECT id,name FROM portfolio WHERE owner_id=? ORDER BY rowid', (owner,))],
        today=datetime.now(CNY_ZONE).date().isoformat())


def detail(db, owner, pid, day):
    Day(day=day).validate_day()
    from application.ledger import journal
    return dict(accounts=scope(db, owner, pid, day), ledger=journal(db, owner, pid, day))


def normalize(req, prices, current):
    values = {}
    for account in req.accounts:
        if account.id in values:
            fail('重复账户')
        alias = current[account.id]['alias']
        positions = {}
        for p in account.positions:
            if p.symbol in positions:
                fail(f'{alias} · {p.symbol} 重复证券，请合并为一行并填写总数量')
            quote = prices.get(p.symbol)
            item = p.model_dump()
            item['channel'] = channel(current[account.id]['region'], p.symbol)
            item['instrument_id'] = quote['instrument_id'] if quote and quote['price_status'] not in (
                'before_listing', 'delisted') else None
            if p.cost:
                with localcontext() as ctx:
                    ctx.prec = 48
                    total = money(D(p.cost.unit_amount) * D(p.shares))
                if abs(D(total)) >= 10**14:
                    fail(f'{alias} · {p.symbol} 总成本过大，请检查单位成本和数量')
                item['cost'].update(amount=total, unit_amount=format(D(p.cost.unit_amount), 'f').rstrip('0').rstrip('.')
                                    if '.' in p.cost.unit_amount else p.cost.unit_amount)
            positions[p.symbol] = item
        values[account.id] = dict(positions=sorted(positions.values(), key=lambda x: ticker(x['symbol'])),
                                  cash={k: money(D(v)) for k, v in account.cash.items()})
    return values


def differences(old, new):
    def cells(obj):
        return {**{p['symbol']: (p['shares'], p['cost'], p['channel'], p['instrument_id']) for p in obj['positions']},
                **obj['cash']}
    a = cells(old) if old else {}
    b = cells(new)
    return [dict(key=k, before=a.get(k), after=b.get(k)) for k in sorted(a.keys() | b.keys()) if a.get(k) != b.get(k)]


def confirm(owner, pid, req):
    req.validate_day()
    with connect() as db:
        allowed = {a['id'] for a in members(db, owner, pid, req.day)}
        if any(a.id not in allowed for a in req.accounts):
            fail('账户不在该日组合内', 404)
    symbols = {p.symbol for a in req.accounts for p in a.positions}
    prices = quotes(market(req.day, symbols, req.day)) if symbols else {}
    with connect(write=True) as db:
        current = {a['id']: a for a in scope(db, owner, pid, req.day)}
        if any(a.id not in current for a in req.accounts):
            fail('成员已变更，请刷新后重试', 409)
        from application import ledger
        history = ledger.entries(db, owner, pid)
        data = normalize(req, prices, current)
        warnings = []
        changed = []
        for account in req.accounts:
            aid = account.id
            value = data[aid]
            a = current[aid]
            old = a['snapshot']
            same_day = old and old['as_of'] == req.day
            if same_day and all(old[k] == v for k, v in value.items()):
                continue
            if account.previous_id != (old and old['id']):
                fail(f"{a['alias']} · 余额已变更，请刷新后重试", 409)
            changed.append(aid)
            for pos in value['positions']:
                code = pos['symbol']
                q = prices.get(code)
                if not pos['instrument_id']:
                    reason = PRICE_ERRORS.get(q['price_status']) if q else '未匹配到唯一的证券身份'
                    warnings.append(f'{code} · {reason}。请核对代码、市场和日期，暂不计价。')
                elif q['price_status'] == 'last_available':
                    warnings.append(f"{code} · 未取得所选日有效报价，按 {q['price_date']} 收盘价估算。")
                elif q['price_status'] not in ('same_day', 'closed_carried'):
                    reason = PRICE_ERRORS.get(q['price_status'], '缺报价')
                    warnings.append(f'{code} · {reason}。持仓已保存，补齐当日行情后刷新。')
                elif q['list_code'] == 'outside':
                    warnings.append(f'{code} · 不在追踪名单内，后续行情需另行同步。')
        for aid in changed:
            old, v = current[aid]['snapshot'], data[aid]
            rev = old['revision'] + 1 if old and old['as_of'] == req.day else 1
            stamp = now()
            sid = record_balance(db, owner, aid, req.day, rev, stamp, digest(v), '', old, v)
            if not ledger.trading(history, aid, req.day):
                ledger.balance_entry(db, owner, aid, req.day, sid, stamp)
        if changed:
            ledger.rebuild(db, owner, pid)
        return dict(saved=len(changed), warnings=warnings)

PRICE_ERRORS = {'calendar_missing': '缺交易日历', 'calendar_conflict': '日历与行情冲突', 'before_listing': '尚未上市',
                'delisted': '已退市', 'no_history': '无行情记录', 'open_day_missing': '开市缺价',
                'invalid_close': '收盘价异常', 'zero_volume': '成交量为零'}


def check_shares(event):
    if event['action_type'] != 'distribution':
        return event['action_type'] not in ('share_repurchase', 'new_share_issue', 'new_share_listing',
                                            'nontradable_share_listing', 'convertible_bond_listing')
    if event.get('source_action_types') and set(event['source_action_types']) - {'DIVIDEND', 'SPECIALDIVIDEND'}:
        return True
    return bool(event.get('bonus_or_split_per_10') or event.get('rights_per_10') or
                not (event.get('cash_dividend_per_10') or event.get('special_dividend_per_10')))


def report_day(value):
    return datetime.fromisoformat(value).astimezone(CNY_ZONE).date().isoformat()


def screen(db, day, securities):
    selection = db.execute('SELECT current FROM screen_selection').fetchone()
    if not securities or not selection or not selection[0]:
        return None, {}
    try:
        data, _, checksum = read_dataset(db, selection[0])
        meta = data['dataset']
        if any(not meta.get(k) or report_day(meta[k]) > day for k in ('built_at', 'information_as_of')):
            return None, {}
        rows = {}
        snapshot_matches = None
        for r in data['rows']:
            code = r['ticker']
            if code not in securities or code.startswith('HKEX:'):
                continue
            row = db.execute("""SELECT r.id,r.research_date,r.published_at FROM research_report r
                JOIN research_security s ON s.report_id=r.id WHERE r.id=? AND s.ticker=?""",
                             (r.get('report_id'), code)).fetchone()
            if not row or report_day(row['published_at']) > day or (row['research_date'] or '') > day:
                continue
            q = securities[code]
            grade = r.get('grade')
            matched = (grade in ('A', 'B') and r.get('comparison_display_status') == 'capital_date_proxy'
                       and q.get('currency') == 'CNY' and not q['issue'] and r.get('close_date') == q.get('price_date')
                       and r.get('close_cny') is not None and D(str(r['close_cny'])) == q.get('close')
                       and r.get('share_date') and r['share_date'] == r.get('financial_period')
                       and r['share_date'] <= day and r['admission'] in ('ready', 'quote_only'))
            if matched and snapshot_matches is None:
                try:
                    snapshot_matches = meta.get('sqlite_sha256') == file_digest(get_db_path())
                except OSError:
                    snapshot_matches = False
            rows[code] = dict(report_id=row[0], date=row[1], grade=grade, assumptions=r.get('assumptions') or {},
                              condition=r.get('condition_value_cny_per_share') if grade in ('A','B','C') else None,
                              share_date=r.get('share_date'),
                              status=STORY_STATES.get(r['admission'], '待核'),
                              historical=bool(grade in ('A', 'B') and not (matched and snapshot_matches)),
                              reason=r.get('reason') or r.get('comparison_display_reason'),
                              difference=r.get('descriptive_difference_pct') if matched and snapshot_matches else None)
        return dict(id=selection[0], sha256=checksum, built_at=meta['built_at']), rows
    except (ResearchError, KeyError, ValueError, TypeError):
        return dict(error='研究批次未通过核验'), {}


def totals(lines):
    known = [D(p['value']) for p in lines if p['value'] is not None]
    return sum(known, D(0)) if known or not lines else None


def weight(value, total):
    return money(value * 100 / total) if total and value is not None else None


def grouped(lines, key, total):
    groups = defaultdict(list)
    for p in lines:
        groups[p[key]].append(p)
    result = []
    for code, rows in groups.items():
        value = totals(rows)
        issue = next((r['issue'] for r in rows if r['issue']), None)
        result.append(dict(key=code, name=rows[0]['name'], amount=money(value), weight=weight(value, total),
                           fund=key in ('issuer', 'ticker') and rows[0].get('instrument_type') == 'etf', issue=issue,
                           codes=sorted({r['ticker'] for r in rows})))
    return sorted(result, key=lambda r: (not r['issue'], -D(r['amount'] or 0), r['key']))


def active_limits(db, owner, pid, day):
    return [dict(r) for r in db.execute("""SELECT id,subject,max_bp,effective_from,reason,report_id FROM (
        SELECT *,row_number() OVER(PARTITION BY subject ORDER BY effective_from DESC,id DESC) AS n
        FROM portfolio_limit WHERE owner_id=? AND portfolio_id=? AND effective_from<=?)
        WHERE n=1 AND max_bp IS NOT NULL ORDER BY subject""", (owner, pid, day))]


def set_limit(db, owner, pid, req, v):
    allowed = {a['key']: a['codes'] for a in v['issuers'] + v['securities'] + v['cash']}
    if req.subject not in allowed or not req.reason.strip():
        fail('请选择当日持仓中的观察对象并说明依据')
    if req.report_id and not any(r.get('report_id') == req.report_id and code in allowed[req.subject]
                                 for code, r in v['research'].items()):
        fail('报告与观察对象不符')
    db.execute("""INSERT INTO portfolio_limit(owner_id,portfolio_id,effective_from,subject,max_bp,reason,report_id,
        recorded_at) VALUES(?,?,?,?,?,?,?,?)""",
        (owner, pid, req.day, req.subject, req.max_bp, req.reason, req.report_id, now()))
    return dict(saved=True)


def exposure(lines, limits, total, research):
    for limit in limits:
        code = limit['subject']
        rows = [p for p in lines if code in (p['issuer'], p['ticker'])]
        amount = totals(rows)
        limit.update(name=rows[0]['name'] if rows else code, weight=weight(amount, total),
                     changed=bool(limit['report_id'] and not any(
                         research.get(p['ticker'], {}).get('report_id') == limit['report_id'] for p in rows)))
        if total:
            delta = amount - total * limit['max_bp'] / 10000
            limit.update(over=delta > 0, delta=money(delta), points=weight(delta, total))


def holdings(day, accounts, body):
    prices, fx = quotes(body), body['hkd']
    events = [dict(e, check_shares=check_shares(e)) for e in body['actions'] or []]
    lines, missing, sources = [], [], []
    for a in accounts:
        snap = a['snapshot']
        entry = dict(id=a['id'], alias=a['alias'], region=a['region'], start_date=a['start_date'], date=snap and snap['as_of'],
                     source=a['source'], total=None, confirmed_at=snap and snap['confirmed_at'],
                     reason=snap and snap['reason'])
        sources.append(entry)
        if not snap:
            missing.append(a['alias'] + ' · 截至所选日无持仓或现金记录')
            continue
        items = []
        for p in snap['positions']:
            s, quantity = p['symbol'], D(p['shares'])
            q = prices.get(s) or {}
            code = ticker(s)
            issue = None
            # 补采后只在代码全程唯一、追踪身份覆盖原确认日时为视图补配。绝不改写原持仓。
            resolved = not p['instrument_id'] and q.get('verified_from') and q['verified_from'] <= snap['as_of']
            if not resolved and (not p['instrument_id'] or q.get('instrument_id') != p['instrument_id']):
                issue = '证券身份待核，请核实后重新确认'
                q = {}
            elif any(e['symbol'] == s and e['action_date'] > p.get('verified_day', snap['as_of']) and e['check_shares'] for e in events):
                issue = '期间公司行动，须重新确认股数'
            elif q['price_status'] not in ('same_day', 'closed_carried', 'last_available') or not q['close']:
                issue = PRICE_ERRORS.get(q['price_status'], '缺报价')
            elif not q['fx_cny']:
                issue = '缺汇率'
            issuer = f"company:{q['company_id']}" if q.get('company_id') else 'single:' + code
            item = dict(q, ticker=code, symbol=s, issue=issue, issuer=issuer, quantity=p['shares'],
                        name=q.get('name') or s, cost=p['cost'],
                        channel=channel(a['region'], s) if a['region'] else p['channel'],
                        value=None if issue else quantity * q['close'] * q['fx_cny'])
            cost = p['cost']
            if not issue and cost and cost['currency'] == q['currency']:
                item['cost_delta'] = money(quantity * q['close'] - D(cost['amount']))
            items.append(item)
        for ccy, amount in snap['cash'].items():
            hkd = ccy == 'HKD'
            rate = D(fx['value']) if hkd and fx['value'] else None if hkd else D(1)
            items.append(dict(ticker='cash:' + ccy, issuer=None, name='港元现金' if hkd else '人民币现金',
                              issue=None if rate or not D(amount) else '缺汇率', currency=ccy, close=D(1),
                              quantity=amount, fx_cny=rate, fx_date=fx['fixing_date'] if hkd else day,
                              value=D(amount) * rate if rate else None if D(amount) else D(0)))
        for p in items:
            p.update(account_id=a['id'], alias=a['alias'], amount=money(p['value']))
        if not any(r['issue'] for r in items):
            entry['total'] = money(totals(items))
        lines.extend(items)
    return lines, missing, sources, events


def calculate(db, day, accounts, body, limits):
    fx = body['hkd']
    lines, missing, sources, events = holdings(day, accounts, body)
    stocks = [p for p in lines if p['issuer']]
    cash = [p for p in lines if not p['issuer']]
    lines.sort(key=lambda p: (not p['issue'], -(p['value'] or 0)))
    known = totals(lines) if lines or (sources and not missing) else None
    issues = sum(bool(p['issue']) for p in lines)
    total = None if issues or missing else known
    subtotal = totals(stocks) if (not missing
                                 and not any(p['issue'] for p in stocks)) else None
    for p in lines:
        p['weight'] = weight(p['value'], total)
    issuers = grouped(stocks, 'issuer', total)
    securities = grouped(stocks, 'ticker', total)
    batch, research = screen(db, day, {p['ticker']: p for p in reversed(lines) if p['issuer'] and p.get('instrument_type') != 'etf'})
    exposure(lines, limits, total, research)
    def ratio(items, base=total):
        return weight(totals(items), base) if total else None
    top = [r['key'] for r in issuers if not r['fund'] and not r['issue']][:5]
    return dict(pricing_date=day, known=money(known), total=money(total),
                accounts=sources, lines=lines, issuers=issuers, securities=securities, cash=grouped(cash, 'ticker', total),
                stock_total=money(subtotal), missing=missing, issues=issues, fx=fx, events=events, limits=limits,
                benchmarks=[q for q in body['prices'] or [] if q['list_code'] == 'benchmark'],
                calendar=digest(body['calendar']) if body.get('calendar') else None, batch=batch, research=research,
                top5=ratio([r for r in stocks if r['issuer'] in top]) if top else None,
                fund_weight=ratio([r for r in stocks if r.get('instrument_type') == 'etf']),
                hkd=ratio([r for r in lines if r.get('currency') == 'HKD']),
                markets=grouped([dict(r, market='CN_A' if r.get('exchange_mic') in ('XSHG', 'XSHE')
                                      else r.get('exchange_mic', '未核')) for r in stocks], 'market', total),
                linked=ratio([r for r in stocks if r['ticker'] in research], subtotal),
                comparable=ratio([r for r in stocks if research.get(r['ticker'], {}).get('difference') is not None], subtotal))


def stress(view, req):
    if view['total'] is None or ((req.issuer or req.price_bp) and not any(a['key'] == req.issuer for a in view['issuers'])):
        fail('试算需要完整计价和有效的冲击对象')
    with localcontext() as ctx:
        ctx.prec = 60
        total = change = D(0)
        for line in view['lines']:
            value = D(line['value'])
            shocked = value
            if line['issuer'] == req.issuer:
                shocked *= 1 + D(req.price_bp) / 10000
            if line['currency'] == 'HKD':
                shocked *= 1 + D(req.hkd_bp) / 10000
            total += value
            change += shocked - value
        return dict(change=money(change), impact=weight(change, total), after=money(total + change))


def difference(before, after):
    if not before or before['total'] is None or after['total'] is None:
        return None
    if {r['id'] for r in before['accounts']} != {r['id'] for r in after['accounts']}:
        return None
    def indexed(v):
        return {(p['account_id'], p['ticker']): p for p in v['lines']}
    prior, current = indexed(before), indexed(after)
    net = totals(after['lines']) - totals(before['lines'])
    result = dict(day=before['pricing_date'], net=money(net))
    if prior.keys() != current.keys() or any(e['action_date'] > before['pricing_date'] for e in after['events']):
        return result
    price = fx = balance = D(0)
    for k, line in current.items():
        old = prior[k]
        if old.get('instrument_id') != line.get('instrument_id') or not old['fx_cny'] or not line['fx_cny']:
            return result
        q, p, f = (D(old[key]) for key in ('quantity', 'close', 'fx_cny'))
        q1, p1, f1 = (D(line[key]) for key in ('quantity', 'close', 'fx_cny'))
        price += q * (p1 - p) * f
        fx += q * p1 * (f1 - f)
        balance += (q1 - q) * p1 * f1
    if price + fx + balance != net:
        raise ValueError('金额变化未闭合')
    return dict(result, price=money(price), fx=money(fx), balance=money(balance))


def previous_view(day, accounts, body):
    # 复用同一次批量取价的前日行情。行情历史行只含已通过日历及价格核验的收盘价。
    row = next((r for r in body.get('history') or [] if r['day'] == day), None)
    if not row:
        return None
    fx = D(row['fx']) if row['fx'] else None
    prices = [dict(symbol=s, instrument_id=q['instrument_id'], list_code='', close=D(q['close']) if q['close'] else None,
                   price_status='same_day', currency='HKD' if s.startswith('HK.') else 'CNY',
                   fx_cny=fx if s.startswith('HK.') else D(1))
              for s, q in row['prices'].items()]
    previous = dict(prices=prices, hkd=dict(value=fx, fixing_date=row['fixing_date']),
                    actions=[e for e in body['actions'] or [] if e['action_date'] <= day])
    lines, missing, sources, _ = holdings(day, accounts, previous)
    if missing or not lines or any(p['issue'] for p in lines):
        return None
    return dict(pricing_date=day, accounts=sources, lines=lines, total=money(totals(lines)))


class Decision(ViewAction):
    subject: str = Field(min_length=1, max_length=60)
    action: Literal['建仓', '增持', '减持', '清仓', '持有', '复盘', '设置目标', '撤销目标']
    target_bp: int | None = Field(default=None, ge=0, le=10000)
    reason: str = Field(min_length=1, max_length=1000)
    invalidation: str = Field(default='', max_length=500)
    report_id: str | None = None
    entries: list[int] = Field(default_factory=list, max_length=100)


def decisions(db, owner, pid, day):
    records = [
        dict(r, entries=[])
        for r in db.execute(
            """
        SELECT id,day,subject,name,action,weight,target_bp,reason,invalidation,report_id,recorded_at
        FROM portfolio_decision WHERE owner_id=? AND portfolio_id=? AND day<=?
        ORDER BY day DESC,id DESC""",
            (owner, pid, day),
        )
    ]
    targets = {}
    index = {r['id']: r for r in records}
    for r in records:
        if r['target_bp'] is not None or r['action'] == '撤销目标':
            targets.setdefault(r['subject'], r['target_bp'])
    if records:
        for r in db.execute(
            """SELECT d.id AS decision,e.id,e.kind,e.day,e.symbol,e.shares,e.price,e.voided_at,a.alias
            FROM portfolio_decision d JOIN decision_entry j ON d.id=j.decision_id
            JOIN account_entry e ON j.entry_id=e.id JOIN account a ON a.id=e.account_id AND a.owner_id=e.owner_id
            WHERE d.owner_id=? AND d.portfolio_id=? AND d.day<=? AND a.owner_id=d.owner_id AND a.portfolio_id=d.portfolio_id
            ORDER BY e.day,e.id""",
            (owner, pid, day),
        ):
            index[r['decision']]['entries'].append(dict(r))
    return records, {k: v for k, v in targets.items() if v is not None}


def record_decision(db, owner, pid, req, v):
    subjects = {r['key']: r for r in v['issuers'] + v['securities'] + v['cash']}
    item = subjects.get(req.subject)
    if not item:
        prior = next((r for r in v['decisions'] if r['subject'] == req.subject), None)
        if not prior:
            prior = next((r for r in v['exited'] if ticker(r['symbol']) == req.subject), None)
        if not prior or req.action not in ('撤销目标', '复盘', '清仓'):
            fail('请选择已有持仓或历史决策对象')
        item = dict(
            name=prior['name'] or req.subject, weight=None if v['total'] is None else '0.00', codes=[req.subject]
        )
    if not req.reason.strip() or (req.action == '设置目标' and req.target_bp is None):
        fail('请填写决策依据和目标比例')
    if req.action == '撤销目标' and (req.target_bp is not None or req.subject not in v['targets']):
        fail('只能撤销当前目标，撤销时不填目标比例')
    if req.report_id and not any(
        v['research'].get(c, {}).get('report_id') == req.report_id for c in item['codes']
    ):
        fail('报告与决策对象不符')
    if req.entries:
        ids = {
            r['id']
            for r in db.execute(
                """SELECT e.id,e.symbol FROM account_entry e
            JOIN account a ON a.id=e.account_id AND a.owner_id=e.owner_id
            WHERE e.owner_id=? AND a.portfolio_id=? AND e.day<=? AND e.voided_at IS NULL
            AND e.kind IN ('buy','sell')""",
                (owner, pid, req.day),
            )
            if ticker(r['symbol']) in item['codes']
        }
        if not set(req.entries) <= ids or len(set(req.entries)) != len(req.entries):
            fail('成交记录重复或不属于此持仓与日期')
    cursor = db.execute(
        """INSERT INTO portfolio_decision
        (owner_id,portfolio_id,day,subject,name,action,weight,target_bp,reason,invalidation,report_id,recorded_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            owner,
            pid,
            req.day,
            req.subject,
            item['name'],
            req.action,
            item['weight'],
            req.target_bp,
            req.reason.strip(),
            req.invalidation,
            req.report_id or None,
            now(),
        ),
    )
    db.executemany('INSERT INTO decision_entry VALUES(?,?)', [(cursor.lastrowid, i) for i in req.entries])
    return dict(id=cursor.lastrowid)


def view(owner, pid, day, action=None):
    from application.ledger import rolled

    Day(day=day).validate_day()
    with connect() as db:
        accounts = rolled(db, owner, pid, day)
        if not accounts:
            fail('所选日期没有有效账户')
        prior_day = (date.fromisoformat(day) - timedelta(days=1)).isoformat() if day > '0001-01-01' else None
        prior = (
            rolled(db, owner, pid, prior_day) if prior_day and all(a['start_date'] < day for a in accounts) else []
        )
        if {a['id'] for a in accounts} != {a['id'] for a in prior} or any(not a['snapshot'] for a in prior):
            prior = []
    snaps = [a['snapshot'] for a in accounts if a['snapshot']]
    symbols = {p['symbol'] for s in snaps for p in s['positions']}
    allow_history = True
    if prior:
        combined = symbols | {p['symbol'] for a in prior for p in a['snapshot']['positions']}
        if len(combined) <= MAX_SYMBOLS:
            symbols = combined
            snaps.extend(a['snapshot'] for a in prior)
        else:
            allow_history = False
            prior = []  # 前日对比不能挤占当日持仓的取价额度。
    since = min([day, *[s.get('opening', s['as_of']) for s in snaps]])
    if prior_day and allow_history:
        body = market(day, symbols, min(prior_day, since), prior_day)
    else:
        body = market(day, symbols, since)
    with connect(write=isinstance(action, (Limit, Decision))) as db, localcontext() as ctx:
        ctx.prec = 60
        if rolled(db, owner, pid, day) != accounts or (prior and rolled(db, owner, pid, prior_day) != prior):
            fail('计价期间持仓发生变化，请刷新', 409)
        v = calculate(db, day, accounts, body, active_limits(db, owner, pid, day))
        before = previous_view(prior_day, prior, body) if prior and v['total'] is not None else None
        v['difference'] = difference(before, v)
        from application.portfolio_analysis import daily_result

        v['daily'] = daily_result(db, owner, pid, day, prior, body) if before and not v['issues'] else None
        old_quotes = next((x['prices'] for x in body.get('history') or [] if x['day'] == prior_day), {})
        for line in v['lines']:
            old = old_quotes.get(line.get('symbol'), {})
            if (
                not line['issue']
                and old.get('close')
                and old['instrument_id'] == line.get('instrument_id')
                and line.get('price_status') == 'same_day'
            ):
                line['change'] = weight(D(line['close']) - D(old['close']), D(old['close']))
        v['decisions'], v['targets'] = decisions(db, owner, pid, day)
        held = {x['symbol'] for x in v['lines'] if x['issuer']}
        v['exited'] = [
            dict(r)
            for r in db.execute(
                """SELECT e.symbol, max(e.name) AS name
            FROM account_entry e JOIN account a ON a.id=e.account_id AND a.owner_id=e.owner_id
            WHERE a.owner_id=? AND a.portfolio_id=? AND e.kind='sell' AND e.voided_at IS NULL AND e.day<=?
            GROUP BY e.symbol""",
                (owner, pid, day),
            )
            if r['symbol'] not in held
        ]
        weights = {g['key']: g['weight'] for g in v['securities'] + v['issuers'] + v['cash']}
        for record in v['decisions']:
            record['current_weight'] = weights.get(record['subject'], '0.00' if v['total'] else None)
        v['digest'] = digest([owner, pid, v])
        if action:
            if action.day != day or v['digest'] != action.digest:
                fail('持仓、行情或观察依据已变化，请刷新后重试', 409)
            if isinstance(action, Decision):
                return record_decision(db, owner, pid, action, v)
            if isinstance(action, Limit):
                return set_limit(db, owner, pid, action, v)
            return stress(v, action)
        return json.loads(dump(v))
