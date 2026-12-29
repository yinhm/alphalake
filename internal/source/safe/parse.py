"""外管局人民币中间价表：按日核对每 100 港元、美元的人民币金额。"""
import hashlib
import json
import platform
import re
import sys
from datetime import date
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path


class Table(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.targets = 0
        self.window = {}
        self.rows = []
        self.row = None
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == 'input':
            fields = dict(attrs)
            name = fields.get('name')
            if name in ('startDate', 'endDate'):
                if name in self.window:
                    raise ValueError('ambiguous FX window')
                self.window[name] = fields.get('value')
        if tag == 'table' and dict(attrs).get('id') == 'InfoTable':
            self.targets += 1
            self.active = True
        if self.active and tag == 'tr':
            if self.row is not None:
                raise ValueError('incomplete FX row')
            self.row = []
        if self.active and tag in ('td', 'th'):
            if self.cell is not None or self.row is None:
                raise ValueError('malformed FX cell')
            self.cell = []

    def handle_data(self, text):
        if self.cell is not None:
            self.cell.append(text)

    def handle_endtag(self, tag):
        if self.active and tag in ('td', 'th'):
            self.row.append(''.join(self.cell).strip())
            self.cell = None
        if self.active and tag == 'tr':
            self.rows.append(self.row)
            self.row = None
        if self.active and tag == 'table':
            self.active = False


def parse(path):
    body = Path(path).read_bytes()
    if not 0 < len(body) <= 16*1024*1024:
        raise ValueError('empty/oversized FX page')
    p = Table()
    p.feed(body.decode('utf-8'))
    p.close()
    if p.targets == 0 and '没有查询到符合条件的数据!' in body.decode('utf-8'):
        raise ValueError('SAFE returned no fixings for query window')
    if p.targets != 1 or p.active or p.row is not None or p.cell is not None or not 2 <= len(p.rows) <= 367:
        raise ValueError('missing/ambiguous FX table')
    if p.rows[0][:5] != ['日期', '美元', '欧元', '日元', '港元']:
        raise ValueError('FX column identity mismatch')
    start, end = p.window.get('startDate'), p.window.get('endDate')
    if not start or not end:
        raise ValueError('missing FX query window')
    rows = []
    previous = None
    for row in p.rows[1:]:
        if len(row) != len(p.rows[0]):
            raise ValueError('incomplete FX row')
        day = date.fromisoformat(row[0]).isoformat()
        if not start <= day <= end or (previous and previous <= day):
            raise ValueError('duplicate, unordered or out-of-range date')
        previous = day
        for column, currency in ((1, 'USD'), (4, 'HKD')):
            raw = row[column]
            if not re.fullmatch(r'[0-9]+(?:\.[0-9]{1,8})?', raw) or Decimal(raw) <= 0:
                raise ValueError(f'invalid {currency} rate')
            rows.append(dict(date=day, currency=currency, raw_value=raw,
                             value=format(Decimal(raw)/100, '.12f'),
                             source_locator=f'#InfoTable/date={day}/{p.rows[0][column]}'))
    return dict(contract='alphalake-safe-fx-v2', observation_date=rows[0]['date'],
                start=start, end=end, sha256=hashlib.sha256(body).hexdigest(),
                parser_version='safe-fx-v2', runtime=f'python={platform.python_version()};stdlib-htmlparser',
                observations=rows)


if __name__ == '__main__':
    print(json.dumps(parse(sys.argv[1]), sort_keys=True, allow_nan=False))
