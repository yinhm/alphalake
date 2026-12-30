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
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Money = Annotated[str, Field(pattern=r'^(0|[1-9][0-9]{0,13})(\.[0-9]{1,2})?$')]
Symbol = Annotated[str, Field(pattern=r'^(sh6[0-9]{5}|sz[03][0-9]{5}|HK\.0[0-9]{4})$')]
Currency = Literal['CNY', 'HKD']
Region = Literal['mainland', 'hongkong']


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Cost(Input):
    unit_amount: str = Field(pattern=r'^(0|[1-9][0-9]{0,13})(\.[0-9]{1,15})?$')
    currency: Currency
    basis: Literal['remaining', 'diluted']
    fees: bool
    source: Label


class Holding(Input):
    symbol: Symbol
    shares: str = Field(pattern=r'^[1-9][0-9]{0,11}$')
    cost: Cost | None = None


class Balance(Input):
    id: Label
    positions_complete: bool
    cash_complete: bool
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
    reason: str = Field(default='', max_length=200)
    digest: str | None = None
    remove: bool = False


class NewAccount(Day):
    alias: Label
    region: Region


class AccountEdit(Input):
    alias: Label
    region: Region
    previous_alias: Label
    previous_region: Region | None


class Price(Day):
    mode: Literal['confirmed', 'estimate', 'ledger']


class Limit(Day):
    version: int = Field(gt=0)
    subject: str = Field(min_length=1, max_length=60)
    max_bp: int | None = Field(ge=0, le=10000)
    reason: str = Field(min_length=1, max_length=200)
    report_id: str | None = None


class Shock(Input):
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


def market(day, symbols, since, history=None):
    if len(symbols) > 2000:
        fail('本次证券超过批量查询上限')
    if not QUOTE_SLOT.acquire(timeout=3):
        fail('查价繁忙，请稍后再试', 503)
    try:
        result = subprocess.run(
            [ROOT / 'alphalake', 'portfolio-prices', workspace_path('alphalake.duckdb'),
             '--date', day, '--holdings-stdin'], capture_output=True, timeout=25, check=True,
            input=dump(dict(symbols=sorted(symbols), since=since, history=history or '')).encode(),
            env=dict(os.environ, ALPHALAKE_DUCKDB_THREADS='1', ALPHALAKE_DUCKDB_MEMORY_LIMIT='256MiB',
                     GOMAXPROCS='1', GOMEMLIMIT='128MiB'))
        body = json.loads(result.stdout, parse_float=D)
        if body['day'] != day or 'hkd' not in body or 'actions' not in body:
            raise ValueError()
        return body
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        fail('本机行情暂不可读。确认记录和已保存版本不受影响，请稍后重试', 503)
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
        fail('组合或版本不存在', 404)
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
        AND NOT EXISTS(SELECT 1 FROM account_snapshot s WHERE s.owner_id=account.owner_id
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


def snapshot(db, owner, aid, day, sid=None):
    row = db.execute("""SELECT id,as_of,revision,confirmed_at,source_sha256,positions_complete,cash_complete,reason
        FROM account_snapshot WHERE owner_id=? AND account_id=? AND as_of<=? AND (? IS NULL OR id=?)
        ORDER BY as_of DESC,revision DESC LIMIT 1""", (owner, aid, day, sid, sid)).fetchone()
    if not row:
        return None
    positions = [dict(symbol=as_symbol(p['ticker']), shares=str(p['shares']), channel=p['channel'],
                      cost=json.loads(p['cost']) if p['cost'] else None, instrument_id=p['instrument_id'])
                 for p in db.execute('SELECT * FROM position WHERE snapshot_id=? ORDER BY ticker', (row['id'],))]
    for item in positions:
        cost = item['cost']
        if cost and 'unit_amount' not in cost:
            cost['unit_amount'] = unit_amount(cost['amount'], item['shares'])
    cash = {k: money(D(v) / 100) for k, v in db.execute(
        'SELECT currency,cents FROM cash_balance WHERE snapshot_id=?', (row['id'],))}
    return dict(**row, positions=positions, cash=cash)


def scope(db, owner, pid, day):
    return [dict(m, snapshot=snapshot(db, owner, m['id'], day)) for m in members(db, owner, pid, day)]


def catalog(db, owner):
    return dict(portfolios=[dict(r) for r in db.execute(
        'SELECT id,name FROM portfolio WHERE owner_id=? ORDER BY rowid', (owner,))],
        today=datetime.now(CNY_ZONE).date().isoformat())


def detail(db, owner, pid, day):
    Day(day=day).validate_day()
    from application.ledger import journal
    return dict(accounts=scope(db, owner, pid, day), ledger=journal(db, owner, pid, day),
                history=[dict(r) for r in db.execute("""SELECT version,pricing_date,mode,created_at,
                  json_extract(result,'$.total') AS total FROM portfolio_view
                  WHERE owner_id=? AND portfolio_id=? ORDER BY version DESC""", (owner, pid))])


def normalize(req, prices, current):
    values = {}
    for account in req.accounts:
        if account.id in values:
            fail('重复账户')
        if account.cash_complete and not account.cash:
            fail('已核对的现金至少填写一个币种，零现金请填 0')
        positions = {}
        for p in account.positions:
            if p.symbol in positions:
                fail('同账户重复证券，请核对总持有股数')
            quote = prices.get(p.symbol)
            item = p.model_dump()
            item['channel'] = channel(current[account.id]['region'], p.symbol)
            item['instrument_id'] = quote['instrument_id'] if quote and quote['price_status'] not in (
                'before_listing', 'delisted') else None
            if p.cost:
                with localcontext() as ctx:
                    ctx.prec = 48
                    total = money(D(p.cost.unit_amount) * D(p.shares))
                if D(total) >= 10**14:
                    fail('该持仓总成本超出记账范围')
                item['cost'].update(amount=total, unit_amount=format(D(p.cost.unit_amount), 'f').rstrip('0').rstrip('.')
                                    if '.' in p.cost.unit_amount else p.cost.unit_amount)
            positions[p.symbol] = item
        values[account.id] = dict(positions=sorted(positions.values(), key=lambda x: ticker(x['symbol'])),
                                  cash={k: money(D(v)) for k, v in account.cash.items()},
                                  positions_complete=account.positions_complete, cash_complete=account.cash_complete)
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
    with connect(write=req.digest is not None) as db:
        current = {a['id']: a for a in scope(db, owner, pid, req.day)}
        if any(a.id not in current for a in req.accounts):
            fail('成员已变更，请重新预览', 409)
        data = normalize(req, prices, current)
        summary = []
        changed = []
        for aid, value in data.items():
            a = current[aid]
            old = a['snapshot']
            same_day = old and old['as_of'] == req.day
            if not same_day or any(old[k] != v for k, v in value.items()):
                changed.append(aid)
            changes = differences(old, value)
            warnings = [p['symbol'] for p in value['positions']
                        if not p['instrument_id'] or prices[p['symbol']]['list_code'] == 'outside']
            summary.append(dict(alias=a['alias'], changes=changes, warnings=warnings,
                                previous=old and old['as_of'], correcting=bool(same_day and aid in changed)))
        token = digest([owner, pid, req.day, req.reason, data, [current[id] for id in sorted(data)]])
        if req.digest is None:
            return dict(digest=token, summary=summary, values=data,
                        names={s: q['name'] for s, q in prices.items() if q})
        if not changed:
            return dict(saved=0)
        if token != req.digest:
            fail('预览已过期，持仓或内容已变更，请重新预览', 409)
        if any(c['after'] is None for s in summary for c in s['changes']) and not req.remove:
            fail('请明确确认移除上版缺行')
        if any(s['correcting'] for s in summary) and not req.reason.strip():
            fail('同日更正须填写原因')
        for aid in changed:
            old, v = current[aid]['snapshot'], data[aid]
            rev = old['revision'] + 1 if old and old['as_of'] == req.day else 1
            sid = db.execute("""INSERT INTO account_snapshot(owner_id,account_id,as_of,revision,confirmed_at,
                source_sha256,positions_complete,cash_complete,reason) VALUES(?,?,?,?,?,?,?,?,?)""",
                (owner, aid, req.day, rev, now(), digest(v), v['positions_complete'], v['cash_complete'], req.reason)).lastrowid
            db.executemany('INSERT INTO position(snapshot_id,ticker,shares,instrument_id,channel,cost) VALUES(?,?,?,?,?,?)',
                [(sid, ticker(p['symbol']), int(p['shares']), p['instrument_id'], p['channel'],
                  dump(p['cost']) if p['cost'] else None) for p in v['positions']])
            db.executemany('INSERT INTO cash_balance VALUES(?,?,?)',
                           [(sid, k, int(D(m) * 100)) for k, m in v['cash'].items()])
        return dict(saved=len(changed))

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
            rows[code] = dict(report_id=row[0], date=row[1], grade=grade, share_date=r.get('share_date'),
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
                           unlinked=not rows[0].get('company_id'), issue=issue,
                           codes=sorted({r['ticker'] for r in rows})))
    return sorted(result, key=lambda r: (not r['issue'], -D(r['amount'] or 0), r['key']))


def active_limits(db, owner, pid, day):
    return [dict(r) for r in db.execute("""SELECT id,subject,max_bp,effective_from,reason,report_id FROM (
        SELECT *,row_number() OVER(PARTITION BY subject ORDER BY effective_from DESC,id DESC) AS n
        FROM portfolio_limit WHERE owner_id=? AND portfolio_id=? AND effective_from<=?)
        WHERE n=1 AND max_bp IS NOT NULL ORDER BY subject""", (owner, pid, day))]


def set_limit(db, owner, pid, req):
    req.validate_day()
    v = read_view(db, owner, pid, req.version)
    allowed = {a['key']: a['codes'] for a in v['issuers'] + v['securities'] + v['cash']}
    if req.subject not in allowed or not req.reason.strip():
        fail('请选择当前版本的观察对象并说明依据')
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


def calculate(db, day, mode, accounts, body, limits):
    prices, fx = quotes(body), body['hkd']
    events = [dict(e, check_shares=check_shares(e)) for e in body['actions'] or []]
    lines, missing, sources = [], [], []
    for a in accounts:
        snap = a['snapshot']
        entry = dict(id=a['id'], alias=a['alias'], region=a['region'], start_date=a['start_date'], date=snap and snap['as_of'],
                     snapshot_id=snap and snap['id'], revision=snap and snap['revision'], total=None,
                     confirmed_at=snap and snap['confirmed_at'], reason=snap and snap['reason'],
                     sha256=snap and snap['source_sha256'])
        sources.append(entry)
        if not snap or (mode == 'confirmed' and snap['as_of'] != day):
            missing.append(a['alias'] + ' · 未确认当日余额')
            continue
        items = []
        for flag, name in [('positions_complete', '证券'), ('cash_complete', '现金')]:
            entry[flag] = bool(snap[flag])
            if not snap[flag]:
                missing.append(a['alias'] + ' · ' + name + '范围未确认')
        for p in snap['positions']:
            s, quantity = p['symbol'], D(p['shares'])
            q = prices.get(s) or {}
            code = ticker(s)
            issue = None
            if not p['instrument_id'] or q.get('instrument_id') != p['instrument_id']:
                issue = '证券身份待核，请核实后重新确认'
                q = {}
            elif any(e['symbol'] == s and e['action_date'] > p.get('verified_day', snap['as_of']) and e['check_shares'] for e in events):
                issue = '期间公司行动，须重新确认股数'
            elif q['price_status'] not in ('same_day', 'closed_carried') or not q['close']:
                issue = PRICE_ERRORS.get(q['price_status'], '缺报价')
            elif not q['fx_cny']:
                issue = '缺汇率'
            issuer = f"company:{q['company_id']}" if q.get('company_id') else 'single:' + code
            item = dict(q, ticker=code, symbol=s, issue=issue, issuer=issuer, quantity=p['shares'],
                        name=q.get('name') or s, cost=p['cost'],
                        channel=channel(a['region'], s) if a['region'] else p['channel'],
                        value=None if issue else quantity * q['close'] * q['fx_cny'])
            cost = p['cost']
            if not issue and cost and cost['basis'] == 'remaining' and cost['currency'] == q['currency']:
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
        if all((snap['positions_complete'], snap['cash_complete'])) and not any(r['issue'] for r in items):
            entry['total'] = money(totals(items))
        lines.extend(items)
    stocks = [p for p in lines if p['issuer']]
    cash = [p for p in lines if not p['issuer']]
    lines.sort(key=lambda p: (not p['issue'], -(p['value'] or 0)))
    known = totals(lines) if lines else None
    issues = sum(bool(p['issue']) for p in lines)
    total = None if issues or missing else known
    subtotal = totals(stocks) if (all(a.get('positions_complete') for a in sources)
                                 and not any(p['issue'] for p in stocks)) else None
    for p in lines:
        p['weight'] = weight(p['value'], total)
    issuers = grouped(stocks, 'issuer', total)
    securities = grouped(stocks, 'ticker', total)
    batch, research = screen(db, day, {p['ticker']: p for p in reversed(lines) if p['issuer']})
    exposure(lines, limits, total, research)
    def ratio(items, base=total):
        return weight(totals(items), base) if total else None
    top = [r['key'] for r in issuers if not r['unlinked'] and not r['issue']][:5]
    return dict(policy='close-cny-v1', pricing_date=day, mode=mode, known=money(known), total=money(total),
                accounts=sources, lines=lines, issuers=issuers, securities=securities, cash=grouped(cash, 'ticker', total),
                stock_total=money(subtotal), missing=missing, issues=issues, fx=fx, events=events, limits=limits,
                benchmarks=[q for q in body['prices'] or [] if q['list_code'] == 'benchmark'],
                calendar=digest(body['calendar']) if body.get('calendar') else None, batch=batch, research=research,
                top5=ratio([r for r in stocks if r['issuer'] in top]) if top else None,
                unlinked=ratio([r for r in stocks if not r.get('company_id')]),
                hkd=ratio([r for r in lines if r.get('currency') == 'HKD']),
                markets=grouped([dict(r, market=r.get('exchange_mic', '未核')) for r in stocks], 'market', total),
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
    result = dict(day=before['pricing_date'], version=before['version'], net=money(net))
    if prior.keys() != current.keys() or after['events']:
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


def read_view(db, owner, pid, version):
    row = db.execute('SELECT result,sha256,created_at FROM portfolio_view WHERE owner_id=? AND portfolio_id=? AND version=?',
                     (owner, pid, version)).fetchone()
    if not row:
        fail('组合或版本不存在', 404)
    if sha256(row[0].encode()).hexdigest() != row[1]:
        fail('保存的计价版本校验失败', 503)
    return dict(json.loads(row[0]), created_at=row[2], version=version)


def source(db, owner, pid, req):
    if req.mode == 'ledger':
        from application.ledger import rolled
        accounts = rolled(db, owner, pid, req.day)
    else:
        accounts = scope(db, owner, pid, req.day)
    if not accounts:
        fail('请先创建该日有效的账户')
    prior = db.execute("""SELECT version FROM portfolio_view WHERE owner_id=? AND portfolio_id=?
        AND mode=? AND pricing_date<? AND json_extract(result,'$.total') IS NOT NULL
        ORDER BY pricing_date DESC,version DESC LIMIT 1""", (owner, pid, req.mode, req.day)).fetchone()
    return accounts, active_limits(db, owner, pid, req.day), prior and prior[0]


def price(owner, pid, req):
    req.validate_day()
    with connect() as db:
        accounts, limits, prior = source(db, owner, pid, req)
        before = read_view(db, owner, pid, prior) if prior else None
    used = [a['snapshot'] for a in accounts if a['snapshot'] and
            (req.mode == 'estimate' or a['snapshot']['as_of'] == req.day)]
    symbols = {p['symbol'] for s in used for p in s['positions']}
    since = min([req.day, *[s.get('opening', s['as_of']) for s in used], *([before['pricing_date']] if before else [])])
    body = market(req.day, symbols, since)
    with connect() as db, localcontext() as ctx:
        ctx.prec = 60
        v = calculate(db, req.day, req.mode, accounts, body, [dict(r) for r in limits])
        v['difference'] = difference(before, v) if req.mode != 'estimate' else None
        payload = dump(v)
        checksum = sha256(payload.encode()).hexdigest()
        selection = db.execute('SELECT current FROM screen_selection').fetchone()
    with connect(write=True) as db:
        if source(db, owner, pid, req) != (accounts, limits, prior):
            fail('计价期间成员、确认记录或上限已变化，请重新计算', 409)
        if db.execute('SELECT current FROM screen_selection').fetchone() != selection:
            fail('计价期间研究批次已更新，请重新计算', 409)
        db.execute("""INSERT INTO portfolio_view
            SELECT ?,?,coalesce(max(version),0)+1,?,?,?,?,? FROM portfolio_view WHERE owner_id=? AND portfolio_id=?
            ON CONFLICT(owner_id,portfolio_id,sha256) DO NOTHING""",
            (owner, pid, req.day, req.mode, now(), checksum, payload, owner, pid))
        version = db.execute('SELECT version FROM portfolio_view WHERE owner_id=? AND portfolio_id=? AND sha256=?',
                             (owner, pid, checksum)).fetchone()[0]
        return read_view(db, owner, pid, version)
