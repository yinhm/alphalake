"""私有自选股，与公开估值批次分开鉴权。"""
from fastapi import APIRouter
from pydantic import Field

from api.portfolios import WATCH, login, logout
from application import watchlist
from application.market import Input, Label, Symbol, fail, MAX_SYMBOLS
from application.store import connect

router = APIRouter(prefix=WATCH, include_in_schema=False)
router.post('/session')(login)
router.post('/logout')(logout)
router.get('')(watchlist.listing)


class Symbols(Input):
    tickers: list[Symbol] = Field(min_length=1, max_length=MAX_SYMBOLS)


class Batch(Symbols):
    group: int | None = Field(default=None, gt=0)


class Group(Input):
    name: Label


class Note(Input):
    ticker: Symbol
    note: str = Field(max_length=300)


@router.post('/facts')
def facts(data: Symbols):
    return watchlist.facts(list(dict.fromkeys(data.tickers)))


@router.post('/add')
def add(data: Batch):
    tickers = list(dict.fromkeys(data.tickers))
    with connect() as db:
        existing = {r[0] for r in db.execute('SELECT ticker FROM watch_item')}
    new = [t for t in tickers if t not in existing]
    if new:
        quotes = watchlist.prices(new)
        unknown = [t for t in new if not quotes.get(t)]
        if unknown:
            fail('本地证券身份未确认，整批未添加：' + '、'.join(unknown[:10]))
    with connect(write=True) as db:
        watchlist.add(db, tickers, data.group)
    return dict(ok=True)


@router.post('/remove')
def remove(data: Batch):
    with connect(write=True) as db:
        if data.group is None:
            db.executemany('DELETE FROM watch_item WHERE ticker=?', [(t,) for t in data.tickers])
        else:
            db.executemany('DELETE FROM watch_member WHERE ticker=? AND group_id=?',
                           [(t, data.group) for t in data.tickers])
    return dict(ok=True)


@router.post('/note')
def note(data: Note):
    with connect(write=True) as db:
        if not db.execute('UPDATE watch_item SET note=? WHERE ticker=?', (data.note.strip(), data.ticker)).rowcount:
            fail('证券已移除', 404)
    return dict(ok=True)


@router.post('/groups')
def create(data: Group):
    with connect(write=True) as db:
        return dict(id=db.execute('INSERT INTO watch_group(name) VALUES(?)', (data.name,)).lastrowid)


@router.post('/groups/{gid}/rename')
def rename(gid: int, data: Group):
    with connect(write=True) as db:
        if not db.execute('UPDATE watch_group SET name=? WHERE id=?', (data.name, gid)).rowcount:
            fail('分组已移除', 404)
    return dict(ok=True)


@router.post('/groups/{gid}/delete')
def delete(gid: int):
    with connect(write=True) as db:
        db.execute('DELETE FROM watch_group WHERE id=?', (gid,))
    return dict(ok=True)
