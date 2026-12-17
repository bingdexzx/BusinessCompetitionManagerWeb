# 行情与 K 线接口

<cite>
**本文档引用的文件**
- [views.py](file://BusinessCompetitionManagerWeb/apps/competition/stock/views.py)
- [services.py](file://BusinessCompetitionManagerWeb/apps/competition/stock/services.py)
- [engine.py](file://BusinessCompetitionManagerWeb/apps/competition/stock/engine.py)
- [models.py](file://BusinessCompetitionManagerWeb/apps/competition/stock/models.py)
- [urls.py](file://BusinessCompetitionManagerWeb/apps/competition/stock/urls.py)
- [urls.py（根路由）](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py)
</cite>

## 目录

1. [简介](#简介)
2. [项目结构与挂载方式](#项目结构与挂载方式)
3. [权限总览](#权限总览)
4. [通用约定与错误格式](#通用约定与错误格式)
5. [端点清单](#端点清单)
6. [GET /stock/stocks — 股票薄列表](#get-stockstocks--股票薄列表)
7. [GET /stock/stocks/{code} — 股票详情](#get-stockstockscodestyle--股票详情)
8. [POST/PATCH/DELETE /stock/stocks/{code} — 股票维护接口](#postpatchdelete-stockstockscodestyle--股票维护接口)
9. [GET /stock/stocks/{code}/candles — K 线](#get-stockstockscodestylecandles--k-线)
10. [changePct 的计算与最新 K 线映射](#changepct-的计算与最新-k-线映射)
11. [resolve_field_value_map 与动态产业字段](#resolve_field_value_map-与动态产业字段)
12. [build_last_candle_map 的 DISTINCT ON 优化](#build_last_candle_map-的-distinct-on-优化)
13. [金额精度：为何统一走 Decimal](#金额精度为何统一走-decimal)
14. [K 线 high/low 合成规则（engine.build_candle）](#k-线-highlow-合成规则enginebuild_candle)
15. [依赖关系分析](#依赖关系分析)
16. [性能注意事项](#性能注意事项)
17. [故障排查手册](#故障排查手册)
18. [结语](#结语)

---

## 简介

本仓库的股票模块面向「比赛域股票市场」，对外暴露 REST 接口用于读取行情、查询 K 线，以及由超级管理员维护股票基础信息。所有接口均以 `/api/competitions/{cid}/stock/...` 为前缀，其中 `cid` 是比赛主键整数。核心实现位于 `apps.competition.stock` 包下：`urls.py` 负责路由，`views.py` 负责 HTTP 处理与权限判断，`services.py` 负责序列化与同步协议，`engine.py` 负责撮合、定价与 K 线构建等纯函数逻辑，`models.py` 描述领域模型（Stock、StockCandle、StockFundsAccount、StockHolding、StockOrder）。

---

## 项目结构与挂载方式

股票路由注册在 `apps.competition.stock.urls.urlpatterns`，并在根路由中以 `include('apps.competition.stock.urls')` 挂载到 `/api/` 之前；因此完整路径为 `/api/competitions/{cid}/stock/...`。注意路由文件中强调：带 `candles` 的路由必须放在 `stocks/{code}` 之前，避免 `/stock/stocks/A/candles` 被误匹配成 `{code}=A/candles` 的参数分支。

```mermaid
graph TB
    Root["根路由<br/>BusinessCompetitionManagerWeb/urls.py"] --> StockUrls["股票模块路由<br/>apps/competition/stock/urls.py"]
    StockUrls --> StocksList["StockListView<br/>GET /stocks"]
    StockUrls --> StockDetail["StockDetailView<br/>GET/PATCH/DELETE /stocks/{code}"]
    StockUrls --> CandlesView["StockCandlesView<br/>GET /stocks/{code}/candles"]
    StockUrls --> Other["book/market/sync/orders/accounts 等其他接口"]
    StockListViews["视图层<br/>views.py"] --> Services["服务层<br/>services.py"]
    Services --> Engine["引擎层<br/>engine.py"]
    Services --> Models["模型层<br/>models.py"]
```

**图示来源**
- [urls.py（根路由）:40-72](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py#L40-L72)
- [urls.py:8-28](file://BusinessCompetitionManagerWeb/apps/competition/stock/urls.py#L8-L28)

**小节来源**
- [urls.py（根路由）:40-72](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py#L40-L72)
- [urls.py:8-28](file://BusinessCompetitionManagerWeb/apps/competition/stock/urls.py#L8-L28)

---

## 权限总览

| 场景 | 权限要求 | 实现位置 |
| --- | --- | --- |
| 读取行情/持仓/委托/资金 | 已认证且为比赛成员（`can_read_competition`） | 视图统一使用 `_require_member = can_read_competition`，每个读方法开头校验 |
| 下单/撤单 | 本人 USER 账户、或所辖公司的 COMPANY 账户（`act.companies`）、或队长对本队公司账户 | `_stock_operable_company_ids`、`account_owned_by_user` |
| 新增/编辑/删除股票 | 仅超级管理员（`can_manage_competition`） | `StockListView.post`、`StockDetailView.patch`、`StockDetailView.delete` |
| 行业 PE 多选候选 | 仅超级管理员 | `PeFieldOptionsView.get` |

失败时统一返回 `{'code','message','details'}`，业务错误使用自定义 `StockError` 携带 `code` 和可选 `status_code`。

**小节来源**
- [views.py:1-60](file://BusinessCompetitionManagerWeb/apps/competition/stock/views.py#L1-L60)
- [views.py:60-105](file://BusinessCompetitionManagerWeb/apps/competition/stock/views.py#L60-L105)
- [views.py:120-205](file://BusinessCompetitionManagerWeb/apps/competition/stock/views.py#L120-L205)
- [services.py:360-420](file://BusinessCompetitionManagerWeb/apps/competition/stock/services.py#L360-L420)

---

## 通用约定与错误格式

- 统一响应包装：普通数据直接返回 dict；分页以 `_page_envelope(items, total, page, pageSize)` 返回 `{items,total,page,pageSize}`。
- 业务错误统一为 `{code,message,details}`，状态码默认为 400，可由 `StockError` 指定。
- 数值解析使用 `_parse_decimal(raw, field, *, min_value=None)`：None/空串视为缺参；`Decimal(str(raw))` 后校验有限值；可设置最小值下限（例如委托价格/数量不小于 0.0001）。
- URL 参数中的非数字页号会自动回退为默认值，不会抛出服务器异常。

```mermaid
flowchart TD
    Start(["请求进入"]) --> Auth["认证 + 比赛成员校验"]
    Auth --> Member{"是否比赛成员?"}
    Member -->|否| Err403["返回 403"]
    Member -->|是| Param["解析查询/请求体参数"]
    Param --> Valid{"参数合法?"}
    Valid -->|否| Err400["返回 400 {code,message,details}"]
    Valid -->|是| Business["执行业务逻辑"]
    Business --> BizOK{"业务成功?"}
    BizOK -->|否| BizErr["返回 StockError.code / message"]
    BizOK -->|是| Ok["返回正常响应"]
```

[此图为通用流程示意，不绑定具体源码]

---

## 端点清单

| 方法 | 路径 | 说明 | 权限 |
| --- | --- | --- | --- |
| GET | `/api/competitions/{cid}/stock/stocks` | 股票薄列表 | 比赛成员 |
| GET | `/api/competitions/{cid}/stock/stocks/{code}` | 股票详情 | 比赛成员 |
| POST | `/api/competitions/{cid}/stock/stocks/{code}` | 新增股票 | 超级管理员 |
| PATCH | `/api/competitions/{cid}/stock/stocks/{code}` | 编辑股票 | 超级管理员 |
| DELETE | `/api/competitions/{cid}/stock/stocks/{code}` | 删除股票 | 超级管理员 |
| GET | `/api/competitions/{cid}/stock/stocks/{code}/candles` | K 线 | 比赛成员 |
| GET | `/api/competitions/{cid}/stock/book` | 我的持仓 + 资金 | 比赛成员 |
| GET | `/api/competitions/{cid}/stock/market` | 市场概览 | 比赛成员 |
| GET | `/api/competitions/{cid}/stock/sync` | 快照/增量同步 | 比赛成员 |
| POST | `/api/competitions/{cid}/stock/orders` | 下单 | 比赛成员 + 账户归属 |
| DELETE | `/api/competitions/{cid}/stock/orders/{id}` | 撤单 | 比赛成员 + 账户归属 |

**小节来源**
- [urls.py:8-28](file://BusinessCompetitionManagerWeb/apps/competition/stock/urls.py#L8-L28)

---

## GET /stock/stocks — 股票薄列表

### curl 示例

```bash
curl "https://your-host/api/competitions/123/stock/stocks?page=2&pageSize=100"
```

### 请求参数

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| page | 整数 | 否 | 1 | 页码，小于 1 时强制为 1 |
| pageSize | 整数 | 否 | 50 | 每页条数，取值范围 [1, 500]，超出上限会钳制为 500 |

### 响应 Schema

```text
{
  "items": [
    {
      "id": 1,
      "code": "ABC",
      "name": "ABC 股份",
      "currentPrice": 12.35,
      "initPrice": 10.0,
      "round": 42,
      "changePct": 2.35,
      "updatedAt": "2026-12-16T09:10:00+08:00"
    }
  ],
  "total": 312,
  "page": 2,
  "pageSize": 100
}
```

### 关键行为

- 返回薄字段：`id/code/name/currentPrice/initPrice/round/changePct/updatedAt`。
- `changePct` 来自该股票**最新一根 K 线的 `change_pct`**；若无对应 K 线则返回 `0.0`。
- 排序固定按 `Stock.code` 升序，`total` 返回全表计数而非当前页计数。

**为什么只返回薄字段？**  
列表/同步协议的定位是「高频扫描 + 表格渲染」。对几百只股票逐只查详情指标、做动态字段求值（有效碳排、幸福度、PE 绑定），会产生大量 ORM 访问与外部数据源调用；而列表通常只需要行情快照。把薄字段作为默认面，可以让前端拉列表更快、服务端压力更低，详情页面再通过 `{code}` 详情接口按需加载 `totalShares/initNetProfit/industryPE/effectiveCurrentCarbon` 等全量指标。这也是整个模块遵循的设计约束：**列表与增量同步只带薄字段，详情才给全字段**。

**小节来源**
- [views.py:110-140](file://BusinessCompetitionManagerWeb/apps/competition/stock/views.py#L110-L140)
- [services.py:126-150](file://BusinessCompetitionManagerWeb/apps/competition/stock/services.py#L126-L150)
- [services.py:400-464](file://BusinessCompetitionManagerWeb/apps/competition/stock/services.py#L400-L464)

---

## GET /stock/stocks/{code} — 股票详情

### curl 示例

```bash
curl "https://your-host/api/competitions/123/stock/stocks/ABC"
```

### 响应 Schema（节选关键字段）

```text
{
  "id": 1,
  "code": "ABC",
  "name": "ABC 股份",
  "totalShares": 50000.0,
  "initNetProfit": 1200000.0,
  "industryPE": 18.5,
  "currentCarbon": 12.3,
  "industryAvgCarbon": 15.0,
  "happiness": 72.0,
  "carbonFieldRef": "{\"region\":\"A\",\"cardId\":\"c1\"}",
  "happinessFieldRef": "{\"region\":\"B\",\"cardId\":\"c2\"}",
  "industryAvgCarbonRefs": [{"region":"A","cardId":"c3"}],
  "peFieldRefs": [],
  "initPrice": 10.0,
  "currentPrice": 12.35,
  "round": 42,
  "createdAt": "...",
  "updatedAt": "...",
  "effectiveCurrentCarbon": 12.1,
  "effectiveHappiness": 70.8,
  "effectiveIndustryAvgCarbon": 14.5,
  "effectivePb": 18.5,
  "changePct": 2.35,
  "changePrice": 0.35,
  "volume": 1250.0
}
```

### 字段语义

| 字段 | 含义 |
| --- | --- |
| `totalShares` | 总股本（万股，Decimal 存储） |
| `initNetProfit` | 初始净利润（万元，Decimal 存储） |
| `industryPE` | 行业 PE，来源于 PE 绑定产业字段的平均值；无有效绑定时显示库内最近一次行业 PE（每轮推进时随机 0~20） |
| `carbonFieldRef` / `happinessFieldRef` | 区域总览卡片引用，格式为 `{"region","cardId"}` |
| `industryAvgCarbonRefs` | 区域平均碳排多选项数组 |
| `peFieldRefs` | PE 绑定产业字段值的多选型 |
| `effectiveCurrentCarbon` | 若 `carbonFieldRef` 命中实时卡片值，则使用该值，否则回退 `current_carbon` |
| `effectiveHappiness` | 同上，优先动态值，回退 `happiness` |
| `effectiveIndustryAvgCarbon` | 多个区域卡片值的平均，保留两位小数，无命中时回退 `industry_avg_carbon` |
| `effectivePb` | 有效 PB：有 `peFieldRefs` 绑定用绑定值平均，否则用 `industry_pe` |
| `changePrice` | `close - open` 四舍五入到 0.01 |
| `volume` | 最新 K 线的成交量 |

**小节来源**
- [views.py:142-190](file://BusinessCompetitionManagerWeb/apps/competition/stock/views.py#L142-L190)
- [services.py:150-200](file://BusinessCompetitionManagerWeb/apps/competition/stock/services.py#L150-L200)
- [engine.py:527-555](file://BusinessCompetitionManagerWeb/apps/competition/stock/engine.py#L527-L555)

---

## POST/PATCH/DELETE /stock/stocks/{code} — 股票维护接口

### 共享 curl 示例

```bash
# 新增（需 code + name）
curl -X POST "https://your-host/api/competitions/123/stock/stocks" \
  -H "Authorization: Bearer ..." \
  -H "Content-Type: application/json" \
  -d '{"code":"XYZ","name":"XYZ 制造","initPrice":8.0,"totalShares":20000}'

# 编辑（PATCH，可改 code，但不可重复）
curl -X PATCH "https://your-host/api/competitions/123/stock/stocks/ABC" \
  -H "Authorization: Bearer ..." \
  -H "Content-Type: application/json" \
  -d '{"name":"ABC 科技","industryPE":20.0}'

# 删除
curl -X DELETE "https://your-host/api/competitions/123/stock/stocks/XYZ" \
  -H "Authorization: Bearer ..."
```

### 参数校验规则

| 操作 | 必填字段 | 其他规则 |
| --- | --- | --- |
| POST | `code`、`name` | `code` 必须全局唯一；`currentPrice` 未提供时取 `initPrice`；`totalShares`/`initNetProfit`/`initPrice`/`currentPrice` 走 Decimal 校验 |
| PATCH | 无 | 只更新提供的字段；若提交新 `code`，校验不与其它股票重复；价格/股本类字段走 `_parse_decimal` 校验 |
| DELETE | 无 | 存在挂单或持仓时报错并拒绝删除 |

### 删除拒绝条件

- 存在任何委托单（`StockOrder`）→ 报错。
- 存在任何持仓（`StockHolding`）→ 报错。
- 股票不存在 → 返回 404。
- 非超级管理员 → 返回 403。

### 新增/编辑后的响应

返回管理侧序列化的股票对象，包含 `id/code/name/totalShares/initNetProfit/industryPe/currentCarbon/industryAvgCarbon/happiness/initPrice/currentPrice/round/peFieldRefs/carbonFieldRef/happinessFieldRef/industryAvgCarbonRefs`。

```mermaid
flowchart TD
    MStart(["POST/PATCH/DELETE"]) --> Super{"是否超级管理员?"}
    Super -->|否| S403["返回 403"]
    Super -->|是| Find["按 code 查找股票"]
    Find --> Found{"找到股票?"}
    Found -->|否| S404["返回 404"]
    Found -->|是| Action{"操作类型?"}
    Action -->|POST| CheckDup["校验 code 是否重复"]
    CheckDup -->|重复| SDup["返回 code 已存在"]
    CheckDup -->|唯一| SaveNew["保存并 201"]
    Action -->|PATCH| PatchApply["应用字段 + 重复 code 校验"]
    PatchApply --> SavePatch["保存并返回"]
    Action -->|DELETE| HasOrders{"是否有委托单?"}
    HasOrders -->|有| SBlock["返回不能删除"]
    HasOrders -->|无| HasHold{"是否有持仓?"}
    HasHold -->|有| SBlock
    HasHold -->|无| DoDelete["删除并返回 ok"]
```

**图示来源**
- [views.py:140-205](file://BusinessCompetitionManagerWeb/apps/competition/stock/views.py#L140-L205)
- [views.py:607-645](file://BusinessCompetitionManagerWeb/apps/competition/stock/views.py#L607-L645)

**小节来源**
- [views.py:140-205](file://BusinessCompetitionManagerWeb/apps/competition/stock/views.py#L140-L205)
- [views.py:607-645](file://BusinessCompetitionManagerWeb/apps/competition/stock/views.py#L607-L645)
- [views.py:645-670](file://BusinessCompetitionManagerWeb/apps/competition/stock/views.py#L645-L670)

---

## GET /stock/stocks/{code}/candles — K 线

### curl 示例

```bash
# 第 1 页
curl "https://your-host/api/competitions/123/stock/stocks/ABC/candles?fromRound=10&limit=100"

# 续拉下一页
curl "https://your-host/api/competitions/123/stock/stocks/ABC/candles?fromRound=110&limit=100"
```

### 请求参数

| 参数 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| fromRound | 整数 | 0 | 查询起点，**严格大于**该轮次；非数字立即返回 400 |
| limit | 整数 | 200 | 本次最大返回条数；被钳制到 `[1, 2000]` |

### 响应 Schema

```text
{
  "items": [
    {
      "id": 1001,
      "stockCode": "ABC",
      "round": 11,
      "open": 10.00,
      "high": 10.50,
      "low": 9.80,
      "close": 10.25,
      "changePct": 2.50,
      "volume": 1250.0,
      "updatedAt": "..."
    }
  ],
  "hasMore": true,
  "nextFromRound": 110
}
```

### keyset 分页：为什么不用 OFFSET

- 实现方式是 `round__gt=fromRound` 配合 `order_by('round')`，即「从上一根之后继续取」。
- `limit` 先取 `limit+1` 条，再裁剪出前 `limit` 条：超过就说明还有后续数据，于是置 `hasMore=true`。
- 下一页把 `nextFromRound`（当前返回区间的最后一根 K 线的 `round`）传给下一次请求，形成稳定游标。
- 不使用 OFFSET 的原因是：随着数据增长，OFFSET N 要跳过 N 行，代价随偏移增大线性上升；而 keyset 基于索引列 `round` 做 range scan，每次只扫需要的区间，翻页稳定性也更好。

**小节来源**
- [views.py:209-245](file://BusinessCompetitionManagerWeb/apps/competition/stock/views.py#L209-L245)
- [services.py:200-218](file://BusinessCompetitionManagerWeb/apps/competition/stock/services.py#L200-L218)

---

## changePct 的计算与最新 K 线映射

### 列表层面的 changePct

`StockListView.get` 取出当前页 `Stock`，用 `build_last_candle_map([s.id])` 批量取最后 K 线，再经 `serialize_stock_thin(stock, float(candle_map[s.id].change_pct) if s.id in candle_map else 0.0)` 填充 `changePct`。

### 详情层面的 changePct

详情接口中，`changePct`、`changePrice`、`volume` 均来自最新 K 线：

- `changePct = candle.change_pct`（若不存在为 0）；
- `changePrice = round2(close - open)`；
- `volume = candle.volume`。

### 底层计算口径

`build_candle` 内部按 `((close - open) / open * 100)` 计算涨跌幅，并使用 `ROUND_HALF_UP` 量化到 `0.01`；当 `open == 0` 时返回 `0`。也就是说，`changePct` 表示「相对于开盘价的比例变化百分比」，而不是绝对差额。

**小节来源**
- [views.py:122-138](file://BusinessCompetitionManagerWeb/apps/competition/stock/views.py#L122-L138)
- [services.py:150-200](file://BusinessCompetitionManagerWeb/apps/competition/stock/services.py#L150-L200)
- [engine.py:284-295](file://BusinessCompetitionManagerWeb/apps/competition/stock/engine.py#L284-L295)

---

## resolve_field_value_map 与动态产业字段

股票支持把「碳排」「幸福度」「区域平均碳排」「PE」通过 JSON 引用绑定到**区域总览卡片的实时值**，而不只是存静态数值：

- `carbon_field_ref`：形如 `{"region":"A","cardId":"c1"}`。
- `happiness_fieldRef`：同上。
- `industryAvgCarbonRefs`：数组，多个区域卡片值的平均值。
- `peFieldRefs`：公司 × 产业字段的当前值，PE 取选中值的平均；没有有效绑定时回退 `industry_pe`（每轮推进时随机 0~20）。

`resolve_field_value_map(competition_id)` 会从 `apps.competition.regions.services.map_overview` 或 `basedata` 的 `map_overview` 数据源解析出 `{region}:{cardId} -> value` 映射。任一数据源导入失败都会记录日志并返回空映射，从而保证 `effective_*` 函数能安全回退。

`effective_carbon` / `effective_happiness` / `effective_industry_avg_carbon` 三个函数会先从 `field_map` 按 region+cardId 取实时值，若命中则是数值型则采用，否则全部回落到 `stock` 上的静态字段。这样配置了动态绑定的股票会在详情页展示实时值，而未配置或未命中的仍稳定展示数据库旧值。

**小节来源**
- [engine.py:424-478](file://BusinessCompetitionManagerWeb/apps/competition/stock/engine.py#L424-L478)
- [engine.py:500-555](file://BusinessCompetitionManagerWeb/apps/competition/stock/engine.py#L500-L555)
- [services.py:150-200](file://BusinessCompetitionManagerWeb/apps/competition/stock/services.py#L150-L200)

---

## build_last_candle_map 的 DISTINCT ON 优化

`build_last_candle_map(stock_ids)` 接受一批股票 ID，返回 `{stock_id: candle}` 字典，供列表和同步场景一次性取得所有股票的最新 K 线。其查询方式为：

- 过滤 `stock_id__in=[...]`
- `order_by('stock_id', '-round')`
- `.distinct('stock_id')`

PostgreSQL 的 `DISTINCT ON (stock_id)` 能在有序结果上做一次去重，等价于按 `stock_id` 分组后取每组 `round` 最大的那条。**由于 ORDER BY 前缀包含 `stock_id`，可以复用唯一的 `(stock, round)` 约束索引进行一次扫描**，避免了「N 只股票 → N 次 Subquery」的 N+1 问题。根据注释，500 只股票的场景从约 200ms+ 降至约 5ms，对行情列表这种批量接口意义显著。

**小节来源**
- [services.py:395-415](file://BusinessCompetitionManagerWeb/apps/competition/stock/services.py#L395-L415)
- [models.py:180-207](file://BusinessCompetitionManagerWeb/apps/competition/stock/models.py#L180-L207)

---

## 金额精度：为何统一走 Decimal

股票领域对金额/股本/价格高度敏感，因此在多个层面都显式选择 `Decimal`：

| 位置 | 类型 | 原因 |
| --- | --- | --- |
| `Stock.total_shares` / `init_net_profit` / `init_price` / `current_price` | `DecimalField(max_digits=60, decimal_places=4)` | 股本/净利润/价格必须精确，不能因浮点累计误差导致账面失衡 |
| `StockFundsAccount.cash_balance` | `DecimalField(max_digits=60, decimal_places=4)` | 成交累计误差可能达到万元级，必须精确到分 |
| `StockHolding.shares` / `cost_price` | `DecimalField` | 撮合累加会漂；同时带 `shares >= 0` 检查约束，防止 bug 产生负持仓 |
| `StockOrder.price/quantity/amount` | `DecimalField` | 委托价、数量、金额必须精确 |
| `StockCandle.open/high/low/close/change_pct/volume` | `DecimalField` | K 线价格与涨跌幅必须精确 |
| `round2` | Python `Decimal` 运算 | 在 `localcontext(prec=70)` 下 quantize 到 `0.01`；默认 context 精度 28 位在对极大数值时会抛 `InvalidOperation`，已被 `except` 吞掉过导致现金归零的事故 |
| 入参解析 | `_parse_decimal` | 用 `Decimal(str(raw))` 构造，禁止非法值与无穷大 |
| 初始价 | `compute_init_price` | 严格按 `ROUND(initNetProfit*10000 / totalShares / industryPE, 2)` 计算，`industry_pe<=0` 或 `total_shares<=0` 记录告警并返回 0 |

此外，模块注释明确指出：**多库适配不建跨库外键**，用户/公司 ID 以 `BigIntegerField` 保存为整数引用，同库 FK 保留；并且所有表的 `updated_at` 均建有索引，供 delta 同步的 `ORDER BY updated_at, id` 取数。

**小节来源**
- [models.py:1-22](file://BusinessCompetitionManagerWeb/apps/competition/stock/models.py#L1-L22)
- [models.py:24-100](file://BusinessCompetitionManagerWeb/apps/competition/stock/models.py#L24-L100)
- [models.py:100-180](file://BusinessCompetitionManagerWeb/apps/competition/stock/models.py#L100-L180)
- [models.py:180-207](file://BusinessCompetitionManagerWeb/apps/competition/stock/models.py#L180-L207)
- [engine.py:65-100](file://BusinessCompetitionManagerWeb/apps/competition/stock/engine.py#L65-L100)
- [engine.py:399-438](file://BusinessCompetitionManagerWeb/apps/competition/stock/engine.py#L399-L438)
- [views.py:55-88](file://BusinessCompetitionManagerWeb/apps/competition/stock/views.py#L55-L88)

---

## K 线 high/low 合成规则（engine.build_candle）

`build_candle(open_, close, round_, theoretical, limit_pct, upper_pct, lower_pct, trade_high, trade_low)` 是 K 线字段的主要生产者。其行为要点如下：

1. **限幅边界**：以上/下跌幅度 `upper_pct` / `lower_pct` 计算 `upper` 与 `lower`（基于 `open_` 并通过 `round2` 取整到 0.01）。
2. **K 线实体范围**：`body_high = max(open_, close)`、`body_low = min(open_, close)`，作为 high/low 初始值。
3. **理论价介入**：如果传入 `theoretical` 且为有限值，会被夹到 `[lower, upper]` 范围内，然后参与 `high = max(high, t)`、`low = min(low, t)`。
4. **真实成交价极值介入**：`trade_high` / `trade_low` 本轮真实成交价的最高/最低价同样被夹到限幅后扩展 high/low。注释指出贴限价的成交可能超出「实体+理论价+噪声」的合成范围，因此必须如实反映在 K 线上。
5. **影线长度估算**：有三种优先级——
   - 优先真实成交价范围：base_wick = 成交价范围 × (0.3 ~ 0.7，含确定性伪随机扰动)。
   - 其次理论价偏差：base_wick = abs(theoretical − close) × (0.5 ~ 1.0)。
   - 最后使用股价百分比近似变化量。
6. **最终 high/low**：在上步基础上叠加向上/向下随机因子，再夹回 `[lower, upper]`。
7. **涨跌幅**：`((close - open) / open * 100)` 量化到 `0.01`，`open == 0` 时返回 0。

在撮合推进中，`engine.advance_one_stock` 会为每一只股票调用 `build_candle`，并把买单侧合计成交量写入 `StockCandle.volume`。

```mermaid
flowchart TD
    Enter(["build_candle(open, close, round, theoretical, ... )"]) --> Bounds["按上下限算 upper/lower"]
    Bounds --> Body["实体范围 body_high/body_low"]
    Body --> Theory{"有无可信的理论价?"}
    Theory -->|有| MergeTheo["把理论价夹到限幅内并扩展 high/low"]
    Theory -->|无| TradeCheck
    MergeTheo --> TradeCheck{"有无真实成交价极值?"}
    TradeCheck -->|有| MergeTrade["把 trade_high/trade_low 夹限幅并扩展 high/low"]
    TradeCheck -->|无| Wick
    MergeTrade --> Wick["计算影线 base_wick"]
    Wick --> AddNoise["叠加随机因子 up/down wick"]
    AddNoise --> Clamp["夹回 [lower, upper] 并 round2"]
    Clamp --> ChangePct["按 open 计算 changePct"]
    ChangePct --> Return(["返回 {round,open,high,low,close,changePct}"])
```

**图示来源**
- [engine.py:204-316](file://BusinessCompetitionManagerWeb/apps/competition/stock/engine.py#L204-L316)
- [engine.py:1690-1705](file://BusinessCompetitionManagerWeb/apps/competition/stock/engine.py#L1690-L1705)

**小节来源**
- [engine.py:204-316](file://BusinessCompetitionManagerWeb/apps/competition/stock/engine.py#L204-L316)
- [engine.py:1690-1705](file://BusinessCompetitionManagerWeb/apps/competition/stock/engine.py#L1690-L1705)
- [models.py:180-207](file://BusinessCompetitionManagerWeb/apps/competition/stock/models.py#L180-L207)

---

## 依赖关系分析

```mermaid
graph TB
    Views["views.py<br/>HTTP + 权限 + 校验"] --> Service["services.py<br/>序列化 + last_candle_map + sync"]
    Views --> Engine["engine.py<br/>撮合/定价/价格/field_map"]
    Views --> Models["models.py<br/>Stock/Candle/Holding/Order/Account"]
    Service --> Engine
    Service --> Models
    Engine --> Models
    Urls["urls.py"] --> Views
```

**图示来源**
- [views.py:25-55](file://BusinessCompetitionManagerWeb/apps/competition/stock/views.py#L25-L55)
- [services.py:1-25](file://BusinessCompetitionManagerWeb/apps/competition/stock/services.py#L1-L25)
- [engine.py:1-25](file://BusinessCompetitionManagerWeb/apps/competition/stock/engine.py#L1-L25)
- [urls.py:8-28](file://BusinessCompetitionManagerWeb/apps/competition/stock/urls.py#L8-L28)

**小节来源**
- [views.py:25-55](file://BusinessCompetitionManagerWeb/apps/competition/stock/views.py#L25-L55)
- [services.py:1-25](file://BusinessCompetitionManagerWeb/apps/competition/stock/services.py#L1-L25)
- [engine.py:1-25](file://BusinessCompetitionManagerWeb/apps/competition/stock/engine.py#L1-L25)

---

## 性能注意事项

- **薄字段优先**：列表和同步默认只输出薄字段，详情再加载动态字段求值。
- **DISTINCT ON 单次扫描**：`build_last_candle_map` 避免 N+1 Subquery，批取数百只股票的最近 K 线成本极低。
- **keyset 分页**：K 线与同步均采用 `ORDER BY ... LIMIT n+1` 模式，避免 OFFSET 随翻页增长而退化。
- **限量保护**：`_pagination` 把 `pageSize` 限制在 [1, 500]，K 线 `limit` 钳制在 [1, 2000]。
- **推送只做信号**：`broadcast_stock_updated` 仅推送 `type`/`round`/`serverTime`，数据由客户端自行拉取，避免广播风暴。
- **大数安全上下文**：`round2` 使用 `localcontext(prec=70)` 并在捕获异常后返回 `Decimal("0")`，避免因超大值量化失败而产生隐蔽错误。

**小节来源**
- [views.py:45-58](file://BusinessCompetitionManagerWeb/apps/competition/stock/views.py#L45-L58)
- [views.py:217-245](file://BusinessCompetitionManagerWeb/apps/competition/stock/views.py#L217-L245)
- [services.py:1-20](file://BusinessCompetitionManagerWeb/apps/competition/stock/services.py#L1-L20)
- [engine.py:65-100](file://BusinessCompetitionManagerWeb/apps/competition/stock/engine.py#L65-L100)

---

## 故障排查手册

| 现象 | 可能原因 | 处理方式 |
| --- | --- | --- |
| 返回列表为空 | 非比赛成员或被踢 | 检查鉴权 token 与比赛成员关系 |
| 详情 404：股票不存在 | `code` 拼写错误或尚未创建 | 先用 `/stock/stocks` 列出确认；或改为 POST 创建 |
| K 线 404：股票不存在 | `fromRound` 对应的股票已被删除或 `code` 错误 | 核对 `code` |
| 400：`fromRound` 不是合法整数 | 传入了小数、字符串或非数字 | 改为整数，例如 `fromRound=10` |
| K 线超限 | `limit` 超过 2000 | 服务端会钳制到 2000；如需更大请分批查询 |
| 删除股票报“存在委托单/持仓” | 该股票仍有挂单或持仓 | 先撤单/减仓；这些是数据一致性保护 |
| 新增股票报 code 已存在 | 全局 unique(code) 约束 | 更换 code 或在管理端编辑现有记录 |
| 编辑股票报 code 已存在 | PATCH 修改后的 `code` 与其他股票冲突 | 检查其他代码是否占用了目标 code |
| 下单报委托价超幅 | 报价超出当前价的 ±限幅 | 在 `±limitPct`（默认 10%）范围内报价 |
| 下单报“现金余额不足/持仓不足” | 未成交挂单占用的资源已耗尽 | 查看订单明细并减少挂单 |
| 下单报“无权操作该资金账户” | 账户归属不属于本人、本队公司或所辖公司 | 使用允许的 ACCOUNT 或切换身份 |
| 撤销报 409：轮次推进进行中 | 正在 advance_round，与撮合引擎并发互斥 | 稍后重试 |
| 涨跌幅 0 或不符合预期 | 尚无 K 线；或开盘价为 0 | 等待首轮撮合生成 K 线后刷新 |

**关于“超限幅委托应在下单时拦截而非查询时拦截”**：限额（`limitPct`/`upperLimitPct`/`lowerLimitPct`）是**交易约束**，应当在校验委托价并落单的同一事务中判定，而不是放在行情查询接口里判断。这样做的好处是：查询接口只做展示与检索，不应改变业务语义；而一旦成交约束被放到查询中，就会让行情数据的正确性依赖于一个与交易强相关的副作用，且在并发场景下容易因“查时合法、下单时已变化”造成不一致。当前实现正是把价格上下限计算与挂单占用校验放在 `_create_order` 的原子事务内完成：先根据 `stock.current_price` 与配置计算 `upper_limit` / `lower_limit`，再在 `comp_atomic()` 内锁账户行、统计未完成挂单、扣除可用资金或持仓，最后才创建 `StockOrder`。

**小节来源**
- [views.py:142-205](file://BusinessCompetitionManagerWeb/apps/competition/stock/views.py#L142-L205)
- [views.py:209-245](file://BusinessCompetitionManagerWeb/apps/competition/stock/views.py#L209-L245)
- [views.py:410-505](file://BusinessCompetitionManagerWeb/apps/competition/stock/views.py#L410-L505)
- [engine.py:204-316](file://BusinessCompetitionManagerWeb/apps/competition/stock/engine.py#L204-L316)

---

## 结语

行情与 K 线接口的整体设计围绕三件事展开：**薄字段高效浏览、详情按需求值、交易强一致落地**。列表与同步协议刻意屏蔽高成本的动态字段与深度指标，由详情与业务端按需加载；K 线采用 keyset 分页与 `DISTINCT ON` 索引扫描，保证批量行情在高并发下的稳定性；所有金额/股本/价格统一走 `Decimal`，并由 `round2` 在安全上下文下量化，从根本上规避浮点累计误差。`build_candle` 把限价、理论价与真实成交极值结合起来决定 high/low，既反映真实市场又保持可解释的价格区间。读写分离的权限模型（成员可读、超级管理员可写）与 `code` 唯一性、库存占用检测共同构成数据安全边界。