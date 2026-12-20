"""从同版 Stock 生成非金融公司最新单季和累计的同比研究底稿。"""
import argparse
from decimal import Decimal
import json

from data_sources.stock import pages

EXPENSES = ('selling_expenses', 'administrative_expenses', 'research_and_development_expense', 'finance_costs')
FIELDS = ('revenue', 'cost_of_revenue', *EXPENSES, 'operating_profit', 'net_income',
          'operating_cash_flow', 'capital_expenditure_cash')


def difference(a, b):
    return None if a is None or b is None else a - b


def amounts(points):
    row = {key: Decimal(p['value']) if p['value'] is not None and not p['warning']
           and p['status'] in ('reported', 'derived') else None for key, p in points.items()}
    sales, cash = row['revenue'], row['operating_cash_flow']
    gross = difference(sales, row['cost_of_revenue'])
    after_selling = difference(gross, row['selling_expenses'])
    row.update(gross_profit=gross, gross_less_selling=after_selling,
               cash_less_profit=difference(cash, row['net_income']),
               cash_after_purchases=difference(cash, row['capital_expenditure_cash']))
    for key, value in [('gross_margin', gross), ('selling_expense_ratio', row['selling_expenses']),
                       ('gross_less_selling_ratio', after_selling)]:
        row[key] = value / sales if sales and sales > 0 and value is not None else None
    return row


def bridge(prior, current):
    delta = {key: difference(current[key], prior[key]) for key in current}
    scale = margin = None
    if delta['gross_margin'] is not None:
        scale = delta['revenue'] * prior['gross_margin']
        margin = delta['gross_profit'] - scale
    residual = difference(delta['operating_profit'], delta['gross_profit'])
    for key in EXPENSES:
        if residual is not None:
            residual = None if delta[key] is None else residual + delta[key]
    base = prior['revenue']
    growth = delta['revenue'] / base if base and base > 0 and delta['revenue'] is not None else None
    return dict(prior=prior, current=current, change=delta, revenue_growth=growth, scale_at_prior_margin=scale,
                margin_at_current_sales=margin, unexplained_operating_change=residual)


def review(ticker):
    info = pages.detail(ticker)
    company, release = info['company'], info['release']
    if company['financial'] or not company['latest_report_period']:
        raise ValueError('仅适用于有报表的非金融公司')
    result = dict(ticker=ticker, name=company['name'], release_id=release['release_id'],
                  information_as_of=release['information_as_of'], scope=release['statement_scope'],
                  units='CNY except gross_margin, *_ratio and revenue_growth (fractions)', latest=company['latest_report_period'])
    for basis in ('quarter', 'ytd'):
        points = {}
        for view in ('income', 'cashflow'):
            data = pages.financials(ticker, view, basis, limit=5, release_id=release['release_id'])
            points.update({s['metric_id']: s['points'] for s in data['series'] if s['metric_id'] in FIELDS})
        pair = [{key: points[key][i] for key in FIELDS} for i in (0, -1)]
        result[basis] = dict(periods=[data['periods'][i] for i in (0, -1)],
                             inputs=pair, **bridge(*(amounts(row) for row in pair)))
    return result


def compare(ticker, peers):
    if len(set([ticker, *peers])) != 1 + len(peers):
        raise ValueError('对照证券不得重复或包含研究对象')
    target = review(ticker)
    target['peers'] = []
    for other in peers:
        peer = review(other)
        if any(peer[k] != target[k] for k in ('release_id', 'latest', 'scope')):
            raise ValueError(f'{other} 与研究对象版本、期间或报表范围不一致')
        target['peers'].append(peer)
    return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ticker')
    parser.add_argument('--peer', action='append', default=[], help='研究者选定的比较对象，可重复指定')
    args = parser.parse_args()
    print(json.dumps(compare(args.ticker, args.peer), ensure_ascii=False, default=str, indent=2))
