"""发布锁内只回收本流程登记的可再生文件。历史目录和未登记的备份不自动接管。"""
import json
from pathlib import Path

from tools.export_alphalake_sqlite import digest


def inventory(root, archives):
    files = {'comparison.json': digest(root/'comparison.json')}
    for record in archives:
        name = Path(record['path']).name
        files[name] = record['sha256']
        files[name.removesuffix('.tar.gz')+'/summary.json'] = record['files']['summary.json']
    return files


def retire_checks(state, current, protected, save):
    """保留当前、最近切换及前一版证据。先核对整批，再写清单并按文件删除。"""
    result = dict(status='ok', retired_bytes=0, retired_runs=[], warnings=[])
    allowed = {'comparison.json', 'candidate-check.tar.gz', 'previous-check.tar.gz',
               'candidate-check/summary.json', 'previous-check/summary.json'}
    for root in state.glob('run-*'):
        if root.is_symlink() or root == current or root.name in protected or (root/'keep').exists():
            continue
        manifest = root/'retention.json'
        if not manifest.is_file() or manifest.is_symlink() or (root/'retired.json').exists():
            continue
        try:
            run = json.loads((root/'run.json').read_text())
            if run['status'] not in ('published', 'unchanged'):
                continue
            files = json.loads(manifest.read_text())
            if not files or not files.keys() <= allowed or files != run['managed_files']:
                raise ValueError('验收清单不匹配')
            sizes = {}
            for name, sha in files.items():
                path = root/name
                if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1 or digest(path) != sha:
                    raise ValueError('核对失败 '+name)
                if name.endswith('.tar.gz'):
                    meta = json.loads((root/name.replace('.tar.gz','.archive.json')).read_text())
                    if (meta not in run['evidence_archives'] or meta['bytes'] != path.stat().st_size
                            or meta['sha256'] != sha or Path(meta['path']).name != name):
                        raise ValueError('归档登记不一致')
                    summary = name.removesuffix('.tar.gz')+'/summary.json'
                    if meta['files']['summary.json'] != files[summary]:
                        raise ValueError('归档摘要登记不一致')
                sizes[name] = path.stat().st_size
            size = sum(sizes.values())
            receipt = dict(reason='过期发布验收，逐证券原响应不再可重放', files=files, file_bytes=sizes, bytes=size,
                           superseded_by=current.name)
            save(root/'retiring.json', receipt)
            for name in files:
                (root/name).unlink()
            (root/'retiring.json').replace(root/'retired.json')
            result['retired_bytes'] += size
            result['retired_runs'].append(root.name)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            result['warnings'].append(f'{root.name}: {error}')
    if result['warnings']:
        result['status'] = 'attention'
    return result


def finish_migration(state, source, source_sha256, save):
    """手工切换的主库已重开复验，并用该库完成网页验收，才轮换迁移前副本。"""
    directory = state/'migration'
    receipt = directory/'verified.json'
    if not receipt.exists():
        return None
    if directory.resolve() != directory or receipt.is_symlink():
        raise ValueError('迁移收据路径异常')
    check = json.loads(receipt.read_text())
    if (check.get('status') != 'verified' or check.get('published_sha256') != source_sha256
            or Path(str(source)+'.wal').exists() or digest(source) != source_sha256):
        raise ValueError('迁移验收与发布主库不一致，保留待核副本')
    pending, previous = directory/'pending.duckdb', directory/'previous.duckdb'
    for path in (pending, previous):
        if path.is_symlink() or path.with_suffix('.duckdb.wal').exists():
            raise ValueError('迁移副本存在链接或 WAL')
    if not pending.exists():
        if not previous.is_file() or digest(previous) != check['before_sha256']:
            raise ValueError('未找到待轮换的主库副本')
    else:
        if pending.stat().st_nlink != 1 or digest(pending) != check['before_sha256']:
            raise ValueError('主库回滚副本发生变化')
        old = digest(previous) if previous.exists() else None
        if old != check.get('previous_sha256'):
            raise ValueError('旧回滚库未经登记或已变化')
        record = dict(check, previous_sha256=old, bytes=previous.stat().st_size if old else 0,
                      reason='主库重开及网页验收完成，轮换旧回滚库')
        save(directory/('rotation-'+source_sha256+'.json'), record)
        pending.replace(previous)
    receipt.unlink()
    return dict(rollback=str(previous), sha256=check['before_sha256'])
