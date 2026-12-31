"""本地证券标识与只读行情查询，自选与组合共用。"""
from datetime import date, timezone, timedelta
from decimal import Decimal as D
import json
import os
from pathlib import Path
import subprocess
from threading import BoundedSemaphore
from typing import Annotated

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from data_sources.paths import workspace_path

ROOT = Path(__file__).resolve().parents[3]
CNY_ZONE = timezone(timedelta(hours=8))
QUOTE_SLOT = BoundedSemaphore(1)
MAX_SYMBOLS = 2000
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Symbol = Annotated[str, Field(pattern=r'^((?:6[0-9]{5}|5[012368][0-9]{4}|551[0-9]{3})\.SH|(?:[03][0-9]{5}|1[56][0-9]{4})\.SZ|0[0-9]{4}\.HK)$')]


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


def fail(message, status=422):
    raise HTTPException(status, message)


def dump(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False, default=str)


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
        fail('本机行情暂不可读，请稍后刷新', 503)
    finally:
        QUOTE_SLOT.release()


def quotes(body):
    rows = {}
    for row in body['prices'] or []:
        if row['list_code'] != 'benchmark':
            code = row['symbol']
            rows[code] = None if code in rows else row
    return rows
