"""个股财务展示目录：标准字段绑定与期间转换，不含估值政策。"""
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext
import calendar

VERSION = 'stock-metrics-v1'
ANNUAL_HISTORY = 10
QUARTER_HISTORY = 40
SUPPORT_QUARTERS = QUARTER_HISTORY + 8  # TTM and prior-year comparisons need earlier components.


@dataclass(frozen=True)
class Metric:
    id: str
    name: str
    statement: str
    source: str
    direct: str | None = None
    kind: str = 'flow'
    unit: str = 'CNY'
    term: str | None = None

    def column(self, basis):
        if self.kind == 'balance' or basis in ('ytd', 'annual'):
            return self.source
        if self.kind == 'ratio':
            return self.id + '_' + basis
        return (self.direct or self.source + '_quarter') if basis == 'quarter' else self.id + '_ttm'


FLOWS = (
    Metric('revenue', '营业收入', 'income', 'revenue_cumulative', 'revenue', term='revenue'),
    Metric('total_operating_revenue', '营业总收入', 'income', 'total_operating_revenue', 'total_operating_revenue_quarter'),
    Metric('cost_of_revenue', '营业成本', 'income', 'cost_of_revenue', 'cost_of_revenue_quarter'),
    Metric('selling_expenses', '销售费用', 'income', 'selling_expenses'),
    Metric('administrative_expenses', '管理费用', 'income', 'administrative_expenses'),
    Metric('finance_costs', '财务费用', 'income', 'finance_costs'),
    Metric('research_and_development_expense', '研发费用', 'income', 'research_and_development_expense', term='rd-expense'),
    Metric('operating_profit', '营业利润', 'income', 'operating_profit_cumulative', 'operating_profit'),
    Metric('profit_before_tax', '利润总额', 'income', 'profit_before_tax'),
    Metric('income_tax_expense', '所得税费用', 'income', 'income_tax_expense'),
    Metric('net_income', '净利润（来源报表整体）', 'income', 'net_income_ytd', 'net_income_quarter', term='net-income'),
    Metric('net_income_parent', '归母净利润', 'income', 'net_income_parent_ytd', 'net_income_parent'),
    Metric('adjusted_net_income', '扣非净利润', 'income', 'reported_adjusted_net_income', 'adjusted_net_income'),
    Metric('operating_cash_flow', '经营现金净流量', 'cashflow', 'operating_cash_flow_cumulative', 'operating_cash_flow', term='operating-cash-flow'),
    Metric('investing_cash_flow', '投资现金净流量', 'cashflow', 'investing_cash_flow_cumulative'),
    Metric('financing_cash_flow', '筹资现金净流量', 'cashflow', 'financing_cash_flow_cumulative'),
    Metric('capital_expenditure_cash', '购建长期资产支付现金', 'cashflow', 'capital_expenditure_cash', term='capex'),
    Metric('net_cash_increase', '现金及现金等价物净增加', 'cashflow', 'net_cash_increase_cumulative', 'net_cash_increase'),
)
BALANCES = tuple(Metric(key, label, 'balance', key, kind='balance', unit=unit) for key, label, unit in (
    ('total_assets', '总资产', 'CNY'), ('total_liabilities', '总负债', 'CNY'),
    ('total_equity', '所有者权益合计', 'CNY'), ('equity_parent', '归母权益', 'CNY'),
    ('noncontrolling_interests', '少数股东权益', 'CNY'),
    ('current_assets', '流动资产', 'CNY'), ('current_liabilities', '流动负债', 'CNY'),
    ('monetary_funds', '货币资金', 'CNY'), ('accounts_receivable', '应收账款', 'CNY'),
    ('inventories', '存货', 'CNY'), ('accounts_payable', '应付账款', 'CNY'),
    ('contract_liabilities', '合同负债', 'CNY'), ('fixed_assets_net', '固定资产', 'CNY'),
    ('construction_in_progress', '在建工程', 'CNY'), ('intangible_assets_net', '无形资产', 'CNY'),
    ('short_term_borrowings', '短期借款', 'CNY'),
    ('current_portion_noncurrent_liabilities', '一年内到期非流动负债', 'CNY'),
    ('long_term_borrowings', '长期借款', 'CNY'), ('bonds_payable', '应付债券', 'CNY'),
    ('lease_liabilities', '租赁负债', 'CNY'), ('total_shares', '总股本', 'share'),
))
RATIOS = tuple(Metric(key, label, 'overview', key, kind='ratio', unit='fraction') for key, label in (
    ('gross_margin', '毛利率'), ('operating_margin', '营业利润率'),
    ('net_margin', '净利率（来源报表整体）'), ('research_expense_ratio', '研发费用率'),
))
LEVERAGE = Metric('asset_liability_ratio', '期末资产负债率', 'balance', 'asset_liability_ratio', kind='balance', unit='fraction')
METRICS = FLOWS + BALANCES + RATIOS + (LEVERAGE,)
BY_ID = {m.id: m for m in METRICS}
RATIO_NUMERATORS = {'gross_margin': 'cost_of_revenue', 'operating_margin': 'operating_profit',
                    'net_margin': 'net_income', 'research_expense_ratio': 'research_and_development_expense'}
CARDS = ('revenue', 'net_income_parent', 'adjusted_net_income', 'operating_cash_flow',
         'gross_margin', 'operating_margin', 'research_expense_ratio', 'asset_liability_ratio')
BASE_FIELDS = sorted({m.source for m in FLOWS + BALANCES} | {m.direct for m in FLOWS if m.direct})
BASES = ('quarter', 'ytd', 'ttm')
COLUMNS = sorted({m.column(b) for m in METRICS for b in BASES} |
                 {m.id + '_' + b + suffix for m in METRICS if m.id in CARDS
                  for b in (('instant',) if m.kind == 'balance' else BASES)
                  for suffix in ('_yoy', '_change')})
# 固定派生类型由目录推导，不在每个报告行重复保存长字段名。
IMPLICIT_DERIVED = ({m.column('quarter') for m in FLOWS if not m.direct} |
                    {m.column('ttm') for m in FLOWS} |
                    {m.column(b) for m in RATIOS for b in BASES} | {LEVERAGE.source} |
                    {m.id+'_'+b+suffix for m in METRICS if m.id in CARDS
                     for b in (('instant',) if m.kind == 'balance' else BASES) for suffix in ('_yoy','_change')})


def quarter(end, offset=0):
    year, q = divmod(end.year * 4 + end.month // 3 - 1 - offset, 4)
    month = (q + 1) * 3
    return date(year, month, calendar.monthrange(year, month)[1])


def period_start(end, basis):
    if basis == 'instant':
        return end
    if basis == 'ttm':
        return date(end.year - int(end.month != 12), end.month % 12 + 1, 1)
    return date(end.year, (end.month - 1) // 3 * 3 + 1 if basis == 'quarter' else 1, 1)


def decimal(value):
    if value is None:
        return None
    try:
        number = Decimal(value)
    except (InvalidOperation, TypeError) as error:
        raise ValueError('财务数值无效') from error
    if not number.is_finite():
        raise ValueError('财务数值无效')
    return number


def text(value):
    if value is None:
        return None
    result = format(value, 'f')
    return (result.rstrip('0').rstrip('.') if '.' in result else result) if value else '0'


def rate(value):
    return None if value is None else value.quantize(Decimal('0.000000000001'))


def flow_value(metric, end, basis, records, rejected):
    """已审核直接单季优先，累计差分和TTM只用完整同范围组成。"""
    row = records.get(end.isoformat(), {})
    if basis == 'quarter' and metric.direct and row.get(metric.direct) is not None:
        value = decimal(row[metric.direct])
        calculated, _, _ = flow_value(metric, end, 'difference', records, rejected)
        # TDX各累计值与单季值分别float32编码，比较使用各组成的源精度预算。
        tolerance = (abs(value) + abs(decimal(row.get(metric.source)) or Decimal(0)) +
                     abs(decimal(records.get(quarter(end, 1).isoformat(), {}).get(metric.source)) or Decimal(0))) * Decimal(2) ** -22
        return value, 'reported', 'quarter_difference_conflict' if calculated is not None and abs(value-calculated) > tolerance else None
    if basis == 'ttm' and end.month != 12:
        terms = [(end, 1), (date(end.year-1, 12, 31), 1), (end.replace(year=end.year-1), -1)]
    elif basis in ('quarter', 'difference') and end.month != 3:
        terms = [(end, 1), (quarter(end, 1), -1)]
    else:
        terms = [(end, 1)]
    values = [decimal(records.get(p.isoformat(), {}).get(metric.source)) for p, _ in terms]
    if any(v is None for v in values):
        reason = rejected.get((end.isoformat(), metric.source), 'missing_source') if len(terms) == 1 else 'missing_component'
        return None, reason, None
    value = sum((v * sign for v, (_, sign) in zip(values, terms)), Decimal(0))
    return value, 'reported' if basis == 'ytd' or (len(terms) == 1 and basis != 'difference') else 'derived', None


def derive(end, records, rejected, financial=False):
    """单证券短窗口计算；不填零，不改来源值，不计算DCF。"""
    values, states = {}, {}

    def put(column, value, state='reported'):
        values[column] = text(value)
        if (value is None and state != 'missing_source') or (value is not None and state != 'reported'):
            states.setdefault(state, []).append(column)

    with localcontext() as context:
        context.prec = 64
        for metric in FLOWS:
            for basis in BASES:
                value, state, conflict = flow_value(metric, end, basis, records, rejected)
                put(metric.column(basis), value, state)
                if conflict:
                    states.setdefault(conflict, []).append(metric.column(basis))
        row = records.get(end.isoformat(), {})
        for metric in BALANCES:
            put(metric.source, decimal(row.get(metric.source)), rejected.get((end.isoformat(), metric.source), 'reported'))
        for basis in BASES:
            revenue = decimal(values.get(BY_ID['revenue'].column(basis)))
            for metric in RATIOS:
                numerator = RATIO_NUMERATORS[metric.id]
                amount = decimal(values.get(BY_ID[numerator].column(basis)))
                state = 'not_applicable' if financial or (revenue is not None and revenue <= 0) else 'missing_component'
                value = None
                if not financial and revenue is not None and revenue > 0 and amount is not None:
                    value = ((revenue-amount) if metric.id == 'gross_margin' else amount) / revenue
                    state = 'derived'
                put(metric.id if basis == 'ytd' else metric.column(basis), rate(value), state)
        assets, liabilities = decimal(values.get('total_assets')), decimal(values.get('total_liabilities'))
        put(LEVERAGE.source, rate(liabilities/assets) if assets is not None and assets > 0 and liabilities is not None else None,
            'not_applicable' if assets is not None and assets <= 0 else 'derived' if liabilities is not None and assets is not None else 'missing_component')
    return values, states


def source_fields(metric):
    if metric.id == LEVERAGE.id:
        return ['total_assets','total_liabilities']
    if metric.kind == 'ratio':
        return sorted(set(source_fields(BY_ID['revenue'])+source_fields(BY_ID[RATIO_NUMERATORS[metric.id]])))
    return [metric.source]+([metric.direct] if metric.direct else [])


def calculation(metric, basis):
    if metric.unit == 'fraction':
        return 'same_period_scope_ratio'
    if metric.kind == 'balance':
        return 'reported_instant'
    return dict(quarter='reported_quarter_or_same_year_ytd_difference',ytd='reported_ytd',
                ttm='current_ytd_plus_prior_fy_minus_prior_ytd',annual='reported_full_year')[basis]


def catalog():
    return [asdict(m) | {'fields': {b: m.column(b) for b in (*BASES, 'annual')},
                        'source_fields':source_fields(m),
                        'calculations':{b:calculation(m,b) for b in (*BASES,'annual')}} for m in METRICS]
