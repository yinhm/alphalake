"""从同版 Stock 生成非金融公司最新单季和累计的同比研究底稿。"""
import argparse
from decimal import Decimal
import json
import math

from data_sources.operating_events import calendar, fingerprint
from data_sources.stock import pages

EXPENSES = ('selling_expenses', 'administrative_expenses', 'research_and_development_expense', 'finance_costs')
FIELDS = ('revenue', 'cost_of_revenue', *EXPENSES, 'operating_profit', 'net_income',
          'operating_cash_flow', 'capital_expenditure_cash')


def difference(a, b):
    return None if a is None or b is None else a - b


def usable_values(points):
    return {key: Decimal(p['value']) if p['value'] is not None and not p['warning']
           and p['status'] in ('reported', 'derived') else None for key, p in points.items()}


def amounts(points):
    return totals(usable_values(points))


def totals(row):
    sales, cash = row['revenue'], row['operating_cash_flow']
    gross = difference(sales, row['cost_of_revenue'])
    after_selling = difference(gross, row['selling_expenses'])
    row.update(gross_profit=gross, gross_less_selling=after_selling,
               cash_less_profit=difference(cash, row['net_income']),
               cash_after_purchases=difference(cash, row['capital_expenditure_cash']))
    for key, value in [('gross_margin', gross), ('selling_expense_ratio', row['selling_expenses']),
                       ('gross_less_selling_ratio', after_selling), ('operating_margin', row['operating_profit'])]:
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
                  units='CNY except *_margin ratios, *_ratio and revenue_growth (fractions)', latest=company['latest_report_period'])
    result['operating_calendar'] = calendar(ticker, result['latest'], result['information_as_of'])
    for basis in ('quarter', 'ytd'):
        points = {}
        for view in ('income', 'cashflow'):
            data = pages.financials(ticker, view, basis, limit=6 if basis == 'quarter' else 5, release_id=release['release_id'])
            points.update({s['metric_id']: s['points'] for s in data['series'] if s['metric_id'] in FIELDS})
        pair = [{key: points[key][i] for key in FIELDS} for i in (-5, -1)]
        result[basis] = dict(periods=[data['periods'][i] for i in (-5, -1)],
                             inputs=pair, **bridge(*(amounts(row) for row in pair)))
        if basis == 'quarter':
            adjacent = [{key: points[key][i] for key in FIELDS} for i in (-6, -2)]
            combined, periods = [], []
            for i, first, last in zip((-6, -2), adjacent, pair):
                a, b = usable_values(first), usable_values(last)
                combined.append(totals({k: None if None in (a[k], b[k]) else a[k] + b[k] for k in FIELDS}))
                periods.append(dict(start=data['periods'][i]['start'], end=data['periods'][i+1]['end']))
            result['two_quarters'] = dict(periods=periods, preceding_inputs=adjacent, **bridge(*combined))
    ttm = pages.financials(ticker, 'income', 'ttm', limit=1, release_id=release['release_id'])
    result['ttm_revenue'] = usable_values({s['metric_id']: s['points'][0] for s in ttm['series']
                                           if s['metric_id'] == 'revenue'})['revenue']
    result['basis_sha256'] = fingerprint(result)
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


def margin_requirements(base, model):
    """在其他净影响占收入比不变的条件下，反推毛利率和销售费用率。"""
    def check(a, b):
        if not math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-9):
            raise ValueError('基期或研发调整与原模型不一致')

    def amount(row, key):
        value = row.get(key)
        if not isinstance(value, Decimal) or not value.is_finite():
            raise ValueError(f'缺少有效金额或比率 {key}')
        return value

    revenue = amount(base, 'revenue')
    if revenue <= 0 or model.get('unit') != 'million_CNY' or not model.get('forecast'):
        raise ValueError('要求正基期收入、百万元模型和显式预测')
    bridge = model['margin_bridge']
    if amount(bridge, 'lease_adjustment') != 0:
        raise ValueError('租赁调整需另行衔接')
    gross = 1 - amount(base, 'cost_of_revenue') / revenue
    selling = amount(base, 'selling_expenses') / revenue
    admin = amount(base, 'administrative_expenses') / revenue
    rd = amount(base, 'research_and_development_expense')
    check(rd, amount(bridge, 'research_expense'))
    ebit = amount(bridge, 'model_input_ebit')
    adjusted = amount(bridge, 'adjusted_ebit')
    check(adjusted, ebit + rd - amount(bridge, 'research_amortization'))
    check(ebit / revenue, amount(bridge, 'model_input_margin'))
    check(adjusted / revenue, amount(bridge, 'adjusted_margin'))
    residual = ebit / revenue - gross + selling + admin + rd / revenue
    years = []
    for year, row in enumerate(model['forecast'], 1):
        sales = amount(row, 'revenue_million_cny')
        if sales <= 0 or row['year'] != year:
            raise ValueError('要求连续预测年与正收入')
        check(sales / revenue, amount(row, 'revenue_multiple_of_base'))
        target = amount(row, 'economic_ebit_million_cny')
        expense = amount(row, 'expense_basis_ebit_million_cny')
        research = amount(row, 'research_expense_million_cny')
        check(target, expense + research - amount(row, 'research_amortization_million_cny'))
        check(target / sales, amount(row, 'adjusted_operating_margin'))
        needed = (expense + research) / sales + admin - residual
        years.append(dict(year=year, revenue=sales, adjusted_margin=target/sales,
                          expense_margin=expense/sales, research_ratio=research/sales,
                          required_gross_margin=needed+selling,
                          required_other_net_ratio=residual + needed + selling - gross,
                          implied_selling_ratio=gross-needed,
                          selling_only_requires_negative_expense=needed > gross,
                          implied_selling_expenses=(gross-needed)*sales,
                          required_gross_margin_fixed_admin=needed+selling-admin+admin*revenue/sales))
    return dict(base=dict(**base, gross_margin=gross, selling_ratio=selling, admin_ratio=admin,
                          expense_margin=ebit/revenue, adjusted_margin=adjusted/revenue,
                          residual_ratio=residual), years=years,
                units='million_CNY; ratios and margins in fractions',
                condition='固定其他净影响率反推毛利或销售费用；另列固定管理费金额对照。固定毛利及销管费率反推其他净影响，不自动剔除损失。')


def capital_requirements(model):
    """逐年核对原研究现金恒等式，保留负投入、亏损及未拆研发。金额均为百万元。"""
    if model['unit'] != 'million_CNY' or not model['forecast']:
        raise ValueError('需要百万元口径的完整预测')
    cash = trough = invested = released = 0
    trough_year = None
    first = model['forecast'][0]
    years = model['forecast']
    for i, row in enumerate(years, 1):
        net = row['reinvestment_million_cny']
        flow = row['fcff_million_cny']
        research = row.get('research_net_investment_million_cny')
        other = row.get('implied_nonresearch_net_reinvestment_million_cny')
        if row['year'] != i or not math.isclose(row['nopat_million_cny']-net, flow, abs_tol=1e-8):
            raise ValueError(f'第{i}年 FCFF 不衔接')
        if (research is None) != (other is None) or (research is not None and not (
                math.isclose(research + other, net, abs_tol=1e-8)
                and math.isclose(row['research_expense_million_cny']-row['research_amortization_million_cny'],
                                 research, abs_tol=1e-8))):
            raise ValueError(f'第{i}年研发及非研发投入不衔接')
        invested += max(0, net)
        released += max(0, -net)
        cash += flow
        if cash < trough:
            trough, trough_year = cash, i
    return dict(years=len(years), first_nopat=first['nopat_million_cny'],
                first_net=first['reinvestment_million_cny'], first_fcff=first['fcff_million_cny'],
                first_research=first.get('research_net_investment_million_cny'),
                first_other=first.get('implied_nonresearch_net_reinvestment_million_cny'),
                invested=invested, released=released, net=invested-released,
                trough_year=trough_year, cumulative_shortfall=-trough, cumulative_fcff=cash,
                last_net=years[-1]['reinvestment_million_cny'],
                terminal_rule_effect=model['economic_checks']['terminal_transition']['fcff_rule_change_million_cny'])


def report_margins(result, report_id, file_id):
    from data_sources.research_reports import read_report, verified_file

    report = read_report(report_id)
    item, path = verified_file(report, file_id)
    model = json.loads(path.read_text(), parse_float=Decimal, parse_int=Decimal)
    if (model.get('ticker') != result['ticker'] or model['ticker'] not in report.tickers
            or str(report.financial_period) != result['latest']
            or model.get('model_input_recent_window', {}).get('period') != result['latest']):
        raise ValueError('报告、模型与 Stock 证券或期间不一致')
    data = pages.financials(result['ticker'], 'income', 'ttm', limit=1, release_id=result['release_id'])
    fields = ('revenue', 'cost_of_revenue', 'selling_expenses', 'administrative_expenses',
              'research_and_development_expense')
    points = {s['metric_id']: s['points'][0] for s in data['series'] if s['metric_id'] in fields}
    base = {key: value / 1000000 for key, value in usable_values(points).items() if value is not None}
    return dict(report_id=report_id, file_id=file_id, sha256=item.sha256,
                period=data['periods'][0], capital=capital_requirements(model), **margin_requirements(base, model))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ticker')
    parser.add_argument('--peer', action='append', default=[], help='研究者选定的比较对象，可重复指定')
    parser.add_argument('--report-id', help='已登记的研究报告，核对原模型逐年利润率要求')
    parser.add_argument('--review-file', help='原生复核附件 ID，默认 main-review')
    args = parser.parse_args()
    if args.review_file and not args.report_id:
        parser.error('--review-file 需要 --report-id')
    result = compare(args.ticker, args.peer)
    if args.report_id:
        try:
            result['margin_requirements'] = report_margins(result, args.report_id, args.review_file or 'main-review')
        except (ValueError, KeyError, TypeError) as error:
            parser.error(f'无法核对原模型利润率：{error}')
    print(json.dumps(result, ensure_ascii=False, default=str, indent=2))
