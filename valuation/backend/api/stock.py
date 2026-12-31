"""个股财务只读接口。"""
import hashlib
import json
from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from data_sources.stock import pages as store

router = APIRouter(prefix='/stock', tags=['stock'])


def respond(request, function, *args, **kwargs):
    try:
        value = function(*args, **kwargs)
    except store.StockError as error:
        raise HTTPException(error.status, detail={'reason': str(error)}) from error
    encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    tag = '"' + hashlib.sha256(encoded).hexdigest() + '"'
    headers = {'ETag': tag, 'Cache-Control': 'no-cache', 'X-Content-Type-Options': 'nosniff'}
    if request.headers.get('if-none-match') == tag:
        return Response(status_code=304, headers=headers)
    return JSONResponse(value, headers=headers)


@router.get('')
def index(request: Request, q: str = Query('', max_length=160), offset: int = Query(0, ge=0, le=2147483647), limit: int = Query(50, ge=1, le=100)):
    return respond(request, store.directory, q, offset, limit)


@router.get('/metrics')
def metrics(request: Request):
    return respond(request, store.definitions)


@router.get('/{ticker}')
def detail(ticker: str, request: Request):
    return respond(request, store.detail, ticker)


@router.get('/{ticker}/financials')
def financials(ticker: str, request: Request, view: str = 'overview', basis: str = 'quarter',
               limit: int | None = Query(None, ge=1, le=40), release_id: str | None = Query(None, max_length=100)):
    return respond(request, store.financials, ticker, view, basis, limit, release_id)
