"""核对研究员逐年填列的现金用途，原模型提供研发路径。只读，不代填预算。"""
from datetime import date
import math
from typing import Literal

from pydantic import Field

from tools.narrative_valuation import Evidence, Record, source_path
from tools.valuation_results import checked, digest_value


class BudgetYear(Record):
    end: str
    expansion: float | None = Field(ge=0)
    renewal: float | None = Field(ge=0)
    depreciation: float | None = Field(ge=0)
    closing_wc: float | None
    other_net: float | None
    evidence: list[str] = Field(min_length=1)
    basis: str = Field(min_length=1)
    revisit: str = Field(min_length=1)


class Budget(Record):
    ticker: str
    unit: Literal['million_CNY']
    request_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    opening_wc: float | None
    sources: list[Evidence] = Field(min_length=1)
    years: list[BudgetYear] = Field(min_length=1)


def reconcile(plan, result, review, request_sha256):
    spec = Budget.model_validate(plan)
    checked(spec.ticker == result['ticker'] and spec.request_sha256 == request_sha256,
            '预算与证券或原请求不符')
    sources = {s.id for s in spec.sources}
    checked(len(sources) == len(spec.sources) and sources == {k for y in spec.years for k in y.evidence}
            and all(len(set(y.evidence)) == len(y.evidence) for y in spec.years),
            '预算证据重复、缺失或未引用')
    for source in spec.sources:
        source_path(source)
    assumptions = result['inputs']['valuation_assumptions']
    original = assumptions['annual_net_reinvestment']
    checked(original is not None and len(spec.years) <= len(original), '需要显式预算，且不得超过预测期')
    t = date.fromisoformat(result['inputs']['prepared_ttm']['period_end'])
    policy = assumptions['research_tax']
    opening = spec.opening_wc
    rows = []
    for i, year in enumerate(spec.years):
        checked(year.end == t.replace(year=t.year+i+1).isoformat(), '需从基期起连续填写每个预测年末')
        row = review['forecast'][i]
        checked(row['year'] == i+1 and original[i] == row['reinvestment_million_cny'], '原预算与实际复核不符')
        research = None
        if policy is not None:
            research = policy['expenses'][i] - result['dcf']['research_amortization_projections'][i]
            checked(math.isclose(research, row['research_net_investment_million_cny'], abs_tol=1e-8),
                    '研发支出与摊销未衔接')
        wc = None if None in (opening, year.closing_wc) else year.closing_wc - opening
        parts = dict(expansion=year.expansion, renewal=year.renewal,
                     depreciation_credit=None if year.depreciation is None else -year.depreciation,
                     change_wc=wc, net_research=research, other_net=year.other_net)
        missing = [k for k, v in parts.items() if v is None]
        checked(all(v is None or math.isfinite(v) for v in parts.values()), '预算分量溢出')
        try:
            total = None if missing else math.fsum(parts.values())
        except OverflowError as exc:
            raise ValueError('预算合计溢出') from exc
        checked(total is None or math.isfinite(total-original[i]), '预算差额溢出')
        rows.append(dict(end=year.end, original=original[i], parts=parts, missing=missing,
                         total=total, change=None if missing else total-original[i]))
        opening = year.closing_wc
    complete = len(rows) == len(original) and all(not row['missing'] for row in rows)
    return dict(ticker=spec.ticker, unit=spec.unit, request_sha256=request_sha256,
                plan_digest=digest_value(plan), years=rows,
                annual_net_reinvestment=[row['total'] for row in rows] if complete else None,
                boundary='仅汇总给定研究条件。来源摘要不验证经济归因，缺项不补零，未重估或采纳。')
