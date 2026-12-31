"""用户持久库。发布只提交本模块的表，禁止重建或替换整个文件。"""
from contextlib import closing, contextmanager
import os
from pathlib import Path
import sqlite3

from data_sources.paths import workspace_path
from knowledge.schema import DDL as KB_DDL

APP_ID = 0x414C414B
VERSION = 12
ACCOUNT_DDL = """
CREATE TABLE account (
    owner_id TEXT NOT NULL, id TEXT NOT NULL, portfolio_id TEXT NOT NULL, alias TEXT NOT NULL,
    region TEXT CHECK(region IN ('mainland','hongkong')),
    start_date TEXT NOT NULL, end_date TEXT CHECK(end_date>start_date),
    PRIMARY KEY(owner_id,id), UNIQUE(owner_id,portfolio_id,alias),
    FOREIGN KEY(owner_id,portfolio_id) REFERENCES portfolio
);
"""
SESSION_DDL = """
CREATE TABLE portfolio_session (
    digest TEXT PRIMARY KEY NOT NULL, expires_at INTEGER NOT NULL
);
"""
LEDGER_DDL = """
CREATE TABLE reconciliation (
    id INTEGER PRIMARY KEY, owner_id TEXT NOT NULL, account_id TEXT NOT NULL, as_of TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0), confirmed_at TEXT NOT NULL, source_sha256 TEXT NOT NULL,
    parent_id INTEGER REFERENCES reconciliation, reason TEXT NOT NULL,
    UNIQUE(owner_id,account_id,as_of,revision),
    FOREIGN KEY(owner_id,account_id) REFERENCES account
);
CREATE TABLE reconciliation_position (
    reconciliation_id INTEGER NOT NULL REFERENCES reconciliation, ticker TEXT NOT NULL,
    shares INTEGER CHECK(shares>0), instrument_id INTEGER, channel TEXT,
    unit_cost TEXT, cost_currency TEXT CHECK(cost_currency IN ('CNY','HKD')), cost_cents INTEGER,
    CHECK ((unit_cost IS NULL)=(cost_cents IS NULL) AND (unit_cost IS NULL)=(cost_currency IS NULL)),
    PRIMARY KEY(reconciliation_id,ticker)
);
CREATE TABLE reconciliation_cash (
    reconciliation_id INTEGER NOT NULL REFERENCES reconciliation, currency TEXT NOT NULL CHECK(currency IN ('CNY','HKD')),
    cents INTEGER CHECK(cents>=0), PRIMARY KEY(reconciliation_id,currency)
);
CREATE TABLE account_entry (
    id INTEGER PRIMARY KEY, owner_id TEXT NOT NULL, account_id TEXT NOT NULL, target_id TEXT,
    day TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('opening','balance','deposit','withdraw','buy',
        'sell','dividend','fx','transfer','cash_transfer','adjust')),
    snapshot_id INTEGER REFERENCES reconciliation, source TEXT NOT NULL, external_id TEXT NOT NULL,
    symbol TEXT, instrument_id INTEGER, name TEXT, channel TEXT, target_channel TEXT,
    shares INTEGER CHECK(shares>0), price TEXT, currency TEXT CHECK(currency IN ('CNY','HKD')),
    amount TEXT, received TEXT, fee TEXT NOT NULL, tax TEXT, note TEXT NOT NULL,
    recorded_at TEXT NOT NULL, voided_at TEXT, void_reason TEXT,
    UNIQUE(owner_id,account_id,source,external_id),
    FOREIGN KEY(owner_id,account_id) REFERENCES account,
    FOREIGN KEY(owner_id,target_id) REFERENCES account,
    CHECK((voided_at IS NULL)=(void_reason IS NULL)),
    CHECK(kind!='balance' OR snapshot_id IS NOT NULL)
);
CREATE UNIQUE INDEX account_opening ON account_entry(owner_id,account_id)
    WHERE kind='opening' AND voided_at IS NULL;
CREATE INDEX ledger_order ON account_entry(owner_id,day,id);
CREATE TABLE account_balance (
    owner_id TEXT NOT NULL, account_id TEXT NOT NULL, day TEXT NOT NULL, opening TEXT NOT NULL,
    snapshot_id INTEGER REFERENCES reconciliation, updated TEXT NOT NULL, traded INTEGER NOT NULL,
    PRIMARY KEY(owner_id,account_id), FOREIGN KEY(owner_id,account_id) REFERENCES account
);
CREATE TABLE position (
    owner_id TEXT NOT NULL, account_id TEXT NOT NULL, ticker TEXT NOT NULL, instrument_id INTEGER,
    shares INTEGER NOT NULL CHECK(shares>0), verified_day TEXT NOT NULL, channel TEXT,
    unit_cost TEXT, cost_currency TEXT CHECK(cost_currency IN ('CNY','HKD')), cost_cents INTEGER,
    basis TEXT CHECK(basis IN ('remaining','diluted')), cost_source TEXT,
    PRIMARY KEY(owner_id,account_id,ticker),
    FOREIGN KEY(owner_id,account_id) REFERENCES account_balance ON DELETE CASCADE
);
CREATE TABLE cash_balance (
    owner_id TEXT NOT NULL, account_id TEXT NOT NULL, currency TEXT NOT NULL CHECK(currency IN ('CNY','HKD')),
    cents INTEGER NOT NULL CHECK(cents>=0), PRIMARY KEY(owner_id,account_id,currency),
    FOREIGN KEY(owner_id,account_id) REFERENCES account_balance ON DELETE CASCADE
);
CREATE TABLE portfolio_daily (
    owner_id TEXT NOT NULL, portfolio_id TEXT NOT NULL, start_day TEXT NOT NULL, day TEXT NOT NULL,
    total_cents INTEGER, nav TEXT, twr TEXT, incoming_cents INTEGER, outgoing_cents INTEGER,
    inputs_sha256 TEXT NOT NULL, computed_at TEXT NOT NULL,
    PRIMARY KEY(owner_id,portfolio_id,start_day,day),
    FOREIGN KEY(owner_id,portfolio_id) REFERENCES portfolio
);
"""
DECISION_DDL = """
CREATE TABLE portfolio_decision (
    id INTEGER PRIMARY KEY, owner_id TEXT NOT NULL, portfolio_id TEXT NOT NULL, day TEXT NOT NULL,
    subject TEXT NOT NULL, name TEXT NOT NULL, action TEXT NOT NULL, weight TEXT,
    target_bp INTEGER CHECK(target_bp BETWEEN 0 AND 10000),
    reason TEXT NOT NULL, invalidation TEXT NOT NULL, report_id TEXT REFERENCES research_report,
    recorded_at TEXT NOT NULL, FOREIGN KEY(owner_id,portfolio_id) REFERENCES portfolio
);
CREATE INDEX decision_order ON portfolio_decision(owner_id,portfolio_id,day,id);
CREATE TABLE decision_entry (
    decision_id INTEGER REFERENCES portfolio_decision, entry_id INTEGER REFERENCES account_entry,
    PRIMARY KEY(decision_id, entry_id)
);
"""
PORTFOLIO_DDL = """
CREATE UNIQUE INDEX portfolio_name ON portfolio(owner_id,name);
CREATE TABLE portfolio_limit (
    id INTEGER PRIMARY KEY, owner_id TEXT NOT NULL, portfolio_id TEXT NOT NULL,
    effective_from TEXT NOT NULL, subject TEXT NOT NULL, max_bp INTEGER CHECK(max_bp BETWEEN 0 AND 10000),
    reason TEXT NOT NULL, report_id TEXT REFERENCES research_report, recorded_at TEXT NOT NULL,
    FOREIGN KEY(owner_id,portfolio_id) REFERENCES portfolio
);
"""
WATCH_DDL = """
CREATE TABLE watch_item (
    ticker TEXT PRIMARY KEY NOT NULL, added_at TEXT NOT NULL, note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE watch_group (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE
);
CREATE TABLE watch_member (
    group_id INTEGER NOT NULL REFERENCES watch_group ON DELETE CASCADE,
    ticker TEXT NOT NULL REFERENCES watch_item ON DELETE CASCADE,
    PRIMARY KEY(group_id,ticker)
);
"""
DOCUMENT_DDL = """CREATE TABLE research_document (
    sha256 TEXT PRIMARY KEY NOT NULL, body BLOB NOT NULL CHECK(typeof(body)='blob')
);"""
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
{DOCUMENT_DDL}
{WATCH_DDL}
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
{ACCOUNT_DDL}
{PORTFOLIO_DDL}
{SESSION_DDL}
{LEDGER_DDL}
{DECISION_DDL}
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
