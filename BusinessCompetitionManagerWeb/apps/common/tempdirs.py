"""跨平台临时目录。

系统 temp 在 Windows 或受限沙箱下可能不可写、也可能无法清理；``tempfile.TemporaryDirectory``
的 ``ignore_cleanup_errors`` 在部分 Python 版本仍会在 chmod 阶段抛 ``PermissionError``。
这里统一：优先配置目录 / 系统 temp，失败回退 ``MEDIA_ROOT/.tmp``；清理失败一律忽略。
"""

import shutil
import tempfile
import uuid

from contextlib import contextmanager
from pathlib import Path

from django.conf import settings


def _default_candidates():
    configured = str(getattr(settings, 'TMP_DIR', '') or '').strip()
    if configured:
        yield Path(configured)
    yield Path(tempfile.gettempdir())
    yield Path(settings.MEDIA_ROOT) / '.tmp'


def make_temp_dir(prefix: str = 'bcm_', base=None) -> Path:
    """创建并返回一个可写的临时目录；调用方负责清理。

    在第一个真正可写的位置建目录并写探针；全部不可写时抛 ``RuntimeError``。
    """
    candidates = [Path(base)] if base is not None else list(_default_candidates())
    for root in candidates:
        candidate = root / f'{prefix}{uuid.uuid4().hex[:12]}'
        try:
            candidate.mkdir(parents=True)
            probe = candidate / '.write-probe'
            probe.write_text('ok', encoding='utf-8')
            probe.unlink()
        except OSError:
            shutil.rmtree(candidate, ignore_errors=True)
            continue
        return candidate
    raise RuntimeError('没有可写的临时目录，请配置 TMP_DIR')


@contextmanager
def temporary_dir(prefix: str = 'bcm_', base=None):
    """创建并自动清理临时目录；``base`` 指定时只用该根目录（测试用）。"""
    path = make_temp_dir(prefix, base)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)
