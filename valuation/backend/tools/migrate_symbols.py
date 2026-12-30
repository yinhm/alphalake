"""用户库 v9 → v10。调用方负责备份、事务和新发布快照的等价性核验。"""
import hashlib
import json
import re

from data_sources.research_reports import archive_symbols
from data_sources.valuation_results import encoded, read_dataset


def position_code(value):
    if re.fullmatch(r'(sh|sz)[0-9]{6}', value):
        return value[2:] + '.' + value[:2].upper()
    if re.fullmatch(r'HK\.[0-9]{5}', value):
        return value[3:] + '.HK'
    return archive_symbols(value)


def migrate(db, *, current=None):
    if not db.in_transaction:
        raise ValueError('证券迁移须在写事务内执行')
    db.create_function('new_symbol', 1, position_code)
    db.execute("UPDATE account_entry SET symbol=new_symbol(symbol) WHERE symbol IS NOT NULL")
    for table in ('position', 'reconciliation_position'):
        db.execute(f"UPDATE {table} SET ticker=new_symbol(ticker)")
    for table in ('portfolio_limit', 'portfolio_decision'):
        db.execute(f"UPDATE {table} SET subject=new_symbol(subject)")
    db.execute('DELETE FROM portfolio_daily')
    db.execute('UPDATE research_security SET ticker=new_symbol(ticker)')
    for identifier, text in db.execute('SELECT id,search_text FROM research_report').fetchall():
        search = re.sub(r'(shse|szse|hkex):(\d{5,6})(?!\d)', lambda m: m[2]+'.'+m[1][:2], text)
        if text != search:
            db.execute('UPDATE research_report SET search_text=? WHERE id=?', (search, identifier))
    selected = db.execute('SELECT current FROM screen_selection').fetchone()
    for identifier, in db.execute('SELECT id FROM screen_dataset').fetchall():
        original = read_dataset(db, identifier)[0]
        body = json.loads(archive_symbols(encoded(original)))
        if current and selected and identifier == selected[0]:
            current(body['dataset'])
        digest = hashlib.sha256(encoded(body).encode()).hexdigest()
        rows = body['rows']
        body['rows'] = None
        db.execute('UPDATE screen_dataset SET header=?,sha256=? WHERE id=?', (encoded(body), digest, identifier))
        db.executemany('UPDATE screen_row SET ticker=?,payload=? WHERE dataset_id=? AND ordinal=?',
                       ((r['ticker'], encoded(r), identifier, i) for i, r in enumerate(rows)))
        read_dataset(db, identifier)
    if db.execute('PRAGMA foreign_key_check').fetchone():
        raise ValueError('证券迁移后外键不完整')
