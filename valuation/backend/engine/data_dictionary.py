"""
Central Data Dictionary — all variable schemas for the valuation engine.

Every module imports from here. No module may introduce variables outside these models.
All rates/ratios are decimal (0.05 = 5%). All monetary values in reporting currency.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal
import json
import math
from pydantic import BaseModel, ConfigDict, Field, model_validator

# Engineering work budget, not a prescribed economic forecast horizon.
MAX_CALCULATION_YEARS = 100


class InvalidValuationInput(ValueError):
    """Selected inputs cannot support a finite, internally consistent calculation."""


# ---------------------------------------------------------------------------
# A. Macro & Risk Variables (from Damodaran country-level datasets)
# ---------------------------------------------------------------------------

class MacroInputs(BaseModel):
    risk_free_rate: float = Field(description="10/20/30-year treasury yield")
    equity_risk_premium: float = Field(description="ERP base excluding the separately supplied country risk premium")
    country_risk_premium: float = Field(default=0.0, description="Country Risk Premium (CRP)")
    tax_rate_marginal: float = Field(description="Marginal/statutory corporate tax rate")
    tax_rate_effective: float | None = Field(default=None, description="Effective tax rate")
    default_spread: float | None = Field(default=None, description="Corporate debt default spread")


# ---------------------------------------------------------------------------
# B. Raw Financial Inputs (from Capital IQ, per fiscal year)
# ---------------------------------------------------------------------------

class RawFinancials(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    fiscal_year: int = Field(description="Fiscal year label")
    revenues: float = Field(description="Total revenue")
    ebit: float = Field(description="Operating income (EBIT)")
    ebitda: float | None = Field(default=None, description="EBITDA")
    net_income: float | None = Field(default=None, description="Net income")
    interest_expense: float | None = Field(default=None, description="Interest expense")
    capex: float | None = Field(default=None, description="Capital expenditures")
    d_a: float | None = Field(default=None, description="Depreciation & amortization")
    noncash_wc: float | None = Field(default=None, description="Non-cash working capital")
    change_in_noncash_wc: float | None = Field(default=None, description="Change in non-cash WC")
    net_debt_issued: float | None = Field(default=None, description="Net debt issuance")
    cash_and_marketable_securities: float | None = Field(default=None, description="Cash + marketable securities")
    bv_equity: float | None = Field(default=None, description="Book value of equity")
    consolidated_book_equity: float | None = Field(default=None, description="Consolidated book equity including book noncontrolling interests; independent of minority market claim")
    bv_debt: float | None = Field(default=None, description="Book value of debt")
    mv_equity: float | None = Field(default=None, description="Market cap — reporting currency (for WACC math)")
    mv_equity_listing: float | None = Field(default=None, description="Market cap as-traded — listing currency (for display)")
    mv_debt: float | None = Field(default=None, description="Market value of debt (reporting currency)")
    shares_outstanding: float | None = Field(default=None, description="Primary shares outstanding")
    stock_price: float | None = Field(default=None, description="Current stock price — listing currency")
    stock_price_reporting: float | None = Field(default=None, description="Current stock price — reporting currency (for cross-ccy comparison)")
    cross_holdings: float | None = Field(default=None, description="Investments in affiliates / cross holdings")
    minority_interests: float | None = Field(default=None, description="Minority interests")
    r_and_d_expense: float | None = Field(default=None, description="R&D expense")
    earnings_before_tax: float | None = Field(default=None, description="Earnings before tax")
    total_tax_expense: float | None = Field(default=None, description="Income tax expense")


class QuarterlyFinancials(RawFinancials):
    """保留季度位置中的空值；只有TTM实际读取的季度必须具有收入/EBIT。"""
    revenues: float | None = None
    ebit: float | None = None


# ---------------------------------------------------------------------------
# C. Adjustment Inputs (R&D and Operating Leases)
# ---------------------------------------------------------------------------

class AdjustmentInputs(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    amortization_period_n: int = Field(default=5, ge=1, le=MAX_CALCULATION_YEARS, description="R&D amortization period in years")
    r_and_d_expense_current: float = Field(default=0.0, description="Current year R&D expense")
    r_and_d_expense_past: list[float] = Field(default_factory=list, max_length=MAX_CALCULATION_YEARS, description="Past R&D expenses [t=1..n], most recent first")
    operating_lease_expense_current: float = Field(default=0.0, description="Current operating lease expense")
    operating_lease_commitments: list[float] = Field(default_factory=list, max_length=6, description="Future lease commitments: years 1–5 and beyond")
    has_r_and_d: bool = Field(default=False, description="Whether to capitalize R&D")
    has_operating_leases: bool = Field(default=False, description="Whether to capitalize leases")

    @model_validator(mode='after')
    def selected_research_cohort(self):
        if self.has_r_and_d and (self.amortization_period_n < 1
                or len(self.r_and_d_expense_past) < self.amortization_period_n
                or any(not math.isfinite(v) for v in
                    [self.r_and_d_expense_current, *self.r_and_d_expense_past])):
            raise ValueError('R&D capitalization requires the complete selected research cohort; unknown history is not zero')
        if self.has_operating_leases and (self.operating_lease_expense_current < 0
                or any(v < 0 or not math.isfinite(v) for v in self.operating_lease_commitments)):
            raise ValueError('lease payments must be finite and nonnegative')
        return self


# ---------------------------------------------------------------------------
# D. Adjusted Financials (Module 1 output)
# ---------------------------------------------------------------------------

class AdjustedFinancials(BaseModel):
    lease_discount_rate: float | None = None
    unamortized_r_and_d: float = Field(default=0.0)
    amortization_r_and_d: float = Field(default=0.0)
    value_of_research_asset: float = Field(default=0.0)
    pv_of_operating_leases: float = Field(default=0.0)
    depreciation_on_lease_asset: float = Field(default=0.0, description="Straight-line: PV / total_lease_years")
    lease_adjustment_to_ebit: float = Field(default=0.0, description="= lease_expense - depreciation_on_lease")
    lease_years_total: int = Field(default=0, description="5 + n_additional_years")
    lease_n_additional_years: int = Field(default=0, description="Years embedded in beyond-year-5 figure")
    adjusted_ebit: float
    adjusted_net_income: float | None = Field(default=None)
    adjusted_bv_equity: float | None = Field(default=None)
    adjusted_mv_debt: float | None = Field(default=None)


# ---------------------------------------------------------------------------
# E. Industry Data (from Damodaran industry-level datasets)
# ---------------------------------------------------------------------------

class IndustryData(BaseModel):
    industry_name: str = Field(description="Damodaran industry classification")
    region: str = Field(default="US", description="US, Global, or China")
    beta_u: float = Field(description="Unlevered beta (industry average)")
    beta_u_corrected_for_cash: float | None = Field(default=None, description="Unlevered beta corrected for cash")
    industry_d_e_ratio: float | None = Field(default=None, description="Industry average D/E ratio")
    industry_effective_tax_rate: float | None = Field(default=None, description="Industry average effective tax rate")
    cost_of_equity: float | None = Field(default=None, description="Industry average cost of equity")
    cost_of_debt_pretax: float | None = Field(default=None, description="Industry average pre-tax cost of debt")
    wacc: float | None = Field(default=None, description="Industry average WACC")
    pretax_operating_margin: float | None = Field(default=None, description="Industry pre-tax operating margin")
    after_tax_operating_margin: float | None = Field(default=None, description="Industry after-tax operating margin")
    pretax_lease_research_adjusted_operating_margin: float | None = None
    aftertax_lease_research_adjusted_operating_margin: float | None = None
    sales_to_capital: float | None = Field(default=None, description="Sales / Invested Capital ratio")
    revenue_growth: float | None = Field(default=None, description="Industry average revenue growth")
    expected_ebit_growth: float | None = Field(default=None, description="Industry fundamental expected EBIT growth; not revenue growth or company forecast")
    std_dev_stock: float | None = Field(default=None, description="Industry average std deviation in stock prices")
    roic: float | None = Field(default=None, description="Industry average ROIC (from EVA dataset)")
    ev_ebitda: float | None = Field(default=None)
    ev_sales: float | None = Field(default=None)
    pe_ratio: float | None = Field(default=None)
    pbv_ratio: float | None = Field(default=None)


# ---------------------------------------------------------------------------
# F. Cost of Capital (Module 2 output)
# ---------------------------------------------------------------------------

class CostOfCapital(BaseModel):
    # Approach + branch labels (human-readable description of which paths were taken)
    approach_used: str = Field(default="detailed")
    beta_branch_used: str = Field(default="single_business_us")
    erp_branch_used: str = Field(default="country_of_incorporation")
    kd_branch_used: str = Field(default="industry_fallback")

    capital_structure_basis: str = "market_values"
    mature_market_erp: float | None = None
    country_risk_contribution: float | None = None

    # Beta
    beta_u: float = Field(default=0.0, description="Unlevered beta")
    beta_l: float = Field(description="Levered beta")

    # MV debt decomposition
    mv_straight_debt: float | None = Field(default=0.0)
    mv_convertible_straight_part: float | None = Field(default=0.0)
    equity_in_convertible: float | None = Field(default=0.0)
    mv_leases: float | None = Field(default=0.0)
    mv_debt_total: float | None = Field(default=0.0, description="Sum: straight + convertible-straight-part + leases")
    book_debt: float | None = Field(default=0.0)
    d_e_ratio: float = Field(description="Company D/E ratio; target ratio when capital_structure_basis=target_weights")

    # Equity + preferred market values
    mv_equity: float | None = Field(default=0.0)
    mv_preferred: float | None = Field(default=0.0)
    total_capital: float | None = Field(default=0.0, description="MV_E + MV_D + MV_P")

    # Component costs
    cost_of_equity: float
    cost_of_debt_pretax: float
    cost_of_debt_aftertax: float
    cost_of_preferred: float = Field(default=0.0)

    # Weights
    weight_equity: float
    weight_debt: float
    weight_preferred: float = Field(default=0.0)

    # Derived intermediates
    risk_free_rate: float = Field(default=0.0)
    equity_risk_premium: float = Field(default=0.0, description="Total ERP (base + country/region adjustment)")
    interest_coverage_ratio: float | None = Field(default=None, description="Populated when synthetic rating was used")
    synthetic_rating: str | None = Field(default=None, description="Populated when synthetic rating was used")

    # Final
    wacc: float

    # User-facing warnings about unsupported branch selections or data gaps
    warnings: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# G. Cash Flow Metrics (Module 3 output)
# ---------------------------------------------------------------------------

class CashFlowMetrics(BaseModel):
    adjusted_capex: float | None = None
    adjusted_d_a: float | None = None
    reinvestment_firm: float | None = None
    reinvestment_equity: float | None = Field(default=None)
    fcff: float | None = None
    fcfe: float | None = Field(default=None)
    adjusted_invested_capital: float | None = Field(default=None)
    roic: float | None = Field(default=None)
    roe: float | None = Field(default=None)
    rir_firm: float | None = Field(default=None)
    rir_equity: float | None = Field(default=None)
    expected_growth_ebit: float | None = Field(default=None)
    expected_growth_ni: float | None = Field(default=None)

    # --- Historical-series diagnostics for three-story joint examination ---
    # Most-recent-first; e.g. historical_roic_by_year[0] = FY-0 ROIC.
    # Each list is up to 5 entries; None where data insufficient.
    historical_roic_by_year: list[float | None] = Field(default_factory=list)
    historical_s_c_by_year: list[float | None] = Field(default_factory=list)
    historical_margin_by_year: list[float | None] = Field(default_factory=list)
    historical_revenue_growth_by_year: list[float | None] = Field(default_factory=list)
    historical_roic_avg_3yr: float | None = Field(default=None)
    historical_roic_avg_5yr: float | None = Field(default=None)
    historical_s_c_avg_3yr: float | None = Field(default=None)
    historical_s_c_avg_5yr: float | None = Field(default=None)
    historical_margin_avg_3yr: float | None = Field(default=None)
    historical_margin_avg_5yr: float | None = Field(default=None)
    historical_revenue_growth_avg_3yr: float | None = Field(default=None)
    historical_revenue_growth_avg_5yr: float | None = Field(default=None)
    # --- Extended 10-year window ---
    historical_roic_avg_10yr: float | None = Field(default=None)
    historical_s_c_avg_10yr: float | None = Field(default=None)
    historical_margin_avg_10yr: float | None = Field(default=None)
    historical_revenue_growth_avg_10yr: float | None = Field(default=None)
    # --- CAGR (geometric) for revenue growth ---
    # Financially correct multi-period growth measure: (Rev[0]/Rev[n])^(1/n) - 1.
    # Different from avg of annual growth rates (arithmetic) which is volatility-
    # sensitive.
    historical_revenue_cagr_3yr: float | None = Field(default=None)
    historical_revenue_cagr_5yr: float | None = Field(default=None)
    historical_revenue_cagr_10yr: float | None = Field(default=None)
    # --- NOPAT-weighted ROIC (Σ NOPAT / Σ prior-year IC) ---
    # More robust than arithmetic mean when IC varies substantially year-to-year.
    historical_roic_weighted_3yr: float | None = Field(default=None)
    historical_roic_weighted_5yr: float | None = Field(default=None)
    historical_roic_weighted_10yr: float | None = Field(default=None)


class TaxHistory(BaseModel):
    """Five-year historical effective tax rate series (most-recent-first)."""
    yearly: list[float | None] = Field(default_factory=list)
    avg_3yr: float | None = Field(default=None)
    avg_5yr: float | None = Field(default=None)


# ---------------------------------------------------------------------------
# H. Valuation Assumptions (user-adjustable DCF inputs)
# ---------------------------------------------------------------------------

class BusinessSegment(BaseModel):
    """One business segment for multi-business beta calculation."""
    name: str = Field(description="Segment label")
    industry_us: str | None = Field(default=None, description="Matches a Damodaran US industry name")
    industry_global: str | None = Field(default=None, description="Matches a Damodaran Global industry name")
    revenue: float | None = Field(default=None, allow_inf_nan=False, description="Segment revenue; missing is not a zero weight")


class SegmentMember(BaseModel):
    """One country or region inside a composite segment decomposition."""
    to: str = Field(description="Damodaran country or region name")
    kind: str = Field(default="country", description="'country' | 'region'")
    weight: float = Field(default=0.0, description="Weight within the composite (0..1)")
    erp: float | None = Field(default=None, description="Resolved ERP for this member")


class SegmentResolution(BaseModel):
    """How a raw CIQ segment name was mapped to Damodaran's risk dataset."""
    raw_name: str
    mapped_to: str | None = Field(default=None, description="Canonical country/region, or None if unresolved")
    mapped_kind: str = Field(default="unresolved", description="'country' | 'region' | 'composite' | 'unresolved'")
    erp: float | None = Field(default=None, description="Blended ERP for this segment")
    members: list[SegmentMember] = Field(default_factory=list, max_length=100, description="Non-empty for composites")
    confidence: float = Field(default=0.0, description="0..1 — 1.0 = exact, 0.3 = weak default")
    source: str = Field(default="auto", description="'exact_country' | 'alias' | 'composite' | 'weak_default' | 'unresolved' | 'user'")
    note: str | None = Field(default=None)


class GeographicSegment(BaseModel):
    """One country/region revenue share for multi-country ERP calculation."""
    name: str = Field(description="Country or region label")
    revenue: float | None = Field(default=None, allow_inf_nan=False, description="Revenue earned in this location; missing is not zero")
    pct: float | None = Field(default=None, allow_inf_nan=False, description="Percentage of total segment revenue")
    resolution: SegmentResolution | None = Field(default=None, description="Auto-resolved mapping to Damodaran")


class ConvertibleCashFlow(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    time_years: float = Field(gt=0, le=1000)
    amount: float = Field(ge=0)


class ConvertibleDebt(BaseModel):
    """同报表币种/单位的转债：账面扣减、合同现金流与含权全价分开。"""
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    book_value: float | None = Field(default=None, ge=0, description='Known carrying amount included in total book debt; explicit zero allowed')
    interest_expense: float | None = Field(default=None, ge=0, description='Accounting interest included in total interest expense; not cash coupon')
    face_value: float = Field(default=0, ge=0)
    annual_coupon: float | None = Field(default=None, ge=0)
    maturity_years: float = Field(default=0, ge=0, le=1000)
    coupon_frequency: int = Field(default=1, ge=1, le=12)
    cashflows: list[ConvertibleCashFlow] = Field(default_factory=list, max_length=10000)
    discount_rate: float | None = Field(default=None, gt=-1)
    market_value: float = Field(default=0, ge=0, description='Total dirty market value, including conversion rights')
    conversion_shares: float = Field(default=0, ge=0, description='Potential new shares; diagnostic only, same unit as current shares')

    @model_validator(mode='after')
    def schedule(self):
        times = [r.time_years for r in self.cashflows]
        if times != sorted(set(times)):
            raise ValueError('convertible cashflows require unique increasing times')
        if self.cashflows and self.annual_coupon is not None:
            raise ValueError('provide exact convertible cashflows or regular annual coupon, never both')
        return self


class PreferredStock(BaseModel):
    """Preferred stock inputs for WACC preferred component."""
    model_config = ConfigDict(allow_inf_nan=False)
    shares: float = Field(default=0.0, ge=0)
    price_per_share: float = Field(default=0.0, ge=0)
    dividend_per_share: float = Field(default=0.0, ge=0)


class ReferenceCapitalInputs(BaseModel):
    """经 AlphaLake 校验的参考输入；目标权重或市场权益／估计债务分支。"""
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    risk_free_rate: float
    beta_u: float
    mature_market_erp: float = Field(ge=0, le=1)
    country_risk_contribution: float = Field(ge=0)
    debt_weight: float = Field(ge=0, lt=1)
    tax_shield_rate: float = Field(ge=0, le=1)
    debt_cost_pretax: float = Field(ge=0, lt=1)
    debt_cost_basis: Literal["explicit_policy", "synthetic_reference", "analyst_credit_reference"] = "explicit_policy"
    capital_structure_basis: Literal["target_weights","industry_reference_weights","market_equity_estimated_debt"] = "target_weights"
    market_equity: float | None = Field(default=None,gt=0)
    estimated_debt: float | None = Field(default=None,ge=0)

    @model_validator(mode='after')
    def capital_amounts(self):
        if self.capital_structure_basis in ('target_weights','industry_reference_weights'):
            if self.market_equity is not None or self.estimated_debt is not None:
                raise ValueError('target weights cannot claim market amounts')
        elif self.market_equity is None or self.estimated_debt is None or abs(self.debt_weight-self.estimated_debt/(self.market_equity+self.estimated_debt))>1e-12:
            raise ValueError('market amounts/weights mismatch')
        return self


class MethodologyChoices(BaseModel):
    """Full Ginzu methodology-choice selectors — matches `Cost of capital worksheet`
    exactly. Every branch Ginzu offers exists as an option; not every branch is
    implemented yet. Supported branches compute normally; unsupported branches
    raise a clear runtime warning rather than silently falling through."""

    # --- Cost of Capital top-level approach (Ginzu cell B11) ---
    cost_of_capital_approach: str = Field(
        default="detailed",
        description=(
            "'direct' = analyst types WACC (supported); "
            "'detailed' = build from CAPM (supported, default); "
            "'reference_snapshot' = explicit reference inputs and target capital weights; "
            "'industry_average' = Damodaran industry WACC + RF adjustment (implemented; requires industry WACC and model RF benchmark); "
            "'decile' = regional risk-quartile lookup (implemented using frozen model references)."
        ),
    )
    model_config = ConfigDict(allow_inf_nan=False)
    wacc_direct_input: float | None = Field(default=None, gt=-1, description="Direct WACC when approach='direct'")
    reference_capital_inputs: ReferenceCapitalInputs | None = None

    # --- Unlevered beta (Ginzu cell B21) ---
    beta_approach: str = Field(
        default="single_business_us",
        description=(
            "'single_business_us' = Damodaran US industry β_u (supported, default); "
            "'single_business_global' = Damodaran Global industry β_u (supported via region); "
            "'multi_business_us' = EV-weighted across all supplied business segments, US industries (complete coverage required); "
            "'multi_business_global' = EV-weighted, Global industries (complete coverage required); "
            "'direct_levered' = analyst provides β_L directly, skipping unlever/relever (supported); "
            "'direct_unlevered' = analyst provides β_U directly, relever still runs (supported)."
        ),
    )
    beta_direct_input: float | None = Field(default=None)

    # --- Equity risk premium (Ginzu cell B25) ---
    erp_approach: str = Field(
        default="country_of_incorporation",
        description=(
            "'country_of_incorporation' = Damodaran country ERP (supported, default); "
            "'operating_countries' = revenue-weighted blend across all supplied countries (complete coverage required); "
            "'operating_regions' = revenue-weighted blend across all supplied regions (complete coverage required); "
            "'direct' = analyst types ERP directly (supported)."
        ),
    )
    erp_direct_input: float | None = Field(default=None)

    # --- Pre-tax cost of debt (Ginzu cell B33) ---
    kd_approach: str = Field(
        default="industry_fallback",
        description=(
            "'direct' = analyst types Kd_pretax directly (supported); "
            "'industry_fallback' = Damodaran industry avg Kd (supported, default); "
            "'synthetic_rating' = derive from interest coverage → rating → spread (implemented using frozen coverage/spread references); "
            "'actual_rating' = rating → spread lookup (implemented using frozen rating/spread references)."
        ),
    )
    kd_direct_input: float | None = Field(default=None, gt=-1)
    synthetic_rating_firm_type: str = Field(
        default="large",
        description="'large' | 'small' | 'financial' (used when kd_approach='synthetic_rating')",
    )
    actual_rating: str | None = Field(
        default=None,
        description="e.g. 'Aaa/AAA', 'A2/A', 'Ba2/BB' (used when kd_approach='actual_rating')",
    )

    # --- Decile approach (Approach 3) ---
    decile_region: str = Field(
        default="US",
        description="'Emerging' | 'Europe' | 'Global' | 'Japan' | 'US'",
    )
    decile_risk_group: str = Field(
        default="Median",
        description="'First Decile' | 'First Quartile' | 'Median' | 'Third Quartile' | 'Ninth Decile'",
    )

    # --- MV debt via bond pricing ---
    debt_maturity_years: float = Field(
        default=5.0,
        description="Weighted-average debt maturity used to bond-price MV of debt",
    )
    use_bond_pricing_for_debt: bool = Field(
        default=False,
        description="When True, price debt at market via bond formula. Default False = use book as MV.",
    )

    # --- WACC level shift (for sensitivity analysis) ---
    wacc_level_shift_bps: float = Field(
        default=0.0,
        description=(
            "Additive level shift applied to the computed WACC, in basis points. "
            "Used by the sensitivity tornado to flex the total cost of capital by "
            "a single knob without reaching into the underlying inputs. "
            "E.g. 50 = +0.50% applied to WACC."
        ),
    )

    # --- Segments for multi-business and multi-country variants ---
    business_segments: list[BusinessSegment] = Field(default_factory=list, max_length=100)
    geographic_segments: list[GeographicSegment] = Field(default_factory=list, max_length=100)

    # --- Convertible debt ---
    convertible_debt: ConvertibleDebt = Field(default_factory=ConvertibleDebt)
    has_convertible: bool = Field(default=False)

    # --- Preferred stock ---
    preferred_stock: PreferredStock = Field(default_factory=PreferredStock)
    has_preferred: bool = Field(default=False)

    # Warnings emitted by the backend when the analyst selects a not-implemented
    # branch — populated at run time, read by the frontend for UI feedback.
    unsupported_branch_warnings: list[str] = Field(default_factory=list)


class ForecastYear(BaseModel):
    """显式逐年分析假设；最后一年利润率、税率延续至终值。"""
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    growth: float = Field(gt=-1, le=1)
    margin: float = Field(ge=-1, le=1)
    tax: float = Field(ge=0, le=1)


class ResearchTaxForecast(BaseModel):
    """显式研发费用/税务扣除，金额沿用报表单位；抵亏假设无到期或上限。"""
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    policy_id: str = Field(min_length=1)
    expenses: list[float] = Field(max_length=MAX_CALCULATION_YEARS)
    deductions: list[float] = Field(max_length=MAX_CALCULATION_YEARS)
    terminal_expense: float = Field(ge=0)
    terminal_deduction: float = Field(ge=0)
    tax_rate_basis: Literal['taxable_profit_rate', 'reported_effective_rate_proxy']

    @model_validator(mode='after')
    def amounts(self):
        if any(v < 0 for v in self.expenses + self.deductions):
            raise ValueError('research expenses and deductions must be nonnegative')
        if self.tax_rate_basis == 'reported_effective_rate_proxy' and (
                any(d != r for r, d in zip(self.expenses, self.deductions))
                or self.terminal_deduction != self.terminal_expense):
            raise ValueError('effective tax proxy cannot also claim separate research tax incentives')
        return self


class DebtTaxShieldYear(BaseModel):
    """显式正常化WACC及其债务抵税分量；不据此推算Beta或融资结构。"""
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    normal_wacc: float = Field(ge=0)
    debt_weight: float = Field(ge=0, le=1)
    cost_of_debt_pretax: float = Field(ge=0)
    tax_shield_rate: float = Field(ge=0, le=1)


class DebtTaxShieldForecast(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    policy_id: str = Field(min_length=1)
    years: list[DebtTaxShieldYear] = Field(max_length=MAX_CALCULATION_YEARS)
    terminal: DebtTaxShieldYear


class ValuationAssumptions(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    annual_forecast: list[ForecastYear] | None = Field(default=None, max_length=MAX_CALCULATION_YEARS)
    research_tax: ResearchTaxForecast | None = None
    debt_tax_shield: DebtTaxShieldForecast | None = None
    annual_sales_to_capital: list[float] | None = Field(default=None, max_length=MAX_CALCULATION_YEARS, description="Explicit positive sales/capital per forecast investment year; overrides two-stage ratios")
    annual_net_reinvestment: list[float] | None = Field(default=None, max_length=MAX_CALCULATION_YEARS, description="Explicit total net reinvestment per actual forecast investment year, in millions of reporting currency; includes capitalized research net investment, not an additional deduction")

    @model_validator(mode='after')
    def forecast_length(self):
        if self.debt_tax_shield is not None and (self.projection_years < 1
                or len(self.debt_tax_shield.years) != self.projection_years):
            raise ValueError('debt tax shield forecast must cover every projection year')
        if self.research_tax is not None and (self.projection_years < 1
                or len(self.research_tax.expenses) != self.projection_years
                or len(self.research_tax.deductions) != self.projection_years):
            raise ValueError('research tax forecast must cover every projection year')
        if self.annual_forecast is not None and (self.projection_years < 1 or len(self.annual_forecast) != self.projection_years):
            raise ValueError('explicit forecast must cover every projection year')
        if self.annual_sales_to_capital is not None and (self.projection_years < 1
                or len(self.annual_sales_to_capital) != self.projection_years
                or any(not math.isfinite(v) or v <= 0 for v in self.annual_sales_to_capital)):
            raise ValueError('annual sales-to-capital must cover every year with finite positive values')
        if self.annual_net_reinvestment is not None:
            if self.annual_sales_to_capital is not None:
                raise ValueError('annual net reinvestment and annual sales-to-capital are mutually exclusive')
            if len(self.annual_net_reinvestment) != self.projection_years:
                raise ValueError('annual net reinvestment must cover every projection year')
        return self

    projection_years: int = Field(default=10, ge=1, le=MAX_CALCULATION_YEARS, description="Total projection years; engineering budget ≤100, not a valuation prescription")
    high_growth_years: int = Field(default=5, ge=1, description="High-growth period length")
    stable_growth_rate: float | None = Field(default=None, description="Terminal growth (defaults to risk_free_rate)")
    revenue_growth_next_year: float | None = Field(default=None, ge=-1)
    operating_margin_next_year: float | None = Field(default=None, description="User hypothesis for next year operating margin")
    revenue_growth_years_2_5: float | None = Field(default=None, ge=-1)
    target_operating_margin: float | None = Field(default=None)
    margin_convergence_year: int = Field(default=5, ge=1)
    sales_to_capital_high: float | None = Field(default=None, description="Sales/Capital for high-growth years")
    sales_to_capital_stable: float | None = Field(default=None, description="Sales/Capital for stable years")
    cost_of_capital_stable_override: float | None = Field(default=None)
    roic_stable_override: float | None = Field(default=None)
    failure_probability: float = Field(default=0.0, ge=0, le=1)
    distress_proceeds_pct: float = Field(default=0.5, ge=0)
    failure_tie_to: Literal['B', 'V'] = Field(default="V", description="B=book value, V=fair value")
    override_reinvestment_lag: bool = Field(default=False)
    reinvestment_lag_years: int = Field(default=1)
    override_tax_convergence: bool = Field(default=False)
    override_nol: bool = Field(default=False)
    nol_amount: float = Field(default=0.0, ge=0, allow_inf_nan=False)
    override_riskfree: bool = Field(default=False)
    riskfree_after_yr10: float | None = Field(default=None)
    override_growth_perpetuity: bool = Field(default=False)
    growth_perpetuity_rate: float | None = Field(default=None)
    override_trapped_cash: bool = Field(default=False)
    trapped_cash_amount: float = Field(default=0.0)
    trapped_cash_tax_rate: float = Field(default=0.0)
    # Manual override for years 1..high_growth_years effective tax rate.
    # When set, _tax_path uses this instead of macro.tax_rate_effective.
    # Years 6-10 still converge to marginal as before.
    effective_tax_rate_override_years_1_5: float | None = Field(default=None)


# ---------------------------------------------------------------------------
# I. DCF Result (Module 4 output)
# ---------------------------------------------------------------------------

class ForecastParameter(BaseModel):
    """Resolved input, not an independently verified economic forecast."""
    value: float | None
    source: str
    basis: str
    editable: bool = True


class DCFResult(BaseModel):
    value_as_going_concern: float | None = None
    distress_value: float | None = None
    equity_bridge_components: dict[str, float | None] = Field(default_factory=dict)
    forecast_parameters: dict[str, ForecastParameter] = Field(default_factory=dict)
    terminal_growth: float | None = None
    terminal_revenue: float | None = None
    terminal_ebit: float | None = None
    terminal_margin: float | None = None
    tax_rate_projections: list[float] = Field(default_factory=list)
    terminal_tax_rate: float | None = None
    revenue_projections: list[float] = Field(default_factory=list)
    ebit_projections: list[float] = Field(default_factory=list)
    nopat_projections: list[float] = Field(default_factory=list)
    tax_base_projections: list[float] = Field(default_factory=list)
    cash_tax_projections: list[float] = Field(default_factory=list)
    nol_projections: list[float] = Field(default_factory=list)
    research_amortization_projections: list[float] = Field(default_factory=list)
    operating_tax_basis: str = 'economic_ebit_tax_proxy'
    fcff_projections: list[float] = Field(default_factory=list)
    reinvestment_projections: list[float] = Field(default_factory=list)
    discount_factors: list[float] = Field(default_factory=list)
    debt_tax_shield_availability: list[float] = Field(default_factory=list)
    wacc_tax_shield_adjustments: list[float] = Field(default_factory=list)
    debt_tax_shield_spreads: list[float] = Field(default_factory=list)
    terminal_debt_tax_shield_spread: float = 0.0
    tax_shield_basis: str = "not_evaluated"
    terminal_wacc: float | None = None
    terminal_roic: float | None = None
    terminal_tax_shield_adjustment: float = 0.0
    unused_nol_at_terminal: float = 0.0
    terminal_tax_base: float = 0.0
    terminal_cash_tax: float = 0.0
    terminal_nopat: float = 0.0
    terminal_reinvestment: float = 0.0
    terminal_fcff: float = 0.0
    terminal_tax_transition_value: float = 0.0
    terminal_first_year_tax_base: float = 0.0
    terminal_first_year_cash_tax: float = 0.0
    terminal_nol_treatment: str = 'not_separately_valued'
    pv_fcff: list[float] = Field(default_factory=list)
    terminal_value_firm: float | None = Field(default=None)
    pv_terminal_value: float | None = Field(default=None)
    pv_cash_flows_sum: float | None = Field(default=None)
    value_of_operating_assets: float | None = Field(default=None)
    value_of_equity: float | None = Field(default=None)
    value_per_share_pre_options: float | None = Field(default=None)
    # Implied ROIC path (per-year closed-loop output of the three-story
    # examination). Years 1..10; terminal is reported separately.
    implied_roic_projections: list[float | None] = Field(default_factory=list)
    implied_roic_terminal: float | None = Field(default=None)


# ---------------------------------------------------------------------------
# J. Multiples Result (Module 5 output)
# ---------------------------------------------------------------------------

class MultiplesResult(BaseModel):
    pe_ratio_intrinsic: float | None = Field(default=None)
    pbv_ratio_intrinsic: float | None = Field(default=None)
    ev_ebitda_intrinsic: float | None = Field(default=None)
    ev_sales_intrinsic: float | None = Field(default=None)
    pe_ratio_market: float | None = Field(default=None)


# ---------------------------------------------------------------------------
# K. Option Inputs (employee stock options)
# ---------------------------------------------------------------------------

class OptionInputs(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    number_of_options: float = Field(default=0, ge=0, description="Outstanding options/warrants")
    average_strike_price: float = Field(default=0.0, ge=0)
    average_maturity: float = Field(default=0.0, ge=0, description="Average remaining life in years")
    stock_price_std_dev: float = Field(default=0.0, ge=0, description="Annualized std deviation of stock")
    dividend_yield: float = Field(default=0.0)
    has_options: bool = Field(default=False)


# ---------------------------------------------------------------------------
# L. Final Valuation (Module 6 / final output)
# ---------------------------------------------------------------------------

class FinalValuation(BaseModel):
    option_pricing: dict[str, float | int] = Field(default_factory=dict)
    call_value_per_option: float = Field(default=0.0)
    value_of_all_options: float = Field(default=0.0)
    value_per_share: float | None = None


# ---------------------------------------------------------------------------
# Composite: full input bundle from Module 0
# ---------------------------------------------------------------------------

class CompanyMetrics(BaseModel):
    """7 company metrics for comparison against industry averages."""
    revenue_growth: float | None = Field(default=None, description="Aligned annual or TTM year-over-year revenue growth; not forecast growth")
    revenue_growth_basis: str | None = Field(default=None, description="Comparison windows, formula and missing-data reason")
    pretax_operating_margin: float | None = Field(default=None, description="EBIT / Revenues")
    sales_to_capital: float | None = Field(default=None, description="Revenues / Invested Capital")
    marginal_sales_to_capital: float | None = Field(default=None, description="ΔRevenues / ΔInvested Capital")
    roic: float | None = Field(default=None, description="EBIT(1-t) / Invested Capital")
    std_dev_stock: float | None = Field(default=None, description="Std deviation in stock prices")
    cost_of_capital: float | None = Field(default=None, description="WACC")


class UnresolvedField(BaseModel):
    """A data field that couldn't be auto-resolved during CIQ ingestion.

    The frontend reads this list and presents manual-entry UI (dropdown for
    enum kinds, numeric input for number, etc.). The user resolves each
    field via PATCH and the valuation re-runs.

    This is the graceful-degradation mechanism: when industry lookup misses,
    when CIQ returns #N/A, when an exchange prefix is unknown — instead of
    silently defaulting, we report the gap so the user can fix it."""

    path: str = Field(description="Dot-path to the field, e.g. 'industry_data.industry_name'")
    kind: str = Field(description="'enum' | 'number' | 'percentage' | 'currency' | 'country'")
    reason: str = Field(description="Human-readable explanation of why auto-resolve failed")
    options: list[str] | None = Field(default=None, description="For enum/currency/country kinds")
    current_value: object | None = Field(default=None, description="What we defaulted to (may be None)")
    required: bool = Field(default=True, description="Whether downstream math blocks on this")
    suggestion: object | None = Field(default=None, description="Heuristic guess (e.g., industry median)")


class PreparedTTM(BaseModel):
    financials: RawFinancials
    period_start: date
    period_end: date
    information_as_of: datetime
    currency: str
    money_unit: str = Field(pattern="^million_reporting_currency$")
    shares_unit: str = Field(pattern="^million_shares$")
    provenance: dict[str, str] = Field(min_length=1)

    @model_validator(mode="after")
    def check_period(self):
        if (self.period_end - self.period_start).days not in (364, 365):
            raise ValueError("prepared TTM must span twelve months")
        if self.information_as_of.utcoffset() is None or self.information_as_of.date() < self.period_end:
            raise ValueError("prepared TTM requires timezone-aware information cutoff after period end")
        return self


class EquityBridgeInputs(BaseModel):
    """显式估值政策，金额百万元；不写回报表事实。"""
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    policy_id: str = Field(min_length=1)
    components: dict[str, float]
    operating_ownership: float = Field(ge=0, le=1)
    shares: float = Field(gt=0)

    @model_validator(mode="after")
    def finite_values(self):
        if not self.components or not all(math.isfinite(v) for v in [*self.components.values(),
                self.operating_ownership, self.shares]):
            raise ValueError("equity bridge requires finite explicit components")
        return self


class CompanyValuationInput(BaseModel):
    ticker: str
    company_name: str | None = Field(default=None)
    country: str | None = Field(default=None)
    reporting_currency: str | None = Field(default=None, description="Currency of financial statements (math currency)")
    stock_price_currency: str | None = Field(default=None, description="Currency of listed stock price")
    # FX rate: multiplier that converts a LISTING-currency number to the REPORTING currency.
    # Example — Lenovo: stock_price=11.83 HKD, stock_price_reporting=1.52 USD → fx_rate = 1.52 / 11.83 ≈ 0.128
    # When reporting_currency == stock_price_currency, fx_rate = 1.0.
    fx_rate: float | None = Field(default=None, description="FX: listing ccy → reporting ccy multiplier")
    fx_rate_source: str = Field(default="unknown", description="'CIQ implied' | 'manual' | 'unavailable' | 'unknown'")
    fx_rate_date: str | None = Field(default=None, description="Date of the FX rate (usually the LTM balance-sheet date)")
    prepared_ttm: PreparedTTM | None = None
    equity_bridge: EquityBridgeInputs | None = None
    raw_financials: list[RawFinancials] = Field(default_factory=list, max_length=MAX_CALCULATION_YEARS, description="Multi-year, most recent first")
    historical_research_expenses: dict[int, float] = Field(default_factory=dict, max_length=MAX_CALCULATION_YEARS, description="Annual R&D observations for years absent from complete financial rows; reporting-currency units")
    quarterly_financials: list[RawFinancials | QuarterlyFinancials] = Field(default_factory=list, max_length=100, description="Quarterly positions for LTM; unused positions may contain null fields")
    quarters_since_10k: int = Field(default=0, description="Quarters since last annual filing (1-4)")
    period_date_10k: str | None = Field(default=None, description="Most recent 10-K period end date")
    period_date_10q: str | None = Field(default=None, description="Most recent 10-Q period end date")
    period_dates_annual: dict[str, str | None] = Field(default_factory=dict, description="Per-FY period dates: {'0': date, '1': date, ...}")
    effective_tax_rate_ciq: float | None = Field(default=None, description="Effective tax rate fetched from CIQ")
    adjustment_inputs: AdjustmentInputs = Field(default_factory=AdjustmentInputs)
    macro_inputs: MacroInputs
    industry_data: IndustryData
    industry_data_global: IndustryData | None = Field(default=None, description="Global industry data for comparison")
    company_metrics: CompanyMetrics | None = Field(default=None, description="Company metrics for industry comparison")
    option_inputs: OptionInputs = Field(default_factory=OptionInputs)
    valuation_assumptions: ValuationAssumptions = Field(default_factory=ValuationAssumptions)
    methodology_choices: MethodologyChoices = Field(default_factory=MethodologyChoices)
    # Historical effective tax rate (last 5 fiscal years) + averages.
    # Used by the Tax Override Panel on Stories to Numbers as reference data.
    tax_history: TaxHistory | None = Field(default=None)

    @model_validator(mode="after")
    def check_research_history(self):
        years = {r.fiscal_year for r in self.raw_financials}
        if any(year in years or not math.isfinite(value) or value < 0
               for year, value in self.historical_research_expenses.items()):
            raise ValueError("supplementary research years must be disjoint, finite and nonnegative")
        if self.valuation_assumptions.research_tax is not None:
            adj = self.adjustment_inputs
            if (not adj.has_r_and_d or adj.amortization_period_n < 1
                    or len(adj.r_and_d_expense_past) < adj.amortization_period_n
                    or any(not math.isfinite(v) or v < 0 for v in
                        [adj.r_and_d_expense_current, *adj.r_and_d_expense_past[:adj.amortization_period_n]])):
                raise ValueError('research tax forecast requires the complete selected research cohort')
        return self

    @model_validator(mode="after")
    def check_prepared_ttm(self):
        # Includes unused optional branches: accepted inputs are returned in JSON.
        try:
            json.dumps(self.model_dump(mode='json'), allow_nan=False)
        except ValueError as error:
            raise ValueError('valuation inputs must contain only finite numbers') from error
        if self.methodology_choices.cost_of_capital_approach == 'decile' and self.reporting_currency != 'USD':
            raise ValueError('decile WACC reference is USD only; use explicit same-currency financing inputs')
        if self.equity_bridge is not None:
            if self.prepared_ttm is None or self.option_inputs.has_options:
                raise ValueError("reviewed bridge requires prepared TTM; employee option overlay not supported")
            if self.adjustment_inputs.has_r_and_d or self.adjustment_inputs.has_operating_leases:
                raise ValueError("reviewed bridge forbids repeated RD/lease capitalization")
            if self.methodology_choices.has_preferred:
                preferred = self.methodology_choices.preferred_stock
                if self.equity_bridge.components.get('preferred') != -preferred.shares * preferred.price_per_share:
                    raise ValueError('explicit equity bridge must include the same signed preferred claim exactly once')
        if self.prepared_ttm is not None:
            if self.quarterly_financials or self.quarters_since_10k:
                raise ValueError("prepared TTM cannot also request quarterly rotation")
            if self.reporting_currency != self.prepared_ttm.currency:
                raise ValueError("prepared TTM currency must match reporting currency")
        return self
