"""合同插件试跑（dry-run）：用比赛里的真实公司字段构造上下文跑 check/apply，不写库。

用途：比赛包作者/运营在启用合同类型前，先确认 check 会不会误报、apply 会产出哪些效果。
"""

import logging

from apps.competition.contracts import engine
from apps.competition.contracts.errors import ContractError
from apps.competition.contracts.services import contract_module_for
from apps.competition.industries.models import CompanyFieldValue
from plugins_runtime.api import ContractContext

logger = logging.getLogger(__name__)


def _synthesize_inputs(schema, provided: dict | None) -> dict:
    """按 INPUT_SCHEMA 造一组可用输入（调用方给了就用调用方的）。"""
    provided = provided or {}
    values = {}
    for item in schema or []:
        key = item.get('key')
        if key in provided:
            values[key] = provided[key]
            continue
        field_type = str(item.get('type') or 'TEXT').upper()
        if field_type.startswith('LIST'):
            sample = _sample_selection(item.get('type')) or {
                'id': 0, 'name': '试跑',
            }
            sample_row = {**sample, 'quantity': 1}
            values[key] = [sample_row]
            continue
        if field_type.startswith('NUMBER'):
            minimum = item.get('min')
            values[key] = minimum if isinstance(minimum, (int, float)) else 1
        elif field_type.startswith('BOOL'):
            values[key] = True
        elif field_type.startswith('REF'):
            values[key] = _sample_selection(item.get('type')) or {
                'id': 0, 'name': '试跑',
            }
        else:
            values[key] = '试跑'
    return values


def _sample_selection(raw_type) -> dict | None:
    """给 REF/LIST 输入挑一个真实存在的条目 ``{id, name}``。"""
    table = str(raw_type or '').split(':', 1)[-1].strip().lower()
    if not table:
        table = 'materials'
    try:
        if table in ('map_nodes', 'cities'):
            from apps.competition.basedata.models import MapNode

            qs = MapNode.objects.order_by('id')
            if table == 'cities':
                qs = qs.filter(node_type__name='城市点位')
            node = qs.first()
            return {'id': node.pk, 'name': node.name} if node else None
        if table == 'companies':
            from apps.competition.companies.models import Company

            company = Company.objects.order_by('id').first()
            return {'id': company.pk, 'name': company.name} if company else None
        if table == 'regions':
            from apps.competition.regions.models import Region

            region = Region.objects.order_by('id').first()
            return {'id': region.pk, 'name': region.name} if region else None
        from apps.competition.basedata.models import DataModelType

        if DataModelType.objects.filter(key=table).exists():
            from apps.competition.basedata import dataschema

            record = dataschema.records_by_type_key(table).first()
            return {'id': record.pk, 'name': record.name} if record else None
        return None
    except Exception:
        logger.debug('试跑样例值获取失败', exc_info=True)
        return None


def _company_field_values(companies) -> tuple:
    """取公司字段值：优先无财年行，其次最新财年行（与引擎取数口径一致）。"""
    from apps.competition.industries.services import company_industry_field_map

    rows = (CompanyFieldValue.objects
            .filter(company_id__in=[c.id for c in companies])
            .select_related('fiscal_year'))
    buckets = {}
    for row in rows:
        buckets.setdefault((row.company_id, row.field_key), []).append(row)

    values = {}
    all_keys = set()
    for company in companies:
        snapshot = {}
        definitions = company_industry_field_map(company)
        keys = set(definitions)
        if not keys:
            keys = {
                key for (company_id, key) in buckets if company_id == company.id
            }
        all_keys.update(keys)
        for key in keys:
            candidates = buckets.get((company.id, key), [])
            if not candidates:
                continue
            base = [r for r in candidates if r.fiscal_year_id is None]
            if base:
                snapshot[key] = base[0].value
            else:
                latest = max(candidates, key=lambda r: (r.fiscal_year.year if r.fiscal_year else 0))
                snapshot[key] = latest.value
        values[company.id] = snapshot
    return values, all_keys


def dry_run_contract_plugin(*, contract_type_key: str, plugin_version: str = '',
                            inputs: dict | None = None,
                            company_ids: list | None = None) -> dict:
    """跑一次 check/apply 并回报结果；任何插件异常都转成可读信息，不抛 500。"""
    from apps.competition.companies.models import Company

    try:
        module = contract_module_for(contract_type_key, plugin_version)
    except Exception as exc:
        raise ContractError(
            f'合同类型 {contract_type_key} 未在本比赛启用（{type(exc).__name__}: {exc}）') from exc
    if module is None:
        raise ContractError(f'合同类型 {contract_type_key} 未在本比赛启用')

    roles = list(getattr(module, 'PARTY_ROLES', []) or [])
    schema = list(getattr(module, 'INPUT_SCHEMA', []) or [])
    run_inputs = _synthesize_inputs(schema, inputs)

    if company_ids:
        companies = list(Company.objects.filter(pk__in=company_ids))
    else:
        needed = max(len(roles), 1)
        companies = list(Company.objects.order_by('id')[:needed])
    if not companies:
        raise ContractError('本比赛还没有公司，无法试跑')

    fields, all_field_keys = _company_field_values(companies)
    party_fields, industries, parties = {}, {}, {}
    for index, role in enumerate(roles):
        if not companies:
            break
        company = companies[min(index, len(companies) - 1)]
        parties[role.get('role')] = company.name
        industries[role.get('role')] = company.industry_key
        for key, value in (fields.get(company.id) or {}).items():
            party_fields[(role.get('role'), key)] = value

    from apps.competition.contracts.engine import node_maps
    from apps.competition.fiscal.models import FiscalYear

    node_maps = node_maps()
    fiscal_year = (
        FiscalYear.objects.filter(status=FiscalYear.Status.OPEN)
        .order_by('-year').first()
        or FiscalYear.objects.order_by('-year').first()
    )
    field_keys = sorted(all_field_keys)
    context_inputs = engine.enrich_context_inputs(module, run_inputs)
    context = ContractContext(parties=parties, inputs=context_inputs,
                              fields=party_fields, industries=industries,
                              node_regions=node_maps['region'],
                              node_cities=node_maps['city'],
                              material_prices=engine.material_region_prices(
                                  node_maps['region']),
                              item_detail_provider=engine.basedata_item_details,
                              links_provider=engine.basedata_links,
                              fiscal_year=fiscal_year.year if fiscal_year else None,
                              is_backfill=False,
                              contract_meta={
                                  'contract_type': contract_type_key,
                                  'plugin_version': plugin_version,
                                  'is_backfill': False,
                                  'fiscal_year': fiscal_year.year if fiscal_year else None,
                              },
                              field_keys=field_keys,
                              company_provider=engine.company_context_data,
                              region_provider=lambda: engine.region_context_data(
                                  fiscal_year=fiscal_year))

    problems, error = [], ''
    try:
        problems = [str(p) for p in (engine._call_plugin(module.check, context, 'check') or [])]
    except ContractError as exc:
        error = str(exc)

    effects, warnings = [], []
    if not error:
        try:
            raw_effects = engine._call_plugin(module.apply, context, 'apply') or []
        except ContractError as exc:
            error = str(exc)
            raw_effects = []
        for effect in raw_effects:
            effects.append({
                'company': getattr(effect, 'company', ''),
                'field': getattr(effect, 'field', ''),
                'op': getattr(effect, 'op', ''),
                'value': getattr(effect, 'value', None),
                'region': getattr(effect, 'region', '') or '',
            })
            company_name = parties.get(getattr(effect, 'company', '')) \
                or getattr(effect, 'company', '')
            known = set(field_keys)
            if not getattr(effect, 'region', '') and getattr(effect, 'field', '') not in known:
                warnings.append(
                    f'效果指向未定义字段「{getattr(effect, "field", "")}」'
                    f'（公司 {company_name}），落账会失败')

    return {
        'contractTypeKey': contract_type_key,
        'pluginVersion': plugin_version,
        'parties': parties,
        'inputs': run_inputs,
        'problems': problems,
        'effects': effects,
        'warnings': warnings,
        'error': error,
    }
