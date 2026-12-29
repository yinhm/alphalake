"""仅供本机的私有组合。共享管理凭据不授予任何持仓权限。"""
import os
import re
import secrets
import sqlite3
import stat

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers, MutableHeaders

from application import portfolio as p
from application.store import connect, database_path

KEY = p.ROOT / 'config' / 'portfolio.token'
PREFIX = '/api/portfolios'
router = APIRouter(prefix=PREFIX, include_in_schema=False)


def authorize(scope):
    headers = Headers(scope=scope)
    host = headers.get('host', '')
    origin = headers.get('origin')
    if (scope['method'] not in ('GET', 'POST') or not scope.get('client') or scope['client'][0] not in ('127.0.0.1', '::1')
            or not re.fullmatch(r'(localhost|127\.0\.0\.1|\[::1\])(:[0-9]{1,5})?', host)
            or len(headers.getlist('host')) != 1 or len(headers.getlist('origin')) > 1
            or any(k == 'forwarded' or k.startswith('x-forwarded-') for k in headers)
            or headers.get('sec-fetch-site', 'same-origin') != 'same-origin'
            or origin != scope['scheme'] + '://' + host and (origin is not None or scope['method'] != 'GET')):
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
    if not secrets.compare_digest(headers.get('authorization', '').encode(), b'Bearer ' + key):
        return 401
    scope['portfolio_owner'] = 'local'


class PrivatePortfolio:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        if scope['path'].rstrip('/') == '/portfolio':
            async def page(message):
                if message['type'] == 'http.response.start':
                    headers = MutableHeaders(scope=message)
                    headers['X-Frame-Options'] = 'DENY'
                    headers['Content-Security-Policy'] = "frame-ancestors 'none'"
                await send(message)
            return await self.app(scope, receive, page)
        if not scope['path'].startswith(PREFIX):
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

        status = authorize(scope)
        if status:
            message = {403: '组合仅限本机同源访问', 401: '请使用独立的组合访问密钥',
                       503: '用户库或组合密钥未就绪，请检查本机初始化与文件权限'}[status]
            return await JSONResponse({'detail': message}, status)(scope, receive, private)
        try:
            await self.app(scope, receive, private)
        except sqlite3.IntegrityError:
            await JSONResponse({'detail': '名称已占用或记录冲突，请检查后重试'}, 409)(scope, receive, private)
        except (sqlite3.Error, OSError, ValueError):
            await JSONResponse({'detail': '组合服务暂不可用，请核对本机用户库'}, 503)(scope, receive, private)


class Create(p.Input):
    name: p.Label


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


@router.post('/{pid}/members')
def member(request: Request, pid: str, data: p.Member):
    with connect(write=True) as db:
        return p.membership(db, request.scope['portfolio_owner'], pid, data)


@router.post('/{pid}/snapshots')
def snapshots(request: Request, pid: str, data: p.Batch):
    return p.confirm(request.scope['portfolio_owner'], pid, data)


@router.post('/{pid}/views')
def price(request: Request, pid: str, data: p.Price):
    return p.price(request.scope['portfolio_owner'], pid, data)


@router.get('/{pid}/views/{version}')
def view(request: Request, pid: str, version: int):
    with connect() as db:
        return p.read_view(db, request.scope['portfolio_owner'], pid, version)


@router.post('/{pid}/limits')
def limit(request: Request, pid: str, data: p.Limit):
    with connect(write=True) as db:
        return p.set_limit(db, request.scope['portfolio_owner'], pid, data)


@router.post('/{pid}/views/{version}/stress')
def stress(request: Request, pid: str, version: int, data: p.Shock):
    return p.stress(view(request, pid, version), data)
