"""独立于研究稿的经营日历。原文定位和事件日期人工核实，金额与因果判断不入此层。"""
from datetime import date, datetime, timezone
import fcntl
from hashlib import sha256
import json
import os
import re
import tempfile
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl

from data_sources.paths import workspace_path
from data_sources.stock.pages import TICKER

Slug = Annotated[str, Field(pattern=r'^[a-z0-9][a-z0-9-]{0,63}$')]


class Event(BaseModel):
    model_config = ConfigDict(extra='forbid')
    ticker: str = Field(pattern=TICKER.pattern)
    event: Slug
    venue: Slug
    market: str = Field(pattern=r'^[A-Z]{2}$')
    start: date
    end: date
    url: HttpUrl
    published_at: AwareDatetime
    fetched_at: AwareDatetime
    quote: str = Field(min_length=8, max_length=150)


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False, default=str).encode()).hexdigest()


def _folder(name):
    directory = workspace_path('operating-evidence', name)
    if directory.is_symlink() or directory.parent.is_symlink():
        raise ValueError('经营证据目录不允许符号链接')
    return directory


def _directory(ticker):
    if not TICKER.fullmatch(ticker):
        raise ValueError('需规范沪深证券 ID')
    return _folder(ticker.replace(':', '-'))


def _verify(event, raw):
    if event.start > event.end or not event.published_at <= event.fetched_at <= datetime.now(timezone.utc):
        raise ValueError('经营事件或来源时序有误')
    if (event.url.scheme != 'https' or not event.quote.strip() or event.quote.encode() not in raw
            or raw.startswith(b'%PDF')):
        raise ValueError('需 HTTPS 公告网页及可定位的原文短句')


def _archive(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
        tmp.write(raw)
        tmp.flush()
        try:
            os.link(tmp.name, path)
        except FileExistsError:
            if path.is_symlink() or path.read_bytes() != raw:
                raise ValueError('证据归档冲突')


def _source(digest):
    return _folder('sources') / (digest + '.html')


def _records(ticker):
    for path in sorted(_directory(ticker).glob('*.json')):
        if path.is_symlink():
            raise ValueError('经营事件路径不合格')
        row = json.loads(path.read_bytes())
        if fingerprint(row) != path.stem:
            raise ValueError('经营事件摘要不符')
        digest = row.pop('source_sha256')
        event = Event.model_validate(row)
        if event.ticker != ticker or not re.fullmatch('[0-9a-f]{64}', digest):
            raise ValueError('经营事件证券或来源标识错误')
        source = _source(digest)
        if source.is_symlink():
            raise ValueError('公告原文路径不合格')
        raw = source.read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError('经营事件原文摘要不符')
        _verify(event, raw)
        yield event, dict(**row, source_sha256=digest, id=path.stem)


def record_event(metadata, raw):
    event = Event.model_validate(metadata)
    _verify(event, raw)
    directory = _directory(event.ticker)
    directory.mkdir(parents=True, exist_ok=True)
    row = dict(**event.model_dump(mode='json'), source_sha256=sha256(raw).hexdigest())
    with os.fdopen(os.open(directory / 'publish.lock', os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600), 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for old, saved in _records(event.ticker):
            if (old.event, old.market, old.venue, old.start.year) == (
                    event.event, event.market, event.venue, event.start.year):
                if saved['id'] == fingerprint(row):
                    return saved
                raise ValueError('同市场、渠道和年度的事件已有证据，不可覆盖')
        _archive(_source(row['source_sha256']), raw)
        identifier = fingerprint(row)
        _archive(directory / (identifier + '.json'), json.dumps(row, ensure_ascii=False).encode())
        return dict(**row, id=identifier)


def calendar(ticker, period, as_of):
    # 当前研究允许事后取得原文，单列取得时点，不声称历史时点可得。
    cutoff = datetime.fromisoformat(as_of) if isinstance(as_of, str) else as_of
    events = [dict(row, acquired_later=event.fetched_at > cutoff)
              for event, row in _records(ticker)
              if cutoff and event.published_at <= cutoff and event.end <= min(date.fromisoformat(period), cutoff.date())]
    events.sort(key=lambda row: (row['start'], row['id']))
    return dict(events=events, sha256=fingerprint([ticker, period, [row['id'] for row in events]]))


def snapshot_path(digest):
    if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
        raise ValueError('缺冻结事实摘要或格式有误')
    path = _folder('snapshots') / (digest + '.json')
    if path.is_symlink():
        raise ValueError('事实快照路径不合格')
    return path


def frozen_basis(packet, *, create=False):
    digest = fingerprint(packet)
    path = snapshot_path(digest)
    if create:
        _archive(path, json.dumps(packet, sort_keys=True, default=str, allow_nan=False).encode())
    if not path.is_file() or sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError('缺少同版事实快照或摘要不符，请用 research report freeze 核对取证')
    return path, digest


def read_snapshot(digest, ticker):
    path = snapshot_path(digest)
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError('冻结事实摘要不符')
    body = json.loads(raw)
    if body['operating']['ticker'] != ticker:
        raise ValueError('冻结事实证券不符')
    return body
