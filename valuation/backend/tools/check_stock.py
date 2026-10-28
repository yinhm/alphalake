"""经真实Stock ASGI接口验收完整发布范围，不计算估值或保留全量响应。"""
import argparse
from collections import Counter
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import statistics
import time


def check(workspace):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api.stock import router
    os.environ['ALPHALAKE_WORKSPACE'] = str(workspace.resolve())
    app = FastAPI()
    app.include_router(router,prefix='/api')
    statuses, values, durations = Counter(), Counter(), []
    signature = hashlib.sha256()
    with TestClient(app) as client:
        first = client.get('/api/stock?limit=100')
        first.raise_for_status()
        catalog = first.json()
        release = catalog['release_id']
        companies = list(catalog['results'])
        for offset in range(100,catalog['total'],100):
            response = client.get('/api/stock',params={'offset':offset,'limit':100})
            response.raise_for_status()
            page = response.json()
            if page['release_id'] != release:
                raise ValueError('验收期间版本发生变化')
            companies.extend(page['results'])
        if len(companies) != catalog['scope_count'] or len({c['ticker'] for c in companies}) != len(companies):
            raise ValueError('Stock API证券范围漏行／重复')
        for company in companies:
            ticker = company['ticker']
            start = time.perf_counter()
            response = client.get('/api/stock/'+ticker+'/financials',params={'release_id':release})
            response.raise_for_status()
            data = response.json()
            durations.append((time.perf_counter()-start)*1000)
            if data['ticker'] != ticker or data['release_id'] != release:
                raise ValueError('Stock API身份或版本串行')
            statuses[company['financial_status']] += 1
            for series in data['series']:
                if series['period_basis'] == 'instant' and series['unit'] not in ('CNY','share','fraction'):
                    raise ValueError('Stock API余额单位错误')
                for point in series['points']:
                    if point['value'] is None:
                        values['missing'] += 1
                    else:
                        number = Decimal(point['value'])
                        if not number.is_finite():
                            raise ValueError('Stock API非有限数值')
                        values['zero' if number == 0 else 'nonzero'] += 1
                signature.update(json.dumps([ticker,series['metric_id'],series['points']],sort_keys=True).encode())
        representative = [c for c in companies if c['latest_report_period']][:3]
        for company in representative:
            for view,basis,limit in [('income','ytd',40),('balance','quarter',40),('cashflow','ttm',40),('income','annual',10)]:
                response = client.get('/api/stock/'+company['ticker']+'/financials',params=dict(view=view,basis=basis,limit=limit,release_id=release))
                response.raise_for_status()
        if client.get('/api/stock/'+companies[0]['ticker']+'/financials?release_id=invalid').status_code != 409:
            raise ValueError('Stock API版本保护失效')
    return dict(release_id=release,scope_count=len(companies),statuses=dict(statuses),point_counts=dict(values),
                response_digest=signature.hexdigest(),asgi_p95_ms=round(sorted(durations)[int(len(durations)*.95)],3),
                asgi_median_ms=round(statistics.median(durations),3),boundary='ASGI验收耗时，不是浏览器或公网延迟')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace',type=Path,required=True)
    args=parser.parse_args()
    print(json.dumps(check(args.workspace),ensure_ascii=False))


if __name__ == '__main__':
    main()
