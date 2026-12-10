"""合同类型暴露与合同实例导入；重导入按「类型+名称+参与方+输入」指纹幂等去重。"""

from django.conf import settings

import json

from apps.competition.companies.models import Company
from apps.competition.contracts.fingerprint import contract_fingerprint
from apps.competition.contracts.models import Contract
from apps.global_.packages.models import PackagePlugin
from plugins_runtime import loader

__all__ = ['contract_fingerprint', 'import_contract_instances']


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


def _resolve_company(name: str) -> Company | None:
    """只按名称查找已有公司；导入不自动创建公司。"""
    name = str(name).strip()
    if not name:
        return None
    return Company.objects.filter(name=name).first()


def import_contract_instances(rows, contract_modules, *, user=None):
    """导入合同实例（草稿态），rows 为 contracts.xlsx 解析行。

    幂等：按合同指纹（类型+名称+参与方+输入）跳过已存在的合同（含同包重复行与已软删除记录）。
    """
    errors, created, skipped, skip_notes = [], 0, 0, []
    seen_in_run: set[str] = set()
    for i, row in enumerate(rows, start=2):
        type_key = str(row.get('contractTypeKey') or row.get('contracttypekey') or '').strip()
        entry = contract_modules.get(type_key)
        if entry is None:
            errors.append(f'第 {i} 行：未知合同类型 {type_key}')
            continue
        module = entry['module']

        parties_raw = row.get('partiesJSON') or row.get('partiesjson') or '[]'
        inputs_raw = row.get('inputsJSON') or row.get('inputsjson') or '{}'
        try:
            parties = json.loads(parties_raw) if isinstance(parties_raw, str) else parties_raw
            inputs = json.loads(inputs_raw) if isinstance(inputs_raw, str) else inputs_raw
        except (TypeError, ValueError) as exc:
            errors.append(f'第 {i} 行：JSON 解析失败（{exc}）')
            continue

        known_roles = {p['role'] for p in module.PARTY_ROLES}
        known_inputs = {s['key'] for s in module.INPUT_SCHEMA}
        row_errors = []
        party_entries = []
        for order, p in enumerate(parties or []):
            role = p.get('role')
            if role not in known_roles:
                row_errors.append(f'未知参与方角色 {role}')
                continue
            company_name = p.get('companyName') or p.get('company') or ''
            company = _resolve_company(company_name)
            if company is None:
                row_errors.append(f'公司不存在：{company_name or "（空）"}')
                continue
            party_entries.append({'role': role, 'companyId': company.id,
                                  'companyName': company.name, 'confirmOrder': order})
        bad_inputs = [k for k in (inputs or {}) if k not in known_inputs]
        if bad_inputs:
            row_errors.append(f'未知输入项：{", ".join(bad_inputs)}')
        else:
            # 合同输入项一律必填（导入同样校验）
            from apps.competition.contracts.engine import _validate_inputs
            row_errors.extend(_validate_inputs(
                module, party_entries, inputs or {}, require_party_roles=False))

        if row_errors:
            errors.append(f'第 {i} 行：' + '；'.join(row_errors))
            continue

        name = str(row.get('name') or '')[:200]
        fiscal_year_no = row.get('fiscalYear') or row.get('fiscalyear')
        fiscal_year = None
        if fiscal_year_no not in (None, ''):
            from apps.competition.fiscal.models import FiscalYear
            fiscal_year = FiscalYear.objects.filter(year=int(fiscal_year_no)).first()

        fingerprint = contract_fingerprint(
            type_key, name, party_entries, inputs or {}, fiscal_year=fiscal_year_no)
        # 兼容旧包/旧数据：旧指纹不含财年，命中任一都视为已存在
        legacy_fingerprint = contract_fingerprint(
            type_key, name, party_entries, inputs or {})
        if fingerprint in seen_in_run or Contract.objects.filter(
                import_fingerprint__in=[fingerprint, legacy_fingerprint]).exists():
            skipped += 1
            skip_notes.append(
                f'contracts：第 {i} 行「{name or type_key}」已存在（重导入去重），已跳过')
            continue
        seen_in_run.add(fingerprint)

        Contract.objects.create(
            contract_type_key=type_key,
            plugin_version=entry.get('version', ''),
            name=name,
            status=Contract.Status.DRAFT,
            parties=party_entries,
            inputs=inputs or {},
            fiscal_year=fiscal_year,
            is_backfill=False,
            import_fingerprint=fingerprint,
            created_by=getattr(user, 'id', 0) or 0,
        )
        created += 1
    return {'created': created, 'skipped': skipped, 'errors': errors,
            'skipNotes': skip_notes}
