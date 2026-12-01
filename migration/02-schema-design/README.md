# 阶段 02：活动、逐点指标与空间表设计

## 目标

把阶段 01 的字段字典变成数据库设计。PostGIS 的几何列负责空间位置；心率、高程、时间、距离等是普通业务列，不能因为“用了 GIS”就都塞入 geometry。

## 运行时机与前置条件

- 阶段 01 已经通过，字段单位、时间规则和重复规则有记录。
- 本阶段只画模型、写字段说明和验证示例，不启动数据库，也不生成迁移 SQL。

## 建议先画出的关系

    import_runs  1 ─── N activity_sources N ─── 1 activities
                                      activities 1 ─── N track_points

- activities：应用查询和训练统计使用的规范活动。
- activity_sources：一个活动的源文件或平台来源；用来源名 + 来源活动 ID + SHA 追溯 FIT 文件。
- track_points：按 FIT record 顺序保存的采样行及该时刻的心率、高程等值；没有坐标的 record 仍可保留传感器数据。
- import_runs：每次导入的来源清单摘要、解析器版本、批次状态、行数和错误统计。

这只是适合当前项目的起始模型。最终字段要以阶段 01 审核后的结果为准。

## 建议的字段草图

| 表 | 字段示例 | 类型思路 | 说明 |
|---|---|---|---|
| activities | id, sport_type, started_at, elapsed_seconds, distance_m, has_gps, training_included | 内部 BIGINT 主键；时间用带时区类型；测量值用数值类型；人工判断可空布尔/枚举 | 规范活动摘要。保留 FIT 原运动类型与人工训练口径，别覆盖源值。 |
| activity_sources | activity_id, source, source_activity_id, file_sha256, parser_status, source_path_label | 外键；来源 ID 用 TEXT；哈希用 TEXT 或固定长度字符串 | 唯一约束覆盖 (source, source_activity_id)；文件路径只保存相对/脱敏标识，不写个人绝对路径。 |
| track_points | activity_id, sequence_no, recorded_at, geom, distance_m, heart_rate_bpm, altitude_m, speed_mps, cadence, power_w | 外键；序号整数；时区时间；geometry(Point,4326) 可空；指标按实测单位用可空数值 | 一条纳入的 FIT record 对应一行样点；缺坐标时 geom 为 NULL，但仍保留可用心率/高程等值。 |
| import_runs | id, started_at, finished_at, source_manifest_hash, status, activity_count, point_count, error_count | 主键、时间、文本状态、整数计数 | 记录本次 ETL 批次状态，不保存密码或完整 GPS。 |

### 为什么要单独存 track_points

一条 LineString 适合画路线，但通常不能直接表达每个点对应的心率、时间、距离、步频等多个序列。逐点表能把采样记录与传感器数据用 activity_id + sequence_no 对齐；没有坐标的采样仍可保留传感器值。生成路线时只取 geom 非空的行并按 sequence_no 排序；生成与坐标一一对应的图表数组时，必须使用同一批点，不能让心率与路线错位。

高程通常先保存为 altitude_m 数值列。只有确实要做 3D 空间运算，且每个点高程处理规则一致时，才考虑把 Z 维编码进 geometry；高程为空时不要填 0 来制造 Z。

## 操作步骤

1. 画 ER 图，标明每条关系的“一对多”或“多对一”。
2. 为每列写中文定义、类型、单位、是否可空、来源字段和异常处理。
3. 定义活动内部主键、来源唯一约束、逐点唯一约束和外键。ID 都按 TEXT 保存源值。
4. 定义坐标语义：有坐标时 SRID 4326，X 是经度、Y 是纬度；没有坐标的 record 保留 NULL geometry；页面 GeoJSON 的坐标顺序也是经度、纬度。
5. 定义两个核心索引：轨迹几何 GiST；track_points(activity_id, sequence_no) B-tree。其他索引先由真实查询需求决定。
6. 用一个短轨迹样本手工演算：FIT record → track_points 行 → 活动详情 GeoJSON。样本应覆盖心率或高程为空的点。
7. 核对数据库约束不会错误地拒绝源数据；例如同一活动时间戳可能重复，因此轨迹唯一键应优先使用序号，而不是 timestamp。

## 初学者要理解的 PostGIS 概念

- SRID 4326 指经纬度坐标参考系，不代表米制平面距离。
- 常见空间索引是 GiST；它可帮助先按空间范围缩小候选点。
- ST_Intersects / ST_DWithin 表达空间关系；若要米制距离，需要选择正确的 geography 运算或适当投影，不能直接把经纬度差当米。
- ST_AsGeoJSON 能把数据库几何变成 GeoJSON，但它不会自动把心率数组、时间数组等 API 属性设计好。

## 本阶段预期交付

- ER 图或等价关系图。
- 字段字典、主键/唯一约束、可空规则、单位和索引理由。
- 一个短活动的手工映射示例，能解释点序号和指标怎样保持对应。

## 通过条件与停止条件

- 通过：每项页面需要的字段有数据库归属；空间位置与时间序列分工清楚；重复导入能依赖唯一键判定。
- 停止：仍不知道跨设备重复如何表示、时间字段需要何种时区、或把逐点属性只保存在整条 LineString 中。先补数据模型，不要开始导入。
