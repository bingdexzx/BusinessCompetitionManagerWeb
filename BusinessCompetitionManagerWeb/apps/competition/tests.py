"""多库路由单测（§5.2）：比赛域读写必须在比赛上下文中，迁移隔离正确。"""

from django.apps import apps
from django.test import SimpleTestCase

from apps.common import context as ctx
from apps.competition.routing import CompetitionDatabaseRouter

Company = apps.get_model('companies', 'Company')
User = apps.get_model('accounts', 'User')


class RouterTests(SimpleTestCase):
    def setUp(self):
        self.router = CompetitionDatabaseRouter()

    def tearDown(self):
        ctx.clear_request_context()

    def test_global_models_route_to_default(self):
        self.assertEqual(self.router.db_for_read(User), 'default')
        self.assertEqual(self.router.db_for_write(User), 'default')

    def test_competition_model_without_context_raises(self):
        with self.assertRaises(RuntimeError):
            self.router.db_for_read(Company)

    def test_competition_model_with_context(self):
        ctx.set_competition_context(1, 'comp_1')
        self.assertEqual(self.router.db_for_read(Company), 'comp_1')
        self.assertEqual(self.router.db_for_write(Company), 'comp_1')

    def test_migrate_isolation(self):
        self.assertFalse(self.router.allow_migrate('default', 'companies'))
        self.assertTrue(self.router.allow_migrate('comp_1', 'companies'))
        self.assertTrue(self.router.allow_migrate('default', 'accounts'))
        self.assertFalse(self.router.allow_migrate('comp_1', 'accounts'))

    def test_relation_same_domain_only(self):
        self.assertTrue(self.router.allow_relation(Company, Company))
        self.assertTrue(self.router.allow_relation(User, User))
        self.assertFalse(self.router.allow_relation(Company, User))


class RegistryConsistencyTests(SimpleTestCase):
    """注册清单一致性：新增 app 时 INSTALLED_APPS 与 routing 集合必须同步，漏改会被拦下。

    漏改 routing 集合的后果是静默的：该 app 的模型会被路由到 default 全局库。
    """

    def test_installed_apps_match_router_sets(self):
        from apps.competition.routing import COMPETITION_APPS, GLOBAL_APPS

        installed = {c.label: c.name for c in apps.get_app_configs()}
        competition_installed = {
            label for label, name in installed.items()
            if name.startswith('apps.competition.')
        }
        global_installed = {
            label for label, name in installed.items()
            if name.startswith('apps.global_.')
        }
        self.assertEqual(competition_installed, COMPETITION_APPS)
        self.assertTrue(
            global_installed <= GLOBAL_APPS,
            f'未在 routing.GLOBAL_APPS 登记的全局 app：{sorted(global_installed - GLOBAL_APPS)}',
        )


class AppUrlWiringTests(SimpleTestCase):
    """每个带 urls.py 的已安装 app 都应挂到根路由（防止写了路由没接上、成为死代码）。"""

    def test_urls_modules_wired(self):
        from pathlib import Path

        from django.urls import URLResolver, get_resolver

        included = set()
        for entry in get_resolver().url_patterns:
            if isinstance(entry, URLResolver) and entry.urlconf_module:
                name = getattr(entry.urlconf_module, '__name__', None)
                if name:
                    included.add(name)

        unwired = []
        for config in apps.get_app_configs():
            if not config.name.startswith('apps.'):
                continue
            app_dir = Path(config.path)
            if (app_dir / 'urls.py').exists():
                module = f'{config.name}.urls'
                if module not in included:
                    unwired.append(module)
        self.assertEqual(unwired, [], f'以下 app 的 urls.py 未接入根路由：{unwired}')
