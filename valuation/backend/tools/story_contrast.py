"""只读核对单股研究的资本回报或对照两套已登记条件，不重算估值。"""
import argparse
from datetime import date, datetime
import json
import math

from data_sources.research_reports import read_report
from tools.compare_valuations import changes
from tools.story_screen import validate_path
from tools.valuation_results import checked, number, registered_json


def scenario(report, prefix):
    files = [registered_json(report, f'{prefix}-{name}') for name in ('request', 'result', 'review')]
    request, result, review = (item[0] for item in files)
    validate_path(report.tickers[0], report.financial_period.isoformat(), request, result, review)
    ttm = result['inputs']['prepared_ttm']
    checked(datetime.fromisoformat(ttm['information_as_of']) <= report.information_as_of
            and ttm['money_unit'] == 'million_reporting_currency' and ttm['currency'] == 'CNY'
            and review['unit'] == 'million_CNY', '资料截止或金额单位不一致')
    return result, review, {entry.id: entry.sha256 for _, entry in files}


def return_path(result, review):
    """用相邻累计折现因子还原实际年度折现率，不把整体回报当作新增项目回报。"""
    dcf = result['dcf']
    years = []
    previous = 1.0
    for row, factor, roic in zip(review['forecast'], dcf['discount_factors'],
                                 dcf['implied_roic_projections'], strict=True):
        checked(number(factor) is not None and factor > 0, '累计折现因子须为正')
        rate = previous / factor - 1
        previous = factor
        checked(number(roic) == row['implied_book_roic'], '年度账面回报与复核不符')
        bridge = row['incremental_return_bridge']
        years.append(dict(year=row['year'], effective_discount_rate=rate, book_roic=roic,
                          book_spread=None if roic is None else roic - rate,
                          incremental_status=bridge['status'], funded_year=bridge['funded_year'],
                          incremental_nopat_per_reinvestment=number(bridge['incremental_nopat_per_reinvestment'])
                          if bridge['status'] == 'computed' else None))
    terminal = review['terminal']
    book = number(dcf['implied_roic_terminal'])
    marginal = number(dcf['terminal_roic'])
    wacc = number(dcf['terminal_wacc'])
    checked(book == terminal['implied_book_roic'] and marginal == terminal['assumed_marginal_roic']
            and marginal is not None and wacc is not None, '终值资本回报与复核不符')
    return dict(years=years, terminal=dict(book_roic=book, marginal_roic=marginal, wacc=wacc,
                book_spread=None if book is None else book - wacc, marginal_spread=marginal - wacc),
                transition=review['economic_checks']['terminal_transition'],
                boundary='比率为小数，金额百万元。账面回报差为条件结果，不能据此认定优势年限。'
                         '增量比率按资金对应期列示，非项目IRR。')


def loaded(report_id, prefix):
    report = read_report(report_id)
    checked(len(report.tickers) == 1 and report.financial_period and report.information_as_of,
            '需单股报告及完整时点')
    result, review, hashes = scenario(report, prefix)
    return report, result, review, hashes


def returns(report_id, prefix):
    report, result, review, hashes = loaded(report_id, prefix)
    return dict(report=report_id, ticker=report.tickers[0], period=report.financial_period.isoformat(),
                base=prefix, sha256=hashes, limitations=report.limitations, **return_path(result, review))


def persistence(values, threshold):
    """缺年中断连续记录，未知与实际低于门槛分开。"""
    run = longest = reached = 0
    for value in values:
        hit = value is not None and value >= threshold
        reached += hit
        run = run + 1 if hit else 0
        longest = max(longest, run)
    return dict(observed=sum(v is not None for v in values), reached=reached, longest=longest)


def annual_history(result, review, end):
    inputs, cash = result['inputs'], result['cashflow']
    rows = inputs['raw_financials']
    roics = cash['historical_roic_by_year']
    checked(roics == review['capital']['historical_adjusted_roic'], '历史回报与复核不符')
    checked(len({r['fiscal_year'] for r in rows}) == len(rows), '重复财年')
    checked(len(roics) == min(10, len(rows)), '历史回报与年度行数不匹配')
    history = {}
    for raw, audit, margin, turnover, roic in zip(
            rows[:10], review['sustainability_evidence']['annual_rows'],
            cash['historical_margin_by_year'], cash['historical_s_c_by_year'], roics, strict=True):
        year = raw['fiscal_year']
        checked(year <= end and year == audit['year'] and margin == audit['research_adjusted_margin']
                and turnover == audit['research_adjusted_sales_to_capital'], '财年或调整口径与复核不符')
        sales = number(raw['revenues'])
        ebit = number(raw['ebit'])
        history[year] = dict(revenue_million_cny=sales, ebit_margin=ebit/sales if sales and sales > 0 and ebit is not None else None,
                             adjusted_margin=number(margin), sales_to_closing_capital=number(turnover),
                             adjusted_roic=number(roic), missing_ebt=raw['earnings_before_tax'] is None,
                             missing_tax=raw['total_tax_expense'] is None,
                             missing_research=audit['unavailable_research_cohort_years'],
                             missing_balance=audit['missing_balance_inputs'])
    return {y: history.get(y) for y in range(end-4, end+1)}


def history(report_id, prefix, peers):
    report, result, review, hashes = loaded(report_id, prefix)
    inputs = result['inputs']
    last = date.fromisoformat(inputs['period_date_10k'][:10])
    checked(last <= report.financial_period, '年度窗口晚于报告期')
    end = last.year
    annual = annual_history(result, review, end)
    output = dict(report=report_id, ticker=report.tickers[0], period=report.financial_period.isoformat(),
                  base=prefix, sha256=hashes, limitations=report.limitations, annual=annual,
                  forecast_tests=[], peers=[], boundary='最近五个财年。比率为小数，差为目标减同业。'
                  '历史模型口径，非市场份额或竞争优势年限。期末资本倍率不代替税后回报。')
    ttm = inputs['prepared_ttm']['financials']
    sales, ebit = number(ttm['revenues']), number(ttm['ebit'])
    current = ebit / sales if sales and sales > 0 and ebit is not None else None
    if current is not None:
        checked(current == review['margin_bridge']['model_input_margin'], '滚动利润率与复核不符')
    output['ttm_ebit_margin'] = current
    historical = [r['ebit_margin'] if r else None for r in annual.values()]
    for row in review['forecast']:
        sales = number(row['revenue_million_cny'])
        ebit = number(row.get('expense_basis_ebit_million_cny'))
        test = dict(year=row['year'])
        if inputs['adjustment_inputs']['has_operating_leases']:
            test['status'] = 'lease_scope_requires_review'
        elif not sales or sales < 0 or ebit is None:
            test['status'] = 'missing_comparable_margin'
        else:
            target = ebit / sales
            test.update(status='diagnostic', expense_margin=target, **persistence(historical, target))
        output['forecast_tests'].append(test)
    seen = set(report.tickers)
    for identifier in peers:
        peer, other, audit, source = loaded(identifier, prefix)
        ticker = peer.tickers[0]
        checked(ticker not in seen, '同业不能重复或包含研究对象')
        seen.add(ticker)
        check_peer(inputs, other['inputs'])
        rows = annual_history(other, audit, end)
        gaps = dict.fromkeys(annual)
        for year, row in annual.items():
            pair = rows[year]
            if row and pair and None not in (row['ebit_margin'], pair['ebit_margin']):
                gaps[year] = row['ebit_margin'] - pair['ebit_margin']
        output['peers'].append(dict(report=identifier, ticker=ticker, sha256=source, annual=rows,
                                    limitations=peer.limitations, ebit_margin_gaps=gaps))
    return output


def check_peer(left, right):
    def basis(inputs):
        ttm, adj = inputs['prepared_ttm'], inputs['adjustment_inputs']
        source = ttm['provenance']['source_database_sha256']
        checked(source, '缺少同版财务来源')
        return (source, ttm['period_end'], datetime.fromisoformat(ttm['information_as_of']),
                inputs['period_date_10k'], adj['has_r_and_d'], adj['amortization_period_n'],
                adj['has_operating_leases'])
    checked(basis(left) == basis(right), '同业财务来源、期间或调整口径不一致')


def investment_path(result):
    """按实际预测年累计，对照收入放缓时仍保留的投入和现金。"""
    dcf = result['dcf']
    policy = result['inputs']['valuation_assumptions'].get('research_tax')
    amounts = dict(invested=0, released=0, net=0, fcff=0, research_expense=None,
                   net_research=None, net_other=None)
    if policy is not None:
        expenses, amortization = policy['expenses'], dcf['research_amortization_projections']
        checked(len(expenses) == len(amortization) == len(dcf['fcff_projections']), '研发路径长度不符')
        amounts.update(research_expense=0, net_research=0)
    path = []
    for i, (sales, net, cash) in enumerate(zip(dcf['revenue_projections'], dcf['reinvestment_projections'],
                                                dcf['fcff_projections'], strict=True)):
        net, cash = number(net), number(cash)
        amounts['invested'] += max(net, 0)
        amounts['released'] += max(-net, 0)
        amounts['net'] += net
        amounts['fcff'] += cash
        if policy is not None:
            expense = number(expenses[i])
            amounts['research_expense'] += expense
            amounts['net_research'] += expense - number(amortization[i])
            amounts['net_other'] = amounts['net'] - amounts['net_research']
        path.append(dict(year=i+1, revenue=number(sales), **amounts))
    return path


def metrics(result):
    dcf = result['dcf']
    checked(math.isclose(dcf['pv_cash_flows_sum'] + dcf['pv_terminal_value'],
                         dcf['value_as_going_concern'], abs_tol=1e-8), '经营现值未衔接')
    return dict(first_revenue=dcf['revenue_projections'][0],
                first_nopat=dcf['nopat_projections'][0], first_investment=dcf['reinvestment_projections'][0],
                first_fcff=dcf['fcff_projections'][0], last_revenue=dcf['revenue_projections'][-1],
                initial_wacc=result['cost_of_capital']['wacc'],
                **{key: dcf[key] for key in ('terminal_growth', 'terminal_wacc', 'terminal_roic',
                   'terminal_nopat', 'terminal_reinvestment', 'terminal_fcff', 'pv_cash_flows_sum',
                   'pv_terminal_value', 'value_as_going_concern', 'value_of_equity')},
                value_per_share=result['final']['value_per_share'])


def contrast(report_id, base, other):
    report = read_report(report_id)
    checked(base != other and len(report.tickers) == 1 and report.financial_period and report.information_as_of,
            '需单股报告、完整时点和两个不同的条件前缀')
    a, _, ah = scenario(report, base)
    b, _, bh = scenario(report, other)
    checked(a['reference_snapshot'] == b['reference_snapshot'] and a['reference_snapshot']['id'],
            '参考版本不一致或缺失')
    diff = list(changes(a['inputs'], b['inputs']))
    checked(all(row['path'].startswith(('/valuation_assumptions/', '/methodology_choices/'))
                or row['path'] == '/company_metrics/cost_of_capital' for row in diff),
            '经营条件与方法之外的输入发生变化，先做跨基期复核')
    left, right = metrics(a), metrics(b)
    delta = {}
    for key, x in left.items():
        x, y = number(x), number(right[key])
        delta[key] = None if x is None or y is None else y - x
    return dict(report=report_id, ticker=report.tickers[0], period=report.financial_period.isoformat(),
                limitations=report.limitations, sha256={**ah, **bh}, base=base, other=other,
                units='百万元人民币，增长与回报率为小数，每股值为元',
                boundary='对照减基准。仅比较保存结果，含联动，未核定单因素、报价可比性或预测有效性。',
                investment_path=dict(base=investment_path(a), other=investment_path(b),
                                     basis='收入为当年，其余为从首年累计的未折现金额。净投入含净研发，其他为残差。'),
                inputs_changed=diff, base_values=left, other_values=right, delta=delta)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report_id')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('other', nargs='?', help='对照附件前缀')
    mode.add_argument('--returns', action='store_true', help='只核对基准的年度及稳态资本回报')
    mode.add_argument('--history', action='store_true', help='近五个完整财年的盈利、资本及预测要求核对')
    parser.add_argument('--peer', action='append', default=[], help='同业单股报告ID，仅历史核对，可重复')
    parser.add_argument('--base', default='main', help='基准附件前缀')
    args = parser.parse_args()
    try:
        if args.peer and not args.history:
            parser.error('--peer 仅与 --history 一起使用')
        if args.history:
            output = history(args.report_id, args.base, args.peer)
        elif args.returns:
            output = returns(args.report_id, args.base)
        else:
            output = contrast(args.report_id, args.base, args.other)
        print(json.dumps(output, ensure_ascii=False, allow_nan=False))
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        parser.error(str(exc))
