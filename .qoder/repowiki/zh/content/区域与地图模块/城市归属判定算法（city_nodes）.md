# 城市归属判定算法（city_nodes）

<cite>
**本文引用的文件**
- [city_nodes.py](file://BusinessCompetitionManagerWeb/apps/competition/regions/city_nodes.py)
- [tests_city_nodes.py](file://BusinessCompetitionManagerWeb/apps/competition/regions/tests_city_nodes.py)
- [assign_map_cities.py](file://BusinessCompetitionManagerWeb/apps/competition/management/commands/assign_map_cities.py)
- [nodes.py](file://BusinessCompetitionManagerWeb/apps/competition/regions/nodes.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构中的位置](#项目结构中的位置)
3. [核心数据结构与模块职责](#核心数据结构与模块职责)
4. [完整判定流程总览](#完整判定流程总览)
5. [后缀列表与去后缀逻辑](#后缀列表与去后缀逻辑)
6. [五步命名判定规则详解](#五步命名判定规则详解)
7. [编辑距离小于等于一的实现细节](#编辑距离小于等于一的实现细节)
8. [最近坐标兜底与区域回填](#最近坐标兜底与区域回填)
9. [assign_nodes_to_cities 参数与返回值](#assign_nodes_to_cities-参数与返回值)
10. [city_index 索引构建方式](#city_index-索引构建方式)
11. [矿点的特殊分支](#矿点的特殊分支)
12. [dry_run 验证调用示例](#dry_run-验证调用示例)
13. [未匹配结果排查思路](#未匹配结果排查思路)
14. [批量 save 的性能优化](#批量-save-的性能优化)
15. [常见问题与故障排除](#常见问题与故障排除)
16. [结论](#结论)

## 引言

该文档说明「城市归属判定算法」，即把地图中的车站、机场、码头、高速口、矿点等节点自动归属到所属城市的实现。算法按「命名规律优先、模糊纠错、首字兜底、坐标就近最后补漏」的层次进行判断；每条命中路径都会记录到规则统计中，便于人工复核。

算法的关键约束是：

- 城市点位节点本身不进入归属流程。
- 行政区划分节点也不参与。
- 普通设施节点先用名字判定；无法确定时再用坐标附近的城市兜底。
- 矿点只使用导入时写入的 `city` 属性，不做任何坐标猜测。
- 默认跳过已有 `city` 的节点，除非显式开启覆盖。

## 项目结构中的位置

该算法位于竞赛子应用的地区功能中，是一个独立的工具模块：

```mermaid
graph TB
    subgraph "竞赛应用 regions"
        CN["city_nodes.py<br/>命名解析、最近城市、汇总返回"]
        ND["nodes.py<br/>区域名称标准化函数"]
        TC["tests_city_nodes.py<br/>命名规则、误别字、矿点、dry_run 等用例"]
    end
    subgraph "管理命令层"
        MC["assign_map_cities.py<br/>命令行入口"]
    end
    subgraph "基础数据模型"
        MN["MapNode<br/>地图节点实体"]
    end
    MC --> CN
    CN --> ND
    CN --> MN
    TC --> CN
```

图中没有显示具体代码内容，仅表达实际文件的组织关系。

**图表来源**
- [city_nodes.py:1-176](file://BusinessCompetitionManagerWeb/apps/competition/regions/city_nodes.py#L1-L176)
- [tests_city_nodes.py:1-106](file://BusinessCompetitionManagerWeb/apps/competition/regions/tests_city_nodes.py#L1-L106)
- [assign_map_cities.py:1-64](file://BusinessCompetitionManagerWeb/apps/competition/management/commands/assign_map_cities.py#L1-L64)

本模块直接依赖基础数据模块中的 `MapNode` 和地区功能中的名称标准化函数，不直接对外暴露复杂服务接口，主要由管理命令或测试调用。

**章节来源**
- [city_nodes.py:1-176](file://BusinessCompetitionManagerWeb/apps/competition/regions/city_nodes.py#L1-L176)
- [assign_map_cities.py:1-64](file://BusinessCompetitionManagerWeb/apps/competition/management/commands/assign_map_cities.py#L1-L64)

## 核心数据结构与模块职责

| 元素 | 作用 | 关键行为 |
|---|---|---|
| `SUFFIXES` | 设施名与方位后缀清单 | 长的前缀先匹配，避免把「国际机场」错误拆解为「机场」 |
| `CITY_NODE_TYPE` | 城市点位节点类型名常量 | 用于从节点表中提取 `{城市名: 区域名}` 索引 |
| `MINE_NODE_TYPE` | 矿点节点类型名常量 | 命中后直接走导入属性分支 |
| `EXCLUDED_NODE_TYPES` | 不参与归属的节点类型 | 包含城市点位和行政区域划分 |
| `_edit_distance_within_one` | 编辑距离短判 | 判断两个中文名称是否相等、差一字、或多出一个字 |
| `_strip_suffix` | 去后缀 | 从左向右按 `SUFFIXES` 尝试删除尾部 |
| `city_index` | 城市索引构造器 | 扫描所有城市点位节点，得到 `{标准城市名: 标准区域名}` |
| `_resolve_by_name` | 命名五步判定 | 返回 `(城市名, 规则名)` |
| `_nearest_city` | 最近坐标兜底 | 优先同省，再全量最近 |
| `assign_nodes_to_cities` | 主过程 | 遍历节点、执行判定、汇总统计、必要时落库 |

其中城市点和行政区节点会被排除在常规查询之外，而矿点会走独立分支。

**章节来源**
- [city_nodes.py:22-34](file://BusinessCompetitionManagerWeb/apps/competition/regions/city_nodes.py#L22-L34)

## 完整判定流程总览

一次归属请求的整体顺序如下：

```mermaid
flowchart TD
    Start["进入 assign_nodes_to_cities"] --> Index["加载城市索引 city_index"]
    Index --> PrepareCityPoints["加载城市点位坐标 pool"]
    PrepareCityPoints --> BuildQuery["构造节点查询"]
    BuildQuery --> Iterate{"还有待处理节点吗"}
    Iterate -->|"否"| Return["返回 cities、updated、rules、unmatched、dryRun"]
    Iterate -->|"是"| SkipCheck{"已有 city<br/>且未开启 overwrite"}
    SkipCheck -->|"跳过"| NextNode["进入下一个节点"]
    SkipCheck -->|"继续"| MineCheck{"是矿点吗"}
    MineCheck -->|"是"| AttributeBranch["用 node.city 作为归属"]
    MineCheck -->|"否"| NameBranch["_resolve_by_name 命名判定"]
    AttributeBranch --> FallbackCheck{"use_nearest<br/>且非矿点"}
    NameBranch --> FallbackCheck
    FallbackCheck -->|"是"| Nearest["_nearest_city 最近城市"]
    FallbackCheck -->|"否"| RecordRule["统计规则"]
    Nearest --> RecordRule
    RecordRule --> UnmatchedCheck{"有城市名吗"}
    UnmatchedCheck -->|"没有"| CollectUnmatched["记录 unmatched"]
    UnmatchedCheck -->|"有"| UpdateCheck{"需要更新字段吗"}
    UpdateCheck -->|"无变化"| NextNode
    UpdateCheck -->|"有"| Save["update_fields 落库或 dry_run 计数"]
    Save --> NextNode
    CollectUnmatched --> NextNode
    NextNode --> Iterate
```

**图表来源**
- [city_nodes.py:112-176](file://BusinessCompetitionManagerWeb/apps/competition/regions/city_nodes.py#L112-L176)
- [city_nodes.py:65-110](file://BusinessCompetitionManagerWeb/apps/competition/regions/city_nodes.py#L65-L110)

每次判定完成后都会递增对应规则计数。若最终仍无城市名，则追加一条 `unmatched` 明细；若有城市名但未改变现有值，也会计入 `updated` 计数，只是不会写库。

## 后缀列表与去后缀逻辑

### SUFFIXES 匹配顺序

`SUFFIXES` 是 Python 元组，Python 字符串比较和列表遍历的顺序决定了其优先级。长设施名的规则在前，短方位词在后：

| 批次 | 示例 | 设计意图 |
|---|---|---|
| 国际级机场 | 国际机场 | 保证「樟港国际机场」整体被识别，不被拆成「樟港机」「场」等中间形态 |
| 方位机场 | 南部机场、北部机场、东部机场、西部机场 | 区分机场方向 |
| 港口类设施 | 国际码头、国内码头 | 优先匹配港口大类 |
| 通用设施 | 机场、码头、车站、火车站、高速口 | 覆盖常用设施结尾 |
| 组合方位 | 东南、西南、东北、西北 | 让复合方位比单个方向先匹配 |
| 单字设施 | 港、站 | 匹配「XX港」「XX站」 |
| 单字方位 | 东、南、西、北 | 最后兜底，防止提前截断城市名 |

因此「漳港北」会先尝试较长后缀。由于后缀检查要求剩余部分长度大于后缀自身长度，只有真正带有可去后缀的名称才会被裁剪。

### _strip_suffix 的行为

`_strip_suffix` 对输入名称从头到尾枚举 `SUFFIXES`，当名称以某个后缀结尾且去掉后缀后仍非空时，返回去掉后缀的前缀；否则返回原名称。这意味着：

- 输入不含任何受管后缀时，不做修改。
- 输入为空或长度等于后缀长度时，也不做修改。
- 最长有效后缀优先。

这个输出主要用于「suffix-strip」「fuzzy-region」「first-char-region」三步比较，而不是永久改写原始节点名。

**章节来源**
- [city_nodes.py:26-34](file://BusinessCompetitionManagerWeb/apps/competition/regions/city_nodes.py#L26-L34)
- [city_nodes.py:50-57](file://BusinessCompetitionManagerWeb/apps/competition/regions/city_nodes.py#L50-L57)

## 五步命名判定规则详解

`_resolve_by_name` 接收节点名、节点所在区域以及完整城市索引，返回 `(城市名, 规则名)`。

### 第一步：prefix 最长前缀匹配

先把节点名通过 `region_nodes.normalize_region_name` 标准化，然后按城市名长度降序遍历所有城市名。只要标准化后的节点名以某城市名开头，就命中 `prefix`。

按城市名长度降序排序，是为了让「樟港市」这样的候选优先生效，从而优先选择更长、更具体的前缀。

### 第二步：suffix-strip 去后缀后完全相等

取标准化名称经 `_strip_suffix` 处理后得到的结果，再分别检查：

- 去掉后缀的名称是否在 `{城市名: 区域名}` 字典中。
- 原始标准化名称是否已在字典中。

两条命中路径都返回 `suffix-strip`。该步骤的核心用途是消除「松平南」「樟港北港」「北安国际机场」等名称中的方位和设施尾缀。

### 第三步：fuzzy-region 同省编辑距离小于等于一

若前两步失败，则先过滤出与当前节点同区域的所有城市名。对这部分候选依次执行 `_edit_distance_within_one(city, stripped)`。

这一层的输入是「去后缀名称」。因此「漳港北」去后缀后得到「漳港」，与目标城「樟港」的编辑距离为 1，仍可命中 `fuzzy-region`。

### 第四步：first-char-region 同省首字兜底

若同一省内仍存在无法靠编辑距离解决的差异，则改用「城市名首字相同」作为最后兜底。

它同样只在同一区域内查找，并且比较的是 `stripped` 的首字符，而不是原始名称首字符。这样可以让去除设施后缀之后的核心地名参与兜底判断。

### 第五步：隐含 fallback——不在这里返回 nearest

注意一个容易被误解的点：`_resolve_by_name` 内部不执行最近坐标判断。它的最终结果是 `( '', 'unmatched' )`。最近坐标发生在外层 `assign_nodes_to_cities` 中，由 `use_nearest` 和节点类型共同决定。

因此完整的五层语义是：

| 层级 | 方法 | 匹配范围 | 成功结果 |
|---|---|---|---|
| 1 | prefix | 全部城市，最长前缀优先 | `prefix` |
| 2 | suffix-strip | 全部城市 | `suffix-strip` |
| 3 | fuzzy-region | 同省城市 | `fuzzy-region` |
| 4 | first-char-region | 同省城市 | `first-char-region` |
| 5 | nearest | 全部城市点位坐标 | `nearest` 或 `unmatched` |

```mermaid
flowchart TD
    Start["_resolve_by_name(name, region, cities)"] --> Normalize["标准化节点名"]
    Normalize --> PrefixCheck{"是否存在最长 prefix"}
    PrefixCheck -->|"命中"| ReturnPrefix["返回 (prefix, 'prefix')"]
    PrefixCheck -->|"未命中"| Strip["stripped = _strip_suffix(normalized)"]
    Strip --> ExactStrip{"stripped 或 normalized 是城市名？"}
    ExactStrip -->|"命中"| ReturnStrip["返回 (匹配城市, 'suffix-strip')"]
    ExactStrip -->|"未命中"| SameRegion["筛选同区域候选"]
    SameRegion --> FuzzyCheck{"存在编辑距离 ≤1 的同省城市？"}
    FuzzyCheck -->|"命中"| ReturnFuzzy["返回 (同省城市, 'fuzzy-region')"]
    FuzzyCheck -->|"未命中"| FirstCharCheck{"存在同省首字相同的城市？"}
    FirstCharCheck -->|"命中"| ReturnFirst["返回 (同省城市, 'first-char-region')"]
    FirstCharCheck -->|"未命中"| ReturnUnmatched["返回 ('', 'unmatched')"]
```

**图表来源**
- [city_nodes.py:59-83](file://BusinessCompetitionManagerWeb/apps/competition/regions/city_nodes.py#L59-L83)

**章节来源**
- [city_nodes.py:59-83](file://BusinessCompetitionManagerWeb/apps/competition/regions/city_nodes.py#L59-L83)

## 编辑距离小于等于一的实现细节

`_edit_distance_within_one` 是对中文错别字和同音错字的轻量近似匹配。它做了三处短路优化：

1. **相等短路**  
   若两个字符串完全相同，直接返回真。这是最常见的正确路径，不需要进入复杂比较。

2. **长度差大于 1 短路**  
   若两字符串长度差的绝对值大于 1，立即返回假。  
   编辑距离上限为一，意味着两个字符串要么等长但只有一个字符不同，要么相差一个字符长度；任意更大长度差都不可能有编辑距离小于等于一的编辑序列。

3. **等长情况直接数不同字符**  
   对于长度相等的字符串，逐字符比较，统计不同的字符数量。只有恰好有一个不同字符时才认为满足条件。

4. **长度差为一时使用双指针**  
   将较短串记作 `short`，较长串记作 `long`。使用 `i` 和 `j` 同时扫描，遇到不同字符时只能允许一次跳过较长串当前位置；再次出现不同字符时立即返回假。

这个实现不是完整 Levenshtein 动态规划，而是一种针对「最多一次单位编辑」的线性时间特化版本，时间复杂度接近 `O(min(len(a), len(b)))`，适合在较大城市列表上反复调用。

需要注意，传入参数是去后缀后的 `stripped`，例如「漳港」对比「樟港」。

**章节来源**
- [city_nodes.py:36-50](file://BusinessCompetitionManagerWeb/apps/competition/regions/city_nodes.py#L36-L50)

## 最近坐标兜底与区域回填

`_nearest_city(node, city_points)` 按二维平方欧氏距离寻找最近城市：

1. 首先筛选坐标非空且 `region` 与当前节点同省的候选。
2. 若同省候选为空，则退回到全部城市点位。
3. 若最终池为空，返回空城市和空区域。
4. 否则选择 `(x - node.x)² + (y - node.y)²` 最小的条目。

距离计算使用浮点数平方形式，因此 `node.x` 和 `node.y` 需要可转为浮点。

在外层 `assign_nodes_to_cities` 中，只有同时满足以下条件才进入最近兜底：

- `use_nearest` 为真。
- 当前节点不是矿点。

若最近命中返回了城市名，规则改为 `nearest`；否则规则为 `unmatched`。

`fill_region` 的额外影响有两处：

- 若最终城市不为空、节点原本区域为空、城市所在区域已知，则回填 `node.region`。
- 即使最近匹配发生，也只有在 `fill_region` 为真且 `node.region` 为空时才回填区域。

**章节来源**
- [city_nodes.py:85-95](file://BusinessCompetitionManagerWeb/apps/competition/regions/city_nodes.py#L85-L95)
- [city_nodes.py:142-153](file://BusinessCompetitionManagerWeb/apps/competition/regions/city_nodes.py#L142-L153)

## assign_nodes_to_cities 参数与返回值

### 参数语义

| 参数 | 类型 | 默认值 | 作用 |
|---|---|---:|---|
| `node_types` | 节点类型名迭代 | `None` | 只处理这些类型的节点；为空则处理除城市点位和行政区外的所有节点 |
| `overwrite` | 布尔 | `False` | 已带 `city` 的节点是否重新判定并覆盖 |
| `use_nearest` | 布尔 | `True` | 命名无法确定时是否启用坐标最近城市兜底 |
| `fill_region` | 布尔 | `True` | 节点缺少区域时是否从城市反填区域 |
| `dry_run` | 布尔 | `False` | 只做统计与内存修改，不写数据库 |

`node_types` 会被转换成字符串集合后再进入 ORM 过滤，因此传入的项最终都以字符串形式参与比对。

### 返回值结构

| 键 | 类型 | 含义 |
|---|---|---|
| `cities` | 整数 | 参与映射的城市个数 |
| `updated` | 整数 | 本次处理的已更新计数，含「值相同但不写库」的情况 |
| `rules` | 字典 | 规则名到命中次数的映射 |
| `unmatched` | 列表 | 每条记录含 `type`、`name`、`region` |
| `dryRun` | 布尔 | 是否处于试运行模式 |

`rules` 中可能出现的键包括：

- `prefix`
- `suffix-strip`
- `fuzzy-region`
- `first-char-region`
- `attribute`
- `nearest`
- `unmatched`

无论命中与否，每处理一个节点都会在对应规则下累加一次计数。

### 主体循环的处理顺序

```mermaid
sequenceDiagram
    participant Caller as "调用方"
    participant Assign as "assign_nodes_to_cities"
    participant Model as "MapNode"
    participant Rule as "_resolve_by_name"
    participant Near as "_nearest_city"
    participant Save as "数据库保存"

    Caller->>Assign: 传入命名参数
    Assign->>Model: 读取城市点位构建索引
    Assign->>Model: 构造待处理节点查询
    loop 每个节点
        Assign->>Assign: 跳过有 city 且未覆盖的节点
        alt 矿点
            Assign->>Assign: 直接用导入 city 或标记 unmatched
        else 普通设施
            Assign->>Rule: 五步命名判定
        end
        opt use_nearest 且非矿点
            Assign->>Near: 同省优先的最近城市
        end
        Assign->>Assign: 累加 rules
        opt 无城市名
            Assign->>Assign: 加入 unmatched
        else 有城市名
            opt 无需更新
                Assign->>Assign: 跳过保存
            else 需要更新
                opt 非 dry_run
                    Assign->>Save: update_fields 落库
                else dry_run
                    Assign->>Assign: 只更新 updated 计数
                end
            end
        end
    end
    Assign-->>Caller: 返回统计摘要
```

**图表来源**
- [city_nodes.py:112-176](file://BusinessCompetitionManagerWeb/apps/competition/regions/city_nodes.py#L112-L176)

**章节来源**
- [city_nodes.py:97-176](file://BusinessCompetitionManagerWeb/apps/competition/regions/city_nodes.py#L97-L176)

## city_index 索引构建方式

`city_index` 是一个惰性构建函数，它在被调用时才导入 `MapNode`，并在遍历数据库时生成以下形式的映射：

| 数据来源 | 处理步骤 | 索引内容 |
|---|---|---|
| 节点表 | 只取 `node_type__name == CITY_NODE_TYPE` | 城市本体节点 |
| `values_list('name', 'region')` | 取出节点名称和区域 | 形如 `['城市名', '区域名']` |
| `normalize_region_name(name)` | 标准化节点名 | 清洗后的标准城市名 |
| `normalize_region_name(region)` | 标准化区域名 | 清洗后的标准区域名 |
| 空值过滤 | `if city:` | 跳过标准化后为空的名字 |
| 结果 | 构建字典 | `{标准城市名: 标准区域名}` |

该索引既用于前缀、后缀、模糊和首字匹配，也用于区域回填。因为它是纯内存字典，后续每个节点的匹配都可以以 `startswith`、`in` 和 `[0]` 完成。

需要注意的是，如果同名城市出现在多个城市中，后写入的城市会覆盖先前条目；反之若同一标准城市名多次出现，也以最后一次取值为准。

**章节来源**
- [city_nodes.py:59-64](file://BusinessCompetitionManagerWeb/apps/competition/regions/city_nodes.py#L59-L64)

## 矿点的特殊分支

矿点是唯一不依据名字或坐标猜测归属的类型。相关逻辑包括：

1. 节点类型名为 `MINE_NODE_TYPE` 时，不调用 `_resolve_by_name`。
2. 若导入属性 `node.city` 非空，则以该值作为 `city`，规则记为 `attribute`。
3. 若 `node.city` 为空，则 `city` 为空，规则记为 `unmatched`。
4. 即使 `use_nearest` 为真，也不会对矿点执行最近坐标兜底。
5. 非矿点才能进入 `_nearest_city` 分支。

这条分支的设计意图是：矿点的归属通常来自外部导入数据，不应被启发式算法覆盖。若导入数据缺归属城市，则明确归入 `unmatched`，由人工修正或重新导入。

测试用例覆盖了「矿点没有 city 属性 stays unmatched」的情形，断言结果为空，并且该节点出现在 `unmatched` 列表中。

**章节来源**
- [city_nodes.py:130-134](file://BusinessCompetitionManagerWeb/apps/competition/regions/city_nodes.py#L130-L134)
- [tests_city_nodes.py:44-50](file://BusinessCompetitionManagerWeb/apps/competition/regions/tests_city_nodes.py#L44-L50)

## dry_run 验证调用示例

下面给出一个可复现 dry-run 行为的调用路径。该示例不展示具体代码文本，而是描述参数与预期结果。

**示例背景：**  
假设数据库中已存在一个类型为「火车站」、名为「松平南」的节点，其 `city` 目前为空，所在区域为「长平省」。

**调用方式：**

```text
assign_nodes_to_cities(dry_run=True)
```

**预期行为：**

1. 读取城市索引和城市点位坐标。
2. 命名判定命中 `prefix`，城市为「松平」。
3. 计算发现 `city` 需要变化。
4. 因 `dry_run` 为真，不执行数据库保存。
5. `summary['updated']` 至少增加 1。
6. `summary['dryRun']` 为 `True`。
7. 节点对象的 `city` 字段在对象层面可能发生变化，但数据库中的 `city` 不变。
8. `summary['rules']` 中包含 `'prefix'` 计数。
9. `summary['unmatched']` 不包含该节点。

对应的单元测试验证了相同要点：开启 `dry_run` 后，数据库中节点的 `city` 仍为空，但返回摘要中 `updated` 大于等于 1，且 `dryRun` 为真。

管理命令中也提供 `--dry-run` 选项，它会设置 `dry_run=True`，并在输出中附加「dry-run 未写库」提示。

**章节来源**
- [tests_city_nodes.py:65-73](file://BusinessCompetitionManagerWeb/apps/competition/regions/tests_city_nodes.py#L65-L73)
- [city_nodes.py:162-166](file://BusinessCompetitionManagerWeb/apps/competition/regions/city_nodes.py#L162-L166)
- [assign_map_cities.py:18-52](file://BusinessCompetitionManagerWeb/apps/competition/management/commands/assign_map_cities.py#L18-L52)

## 未匹配结果排查思路

当 `summary['unmatched']` 非空时，可按以下顺序排查：

| 问题现象 | 优先检查项 | 常见原因 |
|---|---|---|
| 普通节点始终未匹配 | 名称规范化结果 | 节点名包含不可见字符或空格，标准化后与城市名不一致 |
| 明明带有「南站」却未命中 | 后缀匹配顺序 | 若站点名不以任一 `SUFFIXES` 结尾，则会进入后续层级或 `unmatched` |
| 同省但有错别字仍未匹配 | 同省候选和 `stripped` | 错别字不在同省，或名称未包含可去后缀的核心地名 |
| 使用了第一字符兜底但仍 unmatched | 首字是否真的相同 | 城市名首字与节点核心地名完全不同 |
| 启用了最近兜底，但仍 unmatched | `use_nearest` 和 `city_points` | 无可用城市点位坐标，或 `use_nearest=False` |
| 坐标最近也失败 | `node.x`、`node.y` | 坐标为空或非数字，无法转成浮点数 |
| 矿点始终 unmatched | `node.city` | 矿点只认导入 `city`，不会自动推断 |
| 历史数据未更新 | `overwrite=False` | 已有 `city` 的节点被跳过 |
| 区域未回填 | `fill_region` | 默认打开，但若关闭则不自动补 `region` |

推荐定位手段：

1. 查看 `summary['unmatched']` 中的 `type`、`name`、`region`。
2. 查看 `summary['rules']` 中是否有较多 `unmatched` 或 `first-char-region`。
3. 对目标节点单独执行 `python manage.py assign_map_cities --no-nearest` 观察纯命名结果。
4. 对矿点确认导入数据是否携带 `city` 字段。
5. 对疑似错别字核对同省城市清单。
6. 使用 `--dry-run` 在不改库的前提下先看一次完整运行结果。

**章节来源**
- [city_nodes.py:97-176](file://BusinessCompetitionManagerWeb/apps/competition/regions/city_nodes.py#L97-L176)
- [tests_city_nodes.py:52-73](file://BusinessCompetitionManagerWeb/apps/competition/regions/tests_city_nodes.py#L52-L73)

## 批量 save 的性能优化

该算法已经针对批量场景做了针对性优化，核心是 `update_fields` 落库：

```text
node.save(update_fields=['city', 'region', 'updated_at'])
```

优化价值包括：

| 方面 | 优化方式 | 效果 |
|---|---|---|
| SQL 列数量 | `update_fields` 指定三个字段 | 只更新必要的列，减少 WAL、索引更新和传输开销 |
| 并发安全 | 仅更新业务字段和审计时间戳 | 降低与其他写操作的字段碰撞面 |
| 重复写保护 | 比较 `city == node.city` 后跳过 | 值未变时不触发不必要的 I/O |
| 覆盖率 | 已有 `city` 且未覆盖时整条跳过 | 大量数据重跑时只增量处理真正缺失的部分 |
| 调试安全 | `dry_run` 只计数不落库 | 大规模任务可先评估影响范围 |

性能建议如下：

1. **首次运行时保持默认配置**  
   使用 `node_types=None`、`use_nearest=True`、`fill_region=True`，一次性建立完整归属。

2. **二次修复使用精确 `node_types`**  
   例如只想修复码头，可通过命令行传入 `--node-types 码头`，减少无关扫描量。

3. **已有数据恢复时用 `--overwrite`**  
   只有确实要覆盖旧值时才开启，避免误伤人工维护数据。

4. **大批量任务分批处理**  
   虽然模块内部已是逐条 `save`，但在多比赛场景下可通过管理命令的 `--competition` 限定范围，避免单次事务过大。

5. **结合 `dry_run` 先采样**  
   生产环境建议先用少量比赛或有限 `node_types` 运行 dry-run，确认 `rules` 分布后再真实落库。

6. **避免在 `save` 之外手动增加字段**  
   `update_fields` 固定为三个字段，若在循环中又给 `node` 赋值其他字段而未加入 `update_fields`，可能引发一致性风险。应始终让算法统一负责这三个字段。

7. **数据库连接复用**  
   管理命令在每个比赛中调用 `register_competition_db`，并复用 Django 查询集生成器，减少 Python 侧对象构建成本。

**章节来源**
- [city_nodes.py:155-168](file://BusinessCompetitionManagerWeb/apps/competition/regions/city_nodes.py#L155-L168)
- [assign_map_cities.py:36-52](file://BusinessCompetitionManagerWeb/apps/competition/management/commands/assign_map_cities.py#L36-L52)

## 常见问题与故障排除

| 问题 | 根因分析 | 解决方式 |
|---|---|---|
| 「樟港国际机场」被错误拆分 | 后缀顺序不当或实现异常 | `SUFFIXES` 中「国际机场」必须在「机场」之前，且 `_strip_suffix` 使用元组顺序 |
| 「漳港北」无法匹配「樟港」 | 不在同省或编辑距离大于 1 | 确认定位城市是否在同一区域，或检查错别字差异是否超过一字 |
| 名称不带后缀却期望匹配前缀 | 输入标准化后不等于城市前缀 | 检查节点名称与城市命名规范是否一致 |
| 最近兜底没生效 | `use_nearest=False` 或节点是矿点 | 确认命令行未传 `--no-nearest`，或节点类型不是矿点 |
| 最近兜底返回未匹配 | 同省和全量候选均无坐标或池为空 | 确认城市点位节点存在且含有有效 x、y |
| 城市名未回填区域 | `fill_region=False` 或区域已由其他值填充 | 保持默认 `fill_region=True`，或确认区域字段原本非空 |
| 历史城市没有被新数据覆盖 | `overwrite=False` | 显式传入 `--overwrite` |
| 矿点归属不符合预期 | 矿点不启用坐标兜底 | 补充导入属性 `city`，或使用 `dry_run` 复核 |
| 多比赛环境下行为不一致 | 当前比赛数据库上下文未切换 | 通过管理命令的 `--competition` 明确目标比赛 |
| 大集合运行慢 | 全表扫描节点 | 限制 `--node-types`，或分批 `--competition` |

## 结论

城市归属算法通过「命名优先、模糊纠错、首字兜底、坐标最近」四层逐步收窄候选空间，并把每一步命中的规则记录到摘要中。这样的分层设计使得高置信度规则稳定可靠，同时也保留了足够的弹性容错能力。

实际使用中应当：

- 依赖 `prefix` 和 `suffix-strip` 承担主要归属。
- 用 `fuzzy-region` 吸收同省错别字。
- 用 `first-char-region` 作为小概率兜底。
- 用 `nearest` 补充完全没有文字线索的节点。
- 对矿点严格保留导入 `city`，不让启发式掩盖数据质量问题。
- 用 `dry_run` 预演、`unmatched` 定位、`update_fields` 控制批量写入成本。

这套机制既适合初始全量赋属，也适合后续按需修复和增量校验。