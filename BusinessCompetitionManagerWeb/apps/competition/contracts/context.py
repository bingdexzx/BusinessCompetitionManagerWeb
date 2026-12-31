"""合同执行上下文：地图/区域/基础数据读取、上下文构建、插件调用与检查/执行包装。"""

from django.conf import settings
from django.db import transaction
from django.utils import timezone
import json
import math
import logging
from apps.common import context as ctx
from apps.competition.contracts.audit import write_field_log
from apps.competition.contracts.errors import (
    CheckFailedError, ContractError, ContractPermissionError,
)
from apps.competition.contracts.models import (
    Contract, ContractConfirmation, ContractFieldEffect, ContractModRequest, NumberSequence,
)
from apps.competition.contracts.region_effects import apply_region_effect
from apps.competition.contracts.values import (
    effect_after, ensure_numeric_effect, resolve_effect_company,
)
from apps.competition.fieldlogs.models import FieldLog
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from apps.competition.ledger.models import ContractFreeze
from plugins_runtime import ops
logger = logging.getLogger('apps.competition.contracts.engine')
from .base import (
    load_contract_module,
    party_company_map,
)
from .inputs import (
    enrich_context_inputs,
)

def _read_value(company, field_key, fiscal_year):
    """读字段值：精确财年行（财务报表）→ 最新财年行 → 无财年行（实体信息表）。"""
    if fiscal_year is not None:
        row = CompanyFieldValue.objects.filter(
            company=company, field_key=field_key, fiscal_year=fiscal_year).first()
        if row is not None:
            return row.value
    row = (
        CompanyFieldValue.objects
        .filter(company=company, field_key=field_key, fiscal_year__isnull=False)
        .order_by('-fiscal_year__year')
        .first()
    )
    if row is not None:
        return row.value
    row = CompanyFieldValue.objects.filter(
        company=company, field_key=field_key, fiscal_year__isnull=True).first()
    return row.value if row is not None else 0

def _pick_value(rows, fiscal_year):
    """从预取行中按 ``_read_value`` 的优先级取值：精确财年 → 最新财年 → 无财年行 → 0。"""
    if fiscal_year is not None:
        for row in rows:
            if row.fiscal_year_id == fiscal_year.id:
                return row.value
    fiscal_rows = [row for row in rows if row.fiscal_year_id is not None]
    if fiscal_rows:
        return max(fiscal_rows, key=lambda row: row.fiscal_year.year).value
    for row in rows:
        if row.fiscal_year_id is None:
            return row.value
    return 0

def _basis_value(company, field_key, basis):
    """效果计算基准值：补录用所补录财年末快照（basis），非补录直接读当前值。"""
    if basis is None:
        return _read_value(company, field_key, None)
    snap = basis.get(company.id) or {}
    return snap.get(field_key, 0)

def node_maps() -> dict:
    """地图节点索引：``{'region': {节点→区域名}, 'city': {节点→城市名}}``。

    一次查询同时给合同插件提供 ctx.region_of / ctx.city_of 的数据源。
    """
    from apps.competition.basedata.models import MapNode

    regions, cities = {}, {}
    for node_id, name, region, city, type_name in MapNode.objects.values_list(
            'id', 'name', 'region', 'city', 'node_type__name'):
        region_name = (region or '').strip()
        city_name = (city or '').strip()
        # 城市点位节点就是城市本体：没有显式 city 时归自己
        if not city_name and type_name == '城市点位' and name:
            city_name = str(name).strip()
        keys = [f'#{node_id}']
        if name:
            keys.append(str(name).strip())
        for key in keys:
            if region_name:
                regions[key] = region_name
            if city_name:
                cities[key] = city_name
    return {'region': regions, 'city': cities}

def node_region_map() -> dict:
    """地图节点 → 区域名（合同插件 ctx.region_of 的数据源）。"""
    return node_maps()['region']

def node_city_map() -> dict:
    """地图节点 → 城市名（合同插件 ctx.city_of 的数据源）。"""
    return node_maps()['city']

def basedata_item_details(table: str) -> dict:
    """基础数据表 → ``{名称: 原始字段}``。

    动态类型（materials / parts / products / fuels / tech_nodes 等）直接返回动态
    记录的原始字段（name、code + data）；地图节点、城市和公司仍是专用数据源。
    不再往条目里拼配比、前置科技等关系数据，插件改用 ``ctx.links(...)`` 自行聚合。
    """
    from apps.competition.basedata.models import DataModelType, MapNode

    from apps.competition.basedata import dataschema

    table = str(table or '').strip().lower()
    if table in ('map_nodes', 'cities'):
        qs = MapNode.objects.select_related('node_type').all()
        if table == 'cities':
            qs = qs.filter(node_type__name='城市点位')
        out = {}
        for node in qs:
            out[str(node.name)] = {
                'name': str(node.name),
                'node_type': node.node_type.name if node.node_type_id else '',
                'x': node.x,
                'y': node.y,
                'region': node.region or '',
                'city': node.city or '',
            }
        return out
    if table == 'companies':
        from apps.competition.companies.models import Company

        return {
            str(name): {'name': str(name), 'industry': industry or ''}
            for name, industry in Company.objects.values_list('name', 'industry_key')
        }
    if DataModelType.objects.filter(key=table).exists():
        return dataschema.raw_records_map(table)
    return {}

def basedata_links(table: str, name: str, relation_key=None, direction='both') -> list:
    """动态类型记录的关系（合同插件 ``ctx.links`` 的数据源）。"""
    from apps.competition.basedata import dataschema

    return dataschema.linked_items(table, name, relation_key, direction)

def material_region_prices(regions: dict | None = None) -> dict:
    """原料「按地点价格」→ ``{原料: {区域: 参考价}}``（ctx.material_price 的数据源）。

    动态原料记录的 ``node_prices`` 是 ``{地图节点 ID: 价格}``，这里换算成节点所在区域的参考价：
    同一区域多个城市取算术平均；空价/非数字（<=0）视为未填价；无区域归属的节点跳过。
    """
    from apps.competition.basedata import dataschema

    region_of = regions if regions is not None else node_maps()['region']
    prices = {}
    for record in dataschema.records_by_type_key('materials', with_data=True):
        name, raw = record.name, (record.data or {}).get('node_prices')
        try:
            node_prices = json.loads(raw or '{}')
        except (TypeError, ValueError):
            continue
        if not isinstance(node_prices, dict):
            continue
        by_region = {}
        for node_id, value in node_prices.items():
            region = region_of.get(f'#{str(node_id).strip().lstrip("#")}')
            if not region:
                continue
            try:
                price = float(value)
            except (TypeError, ValueError):
                continue
            if price <= 0:
                continue
            by_region.setdefault(region, []).append(price)
        if by_region:
            prices[str(name or '').strip()] = {
                region: round(sum(values) / len(values), 4)
                for region, values in by_region.items()
            }
    return prices

def company_context_data() -> list:
    """全比赛公司基础信息 + 全部字段历史（合同插件跨公司/历史字段查询的懒加载数据源）。

    每家公司包含 ``id/name/industry/region/regions/status/fields``；``fields`` 为
    ``{字段键: {财年序号|None: 值}}``（``None`` 表示实体字段的无财年行）。
    """
    from apps.competition.companies.models import Company
    from apps.competition.industries.models import CompanyFieldValue
    from apps.competition.regions.services import company_region_names

    companies = list(Company.objects.select_related('region').order_by('id'))
    fields_by_company = {}
    if companies:
        rows = (CompanyFieldValue.objects
                .filter(company_id__in=[company.id for company in companies])
                .select_related('fiscal_year'))
        for row in rows:
            year = row.fiscal_year.year if row.fiscal_year_id is not None else None
            fields_by_company.setdefault(row.company_id, {}).setdefault(
                row.field_key, {})[year] = row.value
    out = []
    for company in companies:
        fields = fields_by_company.get(company.id, {})
        location_value = (fields.get('location') or {}).get(None)
        out.append({
            'id': company.id,
            'name': company.name,
            'industry': company.industry_key or '',
            'region': company.region.name if company.region_id else '',
            'regions': company_region_names(company, location_value=location_value),
            'status': company.status,
            'fields': fields,
        })
    return out

def region_context_data(fiscal_year=None) -> list:
    """全比赛区域基础信息 + 区域字段 + 消费者需求（合同插件区域查询的懒加载数据源）。"""
    from apps.competition.regions.models import (
        ConsumerDemand,
        Region,
        RegionField,
    )
    from apps.competition.regions.services import region_values_map

    definitions = list(RegionField.objects.order_by('id'))
    defaults = {
        field.field_key: field.default_value for field in definitions
    }
    demands = {}
    for demand in ConsumerDemand.objects.all().order_by('region_id', 'id'):
        demands.setdefault(demand.region_id, []).append({
            'productId': demand.product_id,
            'product': demand.product_name or '',
            'quantity': demand.quantity,
        })
    out = []
    for region in Region.objects.all().order_by('id'):
        fields = dict(defaults)
        fields.update(region_values_map(region.id, fiscal_year=fiscal_year))
        out.append({
            'id': region.id,
            'name': region.name,
            'fields': fields,
            'demands': demands.get(region.id, []),
        })
    return out

def build_context(contract: Contract, *, basis=None, module=None):
    """构造插件 ctx：参与方解析、输入参数、公司字段读取，不暴露 ORM。

    批量预取（消 N+1）：产业字段全表一次、参与方公司字段值一次；取值优先级同 ``_read_value``。
    跨公司目录/历史字段、区域字段与消费者需求通过懒加载数据源按需读取。
    """
    from plugins_runtime.api import ContractContext
    from apps.competition.regions.services import company_region_names
    from apps.competition.industries.services import company_industry_field_map

    companies = party_company_map(contract)
    fiscal_year = contract.fiscal_year
    field_keys = set()

    rows_by_key = {}
    if companies:
        for row in (CompanyFieldValue.objects
                    .filter(company__in=list(companies.values()))
                    .select_related('fiscal_year')):
            rows_by_key.setdefault((row.company_id, row.field_key), []).append(row)

    keys_by_company = {}
    for company_id, key in rows_by_key:
        keys_by_company.setdefault(company_id, set()).add(key)

    fields = {}
    field_years = {}
    for role, company in companies.items():
        definitions = company_industry_field_map(company)
        keys = set(definitions)
        if not keys:
            keys = set(keys_by_company.get(company.id, set()))
        field_keys.update(keys)
        for key in keys:
            entries = {}
            for row in rows_by_key.get((company.id, key), []):
                year = row.fiscal_year.year if row.fiscal_year_id is not None else None
                entries[year] = row.value
            field_years[(role, key)] = entries
            if basis is not None:
                fields[(role, key)] = _basis_value(company, key, basis)
            else:
                fields[(role, key)] = _pick_value(
                    rows_by_key.get((company.id, key), []), fiscal_year)

    company_meta = {}
    for role, company in companies.items():
        location_rows = rows_by_key.get((company.id, 'location')) or []
        location_value = (
            _pick_value(location_rows, fiscal_year) if location_rows else None
        )
        company_meta[role] = {
            'id': company.id,
            'name': company.name,
            'industry': company.industry_key or '',
            'region': company.region.name if company.region_id else '',
            'regions': company_region_names(
                company, location_value=location_value),
            'status': company.status,
        }

    raw_inputs = contract.inputs or {}
    if module is None:
        try:
            module = load_contract_module(contract)
        except Exception:  # noqa: BLE001 —— 上下文构造不因插件缓存缺失而丢失旧能力
            logger.debug('合同插件未加载，输入项按原值注入', exc_info=True)
            module = None
    context_inputs = (
        enrich_context_inputs(module, raw_inputs)
        if module is not None else raw_inputs
    )
    maps = node_maps()
    return ContractContext(
        parties={role: company.name for role, company in companies.items()},
        inputs=context_inputs,
        fields=fields,
        industries={role: company.industry_key for role, company in companies.items()},
        # 城市节点 → 区域名 / 任意节点 → 城市：插件据此把导入的数据换成区域或城市
        node_regions=maps['region'],
        node_cities=maps['city'],
        # 原料按地点价格 → 区域参考价：原料采购类插件用 ctx.material_price 查价
        material_prices=material_region_prices(maps['region']),
        # 基础数据条目的数值（价格/容量/用工数/前置科技…）：ctx.item_detail 按需查询
        item_detail_provider=basedata_item_details,
        links_provider=basedata_links,
        fiscal_year=fiscal_year.year if fiscal_year else None,
        is_backfill=bool(contract.is_backfill),
        contract_meta={
            'id': contract.id,
            'name': contract.name,
            'contract_type': contract.contract_type_key,
            'plugin_version': contract.plugin_version,
            'number': contract.unified_number,
            'round': contract.round_no,
            'status': contract.status,
            'is_backfill': bool(contract.is_backfill),
            'fiscal_year': fiscal_year.year if fiscal_year else None,
        },
        field_years=field_years,
        company_meta=company_meta,
        field_keys=sorted(field_keys),
        company_provider=company_context_data,
        region_provider=lambda: region_context_data(fiscal_year=contract.fiscal_year),
    )

def _call_plugin(fn, context, label: str):
    """调用插件函数：任何异常都转成业务错误，避免以 500 形式冒出去。"""
    try:
        return fn(context)
    except ContractError:
        raise
    except Exception as exc:  # noqa: BLE001 —— 插件异常统一转业务错误
        raise ContractError(
            f'合同插件执行失败（{label}）：{type(exc).__name__}: {exc}') from exc

def run_check_ex(module, contract: Contract, *, basis=None) -> tuple:
    """运行 check 并附带**检查依据快照**（当时字段值，供账本重演替换展示）。"""
    context = build_context(contract, basis=basis, module=module)
    problems = _call_plugin(module.check, context, 'check')
    problems = [str(p) for p in (problems or [])]
    snapshot = {}
    used_fields = getattr(context, '_used_fields', None)
    for (role, field), value in getattr(context, '_fields', {}).items():
        # 只留本次 check 真正读取过的字段，避免把产业全部字段带进检查依据。
        if used_fields is not None and (role, field) not in used_fields:
            continue
        snapshot.setdefault(role, {})[field] = value
    return problems, snapshot

def record_check(contract: Contract, checkpoint: str, problems: list, *, user=None,
                 round_no=None, basis=None, role_companies=None):
    """检查结果落库留痕（append-only，界面按轮次回放当时的检查内容）。

    round_no 可显式指定（回滚后补记失败留痕时与合同轮次不同）。
    """
    from apps.competition.contracts.models import ContractCheck

    return ContractCheck.objects.create(
        contract=contract,
        round_no=contract.round_no if round_no is None else round_no,
        checkpoint=checkpoint,
        problems=list(problems or []),
        passed=not problems,
        basis=basis or {},
        role_companies=role_companies or {p['role']: p.get('companyId') for p in contract.parties},
        checked_by=getattr(user, 'id', None),
        checked_by_username=getattr(user, 'username', ''),
    )

def run_apply(module, contract: Contract, *, basis=None) -> list:
    context = build_context(contract, basis=basis, module=module)
    effects = _call_plugin(module.apply, context, 'apply') or []
    return list(effects)
