"""
Capital IQ Adapter — unified interface for fetching company financial data.

Strategies:
  1. COM Automation: Drive Excel + CIQ plugin via pywin32 (preferred)
  2. Manual Upload: Parse a pre-filled Excel file uploaded by the user (fallback)

Both strategies produce the same output: RawFinancials + AdjustmentInputs + OptionInputs
mapped to Data Dictionary schemas.
"""

from __future__ import annotations

import logging
import math
from datetime import date, datetime
from pathlib import Path

import openpyxl

from engine.data_dictionary import (
    RawFinancials,
    QuarterlyFinancials,
    InvalidValuationInput,
    AdjustmentInputs,
    OptionInputs,
)
from .capiq_formula_map import generate_ciq_formulas
from .capiq_excel_automation import ExcelCOMDriver, CIQFetchResult

logger = logging.getLogger(__name__)


class CapIQAdapter:
    """Fetches company financial data via Capital IQ."""

    def __init__(self, years_back: int = 5):
        self.years_back = years_back

    def fetch_via_com(self, ticker: str) -> CapIQResult:
        """
        Fetch data by automating Excel + CIQ plugin.

        Raises RuntimeError if COM automation is not available or fails.
        """
        formulas = generate_ciq_formulas(ticker, years_back=self.years_back)
        driver = ExcelCOMDriver(visible=False, max_wait_sec=90)
        raw_results = driver.fetch(formulas)
        return self._map_results(ticker, raw_results)

    def fetch_via_upload(self, file_path: str | Path) -> CapIQResult:
        """
        Parse a pre-filled Excel file where CIQ formulas have already been resolved.

        The file should have the same layout as the COM automation creates:
        Column A = "variable|period" labels, Column B = resolved values.
        """
        from tools.read_ciq_template import parse_ciq_formula, validate_ciq_archive
        validate_ciq_archive(file_path)
        wb = openpyxl.load_workbook(str(file_path), data_only=True)
        formulas = openpyxl.load_workbook(str(file_path), data_only=False)
        ws = wb.active
        if ws.max_row > 2500 or ws.max_column > 32:
            wb.close()
            formulas.close()
            raise InvalidValuationInput('CIQ worksheet exceeds the 2500-row/32-column service budget')

        raw_results = []
        for row in ws.iter_rows(min_row=1, max_col=2, values_only=False):
            label_cell, value_cell = row[0], row[1]
            if not label_cell.value:
                continue

            label = str(label_cell.value)
            if "|" not in label:
                continue

            variable, period = label.split("|", 1)
            parsed = parse_ciq_formula(formulas.active.cell(label_cell.row, 2).value)
            if parsed is not None:
                period = parsed['period'] or 'current'
            raw_val = value_cell.value

            result = CIQFetchResult(
                variable=variable.strip(),
                mnemonic="",
                period=period.strip(),
                fiscal_year_offset=_extract_fy_offset(period.strip()),
                value=float(raw_val) if isinstance(raw_val, (int, float)) else None,
                raw_value=raw_val,
                error=None if isinstance(raw_val, (int, float)) else "unparseable",
            )
            raw_results.append(result)

        wb.close()
        formulas.close()
        return self._map_results("unknown", raw_results)

    def generate_template(self, ticker: str, output_path: str | Path) -> Path:
        """
        Generate an Excel template with CIQ formulas for manual resolution.

        User opens this in Excel with CIQ plugin, formulas resolve, user saves and uploads.
        """
        formulas = generate_ciq_formulas(ticker, years_back=self.years_back)

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "CIQ_Fetch"

        # Header
        ws.cell(1, 1, "Label (do not edit)")
        ws.cell(1, 2, "CIQ Formula")
        ws.cell(1, 3, "Description")

        for i, f in enumerate(formulas):
            row = i + 2
            ws.cell(row, 1, f"{f['variable']}|{f['period']}")
            # Write the formula as text (CIQ will resolve when opened in Excel)
            ws.cell(row, 2, f["formula"])
            ws.cell(row, 3, f.get("description", ""))

        output_path = Path(output_path)
        wb.save(str(output_path))
        logger.info(f"Generated CIQ template: {output_path} ({len(formulas)} formulas)")
        return output_path

    # Expense-type fields: CIQ returns negative, Damodaran uses positive (absolute value)
    _EXPENSE_FIELDS = {"interest_expense", "capex", "d_a", "operating_lease_expense"}

    def _map_results(self, ticker: str, results: list[CIQFetchResult]) -> CapIQResult:
        """Map raw CIQ results to Data Dictionary Pydantic models."""

        from tools.read_ciq_template import route_period
        annual, quarterly, current, dates = {}, {}, {}, {}
        for result in results:
            bucket, offset = route_period(result.period)
            if result.variable.startswith('period_date_'):
                if bucket == 'annual':
                    dates[f'period_date_annual_fy{offset}'] = result.raw_value
                    if offset == 0:
                        dates['period_date_annual'] = result.raw_value
                elif bucket == 'quarterly':
                    dates[f'period_date_quarterly_fq{offset}'] = result.raw_value
                    if offset == 0:
                        dates['period_date_quarterly'] = result.raw_value
                continue
            value = result.value
            if result.variable in self._EXPENSE_FIELDS and value is not None:
                value = abs(value)
            if bucket == 'current':
                current[result.variable] = value if value is not None else result.raw_value
            elif bucket in ('annual', 'quarterly') and offset >= 0:
                target = annual if bucket == 'annual' else quarterly
                target.setdefault(offset, {})[result.variable] = value
            else:
                raise InvalidValuationInput(f'CIQ period unsupported: {result.period!r}')
        financials = map_ciq_financials(annual, quarterly, current, dates)
        adjustments = map_ciq_adjustments(annual, current, financials['period_dates_annual'], min(self.years_back, 5),
            quarterly=quarterly, quarters_since=financials['quarters_since_10k'])
        warnings = [f'{r.variable} ({r.period}): {r.error}' for r in results if r.error]
        for offset, data in annual.items():
            if ciq_number(data, 'revenues') is None or ciq_number(data, 'ebit') is None:
                warnings.append(f'FY-{offset}: incomplete financial row retained only as independent research evidence')
        return CapIQResult(ticker=ticker, adjustment_inputs=adjustments,
            option_inputs=OptionInputs(
                number_of_options=ciq_number(current, 'options_outstanding') or 0,
                average_strike_price=ciq_number(current, 'options_avg_strike') or 0,
                average_maturity=ciq_number(current, 'options_avg_maturity') or 0,
                has_options=(ciq_number(current, 'options_outstanding') or 0) > 0),
            warnings=warnings, reporting_currency=current.get('reporting_currency'), **financials)


class CapIQResult:
    """Bundled result from a CapIQ data fetch."""

    def __init__(
        self,
        ticker: str,
        raw_financials: list[RawFinancials],
        adjustment_inputs: AdjustmentInputs,
        option_inputs: OptionInputs,
        warnings: list[str] | None = None,
        reporting_currency: str | None = None,
        quarterly_financials: list[RawFinancials] | None = None,
        quarters_since_10k: int = 0,
        period_date_10k: str | None = None,
        period_date_10q: str | None = None,
        period_dates_annual: dict | None = None,
        historical_research_expenses: dict | None = None,
    ):
        self.ticker = ticker
        self.raw_financials = raw_financials
        self.adjustment_inputs = adjustment_inputs
        self.option_inputs = option_inputs
        self.warnings = warnings or []
        self.reporting_currency = reporting_currency
        self.quarterly_financials = quarterly_financials or []
        self.quarters_since_10k = quarters_since_10k
        self.period_date_10k = period_date_10k
        self.period_date_10q = period_date_10q
        self.period_dates_annual = period_dates_annual or {}
        self.historical_research_expenses = historical_research_expenses or {}


def _extract_fy_offset(period: str) -> int:
    """Extract fiscal year offset from period string like 'IQ_FY-2'."""
    if "FY-" in period:
        try:
            return int(period.split("FY-")[1])
        except (ValueError, IndexError):
            pass
    return 0


def ciq_number(data: dict, field: str, *, required=False) -> float | None:
    value = data.get(field)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if not math.isfinite(value):
            raise InvalidValuationInput(f'CIQ {field}: non-finite value')
        return float(value)
    if required:
        raise InvalidValuationInput(f'CIQ {field}: required value missing; unknown is not zero')
    return None


def ciq_date(value) -> date:
    """Only explicit dates, including Excel serials; never infer a year."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        from openpyxl.utils.datetime import from_excel
        if math.isfinite(value) and value > 0:
            try:
                converted = from_excel(value)
                if isinstance(converted, datetime):
                    return converted.date()
            except (ValueError, OverflowError):
                pass
    if isinstance(value, str):
        value = value.strip()
        for fmt in ('%Y-%m-%d', '%m/%d/%Y', '%d-%b-%Y', '%b %d, %Y', '%B %d, %Y'):
            try:
                return datetime.strptime(value, fmt).date()
            except ValueError:
                pass
    raise InvalidValuationInput(f'CIQ explicit period date required, got {value!r}; regenerate and resolve the period-date rows')


def map_ciq_financials(annual, quarterly, current, dates) -> dict:
    """Shared COM/upload conversion: fiscal offsets keep their evidenced dates."""
    if any(not isinstance(offset, int) or not 0 <= offset < 100 for offset in [*annual, *quarterly]):
        raise InvalidValuationInput('CIQ period offset exceeds the 100-position calculation budget')
    fy0 = ciq_date(dates.get('period_date_annual'))
    annual_dates = {}
    raw, research = [], {}
    for offset, source in sorted(annual.items()):
        data = dict(source)
        revenues, ebit = ciq_number(data, 'revenues'), ciq_number(data, 'ebit')
        rd = ciq_number(data, 'r_and_d_expense')
        if offset == 0 or (revenues is not None and ebit is not None) or rd is not None:
            end = ciq_date(dates.get(f'period_date_annual_fy{offset}', fy0 if offset == 0 else None))
            if offset < 0 or (offset > 0 and end >= fy0):
                raise InvalidValuationInput('CIQ annual offset and period date conflict')
            annual_dates[str(offset)] = end.isoformat()
            if rd is not None:
                research[end.year] = rd
        if offset == 0:
            ciq_number(data, 'revenues', required=True)
            ciq_number(data, 'ebit', required=True)
            # Current market data does not replace annual operating observations.
            for field in ('mv_equity', 'stock_price', 'stock_price_reporting', 'mv_debt'):
                if ciq_number(current, field) is not None:
                    data[field] = current[field]
        if revenues is not None and ebit is not None:
            raw.append(RawFinancials(fiscal_year=ciq_date(annual_dates[str(offset)]).year,
                **{key: ciq_number(data, key) for key in RawFinancials.model_fields if key != 'fiscal_year'}))
    if not raw or 0 not in annual or raw[0].fiscal_year != fy0.year:
        raise InvalidValuationInput('CIQ FY-0 revenue and EBIT are required; do not promote an older financial year')
    if len({r.fiscal_year for r in raw}) != len(raw):
        raise InvalidValuationInput('CIQ duplicate fiscal-year labels require explicit period reconciliation')
    ordered_dates = [ciq_date(end) for _, end in sorted(annual_dates.items(), key=lambda item: int(item[0]))]
    if any(newer <= older for newer, older in zip(ordered_dates, ordered_dates[1:])):
        raise InvalidValuationInput('CIQ annual period dates conflict with FY offsets')
    qdate = None
    quarters_since = 0
    qrows = []
    if not quarterly and dates.get('period_date_quarterly') is not None:
        qdate = ciq_date(dates['period_date_quarterly'])
        if qdate > fy0:
            raise InvalidValuationInput('CIQ latest quarterly period has no quarterly observations; do not silently use the older annual base')
    if quarterly:
        qdate = ciq_date(dates.get('period_date_quarterly'))
        qdates = {offset: ciq_date(dates.get(f'period_date_quarterly_fq{offset}', qdate if offset == 0 else None))
            for offset in sorted(quarterly)}
        if 0 not in qdates or any(qdates[a] <= qdates[b] for a, b in zip(sorted(qdates), sorted(qdates)[1:])):
            raise InvalidValuationInput('CIQ quarterly period dates conflict with FQ offsets')
        if any(not 60 * (b-a) <= (qdates[a]-qdates[b]).days <= 120 * (b-a)
                for a, b in zip(sorted(qdates), sorted(qdates)[1:])):
            raise InvalidValuationInput('CIQ FQ periods do not describe consecutive quarterly windows')
        anchors = [offset for offset, end in qdates.items() if end == fy0]
        if len(anchors) != 1 or anchors[0] not in range(4):
            raise InvalidValuationInput('CIQ quarters since annual report require an exact FY-0/FQ period-date anchor; no date rounding')
        quarters_since = anchors[0]
        prior_anchor = quarters_since + 4
        if prior_anchor in qdates and '1' in annual_dates and qdates[prior_anchor] != ciq_date(annual_dates['1']):
            raise InvalidValuationInput('CIQ prior-year quarterly anchor conflicts with FY-1 period date')
        if quarters_since and any(offset not in qdates for offset in range(quarters_since + 4)):
            raise InvalidValuationInput('CIQ quarterly period evidence incomplete for the selected LTM window')
        for offset in range(max(quarterly) + 1):
            data = quarterly.get(offset, {})
            qrows.append(QuarterlyFinancials(fiscal_year=offset,
                **{key: ciq_number(data, key) for key in RawFinancials.model_fields if key != 'fiscal_year'}))
    represented = {row.fiscal_year for row in raw}
    return dict(raw_financials=raw, quarterly_financials=qrows,
        historical_research_expenses={year: value for year, value in research.items() if year not in represented},
        period_dates_annual=annual_dates, period_date_10k=fy0.isoformat(),
        period_date_10q=qdate.isoformat() if qdate else None, quarters_since_10k=quarters_since)


def map_ciq_adjustments(annual, current, annual_dates, life: int, *, quarterly=None, quarters_since=0) -> AdjustmentInputs:
    """Only complete selected R&D/lease inputs; no synthetic zero cohorts."""
    yr0 = annual.get(0, {})
    rd = ciq_number(yr0, 'r_and_d_expense', required=True)
    past = []
    base_year = ciq_date(annual_dates['0']).year
    for offset in range(1, life + 1):
        end = ciq_date(annual_dates.get(str(offset)))
        if end.year != base_year - offset:
            raise InvalidValuationInput('CIQ research cohort requires consecutive evidenced fiscal years')
        past.append(ciq_number(annual.get(offset, {}), 'r_and_d_expense', required=True))
    has_research = any(v != 0 for v in [rd, *past])
    if has_research and quarters_since:
        for offset in [*range(quarters_since), *range(4, 4 + quarters_since)]:
            ciq_number((quarterly or {}).get(offset, {}), 'r_and_d_expense', required=True)
    lease_expense = ciq_number(yr0, 'operating_lease_expense', required=True)
    commitments = []
    for key in ('lease_commitment_yr1', 'lease_commitment_yr2', 'lease_commitment_yr3',
                'lease_commitment_yr4', 'lease_commitment_yr5', 'lease_commitment_beyond'):
        value = ciq_number(current, key)
        if value is None:
            value = ciq_number(yr0, key)
        commitments.append(value)
    has_leases = lease_expense != 0 or any(v is not None and v != 0 for v in commitments)
    if has_leases and any(v is None for v in commitments):
        raise InvalidValuationInput('CIQ selected lease capitalization requires every commitment; unknown is not zero')
    return AdjustmentInputs(amortization_period_n=life, r_and_d_expense_current=rd,
        r_and_d_expense_past=past, has_r_and_d=has_research,
        operating_lease_expense_current=lease_expense, has_operating_leases=has_leases,
        operating_lease_commitments=commitments if all(v is not None for v in commitments) else [])
