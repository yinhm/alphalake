"""A copied skill must keep its own instructions and use registered CLI operations."""
import re
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
COMMANDS = set(re.findall(r'"([a-z]+ [a-z-]+)":', (ROOT / 'cmd/alphalake/research.go').read_text()))
COMMANDS.add('research doctor')


@pytest.mark.parametrize('source', sorted((ROOT / 'skills').glob('alphalake*')), ids=lambda p: p.name)
def test_standalone_skill(source, tmp_path):
    package = shutil.copytree(source, tmp_path / source.name)
    entry = (package / 'SKILL.md').read_text()
    assert f'name: {source.name}\n' in entry
    assert len(entry.splitlines()) <= 150
    for page in package.rglob('*.md'):
        text = page.read_text()
        for command in re.findall(r'\./alphalake ((?:research|valuation|coverage|delivery) [a-z-]+)', text):
            assert command in COMMANDS, (page, command)
        prose = re.sub(r'```.*?```|`[^`\n]+`', '', text, flags=re.S)
        for href in re.findall(r'\]\(([^)]+)\)', prose):
            if href.startswith(('https://', 'http://')) or '{{' in href:
                continue
            path, _, anchor = href.partition('#')
            target = (page.parent / path).resolve() if path else page
            assert target.is_relative_to(package) and target.is_file(), (page, href)
            if anchor:
                headings = re.findall(r'^#+ (.+)$', target.read_text(), re.M)
                assert anchor in {re.sub(r'[^\w -]', '', h.lower()).replace(' ', '-') for h in headings}, (page, href)
