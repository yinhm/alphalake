"""CIQ实际XLSX读写契约；数值为明示合成夹具，不冒充CIQ终端实盘。"""
from copy import deepcopy
from datetime import date, datetime
from types import SimpleNamespace

import openpyxl
import pytest
from fastapi.testclient import TestClient
from openpyxl.utils.datetime import to_excel

from data_sources.capiq_adapter import (CapIQAdapter, ciq_date, map_ciq_adjustments, map_ciq_financials)
from data_sources.capiq_excel_automation import CIQFetchResult
from engine.data_dictionary import IndustryData, InvalidValuationInput, MacroInputs
from engine.ltm_calculator import compute_ltm_financials
from tools import generate_ciq_template as generator
from tools.read_ciq_template import parse_ciq_formula, read_ciq_template, route_period


def sample():
    annual = {offset: dict(revenues=1000-offset*50, ebit=200-offset*10, r_and_d_expense=20-offset,
        operating_lease_expense=0, bv_equity=500, bv_debt=0, shares_outstanding=100,
        cash_and_marketable_securities=0, cross_holdings=0, minority_interests=0)
        for offset in range(11)}
    quarterly = {offset: dict(revenues=300-offset*10, ebit=60-offset*2, r_and_d_expense=5,
        bv_equity=500, bv_debt=0, shares_outstanding=100,
        cash_and_marketable_securities=0, cross_holdings=0, minority_interests=0) for offset in range(8)}
    dates = {f'period_date_annual_fy{o}': f'{2025-o}-03-31' for o in annual}
    dates.update(period_date_annual='2025-03-31', period_date_quarterly='2025-09-30')
    ends = ['2025-09-30','2025-06-30','2025-03-31','2024-12-31',
            '2024-09-30','2024-06-30','2024-03-31','2023-12-31']
    dates.update({f'period_date_quarterly_fq{o}': end for o, end in enumerate(ends)})
    current = dict(stock_price=10, stock_price_reporting=10, mv_equity=1000, reporting_currency='USD')
    return dict(annual=annual, quarterly=quarterly, current=current, dates=dates)


def workbook(tmp_path, monkeypatch, data=None):
    data = data or sample()
    monkeypatch.setattr(generator, 'OUTPUT_DIR', tmp_path)
    path = generator.generate_template('NYSE:TEST')
    wb = openpyxl.load_workbook(path)
    sheet, rowmap = wb['CIQ_Data'], wb['_RowMap']
    for row, variable, _ in rowmap.iter_rows(min_row=2, max_col=3, values_only=True):
        parsed = parse_ciq_formula(sheet.cell(row, 3).value)
        bucket, offset = route_period(parsed['period'])
        if variable.startswith('period_date_'):
            key = f'period_date_annual_fy{offset}' if bucket == 'annual' else f'period_date_quarterly_fq{offset}'
            value = data['dates'].get(key)
        elif bucket == 'annual':
            value = data['annual'].get(offset, {}).get(variable)
        elif bucket == 'quarterly':
            value = data['quarterly'].get(offset, {}).get(variable)
        else:
            value = data['current'].get(variable)
        sheet.cell(row, 4).value = value
    # The old row-map period hint is deliberately wrong; source formulas win.
    for row in rowmap.iter_rows(min_row=2, max_col=3):
        row[2].value = 'IQ_FY-99'
    wb.save(path)
    wb.close()
    return path


def test_workbook_formula_periods_zero_and_ltm_are_preserved(tmp_path, monkeypatch):
    data = sample()
    data['annual'][0]['revenues'] = 0
    data['annual'][0]['r_and_d_expense'] = 0
    data['annual'][0]['r_and_d_expense_fn'] = 999
    path = workbook(tmp_path, monkeypatch, data)
    parsed = read_ciq_template(path)
    assert parsed['annual'][0]['revenues'] == 0
    assert parsed['annual'][0]['r_and_d_expense'] == 0
    assert parsed['period_dates']['period_date_quarterly_fq4'] == 'Sep 30, 2024'
    mapped = map_ciq_financials(parsed['annual'], parsed['quarterly'], parsed['current'], parsed['period_dates'])
    assert mapped['raw_financials'][0].fiscal_year == 2025
    assert mapped['quarters_since_10k'] == 2
    assert mapped['raw_financials'][0].revenues == 0
    assert compute_ltm_financials(mapped['raw_financials'][0], mapped['quarterly_financials'], 2).revenues == 80


def test_com_mapper_uses_same_evidenced_dates_and_keeps_zero():
    data = sample()
    data['annual'][0]['ebit'] = 0
    records = []
    for bucket, token in [('annual','FY'),('quarterly','FQ')]:
        for offset, fields in data[bucket].items():
            period = f'IQ_{token}-{offset}'
            records.extend(CIQFetchResult(field, '', period, 999, value, value) for field,value in fields.items())
            key = f'period_date_annual_fy{offset}' if bucket == 'annual' else f'period_date_quarterly_fq{offset}'
            serial = to_excel(datetime.fromisoformat(data['dates'][key]))
            records.append(CIQFetchResult(f'period_date_{bucket}', 'IQ_PERIODDATE', period, 999, serial, serial))
    records.extend(CIQFetchResult(field,'','current',0, value if isinstance(value,(int,float)) else None,value)
        for field,value in data['current'].items())
    result = CapIQAdapter()._map_results('TEST', records)
    assert result.raw_financials[0].fiscal_year == 2025 and result.raw_financials[0].ebit == 0
    assert result.quarters_since_10k == 2 and result.reporting_currency == 'USD'
    assert result.adjustment_inputs.r_and_d_expense_past == [19,18,17,16,15]


@pytest.mark.parametrize('value', [date(2025,3,31), datetime(2025,3,31), 'Mar 31, 2025', '2025-03-31', 45747])
def test_explicit_dates_are_supported(value):
    assert ciq_date(value) == date(2025,3,31)


@pytest.mark.parametrize('change', ['missing_revenue','missing_ebit','missing_annual_date','missing_quarter_date','unaligned_quarter'])
def test_missing_financials_and_dates_never_turn_into_zero_or_guessed_periods(change):
    data = sample()
    if change == 'missing_revenue': data['annual'][0]['revenues'] = None
    if change == 'missing_ebit': data['annual'][0]['ebit'] = None
    if change == 'missing_annual_date': data['dates'].pop('period_date_annual')
    if change == 'missing_quarter_date': data['dates'].pop('period_date_quarterly_fq4')
    if change == 'unaligned_quarter': data['dates']['period_date_annual'] = '2025-04-01'
    with pytest.raises(InvalidValuationInput):
        map_ciq_financials(**data)


def test_unused_annual_income_gap_retains_independent_research_and_quarter_slots():
    data = sample()
    data['annual'][3]['revenues'] = None
    data['quarterly'][2]['ebit'] = None  # unused FY-end quarter in this K=2 rotation
    mapped = map_ciq_financials(**data)
    assert 2022 not in [r.fiscal_year for r in mapped['raw_financials']]
    assert mapped['historical_research_expenses'][2022] == 17
    assert len(mapped['quarterly_financials']) == 8 and mapped['quarterly_financials'][2].ebit is None
    assert compute_ltm_financials(mapped['raw_financials'][0], mapped['quarterly_financials'], 2).revenues == 1080


def test_selected_cohort_and_leases_require_values_and_preserve_zero():
    data = sample()
    mapped = map_ciq_financials(**data)
    original = deepcopy(data)
    data['annual'][3]['r_and_d_expense'] = None
    with pytest.raises(InvalidValuationInput, match='unknown is not zero'):
        map_ciq_adjustments(data['annual'], data['current'], mapped['period_dates_annual'], 5)
    data = original
    data['annual'][0]['operating_lease_expense'] = 10
    data['current'].update({f'lease_commitment_yr{i}': 0 for i in range(1,6)})
    with pytest.raises(InvalidValuationInput, match='every commitment'):
        map_ciq_adjustments(data['annual'], data['current'], mapped['period_dates_annual'], 5)
    data['current']['lease_commitment_beyond'] = 0
    assert map_ciq_adjustments(data['annual'], data['current'], mapped['period_dates_annual'], 5).operating_lease_commitments == [0]*6


def test_period_mismatch_and_ytd_cannot_be_silently_used_as_quarters():
    for change in ('no_quarters', 'date_gap', 'prior_anchor'):
        data = sample()
        if change == 'no_quarters': data['quarterly'] = {}
        if change == 'date_gap': data['dates']['period_date_quarterly_fq4'] = '2023-09-30'
        if change == 'prior_anchor': data['dates']['period_date_quarterly_fq6'] = '2024-03-30'
        with pytest.raises(InvalidValuationInput):
            map_ciq_financials(**data)


def test_geography_reader_preserves_unresolved_revenue_and_company_denominator(tmp_path, monkeypatch):
    data = sample()
    data['current'].update(geo_seg_name_1='United States', geo_seg_rev_1=600,
        geo_seg_name_2='Unallocated', geo_seg_rev_2=200, geo_seg_name_3='Unknown country', geo_seg_rev_3=None,
        geo_seg_name_4='Zero region', geo_seg_rev_4=0)
    parsed = read_ciq_template(workbook(tmp_path, monkeypatch, data))
    segments = parsed['geo_segments']
    assert len(segments) == 4 and segments[0]['pct'] == .6 and segments[1]['pct'] == .2
    assert segments[2]['revenue'] is None and segments[3]['revenue'] == 0


def test_compressed_workbook_is_bounded_before_openpyxl(tmp_path, monkeypatch):
    from zipfile import ZipFile, ZIP_DEFLATED
    path = tmp_path / 'oversize.xlsx'
    with ZipFile(path, 'w', compression=ZIP_DEFLATED) as archive:
        archive.writestr('xl/worksheets/sheet1.xml', b'x' * (4 * 1024 * 1024 + 1))
    monkeypatch.setattr(openpyxl, 'load_workbook', lambda *a, **k: pytest.fail('oversize XML was parsed'))
    with pytest.raises(ValueError, match='uncompressed service budget'):
        read_ciq_template(path)
    with pytest.raises(ValueError, match='uncompressed service budget'):
        CapIQAdapter().fetch_via_upload(path)


@pytest.fixture
def client(monkeypatch):
    from api import routes, session_store
    from api.main import app
    industry = IndustryData(industry_name='Test', beta_u=1, cost_of_debt_pretax=.04)
    store = SimpleNamespace(reference_snapshot={'id':'test'},
        lookup_industry=lambda *args, **kwargs: industry,
        lookup_country=lambda _: MacroInputs(risk_free_rate=.03, equity_risk_premium=.05, tax_rate_marginal=.25),
        list_countries=lambda: ['United States'])
    info = SimpleNamespace(company_name='Test', country='United States', industry_group='Test', exchange_ticker='NYSE:TEST')
    monkeypatch.setattr(routes, '_get_damodaran_store', lambda: store)
    monkeypatch.setattr(routes, '_get_industry_mapper', lambda: SimpleNamespace(lookup=lambda _: info))
    monkeypatch.setattr(session_store, '_sessions', {})
    with TestClient(app) as value:
        yield value


@pytest.mark.parametrize('change', [None,'revenue','ebit','research_history','quarter_research','quarter_ebit','date','lease'])
def test_actual_xlsx_upload_success_or_422_without_creating_failed_sessions(tmp_path, monkeypatch, client, change):
    from api.session_store import list_sessions
    data = sample()
    if change == 'revenue': data['annual'][0]['revenues'] = None
    if change == 'ebit': data['annual'][0]['ebit'] = None
    if change == 'research_history': data['annual'][3]['r_and_d_expense'] = None
    if change == 'quarter_research': data['quarterly'][1]['r_and_d_expense'] = None
    if change == 'quarter_ebit': data['quarterly'][1]['ebit'] = None
    if change == 'date': data['dates'].pop('period_date_quarterly_fq4')
    if change == 'lease': data['annual'][0]['operating_lease_expense'] = 10
    path = workbook(tmp_path, monkeypatch, data)
    with path.open('rb') as stream:
        response = client.post('/api/valuation/fetch-from-file', files={'file': ('CIQ.xlsx',stream)})
    if change is None:
        assert response.status_code == 200, response.text
        result = response.json()
        assert result['inputs']['quarters_since_10k'] == 2
        assert result['ltm_financials']['revenues'] == 1080
        assert result['final']['value_per_share'] is not None
        assert len(list_sessions()) == 1
    else:
        assert response.status_code == 422, response.text
        assert not list_sessions()


@pytest.mark.parametrize('k', [0, 2])
def test_current_quotes_are_independent_of_period_rows(k):
    data = sample()
    data['annual'][0].update(stock_price=999, mv_debt=123)
    data['quarterly'][0].update(stock_price=888, mv_equity=888, bv_debt=66)
    for current in (dict(data['current'], mv_debt=0), {}):
        mapped = map_ciq_financials(**dict(data, current=current))
        ltm = compute_ltm_financials(mapped['raw_financials'][0], mapped['quarterly_financials'], k)
        assert ltm.bv_debt == (66 if k else 0)
        for key in ('stock_price', 'stock_price_reporting', 'mv_equity', 'mv_debt'):
            assert getattr(ltm, key) == current.get(key)


@pytest.mark.parametrize(('vendor', 'expected'), [
    ('SHSE:688099', '688099.SH'), ('SZSE:300866', '300866.SZ'),
    ('SEHK:700', '00700.HK'), ('NYSE:TEST', 'NYSE:TEST'),
])
def test_workbook_security_code(tmp_path, monkeypatch, vendor, expected):
    path = workbook(tmp_path, monkeypatch)
    wb = openpyxl.load_workbook(path)
    wb['CIQ_Data']['B1'] = vendor
    wb.save(path)
    wb.close()
    assert read_ciq_template(path)['ticker'] == expected
