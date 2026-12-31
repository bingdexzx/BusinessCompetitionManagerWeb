"""合同类型暴露：按比赛包插件注册表加载合同类型与输入 schema。"""

from django.conf import settings

from apps.global_.packages.models import PackagePlugin
from plugins_runtime import loader

def _plugin_abs_path(file_path: str) -> str:
    from django.core.files.storage import default_storage
    return default_storage.path(file_path)


def _contract_registry(competition, contract_type_key, plugin_version=None):
    qs = (
        PackagePlugin.objects
        .filter(package__competition=competition, kind='CONTRACT', key=contract_type_key)
        .select_related('plugin')
        .order_by('-id')
    )
    if plugin_version:
        qs = qs.filter(version=plugin_version)
    return qs.first()


def contract_module_for(contract_type_key: str, plugin_version: str = ''):
    """按 (类型, 版本) 加载合同插件模块（合同实例锁定执行时的插件版本）。"""
    from apps.common.context import get_competition_id
    from apps.global_.competitions.models import Competition

    competition = Competition.objects.get(pk=get_competition_id())
    link = _contract_registry(competition, contract_type_key, plugin_version)
    if link is None:
        raise ValueError(f'未注册的合同类型：{contract_type_key} {plugin_version}')
    module, problems = loader.load_plugin(_plugin_abs_path(link.plugin.file_path))
    if problems:
        raise ValueError('插件加载失败：' + '；'.join(problems))
    module._registered_contract_version = link.version
    return module


def contract_types_for_competition(competition) -> list:
    """合同类型列表（含 inputSchema）。

    每个类型都要读插件文件 + AST 扫描 + exec，开销大；按「比赛包版本指纹」（数量 + 最大 id）缓存，
    导包后指纹变化 → key 变化 → 立即生效。
    """
    from django.db.models import Count, Max

    from apps.common.cache import remember

    stats = (PackagePlugin.objects
             .filter(package__competition=competition, kind='CONTRACT')
             .aggregate(count=Count('id'), latest=Max('id')))
    fingerprint = (stats['count'] or 0, stats['latest'] or 0)
    return remember(
        'contract-types', (competition.pk, *fingerprint),
        lambda: _build_contract_types(competition),
        timeout=settings.CACHE_TTL_CONTRACT_TYPES)


def _build_contract_types(competition) -> list:
    links = (
        PackagePlugin.objects
        .filter(package__competition=competition, kind='CONTRACT')
        .select_related('plugin')
        .order_by('key', '-id')
    )
    seen, out = set(), []
    for link in links:
        if link.key in seen:
            continue
        seen.add(link.key)
        module, problems = loader.load_plugin(_plugin_abs_path(link.plugin.file_path))
        if problems:
            out.append({'key': link.key, 'name': link.key, 'version': link.version,
                        'errors': problems})
            continue
        out.append({
            'key': module.CONTRACT_KEY,
            'name': module.CONTRACT_NAME,
            'version': link.version,
            'numberPrefix': getattr(module, 'NUMBER_PREFIX', module.CONTRACT_KEY[:2].upper()),
            'partyRoles': module.PARTY_ROLES,
            'inputSchema': module.INPUT_SCHEMA,
        })
    return out
