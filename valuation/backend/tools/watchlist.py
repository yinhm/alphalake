"""显式批量加入用户自选，或导出当前沪深或港股自选的 行情参数。"""
import argparse
import json
from pathlib import Path

from api.watchlist import Batch, add
from application.watchlist import listing


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_mutually_exclusive_group(required=True)
    cmd.add_argument('--import-prices', type=Path, help='本地查价结果，仅导入证券代码，排除指数')
    cmd.add_argument('--add', nargs='+', help='规范证券代码')
    cmd.add_argument('--tdx-symbols', action='store_true')
    cmd.add_argument('--hk-symbols', action='store_true')
    args = parser.parse_args()
    if args.hk_symbols:
        codes = sorted(r['ticker'] for r in listing()['items'] if r['ticker'].endswith('.HK'))
        if not codes:
            parser.error('港股自选为空，跳过同步')
        print(','.join(codes))
        return
    if args.tdx_symbols:
        codes = [r['ticker'] for r in listing()['items'] if r['ticker'].endswith(('.SH','.SZ'))]
        if not codes:
            parser.error('沪深自选为空，跳过同步')
        print(','.join(t[-2:].lower()+t[:6] for t in sorted(codes)))
        return
    tickers = args.add
    if args.import_prices:
        tickers = [r['symbol'] for r in json.loads(args.import_prices.read_bytes())['prices']
                   if r['list_code'] != 'benchmark']
    add(Batch(tickers=tickers))
    print('自选证券数', len(listing()['items']))


if __name__ == '__main__':
    main()
