"""个股只读消费投影；HTTP不读取DuckDB、不采集、不启动计算进程。"""
from contextlib import contextmanager
from datetime import date
import json
import re
import sqlite3

from ..paths import workspace_path
from .metrics import ANNUAL_HISTORY, QUARTER_HISTORY, BASES, CARDS, IMPLICIT_DERIVED, METRICS, VERSION, calculation, catalog, period_start, quarter, source_fields

SCHEMA = 1
CONTRACT = 'alphalake-stock-v1'
TICKER = re.compile(r'^[0-9]{6}\.(?:SH|SZ)$')
STATUS = {
    'reported': '标准来源值', 'derived': '按完整组成计算', 'missing_source': '当前投影缺标准值',
    'missing_component': '缺少计算组成', 'provider_zero_ambiguous': '源零尚有列示歧义',
    'not_applicable': '当前口径不适用', 'conflicting': '来源冲突，已隔离',
    'not_materialized': '源记录尚未物化', 'quarter_difference_conflict': '直接单季与累计差分超出源精度预算',
    'incomparable_base': '上期为零或负值，不显示常规增长率',
}


class StockError(ValueError):
    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status


@contextmanager
def snapshot(path=None, expected=None):
    path = path or workspace_path('stock', 'stock.sqlite')
    connection = None
    try:
        if not path.is_file():
            raise StockError(503, '个股财务快照尚未发布')
        connection = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA query_only=ON')
        if connection.execute('PRAGMA user_version').fetchone()[0] != SCHEMA:
            raise StockError(503, '个股财务快照版本不匹配')
        release = json.loads(connection.execute('SELECT payload FROM stock_release').fetchone()[0])
        if release['contract'] != CONTRACT or release['metrics_version'] != VERSION:
            raise StockError(503, '个股财务定义与运行版本不匹配')
        if expected is not None and release['release_id'] != expected:
            raise StockError(409, 'release_changed')
        yield connection, release
    except (sqlite3.Error, OSError, KeyError, TypeError, json.JSONDecodeError) as error:
        raise StockError(503, '个股财务发布不可读或已损坏') from error
    finally:
        if connection is not None:
            connection.close()


def company(conn, ticker):
    if not TICKER.fullmatch(ticker):
        raise StockError(422, '需要规范沪深证券ID')
    row = conn.execute('SELECT * FROM stock_company WHERE ticker=?', (ticker,)).fetchone()
    if row is None:
        raise StockError(404, '证券不在当前发布范围')
    return dict(row)


DIRECTORY_METRICS = [m for m in METRICS if m.id in CARDS]
DIRECTORY_COLUMNS = [m.column('quarter') for m in DIRECTORY_METRICS] + [
    m.id + ('_instant' if m.kind == 'balance' else '_quarter') + suffix
    for m in DIRECTORY_METRICS for suffix in ('_yoy', '_change')] + ['status_json']


def directory(q='', offset=0, limit=50):
    with snapshot() as (conn, release):
        escaped = q.strip().replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        where = " WHERE ticker LIKE ? ESCAPE '\\' OR name LIKE ? ESCAPE '\\'"
        params = ('%' + escaped + '%',) * 2
        total = conn.execute('SELECT count(*) FROM stock_company' + where, params).fetchone()[0]
        rows = conn.execute(f"""
            WITH page AS (
                SELECT *, CASE WHEN ticker=? OR substr(ticker,1,6)=? THEN 0 ELSE 1 END AS priority
                FROM stock_company {where} ORDER BY priority,ticker LIMIT ? OFFSET ?
            )
            SELECT p.*, {','.join('f.' + column for column in DIRECTORY_COLUMNS)}
            FROM page p LEFT JOIN stock_financials f
              ON f.ticker=p.ticker AND f.report_period=p.latest_report_period
            ORDER BY p.priority,p.ticker
        """, (q, q, *params, limit, offset))
        results = []
        for record in rows:
            co = dict(record)
            co.pop('priority')
            values = {key: co.pop(key) for key in DIRECTORY_COLUMNS}
            states = json.loads(values.pop('status_json') or '{}')
            co['quarter'] = {m.id: metric_point(m, 'instant' if m.kind == 'balance' else 'quarter', co['latest_report_period'], values, states)
                             for m in DIRECTORY_METRICS}
            results.append(co)
        return dict(release_id=release['release_id'], total=total, scope_count=release['scope_count'],
                    offset=offset, limit=limit, results=results, status_labels=STATUS)


def detail(ticker):
    with snapshot() as (conn, release):
        return dict(release=release, company=company(conn, ticker))


def definitions():
    with snapshot() as (_, release):
        return dict(release_id=release['release_id'], metrics_version=VERSION, metrics=catalog(), status_labels=STATUS)


def point_state(row, column, states):
    for reason in ('conflicting', 'not_materialized', 'not_applicable', 'provider_zero_ambiguous', 'missing_component', 'incomparable_base'):
        if column in states.get(reason, []):
            return reason
    if row.get(column) is None:
        return 'missing_component' if column in IMPLICIT_DERIVED else 'missing_source'
    return 'derived' if column in IMPLICIT_DERIVED or column in states.get('derived', []) else 'reported'


def metric_point(metric, effective, end, row, states):
    column = metric.column(effective)
    prefix = metric.id + '_' + effective
    comparison = prefix + '_yoy'
    return dict(period_end=end, value=row.get(column), status=point_state(row, column, states),
                warning='quarter_difference_conflict' if column in states.get('quarter_difference_conflict', []) else None,
                yoy=row.get(comparison), change=row.get(prefix+'_change'),
                comparison_status=point_state(row, comparison, states) if metric.id in CARDS else None)


OVERVIEW = set(CARDS) | {'operating_profit', 'net_income', 'net_margin', 'research_and_development_expense',
    'capital_expenditure_cash', 'total_assets', 'total_liabilities', 'total_equity', 'accounts_receivable',
    'inventories', 'contract_liabilities'}


def financials(ticker, view='overview', basis='quarter', limit=None, release_id=None):
    limit = (ANNUAL_HISTORY if basis == 'annual' else 12) if limit is None else limit
    if view not in ('overview', 'income', 'balance', 'cashflow') or basis not in (*BASES, 'annual'):
        raise StockError(422, '未知报表或期间口径')
    if not 1 <= limit <= (ANNUAL_HISTORY if basis == 'annual' else QUARTER_HISTORY):
        raise StockError(422, '超过展示期间上限')
    metrics = [m for m in METRICS if (m.id in OVERVIEW if view == 'overview' else m.statement == view)]
    with snapshot(expected=release_id) as (conn, release):
        co = company(conn, ticker)
        latest = co['latest_report_period']
        if latest is None:
            rows, ends = {}, []
        else:
            end = date.fromisoformat(latest)
            if basis == 'annual':
                year = end.year if end.month == 12 else end.year - 1
                ends = [date(year-i, 12, 31).isoformat() for i in reversed(range(limit))]
            else:
                ends = [quarter(end, i).isoformat() for i in reversed(range(limit))]
            columns = {'report_period', 'available_at', 'announcement_source', 'source_observed_at', 'source_record_id', 'artifact_sha256', 'status_json'}
            columns.update(m.column(basis) for m in metrics)
            effective_basis = 'ytd' if basis == 'annual' else basis
            columns.update(m.id + '_' + ('instant' if m.kind == 'balance' else effective_basis) + s
                           for m in metrics if m.id in CARDS for s in ('_yoy', '_change'))
            rows = {r['report_period']: dict(r) for r in conn.execute(
                'SELECT ' + ','.join('"'+c+'"' for c in sorted(columns)) +
                ' FROM stock_financials WHERE ticker=? AND report_period BETWEEN ? AND ? ORDER BY report_period',
                (ticker, ends[0], ends[-1]))}
        series = []
        for metric in metrics:
            effective = 'instant' if metric.kind == 'balance' else 'ytd' if basis == 'annual' else basis
            column = metric.column(basis)
            points = []
            for end in ends:
                row = rows.get(end, {})
                states = json.loads(row.get('status_json', '{}'))
                points.append(metric_point(metric, effective, end, row, states))
            series.append(dict(metric_id=metric.id, field=column, name=metric.name, unit=metric.unit,
                period_basis=effective, term_id=metric.term, source_fields=source_fields(metric),calculation=calculation(metric,basis),points=points))
        periods = [dict(start=period_start(date.fromisoformat(end), 'ytd' if basis == 'annual' else basis).isoformat(),
                        end=end, label=end[:4] + ('年度' if basis == 'annual' else 'Q'+str(int(end[5:7])//3))) for end in ends]
        # 来源按报告保存一次，派生组成可按公式与期间定位，不复制逐格血缘。
        return dict(release_id=release['release_id'], ticker=ticker, basis=basis, view=view, periods=periods,
            statement_scope='provider_default', series=series, cards=[s for s in series if s['metric_id'] in CARDS],
            reports=[dict(r) for r in conn.execute('SELECT report_period,available_at,announcement_source,source_observed_at,source_record_id,artifact_sha256 FROM stock_financials WHERE ticker=? ORDER BY report_period',(ticker,))], status_labels=STATUS,
            limitations=['当前取得版本，不是严格历史PIT。', '空值不等于零；来源默认报表范围未经全市场逐公司PDF认证。',
                         '累计差分与TTM要求完整同范围组成；业绩预告不进入正式财务。'])
