"""读取workspace内已登记的研究交付；不访问财务库或估值引擎。"""
from datetime import date, datetime, timezone
import hashlib
import json
import sqlite3
import re
from pathlib import PurePosixPath
import unicodedata
import zlib
from typing import Literal, get_args

from pydantic import PrivateAttr, AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from application.store import connect
from .paths import workspace_path

CONTRACT = 'alphalake-research-v1'
IDENTIFIER = r'^[a-z0-9][a-z0-9-]{0,79}$'
ResearchKind = Literal['initial_coverage', 'thesis', 'independent_dcf', 'narrative_batch', 'research_note', 'quarterly_review']
KINDS = get_args(ResearchKind)
MEDIA = {'.md': 'text/plain', '.txt': 'text/plain', '.json': 'application/json', '.csv': 'text/csv',
         '.pdf': 'application/pdf', '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
         '.webp': 'image/webp', '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
         '.xlsm': 'application/vnd.ms-excel.sheet.macroEnabled.12', '.zip': 'application/zip', '.gz': 'application/gzip'}
MAX_MANIFEST = 256 * 1024
MAX_DOCUMENT = 2 * 1024 * 1024


class ResearchError(ValueError):
    def __init__(self, status_code, code, message):
        super().__init__(message)
        self.status_code, self.code = status_code, code


class ResearchFile(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(pattern=IDENTIFIER)
    label: str = Field(min_length=1, max_length=160)
    path: str = Field(min_length=1, max_length=1024)
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')

    @field_validator('path')
    @classmethod
    def relative_file(cls, value):
        path = PurePosixPath(value)
        if (path.is_absolute() or '..' in path.parts or '\\' in value or ':' in value
                or '\x00' in value or str(path) != value or path.suffix.lower() not in MEDIA):
            raise ValueError('normalized workspace-relative supported file required')
        return value


class ResearchReport(BaseModel):
    model_config = ConfigDict(extra='forbid')
    contract: Literal['alphalake-research-v1']
    id: str = Field(pattern=IDENTIFIER)
    title: str = Field(min_length=1, max_length=240)
    summary: str = Field(min_length=1, max_length=2000)
    kind: ResearchKind
    status: Literal['complete', 'partial', 'archived'] = 'complete'
    _source_manifest: str | None = PrivateAttr(default=None)
    tickers: list[str] = Field(default_factory=list, max_length=1000)
    published_at: AwareDatetime
    research_date: date | None = None
    financial_period: date | None = None
    information_as_of: AwareDatetime | None = None
    share_date: date | None = None
    run_ids: list[str] = Field(default_factory=list, max_length=50)
    limitations: list[str] = Field(default_factory=list, max_length=30)
    previous_id: str | None = Field(default=None, pattern=IDENTIFIER)
    report_file: str = Field(default='report', pattern=IDENTIFIER)
    files: list[ResearchFile] = Field(min_length=1, max_length=256)

    @model_validator(mode='after')
    def document_registered(self):
        files = {item.id: item for item in self.files}
        if len(files) != len(self.files) or len({item.path for item in self.files}) != len(self.files):
            raise ValueError('unique file IDs and paths required')
        if self.report_file not in files or not files[self.report_file].path.endswith('.md'):
            raise ValueError('registered Markdown report required')
        if not files[self.report_file].path.startswith('research/' + self.id + '/'):
            raise ValueError('main report belongs in its canonical research directory')
        return self


def file_digest(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def file_path(value):
    root = workspace_path().resolve()
    try:
        path = (root / value).resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ResearchError(404, 'file_missing', '登记的研究文件不存在') from exc
    if not path.is_relative_to(root) or not path.is_file() or path.suffix.lower() not in MEDIA:
        raise ResearchError(422, 'unsafe_file', '研究文件路径或格式不允许')
    return path


def manifest_digest(report):
    raw = (report.model_dump_json(indent=2) + '\n').encode()
    if len(raw) > MAX_MANIFEST:
        raise ValueError('research registration exceeds size limit')
    return hashlib.sha256(raw).hexdigest()


def source_manifest(report):
    return report._source_manifest or manifest_digest(report)


def is_published(identifier):
    try:
        with connect() as db:
            return db.execute('SELECT 1 FROM research_report WHERE id=?', (identifier,)).fetchone() is not None
    except FileNotFoundError:
        return False


def read_report(identifier):
    try:
        with connect() as db:
            row = db.execute('SELECT metadata,manifest_sha256 FROM research_report WHERE id=?', (identifier,)).fetchone()
            if row:
                files = [dict(f) for f in db.execute(
                    'SELECT id,path,label,sha256 FROM research_file WHERE report_id=? ORDER BY ordinal', (identifier,))]
                report = ResearchReport.model_validate(dict(json.loads(row[0]), files=files))
                if report.id != identifier or manifest_digest(report) != row[1]:
                    raise ValueError('登记与研究编号不符')
                # 旧登记已被其他研究按摘要引用。保留原始引用，消费端只使用规范证券代码。
                metadata = archive_symbols(row[0])
                if metadata != row[0]:
                    report = ResearchReport.model_validate(dict(json.loads(metadata), files=files))
                    report._source_manifest = row[1]
                return report
    except FileNotFoundError:
        pass
    except (sqlite3.Error, OSError, ValueError, TypeError) as exc:
        raise ResearchError(503, 'invalid_report', '研究登记或哈希无效') from exc
    raise ResearchError(404, 'report_missing', '研究报告不存在')


def catalog(query='', kind=None, offset=0, limit=20):
    needle = unicodedata.normalize('NFKC', query).casefold().strip()
    where = " FROM research_report WHERE (? IS NULL OR kind=?) AND (?='' OR instr(search_text,?))"
    args = (kind, kind, needle, needle)
    try:
        with connect() as db:
            total = db.execute('SELECT count(*)' + where, args).fetchone()[0]
            sql = 'SELECT metadata' + where + ' ORDER BY research_date DESC,published_at DESC,id DESC LIMIT ? OFFSET ?'
            reports = [json.loads(archive_symbols(row[0])) for row in db.execute(sql, (*args, -1 if limit is None else limit, offset))]
    except FileNotFoundError:
        total, reports = 0, []
    except (sqlite3.Error, OSError, ValueError) as exc:
        raise ResearchError(503, 'invalid_directory', '研究目录不可用') from exc
    return dict(contract=CONTRACT, total=total, offset=offset, limit=limit, issues=[], reports=reports)


def registered_file(report, identifier):
    item = next((f for f in report.files if f.id == identifier), None)
    if item is None:
        raise ResearchError(404, 'file_unregistered', '文件未登记到此研究')
    return item


TEXT = {'.md', '.json', '.csv', '.txt'}


def pack_document(raw):
    raw.decode('utf-8')  # 只接受 UTF-8，不重排 JSON 或转换换行。
    return zlib.compress(raw, level=6)


def unpack_document(body, size, sha):
    if not isinstance(size, int) or not 0 <= size < 2**31:
        raise ResearchError(409, 'file_changed', '研究内容登记大小无效')
    stream = zlib.decompressobj()
    try:
        raw = stream.decompress(body, size + 1)
    except zlib.error as exc:
        raise ResearchError(409, 'file_changed', '研究内容压缩数据损坏') from exc
    if (not stream.eof or stream.unused_data or len(raw) != size
            or hashlib.sha256(raw).hexdigest() != sha):
        raise ResearchError(409, 'file_changed', '研究内容哈希与登记不一致')
    return raw


def verified_file(report, identifier):
    item = registered_file(report, identifier)
    if PurePosixPath(item.path).suffix.lower() in TEXT:
        with connect() as db:
            row = db.execute("""SELECT d.body, f.size_bytes FROM research_file f
                JOIN research_document d ON d.sha256=f.document_sha256
                WHERE f.report_id=? AND f.id=? AND d.sha256=?""",
                (report.id, item.id, item.sha256)).fetchone()
        if row is None:
            raise ResearchError(404, 'file_missing', '研究内容缺失')
        return item, unpack_document(row[0], row[1], item.sha256)
    path = file_path(item.path)
    try:
        if file_digest(path) != item.sha256:
            raise ResearchError(409, 'file_changed', '研究附件已变化，请核对登记版本')
    except OSError as exc:
        raise ResearchError(404, 'file_missing', '登记的研究文件无法读取') from exc
    return item, path


def archive_symbols(text):
    """已签名的历史原文只在验签后投影证券代码，文件路径及摘要保留原值。"""
    return re.sub(r'(SHSE|SZSE|HKEX):(\d{5,6})(?!\d)', lambda m: m[2] + '.' + m[1][:2], text)


def report_detail(identifier, document=None):
    report = read_report(identifier)
    item = registered_file(report, document or report.report_file)
    if not item.path.endswith('.md'):
        raise ResearchError(422, 'not_document', '所选文件不是Markdown文档')
    _, content = verified_file(report, item.id)
    if len(content) > MAX_DOCUMENT:
        raise ResearchError(422, 'document_too_large', '研究正文超过阅读大小限制')
    markdown = archive_symbols(content.decode())
    with connect() as db:
        sizes = dict(db.execute('SELECT id,size_bytes FROM research_file WHERE report_id=?', (identifier,)))
    files = []
    for entry in report.files:
        suffix = PurePosixPath(entry.path).suffix.lower()
        size = sizes[entry.id]
        if suffix not in TEXT:
            try:
                if size != file_path(entry.path).stat().st_size:
                    size = None
            except (ResearchError, OSError):
                size = None
        files.append(dict(**entry.model_dump(), available=size is not None, size_bytes=size,
                          media_type=MEDIA[suffix], url=f'/api/research/{report.id}/files/{entry.id}'))
    return dict(report=report.model_dump(mode='json', exclude={'files'}), files=files,
                document=dict(id=item.id, label=item.label, path=item.path, body_md=markdown))


def insert_report(db, report):
    fields = [report.title, report.summary, *report.tickers]
    db.execute('INSERT INTO research_report VALUES(?,?,?,?,?,?,?,?)', (
        report.id, report.kind, report.research_date.isoformat() if report.research_date else None,
        report.published_at.astimezone(timezone.utc).isoformat(timespec='microseconds'), report.previous_id,
        unicodedata.normalize('NFKC', ' '.join(fields)).casefold(),
        report.model_dump_json(exclude={'files'}), manifest_digest(report)))
    db.executemany('INSERT INTO research_security VALUES(?,?)', ((report.id, t) for t in set(report.tickers)))
    for i, item in enumerate(report.files):
        path = file_path(item.path)
        size = path.stat().st_size
        suffix = PurePosixPath(item.path).suffix.lower()
        doc = None
        if suffix != path.suffix.lower():
            raise ValueError("登记文件类型和路径不符")
        if suffix in TEXT:
            if suffix == '.md' and size > MAX_DOCUMENT:
                raise ValueError('Markdown document exceeds reading limit')
            raw = path.read_bytes()
            actual = hashlib.sha256(raw).hexdigest()
            if b'\x00' in raw:
                raise ValueError('文本含有二进制内容')
            db.execute('INSERT OR IGNORE INTO research_document VALUES(?,?)', (actual, pack_document(raw)))
            doc = actual
        else:
            actual = file_digest(path)
        if actual != item.sha256:
            raise ValueError('supplied file hash mismatch: ' + item.id)
        db.execute('INSERT INTO research_file VALUES(?,?,?,?,?,?,?,?)',
                   (report.id, item.id, i, item.path, item.label, actual, size, doc))


def publish(directory, metadata):
    if directory.is_symlink() or workspace_path('research').is_symlink():
        raise ValueError('canonical research directory required')
    directory = directory.resolve(strict=True)
    expected = workspace_path('research', directory.name).resolve()
    if directory != expected or directory.is_symlink():
        raise ValueError('publish into workspace/research/<id>')
    if is_published(directory.name):
        raise ValueError('research ID already published; use a new version ID')
    body = json.loads(json.dumps(metadata))
    body.setdefault('published_at', datetime.now(timezone.utc).isoformat())
    for item in body.get('files', []):
        # Validate paths before reading or hashing caller-supplied files.
        checked = ResearchFile.model_validate({**item, 'sha256': item.get('sha256', '0' * 64)})
        actual = file_digest(file_path(checked.path))
        if item.get('sha256') and item['sha256'] != actual:
            raise ValueError('supplied file hash mismatch: ' + checked.id)
        item['sha256'] = actual
    report = ResearchReport.model_validate(body)
    if report.id != directory.name:
        raise ValueError('research ID differs from directory')
    try:
        with connect(write=True) as db:
            insert_report(db, report)
    except sqlite3.IntegrityError as exc:
        raise ValueError('研究版本已存在或前序报告未登记') from exc
    return report
