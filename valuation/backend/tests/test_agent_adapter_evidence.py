"""现行双公司适配证据：完整计算、冻结不变及篡改拒绝；实链另由CI默认入口执行。"""
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from tools import rebuild_agent_adapter_evidence as rebuild

pytestmark = pytest.mark.full

ROOT = Path(__file__).resolve().parents[3]
CURRENT = ROOT / 'valuation/research/agent-adapters-current-contract-20261026'
PREVIOUS = ROOT / 'valuation/research/agent-adapters-current-contract-20260930'


def verifier(company, monkeypatch):
    path = ROOT / f'internal/ingest/testdata/{company}-agent-adapter-2026/verify.py'
    spec = importlib.util.spec_from_file_location(f'{company}_adapter_verifier', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    calls = []

    def source_already_covered(argv, **kwargs):
        # 仅此轻量单测隔离上游Go/PDF进程；正式脚本没有skip开关，CI仍实际运行源链。
        assert argv == [module.sys.executable, str(module.CHAIN / 'verify.py')]
        assert kwargs == {'check': True}
        calls.append(argv)

    monkeypatch.setattr(module.subprocess, 'run', source_already_covered)
    return module, calls


@pytest.mark.parametrize('company', ['anker', 'moutai'])
def test_current_adapter_computation_matches_complete_evidence(company, monkeypatch):
    module, calls = verifier(company, monkeypatch)
    module.main()
    assert len(calls) == 1


def test_current_evidence_rebuild_is_exact_and_keeps_frozen_files(tmp_path):
    receipt = json.loads((CURRENT / 'receipt.json').read_bytes())
    before = {}
    for entry in receipt['records']:
        source = ROOT / entry['source']
        before[source] = source.read_bytes()
        assert rebuild.digest(before[source]) == entry['source_sha256']
        assert rebuild.digest((CURRENT / entry['file']).read_bytes()) == entry['sha256']
    target = tmp_path / 'rebuilt'
    actual = rebuild.rebuild(target, receipt['recorded_at'])
    assert actual == receipt
    for entry in receipt['records']:
        assert (target / entry['file']).read_bytes() == (CURRENT / entry['file']).read_bytes()
    assert all(path.read_bytes() == raw for path, raw in before.items())
    with pytest.raises(FileExistsError):
        rebuild.rebuild(target, receipt['recorded_at'])


@pytest.mark.parametrize('company,filename', [
    ('anker', 'request.json'), ('anker', 'result.json'),
    ('moutai', 'requests.json'), ('moutai', 'result.json'),
])
def test_only_registered_contract_and_margin_changes_affect_previous_evidence(company, filename):
    previous = json.loads((PREVIOUS / company / filename).read_bytes())
    current = json.loads((CURRENT / company / filename).read_bytes())

    def remove_additions(assumptions):
        for name in ('research_tax', 'debt_tax_shield', 'annual_net_reinvestment'):
            assert assumptions.pop(name) is None

    if filename == 'result.json':
        if company == 'anker':
            remove_additions(current['assumptions'])
            old_cases, new_cases = [previous], [current]
            value_key, price_key = 'target_operating_value', 'target_forecast_with_alphalake_bridge_per_share'
            expected = [(52350.83333149692, 101.55092620503324)]
        else:
            old_cases, new_cases = previous['scenarios'], current['scenarios']
            value_key, price_key = 'target_enterprise', 'target_forecast_with_original_policy_bridge'
            expected = [(801715.3971819906, 734.8275338857716),
                        (1468462.9501544407, 1268.8949594766373),
                        (2243427.3915923075, 1887.8025045498127)]
        for old, new, (value, price) in zip(old_cases, new_cases, expected, strict=True):
            assert new[value_key] == value
            assert new[price_key] == price
            new[value_key], new[price_key] = old[value_key], old[price_key]
            start, target = new['forecast'][0]['margin'], new['forecast'][4]['margin']
            for index in (1, 2, 3):
                row, before = new['forecast'][index], old['forecast'][index]
                assert row['margin'] == pytest.approx(((4 - index) * start + index * target) / 4)
                tax = row.get('tax', .25)
                assert row['fcff'] - before['fcff'] == pytest.approx(
                    row['revenue'] * (row['margin'] - before['margin']) * (1 - tax), abs=1e-7)
                row['margin'], row['fcff'] = before['margin'], before['fcff']
    else:
        requests = [current] if company == 'anker' else [r['request'] for r in current]
        for request in requests:
            remove_additions(request['inputs']['valuation_assumptions'])
            choices = request['inputs']['methodology_choices']
            assert choices['has_convertible'] is False
            convertible = choices['convertible_debt']
            for name, expected in rebuild.CONVERTIBLE_ADDITIONS.items():
                assert convertible.pop(name) == expected
            for name in ('book_value', 'interest_expense'):
                assert convertible[name] is None
                convertible[name] = 0.0
    assert current == previous
    receipt = json.loads((PREVIOUS / 'receipt.json').read_bytes())
    assert all(rebuild.digest((PREVIOUS / r['file']).read_bytes()) == r['sha256']
               for r in receipt['records'])


@pytest.mark.parametrize('company', ['anker', 'moutai'])
@pytest.mark.parametrize('mutation', ['forecast', 'missing', 'request'])
def test_adapter_rejects_changed_numeric_missing_and_contract_evidence(company, mutation, tmp_path, monkeypatch):
    module, _ = verifier(company, monkeypatch)
    target = tmp_path / company
    shutil.copytree(module.CURRENT, target)
    if mutation == 'request':
        path = target / ('request.json' if company == 'anker' else 'requests.json')
        body = json.loads(path.read_bytes())
        inputs = body['inputs'] if company == 'anker' else body[0]['request']['inputs']
        del inputs['prepared_ttm']['financials']['consolidated_book_equity']
    else:
        path = target / 'result.json'
        body = json.loads(path.read_bytes())
        result = body if company == 'anker' else body['scenarios'][0]
        if mutation == 'forecast':
            result['forecast'][0]['fcff'] += 1
        else:
            result['historical_fcff'] = 0
    path.write_bytes(rebuild.encode(body))
    monkeypatch.setattr(module, 'CURRENT', target)
    with pytest.raises(AssertionError):
        module.main()


@pytest.mark.parametrize('company', ['anker', 'moutai'])
def test_adapter_does_not_continue_after_upstream_failure(company, monkeypatch):
    module, _ = verifier(company, monkeypatch)

    def fail(argv, **kwargs):
        raise subprocess.CalledProcessError(1, argv)

    monkeypatch.setattr(module.subprocess, 'run', fail)
    with pytest.raises(subprocess.CalledProcessError):
        module.main()


@pytest.mark.parametrize('filename', ['facts.csv', 'windows.csv'])
def test_source_change_receipt_rejects_tampering(filename, tmp_path, monkeypatch):
    for name in rebuild.SOURCE_HASHES:
        shutil.copyfile(rebuild.CHAIN / name, tmp_path / name)
    path = tmp_path / filename
    path.write_bytes(path.read_bytes().replace(b'0.0000000000', b'1.0000000000', 1))
    monkeypatch.setattr(rebuild, 'CHAIN', tmp_path)
    with pytest.raises(ValueError, match='reviewed source hash changed'):
        rebuild.verify_source_changes()


def test_rebuild_rejects_unreviewed_model_fields():
    frozen = json.loads((ROOT / 'internal/ingest/testdata/anker-agent-adapter-2026/request.json').read_bytes())
    frozen['inputs']['unexpected_old_alias'] = 0
    with pytest.raises(ValueError, match='unreviewed model contract'):
        rebuild.rebuild_request(frozen)


@pytest.mark.parametrize('name,value', [
    ('research_tax', {'policy_id': 'must-not-be-cleared'}),
    ('debt_tax_shield', {'policy_id': 'must-not-be-cleared'}),
    ('annual_net_reinvestment', [1.0] * 10),
])
def test_rebuild_cannot_replace_existing_forecast_conditions(name, value):
    frozen = json.loads((ROOT / 'internal/ingest/testdata/anker-agent-adapter-2026/request.json').read_bytes())
    frozen['inputs']['valuation_assumptions'][name] = value
    with pytest.raises(ValueError, match=f'expected frozen contract without {name}'):
        rebuild.rebuild_request(frozen)


@pytest.mark.parametrize('enabled,field,value', [
    (True, 'book_value', 0), (False, 'book_value', 1), (False, 'interest_expense', 1),
])
def test_rebuild_cannot_clear_active_or_nondefault_convertible_inputs(enabled, field, value):
    frozen = json.loads((ROOT / 'internal/ingest/testdata/anker-agent-adapter-2026/request.json').read_bytes())
    choices = frozen['inputs']['methodology_choices']
    choices['has_convertible'] = enabled
    choices['convertible_debt'][field] = value
    with pytest.raises(ValueError, match='only disabled convertible defaults may be migrated'):
        rebuild.rebuild_request(frozen)
