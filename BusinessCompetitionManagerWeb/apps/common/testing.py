"""测试辅助：仓库内临时目录。

Windows（以及受限沙箱）下系统临时目录可能无法写入或清理；测试统一把临时目录建在
仓库的 ``.tmp-test/`` 下，复用 ``apps.common.tempdirs`` 的探测/清理逻辑。
"""

from contextlib import contextmanager
from pathlib import Path

from apps.common.tempdirs import temporary_dir as _temporary_dir


def repo_root() -> Path:
    """仓库根目录（apps/common/testing.py → apps/common → apps → 后端 → 根）。"""
    return Path(__file__).resolve().parents[3]


@contextmanager
def temporary_dir(prefix: str = 'bcm_test_'):
    with _temporary_dir(prefix, base=repo_root() / '.tmp-test') as path:
        yield path
