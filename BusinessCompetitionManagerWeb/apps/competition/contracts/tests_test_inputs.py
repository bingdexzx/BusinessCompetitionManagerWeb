"""测试输入项插件：每个只含一个输入项、apply 无效果。

这些插件由 ``scripts/make_test_input_plugins.py`` 生成，用来在界面上逐项验证输入渲染与校验；
这里在临时目录生成它们，并断言「都能被加载、接口合法、无落账效果」。
"""

import importlib.util
from pathlib import Path

from django.test import SimpleTestCase

from apps.common.testing import temporary_dir
from plugins_runtime import loader

REPO_ROOT = Path(__file__).resolve().parents[4]
GENERATOR = REPO_ROOT / 'scripts' / 'make_test_input_plugins.py'


def _generate(root: Path) -> list[Path]:
    """用仓库生成脚本把测试插件写进临时目录，返回生成的插件文件。"""
    spec = importlib.util.spec_from_file_location('bcm_test_input_plugins', GENERATOR)
    assert spec is not None and spec.loader is not None
    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)

    entries = []
    for slug, label, kind, item_label, with_quantity in generator.LIST_ITEMS:
        entries.append(generator.render(slug, label, kind, item_label, with_quantity))
    for slug, label, kind in generator.REF_ITEMS:
        entries.append(generator.render(slug, label, kind))
    for slug, label, kind in generator.SCALAR_ITEMS:
        entries.append(generator.render(slug, label, kind))

    files = []
    for key, source in entries:
        path = root / key / '1.0.0' / f'contract_{key}.py'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding='utf-8')
        files.append(path)
    return sorted(files)


class TestInputPluginsTests(SimpleTestCase):
    def test_generated_plugins_exist(self):
        with temporary_dir('bcm_testinput_') as root:
            files = _generate(root)
            self.assertGreaterEqual(len(files), 29, f'只找到 {len(files)} 个测试插件')

    def test_each_plugin_has_single_input_and_no_effect(self):
        with temporary_dir('bcm_testinput_') as root:
            for path in _generate(root):
                module, problems = loader.load_plugin(path)
                self.assertEqual(problems, [], path)
                self.assertEqual(loader.validate_contract_plugin(module), [], path)
                self.assertEqual(len(module.INPUT_SCHEMA), 1, f'{path} 应只含一个输入项')
                self.assertEqual(module.apply(None), [], f'{path} 不应产生效果')
                self.assertEqual(module.check(None), [], f'{path} 不应有额外限制')
                self.assertTrue(module.CONTRACT_NAME.startswith('测试输入项：'), module.CONTRACT_NAME)
