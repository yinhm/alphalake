"""只读核对单股研究的资本回报或两套条件。初稿对照与替换候选重放原生计算。"""
import argparse
from datetime import date, datetime
import json
import math
from pathlib import Path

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


def capital_test(capital, sales, nopat, roic, rate, prior):
    """按利润率、周转、资本成本的顺序核对整体回报差，不作竞争归因。"""
    checked((capital is not None and capital > 0) == (roic is not None), '期初资本与回报可用性不符')
    margin = nopat / sales if sales is not None and sales > 0 else None
    turnover = profit = change = profit_change = None
    if roic is not None:
        checked(math.isclose(nopat / capital, roic, abs_tol=1e-10), '期初资本与账面回报不符')
        profit = nopat - rate * capital
        if prior and prior['economic_profit'] is not None:
            # 本期费率作用于资本净变化，原资本的费率变化另列。净收回保留负号。
            added = capital - prior['opening_capital']
            earnings = nopat - prior['nopat']
            charge = rate * added
            rate_effect = (prior['effective_discount_rate'] - rate) * prior['opening_capital']
            delta = profit - prior['economic_profit']
            checked(math.isclose(earnings - charge + rate_effect, delta, abs_tol=1e-8),
                    '经济利润变动与资本占用费未衔接')
            profit_change = dict(capital_change=added, nopat_change=earnings, capital_charge=charge,
                                 after_capital_charge=earnings-charge, rate_effect=rate_effect, change=delta)
        if margin is not None:
            turnover = sales / capital
            if prior and prior['turnover'] is not None:
                change = dict(margin=(margin - prior['nopat_margin']) * prior['turnover'],
                              turnover=margin * (turnover - prior['turnover']),
                              discount_rate=prior['effective_discount_rate'] - rate)
                checked(math.isclose(sum(change.values()), roic - rate - prior['book_spread'],
                                     abs_tol=1e-10), '回报差变动未衔接')
    return dict(opening_capital=capital, revenue=sales, nopat=nopat, nopat_margin=margin, turnover=turnover,
                economic_profit=profit, economic_profit_change=profit_change, spread_change=change)


def growth_premium(nopat, growth, roic, rate):
    return nopat * growth * (roic - rate) / (roic * rate * (rate - growth))


def terminal_sources(dcf, capital, profit):
    """将原终值现值拆为期末资本、存量经济利润、新投资净现值与过渡项。"""
    rate, growth, roic, nopat, transition, value = (number(dcf['terminal_' + k]) for k in (
        'wacc', 'growth', 'roic', 'nopat', 'tax_transition_value', 'value_firm'))
    factor = number(dcf['discount_factors'][-1])
    checked(None not in (rate, growth, roic, nopat, transition, value, factor)
            and rate > growth and roic > 0 and factor > 0, '终值输入不符')
    if profit is None or rate <= 0:
        return None
    parts = dict(capital=capital * factor, existing_excess=profit / rate * factor,
                 growth_excess=growth_premium(nopat, growth, roic, rate) * factor,
                 tax_transition=transition * factor)
    checked(math.isclose(math.fsum(parts.values()), value * factor, abs_tol=1e-7)
            and math.isclose(value * factor, number(dcf['pv_terminal_value']), abs_tol=1e-7),
            '终值来源与现值未衔接')
    return parts


def terminal_expense_margins(dcf, policy, last):
    """税基恢复当期研发扣除，再减实际支出，避免把税收优惠当经营改善。"""
    sales = number(dcf['terminal_revenue'])
    if not policy or not sales or sales < 0:
        return None
    adjustment = number(policy['terminal_deduction']) - number(policy['terminal_expense'])
    return dict(last_explicit=last['expense_ebit'] if last else None,
                first_terminal=(number(dcf['terminal_first_year_tax_base']) + adjustment) / sales,
                normalized=(number(dcf['terminal_tax_base']) + adjustment) / sales)


def excess_horizon(dcf, years, sources):
    """按时间拆开原模型的经济利润。只对正常存量的等额永续项拆期。"""
    if sources is None or any(row['economic_profit'] is None for row in years):
        return None
    annual = [row['economic_profit'] * factor
              for row, factor in zip(years, dcf['discount_factors'], strict=True)]
    existing = sources['existing_excess']
    tail = existing * (1 + dcf['terminal_wacc']) ** -len(years)
    total = math.fsum([years[0]['opening_capital'], *annual, existing,
                       sources['growth_excess'], sources['tax_transition']])
    checked(math.isclose(total, number(dcf['value_as_going_concern']), abs_tol=1e-7),
            '经济利润现值与持续经营价值未衔接')
    return dict(explicit_by_year=annual, existing_next_block=existing - tail,
                existing_later=tail, block_years=len(years))


def budget_bridge(dcf, review, policy):
    """同一稳态收入下比较延续末年预算与规范化投入。差额为释放给 FCFF 的金额。"""
    transition = review['economic_checks']['terminal_transition']
    continued = number(transition.get('continued_explicit_budget_reinvestment_million_cny'))
    if continued is None:
        return None
    scale = 1 + number(dcf['terminal_growth'])
    last = number(dcf['reinvestment_projections'][-1])
    stable = number(dcf['terminal_reinvestment'])
    release = continued - stable
    kept = number(dcf['terminal_nopat']) - continued
    fcff = number(dcf['terminal_fcff'])
    checked(math.isclose(last * scale, continued, abs_tol=1e-8)
            and math.isclose(release, number(transition['fcff_rule_change_million_cny']), abs_tol=1e-8)
            and math.isclose(kept + release, fcff, abs_tol=1e-8), '延续预算与稳态现金流未衔接')
    split = None
    if policy is not None:
        rd = number(review['forecast'][-1]['research_net_investment_million_cny'])
        terminal = review['terminal']['research_capital']
        normalized = number(terminal['net_investment_million_cny'])
        other = number(terminal['nonresearch_net_investment_million_cny'])
        rd_release = rd * scale - normalized
        other_release = (last - rd) * scale - other
        checked(math.isclose(rd_release + other_release, release, abs_tol=1e-8),
                '净研发与其余预算未衔接')
        split = dict(last_research=rd, normalized_research=normalized,
                     last_other=last - rd, normalized_other=other,
                     research_release=rd_release, other_release=other_release)
    return dict(fcff_at_continued_budget=kept, positive_only_after_switch=kept <= 0 < fcff,
                release=release, split=split)


def return_path(result, review):
    """用相邻累计折现因子还原实际年度折现率，不把整体回报当作新增项目回报。"""
    dcf = result['dcf']
    raw, adj = result['ltm_financials'], result['adjusted']
    parts = [number(raw[k]) for k in ('consolidated_book_equity', 'bv_debt', 'cash_and_marketable_securities')]
    equity, debt, cash = parts
    research, leases = number(adj['value_of_research_asset']), number(adj['pv_of_operating_leases'])
    capital = None if None in (*parts, research, leases) else equity + debt - cash + research + leases
    policy = result['inputs']['valuation_assumptions']['research_tax']
    count = len(review['forecast'])
    checked(len(dcf['ebit_projections']) == len(dcf['cash_tax_projections']) == count,
            '利润或税额路径长度不符')
    research = research_path(result)
    checked(research is None or len(research) == count, '研发路径长度不符')
    years = []
    previous = 1.0
    for row, factor, roic, sales, nopat, net in zip(
            review['forecast'], dcf['discount_factors'], dcf['implied_roic_projections'],
            dcf['revenue_projections'], dcf['nopat_projections'], dcf['reinvestment_projections'], strict=True):
        checked(number(factor) is not None and factor > 0, '累计折现因子须为正')
        rate = previous / factor - 1
        previous = factor
        checked(number(roic) == row['implied_book_roic'], '年度账面回报与复核不符')
        bridge = row['incremental_return_bridge']
        i = len(years)
        ebit = number(dcf['ebit_projections'][i])
        tax = number(dcf['cash_tax_projections'][i])
        checked(math.isclose(ebit - tax, nopat, abs_tol=1e-8), '税后经营利润未衔接')
        margin_parts = cash_sources = None
        if research is not None:
            net_rd = research[i][1]
            expense = number(row['expense_basis_ebit_million_cny'])
            checked(math.isclose(net_rd, number(row['research_net_investment_million_cny']), abs_tol=1e-8)
                    and math.isclose(expense + net_rd, ebit, abs_tol=1e-8),
                    '费用化利润与净研发未衔接')
            earned = expense - tax
            other = net - net_rd
            fcff = number(dcf['fcff_projections'][i])
            checked(math.isclose(earned - other, fcff, abs_tol=1e-8), '扣回净研发后现金流未衔接')
            cash_sources = dict(net_research=net_rd, expense_ebit_less_cash_tax=earned, net_other=other, fcff=fcff)
        if sales is not None and sales > 0:
            margin_parts = dict(adjusted_ebit=ebit/sales, cash_tax=tax/sales)
            if research is not None:
                margin_parts.update(expense_ebit=expense/sales, net_research=net_rd/sales)
        years.append(dict(year=row['year'], effective_discount_rate=rate, book_roic=roic,
                          cash_sources=cash_sources,
                          book_spread=None if roic is None else roic - rate,
                          **capital_test(capital, number(sales), number(nopat), roic, rate, years[-1] if years else None),
                          margin_parts=margin_parts, incremental_status=bridge['status'], funded_year=bridge['funded_year'],
                          incremental_nopat_per_reinvestment=number(bridge['incremental_nopat_per_reinvestment'])
                          if bridge['status'] == 'computed' else None))
        if capital is not None:
            capital += number(net)
    terminal = review['terminal']
    book = number(dcf['implied_roic_terminal'])
    marginal = number(dcf['terminal_roic'])
    wacc = number(dcf['terminal_wacc'])
    checked(book == terminal['implied_book_roic'] and marginal == terminal['assumed_marginal_roic']
            and marginal is not None and wacc is not None, '终值资本回报与复核不符')
    stable = capital_test(capital, number(dcf['terminal_revenue']), number(dcf['terminal_nopat']),
                          book, wacc, years[-1])
    sources = terminal_sources(dcf, capital, stable['economic_profit'])
    return dict(years=years, excess_pv=excess_horizon(dcf, years, sources),
                terminal=dict(book_roic=book, marginal_roic=marginal, wacc=wacc,
                book_spread=None if book is None else book - wacc, marginal_spread=marginal - wacc,
                **stable, pv_sources=sources,
                expense_margins=terminal_expense_margins(dcf, policy, years[-1]['margin_parts'])),
                transition=review['economic_checks']['terminal_transition'],
                budget_bridge=budget_bridge(dcf, review, policy),
                boundary='比率为小数，金额百万元。周转为倍数。预算释放正数表示少投，负数表示多投，按规范化稳态比较。非研发余额用途待核。'
                         'cash_sources 将净研发从利润和投入两边扣回，保留模型现金税。无显式研发路径时不拆。'
                         '回报差变动按利润率、周转、折现率顺序分解，非因果或优势年限。'
                         '经济利润变动按本期折现率计资本净变化的占用费，另列原资本的费率影响。余额无法区分存量提效与新增超额收益。'
                         '增量比率按资金对应期列示，非项目IRR。终值现值中存量含全部显式年投入，不作品牌归因。'
                         'excess_pv按年列显式经济利润现值，仅将存量等额项拆为随后同长区间和更远期，不代表优势期限。')


def loaded(report_id, prefix):
    report = read_report(report_id)
    checked(len(report.tickers) == 1 and report.financial_period and report.information_as_of,
            '需单股报告及完整时点')
    result, review, hashes = scenario(report, prefix)
    return report, result, review, hashes


def draft_model(target, prefix, ticker=None):
    from data_sources.valuation_results import read_json
    from tools.story_revision import verified_model

    checked(prefix.isascii() and prefix.replace('-', '').isalnum(), '模型附件前缀无效')
    files = {k: read_json(Path(target) / f'{prefix}-{k}.json') for k in ('request', 'result', 'review')}
    result, _ = verified_model(ticker or files['request'][0]['inputs']['ticker'], None, files.values())
    checked(result['inputs']['prepared_ttm']['currency'] == 'CNY', '初稿需要人民币报表')
    return result, files['review'][0], {prefix+'-'+k: sha for k, (_, sha) in files.items()}


def verify_review(result, review):
    from tools.review_native_policy import review_report

    replay = review_report(result)
    checked(replay['forecast'] == review['forecast'] and replay['terminal'] == review['terminal']
            and replay['economic_checks']['terminal_transition'] == review['economic_checks']['terminal_transition'],
            '原生重放与已保存的年度或稳态复核不符')


def budget_review(target, prefix, plan, *, draft=False):
    """初稿与已登记报告使用相同的原生计算与年度复核。"""
    from tools.research_budget import reconcile

    if draft:
        result, review, hashes = draft_model(target, prefix, plan['ticker'])
    else:
        _, result, review, hashes = loaded(target, prefix)
    verify_review(result, review)
    return dict(sha256=hashes, **reconcile(plan, result, review, hashes[prefix+'-request']))


def steady_bridge(result, review, capital):
    """拆解末年到正常年现金变化。gK 只固定稳态首年的资本周转，不估计项目回报。"""
    from tools.review_native_policy import assumption_sources

    dcf, inputs = result['dcf'], result['inputs']
    param = assumption_sources(result)['parameters']['growth_perpetuity_rate']
    section, key = param['drivers'][0]['path'].split('.')
    requested = number(inputs[section][key])
    g, rate = number(dcf['terminal_growth']), number(dcf['terminal_roic'])
    last = review['forecast'][-1]
    net, normal = number(dcf['reinvestment_projections'][-1]), number(dcf['terminal_reinvestment'])
    sales, nopat, fcff = (number(dcf['terminal_'+k]) for k in ('revenue', 'nopat', 'fcff'))
    earnings = nopat - number(dcf['nopat_projections'][-1])
    first_tax_effect = number(dcf['terminal_cash_tax']) - number(dcf['terminal_first_year_cash_tax'])
    change = fcff - number(dcf['fcff_projections'][-1])
    checked(requested is not None and param['value'] == g and rate > 0
            and math.isclose(sales, dcf['revenue_projections'][-1] * (1+g), abs_tol=1e-8)
            and math.isclose(normal, nopat*g/rate, abs_tol=1e-8)
            and math.isclose(earnings + (net-normal), change, abs_tol=1e-8)
            and math.isclose(change, review['economic_checks']['terminal_transition'][
                'fcff_change_from_last_year_million_cny'], abs_tol=1e-8), '稳态增长、投入或现金变化未衔接')
    turnover = None
    if capital is not None and capital > 0 and sales > 0:
        same = number(g * capital)
        turnover = dict(at_constant_turnover=same, last_less_constant=net-same, constant_less_normal=same-normal)
    return dict(last_growth=last['growth'], growth_source=param['resolution'], growth_input=requested,
                effective_growth=g, growth_adjustment=g-requested,
                linked_to_wacc=inputs['valuation_assumptions']['roic_stable_override'] is None,
                adjusted_margin=dcf['terminal_margin'], last_net=net, normal_net=normal,
                turnover_test=turnover, nopat_change=earnings, lower_investment=net-normal,
                normal_fcff=fcff, normal_fcff_change=change, first_tax_effect=first_tax_effect,
                first_fcff=fcff+first_tax_effect,
                basis='末年减稳态净投入为正表示少投。以稳态首年期初资本乘有效增长作等周转参照，'
                      '两段差额仅定位待解释金额。过渡首年与正常年为同一收入下的两种税额。')


def returns(report_id, prefix, *, draft=False):
    if draft:
        result, review, hashes = draft_model(report_id, prefix)
        verify_review(result, review)
        report = None
    else:
        report, result, review, hashes = loaded(report_id, prefix)
    path = return_path(result, review)
    return dict(report=None if draft else report_id, ticker=result['ticker'],
                period=result['inputs']['prepared_ttm']['period_end'], base=prefix, sha256=hashes,
                limitations=report.limitations if report else ['未登记初稿，仅核对计算与输入'],
                steady_bridge=steady_bridge(result, review, path['terminal']['opening_capital']), **path)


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
    for year, row in history.items():
        # 只接相邻财年。五年窗口首年可引用上一年末资本，但不增加一个观察年。
        prior = history.get(year - 1, {})
        sales, multiple = prior.get('revenue_million_cny'), prior.get('sales_to_closing_capital')
        current, margin = row['revenue_million_cny'], row['adjusted_margin']
        turnover = None
        if (not inputs['adjustment_inputs']['has_operating_leases']
                and all(x is not None and x > 0 for x in (sales, multiple, current))):
            turnover = current / (sales / multiple)
        row.update(sales_to_opening_capital=turnover,
                   adjusted_ebit_on_opening_capital=margin * turnover
                   if margin is not None and turnover is not None else None)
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
                  '历史模型口径，非市场份额或竞争优势年限。期初资本周转仅接相邻财年，'
                  '调整EBIT与期初资本之比为税前诊断，不能减WACC或代替税后回报。')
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


def research_path(result):
    policy = result['inputs']['valuation_assumptions'].get('research_tax')
    if policy is None:
        return None
    dcf = result['dcf']
    expenses, amortization = policy['expenses'], dcf['research_amortization_projections']
    checked(len(expenses) == len(amortization) == len(dcf['fcff_projections']), '研发路径长度不符')
    rows = []
    for expense, amort in zip(expenses, amortization):
        checked(number(expense) is not None and number(amort) is not None, '研发费用或摊销缺失')
        rows.append((expense, expense - amort))
    return rows


def investment_path(result):
    """按实际预测年累计，对照收入放缓时仍保留的投入和现金。"""
    dcf = result['dcf']
    research = research_path(result)
    amounts = dict(invested=0, released=0, net=0, fcff=0, research_expense=None,
                   net_research=None, net_other=None)
    if research is not None:
        amounts.update(research_expense=0, net_research=0)
    path = []
    for i, (sales, net, cash) in enumerate(zip(dcf['revenue_projections'], dcf['reinvestment_projections'],
                                                dcf['fcff_projections'], strict=True)):
        net, cash = number(net), number(cash)
        amounts['invested'] += max(net, 0)
        amounts['released'] += max(-net, 0)
        amounts['net'] += net
        amounts['fcff'] += cash
        if research is not None:
            expense, net_rd = research[i]
            amounts['research_expense'] += expense
            amounts['net_research'] += net_rd
            amounts['net_other'] = amounts['net'] - amounts['net_research']
        path.append(dict(year=i+1, revenue=number(sales), **amounts))
    return path


def joint_changes(base, other, years):
    """按共同年份核算销售、费用和资本的联动。净研发在利润和净投入中抵消。"""
    left, right = research_path(base), research_path(other)
    if left is None or right is None:
        return None
    rows = []
    for i, y in enumerate(years):
        expense = right[i][0] - left[i][0]
        research = right[i][1] - left[i][1]
        profit = y['adjusted_ebit'] - research
        other_cost = y['revenue'] - profit - expense
        other_net = y['net_reinvestment'] - research
        cash = y['revenue'] - other_cost - expense - y['cash_tax'] - other_net
        checked(math.isclose(cash, y['fcff'], abs_tol=1e-7), '收入、费用、税及非研发投入未衔接')
        rows.append(dict(year=y['year'], research_expense=expense, net_research=research,
                         expense_ebit=profit, other_net_cost=other_cost, net_other=other_net))
    return rows


def operating_bridge(base, other):
    """对照减基准。只拆已计算的集团现金差，不认定项目带来的净增量。"""
    def annual(dcf):
        fields = ('revenue_projections', 'ebit_projections', 'cash_tax_projections', 'nopat_projections',
                  'reinvestment_projections', 'fcff_projections', 'discount_factors')
        rows = list(zip(*(dcf[k] for k in fields), strict=True))
        for row in rows:
            checked(all(number(x) is not None for x in row) and row[-1] > 0, '年度经营数据或折现因子缺失')
            _, ebit, tax, profit, investment, cash, _ = row
            checked(math.isclose(ebit-tax, profit, abs_tol=1e-8)
                    and math.isclose(profit-investment, cash, abs_tol=1e-8), '利润、税与再投资未衔接')
        checked(math.isclose(math.fsum(r[-2]*r[-1] for r in rows), dcf['pv_cash_flows_sum'],
                             abs_tol=1e-8), '年度现金流现值未衔接')
        return rows

    a, b = annual(base), annual(other)
    years = []
    cumulative_sales = 0.0
    for i, (left, right) in enumerate(zip(a, b), 1):
        sales, ebit, tax, profit, investment, cash, factor = left
        ds, de, dt, dp, di, dc, df = (y-x for x, y in zip(left, right))
        scale = ds * (ebit/sales) if sales > 0 and right[0] > 0 else None
        growth_delta = growth_to_base = None
        if i > 1:
            prior, prior_other = a[i-2][0], b[i-2][0]
            if prior_other > 0 and sales > 0:
                growth_to_base = sales / prior_other - 1
            if min(prior, prior_other) > 0:
                growth_delta = right[0] / prior_other - sales / prior
        cumulative_sales += ds
        years.append(dict(year=i, revenue=ds, cumulative_revenue=cumulative_sales,
                          adjusted_ebit=de, revenue_at_base_margin=scale,
                          revenue_gap_ratio=ds/sales if sales > 0 else None,
                          growth_delta=growth_delta, growth_to_base=growth_to_base,
                          margin_effect=None if scale is None else de-scale,
                          cash_tax=dt, nopat=dp, net_reinvestment=di, fcff=dc,
                          cashflow_pv_effect=dc*factor, discount_pv_effect=right[-2]*df))
    n = len(years)
    unmatched = math.fsum(r[-2]*r[-1] for r in b[n:]) - math.fsum(r[-2]*r[-1] for r in a[n:])
    terminal = other['pv_terminal_value'] - base['pv_terminal_value']
    effects = dict(cashflow=math.fsum(y['cashflow_pv_effect'] for y in years),
                   discount=math.fsum(y['discount_pv_effect'] for y in years),
                   unmatched_years=unmatched, terminal=terminal)
    actual = other['value_as_going_concern'] - base['value_as_going_concern']
    checked(math.isclose(math.fsum(effects.values()), actual, abs_tol=1e-7), '经营价值变化未衔接')
    return dict(years=years, pv_effects=effects,
                basis='共同年份逐年差额。先按基准调整营业利润率算收入影响，再列利润率影响。'
                      '收入差率以当年基准为分母。自第二年列增速差及对照从上年收入达到当年基准所需的增速。'
                      '现金流差按基准折现，折现差按对照现金流。期限不同的尾段和终值现值另列。'
                      '此为条件差额，不能认定项目归因或新增回报。')


def terminal_bridge(base, other):
    """同一终值起点。先换正常年现金，再换资本化倍数、过渡项及显式期折现。"""
    if len(base['discount_factors']) != len(other['discount_factors']):
        return None

    def parts(dcf):
        sales, margin, growth, cost, tax, net, cash, transition, value = (
            number(dcf['terminal_' + k]) for k in ('revenue', 'margin', 'growth', 'wacc', 'cash_tax',
                                                   'reinvestment', 'fcff', 'tax_transition_value', 'value_firm'))
        factor = number(dcf['discount_factors'][-1])
        checked(None not in (sales, margin, growth, cost, tax, net, cash, transition, value, factor)
                and cost > growth and factor > 0, '缺有效稳态条件')
        multiple = 1 / (cost - growth)
        checked(math.isclose(sales, dcf['revenue_projections'][-1]*(1+growth), abs_tol=1e-8)
                and math.isclose(sales*margin - tax - net, cash, abs_tol=1e-8)
                and math.isclose(cash*multiple + transition, value, abs_tol=1e-7)
                and math.isclose(value*factor, dcf['pv_terminal_value'], abs_tol=1e-7),
                '正常年经营、过渡项与终值现值未衔接')
        return sales, margin, tax, net, cash, multiple, transition, value, factor

    sales, margin, tax, net, _, multiple, transition, _, factor = parts(base)
    s, m, t, n, cash, k, trans, value, f = parts(other)
    scale = multiple * factor
    effects = dict(revenue=(s-sales)*margin*scale, margin=s*(m-margin)*scale,
                   cash_tax=(tax-t)*scale, reinvestment=(net-n)*scale,
                   capitalization=cash*(k-multiple)*factor,
                   tax_transition=(trans-transition)*factor, discount=value*(f-factor))
    delta = other['pv_terminal_value'] - base['pv_terminal_value']
    checked(math.isclose(math.fsum(effects.values()), delta, abs_tol=1e-7), '终值现值差额未衔接')
    return dict(pv_effects=effects, basis='正常年收入含末年基数和首步增长。先换收入、利润率、税、投入，'
                '再换资本化倍数 1/(WACC-g)、税务过渡、显式期累计折现。各项有联动，不作单因素归因。')


def terminal_drivers(base, other):
    """把正常 NOPAT / WACC 与增长溢价分开。乘积差逐层用两端均值分摊交互项。"""
    if len(base['dcf']['discount_factors']) != len(other['dcf']['discount_factors']):
        return None

    def parts(result):
        d = result['dcf']
        sales, g, r, ret, margin, tax, nopat, transition = (
            number(d['terminal_' + k]) for k in ('revenue', 'growth', 'wacc', 'roic', 'margin',
                                                 'cash_tax', 'nopat', 'tax_transition_value'))
        factor = number(d['discount_factors'][-1])
        last = number(d['revenue_projections'][-1])
        checked(None not in (sales, g, r, ret, margin, tax, nopat, transition, factor, last)
                and r > g > -1 and ret > 0 and factor > 0, '终值驱动参数无效')
        if r <= 0 or sales <= 0 or last <= 0:
            return None
        premium = growth_premium(nopat, g, ret, r) * factor
        checked(math.isclose(last * (1 + g), sales, abs_tol=1e-8)
                and math.isclose(sales * margin - tax, nopat, abs_tol=1e-8)
                and math.isclose((nopat/r + transition)*factor + premium, number(d['pv_terminal_value']),
                                 abs_tol=1e-7), '终值驱动与现值未衔接')
        policy = result['inputs']['valuation_assumptions'].get('research_tax')
        expense = terminal_expense_margins(d, policy, None)
        return dict(last=last, sales=sales, growth=g, adjusted=margin, tax=tax/sales,
                    expense=expense['normalized'] if expense else None, earnings=nopat,
                    rate_multiple=1/r, factor=factor, growth_excess=premium, transition=transition*factor)

    a, b = parts(base), parts(other)
    if a is None or b is None:
        return None

    def diff(key):
        return b[key] - a[key]

    def mean(key):
        return (a[key] + b[key]) / 2

    # Δ(XY) = ΔX × 均值(Y) + 均值(X) × ΔY，依次拆 N × (D/r)、收入 × 税后利润率、末年收入 × (1+g)。
    scale = (a['factor']*a['rate_multiple'] + b['factor']*b['rate_multiple']) / 2
    per_sale = (mean('adjusted') - mean('tax')) * scale
    effects = dict(last_revenue=diff('last')*(1+mean('growth'))*per_sale,
                   first_growth=mean('last')*diff('growth')*per_sale,
                   adjusted_margin=mean('sales')*diff('adjusted')*scale,
                   cash_tax_margin=-mean('sales')*diff('tax')*scale,
                   wacc=mean('earnings')*mean('factor')*diff('rate_multiple'),
                   discount=mean('earnings')*mean('rate_multiple')*diff('factor'),
                   growth_excess=diff('growth_excess'), tax_transition=diff('transition'))
    delta = other['dcf']['pv_terminal_value'] - base['dcf']['pv_terminal_value']
    checked(math.isclose(math.fsum(effects.values()), delta, abs_tol=1e-7), '终值驱动差额未衔接')
    split = None
    if a['expense'] is not None and b['expense'] is not None:
        expense = mean('sales') * diff('expense') * scale
        split = dict(expense_margin=expense, net_research_margin=effects['adjusted_margin']-expense)
    return dict(pv_effects=effects, adjusted_margin_split=split,
                basis='对照减基准，百万元。按两端均值分摊乘积差。首步增长与新增投资溢价分列。'
                      '研发拆分仅解释调整利润率，缺显式路径留空。各项联动，不能当作因果或重复加总。')


def metrics(result):
    dcf = result['dcf']
    checked(math.isclose(dcf['pv_cash_flows_sum'] + dcf['pv_terminal_value'],
                         dcf['value_as_going_concern'], abs_tol=1e-8), '经营现值未衔接')
    return dict(first_revenue=dcf['revenue_projections'][0],
                first_nopat=dcf['nopat_projections'][0], first_investment=dcf['reinvestment_projections'][0],
                first_fcff=dcf['fcff_projections'][0], last_revenue=dcf['revenue_projections'][-1],
                initial_wacc=result['cost_of_capital']['wacc'],
                **{key: dcf[key] for key in ('terminal_growth', 'terminal_margin', 'terminal_wacc',
                   'terminal_roic', 'implied_roic_terminal',
                   'terminal_revenue', 'terminal_nopat', 'terminal_reinvestment', 'terminal_fcff', 'pv_cash_flows_sum',
                   'pv_terminal_value', 'value_as_going_concern', 'value_of_equity')},
                value_per_share=result['final']['value_per_share'])


def contrast(report_id, base, other, *, draft=False):
    checked(base != other, '需要两个不同的条件前缀')
    if draft:
        a, review, ah = draft_model(report_id, base)
        verify_review(a, review)
        b, review, bh = draft_model(report_id, other, a['ticker'])
        verify_review(b, review)
        ticker, period = a['ticker'], a['inputs']['prepared_ttm']['period_end']
        limitations = ['未登记初稿，仅核对计算与输入']
    else:
        report, a, _, ah = loaded(report_id, base)
        b, _, bh = scenario(report, other)
        ticker, period = report.tickers[0], report.financial_period.isoformat()
        limitations = report.limitations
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
    bridge = operating_bridge(a['dcf'], b['dcf'])
    return dict(report=None if draft else report_id, ticker=ticker, period=period,
                limitations=limitations, sha256={**ah, **bh}, base=base, other=other,
                units='百万元人民币，增长与回报率为小数，每股值为元',
                boundary='对照减基准。仅比较保存结果，含联动，未核定单因素、报价可比性或预测有效性。'
                         'joint_changes为当年差额，双方均可拆研发时才列。other_net_cost含其他收益，'
                         'net_other含经营占款，二者都是倒推残差，不能认定实际可节省。',
                operating_bridge=bridge, terminal_bridge=terminal_bridge(a['dcf'], b['dcf']),
                terminal_drivers=terminal_drivers(a, b),
                joint_changes=joint_changes(a, b, bridge['years']),
                investment_path=dict(base=investment_path(a), other=investment_path(b),
                                     basis='收入为当年，其余为从首年累计的未折现金额。净投入含净研发，其他为残差。'),
                inputs_changed=diff, base_values=left, other_values=right, delta=delta)


def parser_for_contrast():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report_id', help='单股报告 ID，使用 --draft 时填未登记的模型目录')
    parser.add_argument('other', nargs='?', help='对照附件前缀')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--returns', action='store_true', help='只核对基准的年度及稳态资本回报')
    mode.add_argument('--history', action='store_true', help='近五个完整财年的盈利、资本及预测要求核对')
    mode.add_argument('--budget', type=Path, help='对照逐年净投入核对经营占款、购建与更新')
    parser.add_argument('--draft', action='store_true', help='从模型目录重放两套初稿，或配合 --budget、--returns 复核单套初稿')
    mode.add_argument('--candidate', type=Path, help='以候选主条件目录对照已登记基准，输出修订依据所需的绑定')
    parser.add_argument('--filing-id', help='候选财报定位登记，默认沿用基准的原文登记')
    parser.add_argument('--peer', action='append', default=[], help='同业单股报告ID，仅历史核对，可重复')
    parser.add_argument('--base', default='main', help='基准附件前缀')
    return parser


def parse_args(parser, argv=None):
    args = parser.parse_intermixed_args(argv)
    if bool(args.other) == bool(args.budget or args.returns or args.candidate or args.history):
        parser.error('请选择对照附件前缀或一项专项核对')
    if args.filing_id and not args.candidate:
        parser.error('--filing-id 仅与 --candidate 一起使用')
    if args.peer and not args.history:
        parser.error('--peer 仅与 --history 一起使用')
    if args.draft and not (args.budget or args.returns or args.other):
        parser.error('--draft 需要对照附件前缀、--budget 或 --returns')
    return args


if __name__ == '__main__':
    parser = parser_for_contrast()
    args = parse_args(parser)
    try:
        if args.budget:
            from tools.narrative_valuation import read_json
            output = budget_review(args.report_id, args.base, read_json(args.budget), draft=args.draft)
        elif args.candidate:
            from tools.story_revision import candidate
            output = candidate(args.report_id, args.candidate, args.base, args.filing_id)
        elif args.history:
            output = history(args.report_id, args.base, args.peer)
        elif args.returns:
            output = returns(args.report_id, args.base, draft=args.draft)
        else:
            output = contrast(args.report_id, args.base, args.other, draft=args.draft)
        print(json.dumps(output, ensure_ascii=False, allow_nan=False))
    except (ValueError, KeyError, TypeError, IndexError, OSError) as exc:
        parser.error(str(exc))
