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
            if db.execute('PRAGMA application_id').fetchone()[0] == store.APP_ID and version in (1, 2, 3):
                ddl = ((store.PORTFOLIO_DDL if version == 1 else '') +
                       (store.SESSION_DDL if version < 3 else '') + store.LEDGER_DDL)
                with db:
                    db.executescript('BEGIN IMMEDIATE;\n' + ddl)
                    db.execute(f'PRAGMA user_version={store.VERSION}')
                    store.check(db)
                    if db.execute('PRAGMA foreign_key_check').fetchone():
                        raise ValueError('用户库外键不完整')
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
