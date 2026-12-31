"""共库切换必须保留用户数据，旧发布物只可显式导入一次。"""
import hashlib
import sqlite3
import zlib

import pytest

from application.store import connect, database_path
from data_sources.research_reports import ResearchReport, manifest_digest, read_report, report_detail
from tools.knowledge_db import build_database
from tools.migrate_application import migrate


def test_import_rejects_tamper_preserves_versions_and_binary_references(tmp_path, monkeypatch):
    monkeypatch.setenv('ALPHALAKE_WORKSPACE', str(tmp_path))
    docs = tmp_path / 'research'
    image = tmp_path / 'chart.png'
    image.write_bytes(b'\x89PNG\r\n\x1a\n\x00\xfe')
    for name, previous in [('z-old', None), ('a-new', 'z-old')]:
        folder = docs / name
        folder.mkdir(parents=True)
        raw = '# 冻结正文\r\n'.encode()
        (folder/'report.md').write_bytes(raw)
        entry = dict(id=name, previous_id=previous, kind='initial_coverage', published_at='2026-10-18T12:00:00Z',
                     title='测试', summary='样本', contract='alphalake-research-v1', files=[
                         dict(id='report', label='研究', path=f'research/{name}/report.md',
                              sha256=hashlib.sha256(raw).hexdigest()),
                         dict(id='chart', label='图', path=image.name, sha256=hashlib.sha256(image.read_bytes()).hexdigest())])
        (folder/'research.json').write_text(ResearchReport.model_validate(entry).model_dump_json(indent=2)+'\n')
    (folder/'report.md').write_bytes(b'invalid')
    with pytest.raises(ValueError, match='hash mismatch'):
        migrate()
    assert not database_path().exists()
    (folder/'report.md').write_bytes(raw)
    original = (folder/'research.json').read_bytes()
    counts = migrate()
    assert counts['research_report'] == 2 and counts['research_document'] == 1
    assert database_path().stat().st_mode & 0o077 == 0
    with pytest.raises(FileExistsError):
        migrate()
    (folder/'research.json').unlink()
    (folder/'report.md').unlink()
    assert read_report(name).previous_id == previous
    assert manifest_digest(read_report(name)) == hashlib.sha256(original).hexdigest()
    assert report_detail(name)['document']['body_md'].encode() == raw
    with connect() as db:
        assert db.execute("SELECT count(*) FROM research_file WHERE document_sha256 IS NULL").fetchone()[0] == 2
        assert not db.execute('PRAGMA foreign_key_check').fetchall()


def test_kb_publishing_preserves_ownership_and_other_data(tmp_path, monkeypatch):
    monkeypatch.setenv('ALPHALAKE_WORKSPACE', str(tmp_path))
    with connect(write=True) as db:
        db.execute("INSERT INTO portfolio VALUES('one','fund','fund')")
        db.execute("INSERT INTO portfolio VALUES('two','personal','personal')")
        db.execute("INSERT INTO account VALUES('two','broker','personal','broker','mainland','2026-12-01',NULL)")
        db.execute("INSERT INTO research_document VALUES(?,?)", (hashlib.sha256(b"private").hexdigest(), zlib.compress(b"private")))
    with pytest.raises(sqlite3.IntegrityError), connect(write=True) as db:
        db.execute("UPDATE account SET portfolio_id='fund' WHERE owner_id='two' AND id='broker'")
    for key in ('one','two'):
        build_database(dict(release=dict(release_id=key, content_commit='', published_at='2026-10-18T12:00:00Z')),
                       database_path())
        with connect() as db:
            assert db.execute('SELECT release_id FROM kb_release').fetchone()[0] == key
            assert db.execute('SELECT owner_id FROM account').fetchone()[0] == 'two'
            assert db.execute('SELECT body FROM research_document').fetchone()[0] == zlib.compress(b'private')


def test_never_reformat_another_database(tmp_path, monkeypatch):
    monkeypatch.setenv('ALPHALAKE_WORKSPACE', str(tmp_path))
    db = sqlite3.connect(database_path())
    db.execute('CREATE TABLE existing(id INTEGER)')
    db.close()
    raw = database_path().read_bytes()
    with pytest.raises(ValueError, match='类型或版本'), connect(write=True):
        pass
    assert database_path().read_bytes() == raw


def test_admin_has_no_seed_or_snapshot_overwrite(tmp_path, monkeypatch):
    from api import admin
    monkeypatch.setenv('ALPHALAKE_WORKSPACE', str(tmp_path))
    monkeypatch.delenv('US_CN_HK_DB_PATH', raising=False)
    monkeypatch.setenv('AD_CC_ADMIN_TOKEN', 'test-only')
    assert not admin.dataset_status(x_admin_token='test-only')['database']['exists']
    assert not {r.path for r in admin.router.routes}.intersection({'/admin/refresh-all','/admin/refresh-database'})
    assert not database_path().exists()


@pytest.mark.parametrize('tamper', [False, True])
def test_v10_document_upgrade(tmp_path, monkeypatch, tamper):
    from application import store
    from data_sources.research_reports import unpack_document
    from tools import portfolio_setup

    monkeypatch.setenv('ALPHALAKE_WORKSPACE', str(tmp_path))
    monkeypatch.setattr(portfolio_setup, 'KEY', tmp_path / 'key')
    raw = ('安克\r\n' * 1024).encode()
    sha = hashlib.sha256(raw).hexdigest()
    old = store.SCHEMA.replace(store.WATCH_DDL, "").replace(store.DOCUMENT_DDL,
        'CREATE TABLE research_document (sha256 TEXT PRIMARY KEY, body TEXT NOT NULL);')
    with sqlite3.connect(database_path()) as db:
        db.executescript(old + 'PRAGMA user_version=10;')
        db.execute("INSERT INTO research_document VALUES(?,?)", (sha, raw.decode()))
        if tamper:
            db.execute("INSERT INTO research_document VALUES('bad','changed')")
    if tamper:
        with pytest.raises(ValueError, match='哈希'):
            portfolio_setup.setup()
        with sqlite3.connect(database_path()) as db:
            assert db.execute('PRAGMA user_version').fetchone()[0] == 10
            assert db.execute("SELECT count(*) FROM research_document WHERE typeof(body)='text'").fetchone()[0] == 2
        return
    portfolio_setup.setup()
    portfolio_setup.setup()
    with connect() as db:
        body = db.execute('SELECT body FROM research_document').fetchone()[0]
        assert len(body) < len(raw)
        assert unpack_document(body, len(raw), sha) == raw
        for data, size in [(body[:-1], len(raw)), (body+b'x', len(raw)), (body, 1), (body, len(raw)+1)]:
            with pytest.raises(ValueError):
                unpack_document(data, size, sha)
    with sqlite3.connect(tmp_path/'derived/application-migration/previous.sqlite') as backup:
        assert backup.execute('SELECT body FROM research_document').fetchone()[0] == raw.decode()


def test_upgrade_refuses_writes_during_backup(tmp_path, monkeypatch):
    from tools import portfolio_setup

    monkeypatch.setenv('ALPHALAKE_WORKSPACE', str(tmp_path))
    monkeypatch.setattr(portfolio_setup, 'KEY', tmp_path / 'key')
    with connect(write=True) as db:
        db.execute('PRAGMA user_version=10')
    backup = portfolio_setup.migration_backup

    def concurrent_write(db, path):
        result = backup(db, path)
        with sqlite3.connect(path) as other:
            other.execute("INSERT INTO portfolio VALUES('owner','portfolio','new')")
        return result

    monkeypatch.setattr(portfolio_setup, 'migration_backup', concurrent_write)
    with pytest.raises(ValueError, match='备份期间'):
        portfolio_setup.setup()
    with sqlite3.connect(database_path()) as db:
        assert db.execute('PRAGMA user_version').fetchone()[0] == 10
        assert db.execute('SELECT name FROM portfolio').fetchone() == ('new',)
