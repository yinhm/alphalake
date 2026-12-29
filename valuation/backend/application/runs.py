"""保存完整运行结果，相同输入与版本不得覆盖旧结果。"""
import hashlib
import json

from data_sources.alphalake import content_hash
from .store import connect


def insert_run(db, run_id, payload):
    run = json.loads(payload)
    if run['run_id'] != run_id or content_hash(dict(request=run['request'], engine_revision=run['engine_revision'])) != run_id:
        raise ValueError('saved request/engine hash differs from run ID')
    digest = hashlib.sha256(payload.encode()).hexdigest()
    db.execute('INSERT OR IGNORE INTO valuation_run VALUES(?,?,?)', (run_id, digest, payload))
    if db.execute('SELECT 1 FROM valuation_run WHERE run_id=? AND sha256=? AND result=?',
                  (run_id, digest, payload)).fetchone() is None:
        raise ValueError('stored valuation differs for identical inputs and engine version')


def read_run(run_id):
    with connect() as db:
        row = db.execute('SELECT result,sha256 FROM valuation_run WHERE run_id=?', (run_id,)).fetchone()
    if row is None:
        raise FileNotFoundError('估值运行不存在')
    raw = row[0].encode()
    if hashlib.sha256(raw).hexdigest() != row[1]:
        raise ValueError('估值运行哈希不符')
    return raw
