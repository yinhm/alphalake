"""私有组合初始化。只在本机显式运行，密钥不通过命令行或日志传递。"""
from contextlib import closing
import os
from pathlib import Path
import secrets
import sqlite3

from application import store

KEY = Path(__file__).resolve().parents[3] / 'config' / 'portfolio.token'


def setup():
    path = store.database_path()
    if path.is_symlink():
        raise ValueError('用户库不能使用符号链接')
    if path.exists():
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=rw', uri=True)) as db:
            db.execute('PRAGMA foreign_keys=ON')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if db.execute('PRAGMA application_id').fetchone()[0] == store.APP_ID and version in (1, 2, 3, 4, 5):
                # Rebuild the parent in a single transaction. Validate all child keys before commit.
                db.execute('PRAGMA foreign_keys=OFF')
                ddl = ((store.PORTFOLIO_DDL if version == 1 else '') +
                       (store.SESSION_DDL if version < 3 else '') +
                       (store.LEDGER_DDL if version < 4 else ''))
                with db:
                    if version == 5:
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
                    db.execute(f'PRAGMA user_version={store.VERSION}')
                    store.check(db)
                    if db.execute('PRAGMA foreign_key_check').fetchone():
                        raise ValueError('用户库外键不完整')
                db.execute('PRAGMA foreign_keys=ON')
            store.check(db)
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
