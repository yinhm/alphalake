"""私有组合。访问密钥仅用于签发当前浏览器的独立会话。"""
import hmac
import os
import re
import secrets
import sqlite3
import stat
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders

from application import ledger, portfolio as p, portfolio_returns, portfolio_compare
from application.store import connect, database_path

KEY = p.ROOT / 'config' / 'portfolio.token'
PREFIX = '/api/portfolios'
COOKIE = 'portfolio_session'
WATCH = '/api/watchlist'
SESSION_SECONDS = 30 * 86400
router = APIRouter(prefix=PREFIX, include_in_schema=False)


def authorize(request: Request):
    scope, headers = request.scope, request.headers
    host = headers.get('host', '')
    origin = scope['scheme'] + '://' + host
    local = re.fullmatch(r'(localhost|127\.0\.0\.1|\[::1\])(:[0-9]{1,5})?', host)
    if local:
        if (not request.client or request.client.host not in ('127.0.0.1', '::1')
                or any(k == 'forwarded' or k.startswith('x-forwarded-') for k in headers)):
            return 403
    elif scope['scheme'] != 'https' or not re.fullmatch(r'([a-zA-Z0-9.-]+|\[[a-fA-F0-9:]+\])(:[0-9]{1,5})?', host):
        return 403
    if (request.method not in ('GET', 'POST')
            or len(headers.getlist('host')) != 1 or len(headers.getlist('origin')) > 1
            or headers.get('sec-fetch-site', 'same-origin') != 'same-origin'
            or ((request.method == 'POST' or 'origin' in headers) and headers.get('origin') != origin)):
        return 403
    try:
        for path in (KEY, database_path()):
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                return 503
        key = KEY.read_bytes().strip()
        if not re.fullmatch(rb'[A-Za-z0-9_-]{43}', key):
            return 503
    except OSError:
        return 503

    def digest(token):
        return hmac.digest(key, (origin + '\0' + token).encode(), 'sha256').hex()

    token = request.cookies.get(COOKIE, '')
    scope['session_digest'] = digest(token)
    if request.method == 'POST' and scope['path'] == PREFIX + '/session':
        if len(headers.getlist('authorization')) != 1 or not secrets.compare_digest(
                headers['authorization'].encode(), b'Bearer ' + key):
            return 401
        scope['new_session'] = secrets.token_urlsafe(32)
        scope['new_digest'] = digest(scope['new_session'])
        return
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}', token):
        return 401
    with connect() as db:
        if not db.execute('SELECT 1 FROM portfolio_session WHERE digest=? AND expires_at>?',
                          (scope['session_digest'], int(time.time()))).fetchone():
            return 401
    scope['portfolio_owner'] = 'local'


class PrivatePortfolio:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        if scope['path'] in ('/portfolio','/screen') or scope['path'].startswith('/portfolio/'):
            async def page(message):
                if message['type'] == 'http.response.start':
                    headers = MutableHeaders(scope=message)
                    headers['Referrer-Policy'] = 'no-referrer'
                    headers['X-Frame-Options'] = 'DENY'
                    headers['Content-Security-Policy'] = "frame-ancestors 'none'"
                await send(message)
            return await self.app(scope, receive, page)
        if not scope['path'].startswith((PREFIX, WATCH)):
            return await self.app(scope, receive, send)

        async def private(message):
            if message['type'] == 'http.response.start':
                headers = MutableHeaders(scope=message)
                headers['Cache-Control'] = 'private, no-store'
                headers['X-Content-Type-Options'] = 'nosniff'
                for name in list(headers):
                    if name.startswith('access-control-'):
                        del headers[name]
            await send(message)

        try:
            if scope['path'].startswith(WATCH):
                request = Request(scope)
                if request.method == 'POST' and (
                    request.headers.get('sec-fetch-site', 'same-origin') != 'same-origin'
                    or request.headers.getlist('origin') not in ([], [str(request.base_url).rstrip('/')])
                ):
                    return await JSONResponse({'detail': '请在本站编辑自选'}, 403)(scope, receive, private)
                return await self.app(scope, receive, private)
            status = await run_in_threadpool(authorize, Request(scope))
            if status:
                message = {403: '请通过 HTTPS 或本机地址同源访问组合', 401: '请重新验证组合访问密钥',
                           503: '用户库或组合密钥未就绪，请检查初始化与文件权限'}[status]
                return await JSONResponse({'detail': message}, status)(scope, receive, private)
            await self.app(scope, receive, private)
        except sqlite3.IntegrityError:
            await JSONResponse({'detail': '名称已占用或记录冲突，请检查后重试'}, 409)(scope, receive, private)
        except (sqlite3.Error, OSError, ValueError):
            await JSONResponse({'detail': '私有数据暂不可用，请核对本机用户库'}, 503)(scope, receive, private)


class Create(p.Input):
    name: p.Label


@router.post('/session')
def login(request: Request):
    now = int(time.time())
    with connect(write=True) as db:
        db.execute('DELETE FROM portfolio_session WHERE expires_at<=? OR digest=?',
                   (now, request.scope['session_digest']))
        db.execute('INSERT INTO portfolio_session VALUES(?,?)',
                   (request.scope['new_digest'], now + SESSION_SECONDS))
    response = JSONResponse({'ok': True})
    response.set_cookie(COOKIE, request.scope['new_session'], max_age=SESSION_SECONDS, path=PREFIX,
                        secure=request.scope['scheme'] == 'https', httponly=True, samesite='strict')
    return response


@router.post('/logout')
def logout(request: Request):
    with connect(write=True) as db:
        db.execute('DELETE FROM portfolio_session WHERE digest=?', (request.scope['session_digest'],))
    response = JSONResponse({'ok': True})
    response.delete_cookie(COOKIE, path=PREFIX, secure=request.scope['scheme'] == 'https',
                           httponly=True, samesite='strict')
    return response


@router.get('')
def catalog(request: Request):
    with connect() as db:
        return p.catalog(db, request.scope['portfolio_owner'])


@router.post('')
def create(request: Request, data: Create):
    with connect(write=True) as db:
        return p.create(db, request.scope['portfolio_owner'], data.name)


@router.get('/{pid}')
def detail(request: Request, pid: str, day: str):
    with connect() as db:
        return p.detail(db, request.scope['portfolio_owner'], pid, day)


@router.post('/{pid}/accounts')
def add_account(request: Request, pid: str, data: p.NewAccount):
    with connect(write=True) as db:
        return p.add_account(db, request.scope['portfolio_owner'], pid, data)


@router.post('/{pid}/accounts/{aid}')
def edit_account(request: Request, pid: str, aid: str, data: p.AccountEdit):
    with connect(write=True) as db:
        return p.edit_account(db, request.scope['portfolio_owner'], pid, aid, data)


@router.post('/{pid}/accounts/{aid}/close')
def close_account(request: Request, pid: str, aid: str, data: p.Day):
    with connect(write=True) as db:
        return p.close_account(db, request.scope['portfolio_owner'], pid, aid, data)


@router.post('/{pid}/snapshots')
def snapshots(request: Request, pid: str, data: p.Batch):
    return p.confirm(request.scope['portfolio_owner'], pid, data)


@router.post('/{pid}/entries')
def post_entries(request: Request, pid: str, data: ledger.Post):
    return ledger.post(request.scope['portfolio_owner'], pid, data)


@router.post('/{pid}/performance')
def performance(request: Request, pid: str, data: portfolio_returns.Period):
    return portfolio_returns.performance(request.scope['portfolio_owner'], pid, data, save=False)


@router.post('/simulate')
def simulate(data: portfolio_compare.Simulation):
    return portfolio_compare.sandbox(data)


@router.get('/{pid}/view')
def view(request: Request, pid: str, day: str):
    return p.view(request.scope['portfolio_owner'], pid, day)


@router.post('/{pid}/limits')
def limit(request: Request, pid: str, data: p.Limit):
    return p.view(request.scope['portfolio_owner'], pid, data.day, data)


@router.post('/{pid}/stress')
def stress(request: Request, pid: str, data: p.Shock):
    return p.view(request.scope['portfolio_owner'], pid, data.day, data)


@router.post('/{pid}/decisions')
def decision(request: Request, pid: str, data: p.Decision):
    return p.view(request.scope['portfolio_owner'], pid, data.day, data)


@router.get('/{pid}/risk')
def risk(request: Request, pid: str, day: str, window: int = 60, mode: str = 'issuer'):
    from application.portfolio_analysis import risk as analyze

    if window not in (60, 120, 250) or mode not in ('issuer', 'security'):
        p.fail('请选择有效的观察区间和分组')
    v = p.view(request.scope['portfolio_owner'], pid, day)
    symbols = {r['symbol'] for r in v['lines'] if r['issuer']}
    start = p.lookback(day, window * 2 + 40)
    if (window * 2 + 41) * (len(symbols) + 4) > 120000:
        p.fail('超出批量查询上限，请缩短区间')
    return analyze(v, p.market(day, symbols, start, start), window, mode)


@router.get('/{pid}/fundamentals')
def fundamentals(request: Request, pid: str, day: str):
    from application.portfolio_analysis import fundamentals as analyze

    v = p.view(request.scope['portfolio_owner'], pid, day)
    symbols = {r['symbol'] for r in v['lines'] if r['issuer']}
    since = p.lookback(day, 365)
    return analyze(v, p.market(day, symbols, since, fundamentals=True) if symbols else {})
