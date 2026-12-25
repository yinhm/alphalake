"""独立写作完成后，核对两份显式条件和替换正式故事的依据。"""
from datetime import datetime
from decimal import Decimal
import re

from data_sources.operating_events import frozen_basis, read_snapshot
from data_sources.research_reports import read_report
from data_sources.valuation_results import read_json
from tools.compare_valuations import changes
from tools.research_reports import packet
from tools.review_native_policy import review_report
from tools.story_screen import validate_path
from tools.valuation_results import checked, digest_value, number, registered_json


def group(path):
    root, *keys = path.lstrip('/').split('/')
    if root != 'valuation_assumptions':
        return root
    name = keys[0]
    if name == 'annual_forecast':
        return keys[2] if len(keys) == 3 else 'forecast'
    if name in ('annual_sales_to_capital', 'annual_net_reinvestment'):
        return 'capital'
    if name in ('revenue_growth_next_year', 'revenue_growth_years_2_5'):
        return 'growth'
    if name in ('operating_margin_next_year', 'target_operating_margin'):
        return 'margin'
    return name


def contributions(result):
    dcf = result['dcf']
    shares = number(result['ltm_financials']['shares_outstanding'])
    checked(shares and shares > 0, '每股归因需要正股本')
    explicit = dcf['pv_cash_flows_sum'] / shares
    terminal = dcf['pv_terminal_value'] / shares
    value = number(result['final']['value_per_share'])
    return dict(explicit=explicit, terminal=terminal, other=value-explicit-terminal, value=value)


def compare(before, after):
    for result in (before, after):
        review_report(result)  # 冻结引擎逐项重放，不能只比较保存的每股值
    diff = list(changes(before['inputs'], after['inputs']))
    groups = sorted({group(row['path']) for row in diff})
    if before['reference_snapshot'] != after['reference_snapshot']:
        groups.append('reference_snapshot')
    left, right = contributions(before), contributions(after)
    checked(groups or left == right, '相同条件重放出现差异')
    effective = {key: [before['dcf'][key], after['dcf'][key]]
                 for key in ('terminal_growth', 'terminal_roic', 'terminal_wacc', 'terminal_fcff')}
    return dict(inputs_changed=diff, groups=groups, before=left, after=right, effective=effective,
                delta_per_share={k: right[k] - v for k, v in left.items()})


def verified_model(ticker, period, items):
    (request, _), (result, sha), (audit, _) = items
    ttm = result['inputs']['prepared_ttm']
    validate_path(ticker, period or ttm['period_end'], request, result, audit)
    checked(ttm['money_unit'] == 'million_reporting_currency' and audit['unit'] == 'million_CNY',
            '要求人民币百万元口径')
    return result, sha


def registered(report, files):
    def load(key):
        body, entry = registered_json(report, files[key])
        return body, entry.sha256
    return verified_model(report.tickers[0], str(report.financial_period),
                          (load(key) for key in ('request', 'result', 'review')))


def reviewed_basis(new, filing):
    bundle = packet(new['ticker'], filing)
    _, digest = frozen_basis(bundle)
    facts = bundle['operating']
    ttm = new['inputs']['prepared_ttm']
    checked(facts['latest'] == ttm['period_end'] and
            datetime.fromisoformat(facts['information_as_of']) == datetime.fromisoformat(ttm['information_as_of']),
            '经营底稿与候选基期或截止不一致，不能用于替换')
    revenue = number(ttm['financials']['revenues'])
    checked(revenue is not None and facts['ttm_revenue'] == Decimal(str(revenue)) * 1000000, '经营底稿与模型 TTM 收入不符')
    return digest, bundle


def revision(base, before, after, filing):
    old, old_sha = before
    new, new_sha = after
    comparison = compare(old, new)
    digest, bundle = reviewed_basis(new, filing)
    binding = dict(previous_id=base, previous_sha256=old_sha, result_sha256=new_sha,
                   packet_sha256=digest, comparison_sha256=digest_value(comparison))
    return dict(**comparison, binding=binding), bundle


def candidate(base, directory, prefix, filing=None):
    from tools.story_contrast import terminal_drivers

    report = read_report(base)
    checked(len(report.tickers) == 1, '需要单公司基准')
    files = {key: prefix+'-'+key for key in ('request', 'result', 'review')}
    before = registered(report, files)
    after = verified_model(report.tickers[0], None, (read_json(directory / ('main-'+key+'.json')) for key in files))
    if not filing and any(f.id == 'screen-story' for f in report.files):
        filing = registered_json(report, 'screen-story')[0].get('filing_id')
    checked(filing, '请使用 --filing-id 指定候选原文登记')
    output, _ = revision(base, before, after, filing)
    # 附加只读解释，不改变正式修订所绑定的比较摘要。
    output['terminal_drivers'] = terminal_drivers(before[0], after[0])
    output['previous_packet_sha256'] = previous_snapshot(report)
    return output


def previous_snapshot(report):
    ids = {f.id for f in report.files}
    if 'story-revision' in ids:
        return registered_json(report, 'story-revision')[0]['binding']['packet_sha256']
    if 'decision' in ids:
        return registered_json(report, 'decision')[0].get('packet_sha256')
    return None


def observation(bundle, ref):
    facts = bundle['operating']
    for event in facts['operating_calendar']['events']:
        if event['id'] == ref:
            return ref
    match = re.fullmatch(r'([0-9a-f]{64})#p([1-9][0-9]*)', ref)
    if match:
        if any(doc['sha256'] == match[1] and int(match[2]) <= doc['page_count']
               for doc in bundle['documents'].values()):
            return ref
        return None
    if ref == 'ttm_revenue':
        value = facts[ref]
    else:
        path = ref.split('.')
        if path[0] not in ('quarter', 'two_quarters', 'ytd'):
            return None
        period = facts[path[0]]
        if path[1:] == ['revenue_growth']:
            value = period['revenue_growth']
        elif len(path) == 3 and path[1] in ('current', 'prior', 'change'):
            value = period[path[1]].get(path[2])
        else:
            return None
    return (facts['latest'], Decimal(str(value))) if value is not None else None


def verify_grounds(report, comparison, bundle, previous):
    receipt, _ = registered_json(report, 'story-revision')
    checked(receipt['binding'] == comparison['binding'], '前版、经营底稿或实际计算已变化，请重新复核')
    grounds = receipt['grounds']
    checked(isinstance(grounds, dict) and set(grounds) == set(comparison['groups']), '需逐组解释全部输入变化')
    prior = previous_snapshot(previous)
    old = read_snapshot(prior, report.tickers[0]) if prior else None
    for name, item in grounds.items():
        checked(item['reason'] in ('new_evidence', 'correction') and isinstance(item['explanation'], str)
                and item['explanation'].strip(), name + ' 需要新证据或可复核的纠错说明')
        ref = item['source']
        current = observation(bundle, ref)
        checked(current is not None, name + ' 缺少有效的经营事实或财报页引用')
        if old and item['reason'] == 'new_evidence':
            checked(current != observation(old, ref), name + ' 前版已包含该事实，不可重复列为新增证据')


def verify_replacement(old, new):
    ticker = new['ticker']
    report = read_report(new['report_id'])
    checked(report.previous_id == old['report_id'] and report.tickers == [ticker]
            and str(report.financial_period) == new['financial_period'] and report.status == 'complete',
            ticker + ' 新故事未衔接当前正式版本')
    after = registered(report, new['research']['files'])
    checked(after[1] == new['model_source']['sha256']
            and after[0]['final']['value_per_share'] == new['condition_value_cny_per_share'],
            ticker + ' 选股结果与登记模型不符')
    filing = new['research']['filing_id']
    if old['mode'] == 'pending':
        review_report(after[0])
        reviewed_basis(after[0], filing)
        return
    previous = read_report(old['report_id'])
    checked(previous.tickers == [ticker], ticker + ' 前版证券不符')
    before = registered(previous, old['research']['files'])
    checked(before[1] == old['model_source']['sha256'], ticker + ' 前版模型摘要不符')
    comparison, bundle = revision(old['report_id'], before, after, filing)
    if comparison['groups']:
        checked(any(f.id == 'story-revision' for f in report.files), ticker + ' 缺少 story-revision，保留为独立对照')
        verify_grounds(report, comparison, bundle, previous)
