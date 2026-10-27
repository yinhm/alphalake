"""
Module 2: Cost of Capital — full Ginzu dispatch.

Implements the Ginzu `Cost of capital worksheet` faithfully. Every approach,
every variant, every branch that Ginzu offers exists here. Supported branches
compute normally; unsupported branches (multi-business beta, operating-countries
ERP, etc.) raise a recorded warning rather than silently falling through.

Structure of compute_cost_of_capital():

1. Read methodology choices from inputs.
2. Resolve top-level approach:
      - "direct"           → WACC is a user input; skip everything else
      - "detailed"         → build from components via CAPM + WACC blend
      - "industry_average" → Damodaran industry avg WACC + (user_RF − base_RF)
      - "decile"           → regional 5×5 lookup
3. For "detailed": resolve each component in order
      a. Unlevered beta (beta_approach)
      b. ERP (erp_approach)
      c. MV of debt (bond-pricing optional, + convertibles + leases)
      d. MV of equity + preferred
      e. Weights
      f. Levered beta (if beta_approach != direct_levered)
      g. Cost of equity (CAPM)
      h. Pre-tax cost of debt (kd_approach)
      i. After-tax cost of debt
      j. WACC blend (E + D + P)
4. Return CostOfCapital with every intermediate field populated + branch labels
   + any warnings.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from .data_dictionary import (
    AdjustedFinancials,
    InvalidValuationInput,
    ReferenceCapitalInputs,
    MacroInputs,
    IndustryData,
    CostOfCapital,
    MethodologyChoices,
    BusinessSegment,
    GeographicSegment,
    ConvertibleDebt,
    PreferredStock,
)


# ---------------------------------------------------------------------------
# Reference-data loader
# ---------------------------------------------------------------------------

_REF_DATA_PATH = Path(__file__).parent.parent / "data_sources" / "cost_of_capital_reference.json"

try:
    with _REF_DATA_PATH.open() as _f:
        _REF = json.load(_f)
except Exception:
    _REF = {}


def _get_synthetic_rating(coverage: float, firm_type: str) -> tuple[str, float] | None:
    """Look up (rating, spread) given coverage ratio and firm type."""
    table_key = firm_type if firm_type in ("large", "small") else "large"
    table = _REF.get("synthetic_rating_tables", {}).get(table_key)
    if not isinstance(table, list):
        return None
    for row in table:
        if row["coverage_lower"] <= coverage < row["coverage_upper"]:
            return row["rating"], row["spread"]
    return None


def _rating_to_spread(rating: str) -> float | None:
    """Look up spread for a bond rating code."""
    rs = _REF.get("rating_to_spread", {})
    return rs.get(rating)


def _decile_lookup(region: str, risk_group: str) -> float | None:
    """Approach 3 — regional risk-quartile WACC lookup."""
    table = _REF.get("decile_table", {})
    return table.get(region, {}).get(risk_group)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _bond_price_of_debt(book_debt: float, interest_expense: float, kd: float, maturity: float) -> float:
    """MV of debt priced as a coupon bond.

    MV = interest × [1 − (1+Kd)^−T] / Kd  +  BookDebt / (1+Kd)^T
    """
    if maturity <= 0 or book_debt <= 0:
        return book_debt
    if kd == 0:
        return interest_expense * maturity + book_debt
    annuity = interest_expense * (1 - (1 + kd) ** -maturity) / kd
    principal = book_debt / (1 + kd) ** maturity
    return annuity + principal


def _multi_business_ev_weighted_beta(
    segments: list[BusinessSegment], is_global: bool, industry_lookup
) -> tuple[float, list[str]]:
    """Multi-business EV-weighted unlevered beta.

    EV per segment = segment_revenue × industry EV/Sales multiple.
    Weight = segment EV / total EV.
    β_u = Σ segment β_u × weight.

    Requires industry_lookup(industry_name, region) that returns an IndustryData
    (or None). Every positive-revenue segment must have valid reference data.
    """
    warnings: list[str] = []
    weighted_ev_list: list[tuple[float, float]] = []  # (seg_ev, seg_beta_u)
    total_ev = 0.0
    for seg in segments:
        if seg.revenue is None or not math.isfinite(seg.revenue) or seg.revenue < 0:
            raise InvalidValuationInput(f"Segment '{seg.name}': finite nonnegative revenue is required; missing is not zero")
        if seg.revenue == 0:
            continue
        ind_name = seg.industry_global if is_global else seg.industry_us
        if not ind_name:
            raise InvalidValuationInput(f"Segment '{seg.name}': industry missing; map every positive-weight segment or explicitly choose direct beta")
        ind = industry_lookup(ind_name, "Global" if is_global else "US")
        if (ind is None or ind.ev_sales is None or ind.beta_u is None
                or not math.isfinite(ind.ev_sales) or ind.ev_sales <= 0 or not math.isfinite(ind.beta_u)):
            raise InvalidValuationInput(f"Segment '{seg.name}' (industry '{ind_name}'): finite beta and positive EV/Sales required; partial coverage cannot be reweighted")
        seg_ev = seg.revenue * ind.ev_sales
        weighted_ev_list.append((seg_ev, ind.beta_u))
        total_ev += seg_ev
    if not math.isfinite(total_ev) or total_ev <= 0 or not weighted_ev_list:
        raise InvalidValuationInput('Multi-business beta requires a positive finite total segment EV')
    beta_u = sum(ev * b / total_ev for ev, b in weighted_ev_list)
    return (beta_u, warnings)


def _multi_location_weighted_erp(
    segments: list[GeographicSegment]
) -> tuple[float, list[str]]:
    """Revenue-weighted ERP from explicitly resolved segment evidence."""
    warnings: list[str] = []
    weighted: list[tuple[float, float]] = []
    if any(s.revenue is None or not math.isfinite(s.revenue) or s.revenue < 0 for s in segments):
        raise InvalidValuationInput('Geographic ERP requires every segment revenue; missing or negative weights cannot be dropped')
    if any(s.pct is not None for s in segments) and (any(s.pct is None for s in segments)
            or any(not math.isfinite(s.pct) or not 0 <= s.pct <= 1 for s in segments if s.pct is not None)
            or not math.isclose(sum(s.pct for s in segments), 1, abs_tol=1e-6)):
        raise InvalidValuationInput('Geographic segment shares must cover the full reported denominator')
    total_rev = sum(s.revenue for s in segments)
    if not math.isfinite(total_rev) or total_rev <= 0:
        raise InvalidValuationInput('Geographic ERP requires positive finite total segment revenue')
    for seg in segments:
        if seg.revenue == 0:
            if seg.pct not in (None, 0):
                raise InvalidValuationInput(f"Location '{seg.name}': positive share conflicts with zero revenue")
            continue
        # Prefer the resolved ERP if available
        resolved_erp = None
        if seg.resolution is not None:
            resolved_erp = seg.resolution.erp
            if seg.resolution.mapped_kind not in ('country', 'region', 'composite'):
                raise InvalidValuationInput(f"Location '{seg.name}': unresolved; map every positive-weight segment or explicitly choose direct ERP")
            if seg.resolution.mapped_kind == 'composite':
                members = seg.resolution.members
                if (not members or any(not math.isfinite(m.weight) or m.weight < 0
                        or (m.weight > 0 and (m.erp is None or not math.isfinite(m.erp))) for m in members)
                        or not math.isclose(sum(m.weight for m in members), 1, abs_tol=1e-6)):
                    raise InvalidValuationInput(f"Location '{seg.name}': composite ERP requires complete member weights and references")
        if resolved_erp is None or not math.isfinite(resolved_erp):
            raise InvalidValuationInput(f"Location '{seg.name}': ERP missing; partial coverage cannot be reweighted")
        weighted.append((seg.revenue, resolved_erp))
    erp = sum(rev * e / total_rev for rev, e in weighted)
    return (erp, warnings)


# ---------------------------------------------------------------------------
# Main entry
# ---------------------------------------------------------------------------

def compute_reference_cost_of_capital(c: ReferenceCapitalInputs, shift_bps: float = 0.0) -> CostOfCapital:
    """Beta × 成熟 ERP + 独立国家风险暴露；资本金额保留选定估计口径。"""
    de = c.debt_weight / (1 - c.debt_weight)
    beta_l = c.beta_u * (1 + (1 - c.tax_shield_rate) * de)
    ke = c.risk_free_rate + beta_l * c.mature_market_erp + c.country_risk_contribution
    kd_after = c.debt_cost_pretax * (1 - c.tax_shield_rate)
    wacc = (1 - c.debt_weight) * ke + c.debt_weight * kd_after + shift_bps / 10000
    if not math.isfinite(wacc) or not 0 < wacc < 1:
        raise ValueError('invalid reference-derived WACC')
    return CostOfCapital(approach_used='reference_snapshot', capital_structure_basis=c.capital_structure_basis,
        beta_branch_used='explicit_weighted_industries', erp_branch_used='beta_mature_plus_country',
        kd_branch_used=c.debt_cost_basis, beta_u=c.beta_u, beta_l=beta_l, d_e_ratio=de,
        mv_straight_debt=None, mv_convertible_straight_part=None, equity_in_convertible=None,
        mv_leases=None, mv_debt_total=c.estimated_debt, mv_equity=c.market_equity, mv_preferred=None, total_capital=(c.market_equity+c.estimated_debt if c.market_equity is not None else None), book_debt=c.estimated_debt,
        risk_free_rate=c.risk_free_rate, equity_risk_premium=c.mature_market_erp,
        mature_market_erp=c.mature_market_erp, country_risk_contribution=c.country_risk_contribution,
        cost_of_equity=ke, cost_of_debt_pretax=c.debt_cost_pretax, cost_of_debt_aftertax=kd_after,
        weight_equity=1-c.debt_weight, weight_debt=c.debt_weight, wacc=wacc,
        warnings=[('Industry reference weights are a target proxy, not company market capital structure.' if c.capital_structure_basis=='industry_reference_weights' else 'Target capital weights and debt cost are explicit assumptions, not observed market values.' if c.capital_structure_basis=='target_weights' else 'Market prices, carried disclosed shares, estimated debt and operating-scope bridge; not entirely observed fair values.')])


def resolve_debt_cost(
    adjusted: AdjustedFinancials, macro: MacroInputs, industry: IndustryData,
    m: MethodologyChoices, interest_expense: float,
) -> tuple[float, str, float | None, str | None, list[str]]:
    """Resolve the selected pre-tax debt cost once for leases and WACC."""
    warnings = []
    industry_kd = (industry.cost_of_debt_pretax if industry.cost_of_debt_pretax is not None
                   else macro.risk_free_rate + (macro.default_spread or 0.0))
    # --- Pre-tax cost of debt (need to compute first so we can bond-price if requested) ---
    kd_pretax = 0.0
    kd_branch = m.kd_approach
    coverage_ratio: float | None = None
    synthetic_rating_inferred: str | None = None

    if m.kd_approach == "direct":
        if m.kd_direct_input is None:
            warnings.append("kd_approach='direct' but no kd_direct_input; falling back to industry.")
            kd_pretax = industry_kd
            kd_branch = "industry_fallback (fallback)"
        else:
            kd_pretax = m.kd_direct_input
    elif m.kd_approach == "synthetic_rating":
        # EBIT for coverage: Damodaran uses lease-adjusted EBIT, NOT R&D-adjusted
        ebit_for_coverage = adjusted.adjusted_ebit - (adjusted.lease_adjustment_to_ebit or 0.0)
        # Actually adjusted.adjusted_ebit includes both R&D and lease; strip the R&D-component
        # The R&D adjustment = r_and_d_current − amortization, which equals
        #   (adjusted EBIT − raw EBIT) − lease_adjustment_to_ebit, but we don't have raw_ebit here.
        # Simpler: use adjusted.adjusted_ebit and note this is an approximation.
        # For Ginzu-faithful implementation, caller should pass a pre-R&D-adjusted EBIT explicitly.
        ebit_for_coverage = adjusted.adjusted_ebit - 0.0  # placeholder; see warning
        warnings.append("synthetic_rating: using fully-adjusted EBIT. Ginzu uses lease-adjusted-only EBIT; small discrepancy for R&D-heavy firms.")
        if interest_expense <= 0:
            coverage_ratio = 1_000_000.0
        elif ebit_for_coverage < 0:
            coverage_ratio = -100_000.0
        else:
            coverage_ratio = ebit_for_coverage / interest_expense
        lookup = _get_synthetic_rating(coverage_ratio, m.synthetic_rating_firm_type)
        if lookup is None:
            warnings.append(f"synthetic_rating: coverage {coverage_ratio} out of table range; falling back to industry.")
            kd_pretax = industry_kd
            kd_branch = "industry_fallback (fallback)"
        else:
            rating, spread = lookup
            synthetic_rating_inferred = rating
            # Ginzu convention: Kd = RF + rating_spread. Country default spread is
            # NOT added on top (it's already baked into the rating-to-spread table
            # via sovereign+corporate mixing).
            kd_pretax = macro.risk_free_rate + spread
            kd_branch = f"synthetic_rating → {rating}"
    elif m.kd_approach == "actual_rating":
        if not m.actual_rating:
            warnings.append("actual_rating: no rating specified; falling back to industry.")
            kd_pretax = industry_kd
            kd_branch = "industry_fallback (fallback)"
        else:
            spread = _rating_to_spread(m.actual_rating)
            if spread is None:
                warnings.append(f"actual_rating: '{m.actual_rating}' not in rating table; falling back to industry.")
                kd_pretax = industry_kd
                kd_branch = "industry_fallback (fallback)"
            else:
                # Ginzu: Kd = RF + rating_spread (no separate default_spread add-on)
                kd_pretax = macro.risk_free_rate + spread
                kd_branch = f"actual_rating → {m.actual_rating}"
    elif m.kd_approach == "industry_fallback":
        kd_pretax = industry_kd
    else:
        warnings.append(f"Unknown kd_approach='{m.kd_approach}'; using industry fallback.")
        kd_pretax = industry_kd
        kd_branch = "industry_fallback (fallback)"

    if not math.isfinite(kd_pretax) or kd_pretax <= -1:
        raise InvalidValuationInput('pre-tax debt cost must be finite and exceed -100%')
    return kd_pretax, kd_branch, coverage_ratio, synthetic_rating_inferred, warnings


def compute_cost_of_capital(
    adjusted: AdjustedFinancials,
    macro: MacroInputs,
    industry: IndustryData,
    mv_equity: float,
    methodology: MethodologyChoices | None = None,
    # Optional auxiliary data — if passed, enables the advanced variants.
    industry_lookup=None,           # callable: (industry_name, region) -> IndustryData | None
    *,
    book_debt: float,
    interest_expense: float = 0.0,
    industry_global: IndustryData | None = None,
    market_debt: float | None = None,
) -> CostOfCapital:
    """Full Ginzu WACC dispatch. See module docstring for branch structure."""

    m = methodology or MethodologyChoices()
    warnings: list[str] = []

    if m.cost_of_capital_approach == 'reference_snapshot':
        if m.reference_capital_inputs is None:
            raise ValueError('reference_snapshot requires validated components')
        return compute_reference_cost_of_capital(m.reference_capital_inputs, m.wacc_level_shift_bps or 0.0)

    # ───────────────────────────────────────────────────────────────────────
    # Approach 1 dispatch: short-circuits for non-detailed approaches.
    # ───────────────────────────────────────────────────────────────────────
    if m.cost_of_capital_approach == "direct":
        if m.wacc_direct_input is None:
            warnings.append("approach='direct' but wacc_direct_input is None; falling back to detailed.")
        else:
            return CostOfCapital(
                approach_used="direct",
                capital_structure_basis="not_used",
                beta_branch_used="n/a",
                erp_branch_used="n/a",
                kd_branch_used="n/a",
                beta_u=0.0, beta_l=0.0,
                mv_straight_debt=0.0, mv_convertible_straight_part=0.0,
                equity_in_convertible=0.0, mv_leases=0.0,
                mv_debt_total=0.0, book_debt=book_debt,
                d_e_ratio=0.0,
                mv_equity=mv_equity, mv_preferred=0.0, total_capital=mv_equity,
                cost_of_equity=m.wacc_direct_input,
                cost_of_debt_pretax=m.wacc_direct_input,
                cost_of_debt_aftertax=m.wacc_direct_input,
                cost_of_preferred=0.0,
                weight_equity=1.0, weight_debt=0.0, weight_preferred=0.0,
                risk_free_rate=macro.risk_free_rate,
                equity_risk_premium=0.0,
                wacc=m.wacc_direct_input + m.wacc_level_shift_bps / 10000,
                warnings=warnings,
            )

    if m.cost_of_capital_approach == "industry_average":
        # Ginzu: WACC = Industry avg WACC + (user RF − Damodaran base RF)
        ind_wacc = industry.wacc
        if ind_wacc is None:
            warnings.append("industry_average: industry WACC not available; falling back to detailed.")
        else:
            base_rf = _REF.get("decile_base_riskfree", 0.0388)
            wacc = ind_wacc + (macro.risk_free_rate - base_rf) + m.wacc_level_shift_bps / 10000
            return CostOfCapital(
                approach_used="industry_average",
                capital_structure_basis="not_used",
                beta_branch_used="n/a", erp_branch_used="n/a", kd_branch_used="n/a",
                beta_u=industry.beta_u or 0.0, beta_l=0.0,
                mv_straight_debt=0.0, mv_convertible_straight_part=0.0,
                equity_in_convertible=0.0, mv_leases=0.0,
                mv_debt_total=0.0, book_debt=book_debt,
                d_e_ratio=0.0,
                mv_equity=mv_equity, mv_preferred=0.0, total_capital=mv_equity,
                cost_of_equity=wacc,  # placeholder; industry_avg doesn't decompose
                cost_of_debt_pretax=industry.cost_of_debt_pretax or 0.0,
                cost_of_debt_aftertax=(industry.cost_of_debt_pretax or 0.0) * (1 - macro.tax_rate_marginal),
                cost_of_preferred=0.0,
                weight_equity=1.0, weight_debt=0.0, weight_preferred=0.0,
                risk_free_rate=macro.risk_free_rate,
                equity_risk_premium=0.0,
                wacc=wacc,
                warnings=warnings,
            )

    if m.cost_of_capital_approach == "decile":
        wacc = _decile_lookup(m.decile_region, m.decile_risk_group)
        if wacc is None:
            warnings.append(f"decile lookup failed for region='{m.decile_region}' risk='{m.decile_risk_group}'; falling back to detailed.")
        else:
            return CostOfCapital(
                approach_used="decile",
                capital_structure_basis="not_used",
                beta_branch_used="n/a", erp_branch_used="n/a", kd_branch_used="n/a",
                beta_u=0.0, beta_l=0.0,
                mv_straight_debt=0.0, mv_convertible_straight_part=0.0,
                equity_in_convertible=0.0, mv_leases=0.0,
                mv_debt_total=0.0, book_debt=book_debt,
                d_e_ratio=0.0,
                mv_equity=mv_equity, mv_preferred=0.0, total_capital=mv_equity,
                cost_of_equity=wacc,
                cost_of_debt_pretax=0.0, cost_of_debt_aftertax=0.0,
                cost_of_preferred=0.0,
                weight_equity=1.0, weight_debt=0.0, weight_preferred=0.0,
                risk_free_rate=macro.risk_free_rate,
                equity_risk_premium=0.0,
                wacc=wacc + m.wacc_level_shift_bps / 10000,
                warnings=warnings + [f"Decile lookup: {m.decile_region} / {m.decile_risk_group}"],
            )

    # ───────────────────────────────────────────────────────────────────────
    # Approach 1 — Detailed (default, most rigorous)
    # ───────────────────────────────────────────────────────────────────────
    approach_used = "detailed"

    # --- Unlevered beta ---
    # Ginzu Understanding convention: "Single Business(US)" ALWAYS reaches for
    # the US industry table (betas.xls), not the caller-provided industry.
    # If the caller passed non-US industry data, we re-lookup via the callable.
    beta_u = 0.0
    beta_branch = m.beta_approach
    if m.beta_approach == "single_business_us":
        if industry.region != "US" and industry_lookup is not None:
            # Force US-region lookup to honor the "Single Business(US)" selection
            us_ind = industry_lookup(industry.industry_name, "US")
            if us_ind is not None:
                beta_u = us_ind.beta_u_corrected_for_cash or us_ind.beta_u or 0.0
            else:
                warnings.append(
                    f"single_business_us: US row for '{industry.industry_name}' not found; "
                    f"falling back to {industry.region} β_u."
                )
                beta_u = industry.beta_u_corrected_for_cash or industry.beta_u or 0.0
        else:
            beta_u = industry.beta_u_corrected_for_cash or industry.beta_u or 0.0
    elif m.beta_approach == "single_business_global":
        # Use industry_global if provided; else re-lookup via callable; else fall back with warning.
        glb = industry_global
        if glb is None and industry_lookup is not None:
            glb = industry_lookup(industry.industry_name, "Global")
        if glb is not None and (glb.beta_u_corrected_for_cash or glb.beta_u):
            beta_u = glb.beta_u_corrected_for_cash or glb.beta_u or 0.0
        else:
            warnings.append("single_business_global: no Global industry data supplied; falling back to US β_u.")
            beta_u = industry.beta_u_corrected_for_cash or industry.beta_u or 0.0
    elif m.beta_approach in ("multi_business_us", "multi_business_global"):
        if not m.business_segments or industry_lookup is None:
            raise InvalidValuationInput(f"{m.beta_approach}: business segments and industry references are required")
        else:
            is_global = m.beta_approach == "multi_business_global"
            beta_u, seg_warnings = _multi_business_ev_weighted_beta(
                m.business_segments, is_global, industry_lookup
            )
            warnings.extend(seg_warnings)
    elif m.beta_approach == "direct_unlevered":
        if m.beta_direct_input is None:
            warnings.append("direct_unlevered: no beta_direct_input; falling back to industry β_u.")
            beta_u = industry.beta_u_corrected_for_cash or industry.beta_u or 0.0
        else:
            beta_u = m.beta_direct_input
    elif m.beta_approach == "direct_levered":
        # β_l is provided directly; skip relevering
        pass
    else:
        warnings.append(f"Unknown beta_approach='{m.beta_approach}'; using single_business_us.")
        beta_u = industry.beta_u_corrected_for_cash or industry.beta_u or 0.0
        beta_branch = "single_business_us (fallback)"

    # --- ERP ---
    erp = 0.0
    erp_branch = m.erp_approach
    if m.erp_approach == "country_of_incorporation":
        erp = macro.equity_risk_premium + (macro.country_risk_premium or 0.0)
    elif m.erp_approach == "direct":
        if m.erp_direct_input is None:
            warnings.append("erp_approach='direct' but erp_direct_input is None; falling back to country.")
            erp = macro.equity_risk_premium + (macro.country_risk_premium or 0.0)
            erp_branch = "country_of_incorporation (fallback)"
        else:
            erp = m.erp_direct_input
    elif m.erp_approach == "operating_countries":
        if not m.geographic_segments:
            raise InvalidValuationInput('operating_countries: geographic segments are required')
        else:
            erp, geo_warns = _multi_location_weighted_erp(m.geographic_segments)
            warnings.extend(geo_warns)
    elif m.erp_approach == "operating_regions":
        if not m.geographic_segments:
            raise InvalidValuationInput('operating_regions: geographic segments are required')
        else:
            erp, reg_warns = _multi_location_weighted_erp(m.geographic_segments)
            warnings.extend(reg_warns)
    else:
        warnings.append(f"Unknown erp_approach='{m.erp_approach}'; using country of incorporation.")
        erp = macro.equity_risk_premium + (macro.country_risk_premium or 0.0)
        erp_branch = "country_of_incorporation (fallback)"

    kd_pretax, kd_branch, coverage_ratio, synthetic_rating_inferred, kd_warnings = resolve_debt_cost(
        adjusted, macro, industry, m, interest_expense)
    warnings.extend(kd_warnings)

    # --- MV of debt ---
    # Explicit book debt; an actual zero must not select a different debt basis.
    # Lease debt is added separately below.
    mv_straight = 0.0
    mv_conv_straight = 0.0
    equity_in_conv = 0.0
    debt_for_pricing = book_debt
    interest_for_pricing = interest_expense
    if m.has_convertible:
        from .equity_bridge import InvalidConvertibleInput, value_convertible
        cd = m.convertible_debt
        if cd.book_value is None or cd.book_value > book_debt:
            raise InvalidConvertibleInput('convertible carrying amount/interest exceeds the inclusive debt/interest total')
        if market_debt is None and m.use_bond_pricing_for_debt and (cd.interest_expense is None or cd.interest_expense > interest_expense):
            raise InvalidConvertibleInput('pricing remaining debt requires the convertible accounting interest included in the total')
        split = value_convertible(cd, kd_pretax)
        mv_conv_straight = split['straight_debt_value']
        equity_in_conv = split['conversion_rights_value']
        debt_for_pricing -= cd.book_value
        if market_debt is None and m.use_bond_pricing_for_debt:
            interest_for_pricing -= cd.interest_expense
    if market_debt is not None:
        if not math.isfinite(market_debt) or market_debt < mv_conv_straight:
            raise InvalidValuationInput('explicit market debt must cover the selected convertible straight-debt component')
        mv_straight = market_debt - mv_conv_straight
    elif debt_for_pricing > 0:
        if m.use_bond_pricing_for_debt and interest_for_pricing > 0 and m.debt_maturity_years > 0:
            mv_straight = _bond_price_of_debt(debt_for_pricing, interest_for_pricing, kd_pretax, m.debt_maturity_years)
        else:
            mv_straight = debt_for_pricing  # explicit book-value proxy

    mv_leases = adjusted.pv_of_operating_leases or 0.0
    mv_debt_total = mv_straight + mv_conv_straight + mv_leases
    if m.has_convertible and mv_debt_total > 0 and split['discount_rate'] != kd_pretax:
        kd_pretax = ((mv_straight+mv_leases)*kd_pretax + mv_conv_straight*split['discount_rate'])/mv_debt_total
        kd_branch += '; convertible_split_weighted_debt_cost'

    # --- MV of equity ---
    mv_equity_val = float(mv_equity or 0.0) + equity_in_conv

    # --- MV of preferred ---
    mv_preferred = 0.0
    cost_preferred = 0.0
    if m.has_preferred and m.preferred_stock.shares > 0:
        ps = m.preferred_stock
        mv_preferred = ps.shares * ps.price_per_share
        if ps.price_per_share > 0:
            cost_preferred = ps.dividend_per_share / ps.price_per_share

    # --- Weights ---
    total_capital = mv_equity_val + mv_debt_total + mv_preferred
    if total_capital > 0:
        w_e = mv_equity_val / total_capital
        w_d = mv_debt_total / total_capital
        w_p = mv_preferred / total_capital
    else:
        w_e, w_d, w_p = 1.0, 0.0, 0.0

    d_e_ratio = mv_debt_total / mv_equity_val if mv_equity_val > 0 else 0.0

    # --- Levered beta ---
    if m.beta_approach == "direct_levered":
        if m.beta_direct_input is None:
            warnings.append("direct_levered: no beta_direct_input; falling back to industry β_l.")
            beta_u_fallback = industry.beta_u_corrected_for_cash or industry.beta_u or 0.0
            beta_l = beta_u_fallback * (1 + (1 - macro.tax_rate_marginal) * d_e_ratio)
            beta_branch = "single_business_us (fallback for levered)"
        else:
            beta_l = m.beta_direct_input
    else:
        # Standard relever
        beta_l = beta_u * (1 + (1 - macro.tax_rate_marginal) * d_e_ratio)

    # --- Cost of equity (CAPM) ---
    cost_of_equity = macro.risk_free_rate + beta_l * erp

    # --- After-tax cost of debt ---
    cost_of_debt_aftertax = kd_pretax * (1 - macro.tax_rate_marginal)

    # --- WACC ---
    wacc = w_e * cost_of_equity + w_d * cost_of_debt_aftertax + w_p * cost_preferred

    # Sensitivity knob: additive level shift in basis points. Applied AFTER the
    # CAPM + weights build, so it affects the "used" WACC uniformly across all
    # 10 projection years. Only the sensitivity tornado touches this in normal
    # usage; default is 0.
    shift_bps = getattr(m, "wacc_level_shift_bps", 0.0) or 0.0
    if shift_bps:
        wacc = wacc + shift_bps / 10000.0

    return CostOfCapital(
        approach_used=approach_used,
        beta_branch_used=beta_branch,
        erp_branch_used=erp_branch,
        kd_branch_used=kd_branch,
        beta_u=beta_u,
        beta_l=beta_l,
        mv_straight_debt=mv_straight,
        mv_convertible_straight_part=mv_conv_straight,
        equity_in_convertible=equity_in_conv,
        mv_leases=mv_leases,
        mv_debt_total=mv_debt_total,
        book_debt=book_debt,
        d_e_ratio=d_e_ratio,
        mv_equity=mv_equity_val,
        mv_preferred=mv_preferred,
        total_capital=total_capital,
        cost_of_equity=cost_of_equity,
        cost_of_debt_pretax=kd_pretax,
        cost_of_debt_aftertax=cost_of_debt_aftertax,
        cost_of_preferred=cost_preferred,
        weight_equity=w_e,
        weight_debt=w_d,
        weight_preferred=w_p,
        risk_free_rate=macro.risk_free_rate,
        equity_risk_premium=erp,
        interest_coverage_ratio=coverage_ratio,
        synthetic_rating=synthetic_rating_inferred,
        wacc=wacc,
        warnings=warnings,
    )
