"""用户持久库。发布只提交本模块的表，禁止重建或替换整个文件。"""
from contextlib import closing, contextmanager
import os
from pathlib import Path
import sqlite3

from data_sources.paths import workspace_path
from knowledge.schema import DDL as KB_DDL

APP_ID = 0x414C414B
VERSION = 4
LEDGER_DDL = """
CREATE TABLE account_entry (
    id INTEGER PRIMARY KEY, owner_id TEXT NOT NULL, account_id TEXT NOT NULL, target_id TEXT,
    day TEXT NOT NULL, kind TEXT NOT NULL, snapshot_id INTEGER REFERENCES account_snapshot,
    source TEXT NOT NULL, external_id TEXT NOT NULL, payload TEXT NOT NULL CHECK(json_valid(payload)),
    recorded_at TEXT NOT NULL, voided_at TEXT, void_reason TEXT,
    UNIQUE(owner_id,account_id,source,external_id),
    FOREIGN KEY(owner_id,account_id) REFERENCES account,
    FOREIGN KEY(owner_id,target_id) REFERENCES account,
    CHECK((voided_at IS NULL)=(void_reason IS NULL))
);
CREATE UNIQUE INDEX account_opening ON account_entry(owner_id,account_id)
    WHERE kind='opening' AND voided_at IS NULL;
CREATE INDEX ledger_order ON account_entry(owner_id,day,id);
"""
SESSION_DDL = """
CREATE TABLE portfolio_session (
    digest TEXT PRIMARY KEY NOT NULL, expires_at INTEGER NOT NULL
);
"""
PORTFOLIO_DDL = """
ALTER TABLE account_snapshot ADD COLUMN reason TEXT NOT NULL DEFAULT '';
ALTER TABLE position ADD COLUMN instrument_id INTEGER;
ALTER TABLE position ADD COLUMN channel TEXT;
ALTER TABLE position ADD COLUMN cost TEXT;
CREATE UNIQUE INDEX portfolio_name ON portfolio(owner_id,name);
CREATE UNIQUE INDEX account_alias ON account(owner_id,alias);
CREATE TABLE portfolio_view (
    owner_id TEXT NOT NULL, portfolio_id TEXT NOT NULL, version INTEGER NOT NULL,
    pricing_date TEXT NOT NULL, mode TEXT NOT NULL, created_at TEXT NOT NULL,
    sha256 TEXT NOT NULL, result TEXT NOT NULL,
    PRIMARY KEY(owner_id,portfolio_id,version),
    UNIQUE(owner_id,portfolio_id,sha256),
    FOREIGN KEY(owner_id,portfolio_id) REFERENCES portfolio
);
CREATE INDEX portfolio_history ON portfolio_view(owner_id,portfolio_id,mode,pricing_date,version);
CREATE TABLE portfolio_limit (
    id INTEGER PRIMARY KEY, owner_id TEXT NOT NULL, portfolio_id TEXT NOT NULL,
    effective_from TEXT NOT NULL, subject TEXT NOT NULL, max_bp INTEGER CHECK(max_bp BETWEEN 0 AND 10000),
    reason TEXT NOT NULL, report_id TEXT REFERENCES research_report, recorded_at TEXT NOT NULL,
    FOREIGN KEY(owner_id,portfolio_id) REFERENCES portfolio
);
"""
SCHEMA = f"""
PRAGMA application_id = {APP_ID};
PRAGMA user_version = {VERSION};
{KB_DDL}
CREATE TABLE kb_image (
    sha256 TEXT PRIMARY KEY, size_bytes INTEGER NOT NULL CHECK(size_bytes > 0)
);
CREATE TABLE research_report (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, research_date TEXT, published_at TEXT NOT NULL,
    previous_id TEXT REFERENCES research_report DEFERRABLE INITIALLY DEFERRED CHECK(previous_id <> id),
    search_text TEXT NOT NULL, metadata TEXT NOT NULL, manifest_sha256 TEXT NOT NULL
);
CREATE INDEX research_order ON research_report(research_date DESC,published_at DESC,id DESC);
CREATE TABLE research_security (
    report_id TEXT REFERENCES research_report, ticker TEXT NOT NULL,
    PRIMARY KEY(report_id,ticker)
);
CREATE INDEX research_ticker ON research_security(ticker,report_id);
CREATE TABLE research_document (sha256 TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE research_file (
    report_id TEXT REFERENCES research_report, id TEXT NOT NULL, ordinal INTEGER NOT NULL,
    path TEXT NOT NULL, label TEXT NOT NULL, sha256 TEXT NOT NULL, size_bytes INTEGER NOT NULL,
    document_sha256 TEXT REFERENCES research_document CHECK(document_sha256 = sha256),
    PRIMARY KEY(report_id,id), UNIQUE(report_id,ordinal), UNIQUE(report_id,path)
);
CREATE INDEX research_path ON research_file(path);
CREATE TABLE macro_publication (
    id TEXT PRIMARY KEY, entry TEXT NOT NULL, page TEXT NOT NULL, content_hash TEXT UNIQUE NOT NULL
);
CREATE TABLE screen_dataset (
    id TEXT PRIMARY KEY, sha256 TEXT NOT NULL, header TEXT NOT NULL,
    universe_count INTEGER NOT NULL CHECK(universe_count>=0)
);
CREATE TABLE screen_row (
    dataset_id TEXT REFERENCES screen_dataset, ordinal INTEGER NOT NULL,
    ticker TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY(dataset_id,ordinal), UNIQUE(dataset_id,ticker)
);
CREATE TABLE screen_selection (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    current TEXT REFERENCES screen_dataset, previous TEXT REFERENCES screen_dataset
);
CREATE TABLE valuation_run (
    run_id TEXT PRIMARY KEY, sha256 TEXT NOT NULL, result TEXT NOT NULL
);
CREATE TABLE portfolio (
    owner_id TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL,
    PRIMARY KEY(owner_id,id)
);
CREATE TABLE account (
    owner_id TEXT NOT NULL, id TEXT NOT NULL, alias TEXT NOT NULL,
    PRIMARY KEY(owner_id,id)
);
CREATE TABLE portfolio_account (
    owner_id TEXT NOT NULL, portfolio_id TEXT NOT NULL, account_id TEXT NOT NULL,
    start_date TEXT NOT NULL, end_date TEXT CHECK(end_date>start_date),
    PRIMARY KEY(owner_id,portfolio_id,account_id,start_date),
    FOREIGN KEY(owner_id,portfolio_id) REFERENCES portfolio,
    FOREIGN KEY(owner_id,account_id) REFERENCES account
);
CREATE TABLE account_snapshot (
    id INTEGER PRIMARY KEY, owner_id TEXT NOT NULL, account_id TEXT NOT NULL, as_of TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0), confirmed_at TEXT NOT NULL, source_sha256 TEXT NOT NULL,
    positions_complete INTEGER NOT NULL CHECK(positions_complete IN (0,1)),
    cash_complete INTEGER NOT NULL CHECK(cash_complete IN (0,1)),
    UNIQUE(owner_id,account_id,as_of,revision),
    FOREIGN KEY(owner_id,account_id) REFERENCES account
);
CREATE TABLE position (
    snapshot_id INTEGER REFERENCES account_snapshot, ticker TEXT NOT NULL,
    shares INTEGER NOT NULL CHECK(typeof(shares)='integer' AND shares>0),
    PRIMARY KEY(snapshot_id,ticker)
);
CREATE TABLE cash_balance (
    snapshot_id INTEGER REFERENCES account_snapshot, currency TEXT NOT NULL CHECK(currency IN ('CNY','HKD')),
    cents INTEGER NOT NULL CHECK(typeof(cents)='integer' AND cents>=0),
    PRIMARY KEY(snapshot_id,currency)
);
{PORTFOLIO_DDL}
{SESSION_DDL}
{LEDGER_DDL}
"""


def database_path():
    return workspace_path('alphalake.sqlite')


def check(db):
    if (db.execute('PRAGMA application_id').fetchone()[0] != APP_ID
            or db.execute('PRAGMA user_version').fetchone()[0] != VERSION):
        raise ValueError('用户数据库类型或版本不符')


@contextmanager
def connect(*, write=False, path=None):
    """读取固定版本。首次写入可建新库，非本应用的数据库一律拒绝。"""
    path = Path(path or database_path())
    if path.is_symlink():
        raise ValueError('用户数据库不能使用符号链接')
    created = False
    if write:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            created = True
        except FileExistsError:
            pass
    elif not path.exists():
        raise FileNotFoundError('用户库尚未初始化')
    uri = path.resolve().as_uri() + ('?mode=rw' if write else '?mode=ro')
    with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        if created:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('BEGIN IMMEDIATE;\n' + SCHEMA)
            check(db)
            db.commit()
        if not write:
            db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        check(db)
        with db:
            yield db
