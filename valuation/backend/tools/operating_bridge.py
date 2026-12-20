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
    row.update(gross_profit=gross,
               gross_margin=gross / sales if sales and sales > 0 and gross is not None else None,
               cash_less_profit=difference(cash, row['net_income']),
               cash_after_purchases=difference(cash, row['capital_expenditure_cash']))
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
    return dict(prior=prior, current=current, change=delta, scale_at_prior_margin=scale,
                margin_at_current_sales=margin, unexplained_operating_change=residual)


def review(ticker):
    info = pages.detail(ticker)
    company, release = info['company'], info['release']
    if company['financial'] or not company['latest_report_period']:
        raise ValueError('仅适用于有报表的非金融公司')
    result = dict(ticker=ticker, name=company['name'], release_id=release['release_id'],
                  information_as_of=release['information_as_of'], scope=release['statement_scope'],
                  units='CNY except gross_margin (fraction)', latest=company['latest_report_period'])
    for basis in ('quarter', 'ytd'):
        points = {}
        for view in ('income', 'cashflow'):
            data = pages.financials(ticker, view, basis, limit=5, release_id=release['release_id'])
            points.update({s['metric_id']: s['points'] for s in data['series'] if s['metric_id'] in FIELDS})
        pair = [{key: points[key][i] for key in FIELDS} for i in (0, -1)]
        result[basis] = dict(periods=[data['periods'][i] for i in (0, -1)],
                             inputs=pair, **bridge(*(amounts(row) for row in pair)))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ticker')
    print(json.dumps(review(parser.parse_args().ticker), ensure_ascii=False, default=str, indent=2))
