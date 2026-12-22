"""只读核对单股研究的资本回报或对照两套已登记条件，不重算估值。"""
import argparse
from datetime import datetime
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


def returns(report_id, prefix):
    report = read_report(report_id)
    checked(len(report.tickers) == 1 and report.financial_period and report.information_as_of,
            '需单股报告及完整时点')
    result, review, hashes = scenario(report, prefix)
    return dict(report=report_id, ticker=report.tickers[0], period=report.financial_period.isoformat(),
                base=prefix, sha256=hashes, limitations=report.limitations, **return_path(result, review))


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
                inputs_changed=diff, base_values=left, other_values=right, delta=delta)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report_id')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('other', nargs='?', help='对照附件前缀')
    mode.add_argument('--returns', action='store_true', help='只核对基准的年度及稳态资本回报')
    parser.add_argument('--base', default='main', help='基准附件前缀')
    args = parser.parse_args()
    try:
        output = returns(args.report_id, args.base) if args.returns else contrast(args.report_id, args.base, args.other)
        print(json.dumps(output, ensure_ascii=False, allow_nan=False))
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        parser.error(str(exc))
