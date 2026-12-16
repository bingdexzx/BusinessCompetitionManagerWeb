"""合同引擎：状态机流转、检查、落账与回滚。

主链：create(DRAFT) → submit(check) → 各方按序 confirm → 编号 → 自动 execute → 再次 check → 落账。
修改链：回滚旧落账 → 重检查 → 重执行，驳回回 POSTED；执行 = apply 改写 + check + 落账。
冻结：仅合同修改流程（申请中/修改中）期间冻结参与方公司全部资源，完成或驳回后解冻。
补录：以所补录财年末备份快照为执行基准，落账后非财年定时器字段同步到当前值，
并按目标财年重算公式字段。
"""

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

logger = logging.getLogger(__name__)

__all__ = [
    'CheckFailedError', 'ContractError', 'ContractPermissionError',
    'apply_effects', 'rollback_round',
]


def comp_atomic():
    """比赛库事务：多库架构下事务必须落在比赛库连接上。"""
    return transaction.atomic(using=(ctx.get_competition_alias() or 'default'))


def lock_contract(contract: Contract) -> Contract:
    """取同一张合同的行锁（须在 comp_atomic() 内调用）。

    并发确认 / 重复提交 / 同时执行时，只有持锁请求能改写最新状态，避免「读-判-写」被两个请求同时穿过。
    """
    locked = (type(contract).objects
              .select_for_update()
              .filter(pk=contract.pk, deleted_at__isnull=True)
              .first())
    if locked is None:
        raise ContractError('合同不存在或已删除')
    return locked


def run_locked(contract: Contract, fn):
    """在比赛库事务内锁住合同行后执行 fn(locked)，并把最新状态回写到传入对象。

    检查失败留痕（record_check）与业务变更同事务会一起回滚：CheckFailedError 携带
    ``check_record`` 载荷时，在本事务回滚后用新事务补记，保证 append-only 账本不丢失败留痕。
    """
    try:
        with comp_atomic():
            locked = lock_contract(contract)
            result = fn(locked)
            contract.refresh_from_db()
            return result
    except CheckFailedError as exc:
        payload = getattr(exc, 'check_record', None)
        if payload:
            try:
                with comp_atomic():
                    record_check(**payload)
            except Exception:  # noqa: BLE001 —— 留痕失败不掩盖原始业务错误
                logger.exception('检查失败留痕补记失败 contract=%s', contract.pk)
        raise


def load_contract_module(contract: Contract):
    """按合同锁定的插件版本加载合同类型插件。"""
    from apps.competition.contracts.services import contract_module_for
    return contract_module_for(contract.contract_type_key, contract.plugin_version)


def party_company_map(contract: Contract) -> dict:
    """参与方角色 → 公司（一次批量查询，保持 parties 顺序）。"""
    from apps.competition.companies.models import Company

    ids = [p.get('companyId') for p in contract.parties if p.get('companyId')]
    companies = {
        c.id: c
        for c in Company.objects.filter(pk__in=ids).select_related('region')
    } if ids else {}
    out = {}
    for p in contract.parties:
        company = companies.get(p.get('companyId'))
        if company is not None:
            out[p['role']] = company
    return out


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
    for (role, field), value in getattr(context, '_fields', {}).items():
        snapshot.setdefault(role, {})[field] = value
    return problems, snapshot


def record_check(contract: Contract, checkpoint: str, problems: list, *, user=None,
                 round_no=None, basis=None):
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
        checked_by=getattr(user, 'id', None),
        checked_by_username=getattr(user, 'username', ''),
    )


def run_apply(module, contract: Contract, *, basis=None) -> list:
    context = build_context(contract, basis=basis, module=module)
    effects = _call_plugin(module.apply, context, 'apply') or []
    return list(effects)


# 兼容别名（tests_engine 引用）：算子计算统一在 contracts.values.effect_after
_effect_after = effect_after


def _write_value(company, field_key, value, fiscal_year):
    """写字段值：财报写财年行、实体信息表写无财年行（version+1 供前端 CAS）；fiscal_year=None 时财报取最新财年行。"""
    from apps.competition.industries.services import company_industry_field_map

    definition = company_industry_field_map(
        company, IndustryField.objects.filter(field_key=field_key)
    ).get(field_key)
    if definition and definition.data_table == IndustryField.DataTable.FINANCE:
        if fiscal_year is not None:
            target_fy = fiscal_year
        else:
            latest = (
                CompanyFieldValue.objects
                .filter(company=company, field_key=field_key, fiscal_year__isnull=False)
                .order_by('-fiscal_year__year')
                .first()
            )
            target_fy = latest.fiscal_year if latest else None
    else:
        target_fy = None
    row, _created = CompanyFieldValue.objects.get_or_create(
        company=company, field_key=field_key, fiscal_year=target_fy,
        defaults={'value': value, 'version': 1},
    )
    if not _created:
        row.value = value
        row.version += 1
        row.save(update_fields=['value', 'version', 'updated_at'])
    return row


def _lock_company_field_rows(company_ids):
    """锁住涉及公司已存在的字段行（select_for_update），串行化并发落账/回滚的读-改-写。

    仅在比赛库事务内加锁：引擎的落账/回滚都在调用方事务内执行；
    单测直接调用时无事务可锁，跳过（不存在的行由唯一约束兜底）。
    """
    if not company_ids:
        return
    alias = ctx.get_competition_alias() or 'default'
    if not transaction.get_connection(alias).in_atomic_block:
        return
    list(CompanyFieldValue.objects.filter(
        company_id__in=company_ids).select_for_update())


def apply_effects(contract: Contract, effects, *, source, operator, basis=None):
    """落账：单事务内读当前值 → 计算后值 → 写字段值 + 不可变审计 + 字段日志。

    区域字段（``effect.region`` 非空）先校验公司所属区域再落账。
    补录（``basis`` 非空）：同一合同内多个效果按内存叠加；标记为财年定时器的实体字段（产能/开采上限等）
    只写历史审计、不回写当前值，避免污染当前财年（当前值可能已由 FY 定时器按配置改过）。
    """
    companies = party_company_map(contract)
    fiscal_year = contract.fiscal_year
    effects = list(effects)
    from apps.competition.industries.services import company_industry_field_map

    definitions_by_company = {}

    def definition_for(company, field_key):
        if company.id not in definitions_by_company:
            definitions_by_company[company.id] = company_industry_field_map(
                company, IndustryField.objects.all())
        return definitions_by_company[company.id].get(field_key)

    # 锁住涉及公司的全部字段行：两份合同并发落账同一 (公司, 字段) 的裸读-改-写会丢失更新
    # （手工写入与股票结算均有 CAS/行锁，合同路径此前缺失）。不存在的行由唯一约束兜底。
    _lock_company_field_rows({
        company.id for company in companies.values() if company is not None
    })

    overrides = {}
    for effect in effects:
        if getattr(effect, 'region', ''):
            apply_region_effect(
                contract, effect, companies, source=source, operator=operator)
            continue
        company = resolve_effect_company(effect, companies)
        definition = definition_for(company, effect.field)
        ensure_numeric_effect(
            definition.field_type if definition else '',
            effect.op, effect.value,
            definition.name if definition else effect.field,
        )
        key = (company.id, effect.field)
        if basis is not None:
            before = overrides[key] if key in overrides else _basis_value(
                company, effect.field, basis)
        else:
            before = _read_value(company, effect.field, fiscal_year)
        after = effect_after(before, effect.op, effect.value)

        if basis is not None:
            overrides[key] = after
            skip_timer_entity = bool(
                definition
                and definition.data_table == IndustryField.DataTable.ENTITY
                and definition.timer_enabled
            )
            if not skip_timer_entity:
                _write_value(company, effect.field, after, fiscal_year)
        else:
            _write_value(company, effect.field, after, fiscal_year)

        ContractFieldEffect.objects.create(
            contract=contract, company=company, field_key=effect.field,
            op=effect.op, value_raw=effect.value,
            before_raw=before, after_raw=after, round_no=contract.round_no,
        )
        write_field_log(
            company=company, field_key=effect.field, op=effect.op,
            before=before, after=after, source=source, contract=contract,
            round_no=contract.round_no, operator=operator,
        )
    if any(not getattr(effect, 'region', '') for effect in effects):
        _notify_companies_changed(ctx.get_competition_id(), reason='contract')
    if any(getattr(effect, 'region', '') for effect in effects):
        from apps.common.broadcast import emit_resource_changed_after_commit

        emit_resource_changed_after_commit(
            ctx.get_competition_id(), 'regions', 'updated',
            {'reason': 'contract'})


def rollback_round(contract: Contract, *, operator, round_no=None):
    """回滚旧落账 = 按效果审计逆序重放（修改 = 回滚 + 重做）。

    算子语义在 ``plugins_runtime.ops``：数值走算术逆；容器字段 ``ADD``/``SUB`` 走
    运算/补偿逆（不恢复整字段快照）；``SET`` 对字典按键级补偿，其余恢复落账前快照。
    """
    fiscal_year = contract.fiscal_year
    target_round = contract.round_no if round_no is None else round_no
    effects = list(contract.effects.filter(round_no=target_round).order_by('-created_at', '-id'))
    from apps.competition.regions.services import read_region_value, write_region_value
    from apps.competition.industries.services import company_industry_field_map

    # 其他合同的修改冻结期间禁止回滚改写字段（本合同自己的冻结除外——修改重落账流程需要）
    _rollback_company_ids = {
        effect.company_id for effect in effects
        if effect.company_id and not effect.region_id
    }
    if _rollback_company_ids:
        expire_stale_freezes()
        blocker = (
            ContractFreeze.objects
            .filter(company_id__in=_rollback_company_ids, unfrozen_at__isnull=True)
            .exclude(contract=contract)
            .select_related('contract')
            .first()
        )
        if blocker is not None:
            label = blocker.contract.unified_number or blocker.contract.id
            raise ContractError(
                f'其他合同正在修改（合同 {label}），资源冻结中，不能回滚本合同')
        # 行锁：与 apply_effects 同口径，防并发落账/回滚丢失更新
        _lock_company_field_rows(_rollback_company_ids)

    definitions_by_company = {}

    def definition_for(company, field_key):
        if company.id not in definitions_by_company:
            definitions_by_company[company.id] = company_industry_field_map(
                company, IndustryField.objects.all())
        return definitions_by_company[company.id].get(field_key)

    for effect in effects:
        from apps.competition.companies.models import Company
        company = Company.objects.filter(pk=effect.company_id).first()
        if effect.region_id:
            # 区域字段效果：回滚区域值（ADD/SUB 走运算逆；SET 字典按键级、其余恢复快照）
            region = effect.region
            if region is None:
                continue
            before = read_region_value(
                region.id, effect.field_key, fiscal_year=fiscal_year)
            after, inverse_op = ops.inverse_apply(
                before, effect.op, effect.value_raw, effect.before_raw,
                effect.after_raw)
            write_region_value(
                region.id, effect.field_key, after, fiscal_year=fiscal_year)
            write_field_log(
                company=company, region=region, field_key=effect.field_key, op=inverse_op,
                before=before, after=after, source=FieldLog.Source.CONTRACT_ROLLBACK,
                contract=contract, round_no=target_round, operator=operator,
                fiscal_year=fiscal_year,
            )
            continue
        if company is None:
            continue
        # 与 apply_effects 的 skip_timer_entity 同口径：补录合同的财年定时器实体字段
        # 落账时只写审计、不回写当前值，回滚同样不能逆写当前值
        definition = definition_for(company, effect.field_key)
        if (contract.is_backfill and definition is not None
                and definition.data_table == IndustryField.DataTable.ENTITY
                and definition.timer_enabled):
            continue
        before = _read_value(company, effect.field_key, fiscal_year)
        after, inverse_op = ops.inverse_apply(
            before, effect.op, effect.value_raw, effect.before_raw,
            effect.after_raw)
        _write_value(company, effect.field_key, after, fiscal_year)
        write_field_log(
            company=company, field_key=effect.field_key, op=inverse_op,
            before=before, after=after, source=FieldLog.Source.CONTRACT_ROLLBACK,
            contract=contract, round_no=target_round, operator=operator,
        )

    # 回滚同样要重算公式（含补录目标财年），且补录需要同步刷新该财年快照。
    changed_fields = {}
    recompute_contract_companies(
        contract, operator=operator, log_source=FieldLog.Source.CONTRACT_ROLLBACK,
        changed_fields=changed_fields, round_no=target_round)
    if contract.is_backfill:
        _refresh_backfill_snapshots(
            contract, round_no=target_round, changed_fields=changed_fields)
    if any(effect.region_id is None for effect in effects):
        _notify_companies_changed(ctx.get_competition_id(), reason='contract')
    if any(effect.region_id is not None for effect in effects):
        from apps.common.broadcast import emit_resource_changed_after_commit

        emit_resource_changed_after_commit(
            ctx.get_competition_id(), 'regions', 'updated',
            {'reason': 'contract-rollback'})


def generate_unified_number(contract: Contract, competition) -> str:
    """统一编号：比赛代码-FY财年-5位自增流水（如 49-FY0-00001）。"""
    comp_code = competition.code or str(competition.id)
    fy_part = f'FY{contract.fiscal_year.year}' if contract.fiscal_year_id else 'FY0'
    # 序列键 = 比赛 ID + 财年：比赛代码可被管理员改，用 ID 才不会改一次就重号
    seq_key = f'cid{competition.id}-{fy_part}'
    with comp_atomic():
        seq, _ = NumberSequence.objects.select_for_update().get_or_create(
            key=seq_key, defaults={'last_value': 0})
        seq.last_value += 1
        seq.save(update_fields=['last_value'])
    return f'{comp_code}-{fy_part}-{seq.last_value:05d}'


ALL_FIELDS = '*'  # ContractFreeze.field_key 哨兵：整公司全部资源

# 审批超时：修改申请/补录审核超过该小时数仍未处理即催办
OVERDUE_HOURS = settings.CONTRACT_OVERDUE_HOURS
OVERDUE_STATUSES = ('MOD_APPLYING', 'MOD_REVIEWING', 'BACKFILL_REVIEW')


def is_overdue(contract: Contract, *, now=None) -> bool:
    """待审批单据是否已超过 OVERDUE_HOURS 未处理。"""
    from datetime import timedelta

    if contract.status not in OVERDUE_STATUSES:
        return False
    now = now or timezone.now()
    return contract.updated_at <= now - timedelta(hours=OVERDUE_HOURS)


def notify_overdue(contract: Contract, *, now=None) -> int:
    """给超管与申请方发超时催办；同一单据只催一次（记 overdue_notified_at）。"""
    from apps.competition.messages.services import send_message

    if not is_overdue(contract, now=now):
        return 0
    if contract.overdue_notified_at is not None:
        return 0

    label = contract.unified_number or contract.name or f'合同 #{contract.id}'
    if contract.status == 'MOD_APPLYING':
        kind_label = '修改申请'
    elif contract.status == 'MOD_REVIEWING':
        kind_label = '修改内容审核'
    else:
        kind_label = '补录审核'
    hours = OVERDUE_HOURS

    # 催办超管
    from apps.common.authority import competition_super_admin_ids

    sent = 0
    for uid in competition_super_admin_ids() or []:
        send_message(
            uid, kind='CONTRACT_OVERDUE',
            title=f'合同 {label} 的{kind_label}已超过 {hours} 小时未处理',
            body='请尽快审批；超时不影响系统运行，但会阻塞参与方后续操作。',
            payload={'contractId': contract.id, 'status': contract.status},
        )
        sent += 1

    # 提示申请方：还在排队
    applicant_id = None
    waiting_status = (
        ContractModRequest.Status.SUBMITTED
        if contract.status == 'MOD_REVIEWING'
        else ContractModRequest.Status.APPLYING
    )
    mod = contract.mod_requests.filter(status=waiting_status).first()
    if mod is not None:
        applicant_id = mod.submitted_by if contract.status == 'MOD_REVIEWING' else mod.requested_by
        applicant_id = applicant_id or mod.requested_by
    applicant_id = applicant_id or contract.created_by
    if applicant_id:
        send_message(
            applicant_id, kind='CONTRACT_OVERDUE_WAIT',
            title=f'合同 {label} 的{kind_label}仍在审核中',
            body=f'已超过 {hours} 小时未处理，已提醒超级管理员，请耐心等待。',
            payload={'contractId': contract.id},
        )
        sent += 1

    contract.overdue_notified_at = timezone.now()
    # 只写催办时间：不要动 updated_at，否则单据会看起来「刚更新过」，超时判断与排序都会被带偏
    contract.save(update_fields=['overdue_notified_at'])
    return sent

# 冻结超时：合同修改流程挂住（超管没批也没驳）时，到期自动解冻，避免全公司停摆
FREEZE_TIMEOUT_HOURS = settings.CONTRACT_FREEZE_TIMEOUT_HOURS


def expire_stale_freezes() -> int:
    """把超时未处理的冻结标记为已解冻（写 reason 留痕），返回解冻条数。"""
    from datetime import timedelta

    cutoff = timezone.now() - timedelta(hours=FREEZE_TIMEOUT_HOURS)
    return (ContractFreeze.objects
            .filter(unfrozen_at__isnull=True, frozen_at__lt=cutoff)
            .update(unfrozen_at=timezone.now(),
                    reason=f'修改流程超过 {FREEZE_TIMEOUT_HOURS} 小时未处理，自动解冻'))


def freeze_contract(contract: Contract):
    """合同进入修改流程：冻结参与方公司的全部资源（哨兵 ``field_key='*'``）。

    落账本身不冻结，仅覆盖该合同修改期间；修改完成或驳回由 ``unfreeze_contract`` 解除。
    """
    label = contract.unified_number or contract.id
    companies = {p.get('companyId') for p in contract.parties if p.get('companyId')}
    for company_id in companies:
        ContractFreeze.objects.get_or_create(
            contract=contract, company_id=company_id, field_key=ALL_FIELDS,
            defaults={'reason': f'合同 {label} 修改中，资源冻结'},
        )


def unfreeze_contract(contract: Contract, reason: str = ''):
    now = timezone.now()
    contract.freezes.filter(unfrozen_at__isnull=True).update(unfrozen_at=now, reason=reason[:200])


def assert_field_writable(company_id, field_key):
    """手工/非合同写入路径守卫：公司有合同正在修改时，全部资源禁止修改。

    只要存在未解除的冻结行（``field_key='*'`` 或该字段本身）就说明修改流程进行中。
    """
    expire_stale_freezes()
    freeze = (
        ContractFreeze.objects
        .filter(company_id=company_id, field_key__in=[field_key, ALL_FIELDS],
                unfrozen_at__isnull=True)
        .select_related('contract')
        .first()
    )
    if freeze is not None:
        label = freeze.contract.unified_number or freeze.contract.id
        raise ContractError(
            f'公司有合同正在修改（合同 {label}），资源已冻结，暂不能修改字段 {field_key}'
        )


def _assert_no_active_modification(contract: Contract):
    """其他合同执行守卫：参与方公司有进行中的合同修改时，该合同不能落账。"""
    company_ids = {p.get('companyId') for p in contract.parties if p.get('companyId')}
    if not company_ids:
        return
    expire_stale_freezes()
    blocker = (
        ContractFreeze.objects
        .filter(company_id__in=company_ids, field_key=ALL_FIELDS, unfrozen_at__isnull=True)
        .exclude(contract=contract)
        .select_related('contract')
        .first()
    )
    if blocker is not None:
        label = blocker.contract.unified_number or blocker.contract.id
        raise ContractError(
            f'参与方公司有合同正在修改（合同 {label}），资源冻结中，暂不能执行该合同'
        )


def _competition():
    from apps.global_.competitions.models import Competition
    return Competition.objects.get(pk=ctx.get_competition_id())


def create_contract(*, contract_type_key, plugin_version, name, parties, inputs,
                    user, is_backfill=False, fiscal_year=None):
    """T1：创建合同草稿（参与方与输入满足 inputSchema）。"""
    module = load_contract_module_simple(contract_type_key, plugin_version)
    parties = [dict(p, confirmOrder=i) for i, p in enumerate(parties)]
    problems = _validate_inputs(module, parties, inputs)
    if problems:
        raise ContractError('；'.join(problems))
    if fiscal_year is None and not is_backfill:
        # 默认挂当前进行中的财年（财务报表按财年行记录）
        from apps.competition.fiscal.models import FiscalYear
        fiscal_year = FiscalYear.objects.filter(status=FiscalYear.Status.OPEN).first()
    return Contract.objects.create(
        contract_type_key=contract_type_key,
        plugin_version=plugin_version,
        name=name or '',
        status=Contract.Status.BACKFILL_REVIEW if is_backfill else Contract.Status.DRAFT,
        parties=parties,
        inputs=inputs,
        is_backfill=is_backfill,
        fiscal_year=fiscal_year,
        created_by=user.id,
    )


def load_contract_module_simple(contract_type_key, plugin_version):
    from apps.competition.contracts.services import contract_module_for
    return contract_module_for(contract_type_key, plugin_version)


REF_PREFIX = 'REF'
LIST_PREFIX = 'LIST'


def _selection_table(raw_type) -> str:
    text = str(raw_type or '').strip()
    if ':' not in text:
        return ''
    return text.split(':', 1)[1].strip().lower()


def _selection_id(value) -> int | None:
    """REF 输入值 ``{'id': ...}`` 的条目 ID。"""
    if not isinstance(value, dict):
        return None
    raw = value.get('id')
    if raw is None or isinstance(raw, bool):
        return None
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return None


def _selection_quantity(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _selection_item(table: str, raw_id, cache: dict | None = None):
    """按「表键 + 条目 ID」解析下拉选中项：``{id, name, data}``。

    ``data`` 是该条目当前的原始字段；动态类型不包含关系数据，关系仍用 ctx.links。
    """
    try:
        rid = int(str(raw_id).strip())
    except (TypeError, ValueError):
        return None
    if rid <= 0:
        return None
    table = str(table or '').strip().lower()
    cache_key = (table, rid)
    if cache is not None and cache_key in cache:
        return cache[cache_key]
    try:
        item = _resolve_selection_item(table, rid)
    except RuntimeError:
        # 无比赛库上下文（如单元测试直接调用校验函数）
        logger.debug('合同选择项解析缺少比赛库上下文 table=%s id=%s', table, rid)
        item = None
    except Exception:  # noqa: BLE001 —— 查询失败不能当成“引用存在”
        logger.warning(
            '合同选择项解析失败 table=%s id=%s', table, rid, exc_info=True)
        item = None
    if cache is not None:
        cache[cache_key] = item
    return item


def _resolve_selection_item(table: str, rid: int):
    if table in ('map_nodes', 'cities'):
        from apps.competition.basedata.models import MapNode

        qs = MapNode.objects.select_related('node_type').filter(pk=rid)
        if table == 'cities':
            qs = qs.filter(node_type__name='城市点位')
        node = qs.first()
        if node is None:
            return None
        return {
            'id': node.pk,
            'name': node.name,
            'data': {
                'name': node.name,
                'node_type': node.node_type.name if node.node_type_id else '',
                'x': node.x,
                'y': node.y,
                'region': node.region or '',
                'city': node.city or '',
            },
        }
    if table == 'companies':
        from apps.competition.companies.models import Company

        company = Company.objects.filter(pk=rid).first()
        if company is None:
            return None
        return {
            'id': company.pk,
            'name': company.name,
            'data': {'name': company.name, 'industry': company.industry_key or ''},
        }
    if table == 'regions':
        from apps.competition.regions.models import Region

        region = Region.objects.filter(pk=rid).first()
        if region is None:
            return None
        return {'id': region.pk, 'name': region.name, 'data': {'name': region.name}}

    from apps.competition.basedata import dataschema, dataschema_storage as storage
    from apps.competition.basedata.models import DataModelRecord, DataModelType

    type_obj = DataModelType.objects.filter(key=table).first()
    if type_obj is None:
        return None
    record = (DataModelRecord.objects
              .select_related('type')
              .filter(pk=rid, type=type_obj)
              .first())
    if record is None:
        return None
    storage.attach_record_data([record])
    return {
        'id': record.pk,
        'name': record.name,
        'data': dataschema.raw_record_data(record),
    }


def _validate_ref_input(schema, value) -> list:
    """REF 输入：单个 ``{id, name}``，按 ID 校验条目存在。"""
    label = schema.get('label') or schema.get('key')
    if value is None or value == '' or value == {}:
        return [] if schema.get('optional') else [f'缺少输入项 {label}']
    if not isinstance(value, dict):
        return [f'输入项「{label}」格式不正确']
    rid = _selection_id(value)
    if rid is None:
        return [f'输入项「{label}」缺少有效的条目 ID']
    table = _selection_table(schema.get('type'))
    if not table:
        return [f'输入项「{label}」未配置数据表']
    if _selection_item(table, rid) is None:
        return [f'输入项「{label}」选中的条目不存在']
    return []


def _validate_list_input(schema, value) -> list:
    """LIST 输入：有序行 ``[{id, name, quantity}]``（数量隐含，不再有自定义行字段）。

    ``optional=True`` 的清单允许整项留空；每行数量必须大于 0。
    """
    label = schema.get('label') or schema.get('key')
    if value is None or value == '':
        rows = None
    elif isinstance(value, list):
        rows = value
    else:
        return [f'{label} 格式不正确']
    if not rows:
        return [] if schema.get('optional') else [f'缺少输入项 {label}']
    problems = []
    min_items = schema.get('minItems')
    if min_items is not None and len(rows) < int(min_items):
        problems.append(f'{label} 至少需要 {min_items} 行')
    table = _selection_table(schema.get('type'))
    if not table:
        problems.append(f'{label} 未配置数据表')
        return problems
    item_label = schema.get('itemLabel') or '条目'
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            problems.append(f'{label} 第 {index} 行格式不正确')
            continue
        rid = _selection_id(row)
        if rid is None:
            problems.append(f'{label} 第 {index} 行缺少{item_label}')
            continue
        quantity = _selection_quantity(row.get('quantity'))
        if quantity is None:
            problems.append(f'{label} 第 {index} 行缺少或填写了错误的数量')
        elif quantity <= 0:
            problems.append(f'{label} 第 {index} 行的数量必须大于 0')
        if _selection_item(table, rid) is None:
            selected_name = row.get('name') or rid
            problems.append(
                f'{label} 第 {index} 行的{item_label}「{selected_name}」不存在')
    return problems


def enrich_context_inputs(module, inputs) -> dict:
    """把合同输入中的选中项解析成插件可直接遍历的富对象。

    - ``REF:<table>``：``{id, name, data}``
    - ``LIST:<table>``：按提交顺序的 ``[{id, name, quantity, data}]``
    - 其他普通输入原样透传；数据不落库，每次执行按当前数据模型解析。
    """
    raw_inputs = inputs if isinstance(inputs, dict) else {}
    schema_by_key = {
        str(schema.get('key')): schema
        for schema in (getattr(module, 'INPUT_SCHEMA', []) or [])
        if isinstance(schema, dict) and schema.get('key')
    }
    cache: dict = {}
    result = {}
    for key, value in raw_inputs.items():
        schema = schema_by_key.get(str(key))
        raw_type = str((schema or {}).get('type') or '').upper()
        if raw_type.startswith(REF_PREFIX):
            result[key] = _enrich_ref_value(schema, value, cache)
        elif raw_type.startswith(LIST_PREFIX):
            result[key] = _enrich_list_value(schema, value, cache)
        else:
            result[key] = value
    return result


def _enrich_ref_value(schema, value, cache: dict):
    if not isinstance(value, dict):
        return value
    table = _selection_table(schema.get('type'))
    info = _selection_item(table, _selection_id(value), cache) if table else None
    if info is None:
        item = dict(value)
        item.setdefault('data', {})
        return item
    return {'id': info['id'], 'name': info['name'], 'data': info['data']}


def _enrich_list_value(schema, value, cache: dict):
    if not isinstance(value, list):
        return value
    table = _selection_table(schema.get('type'))
    rows = []
    for row in value:
        if not isinstance(row, dict):
            rows.append(row)
            continue
        info = _selection_item(table, _selection_id(row), cache) if table else None
        enriched = {
            'id': info['id'] if info else row.get('id'),
            'name': info['name'] if info else (row.get('name') or ''),
            'quantity': _selection_quantity(row.get('quantity')),
            'data': info['data'] if info else {},
        }
        rows.append(enriched)
    return rows


def _validate_inputs(module, parties, inputs, *, require_party_roles: bool = True) -> list:
    problems = []
    known_roles = {p['role']: p for p in module.PARTY_ROLES}
    seen_roles = set()
    for p in parties:
        role = p.get('role')
        if role not in known_roles:
            problems.append(f'未知参与方角色 {role}')
        elif role in seen_roles:
            problems.append(f'参与方角色重复 {role}')
        elif not p.get('companyId'):
            problems.append(f'参与方 {role} 缺少公司')
        seen_roles.add(role)
    if require_party_roles:
        for role, spec in known_roles.items():
            if not spec.get('optional') and role not in seen_roles:
                problems.append(
                    f'缺少必选参与方 {spec.get("label") or role}')
    for s in module.INPUT_SCHEMA:
        value = (inputs or {}).get(s['key'])
        raw_type = str(s.get('type') or '').upper()
        if raw_type.startswith(LIST_PREFIX):
            problems.extend(_validate_list_input(s, value))
            continue
        if raw_type.startswith(REF_PREFIX):
            problems.extend(_validate_ref_input(s, value))
            continue
        if isinstance(value, str):
            value = value.strip()
        # 普通输入项沿用原校验；REF/LIST 的选填例外在各自校验函数里处理
        if s.get('type') == 'BOOLEAN':
            if value is None:
                problems.append(f'缺少输入项 {s.get("label") or s["key"]}')
        elif value in (None, '') or value == [] or value == {}:
            problems.append(f'缺少输入项 {s.get("label") or s["key"]}')
        for bound, label, op in (('min', '小于最小值', '<'), ('max', '大于最大值', '>')):
            if s.get(bound) is None:
                continue
            try:
                number = float(value)
                limit = float(s[bound])
            except (TypeError, ValueError):
                continue
            if (op == '<' and number < limit) or (op == '>' and number > limit):
                problems.append(
                    f'{s.get("label") or s["key"]} {label} {s[bound]}')
    return problems


def submit_contract(contract: Contract, *, user):
    """T2：提交草稿（事务内锁合同行，防重复提交）。"""
    return run_locked(contract, lambda c: _submit_contract(c, user=user))


def _submit_contract(contract: Contract, *, user):
    """T2：提交草稿，运行 check()（保证创建即能执行）。"""
    if contract.status != Contract.Status.DRAFT:
        raise ContractError(f'当前状态 {contract.status} 不允许提交')
    module = load_contract_module(contract)
    basis = None
    if contract.is_backfill:
        # 补录检查必须用「所补录财年末备份快照」，不能用当前值（当前值可能已被财年定时器按配置改过）
        basis = _contract_basis(contract)
    problems, check_basis = run_check_ex(module, contract, basis=basis)
    if problems:
        # 失败留痕由 run_locked 在回滚后补记（同事务记录会随回滚丢失）
        exc = CheckFailedError('检查未通过：' + '；'.join(problems))
        exc.check_record = dict(contract=contract, checkpoint='SUBMIT',
                                problems=problems, user=user, basis=check_basis)
        raise exc
    record_check(contract, 'SUBMIT', problems, user=user, basis=check_basis)  # 通过留痕
    contract.status = Contract.Status.PENDING_PARTY
    contract.pending_party_index = 0
    contract.save(update_fields=['status', 'pending_party_index', 'updated_at'])
    _notify_pending_party(contract)
    return contract


def confirm_party(contract: Contract, *, user, party_role=None):
    """T3/T4：参与方按顺序确认（事务内锁合同行，防双击重复确认）。"""
    return run_locked(
        contract, lambda c: _confirm_party(c, user=user, party_role=party_role))


def _confirm_party(contract: Contract, *, user, party_role=None):
    """T3：参与方按顺序确认；T4：确认链完成 → 生成统一编号并自动执行。"""
    if contract.status != Contract.Status.PENDING_PARTY:
        raise ContractError(f'当前状态 {contract.status} 不允许确认')
    index = contract.pending_party_index
    parties = sorted(contract.parties, key=lambda p: p.get('confirmOrder', 0))
    if index >= len(parties):
        raise ContractError('确认链已结束')
    current = parties[index]
    if party_role and party_role != current['role']:
        raise ContractError(f'当前等待 {current["role"]} 确认，不能由 {party_role} 确认')
    # 锁内再校验一次确认权：视图层校验发生在锁外，等待方可能已被并发确认推进到下一位
    from apps.common.authority import can_act_for_company

    if not can_act_for_company(user, current.get('companyId')):
        raise ContractPermissionError('你无权确认当前参与方')

    snapshot = ctx.get_device_snapshot() or {}
    ContractConfirmation.objects.create(
        contract=contract,
        party_role=current['role'],
        company_id=current.get('companyId'),
        confirmed_by=user.id,
        confirmed_by_username=user.username,
        confirmed_at=timezone.now(),
        device_snapshot=snapshot,
        ip=snapshot.get('ip'),
        trace_id=ctx.get_trace_id() or '',
    )
    current['confirmAt'] = timezone.now().isoformat()
    current['confirmedBy'] = user.username
    contract.parties = parties
    contract.pending_party_index = index + 1

    if index + 1 < len(parties):
        contract.status = Contract.Status.PENDING_PARTY
        contract.save(update_fields=['parties', 'pending_party_index', 'status', 'updated_at'])
        _notify_pending_party(contract)
        return contract

    contract.status = Contract.Status.PENDING_EXEC
    contract.save(update_fields=['parties', 'pending_party_index', 'status', 'updated_at'])
    _auto_number_and_execute(contract)
    return contract


def reject_party(contract: Contract, *, user, reason: str = ''):
    """T3'：任一方拒绝确认 → 退回草稿（事务内锁合同行）。"""
    return run_locked(contract, lambda c: _reject_party(c, user=user, reason=reason))


def _reject_party(contract: Contract, *, user, reason: str = ''):
    """任一参与方拒绝确认 → 退回草稿，发起方可修改后重新提交。

    拒绝后清空整条确认链，拒绝人/原因记在参与方 JSON 上（时间线可追溯）。
    """
    from apps.common.authority import can_act_for_company

    if contract.status != Contract.Status.PENDING_PARTY:
        raise ContractError(f'当前状态 {contract.status} 不允许拒绝确认')
    my_parties = [
        p for p in (contract.parties or [])
        if p.get('companyId') and can_act_for_company(user, p.get('companyId'))
    ]
    if not my_parties:
        raise ContractPermissionError('只有参与方公司的成员可以拒绝确认')

    party = my_parties[0]
    parties = [dict(p) for p in (contract.parties or [])]
    for entry in parties:
        entry.pop('confirmAt', None)
        entry.pop('confirmedBy', None)
        if entry.get('role') == party.get('role'):
            entry['rejectedAt'] = timezone.now().isoformat()
            entry['rejectedBy'] = user.username
            entry['rejectReason'] = reason or ''

    contract.parties = parties
    contract.status = Contract.Status.DRAFT
    contract.pending_party_index = 0
    contract.save(update_fields=['parties', 'status', 'pending_party_index', 'updated_at'])

    from apps.competition.messages.services import send_message

    label = contract.unified_number or (contract.name or f'合同 #{contract.id}')
    send_message(
        contract.created_by, kind='CONTRACT_REJECTED',
        title=f'合同 {label} 被拒绝确认',
        body=f'{user.username}（{party.get("role")}）拒绝确认：{reason or "未填写原因"}；'
             f'合同已退回草稿，可修改后重新提交',
        payload={'contractId': contract.id},
    )
    return contract


def update_draft(contract: Contract, *, user, name=None, parties=None, inputs=None):
    """草稿编辑（事务内锁合同行）。"""
    return run_locked(
        contract,
        lambda c: _update_draft(c, user=user, name=name, parties=parties, inputs=inputs))


def _update_draft(contract: Contract, *, user, name=None, parties=None, inputs=None):
    """草稿编辑（拒绝后重提的配套入口）：只有草稿态可改，且校验输入项与参与方。"""
    if contract.status != Contract.Status.DRAFT:
        raise ContractError(f'当前状态 {contract.status} 不允许编辑，只有草稿可以修改')
    module = load_contract_module(contract)
    new_parties = [dict(p, confirmOrder=i) for i, p in enumerate(
        parties if parties is not None else contract.parties or [])]
    for entry in new_parties:
        entry.pop('rejectedAt', None)
        entry.pop('rejectedBy', None)
        entry.pop('rejectReason', None)
    new_inputs = inputs if inputs is not None else (contract.inputs or {})
    problems = _validate_inputs(module, new_parties, new_inputs)
    if problems:
        raise ContractError('；'.join(problems))

    update_fields = ['inputs', 'parties', 'updated_at']
    contract.inputs = new_inputs
    contract.parties = new_parties
    if name is not None:
        contract.name = str(name)[:200]
        update_fields.append('name')
    contract.save(update_fields=update_fields)
    return contract


def _auto_number_and_execute(contract: Contract):
    """编号补完后自动执行（T4/T5/T10）：编号 → 执行 → 再次检查 → 落账。"""
    competition = _competition()
    if not contract.unified_number:
        contract.unified_number = generate_unified_number(contract, competition)
        contract.numbered_at = timezone.now()
        contract.save(update_fields=['unified_number', 'numbered_at', 'updated_at'])
    try:
        execute_and_post(contract)
    except ContractError as exc:
        contract.status = Contract.Status.EXEC_FAILED
        contract.save(update_fields=['status', 'updated_at'])
        from apps.competition.messages.services import send_message
        send_message(
            contract.created_by, kind='CONTRACT_EXEC_FAILED',
            title=f'合同 {contract.unified_number} 自动执行失败',
            body=str(exc), payload={'contractId': contract.id},
        )
        raise


def _assert_backfill_backup(contract: Contract):
    from apps.competition.fiscal.models import FiscalYearBackup

    backup_company_ids = set(
        FiscalYearBackup.objects
        .filter(fiscal_year_id=contract.fiscal_year_id)
        .values_list('company_id', flat=True)
    )
    if not backup_company_ids:
        raise ContractError('缺少财年末备份快照，无法执行补录')
    party_company_ids = {
        int(p.get('companyId')) for p in (contract.parties or [])
        if p.get('companyId')
    }
    missing = party_company_ids - backup_company_ids
    if missing:
        raise ContractError(
            f'财年末备份缺少 {len(missing)} 家参与公司，无法执行补录'
        )


def retry_execute(contract: Contract, *, user):
    """EXEC_FAILED → 重试执行：不重新生成统一编号（编号已存在），重跑 execute_and_post。"""

    def _impl(locked: Contract):
        if locked.status != Contract.Status.EXEC_FAILED:
            raise ContractError(f'当前状态 {locked.status} 不允许重试执行')
        locked.status = Contract.Status.PENDING_EXEC
        locked.save(update_fields=['status', 'updated_at'])
        return execute_and_post(locked, operator=user)

    return run_locked(contract, _impl)


def _execute(contract: Contract, *, operator, source: str, recheck_error: str):
    """执行 = apply 改写 + 再次检查 + 落账（须在调用方事务内执行）。

    ``recheck_error`` 为再次检查未通过时的错误前缀（首落账 / 修改后重落账文案不同）。
    """
    _assert_no_active_modification(contract)
    if contract.is_backfill:
        _assert_backfill_backup(contract)
    if contract.fiscal_year_id is None and not contract.is_backfill:
        # 拷问决策③：创建时无进行中财年的合同，落账时动态挂当前 OPEN 财年
        # （效果写入/字段日志/公式重算全部跟随），避免财务字段落进「最新（可能已关闭）财年行」
        from apps.competition.fiscal.services import current_open_fiscal_year

        posting_fy = current_open_fiscal_year()
        if posting_fy is not None:
            contract.fiscal_year = posting_fy
            contract.save(update_fields=['fiscal_year', 'updated_at'])
    module = load_contract_module(contract)
    basis = None
    if contract.is_backfill and contract.fiscal_year_id:
        basis = _contract_basis(contract)

    effects = run_apply(module, contract, basis=basis)
    contract.status = Contract.Status.EXECUTED
    contract.executed_at = timezone.now()
    contract.save(update_fields=['status', 'executed_at', 'updated_at'])

    problems, check_basis = run_check_ex(module, contract, basis=basis)
    if problems:
        # 失败留痕由 run_locked / execute_and_post 在回滚后补记（同事务记录会随回滚丢失）
        exc = CheckFailedError(recheck_error + '；'.join(problems))
        exc.check_record = dict(contract=contract, checkpoint='RECHECK',
                                problems=problems, user=operator, basis=check_basis)
        raise exc
    record_check(contract, 'RECHECK', problems, user=operator, basis=check_basis)

    # 补录同步基准必须在落账前取：此时目标财年行尚未被本次补录改写。
    sync_bases = (
        _backfill_sync_bases(contract, effects) if contract.is_backfill else None
    )
    region_sync_bases = (
        _backfill_region_sync_bases(contract, effects)
        if contract.is_backfill else None
    )
    apply_effects(contract, effects, source=source, operator=operator, basis=basis)
    if contract.is_backfill:
        _backfill_sync(contract, effects, operator, bases=sync_bases)
        _backfill_region_sync(
            contract, effects, operator, bases=region_sync_bases)
    # 落账即重算公式字段：派生值（如贷款额度=现金×0.5）实时重算；补录按目标财年重算
    changed_fields = {}
    recompute_after_post(
        contract, operator=operator, changed_fields=changed_fields)
    if contract.is_backfill:
        _refresh_backfill_snapshots(contract, changed_fields=changed_fields)

    contract.status = Contract.Status.POSTED
    contract.posted_at = timezone.now()
    contract.save(update_fields=['status', 'posted_at', 'updated_at'])


def execute_and_post(contract: Contract, *, operator=None):
    """PENDING_EXEC → EXECUTED(apply) → 再次检查 → POSTED(落账)；整体一个事务，失败不落半账。"""
    source = FieldLog.Source.CONTRACT_REPOST if contract.round_no else FieldLog.Source.CONTRACT_POST
    operator = operator or _actor(contract)
    original = contract  # 调用方持有的实例：执行完把最新状态同步回去
    try:
        with comp_atomic():
            # 并发/重复点击防护：同一张合同同一时刻只允许一个执行流
            contract = lock_contract(contract)
            if contract.status != Contract.Status.PENDING_EXEC:
                raise ContractError(
                    f'当前状态 {contract.get_status_display()} 不允许执行（可能已落账）')
            _execute(contract, operator=operator, source=source,
                     recheck_error='落账前再次检查未通过：')
    except CheckFailedError as exc:
        # 检查失败 → 整个事务回滚（不落半账）；失败留痕在此补记（回滚会连带撤销库内记录）
        record_check(contract, 'RECHECK', [str(exc)], user=operator)
        raise
    finally:
        original.refresh_from_db()
    return contract


def _actor(contract: Contract):
    from django.contrib.auth import get_user_model
    return get_user_model().objects.filter(pk=contract.created_by).first()


def _backup_basis(contract: Contract):
    from apps.competition.fiscal.models import FiscalYearBackup
    basis = {}
    for backup in FiscalYearBackup.objects.filter(fiscal_year_id=contract.fiscal_year_id):
        basis[backup.company_id] = backup.snapshot or {}
    return basis


def _contract_basis(contract: Contract):
    """补录合同的历史基准（所补录财年末快照）；非补录返回 None。

    同一财年可能有多张已落账补录：快照是财年末原始状态，需按时间顺序重放这些补录效果，
    得到「截至当前」的有效历史基准（否则会重复使用同一份产能）。
    """
    if not (contract.is_backfill and contract.fiscal_year_id):
        return None
    _assert_backfill_backup(contract)
    basis = _backup_basis(contract)
    from django.db.models import F
    prior = (
        ContractFieldEffect.objects
        .filter(
            contract__is_backfill=True,
            contract__fiscal_year_id=contract.fiscal_year_id,
            contract__deleted_at__isnull=True,
            contract__status__in=[
                Contract.Status.POSTED,
                Contract.Status.MOD_APPLYING,
                Contract.Status.MOD_EDITING,
                Contract.Status.MOD_REVIEWING,
            ],
            round_no=F('contract__round_no'),
            region__isnull=True,
        )
        .exclude(contract_id=contract.id)
        .order_by('contract__posted_at', 'contract__id', 'id')
    )
    for effect in prior:
        snap = basis.setdefault(effect.company_id, {})
        current = snap.get(effect.field_key, 0)
        snap[effect.field_key] = effect_after(current, effect.op, effect.value_raw)
    return basis


def _backfill_sync_bases(contract: Contract, effects) -> dict:
    """补录落账前读取「当前数据」基准：优先无财年行，否则取落账前最新财年值。"""
    from apps.competition.industries.services import company_industry_field_map

    companies = party_company_map(contract)
    definitions_by_company = {}

    def definition_for(company, field_key):
        if company.id not in definitions_by_company:
            definitions_by_company[company.id] = company_industry_field_map(
                company, IndustryField.objects.all())
        return definitions_by_company[company.id].get(field_key)

    bases = {}
    for effect in effects:
        if getattr(effect, 'region', ''):
            continue
        company = resolve_effect_company(effect, companies)
        definition = definition_for(company, effect.field)
        if (definition is None or definition.timer_enabled
                or definition.data_table != IndustryField.DataTable.FINANCE):
            continue
        key = (company.id, effect.field)
        if key in bases:
            continue
        row = CompanyFieldValue.objects.filter(
            company=company, field_key=effect.field, fiscal_year__isnull=True,
        ).first()
        bases[key] = row.value if row is not None else _read_value(
            company, effect.field, None)
    return bases


def _backfill_sync(contract: Contract, effects, operator, *, bases=None):
    """补录落账后：非财年定时器字段同步到当前数据（BACKFILL_SYNC）；财年定时器字段不向后同步。"""
    from apps.competition.industries.services import company_industry_field_map

    companies = party_company_map(contract)
    definitions_by_company = {}

    def definition_for(company, field_key):
        if company.id not in definitions_by_company:
            definitions_by_company[company.id] = company_industry_field_map(
                company, IndustryField.objects.all())
        return definitions_by_company[company.id].get(field_key)

    state = dict(bases or {})
    for effect in effects:
        if getattr(effect, 'region', ''):
            continue  # 区域字段不参与财年定时器同步（只影响区域自身的值）
        company = resolve_effect_company(effect, companies)
        definition = definition_for(company, effect.field)
        if (not definition or definition.timer_enabled
                or definition.data_table != IndustryField.DataTable.FINANCE):
            continue
        key = (company.id, effect.field)
        current = (
            state[key] if key in state
            else _read_value(company, effect.field, None)
        )
        after = effect_after(current, effect.op, effect.value)
        _write_base_value(company, effect.field, after)
        state[key] = after
        write_field_log(
            company=company, field_key=effect.field, op=effect.op,
            before=current, after=after, source=FieldLog.Source.BACKFILL_SYNC,
            contract=contract, round_no=contract.round_no, operator=operator,
        )


def _backfill_region_effects(contract, effects):
    """补录中需要同步到当前财年的区域字段效果（公式字段不可由合同修改）。"""
    from apps.competition.contracts.region_effects import resolve_region
    from apps.competition.regions.models import RegionField

    out = []
    for effect in effects:
        raw_region = getattr(effect, 'region', '')
        if not raw_region:
            continue
        region = resolve_region(raw_region)
        field = RegionField.objects.filter(field_key=effect.field).first()
        if field is None or (field.formula or '').strip():
            continue
        out.append((effect, region, field))
    return out


def _backfill_region_sync_bases(contract, effects) -> dict:
    """补录落账前当前财年区域值基准（用于同步到当前财年）。"""
    from apps.competition.fiscal.services import current_open_fiscal_year
    from apps.competition.regions.services import read_region_value

    current_year = current_open_fiscal_year()
    if current_year is None:
        return {}
    if contract.fiscal_year_id and contract.fiscal_year_id == current_year.id:
        return {}
    bases = {}
    for effect, region, field in _backfill_region_effects(contract, effects):
        key = (region.id, field.field_key)
        if key in bases:
            continue
        bases[key] = read_region_value(
            region.id, field.field_key, field.default_value,
            fiscal_year=current_year,
        )
    return bases


def _backfill_region_sync(contract, effects, operator, *, bases=None) -> int:
    """补录落账后把区域字段效果同步到当前进行中财年。"""
    from apps.competition.fiscal.services import current_open_fiscal_year
    from apps.competition.regions.services import (
        _write_region_value_raw, recompute_region_formulas, read_region_value,
    )

    current_year = current_open_fiscal_year()
    if current_year is None:
        return 0
    if contract.fiscal_year_id and contract.fiscal_year_id == current_year.id:
        return 0
    companies = party_company_map(contract)
    state = dict(bases or {})
    touched_regions = set()
    synced = 0
    for effect, region, field in _backfill_region_effects(contract, effects):
        company = resolve_effect_company(effect, companies)
        key = (region.id, field.field_key)
        current = (
            state[key] if key in state else read_region_value(
                region.id, field.field_key, field.default_value,
                fiscal_year=current_year)
        )
        after = effect_after(current, effect.op, effect.value)
        _write_region_value_raw(
            region.id, field.field_key, after, fiscal_year=current_year)
        state[key] = after
        touched_regions.add(region.id)
        synced += 1
        write_field_log(
            company=company, region=region, field_key=field.field_key,
            op=effect.op, before=current, after=after,
            source=FieldLog.Source.BACKFILL_SYNC,
            contract=contract, round_no=contract.round_no, operator=operator,
            fiscal_year=current_year,
        )
    for region_id in touched_regions:
        recompute_region_formulas(region_id, fiscal_year=current_year)
    return synced


def _refresh_backfill_snapshots(contract: Contract, *, round_no=None,
                                changed_fields=None):
    """补录执行/回滚后，刷新所补录财年 CLOSE 快照中的受影响字段与重算公式字段。"""
    if not (contract.is_backfill and contract.fiscal_year_id):
        return 0
    from apps.competition.fiscal.models import FiscalFieldSnapshot
    from apps.competition.fiscal.services import refresh_field_snapshot_values

    target_round = contract.round_no if round_no is None else round_no
    effects = ContractFieldEffect.objects.filter(
        contract=contract, round_no=target_round)
    company_fields = {
        (effect.company_id, effect.field_key)
        for effect in effects if effect.region_id is None
    }
    region_fields = {
        (effect.region_id, effect.field_key)
        for effect in effects if effect.region_id is not None
    }
    if changed_fields:
        for company_id, keys in changed_fields.items():
            for field_key in keys:
                company_fields.add((int(company_id), str(field_key)))
    if region_fields:
        from apps.competition.regions.models import RegionField

        region_ids = {region_id for region_id, _ in region_fields}
        formula_keys = set(
            RegionField.objects.exclude(formula='')
            .values_list('field_key', flat=True))
        region_fields.update(
            (region_id, field_key)
            for region_id in region_ids for field_key in formula_keys
        )
    if not company_fields and not region_fields:
        return 0
    return refresh_field_snapshot_values(
        contract.fiscal_year,
        company_fields=company_fields,
        region_fields=region_fields,
        stage=FiscalFieldSnapshot.Stage.CLOSE,
    )


def terminate_contract(contract: Contract, *, user, reason: str = ''):
    """终止合同：回滚当前轮次恢复字段值 → 置已终止 → 解冻 → 通知各方。"""
    return run_locked(
        contract, lambda c: _terminate_contract(c, user=user, reason=reason))


DELETABLE_STATUSES = {
    Contract.Status.DRAFT,
    Contract.Status.PENDING_PARTY,
    Contract.Status.PENDING_EXEC,
    Contract.Status.EXEC_FAILED,
    Contract.Status.EXECUTED,
    Contract.Status.POSTED,
}


def delete_contract(contract: Contract, *, user):
    """软删除合同：回滚、补录同步撤回、解冻与置 deleted_at 同一事务完成。"""
    def _impl(locked: Contract):
        if locked.status not in DELETABLE_STATUSES:
            raise ContractError(
                f'当前状态 {locked.get_status_display()} 不允许删除')
        rollback_round(locked, operator=user, round_no=locked.round_no)
        rollback_backfill_sync(locked, operator=user)
        unfreeze_contract(locked, reason='合同删除')
        locked.deleted_at = timezone.now()
        locked.save(update_fields=['deleted_at', 'updated_at'])
        return locked

    return run_locked(contract, _impl)


def _terminate_contract(contract: Contract, *, user, reason: str = ''):
    if contract.status == Contract.Status.CANCELLED:
        raise ContractError('合同已终止，无需重复操作')
    # 首轮落账的 round_no 是 0，不能拿它当真假判断，只看当前轮次有没有效果
    if contract.effects.filter(round_no=contract.round_no).exists():
        rollback_round(contract, operator=user, round_no=contract.round_no)
        rollback_backfill_sync(contract, operator=user)
    unfreeze_contract(contract, reason='合同终止，资源解冻')

    contract.status = Contract.Status.CANCELLED
    contract.cancelled_at = timezone.now()
    contract.cancelled_by_username = user.username
    contract.cancel_reason = (reason or '')[:200]
    contract.save(update_fields=['status', 'cancelled_at', 'cancelled_by_username',
                                 'cancel_reason', 'updated_at'])

    from apps.competition.messages.services import send_message

    label = contract.unified_number or contract.name or f'合同 #{contract.id}'
    recipients = {contract.created_by}
    if contract.created_by:
        recipients.discard(0)
    for company_id in {p.get('companyId') for p in contract.parties if p.get('companyId')}:
        from apps.common.authority import company_strict_actor_ids
        recipients |= company_strict_actor_ids(company_id)
    # 只给真实存在的账号发（历史导入合同的 created_by 可能是占位 ID）
    from django.contrib.auth import get_user_model

    existing = set(get_user_model().objects.filter(
        id__in=[u for u in recipients if u]).values_list('id', flat=True))
    for uid in sorted(existing):
        send_message(
            uid, kind='CONTRACT_TERMINATED',
            title=f'合同 {label} 已终止',
            body=f'{user.username} 终止了该合同：{reason or "未填写原因"}',
            payload={'contractId': contract.id},
        )
    return contract


def recompute_contract_companies(contract: Contract, *, operator=None,
                                 log_source=None, changed_fields=None,
                                 round_no=None):
    """重算合同涉及公司的公式字段，有变化时通知前端刷新公司页。

    财年字段按合同财年读取/写入，实体字段则按无财年口径；补录同样重算，
    并把实际变化的公式键回传给调用方用于刷新目标财年快照。
    """
    from apps.common import context as ctx

    if ctx.get_competition_id() is None:
        # 没有比赛上下文（如账本重演/脚本直接调用）时跳过重算，避免越界访问比赛库
        return 0
    from apps.competition.companies.models import Company
    from apps.competition.industries.services import recompute_company_fields

    target_round = contract.round_no if round_no is None else round_no
    company_ids = {
        e.company_id for e in ContractFieldEffect.objects.filter(
            contract=contract, round_no=target_round, region__isnull=True)
    }
    changed = 0
    for company_id in company_ids:
        company = Company.objects.filter(pk=company_id).first()
        if company is None:
            continue
        keys = None
        if changed_fields is not None:
            keys = changed_fields.setdefault(company_id, set())
        changed += recompute_company_fields(
            company, fiscal_year=contract.fiscal_year, operator=operator,
            log_source=log_source or FieldLog.Source.CALC, changed_keys=keys)
    if changed:
        from apps.common import context as ctx

        _notify_companies_changed(ctx.get_competition_id(), reason='recompute')
    return changed


def _notify_companies_changed(competition_id, *, reason: str = 'recompute'):
    """重算写在合同事务里：提交后再广播，避免前端读到未提交值。"""
    if not competition_id:
        return
    from apps.common.broadcast import emit_resource_changed_after_commit

    emit_resource_changed_after_commit(
        competition_id, 'companies', 'updated', {'reason': reason})


def recompute_after_post(contract: Contract, *, operator=None,
                         changed_fields=None):
    """落账后重算受影响公司的公式字段（公式实时重算，落账即自洽）。"""
    return recompute_contract_companies(
        contract, operator=operator, changed_fields=changed_fields)


def _rollback_backfill_region_sync(contract: Contract, *, operator, target_round):
    """撤回补录同步到当前财年的区域字段值（按 BACKFILL_SYNC 日志逐条逆运算）。"""
    from apps.competition.regions.models import RegionField, RegionFieldValue
    from apps.competition.regions.services import (
        _write_region_value_raw, current_region_fiscal_year,
        recompute_region_formulas,
    )

    effects = list(
        contract.effects.filter(round_no=target_round, region__isnull=False)
        .order_by('created_at', 'id'))
    definitions = {
        field.field_key: field
        for field in RegionField.objects.filter(
            field_key__in={effect.field_key for effect in effects})
    }
    eligible = [
        effect for effect in effects
        if definitions.get(effect.field_key) is not None
        and not (definitions[effect.field_key].formula or '').strip()
    ]
    logs = list(
        FieldLog.objects.filter(
            contract=contract, round_no=target_round,
            source=FieldLog.Source.BACKFILL_SYNC, region__isnull=False,
        ).order_by('id')
    )
    pairs = []
    if len(eligible) == len(logs):
        for effect, log in zip(eligible, logs):
            if (log.region_id == effect.region_id
                    and log.field_key == effect.field_key):
                pairs.append((effect, log))
    if len(pairs) != len(eligible) or not eligible:
        return 0

    reverted = 0
    touched = set()
    for effect, log in reversed(pairs):
        fiscal_year = log.fiscal_year or current_region_fiscal_year()
        row = RegionFieldValue.objects.filter(
            region_id=effect.region_id, field_key=effect.field_key,
            fiscal_year=fiscal_year).first()
        if row is None:
            continue
        current = row.value
        after, inverse_op = ops.inverse_apply(
            current, effect.op, effect.value_raw, log.before_raw, log.after_raw)
        _write_region_value_raw(
            effect.region_id, effect.field_key, after, fiscal_year=fiscal_year)
        write_field_log(
            company=effect.company, region=effect.region,
            field_key=effect.field_key, op=inverse_op,
            before=current, after=after,
            source=FieldLog.Source.CONTRACT_ROLLBACK,
            contract=contract, round_no=target_round, operator=operator,
            fiscal_year=fiscal_year,
        )
        touched.add((effect.region_id, fiscal_year))
        reverted += 1
    for region_id, fiscal_year in touched:
        recompute_region_formulas(region_id, fiscal_year=fiscal_year)
    if reverted:
        from apps.common.broadcast import emit_resource_changed_after_commit

        emit_resource_changed_after_commit(
            ctx.get_competition_id(), 'regions', 'updated',
            {'reason': 'backfill_sync'})
    return reverted


def rollback_backfill_sync(contract: Contract, *, operator, round_no=None):
    """撤回补录合同同步到「当前值」的部分（BACKFILL_SYNC 不是 effect，回滚轮次带不走它）。"""
    if not (contract.is_backfill and contract.fiscal_year_id):
        return 0
    from apps.competition.fieldlogs.models import FieldLog
    from apps.competition.industries.services import company_industry_field_map

    target_round = contract.round_no if round_no is None else round_no
    region_reverted = _rollback_backfill_region_sync(
        contract, operator=operator, target_round=target_round)
    effects = list(
        contract.effects.filter(round_no=target_round, region__isnull=True)
        .order_by('created_at', 'id'))
    definitions_by_company = {}

    def definition_for(company, field_key):
        if company.id not in definitions_by_company:
            definitions_by_company[company.id] = company_industry_field_map(
                company, IndustryField.objects.all())
        return definitions_by_company[company.id].get(field_key)

    eligible = []
    for effect in effects:
        definition = definition_for(effect.company, effect.field_key)
        if (definition is not None and not definition.timer_enabled
                and definition.data_table == IndustryField.DataTable.FINANCE):
            eligible.append(effect)
    sync_logs = list(
        FieldLog.objects.filter(
            contract=contract, round_no=target_round,
            source=FieldLog.Source.BACKFILL_SYNC,
            region__isnull=True,
        ).order_by('id')
    )
    pairs = []
    if len(eligible) == len(sync_logs):
        for effect, log in zip(eligible, sync_logs):
            if (log.company_id == effect.company_id
                    and log.field_key == effect.field_key):
                pairs.append((effect, log))

    reverted = 0
    if len(pairs) == len(eligible) and eligible:
        # 新契约：按 BACKFILL_SYNC 审计里记录的无财年前后值逆运算（处理 SET/容器更准确）
        for effect, log in reversed(pairs):
            row = CompanyFieldValue.objects.filter(
                company_id=effect.company_id, field_key=effect.field_key,
                fiscal_year__isnull=True,
            ).first()
            if row is None:
                continue
            company = effect.company
            current = row.value
            after, inverse_op = ops.inverse_apply(
                current, effect.op, effect.value_raw,
                log.before_raw, log.after_raw)
            _write_base_value(company, effect.field_key, after)
            write_field_log(
                company=company, field_key=effect.field_key, op=inverse_op,
                before=current, after=after, source=FieldLog.Source.CONTRACT_ROLLBACK,
                contract=contract, round_no=target_round, operator=operator,
            )
            reverted += 1
        if reverted:
            _notify_companies_changed(ctx.get_competition_id(), reason='backfill_sync')
        return reverted + region_reverted

    # 兼容改动前没有 BACKFILL_SYNC 日志的历史合同
    for effect in reversed(effects):
        if effect.region_id:
            continue
        definition = definition_for(effect.company, effect.field_key)
        if (definition is None or definition.timer_enabled
                or definition.data_table != IndustryField.DataTable.FINANCE):
            continue
        company = effect.company
        current = _read_value(company, effect.field_key, None)
        after, inverse_op = ops.inverse_apply(
            current, effect.op, effect.value_raw, effect.before_raw,
            effect.after_raw)
        _write_base_value(company, effect.field_key, after)
        write_field_log(
            company=company, field_key=effect.field_key, op=inverse_op,
            before=current, after=after, source=FieldLog.Source.CONTRACT_ROLLBACK,
            contract=contract, round_no=target_round, operator=operator,
        )
        reverted += 1
    if reverted:
        _notify_companies_changed(ctx.get_competition_id(), reason='backfill_sync')
    return reverted + region_reverted


def _write_base_value(company, field_key, value):
    """写「当前数据」行（无财年行）——补录同步的落点。"""
    row, _created = CompanyFieldValue.objects.get_or_create(
        company=company, field_key=field_key, fiscal_year=None,
        defaults={'value': value, 'version': 1},
    )
    if not _created:
        row.value = value
        row.version += 1
        row.save(update_fields=['value', 'version', 'updated_at'])
    return row


def request_modify(contract: Contract, *, user, reason: str):
    """T6：任意一方申请修改（事务内锁合同行）。"""
    return run_locked(contract, lambda c: _request_modify(c, user=user, reason=reason))


def _request_modify(contract: Contract, *, user, reason: str):
    """T6：任意一方申请修改（须填写申请理由）。"""
    if contract.status != Contract.Status.POSTED:
        raise ContractError(f'当前状态 {contract.status} 不允许申请修改')
    if not (reason or '').strip():
        raise ContractError('申请理由必填')
    # 同一公司同一时间只允许一个合同处于修改流程（否则两份合同互相冻结、谁也无法落账）
    company_ids = {p.get('companyId') for p in contract.parties if p.get('companyId')}
    if company_ids:
        blocker = (
            ContractFreeze.objects
            .filter(company_id__in=company_ids, field_key=ALL_FIELDS, unfrozen_at__isnull=True)
            .exclude(contract=contract)
            .select_related('contract')
            .first()
        )
        if blocker is not None:
            label = blocker.contract.unified_number or blocker.contract.id
            raise ContractError(f'参与方公司有合同正在修改（合同 {label}），暂不能申请修改')
    mod = ContractModRequest.objects.create(
        contract=contract, requested_by=user.id, requested_by_username=user.username,
        reason=reason.strip(), status=ContractModRequest.Status.APPLYING,
    )
    contract.status = Contract.Status.MOD_APPLYING
    contract.save(update_fields=['status', 'updated_at'])
    # 进入修改流程：冻结参与方公司全部资源（修改完成/驳回时解冻）
    freeze_contract(contract)
    from apps.competition.messages.services import notify_competition_super_admins
    notify_competition_super_admins(
        kind='CONTRACT_MOD_APPLYING',
        title=f'合同 {contract.unified_number or contract.id} 申请修改',
        body=f'{user.username} 申请修改合同：{reason.strip()}',
        payload={'contractId': contract.id, 'modRequestId': mod.id},
    )
    return mod


def review_modify(contract: Contract, *, user, approve: bool, note: str = ''):
    """T7/T7'：超级管理员审核修改申请（事务内锁合同行）。"""
    return run_locked(
        contract, lambda c: _review_modify(c, user=user, approve=approve, note=note))


def _review_modify(contract: Contract, *, user, approve: bool, note: str = ''):
    """超级管理员审核：先审“修改申请”，再审“最终修改内容”。"""
    if contract.status == Contract.Status.MOD_REVIEWING:
        return _review_modify_content(contract, user=user, approve=approve, note=note)
    return _review_modify_request(contract, user=user, approve=approve, note=note)


def _review_modify_request(contract: Contract, *, user, approve: bool, note: str = ''):
    """T7 / T7'：超级管理员审核修改申请。"""
    if contract.status != Contract.Status.MOD_APPLYING:
        raise ContractError(f'当前状态 {contract.status} 不在修改申请中')
    mod = contract.mod_requests.filter(status=ContractModRequest.Status.APPLYING).first()
    if mod is None:
        raise ContractError('没有待审核的修改申请')
    mod.reviewed_by = user.id
    mod.reviewed_at = timezone.now()
    mod.review_note = note or ''
    if approve:
        mod.status = ContractModRequest.Status.EDITING
        mod.save()
        contract.status = Contract.Status.MOD_EDITING
        contract.save(update_fields=['status', 'updated_at'])
        # 修改期间保持冻结：只有本合同自己的修改流程能改字段
    else:
        mod.status = ContractModRequest.Status.REJECTED
        mod.save()
        contract.status = Contract.Status.POSTED
        contract.save(update_fields=['status', 'updated_at'])
        unfreeze_contract(contract, reason='修改申请被驳回，资源解冻')
    _notify_mod_parties(contract, f'修改申请{"已通过" if approve else "已被驳回"}',
                        f'审核人 {user.username}：{note or ("通过" if approve else "驳回")}')
    return mod


def _review_modify_content(contract: Contract, *, user, approve: bool, note: str = ''):
    """T8'：超级管理员审核申请方提交的最终修改内容。

    驳回：回到 MOD_EDITING 让申请方修改后重新提交；通过：才回滚旧落账、重新执行并落账。
    """
    if contract.status != Contract.Status.MOD_REVIEWING:
        raise ContractError(f'当前状态 {contract.status} 不在修改内容审核中')
    mod = contract.mod_requests.filter(status=ContractModRequest.Status.SUBMITTED).first()
    if mod is None:
        raise ContractError('没有待审核的修改内容')
    now = timezone.now()
    if not approve:
        mod.status = ContractModRequest.Status.EDITING
        mod.content_reviewed_by = user.id
        mod.content_reviewed_by_username = user.username
        mod.content_reviewed_at = now
        mod.content_review_note = note or ''
        mod.save(update_fields=[
            'status', 'content_reviewed_by', 'content_reviewed_by_username',
            'content_reviewed_at', 'content_review_note', 'updated_at',
        ])
        contract.status = Contract.Status.MOD_EDITING
        contract.save(update_fields=['status', 'updated_at'])
        _notify_mod_parties(
            contract, '修改内容被驳回',
            f'审核人 {user.username}：{note or "请修改后重新提交"}')
        return mod

    new_inputs = mod.proposed_inputs if mod.proposed_inputs is not None else contract.inputs
    new_parties = mod.proposed_parties if mod.proposed_parties is not None else contract.parties
    module = load_contract_module(contract)
    problems = _validate_inputs(module, new_parties, new_inputs)
    if problems:
        raise ContractError('修改内容校验失败：' + '；'.join(problems))

    operator = user
    try:
        with comp_atomic():
            old_round = contract.round_no
            contract.inputs = new_inputs
            contract.parties = new_parties
            contract.status = Contract.Status.PENDING_EXEC
            contract.round_no += 1
            contract.save(update_fields=['inputs', 'parties', 'status', 'round_no', 'updated_at'])
            rollback_round(contract, operator=operator, round_no=old_round)  # 回滚旧落账
            # 补录修改：旧轮次同步到「当前数据」的部分也一并撤回，避免改掉效果字段后留下脏同步值
            rollback_backfill_sync(contract, operator=operator, round_no=old_round)
            mod.status = ContractModRequest.Status.APPROVED
            mod.content_reviewed_by = user.id
            mod.content_reviewed_by_username = user.username
            mod.content_reviewed_at = now
            mod.content_review_note = note or ''
            mod.save(update_fields=[
                'status', 'content_reviewed_by', 'content_reviewed_by_username',
                'content_reviewed_at', 'content_review_note', 'updated_at',
            ])
            _execute_after_modify(contract)
    except CheckFailedError as exc:
        # 重落账检查失败 → 整个修改事务回滚（合同维持待审核状态，未回滚旧落账）
        record_check(contract, 'RECHECK', [str(exc)], user=user,
                     round_no=contract.round_no)
        raise
    return mod


def submit_changes(contract: Contract, *, user, inputs=None, parties=None):
    """T8：申请方提交最终修改内容（暂存并进入待审核，不落账）。"""
    return run_locked(
        contract,
        lambda c: _stage_changes(c, user=user, inputs=inputs, parties=parties))


def _stage_changes(contract: Contract, *, user, inputs=None, parties=None):
    """T8：校验并暂存最终修改内容，等待超级管理员审核。"""
    if contract.status != Contract.Status.MOD_EDITING:
        raise ContractError(f'当前状态 {contract.status} 不允许提交修改')
    mod = contract.mod_requests.filter(status=ContractModRequest.Status.EDITING).first()
    if mod is None:
        raise ContractError('没有进行中的修改流程')

    new_inputs = inputs if inputs is not None else contract.inputs
    new_parties = parties if parties is not None else contract.parties
    module = load_contract_module(contract)
    problems = _validate_inputs(module, new_parties, new_inputs)
    if problems:
        raise ContractError('修改内容校验失败：' + '；'.join(problems))

    old_inputs, old_parties = contract.inputs, contract.parties
    contract.inputs, contract.parties = new_inputs, new_parties
    try:
        check_problems, check_basis = run_check_ex(
            module, contract, basis=_contract_basis(contract))
    finally:
        contract.inputs, contract.parties = old_inputs, old_parties
    record_check(contract, 'MODIFY', check_problems, user=user, basis=check_basis)  # 通过留痕
    if check_problems:
        # 失败留痕由 run_locked 在回滚后补记（同事务记录会随回滚丢失）
        exc = CheckFailedError('新的检查未通过：' + '；'.join(check_problems))
        exc.check_record = dict(contract=contract, checkpoint='MODIFY',
                                problems=check_problems, user=user, basis=check_basis)
        raise exc

    mod.proposed_inputs = new_inputs
    mod.proposed_parties = new_parties
    mod.submitted_at = timezone.now()
    mod.submitted_by = user.id
    mod.submitted_by_username = user.username
    mod.status = ContractModRequest.Status.SUBMITTED
    # 新一轮提交后，之前的内容审核结论不再适用
    mod.content_reviewed_by = None
    mod.content_reviewed_by_username = ''
    mod.content_reviewed_at = None
    mod.content_review_note = ''
    mod.save(update_fields=[
        'status', 'proposed_inputs', 'proposed_parties', 'submitted_at',
        'submitted_by', 'submitted_by_username', 'content_reviewed_by',
        'content_reviewed_by_username', 'content_reviewed_at', 'content_review_note',
        'updated_at',
    ])
    contract.status = Contract.Status.MOD_REVIEWING
    contract.save(update_fields=['status', 'updated_at'])
    from apps.competition.messages.services import notify_competition_super_admins
    notify_competition_super_admins(
        kind='CONTRACT_MOD_REVIEWING',
        title=f'合同 {contract.unified_number or contract.id} 修改内容待审核',
        body=f'{user.username} 已提交最终修改内容，审核通过后才会重新落账。',
        payload={'contractId': contract.id, 'modRequestId': mod.id},
    )
    return contract


def _execute_after_modify(contract: Contract):
    """修改后重新进入执行流：自动执行 → 再次检查 → 重新落账（round 保持，调用方已开事务）。"""
    _execute(contract, operator=_actor(contract),
             source=FieldLog.Source.CONTRACT_REPOST,
             recheck_error='重落账前检查未通过：')
    # 修改完成：重新落账后解冻，恢复正常手工修改
    unfreeze_contract(contract, reason='修改完成，资源解冻')
    _notify_mod_parties(contract, '修改完成，合同已重新落账',
                        f'统一编号 {contract.unified_number}（第 {contract.round_no} 轮）')


def review_backfill(contract: Contract, *, user, approve: bool, note: str = ''):
    """补录审核（事务内锁合同行）。"""
    return run_locked(
        contract, lambda c: _review_backfill(c, user=user, approve=approve, note=note))


def _review_backfill(contract: Contract, *, user, approve: bool, note: str = ''):
    """补录合同需超级管理员审核：通过 → DRAFT 确认链；驳回 → 取消。"""
    if contract.status != Contract.Status.BACKFILL_REVIEW:
        raise ContractError(f'当前状态 {contract.status} 不在补录审核中')
    if approve:
        contract.status = Contract.Status.DRAFT
    else:
        contract.status = Contract.Status.CANCELLED
    contract.save(update_fields=['status', 'updated_at'])
    from apps.competition.messages.services import send_message
    send_message(
        contract.created_by, kind='CONTRACT_BACKFILL_REVIEW',
        title=f'补录合同 {contract.name or contract.id} 审核{"通过" if approve else "被驳回"}',
        body=f'审核人 {user.username}：{note or ("通过" if approve else "驳回")}',
        payload={'contractId': contract.id},
    )
    return contract


def _notify_pending_party(contract: Contract):
    from apps.competition.messages.services import send_message
    parties = sorted(contract.parties, key=lambda p: p.get('confirmOrder', 0))
    index = contract.pending_party_index
    if index >= len(parties):
        return
    current = parties[index]
    from apps.common.authority import company_actor_ids
    for uid in company_actor_ids(current.get('companyId')):
        send_message(
            uid, kind='CONTRACT_CONFIRM_PENDING',
            title=f'合同 {contract.name or contract.unified_number or contract.id} 等待你确认',
            body=f'参与方 {current["role"]} 请确认合同。',
            payload={'contractId': contract.id, 'partyRole': current['role']},
        )


def _notify_mod_parties(contract: Contract, title: str, body: str):
    from apps.competition.messages.services import send_message
    from apps.common.authority import company_actor_ids
    users = set()
    for p in contract.parties:
        users |= company_actor_ids(p.get('companyId'))
    users.add(contract.created_by)
    for uid in users:
        send_message(uid, kind='CONTRACT_MOD', title=title, body=body,
                     payload={'contractId': contract.id})
