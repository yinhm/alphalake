"""私有组合初始化。只在本机显式运行，密钥不通过命令行或日志传递。"""
from contextlib import closing
import os
from pathlib import Path
import secrets
import sqlite3

from application import store
from data_sources.research_reports import pack_document, unpack_document
from tools.migrate_symbols import migrate, position_code

KEY = Path(__file__).resolve().parents[3] / 'config' / 'portfolio.token'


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
PORTFOLIO_DDL = """
ALTER TABLE account_snapshot ADD COLUMN reason TEXT NOT NULL DEFAULT '';
ALTER TABLE position ADD COLUMN instrument_id INTEGER;
ALTER TABLE position ADD COLUMN channel TEXT;
ALTER TABLE position ADD COLUMN cost TEXT;
"""

def upgrade_ledger(db):
    from application import ledger as l, portfolio as p
    import json
    from decimal import Decimal
    for index in ('account_opening','ledger_order'):
        db.execute('DROP INDEX '+index)
    for table in ('account_entry','position','cash_balance','account_snapshot'):
        db.execute(f'ALTER TABLE {table} RENAME TO old_{table}')
    # executescript commits a pending transaction. Keep all DDL and row audits atomic.
    for sql in store.LEDGER_DDL.split(';'):
        if sql.strip():
            db.execute(sql)
    for r in db.execute('SELECT * FROM old_account_entry ORDER BY id'):
        e = json.loads(r['payload'])
        if e.get('symbol'):
            e['symbol'] = position_code(e['symbol'])
        for k in ('account_id','target_id','day','kind','snapshot_id','external_id'):
            if e.get(k) != r[k]:
                raise ValueError('旧流水索引和明细冲突')
        l.insert_entry(db,r['owner_id'],e,r['source'],r['recorded_at'],r['id'],r['voided_at'],r['void_reason'])
    for r in db.execute('SELECT * FROM old_account_snapshot ORDER BY owner_id,account_id,as_of,revision'):
        sid,owner,aid,day = r['id'],r['owner_id'],r['account_id'],r['as_of']
        data = dict(
                    cash={k:p.money(Decimal(c)/100) for k,c in db.execute(
                      'SELECT currency,cents FROM old_cash_balance WHERE snapshot_id=?',(sid,))},positions=[])
        for item in db.execute('SELECT * FROM old_position WHERE snapshot_id=? ORDER BY ticker',(sid,)):
            cost = json.loads(item['cost']) if item['cost'] else None
            if cost:
                cost = dict(amount=cost['amount'],currency=cost['currency'],
                            unit_amount=cost.get('unit_amount') or p.unit_amount(cost['amount'],item['shares']))
            data['positions'].append(dict(symbol=position_code(item['ticker']),shares=str(item['shares']),
                    instrument_id=item['instrument_id'],channel=item['channel'],cost=cost))
        data['positions'].sort(key=lambda v: v['symbol'])
        missing = {v['symbol'] for v in data['positions'] if not v['instrument_id']}
        if missing and p.workspace_path('alphalake.duckdb').is_file():
            quotes = p.quotes(p.market(day,missing,day))
            for v in data['positions']:
                q = quotes.get(v['symbol'])
                if q and q.get('verified_from') and q['verified_from'] <= day:
                    v['instrument_id'] = q['instrument_id']
        previous = p.snapshot(db,owner,aid,day)
        p.record_balance(db,owner,aid,day,r['revision'],r['confirmed_at'],r['source_sha256'],r['reason'],previous,data,sid)
        restored = p.snapshot(db,owner,aid,day,sid)
        if any(restored[k]!=v for k,v in data.items()):
            raise ValueError('对账记录还原失败')
        if not db.execute("""SELECT 1 FROM account_entry WHERE owner_id=? AND account_id=?
                AND kind='opening' AND day<=? AND voided_at IS NULL""",(owner,aid,day)).fetchone():
            l.balance_entry(db,owner,aid,day,sid,r['confirmed_at'])
    for owner,pid in db.execute('SELECT owner_id,id FROM portfolio'):
        l.rebuild(db,owner,pid)
    for table in ('account_entry','position','cash_balance','account_snapshot'):
        db.execute('DROP TABLE old_'+table)


def migration_backup(db, path):
    directory = path.parent/'derived'/'application-migration'
    if directory.is_symlink():
        raise ValueError('用户库备份目录不能使用符号链接')
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    previous = directory/'previous.sqlite'
    temporary = directory/'pending.sqlite'
    if any(Path(str(p)+suffix).exists() for p in (previous, temporary) for suffix in ('-wal','-shm','-journal')):
        raise ValueError('旧备份仍有写日志，暂停轮替')
    os.close(os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    with closing(sqlite3.connect(temporary)) as copy:
        db.backup(copy)
        copy.execute('PRAGMA journal_mode=DELETE')
        if copy.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise ValueError('用户库迁移备份检查失败')
    return temporary, previous


def upgrade_content(db, revision, version):
    if db.execute('PRAGMA data_version').fetchone()[0] != revision:
        raise ValueError('备份期间用户库发生写入，停止升级')
    for sql in store.WATCH_DDL.split(';'):
        if sql.strip():
            db.execute(sql)
    if version < 11:
        compress_documents(db)
    if db.execute('PRAGMA foreign_key_check').fetchone():
        raise ValueError('用户库外键不完整')
    db.execute(f'PRAGMA user_version={store.VERSION}')
    store.check(db)


def compress_documents(db):
    db.execute(store.DOCUMENT_DDL.replace('research_document', 'new_document'))
    for sha, raw in db.execute('SELECT sha256, CAST(body AS BLOB) FROM research_document'):
        packed = pack_document(raw)
        unpack_document(packed, len(raw), sha)
        db.execute('INSERT INTO new_document VALUES(?,?)', (sha, packed))
    db.execute('DROP TABLE research_document')
    db.execute('ALTER TABLE new_document RENAME TO research_document')


def setup():
    path = store.database_path()
    if path.is_symlink():
        raise ValueError('用户库不能使用符号链接')
    if path.exists():
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=rw', uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if db.execute('PRAGMA application_id').fetchone()[0] != store.APP_ID:
                raise ValueError('用户数据库类型或版本不符')
            if 1 <= version <= 11:
                revision = db.execute('PRAGMA data_version').fetchone()[0]
                pending, previous = migration_backup(db, path)
                db.execute('PRAGMA foreign_keys=OFF')
            if version in (9, 10, 11):
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    if version == 9:
                        migrate(db)
                    upgrade_content(db, revision, version)
            elif 1 <= version <= 8:
                # Rebuild the parent in a single transaction. Validate all child keys before commit.
                ddl = ((PORTFOLIO_DDL if version == 1 else '') +
                       (store.SESSION_DDL if version < 3 else '') +
                       (LEDGER_DDL if version < 4 else ''))
                with db:
                    if version >= 5:
                        db.execute('BEGIN IMMEDIATE')
                    else:
                        db.executescript('BEGIN IMMEDIATE;\n' + ddl + store.ACCOUNT_DDL.replace(
                            'CREATE TABLE account (', 'CREATE TABLE new_account ('))
                        if db.execute("""SELECT 1 FROM account a LEFT JOIN portfolio_account m
                                ON a.owner_id=m.owner_id AND a.id=m.account_id
                                GROUP BY a.owner_id,a.id HAVING count(m.portfolio_id)<>1""").fetchone():
                            raise ValueError('旧账户存在多重归属、多个有效区间或无归属，须先核对，未迁移')
                        if db.execute('PRAGMA foreign_key_check').fetchone():
                            raise ValueError('用户库外键不完整')
                        db.execute("""INSERT INTO new_account(owner_id,id,portfolio_id,alias,start_date,end_date)
                            SELECT a.owner_id,a.id,m.portfolio_id,a.alias,m.start_date,m.end_date
                            FROM account a JOIN portfolio_account m
                            ON m.owner_id=a.owner_id AND a.id=m.account_id ORDER BY a.rowid""")
                        db.execute('DROP TABLE portfolio_account')
                        db.execute('DROP TABLE account')
                        db.execute('ALTER TABLE new_account RENAME TO account')
                    db.execute('DROP TABLE IF EXISTS portfolio_view')
                    if db.execute('PRAGMA foreign_key_check').fetchone():
                        raise ValueError('用户库外键不完整')
                    if version == 7:
                        db.execute('ALTER TABLE reconciliation DROP COLUMN positions_complete')
                        db.execute('ALTER TABLE reconciliation DROP COLUMN cash_complete')
                        db.execute('DELETE FROM portfolio_daily')
                    elif version < 7:
                        upgrade_ledger(db)
                    for sql in store.DECISION_DDL.split(';'):
                        if sql.strip():
                            db.execute(sql)
                    migrate(db)
                    upgrade_content(db, revision, version)
            store.check(db)
            if 1 <= version <= 11:
                db.execute('PRAGMA foreign_keys=ON')
                if version < 11:
                    db.execute('VACUUM')
                with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as reopened:
                    store.check(reopened)
                    if reopened.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                        raise ValueError('用户库迁移后重开核验失败')
                os.replace(pending, previous)
        path.chmod(0o600)
    else:
        with store.connect(write=True):
            pass
    KEY.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not KEY.exists():
        with os.fdopen(os.open(KEY, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w') as token:
            token.write(secrets.token_urlsafe(32) + '\n')


if __name__ == '__main__':
    setup()
    print('用户库已就绪。访问密钥保存在 config/portfolio.token')
