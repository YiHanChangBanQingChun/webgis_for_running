# 阶段 06：数据质量、轨迹和空间查询验证

## 目标

证明 PostGIS 中的数据代表原始 FIT，而不只是“有行数”。需要同时检查数量、属性、时空含义、GeoJSON 页面结果和索引查询。

本阶段的验证脚本为 `backend/scripts/validate_postgis.py`，只读检查数据库与派生归档，不修改数据、不切换 Spring Boot 数据源。报告写到 `data/validation-report.json`，该文件含活动 ID，已在 `.gitignore` 中忽略，不进入 Git。

## 运行时机与前置条件

- 阶段 05 的全量导入结束，批次标记成功。
- 使用阶段 02 中最终确认的表名和字段名；下面 SQL 是检查思路，若字段命名不同需要自己调整。
- 暂不切换 Spring Boot 的默认数据源。

**前置检查：** 确认导入批次成功、db 可连、报告可读。

```bash
cd /Users/yhcbqc/Developer/marathon_training/webgis_for_running
.venv/bin/python -c 'import json;p=json.load(open("data/processed/import-report.json"));print(p["readiness"]["api_ready"])'
# 本机导入时如启用了临时端口映射，保持 /tmp/webgis-db-local.yaml 的 127.0.0.1:15432 可用
docker compose -f deployment/springboot/compose.yaml ps db
```

**与阶段文档的一处口径调整：** 阶段 06 第 24 行举例说“无 GPS 活动有活动摘要但没有 track_points 是正常情况”。但阶段 02 明确要求“没有坐标的 record 仍可保留传感器数据”，阶段 05 也按此实现。因此本阶段的通过口径改为：**无 GPS 活动可以有 track_points 行，但必须 geom 全为 NULL，且不生成虚构轨迹**。验证脚本按这个口径检查，而不是要求无 GPS 活动零采样行。

## 操作步骤

### 1. 对比总数

至少记录：FIT 文件数、解析状态、activities 行数、有/无 GPS 活动数、track_points 总数/geom 非空/空、逐活动采样数 min/中位数/max、拒绝数。

**运行说明：**

```bash
.venv/bin/python backend/scripts/validate_postgis.py counts
python3 -c 'import json;d=json.load(open("data/validation-report.json"));print(json.dumps(d["checks"][0]["comparisons"],ensure_ascii=False,indent=2))'
```

**执行结果：** 五项对照全部通过。

| 项目 | 源报告 | 数据库 |
|---|---|---|
| FIT 文件数 / activities | 630 | 630 |
| parse complete | 413 | 413 |
| parse complete_with_warnings | 217 | 217 |
| 有 GPS 活动数 | 620 | 620 |
| track_points 总数 | 1,703,587 | 1,703,587 |

`track_points`：geom 非空 1,653,740、geom 为 NULL 49,847；逐活动点数最小 72 / 中位数 2,702 / 最大 10,930。数据库有 GPS 活动数为 620，与页面报告一致；10 场无 GPS 活动保留摘要和 geom 为 NULL 的传感器行，不属于异常。导入器未过滤任何 record，所以点数与报告 `total_record_count` 完全相等。

### 2. 检查 SRID、坐标范围与几何类型

**运行说明：**

```bash
.venv/bin/python backend/scripts/validate_postgis.py geometry
python3 -c 'import json;print(json.dumps(json.load(open("data/validation-report.json"))["checks"][0]["groups"],ensure_ascii=False))'
```

**执行结果：** 所有非空 geom 都是 `SRID=4326 / POINT`，共 1,653,740 行；SRID≠4326 数为 0，经纬度越界数为 0。geom 为 NULL 的行中有 49,847 行仍带 `distance_m` / `heart_rate_bpm` / `altitude_m` 中的至少一个，符合“无坐标 record 保留传感器值”的设计，不生成虚构轨迹。

### 3. 检查活动内点序号和数据对齐

**运行说明：**

```bash
.venv/bin/python backend/scripts/validate_postgis.py alignment
python3 -c 'import json;c=json.load(open("data/validation-report.json"))["checks"][0];print(c["duplicate_keys"],c["continuity_violations"],c["distance_regression_rows"]);print(c["null_rate_percent"])'
```

**执行结果：**

- `activity_id + sequence_no` 重复键：0；序号非 1 起或不连续的活动：0。说明唯一键与序号策略有效。
- 距离倒退行：0；源数据没有需要处理的时间/距离重置。
- 指标 NULL 率：heart_rate 0.05%、distance 1.406%、speed/enhanced_speed 1.61%、altitude/enhanced_altitude 1.996%、cadence 4.045%、power 4.254%、step_length 3.974%。与阶段 01 归档字段观察一致；缺失均为 NULL，未伪造 0。

### 4. 做抽样比对

**运行说明：**

```bash
.venv/bin/python backend/scripts/validate_postgis.py sample
python3 -c 'import json;c=json.load(open("data/validation-report.json"))["checks"][0];print([(x["category"],x["result"]) for x in c["categories"]])'
```

**执行结果：** 六类样本全部通过：

| 类别 | 样例类型 | 结果 |
|---|---|---|
| normal_short_run | 普通短跑 | pass |
| longest_distance | 最长距离 | pass |
| parse_warning | 带解析警告 | pass |
| no_gps | 无 GPS | pass |
| manual_excluded | 人工标注排除 | pass |
| fewest_points | 最少点数 | pass |

每类逐项比较 session 距离、运动类型、UTC 起始日、FIT record 数与旧 GeoJSON 的有坐标点数，差异列表均为空。报告只记录类别、字段与通过/失败，不含个人精确坐标。

### 5. 验证 PostGIS 查询和 GiST 索引

**运行说明：**

```bash
.venv/bin/python backend/scripts/validate_postgis.py spatial
python3 -c 'import json;c=json.load(open("data/validation-report.json"))["checks"][0];print(c["rows_in_bbox"],c["plan_used_index"],c["execution_time_ms"],c["no_index_execution_time_ms"])'
```

脚本从一场活动的范围推导 bbox（不打印坐标值），用 `ST_Intersects` + `ST_MakeEnvelope(...,4326)` 做 `EXPLAIN (ANALYZE, BUFFERS)`，再临时关闭 `enable_indexscan` / `enable_bitmapscan` 对比。

**执行结果：** bbox 命中 8,284 行；默认计划使用 GiST 索引，耗时约 2.6ms；关闭索引后约 61.6ms。索引有效。注意这是本机小数据集，判断依据是“命中索引 + 耗时差异”，不是单看一次计划。

### 6. 验证 GeoJSON

**运行说明：**

```bash
.venv/bin/python backend/scripts/validate_postgis.py geojson
python3 -c 'import json;c=json.load(open("data/validation-report.json"))["checks"][0];print(c["geocoded_points"],c["legacy_points"],c["series_mismatches"])'
```

脚本按 `sequence_no` 从 PostGIS 生成与页面同构的 LineString 与 series 数组，和旧 `tracks/<id>.geojson` 逐项对照；只输出计数与差异数，不输出坐标。

**执行结果：** 选了一场 67 个有坐标点的活动，PostGIS 与旧 GeoJSON 的坐标数都是 67，坐标值、首尾点、经纬度顺序、按序号排序全部一致。`timestamp`、`distance`、`heart_rate`、`altitude`、`enhanced_altitude`、`speed`、`enhanced_speed`、`cadence`、`power`、`step_length` 十个 series 的不匹配数均为 0；无 GPS 活动没有旧轨迹文件，符合页面“缺轨迹”约定。

## 本阶段预期交付

- [x] 计数对照表和无法一一对应的差异解释。
- [x] 分类型抽样记录。
- [x] SRID、坐标范围、序号重复、空值比例和空间查询计划摘要。
- [x] 至少一条轨迹 GeoJSON 对照结论。
- [x] 可复现验证脚本 `backend/scripts/validate_postgis.py`。

## 通过条件与停止条件

- 通过：数量、坐标、时间、点序和指标对齐；不一致项有来源证据和处理规则；常见空间查询可接受。
- 停止：经纬度顺序错误、SRID 混乱、重复点、心率数组错位、静默丢弃活动或轨迹位置明显异常。回到阶段 05/02 修复并重跑验证。

**本阶段结论：** 全部六项检查通过，执行 `all` 的汇总为 `all_pass: true`，报告位于被 Git 忽略的 `data/validation-report.json`。尚无任何 Spring Boot 数据源切换，JSON/GeoJSON 仍是当前页面数据源。
