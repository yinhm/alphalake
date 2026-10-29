"""只读审阅原生候选的增长、利润和资本需求；不批准预测或修改默认值。"""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re

from engine.data_dictionary import CompanyValuationInput
from engine.orchestrator import run_full_valuation
from engine.module_1_adjustments import capitalize_r_and_d
from datetime import date


def load_annual_evidence(connection, tickers):
    """一次批量读取独立年度宽行；缺EBIT不删除研发和余额。"""
    result = {t:dict(rows=[], cells=[]) for t in tickers}
    marks = ','.join('?' for _ in tickers)
    for row in connection.execute(f"SELECT a.*,c.period_date_annual FROM financials_annual a JOIN companies c USING(ticker) WHERE a.ticker IN ({marks}) ORDER BY a.ticker,a.fy_offset", tickers):
        row = dict(row)
        base = date.fromisoformat(row.pop('period_date_annual')[:10])
        if (base.month,base.day) != (12,31) or row['fy_offset'] < 0:
            raise ValueError('annual evidence period mismatch')
        row['fiscal_year'] = base.year-row['fy_offset']
        result[row['ticker']]['rows'].append(row)
    for row in connection.execute(f"SELECT key,value FROM metadata WHERE key IN ({marks})", ['input_context:'+t for t in tickers]):
        context = json.loads(row['value'])
        if context['ticker'] not in result or row['key'] != 'input_context:'+context['ticker']:
            raise ValueError('annual context identity mismatch')
        result[context['ticker']]['cells'] = [dict(ticker=context['ticker'],**r) for r in context['exceptions'] if r['series']=='annual']
    return result


def annual_capital_evidence(rows, research_life):
    """只读诊断，金额沿用SQLite百万单位；缺队列不补零，租赁代理另审。"""
    history = {r['fiscal_year']:r for r in rows}
    if len(history) != len(rows) or (research_life is not None and research_life <= 0):
        raise ValueError('duplicate year or invalid research life')
    def valid(value): return value is not None and math.isfinite(value)
    result = []
    for year, row in sorted(history.items(), reverse=True):
        cohort = [history.get(y,{}).get('r_and_d_expense') for y in range(year,year-(research_life or 0)-1,-1)]
        missing = [year-i for i,v in enumerate(cohort) if not valid(v) or v < 0]
        asset = amortization = None
        if research_life is None:
            missing = []; asset = amortization = 0.0
        if research_life is not None and not any(y in missing for y in range(year,year-research_life,-1)):
            _, _, asset = capitalize_r_and_d(cohort[0],cohort[1:research_life],research_life)
        if research_life is not None and not missing:
            _, amortization, _ = capitalize_r_and_d(cohort[0],cohort[1:],research_life)
        margin = None
        if amortization is not None and valid(row['ebit']) and valid(row['revenues']) and row['revenues'] > 0:
            margin = (row['ebit']+(cohort[0] if research_life is not None else 0)-amortization)/row['revenues']
        parts = ('bv_equity','bv_debt','cash_and_marketable_securities','minority_interests')
        absent = [key for key in parts if not valid(row[key])]
        capital = None if absent or asset is None else row['bv_equity']+row['bv_debt']-row['cash_and_marketable_securities']+asset
        minority, investments = row.get('minority_interests'), row.get('cross_holdings')
        consolidated = capital+minority if capital is not None and valid(minority) else None
        operating_proxy = consolidated-investments if consolidated is not None and valid(investments) else None
        scope = dict(status='scope_sensitivity_not_valuation_approved', automatic_adoption=False,
            input_capital_million_cny=capital,
            minority_book_equity_million_cny=minority if valid(minority) else None,
            long_term_investment_proxy_million_cny=investments if valid(investments) else None,
            including_minority_capital_million_cny=consolidated,
            excluding_investment_proxy_capital_million_cny=operating_proxy,
            missing_inputs=([*absent]+(['research_asset'] if asset is None else [])
                +[key for key,value in (('minority_interests',minority),('cross_holdings',investments)) if not valid(value)]),
            boundary='合并利润对应资本应含少数股东权益；长期投资代理不等于已核验非经营资产，亦非市值；EBIT投资收益、现金重叠及租赁范围须另审，不能据此批准ROIC或预测倍率')
        result.append(dict(year=year,research_asset_million_cny=asset,research_amortization_million_cny=amortization,
            research_adjusted_margin=margin,research_adjusted_invested_capital_million_cny=consolidated,
            research_adjusted_sales_to_capital=row['revenues']/consolidated if consolidated is not None and consolidated > 0 and valid(row['revenues']) else None,
            unavailable_research_cohort_years=missing,missing_balance_inputs=absent,capital_scope_bridge=scope))
    annual = {r['year']: r for r in result}
    for row in result:
        year = row['year']
        prior = annual.get(year-1)
        bridge = dict(from_year=year-1, to_year=year, status='missing_previous_year',
            components=[], capital_change_million_cny=None, revenue_change_million_cny=None,
            revenue_change_per_capital_change=None, automatic_adoption=False,
            boundary='账面资本变动不等于净再投资；归母权益、现金及债务代理范围未闭合，减值、并购、汇兑等影响未分离；同期收入差额比不是项目回报或获批预测倍率')
        row['capital_change_bridge'] = bridge
        if prior is None:
            continue
        for field, sign in (('bv_equity',1), ('minority_interests',1), ('bv_debt',1), ('cash_and_marketable_securities',-1), ('research_asset_million_cny',1)):
            before, after = ((prior.get(field),row.get(field)) if field == 'research_asset_million_cny'
                else (history[year-1].get(field),history[year].get(field)))
            bridge['components'].append(dict(field=field, coefficient=sign, opening=before, closing=after,
                contribution_million_cny=sign*(after-before) if valid(before) and valid(after) else None))
        before, after = history[year-1].get('revenues'), history[year].get('revenues')
        if valid(before) and valid(after):
            bridge['revenue_change_million_cny'] = after-before
        bridge['status'] = 'missing_capital_components'
        if any(p['contribution_million_cny'] is None for p in bridge['components']):
            continue
        change = sum(p['contribution_million_cny'] for p in bridge['components'])
        if not math.isclose(change, row['research_adjusted_invested_capital_million_cny']-prior['research_adjusted_invested_capital_million_cny'], rel_tol=1e-10, abs_tol=1e-8):
            raise ValueError('historical capital change does not reconcile')
        bridge['capital_change_million_cny'] = change
        bridge['status'] = 'nonpositive_capital_change' if change <= 0 else 'missing_revenue'
        if change > 0 and bridge['revenue_change_million_cny'] is not None:
            bridge['status'] = 'arithmetic_complete_not_valuation_approved'
            bridge['revenue_change_per_capital_change'] = bridge['revenue_change_million_cny']/change
    return result


def capital_proxy_comparison(base_year, model_rows, independent_rows, peers, forecast):
    """最近五个年度存量倍率的透明对照，不据此选择预测参数。"""
    def positive(value):
        return value is not None and math.isfinite(value) and value > 0
    counts = Counter(r['year'] for r in model_rows)
    model = {r['year']: r for r in model_rows if counts[r['year']] == 1}
    independent = {r['year']: r for r in independent_rows or []}
    rows = []
    for year in range(base_year, base_year-5, -1):
        observed = model.get(year)
        ratio = observed['research_adjusted_sales_to_capital'] if observed else None
        other = independent.get(year)
        comparison = dict(year=year, model_sales_to_capital=ratio,
            status=('ambiguous_model_year' if counts[year] > 1 else 'missing_model_year' if observed is None else
                'missing_capital_inputs' if ratio is None else
                'positive_stock_ratio_not_marginal_evidence' if positive(ratio) else 'nonpositive_stock_ratio'),
            missing_balance_inputs=observed.get('missing_balance_inputs') if observed else None,
            unavailable_research_cohort_years=observed.get('unavailable_research_cohort_years') if observed else None,
            independent_sales_to_capital=other['research_adjusted_sales_to_capital'] if other else None,
            independent_scope_bridge=other.get('capital_scope_bridge') if other else None,
            industry_comparisons=[], forecast_counterfactual=None)
        for peer in peers:
            industry_ratio = peer['historical_sales_to_capital']
            comparison['industry_comparisons'].append(dict(industry=peer['industry'], region=peer['region'],
                sales_to_capital=industry_ratio,
                model_to_industry_ratio=ratio/industry_ratio if positive(ratio) and positive(industry_ratio) else None))
        if positive(ratio) and all(r['capital_funding']['incremental_revenue_million_cny'] is not None for r in forecast[:5]):
            # 同一批未来收入增量和投入滞后；这里只量化资本选择，终值/股权桥不参与。
            original = [r['reinvestment_million_cny'] for r in forecast[:5]]
            alternative = [r['capital_funding']['incremental_revenue_million_cny']/ratio for r in forecast[:5]]
            comparison['forecast_counterfactual'] = dict(
                status='stock_ratio_sensitivity_not_selected_forecast',
                investment_years=[r['year'] for r in forecast[:5]],
                annual_reinvestment_million_cny=alternative,
                baseline_reinvestment_million_cny=sum(original),
                alternative_reinvestment_million_cny=sum(alternative),
                reinvestment_change_million_cny=sum(alternative)-sum(original))
        rows.append(comparison)
    return dict(version='native-capital-proxy-comparison-v1', base_year=base_year, years=5,
        rows=rows, positive_model_ratio_years=sum(positive(r['model_sales_to_capital']) for r in rows),
        automatic_adoption=False, cross_basis_merge_allowed=False,
        boundary='年度收入/期末账面资本是存量比；未来收入增量/再投资是假设。反事实仅量化前五年资本需求，不是公司新增效率、完整DCF或置信区间。行业匹配、研发年限、租赁、现金/投资及少数股权范围仍需核对；缺项不延长窗口。')


def assumption_sources(body, source_context=None):
    """解释已解析参数的来源；explicit_input只说明数值存在，不证明用户预测。"""
    context = source_context or {}
    metadata = context.get('source_metadata') or body.get('source_metadata') or {}
    native = context.get('prepared_from_sqlite', False) or metadata.get('valuation_assumptions', '').startswith('native-source-initialization-v1;')
    overrides = context.get('overrides', {})
    generated = context.get('generated_paths', [])
    inputs = body['inputs']
    a = inputs['valuation_assumptions']
    def touches(path, paths):
        return any(path == p or path.startswith(p+'.') or p.startswith(path+'.') for p in paths)
    def driver(path):
        value = inputs
        for part in path.split('.'):
            value = value[part]
        basis = metadata.get(path)
        if touches(path, generated):
            origin = ('generated_named_condition' if any(path == p or path.startswith(p+'.') for p in generated)
                else 'partly_generated_named_condition')
        elif touches(path, overrides) or (basis or '').startswith('User override'):
            origin = 'user_override'
        elif native and basis and not basis.startswith('Original model defaults'):
            origin = 'source_initialized_condition'
        else:
            origin = 'inherited_native_condition' if native else 'caller_supplied_condition'
        return dict(path=path, origin=origin, input_state='unset' if value is None else 'provided',
            recorded_basis=basis, condition=context.get('condition') if touches(path, generated) else None,
            generated_paths=[p for p in generated if touches(path, [p])],
            override_actions={p:'clear' if v is None else 'set' for p, v in overrides.items() if touches(path, [p])})
    parameters = {}
    for name, resolved in body['dcf']['forecast_parameters'].items():
        resolution = resolved['source']
        paths = ['valuation_assumptions.'+name]
        if resolution in ('annual_forecast', 'annual_sales_to_capital', 'annual_net_reinvestment'):
            paths = ['valuation_assumptions.'+resolution]
        elif resolution == 'inherited':
            parent = dict(revenue_growth_years_2_5='revenue_growth_next_year',
                target_operating_margin='operating_margin_next_year', sales_to_capital_stable='sales_to_capital_high')[name]
            paths = ['valuation_assumptions.'+parent]
        elif resolution == 'explicit_financing':
            paths = ['valuation_assumptions.debt_tax_shield']
        elif name == 'growth_perpetuity_rate':
            field = dict(explicit_perpetuity='valuation_assumptions.growth_perpetuity_rate',
                explicit_stable_capped='valuation_assumptions.stable_growth_rate',
                explicit_riskfree='valuation_assumptions.riskfree_after_yr10',
                risk_free_reference='macro_inputs.risk_free_rate')[resolution]
            paths = [field]
            if resolution in ('explicit_stable_capped', 'explicit_riskfree'):
                paths.append('macro_inputs.risk_free_rate')
        elif resolution == 'riskfree_plus_erp_proxy':
            paths = ['valuation_assumptions.riskfree_after_yr10' if a['override_riskfree'] and a['riskfree_after_yr10'] is not None
                else 'macro_inputs.risk_free_rate', 'macro_inputs.equity_risk_premium']
        parameters[name] = dict(resolution=resolution, value=resolved['value'], basis=resolved['basis'],
            drivers=[driver(path) for path in paths])
    return dict(version='native-assumption-sources-v1', parameters=parameters,
        research_tax=driver('valuation_assumptions.research_tax') if inputs['adjustment_inputs']['has_r_and_d'] else None,
        economic_approval='not_inferred_from_input_origin',
        boundary='来源初值、用户覆盖及生成条件均非已认证预测；unset须结合resolution读取引擎回退。年度路径覆盖的标量不是实际驱动，来源说明不替代公司经济证据。')


def summarize_methodology(reviews):
    """按参数和缺口类别汇总；一家公司多种来源各计一次，拒绝保留分母。"""
    origins, resolutions = {}, {}
    for review in reviews:
        for name, parameter in review.get('assumption_sources', {}).get('parameters', {}).items():
            origins.setdefault(name, Counter()).update({d['origin'] for d in parameter['drivers']})
            resolutions.setdefault(name, Counter()).update([parameter['resolution']])
    return dict(companies=len(reviews), reviewed=sum('version' in r for r in reviews),
        not_calculated=sum('version' not in r for r in reviews),
        findings=dict(Counter(f for r in reviews for f in r.get('findings', []))),
        assumption_origin_company_counts={name:dict(sorted(counts.items())) for name, counts in sorted(origins.items())},
        parameter_resolution_company_counts={name:dict(sorted(counts.items())) for name, counts in sorted(resolutions.items())},
        economic_approval='not_inferred', predictive_validity='not_established')


def replay_report_inputs(inputs, body):
    """多业务重放沿用同版原生行业参考，不能从单行业字段补齐分部。"""
    choices = inputs.methodology_choices
    if (choices.cost_of_capital_approach == 'detailed' and choices.reference_capital_inputs is None
            and choices.beta_approach in ('multi_business_us', 'multi_business_global')):
        snapshot = (body.get('reference_snapshot') or {}).get('id')
        if not snapshot:
            raise ValueError('matching native reference snapshot required for multi-business replay')
        from api.routes import _build_industry_lookup, _get_damodaran_store
        store = _get_damodaran_store()
        if store.reference_snapshot.get('id') != snapshot:
            raise ValueError('saved reference snapshot is not the available native publication')
        return run_full_valuation(inputs, industry_lookup=_build_industry_lookup(store))
    return run_full_valuation(inputs)


def review_report(body, annual_evidence=None, source_context=None):
    inputs = CompanyValuationInput.model_validate(body['inputs'])
    if (inputs.reporting_currency != 'CNY' or inputs.stock_price_currency != 'CNY'
            or not re.fullmatch(r'(?:SHSE|SZSE):[0-9]{6}', inputs.ticker)):
        raise ValueError('CNY SH/SZ report required')
    # 复用引擎核对保存输入与结果，不能把被改写的现金流当作待审政策。
    replay = replay_report_inputs(inputs, body)
    for field in ('ltm_financials', 'adjusted', 'cost_of_capital', 'cashflow', 'dcf', 'final'):
        if getattr(replay, field).model_dump(mode='json') != body[field]:
            raise ValueError('saved report does not replay: ' + field)
    if replay.convertible_claim != body.get('convertible_claim'):
        raise ValueError('saved report does not replay: convertible_claim')
    if replay.equity_bridge != body.get('equity_bridge'):
        raise ValueError('saved report does not replay: equity_bridge')
    raw, adjusted, dcf = replay.ltm_financials, replay.adjusted, replay.dcf
    a = inputs.valuation_assumptions
    previous_revenue = raw.revenues
    opening_nol = a.nol_amount if a.override_nol else 0.0
    def reconcile(name, actual, expected, scale):
        # 现金税由E−NOPAT回读；大额利润下容纳浮点消减，不放宽经济口径。
        tolerance = max(1e-8, 8*math.ulp(scale))
        if not math.isclose(actual, expected, rel_tol=1e-10, abs_tol=tolerance):
            raise ValueError('cashflow bridge does not reconcile: '+name)
    rows = []
    for i, (revenue, ebit, reinvestment, fcff, discount) in enumerate(zip(
            dcf.revenue_projections, dcf.ebit_projections, dcf.reinvestment_projections,
            dcf.fcff_projections, dcf.discount_factors, strict=True)):
        nopat = dcf.nopat_projections[i]
        tax_base, cash_tax = dcf.tax_base_projections[i], dcf.cash_tax_projections[i]
        rate, closing_nol = dcf.tax_rate_projections[i], dcf.nol_projections[i]
        nol_added, nol_used = max(0.0, -tax_base), min(opening_nol, max(0.0, tax_base))
        expected_base = (ebit+dcf.research_amortization_projections[i]-a.research_tax.deductions[i]
            if a.research_tax is not None else ebit)
        reconcile('tax_base', tax_base, expected_base, max(abs(ebit), abs(expected_base)))
        reconcile('NOL', closing_nol, opening_nol+nol_added-nol_used, max(abs(tax_base), opening_nol))
        reconcile('cash_tax', cash_tax, (max(0.0, tax_base)-nol_used)*rate, max(abs(ebit), abs(tax_base)))
        reconcile('NOPAT', nopat, ebit-cash_tax, max(abs(ebit), abs(cash_tax)))
        reconcile('FCFF', fcff, nopat-reinvestment, max(abs(nopat), abs(reinvestment)))
        rows.append(dict(year=i+1, revenue_million_cny=revenue,
            revenue_multiple_of_base=revenue/raw.revenues if raw.revenues and raw.revenues > 0 else None,
            growth=revenue/previous_revenue-1 if previous_revenue else None,
            adjusted_operating_margin=ebit/revenue if revenue else None, economic_ebit_million_cny=ebit,
            tax_base_million_cny=tax_base, cash_tax_million_cny=cash_tax, tax_base_rate=rate,
            opening_nol_million_cny=opening_nol, nol_added_million_cny=nol_added, nol_used_million_cny=nol_used,
            closing_nol_million_cny=closing_nol, operating_tax_basis=dcf.operating_tax_basis,
            research_expense_million_cny=a.research_tax.expenses[i] if a.research_tax else None,
            research_amortization_million_cny=dcf.research_amortization_projections[i] if a.research_tax else None,
            research_tax_deduction_million_cny=a.research_tax.deductions[i] if a.research_tax else None,
            nopat_million_cny=nopat, reinvestment_million_cny=reinvestment,
            reinvestment_rate=reinvestment/nopat if nopat > 0 else None,
            fcff_million_cny=fcff, pv_fcff_million_cny=fcff*discount,
            implied_book_roic=dcf.implied_roic_projections[i]))
        previous_revenue = revenue
        opening_nol = closing_nol
    if a.research_tax is not None:
        for i, row in enumerate(rows):
            research_net = a.research_tax.expenses[i]-dcf.research_amortization_projections[i]
            row['research_net_investment_million_cny'] = research_net
            row['implied_nonresearch_net_reinvestment_million_cny'] = row['reinvestment_million_cny']-research_net
            row['expense_basis_ebit_million_cny'] = row['economic_ebit_million_cny']-research_net
            row['research_expense_to_revenue'] = (a.research_tax.expenses[i]/row['revenue_million_cny']
                if row['revenue_million_cny'] > 0 else None)
    history = sorted(inputs.raw_financials, key=lambda f: f.fiscal_year)
    # 复用引擎逐年研发队列结果；不拿当前研发资产或TTM利润率填历史。
    counts = Counter(f.fiscal_year for f in inputs.raw_financials)
    research = dict(inputs.historical_research_expenses)
    research.update({f.fiscal_year:f.r_and_d_expense for f in inputs.raw_financials if counts[f.fiscal_year] == 1})
    model_annual_evidence = []
    for index, f in enumerate(inputs.raw_financials[:10]):
        cohort = range(f.fiscal_year-inputs.adjustment_inputs.amortization_period_n, f.fiscal_year+1)
        unavailable = [year for year in cohort if research.get(year) is None
            or not math.isfinite(research[year]) or research[year] < 0] if inputs.adjustment_inputs.has_r_and_d else []
        margin = replay.cashflow.historical_margin_by_year[index]
        ratio = replay.cashflow.historical_s_c_by_year[index]
        model_annual_evidence.append(dict(year=f.fiscal_year,
            research_adjusted_margin=margin, research_adjusted_sales_to_capital=ratio,
            unavailable_research_cohort_years=unavailable,
            missing_balance_inputs=[name for name in ('consolidated_book_equity','bv_debt','cash_and_marketable_securities')
                if getattr(f,name) is None],
            boundary='原生历史诊断仅按逐年研发调整；租赁及现金/投资代理口径未因此闭合'))
    if annual_evidence is not None:
        base_year = date.fromisoformat(inputs.period_date_10k[:10]).year
        if (any(r['ticker'] != inputs.ticker or r['fiscal_year'] != base_year-r['fy_offset']
                or r['fy_offset'] < 0 for r in annual_evidence['rows'])
                or any(c['ticker'] != inputs.ticker or c['series'] != 'annual' for c in annual_evidence['cells'])):
            raise ValueError('independent annual evidence identity/period mismatch')
        annual_evidence_rows = annual_capital_evidence(annual_evidence['rows'], inputs.adjustment_inputs.amortization_period_n if inputs.adjustment_inputs.has_r_and_d else None)
    else:
        annual_evidence_rows = None
    basis_comparison = []
    if annual_evidence is not None:
        independent = {r['fiscal_year']:r for r in annual_evidence['rows']}
        for year in sorted(set(independent) | set(counts), reverse=True):
            model_rows = [r for r in inputs.raw_financials if r.fiscal_year == year]
            row = independent.get(year)
            differences = []
            status = 'compared_values_not_semantic_equivalence'
            if len(model_rows) != 1 or row is None:
                status = 'missing_or_ambiguous_model_year' if len(model_rows) != 1 else 'missing_independent_year'
            else:
                for field in ('revenues','ebit','r_and_d_expense','bv_equity','bv_debt',
                              'cash_and_marketable_securities','minority_interests','cross_holdings'):
                    model_value, independent_value = getattr(model_rows[0],field), row.get(field)
                    if model_value != independent_value:
                        differences.append(dict(field=field, model_input=model_value, sqlite_input=independent_value))
            basis_comparison.append(dict(year=year,status=status,differences=differences))
    peers = []
    for peer in (inputs.industry_data, inputs.industry_data_global):
        if peer is not None:
            peers.append(dict(industry=peer.industry_name, region=peer.region,
                pretax_unadjusted_operating_margin=peer.pretax_operating_margin,
                pretax_lease_research_adjusted_operating_margin=peer.pretax_lease_research_adjusted_operating_margin,
                aftertax_lease_research_adjusted_operating_margin=peer.aftertax_lease_research_adjusted_operating_margin,
                historical_sales_to_capital=peer.sales_to_capital,
                comparable_for_adjusted_target_selection=False,
                reason='company_lease_scope_research_life_and_industry_fit_require_review'))
    historical = []
    for i, f in enumerate(history):
        prior = history[i-1] if i and history[i-1].fiscal_year == f.fiscal_year-1 else None
        historical.append(dict(year=f.fiscal_year, revenue_million_cny=f.revenues,
            growth=f.revenues/prior.revenues-1 if prior and prior.revenues and prior.revenues > 0 else None,
            model_input_ebit_margin=f.ebit/f.revenues if f.revenues else None))
    k = inputs.quarters_since_10k
    recent = dict(status='missing_comparable_window', current=None, prior=None)
    from data_sources.us_cn_hk_db import standard_cumulative_ttm
    if standard_cumulative_ttm(inputs):
        windows = json.loads(inputs.prepared_ttm.provenance['cumulative_windows'])
        recent.update(status='reported_ytd_comparison', **windows, period=inputs.period_date_10q)
    elif k and len(inputs.quarterly_financials) >= k+4:
        # 原生季序契约：当前YTD=前k季，上年同窗=偏移4后的k季；不读占位fiscal_year。
        windows = [inputs.quarterly_financials[:k], inputs.quarterly_financials[4:4+k]]
        comparable = []
        for window in windows:
            comparable.append({field:sum(getattr(f,field) for f in window)
                if all(getattr(f,field) is not None for f in window) else None
                for field in ('revenues','ebit')})
        recent.update(status='reported_ytd_comparison', current=comparable[0], prior=comparable[1],
            period=inputs.period_date_10q, quarters=k)
    elif not k and len(history) >= 2 and history[-1].fiscal_year == history[-2].fiscal_year+1:
        recent.update(status='reported_annual_comparison',
            current={f:getattr(history[-1],f) for f in ('revenues','ebit')},
            prior={f:getattr(history[-2],f) for f in ('revenues','ebit')}, period=inputs.period_date_10k)
    if recent['current'] is not None:
        current, prior = recent['current'], recent['prior']
        recent['revenue_growth'] = (current['revenues']/prior['revenues']-1
            if current['revenues'] is not None and prior['revenues'] is not None and prior['revenues'] > 0 else None)
        for window in (current,prior):
            window['model_input_ebit_margin'] = (window['ebit']/window['revenues']
                if window['ebit'] is not None and window['revenues'] else None)
    macro = inputs.macro_inputs
    terminal_wacc = dcf.terminal_wacc
    terminal_roic = dcf.terminal_roic
    g = macro.risk_free_rate
    if a.override_growth_perpetuity and a.growth_perpetuity_rate is not None:
        g = a.growth_perpetuity_rate
    elif a.override_riskfree and a.riskfree_after_yr10 is not None:
        g = a.riskfree_after_yr10
    if not a.override_growth_perpetuity:
        g = min(a.stable_growth_rate if a.stable_growth_rate is not None else g, macro.risk_free_rate)
    sc_high = a.sales_to_capital_high if a.sales_to_capital_high is not None else 2.5
    sc_stable = a.sales_to_capital_stable if a.sales_to_capital_stable is not None else sc_high
    lag = max(0, min(3, a.reinvestment_lag_years)) if a.override_reinvestment_lag else 1
    direct_budget = a.annual_net_reinvestment is not None
    extended_revenue = [raw.revenues or 0.0, *dcf.revenue_projections]
    for _ in range(3):
        extended_revenue.append(extended_revenue[-1]*(1+g))
    for row in rows:
        year = row['year']
        funded_year = None if direct_budget else year+lag
        ratio = None if direct_budget else (a.annual_sales_to_capital[year-1] if a.annual_sales_to_capital is not None else (sc_high if year <= (a.high_growth_years or 5) else sc_stable))
        delta = None if direct_budget else extended_revenue[funded_year]-extended_revenue[funded_year-1]
        expected = a.annual_net_reinvestment[year-1] if direct_budget else delta/ratio
        if not math.isclose(expected, row['reinvestment_million_cny'], rel_tol=1e-12, abs_tol=1e-9):
            raise ValueError('forecast reinvestment does not match explicit budget' if direct_budget else 'forecast reinvestment does not match sales-to-capital funding')
        row['capital_funding'] = dict(revenue_year=funded_year,
            revenue_extension=('not_inferred_from_explicit_budget' if direct_budget else
                'terminal_growth_padding' if funded_year > len(rows) else 'forecast'),
            incremental_revenue_million_cny=delta, sales_to_capital=ratio,
            recomputed_reinvestment_million_cny=expected)
        bridge = dict(status='not_inferred_from_explicit_budget' if direct_budget else 'outside_comparable_forecast', funded_year=funded_year,
            incremental_nopat_million_cny=None, revenue_contribution_million_cny=None,
            nopat_margin_contribution_million_cny=None,
            incremental_nopat_per_reinvestment=None, constant_nopat_margin_incremental_return=None)
        # 不以历史不同税/研发口径补第0年，也不把终值延长收入伪装成已预测利润。
        if not direct_budget and 2 <= funded_year <= len(rows):
            prior, current = rows[funded_year-2:funded_year]
            if prior['revenue_million_cny'] > 0 and current['revenue_million_cny'] > 0:
                prior_margin = prior['nopat_million_cny']/prior['revenue_million_cny']
                current_margin = current['nopat_million_cny']/current['revenue_million_cny']
                revenue_part = delta*prior_margin
                margin_part = current['revenue_million_cny']*(current_margin-prior_margin)
                nopat_delta = current['nopat_million_cny']-prior['nopat_million_cny']
                if not math.isclose(revenue_part+margin_part, nopat_delta, rel_tol=1e-10, abs_tol=1e-8):
                    raise ValueError('incremental NOPAT bridge does not reconcile')
                investment = row['reinvestment_million_cny']
                bridge.update(status='computed' if investment > 0 else 'nonpositive_reinvestment',
                    incremental_nopat_million_cny=nopat_delta,
                    revenue_contribution_million_cny=revenue_part,
                    nopat_margin_contribution_million_cny=margin_part,
                    incremental_nopat_per_reinvestment=nopat_delta/investment if investment > 0 else None,
                    constant_nopat_margin_incremental_return=revenue_part/investment if investment > 0 else None)
        row['incremental_return_bridge'] = bridge
    terminal_fcff = dcf.terminal_fcff
    terminal_share = dcf.pv_terminal_value/dcf.value_of_operating_assets if dcf.value_of_operating_assets else None
    # 对齐共享引擎的终值利润/税口径，显式解释资本规则切换；不依赖更老财务。
    margin = a.target_operating_margin
    if margin is None:
        margin = a.operating_margin_next_year
    if margin is None:
        margin = adjusted.adjusted_ebit/raw.revenues if raw.revenues else 0.0
    effective = a.effective_tax_rate_override_years_1_5
    if effective is None:
        effective = macro.tax_rate_effective if macro.tax_rate_effective is not None else macro.tax_rate_marginal
    terminal_tax = effective if a.override_tax_convergence else macro.tax_rate_marginal
    if a.annual_forecast is not None:
        margin, terminal_tax = a.annual_forecast[-1].margin, a.annual_forecast[-1].tax
    terminal_revenue = rows[-1]['revenue_million_cny']*(1+g)
    research_forecast = dict(status='not_supplied' if inputs.adjustment_inputs.has_r_and_d else 'not_applicable',
        declared_policy_id=None, current_expense_to_revenue=None, different_from_current_ratio_years=[],
        terminal_expense_to_revenue=None, terminal_matches_current_ratio=None,
        policy_claim_matches_path=None, interpretation='未提供显式研发费用与税务路径，不把缺项视为零')
    if a.research_tax is not None:
        ratio = inputs.adjustment_inputs.r_and_d_expense_current/raw.revenues if raw.revenues and raw.revenues > 0 else None
        def matches_ratio(value):
            return ratio is not None and value is not None and math.isclose(value, ratio, rel_tol=1e-10, abs_tol=1e-12)
        different = [r['year'] for r in rows if not matches_ratio(r['research_expense_to_revenue'])] if ratio is not None else []
        terminal_ratio = a.research_tax.terminal_expense/terminal_revenue if terminal_revenue > 0 else None
        terminal_matches = matches_ratio(terminal_ratio) if ratio is not None else None
        claims_ratio = a.research_tax.policy_id == 'research-current-expense-ratio-ordinary-deduction-v1'
        reproduced = not different and terminal_matches if ratio is not None else None
        research_forecast.update(status=('current_ratio_basis_unavailable' if claims_ratio and ratio is None else
                'current_ratio_reproduced' if claims_ratio and reproduced else
                'inherited_ratio_label_differs_from_explicit_path' if claims_ratio else 'explicit_expense_path'),
            declared_policy_id=a.research_tax.policy_id, current_expense_to_revenue=ratio,
            different_from_current_ratio_years=different, terminal_expense_to_revenue=terminal_ratio,
            terminal_matches_current_ratio=terminal_matches, policy_claim_matches_path=reproduced if claims_ratio else None,
            interpretation=('固定研发绝对预算；费用率随收入变化，原policy_id仅作来源标识，不代表本情景仍保持当前费用率'
                if claims_ratio and reproduced is False else
                '所选当前研发费用率的显式条件；未认证公司预测' if claims_ratio and reproduced else
                '用户显式研发费用与扣除路径；不根据标识推断费用率、税收资格或经济合理性'))
    terminal_ebit = terminal_revenue*margin
    tax_base = terminal_ebit
    if a.research_tax is not None:
        life = inputs.adjustment_inputs.amortization_period_n
        tax_base += a.research_tax.terminal_expense * sum((1+g)**-i for i in range(1,life+1))/life-a.research_tax.terminal_deduction
    terminal_nopat = terminal_ebit-max(0.0,tax_base)*terminal_tax
    terminal_investment = terminal_nopat*g/terminal_roic
    if not math.isclose(terminal_nopat-terminal_investment, terminal_fcff, rel_tol=1e-10, abs_tol=1e-8):
        raise ValueError('terminal economic bridge differs from engine')
    if not math.isclose(terminal_fcff/(terminal_wacc-g)+dcf.terminal_tax_transition_value,
            dcf.terminal_value_firm, rel_tol=1e-10, abs_tol=1e-8):
        raise ValueError('terminal normalized value and tax transition differ from engine')
    # 沿用原投入滞后，把同一个终值年度与继续沿用资本倍率的反事实相比。
    funded_delta = rows[-1]['revenue_million_cny']*(1+g)**lag*g
    ending_ratio = None if direct_budget else (a.annual_sales_to_capital[-1] if a.annual_sales_to_capital is not None else sc_stable)
    continued_investment = (rows[-1]['reinvestment_million_cny']*(1+g) if direct_budget else funded_delta/ending_ratio)
    equivalent_ratio = funded_delta/terminal_investment if not direct_budget and terminal_investment > 0 and funded_delta > 0 else None
    spreads = [dict(investment_year=r['year'], funded_year=r['capital_funding']['revenue_year'],
        constant_margin_return=r['incremental_return_bridge']['constant_nopat_margin_incremental_return'],
        initial_wacc=replay.cost_of_capital.wacc,
        spread=r['incremental_return_bridge']['constant_nopat_margin_incremental_return']-replay.cost_of_capital.wacc)
        for r in rows if r['incremental_return_bridge']['constant_nopat_margin_incremental_return'] is not None]
    economic_checks = dict(version='native-economic-consistency-v1', automatic_approval=False,
        cashflow_bridge=dict(status='arithmetic_reconciled', years=len(rows),
            research_basis='explicit_expense_and_deduction' if a.research_tax is not None else
                'economic_ebit_tax_proxy' if inputs.adjustment_inputs.has_r_and_d else 'no_research_capitalization',
            total_cash_tax_million_cny=sum(r['cash_tax_million_cny'] for r in rows),
            total_net_reinvestment_million_cny=sum(r['reinvestment_million_cny'] for r in rows),
            nonresearch_investment_basis='residual_not_verified_budget' if a.research_tax is not None else 'not_inferred',
            boundary='核对已有税基、无到期/上限抵亏及FCFF恒等式，不认证税法或经营预测；总投入已含研发净投入，不另扣一次。无显式研发路径不推算费用化利润或非研发预算。'),
        research_forecast=research_forecast,
        capital_release=dict(years=[r['year'] for r in rows if r['reinvestment_million_cny'] < 0],
            gross_release_million_cny=-sum(min(0.0,r['reinvestment_million_cny']) for r in rows),
            gross_investment_million_cny=sum(max(0.0,r['reinvestment_million_cny']) for r in rows),
            net_reinvestment_million_cny=sum(r['reinvestment_million_cny'] for r in rows),
            nonresearch_release_years=([r['year'] for r in rows if r['implied_nonresearch_net_reinvestment_million_cny'] < 0]
                if a.research_tax else None),
            gross_nonresearch_release_million_cny=(-sum(min(0.0,r['implied_nonresearch_net_reinvestment_million_cny']) for r in rows)
                if a.research_tax else None),
            recoverability_verified=False,
            boundary='总净投入已含研发与非研发分量；两类释放金额不能相加，也不能在FCFF中再次加回。负投入不证明资产可回收，净额不能代替逐年回收依据'),
        marginal_return_screen=dict(years=spreads, below_initial_wacc_years=[r['investment_year'] for r in spreads if r['spread'] < 0],
            boundary='恒定税后利润率分量相对初始WACC的筛查；不是项目IRR，不认证时间变化风险或投资因果'),
        terminal_transition=dict(nopat_million_cny=terminal_nopat,
            reinvestment_million_cny=terminal_investment, continued_capital_ratio_reinvestment_million_cny=None if direct_budget else continued_investment,
            reinvestment_rule_change_million_cny=terminal_investment-continued_investment,
            fcff_rule_change_million_cny=continued_investment-terminal_investment,
            equivalent_sales_to_capital=equivalent_ratio, forecast_sales_to_capital=ending_ratio,
            nopat_change_from_last_year_million_cny=terminal_nopat-rows[-1]['nopat_million_cny'],
            reinvestment_change_from_last_year_million_cny=terminal_investment-rows[-1]['reinvestment_million_cny'],
            fcff_change_from_last_year_million_cny=terminal_fcff-rows[-1]['fcff_million_cny'],
            requires_capital_transition_basis=not math.isclose(terminal_investment, continued_investment, rel_tol=1e-10, abs_tol=1e-8),
            boundary=('最后显式预算按稳定增长扩大后与g/ROIC投入比较，只作衔接诊断，不推算永续预算或新增资本回报；研发及非研发范围另审。' if direct_budget else
                '同一终值年度、同一滞后下比较两条再投资规则；等价倍率是代数诊断，不自动替换行业代理或终值ROIC')))
    if direct_budget:
        economic_checks['terminal_transition'].update(
            comparison_basis='last_explicit_budget_scaled_by_terminal_growth_not_perpetual_forecast',
            continued_explicit_budget_reinvestment_million_cny=continued_investment)
    missing = [name for name in ('capex', 'd_a', 'change_in_noncash_wc') if getattr(raw, name) is None]
    result = dict(status='requires_analyst_judgment', automatic_adoption=False,
        unit='million_CNY', ticker=inputs.ticker, economic_checks=economic_checks,
        model_input_history=historical,
        sustainability_evidence=dict(status='requires_company_and_accounting_basis',
            model_basis='saved_model_inputs_after_any_policy_or_user_override',
            independent_basis='sqlite_export_before_native_policy_or_user_override',
            cross_basis_merge_allowed=False,
            input_basis_comparison=basis_comparison,
            annual_rows=model_annual_evidence,
            independent_annual_rows=annual_evidence_rows,
            independent_source='sqlite_annual_rows_and_input_context' if annual_evidence_rows is not None else None,
            supplied_annual_years=sorted(counts),
            supplementary_research_years=sorted(inputs.historical_research_expenses),
            absent_annual_years=[y for y in range(min(counts),max(counts)+1) if y not in counts] if counts else [],
            duplicate_annual_years=[y for y,n in sorted(counts.items()) if n>1],
            research_adjusted_margin_years=sum(r['research_adjusted_margin'] is not None for r in model_annual_evidence),
            research_adjusted_capital_years=sum(r['research_adjusted_sales_to_capital'] is not None for r in model_annual_evidence),
            industry_references=peers,
            boundary='缺项只说明本次估值输入不足，不证明标准库或上游无数据；历史与行业参考均不自动证明未来持续性'),
        model_input_recent_window=recent,
        margin_bridge=dict(model_input_ebit=raw.ebit, research_expense=raw.r_and_d_expense,
            research_amortization=adjusted.amortization_r_and_d,
            lease_adjustment=adjusted.lease_adjustment_to_ebit,
            adjusted_ebit=adjusted.adjusted_ebit,
            model_input_margin=raw.ebit/raw.revenues if raw.revenues else None,
            adjusted_margin=adjusted.adjusted_ebit/raw.revenues if raw.revenues else None),
        forecast=rows,
        capital=dict(proxy_comparison=capital_proxy_comparison(date.fromisoformat(inputs.period_date_10k[:10]).year,
                model_annual_evidence, annual_evidence_rows, peers, rows),
            annual_sales_to_capital=a.annual_sales_to_capital, sales_to_capital_high=None if direct_budget else sc_high,
            high_ratio_basis='not_consumed_by_explicit_budget' if direct_budget else ('annual_path_overrides_two_stage' if a.annual_sales_to_capital is not None else ('explicit_assumption' if a.sales_to_capital_high is not None else 'model_default')),
            sales_to_capital_stable=None if direct_budget else sc_stable,
            stable_ratio_basis='not_consumed_by_explicit_budget' if direct_budget else ('annual_path_overrides_two_stage' if a.annual_sales_to_capital is not None else ('explicit_assumption' if a.sales_to_capital_stable is not None else 'inherits_high_ratio')),
            reinvestment_lag_years=lag,
            forecast_method='explicit_annual_total_net_reinvestment' if direct_budget else 'incremental_revenue_divided_by_sales_to_capital',
            forecast_scope='aggregate_net_reinvestment; do_not_add_working_capital_or_RD_again',
            historical_cashflow_is_forecast_prerequisite=False,
            historical_cashflow_role='classification_and_capital_efficiency_validation_not_automatic_forecast',
            first_five_years_reinvestment_million_cny=sum(r['reinvestment_million_cny'] for r in rows[:5]),
            historical_fcff=replay.cashflow.fcff, missing_historical_cashflow_inputs=missing,
            historical_adjusted_roic=replay.cashflow.historical_roic_by_year,
            marginal_company_capital_efficiency=None,
            incremental_return_basis='forecast_diagnostic_not_observed_company_or_project_ROIC',
            incremental_return_boundary='税后利润率变动含经营利润率、税率及亏损抵扣影响；增量利润不全归因于新增投资，恒定利润率分量亦非因果估计',
            review_required=['资本倍率须区分模型默认、行业存量代理与公司新增资本证据',
                '研发资本化、租赁及现金/投资代理须按相同范围比较',
                '历史报表行可能因缺EBIT而省略，不能据此判定标准收入缺失']),
        terminal=dict(growth=g, wacc=terminal_wacc, assumed_marginal_roic=terminal_roic,
            tax_base_million_cny=dcf.terminal_tax_base, cash_tax_million_cny=dcf.terminal_cash_tax,
            first_year_tax_base_million_cny=dcf.terminal_first_year_tax_base,
            first_year_cash_tax_million_cny=dcf.terminal_first_year_cash_tax,
            tax_transition_value_million_cny=dcf.terminal_tax_transition_value,
            nol_treatment=dcf.terminal_nol_treatment,
            reinvestment_rate=g/terminal_roic,
            fcff_million_cny=terminal_fcff, value_share=terminal_share,
            implied_book_roic=dcf.implied_roic_terminal,
            boundary='终值新增投资回报假设与存量资本隐含回报不同；不强制二者相等'),
        decision=dict(growth='requires_forward_growth_evidence',
            margin='requires_company_margin_sustainability_review',
            capital='requires_marginal_capital_evidence',
            wacc='sensitivity_only_explicit_reference_policy'),
        boundary='同引擎重放只验证计算一致性，非独立语义证据或预测有效性；亏损和负再投资保留，不以阈值批准。')
    if direct_budget:
        result['capital'].update(annual_net_reinvestment=a.annual_net_reinvestment,
            reinvestment_lag_applied=False, budget_evidence_verified=False)
        result['decision']['capital'] = 'requires_total_net_reinvestment_budget_evidence'
    if a.research_tax is not None:
        amort = dcf.terminal_tax_base-dcf.terminal_ebit+a.research_tax.terminal_deduction
        net = a.research_tax.terminal_expense-amort
        result['terminal']['research_capital'] = dict(
            amortization_million_cny=amort, net_investment_million_cny=net,
            nonresearch_net_investment_million_cny=terminal_investment-net,
            evidence_verified=False)
    result['methodology'] = methodology_review(inputs, replay, result, body)
    result['methodology']['assumption_sources'] = assumption_sources(body, source_context)
    return result


def methodology_review(inputs, report, review, reference_body):
    """把现有经济诊断汇总为通用方法契约；不以检查通过批准公司假设。"""
    a, raw, terminal = inputs.valuation_assumptions, report.ltm_financials, review['terminal']
    forecast = review['forecast']
    reference = inputs.methodology_choices.reference_capital_inputs
    findings = []
    def flag(code, applies):
        if applies:
            findings.append(code)
    flag('operating_income_and_asset_bridge_require_scope_evidence', True)
    flag('minority_value_basis_requires_evidence', raw.minority_interests not in (None, 0))
    flag('consolidated_book_equity_required_for_capital_diagnostics', raw.consolidated_book_equity is None)
    flag('lease_capitalization_requires_no_prior_balance_sheet_recognition', inputs.adjustment_inputs.has_operating_leases)
    flag('rd_life_and_ttm_cohorts_are_estimation_policy', inputs.adjustment_inputs.has_r_and_d)
    flag('tax_shield_path_uses_constant_initial_debt_component',
        'initial_debt_component_constant' in report.dcf.tax_shield_basis and
        (any(report.dcf.wacc_tax_shield_adjustments) or report.dcf.terminal_debt_tax_shield_spread > 0 and report.dcf.unused_nol_at_terminal > 0))
    flag('partial_tax_shield_availability_is_proportional_proxy', any(0 < f < 1 for f in report.dcf.debt_tax_shield_availability))
    flag('nol_utilization_requires_tax_law_and_profit_evidence', any(report.dcf.nol_projections) or a.override_nol)
    flag('aggregate_wacc_tax_shield_not_decomposed', 'not_decomposed' in report.dcf.tax_shield_basis and any(v < 1 for v in report.dcf.debt_tax_shield_availability))
    flag('turnaround_path_requires_basis', report.adjusted.adjusted_ebit <= 0)
    flag('capital_release_requires_recoverability_basis', any(r['reinvestment_million_cny'] < 0 for r in forecast) or terminal['growth'] < 0)
    flag('nonpositive_equity_requires_distress_interpretation', report.final.value_per_share is not None and report.final.value_per_share <= 0)
    flag('terminal_loss_requires_finite_life_or_recovery_path', review['economic_checks']['terminal_transition']['nopat_million_cny'] <= 0)
    terminal_rf = a.riskfree_after_yr10 if a.override_riskfree and a.riskfree_after_yr10 is not None else inputs.macro_inputs.risk_free_rate
    flag('terminal_growth_exceeds_currency_riskfree_heuristic', terminal['growth'] > terminal_rf)
    flag('terminal_excess_return_requires_competitive_basis', terminal['assumed_marginal_roic'] > terminal['wacc'])
    flag('terminal_capital_transition_requires_basis', review['economic_checks']['terminal_transition']['requires_capital_transition_basis'])
    flag('future_research_tax_bridge_unspecified', inputs.adjustment_inputs.has_r_and_d and a.research_tax is None)
    flag('research_tax_forecast_requires_expense_deduction_and_NOL_basis', a.research_tax is not None)
    flag('research_expense_ratio_label_differs_from_path',
        review['economic_checks']['research_forecast']['policy_claim_matches_path'] is False)
    flag('research_condition_requires_nonresearch_capital_release_basis', any(
        r.get('implied_nonresearch_net_reinvestment_million_cny',0) < 0 for r in forecast)
        or terminal.get('research_capital',{}).get('nonresearch_net_investment_million_cny',0) < 0)
    terminal_tax = inputs.macro_inputs.tax_rate_marginal
    if a.override_tax_convergence:
        if a.effective_tax_rate_override_years_1_5 is not None:
            terminal_tax = a.effective_tax_rate_override_years_1_5
        elif inputs.macro_inputs.tax_rate_effective is not None:
            terminal_tax = inputs.macro_inputs.tax_rate_effective
    if a.annual_forecast is not None:
        terminal_tax = a.annual_forecast[-1].tax
    flag('perpetual_tax_differs_from_marginal', terminal_tax != inputs.macro_inputs.tax_rate_marginal)
    # 标识实际采用的显式值/默认值，不能从“数值存在”推断它有公司证据。
    defaults = [name for name in ('revenue_growth_next_year','operating_margin_next_year',
        'target_operating_margin','sales_to_capital_high','sales_to_capital_stable',
        'cost_of_capital_stable_override','roic_stable_override') if getattr(a,name) is None
        and not (a.annual_forecast is not None and name in ('revenue_growth_next_year','operating_margin_next_year','target_operating_margin'))
        and not ((a.annual_sales_to_capital is not None or a.annual_net_reinvestment is not None)
            and name in ('sales_to_capital_high','sales_to_capital_stable'))
        and not (a.debt_tax_shield is not None and name == 'cost_of_capital_stable_override')]
    flag('model_defaults_require_explicit_economic_basis', bool(defaults))
    scenario = inputs.model_copy(deep=True)
    scenario.valuation_assumptions.roic_stable_override = terminal['wacc']
    counter = replay_report_inputs(scenario, reference_body) if terminal['wacc'] > 0 else None
    base_value, counter_value = report.final.value_per_share, counter.final.value_per_share if counter else None
    return dict(version='native-methodology-v1', automatic_adoption=False,
        economic_basis='not_established_by_arithmetic', findings=findings,
        convertible_claim=report.convertible_claim,
        input_selection=dict(financial_period=inputs.period_date_10k, latest_period=inputs.period_date_10q,
            financial_currency=inputs.reporting_currency, listing_currency=inputs.stock_price_currency,
            historical_fcff_required=False, missing_historical_cashflow=review['capital']['missing_historical_cashflow_inputs'],
            assumed_defaults=defaults, evidence_rule='explicit_input_is_not_automatically_reported_fact_or_approved_assumption'),
        operating_scope=dict(status='requires_scope_evidence',
            input_ebit=raw.ebit,
            adjustments='explicit_RD_and_lease_inputs_only; statement_EBIT_is_not_certified_operating_income',
            engine_capital_basis='explicit_consolidated_book_equity_plus_debt_minus_cash_plus_research_and_lease_adjustments',
            consolidated_book_equity=raw.consolidated_book_equity,
            minority_bridge_basis='input_amount; native_TDX_book_equity_proxy_not_market_value',
            adjusted_ebit=report.adjusted.adjusted_ebit, research_asset=report.adjusted.value_of_research_asset,
            lease_capital=report.adjusted.pv_of_operating_leases,
            minority_equity=raw.minority_interests, financial_investments=raw.cross_holdings,
            checks=['operating_profit_excludes_nonoperating_returns', 'consolidated_profit_matches_capital_and_minority_scope',
                'cash_and_investments_not_double_counted', 'lease_debt_and_expense_not_capitalized_twice',
                'research_profit_and_capital_use_same_life'],
            boundary='原生ROIC为模型口径诊断；没有公司分类证据时不自动认证经营ROIC'),
        growth_margin_reinvestment=dict(status='arithmetic_reconciled_economic_basis_required',
            revenue_end_multiple=forecast[-1]['revenue_multiple_of_base'],
            revenue_absolute_increase=forecast[-1]['revenue_million_cny']-raw.revenues,
            total_net_reinvestment=sum(r['reinvestment_million_cny'] for r in forecast),
            capital_release_years=[r['year'] for r in forecast if r['reinvestment_million_cny'] < 0],
            below_initial_wacc_years=review['economic_checks']['marginal_return_screen']['below_initial_wacc_years'],
            basis='growth_and_margin_path_with_aggregate_reinvestment; no_separate_RD_or_WC_deduction',
            boundary='收入规模、增长空间、目标利润率及投资滞后须有经济依据；没有统一数值阈值可自动批准'),
        terminal_wacc=dict(tax_shield_basis=report.dcf.tax_shield_basis,
            debt_tax_shield_availability=report.dcf.debt_tax_shield_availability,
            annual_debt_tax_shield_spreads=report.dcf.debt_tax_shield_spreads,
            terminal_debt_tax_shield_spread=report.dcf.terminal_debt_tax_shield_spread,
            explicit_financing_policy=a.debt_tax_shield.model_dump(mode='json') if a.debt_tax_shield else None,
            annual_wacc_adjustments=report.dcf.wacc_tax_shield_adjustments,
            terminal_wacc_adjustment=report.dcf.terminal_tax_shield_adjustment,
            unused_nol_at_terminal=report.dcf.unused_nol_at_terminal,
            terminal_nol_treatment=report.dcf.terminal_nol_treatment,
            growth=terminal['growth'], wacc=terminal['wacc'], roic=terminal['assumed_marginal_roic'],
            reinvestment_rate=terminal['reinvestment_rate'], terminal_riskfree=terminal_rf, terminal_tax=terminal_tax,
            initial_wacc=report.cost_of_capital.wacc,
            initial_wacc_method=inputs.methodology_choices.cost_of_capital_approach,
            reference_policy=reference.model_dump(mode='json') if reference else None,
            currency_and_inflation_basis='requires_same_currency_nominal_or_real_evidence',
            company_risk_basis='credit_tax_shield_geographic_exposure_and_target_weights_not_inferred_from_listing',
            terminal_value_share=terminal['value_share']),
        applicability=dict(scope='SH_SZ_nonfinancial_method_review; industry_eligibility_not_inferred_from_ticker',
            numerical_replay='passed', predictive_validity='not_established',
            uncertainty=dict(method='terminal_ROIC_equals_terminal_WACC_only',
                status='calculated' if counter else 'outside_positive_terminal_ROIC_domain',
                baseline_value_per_share=base_value, counterfactual_value_per_share=counter_value,
                delta_per_share=counter_value-base_value if counter_value is not None and base_value is not None else None,
                probabilities=None, boundary='单因素情景，不是置信区间、不替换基准、不证明准确度')))


def growth_duration_effects(variants, reviews):
    """只对已按统一规则核验的同利润率场景比较，不按价格挑场景。"""
    results = []
    for margin in ('hold', 'history'):
        short, long = f'scenario_fade3_{margin}', f'scenario_fade10_{margin}'
        if any(variants.get(name, {}).get('status') != 'calculated' for name in (short,long)):
            continue
        revenue_delta = reviews[long]['forecast'][-1]['revenue_million_cny']-reviews[short]['forecast'][-1]['revenue_million_cny']
        value_delta = variants[long]['value_per_share']-variants[short]['value_per_share']
        results.append(dict(from_scenario=short, to_scenario=long,
            revenue_year10_change_million_cny=revenue_delta, value_per_share_change=value_delta,
            first5_reinvestment_change_million_cny=reviews[long]['capital']['first_five_years_reinvestment_million_cny']-reviews[short]['capital']['first_five_years_reinvestment_million_cny'],
            higher_revenue_lower_value=revenue_delta > 0 and value_delta < 0,
            selected_scenario=None,
            boundary='已核验同一利润率/税/WACC/资本代理和股权口径的增长路径比较；更高价值不自动证明路径更合理'))
    return results


def review_directory(directory):
    from tools.publish_native_valuation import runtime_identity
    files = {}
    def read(name):
        raw = (directory/name).read_bytes()
        files[name] = hashlib.sha256(raw).hexdigest()
        return json.loads(raw)
    protocol, summary = read('protocol.json'), read('summary.json')
    if (not protocol['tickers'] or len(set(protocol['tickers'])) != len(protocol['tickers'])
            or [r['ticker'] for r in summary['results']] != protocol['tickers']
            or summary['companies'] != len(protocol['tickers'])):
        raise ValueError('fixed company denominator differs')
    from tools.select_native_assumptions import prediction_summary
    if summary.get('prediction_summary') != prediction_summary(summary['results']):
        raise ValueError('saved prediction summary mismatch')
    results = []
    for row in summary['results']:
        ticker = row['ticker']
        if not re.fullmatch(r'(?:SHSE|SZSE):[0-9]{6}', ticker):
            raise ValueError('invalid saved ticker')
        item = dict(ticker=ticker, source_status=row['status'], variants={})
        results.append(item)
        if row['status'] != 'evaluated':
            item['reason'] = row.get('reason')
            continue
        key = ticker.replace(':', '-')
        audit = read(key+'-audit.json')
        from tools.select_native_assumptions import prediction_check
        expected_check=prediction_check(read(key+'-baseline.json'))
        if read(key+'-prediction-check.json') != expected_check or row.get('prediction_check') != expected_check:
            raise ValueError('saved prediction diagnostic mismatch')
        item['historical_standard_revenue'] = audit['forecast'].get('annual_revenue', [])
        history = item['historical_standard_revenue']
        item['historical_standard_revenue_growth'] = [dict(year=current['year'],
            growth=current['revenue']/prior['revenue']-1)
            for prior, current in zip(history, history[1:])
            if current['year'] == prior['year']+1 and prior['revenue'] > 0]
        item['forecast_missing'] = audit['forecast_missing']
        item['assumption_selection'] = audit.get('selection')
        expected_scenarios = {}
        has_selected = audit.get('selection', {}).get('status') == 'selected_conditional'
        if has_selected and ('evidence_selected' not in row['variants'] or audit.get('scenario_generation') is None):
            raise ValueError('saved selected scenario family missing')
        if audit.get('scenario_generation') is not None:
            from tools.select_native_assumptions import scenario_payloads, SCENARIO_RULES
            if protocol.get('scenario_rules') != SCENARIO_RULES:
                raise ValueError('saved scenario rules mismatch')
            expected_scenarios, expected_audit = scenario_payloads(read(key+'-baseline.json'),
                read(key+'-evidence_selected-request.json'))
            if expected_audit != audit['scenario_generation'] or expected_audit != row.get('scenario_generation'):
                raise ValueError('saved scenario audit mismatch')
            if set(name for name in row['variants'] if name.startswith('scenario_')) != set(expected_scenarios):
                raise ValueError('saved scenario set mismatch')
        for variant, saved in row['variants'].items():
            if variant not in ('discount_only', 'joint_candidate', 'evidence_selected') and variant not in expected_scenarios:
                raise ValueError('unknown candidate')
            if saved['status'] != 'calculated':
                item['variants'][variant] = saved
                continue
            report = read(key+'-'+variant+'-result.json')
            if report['inputs']['ticker'] != ticker or report['reference_snapshot']['id'] != protocol['metadata']['reference_snapshot_id']:
                raise ValueError('saved identity/reference mismatch')
            if report['final']['value_per_share'] != saved['value_per_share']:
                raise ValueError('saved summary/result mismatch')
            if variant == 'evidence_selected':
                from tools.select_native_assumptions import select
                selection = audit['selection']
                expected_payload, expected_selection = select(read(key+'-baseline.json'),
                    read(key+'-discount_only-request.json')['inputs'],
                    selection['decisions']['capital']['evidence'], audit['reference_cutoff'],
                    protocol['selection_policy'])
                if (expected_payload is None or selection != expected_selection
                        or read(key+'-evidence_selected-request.json') != expected_payload):
                    raise ValueError('saved selection audit/input mismatch')
                # The native API refreshes this derived comparison metric after WACC.
                expected_inputs = expected_payload['inputs']
                if expected_inputs.get('company_metrics') is not None:
                    expected_inputs['company_metrics']['cost_of_capital'] = report['cost_of_capital']['wacc']
                if report['inputs'] != expected_inputs:
                    raise ValueError('saved selection API/input mismatch')
            if variant in expected_scenarios:
                expected = expected_scenarios[variant]
                if read(key+'-'+variant+'-request.json') != expected:
                    raise ValueError('saved scenario request mismatch')
                if expected['inputs'].get('company_metrics') is not None:
                    expected['inputs']['company_metrics']['cost_of_capital'] = report['cost_of_capital']['wacc']
                if report['inputs'] != expected['inputs']:
                    raise ValueError('saved scenario API/input mismatch')
            if variant == 'joint_candidate':
                forecast, assumptions = audit['forecast'], report['inputs']['valuation_assumptions']
                expected = dict(revenue_growth_next_year=forecast['growth'], revenue_growth_years_2_5=forecast['growth'],
                    operating_margin_next_year=forecast['adjusted_ttm_margin'], target_operating_margin=forecast['adjusted_ttm_margin'],
                    sales_to_capital_high=forecast['sales_to_capital'], sales_to_capital_stable=forecast['sales_to_capital'],
                    stable_growth_rate=forecast['terminal_growth'], roic_stable_override=forecast['terminal_roic'])
                if any(assumptions[key] != value for key,value in expected.items()):
                    raise ValueError('saved forecast audit/input mismatch')
            item['variants'][variant] = review_report(report, read(key+'-annual-evidence.json'))
        item['growth_duration_effects'] = growth_duration_effects(row['variants'],item['variants'])
    return dict(contract='native-policy-review-v2', companies=len(results), results=results,
        source_statuses=dict(Counter(r['source_status'] for r in results)),
        approved_forecasts=0, source_protocol=protocol, source_files=files,
        review_runtime=runtime_identity(directory),
        reviewer_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    result = review_directory(args.directory)
    with args.output.open('x') as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')
