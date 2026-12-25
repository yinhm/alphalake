"""核对研究员逐年填列的现金用途，原模型提供研发路径。只读，不代填预算。"""
from datetime import date
import math
from typing import Literal

from pydantic import Field

from tools.narrative_valuation import Evidence, Record, source_path
from tools.valuation_results import checked, digest_value, number


class BudgetYear(Record):
    end: str
    expansion: float | None = Field(ge=0)
    renewal: float | None = Field(ge=0)
    gross_spend: float | None = Field(default=None, ge=0)
    depreciation: float | None = Field(ge=0)
    closing_wc: float | None
    wc_non_cash: float | None
    other_net: float | None
    non_wc_net: float | None = None
    asset_adjustment: float | None = None
    evidence: list[str] = Field(min_length=1)
    basis: str = Field(min_length=1)
    revisit: str = Field(min_length=1)

    def spending(self):
        gross = self.gross_spend
        if gross is None:
            gross = add(self.expansion, self.renewal)
        else:
            checked(self.expansion is None and self.renewal is None, '购建合计不能和扩建或更新混填')
        fixed = subtract(gross, self.depreciation)
        non_wc = self.non_wc_net
        if non_wc is None:
            non_wc = add(fixed, self.other_net)
        else:
            checked(gross is None and self.expansion is None and self.renewal is None
                    and self.depreciation is None and self.other_net is None, '非周转合计不能和用途分项混填')
        return gross, fixed, non_wc


class Budget(Record):
    ticker: str
    unit: Literal['million_CNY']
    request_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    wc_scope: str = Field(min_length=1)
    wc_kind: Literal['assets_only', 'net']
    opening_wc: float | None
    asset_scope: str | None = Field(default=None, min_length=1)
    opening_assets: float | None = Field(default=None, ge=0)
    sources: list[Evidence] = Field(min_length=1)
    years: list[BudgetYear] = Field(min_length=1)
    steady: BudgetYear | None = None


def add(*amounts):
    """只有各分量都已知时才允许相加，包括反推时的期初余额。"""
    if None in amounts:
        return None
    try:
        return number(math.fsum(amounts))
    except OverflowError as exc:
        raise ValueError('预算合计溢出') from exc


def subtract(value, *amounts):
    if None in amounts:
        return None
    return add(value, *(-v for v in amounts))


def ratio(amount, revenue):
    if amount is not None and revenue is not None and revenue > 0:
        return number(amount/revenue)


def steady_budget(year, opening, assets, terminal, research, conflicts):
    """独立列支与正常稳态比。沿用模型净研发与正常利润，不把反推占款当开账余额。"""
    gross, fixed, non_wc = year.spending()
    wc = subtract(year.closing_wc, opening, year.wc_non_cash)
    original = number(terminal['terminal_reinvestment'])
    room = subtract(original, research, wc)
    total = add(non_wc, wc, research)
    g, nopat = number(terminal['terminal_growth']), number(terminal['terminal_nopat'])
    closing_assets = add(assets, fixed, year.asset_adjustment)
    required = None
    if closing_assets is not None and closing_assets < -1e-8:
        conflicts.append(dict(end=year.end, field='closing_assets', value=closing_assets))
    if (total is not None and total > 0 and g > 0 and nopat > 0 and terminal['terminal_revenue'] > 0
            and not any(c['field'] == 'closing_assets' for c in conflicts)):
        required = number(nopat*g/total)
    return dict(end=year.end, change_wc=wc, gross_spend=gross, non_wc_net=non_wc, net_research=research,
                closing_assets=closing_assets, remaining_after_wc=room,
                gross_capacity=subtract(add(room, year.depreciation), year.other_net),
                total=total, budget_less_model=subtract(total, original),
                required_marginal_roic=required, required_spread=subtract(required, terminal['terminal_wacc']),
                basis='维持给定增长时预算隐含的新增回报，仅供核对。预算减原投入为正表示尚需资金。')


def reconcile(plan, result, review, request_sha256):
    spec = Budget.model_validate(plan)
    checked(spec.ticker == result['ticker'] and spec.request_sha256 == request_sha256,
            '预算与证券或原请求不符')
    assets_only = spec.wc_kind == 'assets_only'
    entries = spec.years + ([spec.steady] if spec.steady else [])
    checked(not assets_only or all(v is None or v >= 0 for v in
            [spec.opening_wc, *(y.closing_wc for y in entries)]), '纯资产周转余额不能为负')
    checked(bool(spec.asset_scope) == (spec.opening_assets is not None)
            and (spec.asset_scope or all(y.asset_adjustment is None for y in entries)),
            '滚动生产资产须同时给出口径与期初余额')
    sources = {s.id for s in spec.sources}
    checked(len(sources) == len(spec.sources) and sources == {k for y in entries for k in y.evidence}
            and all(len(set(y.evidence)) == len(y.evidence) for y in entries),
            '预算证据重复、缺失或未引用')
    for source in spec.sources:
        source_path(source)
    assumptions = result['inputs']['valuation_assumptions']
    original = assumptions['annual_net_reinvestment']
    checked(original is not None and len(spec.years) <= len(original), '需要显式预算，且不得超过预测期')
    t = date.fromisoformat(result['inputs']['prepared_ttm']['period_end'])
    if spec.steady:
        checked(len(spec.years) == len(original) and spec.steady.end == t.replace(year=t.year+len(original)+1).isoformat(),
                '稳态预算须紧接完整显式期')
    policy = assumptions['research_tax']
    opening = implied = spec.opening_wc
    assets = spec.opening_assets
    base_sales = number(result['ltm_financials']['revenues'])
    rows = []
    conflicts = []
    for i, year in enumerate(spec.years):
        checked(year.end == t.replace(year=t.year+i+1).isoformat(), '需从基期起连续填写每个预测年末')
        row = review['forecast'][i]
        checked(row['year'] == i+1 and original[i] == row['reinvestment_million_cny'], '原预算与实际复核不符')
        research = None
        if policy is not None:
            research = policy['expenses'][i] - result['dcf']['research_amortization_projections'][i]
            checked(math.isclose(research, row['research_net_investment_million_cny'], abs_tol=1e-8),
                    '研发支出与摊销未衔接')
        sales = number(row['revenue_million_cny'])
        wc = subtract(year.closing_wc, opening, year.wc_non_cash)
        parts = dict(expansion=year.expansion, renewal=year.renewal,
                     depreciation_credit=None if year.depreciation is None else -year.depreciation,
                     change_wc=wc, net_research=research, other_net=year.other_net)
        missing = [k for k, v in parts.items() if v is None]
        total = add(*parts.values())
        nonresearch = subtract(original[i], research)
        operating = subtract(number(row['nopat_million_cny']), research)
        if research is not None:
            checked(math.isclose(operating - nonresearch, row['fcff_million_cny'], abs_tol=1e-7),
                    '扣除净研发后的经营贡献、投入与现金未衔接')

        # 从基期连续滚动。绝不拿研究员另填的期末值重置反推路径。
        gross_spend, fixed, non_wc = year.spending()
        change = subtract(nonresearch, non_wc)
        implied = add(implied, change, year.wc_non_cash)
        # 只用独立列明的生产资产现金和账面调整，转固不再增加含在建的余额。
        assets = add(assets, fixed, year.asset_adjustment)
        # 负净占款可能来自预收或供应商信用。只有纯资产余额有非负约束。
        if assets_only and implied is not None and implied < -1e-8:
            conflicts.append(dict(end=year.end, field='implied.closing_wc', value=implied))
        if assets is not None and assets < -1e-8:
            conflicts.append(dict(end=year.end, field='closing_assets', value=assets))

        # 反方向用独立填列的周转余额约束购建，避免把反推数当证据。
        remaining = subtract(nonresearch, wc)
        gross = subtract(add(remaining, year.depreciation), year.other_net)
        before_da = add(subtract(row['economic_ebit_million_cny'], research), year.depreciation)
        implied_path = dict(change_wc=change, closing_wc=implied, wc_to_sales=ratio(implied, sales),
                            remaining_after_wc=remaining, gross_capacity=gross,
                            renewal_capacity=subtract(gross, year.expansion),
                            pre_da_margin=ratio(before_da, sales))
        rows.append(dict(end=year.end, original=original[i], parts=parts, missing=missing,
                         revenue=sales, operating_after_tax=operating, nonresearch=nonresearch,
                         fcff=row['fcff_million_cny'], closing_wc=year.closing_wc,
                         wc_non_cash=year.wc_non_cash, wc_to_sales=ratio(year.closing_wc, sales),
                         gross_spend=gross_spend, non_wc_net=non_wc, asset_adjustment=year.asset_adjustment,
                         closing_assets=assets, gross_gap=subtract(gross_spend, gross),
                         assets_to_sales=ratio(assets, sales), implied=implied_path,
                         total=total, change=subtract(total, original[i])))
        opening = year.closing_wc
    complete = len(rows) == len(original) and all(not row['missing'] for row in rows)
    stable = None
    if len(rows) == len(original):
        terminal = result['dcf']
        rd = review['terminal'].get('research_capital')
        net = number(terminal['terminal_reinvestment'])
        research = rd['net_investment_million_cny'] if policy is not None and rd else None
        other = subtract(net, research)
        increase = subtract(number(terminal['terminal_revenue']), sales)
        rate = implied_path['wc_to_sales']
        wc = number(increase * rate) if None not in (increase, rate) and not conflicts else None
        stable = dict(revenue=terminal['terminal_revenue'], original=net, nonresearch=other,
                      change_wc_at_last_implied_ratio=wc, remaining_after_wc=subtract(other, wc))
        if spec.steady:
            stable['budget'] = steady_budget(spec.steady, opening, assets, terminal, research, conflicts)
    return dict(ticker=spec.ticker, unit=spec.unit, request_sha256=request_sha256,
                plan_digest=digest_value(plan), wc_scope=spec.wc_scope, wc_kind=spec.wc_kind, conflicts=conflicts,
                asset_scope=spec.asset_scope,
                opening=dict(revenue=base_sales, wc=spec.opening_wc, wc_to_sales=ratio(spec.opening_wc, base_sales),
                             assets=spec.opening_assets, assets_to_sales=ratio(spec.opening_assets, base_sales)),
                years=rows, terminal=stable,
                annual_net_reinvestment=[row['total'] for row in rows] if complete and not any(
                    c['field'] == 'closing_assets' for c in conflicts) else None,
                boundary='反推占款与购建余量不能互证。稳态反推沿用末年隐含占比且无非现金变动，仅作压力。另填的稳态预算使用独立余额。'
                         '来源摘要不验证经济归因，缺项不补零，未重估或采纳。')
