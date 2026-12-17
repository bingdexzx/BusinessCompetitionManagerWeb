"""测试辅助：仓库内临时目录 + 比赛域测试基座。

Windows（以及受限沙箱）下系统临时目录可能无法写入或清理；测试统一把临时目录建在
仓库的 ``.tmp-test/`` 下，复用 ``apps.common.tempdirs`` 的探测/清理逻辑。

``CompetitionTestCase`` 统一了比赛域测试的样板：注册比赛库 alias、创建比赛、
设置/清理线程局部比赛上下文（原先分散在 70 个测试文件里各写一遍）。
"""

from contextlib import contextmanager
from pathlib import Path

from django.test import TestCase

from apps.common import context as ctx
from apps.common.tempdirs import temporary_dir as _temporary_dir
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db


def repo_root() -> Path:
    """仓库根目录（apps/common/testing.py → apps/common → apps → 后端 → 根）。"""
    return Path(__file__).resolve().parents[3]


@contextmanager
def temporary_dir(prefix: str = 'bcm_test_'):
    with _temporary_dir(prefix, base=repo_root() / '.tmp-test') as path:
        yield path


class CompetitionTestCase(TestCase):
    """比赛域测试基座。

    - ``alias``：比赛库 alias，类定义时即注册（须早于 Django 建测试库）；
    - 子类可覆盖 ``competition_name`` / ``competition_code``；
    - ``setUp`` 创建 ``self.competition`` 并设置比赛上下文（``self.cid``）；
    - ``tearDownClass`` 清理线程局部比赛上下文。
    """

    alias = 'comp_unittest'
    competition_name = '测试比赛'
    competition_code = ''

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        register_competition_db(cls.alias)
        cls.databases = {'default', cls.alias}

    @classmethod
    def tearDownClass(cls):
        ctx.clear_request_context()
        super().tearDownClass()

    def setUp(self):
        from apps.global_.competitions.models import Competition

        super().setUp()
        self.competition = Competition.objects.create(
            name=self.competition_name,
            code=self.competition_code or self.alias.upper(),
            db_name=self.alias,
        )
        self.cid = self.competition.pk
        ctx.set_competition_context(self.cid, self.alias)
