# 阶段 06：数据质量、轨迹和空间查询验证

## 目标

证明 PostGIS 中的数据代表原始 FIT，而不只是“有行数”。需要同时检查数量、属性、时空含义、GeoJSON 页面结果和索引查询。

## 运行时机与前置条件

- 阶段 05 的全量导入结束，批次标记成功。
- 使用阶段 02 中最终确认的表名和字段名；下面 SQL 是检查思路，若字段命名不同需要自己调整。
- 暂不切换 Spring Boot 的默认数据源。

## 操作步骤

### 1. 对比总数

至少记录：

- FIT 文件数、解析成功/带警告/失败数。
- activities 总行数、有 GPS 活动数、没有 GPS 活动数。
- track_points 总采样行数、geom 非空行数、geom 为空行数、逐活动采样数的最小/中位数/最大值。
- 由导入器拒绝或跳过的行数及原因。

预期每个差异都能解释。例如无 GPS 活动有活动摘要但没有 track_points 是正常情况；record 没有坐标但有传感器数据时，track_points 可有行但 geom 为空；有 GPS 活动却没有任何非空 geom 通常不是正常情况。

### 2. 检查 SRID、坐标范围与几何类型

使用 psql 连接测试库，在你的字段模型基础上执行类似查询：

    SELECT ST_SRID(geom), GeometryType(geom), count(*) FROM track_points GROUP BY 1, 2;
    SELECT count(*) FROM track_points WHERE geom IS NOT NULL AND ST_SRID(geom) <> 4326;
    SELECT count(*) FROM track_points WHERE geom IS NOT NULL AND (ST_X(geom) NOT BETWEEN -180 AND 180 OR ST_Y(geom) NOT BETWEEN -90 AND 90);

预期所有非空几何的 SRID 是 4326，类型是 POINT，越界数为 0。几何为空的 record 数量单独统计；它们可能仍带有心率等传感器值。ST_X 是经度，ST_Y 是纬度；如果地图在错误大陆出现轨迹，优先检查是否把纬度和经度写反。

### 3. 检查活动内点序号和数据对齐

按阶段 02 的键检查：

- 同一 activity_id + sequence_no 没有重复。
- 序号从首点到末点按预期连续。
- 每场点数和 FIT record 数的差异符合已写明的过滤规则。
- 心率、高程、速度等缺失率与阶段 01 抽样相符。
- 距离不会无说明地倒退；若源数据本身有重置/异常，保留并记录，不要静默修值。

预期某个活动的轨迹坐标、timestamp、distance、heart_rate 和 altitude 能按同一 sequence_no 对齐。

### 4. 做抽样比对

挑选普通跑步、长距离、心率或高程缺失、解析有警告、无 GPS、人工标注/混合运动等不同类型。逐项比较 FIT/完整归档、现有 GeoJSON、PostGIS 行：

| 字段 | 对比方法 |
|---|---|
| 活动开始时间、距离、运动类型 | FIT session/lap 与 activities 摘要比较 |
| 点数与顺序 | FIT record 数与 track_points 数/sequence_no 比较 |
| 经度/纬度 | 随机点比对，检查 X=longitude、Y=latitude |
| 心率、高程、速度 | 同一序号下原始字段与 DB 列比对 |
| UTC 与页面日期 | 原始 UTC、保存时间和 Asia/Shanghai 显示日期比较 |

个人精确坐标不要复制进提交记录；记录活动类别、字段、通过/失败和差异即可。

### 5. 验证 PostGIS 查询和 GiST 索引

先写一个有代表性的空间范围查询，再查看查询计划。比较建索引前后的计划时，只在测试库操作。

下式中的四个中文方位参数是占位说明，不是 SQL 数字；运行前要替换成你选择的经度/纬度数值。不要复制占位文字直接执行。

    EXPLAIN (ANALYZE, BUFFERS) SELECT activity_id, sequence_no FROM track_points WHERE ST_Intersects(geom, ST_MakeEnvelope(经度最小值, 纬度最小值, 经度最大值, 纬度最大值, 4326));

预期查询语义正确，计划在适用范围查询时使用 GiST 索引。小表上优化器可能认为顺序扫描更便宜；不要仅凭一次没有 index scan 就认定索引配置坏了。用实际行数和查询耗时判断。

### 6. 验证 GeoJSON

对同一活动由 PostGIS 生成轨迹 GeoJSON，并和旧 API 的轨迹响应对比：

- LineString 坐标数量、首尾点和方向一致。
- 按序号生成，不按数据库物理返回顺序。
- 逐点属性数组与坐标数一一对应；若使用 Feature + 单独数组，数组顺序仍一致。
- 没有 GPS 的活动返回现有 API 约定的缺轨迹结果，不造一条空/零坐标路线。

## 本阶段预期交付

- 计数对照表和无法一一对应的差异解释。
- 分类型抽样记录。
- SRID、坐标范围、序号重复、空值比例和空间查询计划摘要。
- 至少一条轨迹 GeoJSON 对照结论。

## 通过条件与停止条件

- 通过：数量、坐标、时间、点序和指标对齐；不一致项有来源证据和处理规则；常见空间查询可接受。
- 停止：经纬度顺序错误、SRID 混乱、重复点、心率数组错位、静默丢弃活动或轨迹位置明显异常。回到阶段 05/02 修复并重跑验证。
