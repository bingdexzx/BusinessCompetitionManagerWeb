"""插件可见的受控 API：插件只拿 ctx，不暴露 Django ORM。"""

from dataclasses import dataclass
from typing import Any

from plugins_runtime import ops


@dataclass(frozen=True)
class Effect:
    """落账效果：``Effect(company, field, op, value, region='')``。

    - ``company``：参与方角色（``'买方'``）或公司名；两者都匹配不到时，执行阶段报
      「效果指向未知公司/角色」；
    - ``field``：公司字段键（产业插件里定义的 key），区域字段时为区域字段键；
    - ``op``：``ADD``（加）/ ``SUB``（减）/ ``SET``（覆盖），可直接写字符串，也可用
      ``Effect.ADD`` / ``Effect.SUB`` / ``Effect.SET`` 常量；
    - ``value``：数值（ADD/SUB）或任意字段值（SET）；
      字典 ADD 同名键数值相加（新键新增）、SUB 逐键减数值；列表 ADD 并集去重追加、SUB 移除给出的值；
    - ``region``：非空表示**区域字段**效果：``company`` 是发起该效果的公司
      （用于校验区域字段的修改条件），``field`` 是区域字段键，``region`` 是区域名或 ID。

    简写构造（推荐）：``Effect.add(...)`` / ``Effect.sub(...)`` / ``Effect.set(...)``，
    与 ``Effect(..., op='ADD')`` 完全等价。
    """

    ADD = ops.ADD
    SUB = ops.SUB
    SET = ops.SET

    company: str
    field: str
    op: str
    value: Any
    region: str = ''

    def __post_init__(self):
        if not ops.is_valid(self.op):
            raise ValueError(f'非法效果操作：{self.op}')

    @classmethod
    def add(cls, company, field, value, region=''):
        """``ADD`` 效果：数值相加；字典同名键数值相加（新键新增）；列表并集去重追加。"""
        return cls(company=company, field=field, op=ops.ADD, value=value, region=region)

    @classmethod
    def sub(cls, company, field, value, region=''):
        """``SUB`` 效果：数值相减；字典按给定键逐项减数值；列表移除给出的值。"""
        return cls(company=company, field=field, op=ops.SUB, value=value, region=region)

    @classmethod
    def set(cls, company, field, value, region=''):
        """``SET`` 效果：直接覆盖为 ``value``（回滚：标量/列表恢复落账前快照，字典按键级）。"""
        return cls(company=company, field=field, op=ops.SET, value=value, region=region)


class _TrackedFields(dict):
    """按实际读取记录字段键的字典；只整表遍历/复制时才视为读取全部字段。"""

    def __init__(self, data, on_read):
        super().__init__(data)
        self._on_read = on_read

    def __getitem__(self, key):
        self._on_read(key)
        return super().__getitem__(key)

    def get(self, key, default=None):
        self._on_read(key)
        return super().get(key, default)

    def __contains__(self, key):
        self._on_read(key)
        return super().__contains__(key)

    def _mark_all(self):
        for key in list(dict.keys(self)):
            self._on_read(key)

    def keys(self):
        self._mark_all()
        return super().keys()

    def values(self):
        self._mark_all()
        return super().values()

    def items(self):
        self._mark_all()
        return super().items()

    def __iter__(self):
        self._mark_all()
        return super().__iter__()

    def copy(self):
        self._mark_all()
        return super().copy()


class ContractContext:
    """合同插件执行上下文：读取参与方、公司字段/历史、区域、基础数据与财年元信息。"""

    def __init__(self, parties=None, inputs=None, fields=None, basedata=None,
                 industries=None, node_regions=None, node_cities=None,
                 material_prices=None, item_detail_provider=None,
                 links_provider=None, *, fiscal_year=None, is_backfill=False,
                 contract_meta=None, field_years=None, company_meta=None,
                 field_keys=None, company_provider=None, region_provider=None):
        self._parties = parties or {}
        self._inputs = inputs or {}
        self._fields = fields or {}
        self._basedata = basedata or {}
        self._industries = industries or {}
        # 地图节点（城市）→ 所属区域名；合同插件用它把导入的城市数据换成区域字段的 region
        self._node_regions = node_regions or {}
        # 地图节点（车站/机场/码头/矿点…）→ 所属城市
        self._node_cities = node_cities or {}
        # 原料 → {区域: 参考价}；来自原料表「按地点价格」按区域归并（合同插件查价用）
        self._material_prices = material_prices or {}
        # 基础数据条目的数值：table -> {名称: {字段: 值}}（价格/容量/用工数/前置科技…）
        self._item_detail_provider = item_detail_provider
        self._item_detail_cache = {}
        # 动态数据关系：table, name -> 关联另一端原始记录（由引擎按需查询）
        self._links_provider = links_provider
        self._links_cache = {}
        try:
            self._fiscal_year = int(fiscal_year) if fiscal_year is not None else None
        except (TypeError, ValueError):
            self._fiscal_year = None
        self._is_backfill = bool(is_backfill)
        self._contract_meta = dict(contract_meta or {})
        # 参与方公司的全财年字段历史：{(role, field_key): {财年序号|None: 值}}
        self._field_years = {
            key: dict(entries or {})
            for key, entries in (field_years or {}).items()
        }
        # 参与方公司基础信息：{role: {id, name, industry, region, regions, status}}
        self._company_meta = {
            role: dict(info)
            for role, info in (company_meta or {}).items()
            if isinstance(info, dict)
        }
        self._field_keys = tuple(str(key) for key in (field_keys or ()))
        # 全比赛公司/区域数据的懒加载数据源；插件真正查询时才访问数据库
        self._company_provider = company_provider
        self._region_provider = region_provider
        self._company_cache = None
        self._region_cache = None
        # 本次插件执行实际读取的参与方字段；检查依据只保存这些字段。
        self._used_fields = set()

    def party(self, role: str) -> str | None:
        """参与方角色 → 公司名；未分配返回 ``None``。

        ``role`` 必须是插件 ``PARTY_ROLES`` 里的 ``role``（不支持传公司名）。
        常用于 ``Effect(company=ctx.party("buyer"), ...)``。
        """
        return self._parties.get(role)

    def parties(self) -> dict:
        """所有参与方：``{role: 公司名}`` 的只读副本。"""
        return dict(self._parties)

    def fiscal_year(self):
        """当前合同所属财年序号；未绑定财年时返回 ``None``。

        补录合同返回所补录的目标财年，而不是当前开启财年。
        """
        return self._fiscal_year

    def is_backfill(self) -> bool:
        """当前合同是否为补录合同。"""
        return self._is_backfill

    def contract(self) -> dict:
        """合同基础信息只读副本。

        键：``id`` / ``name`` / ``contract_type`` / ``plugin_version`` / ``number`` /
        ``round`` / ``status`` / ``is_backfill`` / ``fiscal_year``。
        试跑场景没有真实合同，部分字段可能为空。
        """
        return dict(self._contract_meta)

    def company_field(self, role, field: str, default=0, *, fiscal_year=None):
        """读取公司字段值；字段键来自产业插件 FIELDS。

        - 第一个参数可传参与方 role、公司名或公司 ID；同名公司按小 ID 优先；
        - 不传 ``fiscal_year`` 时按合同执行口径读取：精确财年 → 最新财年 → 无财年 →
          ``default``；参与方公司读取的是本合同的计算/检查基准；
        - 传 ``fiscal_year``（财年序号）时读取该财年的历史值：精确财年 → 不晚于该财年
          的最新财年 → 无财年实体字段 → ``default``，不会读到未来财年的值。

        字段不存在/未赋值返回 ``default``。
        """
        field = str(field or '').strip()
        if not field:
            return default
        party_role = self._party_role(role)
        if fiscal_year is None:
            if party_role is not None:
                self._mark_field_used(party_role, field)
                return self._fields.get((party_role, field), default)
            info = self._provider_company(role)
            if info is None:
                return default
            entries = (info.get('fields') or {}).get(field, {})
            return self._pick_current(entries, default)
        return self._pick_year(self._field_entries(role, field), fiscal_year, default)

    def company_fields(self, role, *, fiscal_year=None) -> dict:
        """读取某公司全部字段的当前/指定财年值，返回 ``{字段键: 值}``。

        第一个参数规则同 :meth:`company_field`；缺失的已定义字段按 ``0`` 返回。
        传 ``fiscal_year`` 时同样只读取不晚于该财年的数据。
        """
        party_role = self._party_role(role)
        if fiscal_year is None:
            if party_role is not None:
                return _TrackedFields(
                    {
                        key: value for (current_role, key), value
                        in self._fields.items() if current_role == party_role
                    },
                    lambda key: self._mark_field_used(party_role, key),
                )
            info = self._provider_company(role)
            if info is None:
                return {}
            fields = info.get('fields') or {}
            keys = set(self._field_keys) | set(fields)
            return {
                key: self._pick_current(fields.get(key) or {}, 0)
                for key in sorted(keys)
            }
        keys = set(self._field_keys)
        if party_role is not None:
            keys.update(
                key for (current_role, key) in self._field_years
                if current_role == party_role
            )
        else:
            info = self._provider_company(role)
            if info is not None:
                keys.update((info.get('fields') or {}).keys())
        return {
            key: self._pick_year(
                self._field_entries(role, key), fiscal_year, 0)
            for key in sorted(keys)
        }

    def company_field_history(self, role, field: str) -> list:
        """读取公司字段的全部年份历史。

        返回按财年升序的 ``[{'fiscalYear': 财年序号|None, 'value': 值}, ...]``；
        实体字段没有财年维度时 ``fiscalYear`` 为 ``None``。没有记录返回空列表。
        """
        entries = self._field_entries(role, str(field or '').strip())
        ordered = sorted(
            entries.items(),
            key=lambda item: (
                item[0] is None,
                item[0] if isinstance(item[0], int) else 0,
            ),
        )
        return [
            {'fiscalYear': year, 'value': value}
            for year, value in ordered
        ]

    def company_industry(self, role):
        """公司所属产业 key（参数可传参与方 role、公司名或公司 ID）；未设置返回 None。"""
        party_role = self._party_role(role)
        if party_role is not None:
            return self._industries.get(party_role)
        info = self._provider_company(role)
        return info.get('industry') if info else None

    def company_region(self, role, default: str = '') -> str:
        """公司主区域名：优先 ``Company.region``，否则取「所在区域」字段中的第一个区域名。"""
        info = self._company_info(role)
        if not info:
            return default
        primary = (info.get('region') or '').strip()
        if primary:
            return primary
        regions = info.get('regions') or []
        return str(regions[0]) if regions else default

    def company_regions(self, role) -> list:
        """公司所属区域名列表：``Company.region`` 与「所在区域」多值字段的并集。"""
        info = self._company_info(role)
        if not info:
            return []
        regions = info.get('regions')
        if regions:
            return [str(name) for name in regions if str(name).strip()]
        primary = (info.get('region') or '').strip()
        return [primary] if primary else []

    def companies(self) -> list:
        """本场比赛全部公司的基础信息列表。

        每项包含 ``id`` / ``name`` / ``industry`` / ``region`` / ``regions`` / ``status``；
        需要按区域或产业筛选、跨公司汇总时使用。可通过 :meth:`company_field` 传入公司名/ID
        读取对应公司字段。
        """
        rows = self._company_rows()
        if not rows:
            rows = list(self._company_meta.values())
        return [self._public_company(info) for info in rows]

    def company(self, role, default=None) -> dict | None:
        """读取单个公司的基础信息（参数规则同 :meth:`company_field`）；查不到返回 ``default``。"""
        info = self._company_info(role)
        return self._public_company(info) if info else default

    # ------------------------------------------------------------ 区域
    def regions(self) -> list:
        """本场比赛全部区域名（按区域 ID 排序）。"""
        return [
            str(info.get('name') or '').strip()
            for info in self._region_rows()
            if str(info.get('name') or '').strip()
        ]

    def region_fields(self, region) -> dict:
        """区域全部字段值（含字段定义默认值）的只读副本；查不到区域返回空字典。

        ``region`` 可传区域名或区域 ID。
        """
        info = self._find_region(region)
        return dict(info.get('fields') or {}) if info else {}

    def region_field(self, region, field: str, default=None):
        """读取区域字段值；``region`` 可传区域名或 ID，缺失字段返回 ``default``。

        区域字段按合同财年读取；没有显式值的字段使用字段定义默认值（若定义也未给出默认值，
        则为 ``None``）。
        """
        info = self._find_region(region)
        if not info:
            return default
        return (info.get('fields') or {}).get(str(field or '').strip(), default)

    def region_demand(self, region, product=None):
        """区域消费者需求数量之和；``product`` 非空时只统计该产品名。

        返回数值合计，没有需求或区域不存在返回 ``0``。
        """
        info = self._find_region(region)
        if not info:
            return 0
        wanted = str(product).strip() if product is not None else None
        total = 0
        for item in info.get('demands') or []:
            if wanted is not None and str(item.get('product') or '').strip() != wanted:
                continue
            quantity = item.get('quantity')
            if isinstance(quantity, bool):
                continue
            try:
                total += float(quantity)
            except (TypeError, ValueError):
                continue
        return int(total) if float(total).is_integer() else total

    def input(self, key: str, default=None):
        """读取合同输入项。

        普通输入原样返回；数据模型输入由引擎按当前数据解析：

        - ``REF:<表>`` 单选：``{'id': 1, 'name': '铁', 'data': {...}}``
        - ``LIST:<表>`` 多选：``[{'id': 1, 'name': '铁', 'quantity': 2, 'data': {...}}, ...]``
          （顺序与录入顺序一致，多选行也可用 ``ctx.input_list(key)``）。
        """
        return self._inputs.get(key, default)

    def input_list(self, key: str) -> list:
        """多选输入（``LIST:<表>``）→ 有序富行列表。

        每行 ``{'id', 'name', 'quantity', 'data'}``；``data`` 是该条目当前数据，
        数量已归一为数字。缺失或非多选输入返回 ``[]``。插件可自行遍历、聚合。
        """
        value = self._inputs.get(key)
        if not isinstance(value, list):
            return []
        return [dict(row) if isinstance(row, dict) else {'name': row} for row in value]

    @staticmethod
    def number(value, default: float = 0.0) -> float:
        """把任意输入值转成数字（清单行的数量也适用）。"""
        if isinstance(value, bool):
            return float(value)
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    def input_number(self, key: str, default: float = 0.0) -> float:
        """输入项按数值读取：字符串、空值、非法值都安全转成 float（失败返回 default）。"""
        value = self._inputs.get(key)
        if isinstance(value, bool):
            return float(value)
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    def input_text(self, key: str, default: str = '') -> str:
        """输入项按文本读取（None → default，去首尾空格）。

        ``REF:<表>`` 单选传入富对象时取它的 ``name``，便于只关心展示名的插件使用；
        要读取条目字段请直接用 ``ctx.input(key)['data']``。
        """
        value = self._inputs.get(key)
        if isinstance(value, dict):
            value = value.get('name')
        if value is None:
            return default
        return str(value).strip() or default

    def input_bool(self, key: str, default: bool = False) -> bool:
        """输入项按布尔读取：接受 true/false、1/0、是/否。"""
        value = self._inputs.get(key)
        if isinstance(value, bool):
            return value
        if value is None:
            return default
        text = str(value).strip().lower()
        if text in ('true', '1', 'yes', 'y', '是'):
            return True
        if text in ('false', '0', 'no', 'n', '否'):
            return False
        return default

    def basedata(self, table: str, code: str):
        """按「基础数据表 + 编码」返回条目字典（查不到返回 None）。

        用于 ``ctx.item`` 覆盖不到的表；``table`` 同 ``items`` 的表名。
        """
        return self._basedata.get((table, code))

    # ------------------------------------------------------------ 上下文取数辅助
    def _mark_field_used(self, party_role, field):
        if (party_role, field) in self._fields:
            self._used_fields.add((party_role, field))

    def _party_role(self, role):
        return role if isinstance(role, str) and role in self._parties else None

    def _company_rows(self) -> list:
        if self._company_cache is None:
            try:
                data = (self._company_provider() if self._company_provider else [])
                rows = [dict(item) for item in (data or []) if isinstance(item, dict)]
            except Exception:  # noqa: BLE001 —— 读取失败返回空，不拖垮合同检查
                rows = []
            self._company_cache = rows
        return self._company_cache

    def _provider_company(self, role):
        if role is None or role == '':
            return None
        if isinstance(role, str) and role in self._parties:
            role = self._parties[role]
        wanted_id = role if isinstance(role, int) and not isinstance(role, bool) else None
        wanted_name = str(role) if isinstance(role, str) else None
        for info in self._company_rows():
            if wanted_id is not None and info.get('id') == wanted_id:
                return info
            if wanted_name is not None and info.get('name') == wanted_name:
                return info
        return None

    def _company_info(self, role) -> dict | None:
        party_role = self._party_role(role)
        if party_role is not None:
            info = self._company_meta.get(party_role)
            if info is not None:
                return info
            return self._provider_company(self._parties.get(party_role))
        return self._provider_company(role)

    @staticmethod
    def _public_company(info: dict) -> dict:
        out = {key: value for key, value in info.items() if key != 'fields'}
        if 'regions' in out:
            out['regions'] = list(out.get('regions') or [])
        return out

    def _field_entries(self, role, field: str) -> dict:
        party_role = self._party_role(role)
        if party_role is not None and (party_role, field) in self._field_years:
            return self._field_years[(party_role, field)]
        provider_ref = role
        if party_role is not None:
            info = self._company_meta.get(party_role) or {}
            provider_ref = info.get('id') or self._parties.get(party_role)
        info = self._provider_company(provider_ref)
        if info is None:
            return {}
        return (info.get('fields') or {}).get(field, {}) or {}

    def _pick_current(self, entries: dict, default):
        if not entries:
            return default
        if self._fiscal_year is not None and self._fiscal_year in entries:
            return entries[self._fiscal_year]
        numeric_years = [
            year for year in entries
            if isinstance(year, int) and not isinstance(year, bool)
        ]
        if numeric_years:
            return entries[max(numeric_years)]
        if None in entries:
            return entries[None]
        return default

    @staticmethod
    def _pick_year(entries: dict, fiscal_year, default):
        if not entries:
            return default
        try:
            target = int(fiscal_year)
        except (TypeError, ValueError):
            return default
        if target in entries:
            return entries[target]
        years = [
            year for year in entries
            if isinstance(year, int) and not isinstance(year, bool) and year <= target
        ]
        if years:
            return entries[max(years)]
        if None in entries:
            return entries[None]
        return default

    def _region_rows(self) -> list:
        if self._region_cache is None:
            try:
                data = (self._region_provider() if self._region_provider else [])
                rows = [dict(item) for item in (data or []) if isinstance(item, dict)]
            except Exception:  # noqa: BLE001 —— 读取失败返回空，不拖垮合同检查
                rows = []
            self._region_cache = rows
        return self._region_cache

    def _find_region(self, region) -> dict | None:
        if region is None or region == '':
            return None
        rows = self._region_rows()
        if isinstance(region, int) and not isinstance(region, bool):
            for info in rows:
                if info.get('id') == region:
                    return info
            return None
        text = str(region).strip()
        if not text:
            return None
        for info in rows:
            if str(info.get('name') or '').strip() == text:
                return info
        if text.isdigit():
            for info in rows:
                if info.get('id') == int(text):
                    return info
        return None

    # ------------------------------------------------------------ 地图节点
    def node_region(self, node, default: str = ''):
        """地图节点（名称或 ID）→ 所属区域名；查不到返回 ``default``。"""
        key = self._node_key(node)
        if key is None:
            return default
        return self._node_regions.get(key, default) or default

    def node_city(self, node, default: str = ''):
        """地图节点（名称或 ID）→ 所属城市名；查不到返回 ``default``。"""
        key = self._node_key(node)
        if key is None:
            return default
        return self._node_cities.get(key, default) or default

    def node_regions(self) -> dict:
        """节点名 → 区域名 的只读副本（便于批量处理）。"""
        return {
            key: value for key, value in self._node_regions.items()
            if not str(key).startswith('#')
        }

    def node_cities(self) -> dict:
        """节点名 → 城市名 的只读副本。"""
        return {
            key: value for key, value in self._node_cities.items()
            if not str(key).startswith('#')
        }

    @staticmethod
    def _node_key(node):
        """节点引用归一：``12`` / ``'12'`` → ``'#12'``；``'松平'`` → ``'松平'``。"""
        if node is None or node == '':
            return None
        text = str(node).strip()
        if not text:
            return None
        if text.startswith('#'):
            return text
        if text.isdigit():
            return f'#{text}'
        return text

    # ------------------------------------------------------------ 原料价格
    def price(self, material, region='', default=None):
        """原料参考价（来自原料表「按地点价格」，同区域多城市取均价）。

        - 给了 ``region``：只认该区域的价格，查不到返回 ``default``；
        - 不给 ``region``：返回各地区价格的算术平均（全国参考价），没数据返回 ``default``。
        """
        prices = self._material_prices.get(str(material or '').strip()) or {}
        region = str(region or '').strip()
        if region:
            return prices.get(region, default)
        if not prices:
            return default
        return round(sum(prices.values()) / len(prices), 4)

    def prices(self, material) -> dict:
        """原料名 → {区域: 参考价}（只读副本；没有价格时返回空字典）。"""
        return dict(self._material_prices.get(str(material or '').strip(), {}))

    def price_names(self) -> list:
        """有参考价的原料名（排序）。"""
        return sorted(self._material_prices)

    # ------------------------------------------------------------ 基础数据条目
    def items(self, table) -> dict:
        """某张基础数据表 → {名称: {字段: 值}}（只读副本，按表缓存；取不到返回空字典）。

        字段含义见 :meth:`item`。
        """
        table = str(table or '').strip().lower()
        if not table or self._item_detail_provider is None:
            return {}
        if table not in self._item_detail_cache:
            try:
                self._item_detail_cache[table] = dict(self._item_detail_provider(table) or {})
            except Exception:  # noqa: BLE001 —— 取不到明细不影响合同本体
                self._item_detail_cache[table] = {}
        return {name: dict(value) for name, value in self._item_detail_cache[table].items()}

    def item(self, table, name, default=None):
        """按「基础数据表 + 条目名」返回该条目的全部数值（字典）；查不到返回 ``default``。

        动态类型返回该记录的**原始字段**（name/code + data 中的字段），不再预先拼
        配比、前置科技等关系数据；关系请用 :meth:`links` / :meth:`related` 自行聚合。
        地图节点、城市、公司仍是内置数据源；``map_nodes`` / ``cities`` 返回区域/城市/坐标，
        ``companies`` 返回产业 key。``materials`` 的按地点价格可通过 ``node_prices`` 原值读取。
        """
        table = str(table or '').strip().lower()
        name = str(name or '').strip()
        if not table or not name:
            return default
        data = self.items(table).get(name)
        return default if data is None else data

    def item_names(self, table) -> list:
        """某张基础数据表的全部条目名（排序；取不到返回空列表）。"""
        return sorted(self.items(table) or {})

    # ------------------------------------------------------------ 动态关系
    def links(self, table, name, relation_key=None, direction='both') -> list:
        """查询动态记录的关系，返回 ``[{relation, direction, attrs, type, name, id, data}, ...]``。

        - ``table`` / ``name``：当前记录的类型键和名称（例如 ``ctx.links('parts', '齿轮')``）；
        - ``relation_key``：关系键（如 ``'parts.materials'``、``'products.parts'``），不填则查全部关系；
        - ``direction``：``'out'`` 当前记录 → 对方，``'in'`` 对方 → 当前记录，``'both'`` 两者；
        - ``data`` 是对方记录的原始字段；``attrs`` 是关系上的属性（如 ``{'ratio': 2.0}``）。
        """
        table = str(table or '').strip().lower()
        name = str(name or '').strip()
        relation_key = str(relation_key or '').strip() or None
        direction = str(direction or 'both').strip().lower()
        if direction not in ('both', 'out', 'in'):
            direction = 'both'
        cache_key = (table, name, relation_key, direction)
        if cache_key in self._links_cache:
            return [dict(item) for item in self._links_cache[cache_key]]
        if self._links_provider is None or not table or not name:
            return []
        try:
            result = list(self._links_provider(table, name, relation_key, direction) or [])
        except Exception:  # noqa: BLE001 —— 读取失败不拖垮合同检查
            result = []
        self._links_cache[cache_key] = result
        return [dict(item) for item in result]

    def related(self, table, name, relation_key=None, direction='out') -> list:
        """等价于 :meth:`links` 但只返回对方记录的原始字段列表（丢弃关系属性）。"""
        return [item.get('data') or {} for item in self.links(
            table, name, relation_key, direction)]

    # ------------------------------------------------------------ 旧名别名（已弃用）
    # 只做转发，保证老插件不用改；新插件请用上面的短名。
    def region_of(self, node_name, default: str = ''):
        """已弃用：用 ``ctx.node_region(节点)``。"""
        return self.node_region(node_name, default)

    def region_of_node(self, node_id, default: str = ''):
        """已弃用：用 ``ctx.node_region(节点ID)``。"""
        return self.node_region(node_id, default)

    def city_of(self, node_name, default: str = ''):
        """已弃用：用 ``ctx.node_city(节点)``。"""
        return self.node_city(node_name, default)

    def city_of_node(self, node_id, default: str = ''):
        """已弃用：用 ``ctx.node_city(节点ID)``。"""
        return self.node_city(node_id, default)

    def node_region_map(self) -> dict:
        """已弃用：用 ``ctx.node_regions()``。"""
        return self.node_regions()

    def node_city_map(self) -> dict:
        """已弃用：用 ``ctx.node_cities()``。"""
        return self.node_cities()

    def material_price(self, material, region='', default=None):
        """已弃用：用 ``ctx.price(原料, 区域)``。"""
        return self.price(material, region, default)

    def material_price_map(self, material) -> dict:
        """已弃用：用 ``ctx.prices(原料)``。"""
        return self.prices(material)

    def material_names(self) -> list:
        """已弃用：用 ``ctx.price_names()``。"""
        return self.price_names()

    def item_details(self, table) -> dict:
        """已弃用：用 ``ctx.items(表)``。"""
        return self.items(table)

    def item_detail(self, table, name, default=None):
        """已弃用：用 ``ctx.item(表, 名称)``。"""
        return self.item(table, name, default)


class IndustryContext:
    """产业插件上下文：插件读取本产业字段的当前值。"""

    def __init__(self, fields=None):
        self._fields = fields or {}

    def field(self, key: str, default=None):
        """读取本产业某字段的当前值（``key`` 来自插件 FIELDS）。

        字段不存在/未赋值返回 ``default``。
        """
        return self._fields.get(key, default)
