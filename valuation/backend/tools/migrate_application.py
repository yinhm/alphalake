"""一次性迁移旧网页发布物。停写后运行，已存在的用户库绝不替换。"""
from contextlib import closing
import hashlib
import json
import os
import re
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from application.runs import insert_run
from application.store import connect, database_path
from data_sources import macro_pages as macro, research_reports as research, valuation_results as screen
from data_sources.paths import workspace_path
from knowledge.schema import TABLE_COLUMNS
from knowledge.store import publication_token, validate_database
from tools.knowledge_db import register_images


def import_data(db):
    kb = workspace_path('knowledge', 'knowledge.sqlite')
    if kb.is_symlink() or kb.parent.is_symlink():
        raise ValueError("知识库迁移来源不能使用符号链接")
    if kb.exists():
        with closing(sqlite3.connect(kb.resolve().as_uri() + '?mode=ro', uri=True)) as src:
            src.row_factory = sqlite3.Row
            src.execute('BEGIN')
            validate_database(src, full=True)
            for table, columns in TABLE_COLUMNS.items():
                placeholders = ','.join('?' for _ in columns)
                db.executemany(f'INSERT INTO {table} VALUES({placeholders})', src.execute(f'SELECT * FROM {table}'))
            validate_database(db, full=True)
            if publication_token(src) != publication_token(db):
                raise ValueError('知识库迁移内容不一致')
        register_images(db, kb.parent / 'assets')
    index = workspace_path('macro', 'index.json')
    if index.exists():
        records = macro.Index.model_validate_json(index.read_bytes()).model_dump(mode='json')
        for entry in reversed(records['publications']):
            raw = (index.parent / 'publications' / (entry['id'] + '.json')).read_bytes()
            macro.insert_page(db, entry, raw)
        if macro._catalog(db) != records:
            raise ValueError('宏观迁移内容不一致')
    for path in workspace_path('derived','valuation-runs').glob('*.json'):
        insert_run(db, path.stem, path.read_bytes().decode())
    pointer = workspace_path('derived','valuation-results','current.json')
    if pointer.exists():
        records, _ = screen.read_json(pointer)
        for key, entry in records['datasets'].items():
            if not re.fullmatch(research.IDENTIFIER, key):
                raise ValueError('选股批次编号无效')
            body, digest = screen.read_json(pointer.parent / key / 'index.json')
            if key != body['dataset']['id'] or digest != entry['sha256']:
                raise ValueError('选股批次摘要不符')
            screen.insert_dataset(db, body, digest)
        screen.save_selection(db, records)
        if screen.screen_registry(db) != dict(records, previous=records.get('previous')):
            raise ValueError('选股批次迁移内容不一致')
    for path in sorted(workspace_path('research').glob('*/research.json')):
        if (path.is_symlink() or path.parent.is_symlink() or path.parent.parent.is_symlink()
                or path.stat().st_size > research.MAX_MANIFEST):
            raise ValueError('研究登记位置或大小无效')
        raw = path.read_bytes()
        report = research.ResearchReport.model_validate_json(raw)
        if report.id != path.parent.name:
            raise ValueError('报告编号不匹配')
        if research.manifest_digest(report) != hashlib.sha256(raw).hexdigest():
            raise ValueError('研究登记不能按原格式无损还原')
        research.insert_report(db, report)
    # 前版为延迟外键，旧文件可以后导入，但所有版本最终都必须能追溯至首版。
    if db.execute("""
        WITH RECURSIVE versions(id) AS (
            SELECT id FROM research_report WHERE previous_id IS NULL
            UNION ALL SELECT r.id FROM research_report r JOIN versions v ON r.previous_id=v.id
        )
        SELECT (SELECT count(*) FROM versions) != (SELECT count(*) FROM research_report)
    """).fetchone()[0]:
        raise ValueError('研究版本链有环或缺少前版')


def migrate():
    target = database_path()
    if target.exists() or target.is_symlink():
        raise FileExistsError('用户库已存在，禁止覆盖')
    with TemporaryDirectory(dir=target.parent) as folder:
        temp = Path(folder) / target.name
        with connect(path=temp, write=True) as db:
            import_data(db)
        with connect(path=temp) as db:
            if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok' or db.execute('PRAGMA foreign_key_check').fetchone():
                raise ValueError('用户库迁移校验失败')
            counts = {table: db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] for table in
                      ('kb_term', 'kb_image', 'macro_publication', 'valuation_run', 'screen_dataset',
                       'screen_row', 'research_report', 'research_file', 'research_document')}
        wal = Path(str(temp) + "-wal")
        if wal.exists() and wal.stat().st_size:
            raise ValueError('用户库尚有待合并的 WAL')
        if not any(counts.values()):
            raise ValueError('未发现旧数据')
        os.link(temp, target)
        return counts


if __name__ == '__main__':
    print(json.dumps(migrate()))
