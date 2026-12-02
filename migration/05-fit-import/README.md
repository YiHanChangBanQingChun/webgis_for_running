# 阶段 05：编写 FIT → PostGIS 导入器

## 目标

让现有 Python FIT 解析结果进入数据库。解析仍然是离线批处理；Vue 打开页面或 Spring Boot 收到请求时都不应重新解析 FIT。

本阶段已实现导入器：`backend/app/postgis_import.py`（可复用逻辑）+ `backend/scripts/import_postgis.py`（CLI）。教学说明继续放在本目录；FIT 解析逻辑没有复制到 Java，Dockerfile 构建时不导入个人数据。

## 运行时机与前置条件

- 阶段 01 的源数据、单位、时间和重复规则已确认。
- 阶段 02 的表结构已经定稿并通过阶段 04 的 schema migration 创建。
- 阶段 04 的备份/恢复演练通过。
- 再确认这批 FIT 已通过现有 Python 导入质量门。

**前置检查与调整说明（2026-12-02）：** 阶段 04 实际只建了 `webgis.migration_probe`，阶段 02 的业务表尚未创建，这与本阶段前置条件不一致。为让导入器有正式表可写，补了 `migration/04-database-bootstrap/sql/V2__activity_model.sql`（`activities`、`activity_sources`、`track_points`、`import_runs`、`import_staging_points`），并在 `public.schema_migrations` 登记 `V2__activity_model`。数据库当前为空业务表，无真实 FIT 数据；导入前应先按阶段 04 第 6 步做一次备份。

```bash
cd /Users/yhcbqc/Developer/marathon_training/webgis_for_running
# 验证 V2 已应用
docker compose -f deployment/springboot/compose.yaml exec -T db sh -c \
  'PGPASSWORD="$POSTGRES_PASS" psql -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DBNAME" -c "SELECT version FROM public.schema_migrations ORDER BY version;"'
# 验证质量门
python3 -c 'import json; p=json.load(open("data/processed/import-report.json")); print(p["readiness"]["api_ready"], p["source"]["fit_file_count"])'
```

## 导入器建议放在哪里

- `backend/app/postgis_import.py`：字段映射、staging、COPY、幂等 upsert、批次统计。
- `backend/scripts/import_postgis.py`：参数解析与流程编排。
- 依赖：psycopg 3 已写入 `backend/requirements-core.txt`；本机用 `.venv/bin/pip install -r backend/requirements-core.txt` 安装。

**运行说明：** 查看 CLI 开关：

```bash
.venv/bin/python backend/scripts/import_postgis.py --help
```

预期能看到 `--source`、`--dry-run`、`--limit`、`--stage-only`、`--commit-run`、`--rollback-run`、`--env-file` 等参数。

## 按顺序实现

### 1. 先确定规范化输入

导入器读取 `data/processed/activities/<id>.full.json` 归档（已由 `import_fit.py` 解析并保存 SHA），不直接读原始 FIT，也不读取展示用 GeoJSON。活动摘要复用 `derive.activity_summary` 并叠加 `activity-overrides.json`，字段口径与页面 `activities.json` 一致。

| 数据库字段 | 来源 | 换算/说明 |
|---|---|---|
| activities.activity_key / source_activity_id | 归档 `activity_id` | FIT 文件名 stem，字符串 |
| activities.sport_type / sub_sport | 归档 `session` 消息 | 保留原值（含未知数字代码），不覆盖 |
| activities.started_at | `session.start_time` 或首个 `record.timestamp` | FIT `date_time` 按 UTC，Evidence 见 `timezone_evidence` |
| activities.activity_date | 摘要 `date` | Asia/Shanghai 显示日期 |
| activities.distance_m / elapsed_seconds | 摘要 `distance_m` / `elapsed_s` | 米 / 秒，可能由 record 回退计算 |
| activities.training_included | `sport=="running" and not training_excluded` | 复现 `derive.build_derived_files` 口径 |
| activity_sources.file_sha256 | 归档 `source.sha256` | 原始 FIT 的 SHA，幂等判定依据 |
| track_points.sequence_no | record 在归档中的顺序 | 从 1 开始；不用 timestamp，避免重复时间冲突 |
| track_points.recorded_at | record `timestamp` | UTC；未知时区不补造 |
| track_points.geom | `position_lat` / `position_long` | semicircle ÷ (2³¹/180)，SRID 4326，X=经度 Y=纬度 |
| track_points.distance_m / heart_rate_bpm / altitude_m / speed_mps | record 同名字段 | m / bpm / m / m·s⁻¹，缺失存 NULL |
| track_points.enhanced_altitude_m / enhanced_speed_mps | record 同名字段 | 优先使用增强值，但两列都保留原始值 |
| track_points.cadence_rpm / power_w / step_length_mm | record 同名字段 | rpm / W / mm；step_length 保持 FIT 原始 mm 以对齐页面 series |

**运行说明：** 用 dry-run 检查输入映射与缺失值；它不连数据库、不写任何表。

```bash
cd /Users/yhcbqc/Developer/marathon_training/webgis_for_running
.venv/bin/python backend/scripts/import_postgis.py \
  --source data/newdata20261009/exportSportData_458438195749601300_20261008 \
  --dry-run --limit 1
```

**执行结果：** 单活动 dry-run 输出 `activities_seen: 1`、`points_seen: 3376`、`rejected: {}`；缺失计数为 `heart_rate_bpm: 1`、`altitude_m: 15`、`cadence_rpm: 17` 等，与归档字段观察一致。

### 2. 设计安全的命令行入口

- `--source`：本次 FIT 导出目录；只导入该目录中有 `.fit` 且有对应 `.full.json` 归档的活动。
- `--dry-run`：只读统计和验证，不连数据库、不写数据。
- `--limit N`：只处理前 N 个活动，供联调。
- `--stage-only`：只把点写入 staging 并创建 `import_runs`，不 promote 到正式表。
- `--commit-run ID` / `--rollback-run ID`：对已暂存批次做校验后提交，或清理暂存并标记失败。
- 数据库连接来自 `--env-file`（默认 `deployment/springboot/.env.db`）或 `PGHOST/PGPORT/PGDATABASE/PGUSER/PGPASSWORD` 环境变量；密码不作为命令行参数。

**运行说明：** db 默认不发布宿主机端口。本机导入时用一个不进 Git 的 override 临时绑定回环地址：

```bash
cat > /tmp/webgis-db-local.yaml <<'YAML'
services:
  db:
    ports:
      - "127.0.0.1:15432:5432"
YAML
docker compose -f deployment/springboot/compose.yaml -f /tmp/webgis-db-local.yaml up -d db
docker compose -f deployment/springboot/compose.yaml -f /tmp/webgis-db-local.yaml ps db
```

预期 db 为 `Up (healthy)`，端口 `127.0.0.1:15432->5432/tcp`。调试结束后删除 `/tmp/webgis-db-local.yaml` 并用原始 compose 重启 db，端口发布即消失。

### 3. 做一场活动的端到端试导入

流程：归档 → 摘要 + 来源 + 逐点行 → 写前校验（坐标范围、时间 UTC、序号连续）→ COPY 到 `webgis.import_staging_points` → 查 staging → 事务内 upsert 正式表 → 更新 `import_runs`。

**运行说明：**

```bash
# 试导入一场活动，并保留 staging 供检查
.venv/bin/python backend/scripts/import_postgis.py \
  --source data/newdata20261009/exportSportData_458438195749601300_20261008 \
  --limit 1 --keep-staging

# 检查 staging 与正式表
docker compose -f deployment/springboot/compose.yaml -f /tmp/webgis-db-local.yaml exec -T db sh -c \
  'PGPASSWORD="$POSTGRES_PASS" psql -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DBNAME"' <<'SQL'
SELECT count(*) AS staged, min(sequence_no) AS first_seq, max(sequence_no) AS last_seq,
       count(*) FILTER (WHERE lon IS NOT NULL) AS geocoded
FROM webgis.import_staging_points WHERE run_id = 2;
SELECT a.activity_key, a.distance_m, a.has_gps, a.training_included, s.file_sha256
FROM webgis.activities a JOIN webgis.activity_sources s ON s.activity_id = a.id;
SELECT count(*) AS points FROM webgis.track_points;
SQL
```

**执行结果：** run 2 导入活动 `458509129818865664`；staging 3376 行、序号 1–3376、其中 3375 个有坐标（首条 record 无坐标但保留 NULL geom）；正式表 `activities=1`、`track_points=3376`、`activity_sources=1`。JSON/GeoJSON 旧数据未改动。

### 4. 再做完整导入

1. 先 dry-run 全量，核对活动数、点数、缺失率与 `import-report.json` 一致。
2. 正式导入用 psycopg 的 `COPY` 把每场活动的点写入 staging，再在单活动事务内写正式表；不在内存中累积全部 170 万点。
3. 所有 record 都导入：无坐标但有传感器值的行 geom=NULL；没有过滤任何 record，因此点数应等于归档 `record` 消息总数。
4. 单个活动失败只回滚该活动事务，错误计入 `rejected.activity_failed`，其余活动继续；`import_runs.message` 保存审计摘要。
5. `import_runs.status` 在导入事务完成后标为 succeeded；阶段 06 验证通过后另填 `validated_at`（这是相对原计划的简化：原计划要求阶段 06 后才标成功，但阶段 05 自身验收也需要批次状态，故拆成“导入成功”和“验证通过”两级）。

**运行说明：**

```bash
# 全量 dry-run（约 20 秒）
.venv/bin/python backend/scripts/import_postgis.py \
  --source data/newdata20261009/exportSportData_458438195749601300_20261008 \
  --dry-run > /tmp/webgis-dryrun.json

# 正式全量导入
.venv/bin/python backend/scripts/import_postgis.py \
  --source data/newdata20261009/exportSportData_458438195749601300_20261008 \
  > /tmp/webgis-full-import.json
```

**执行结果：** 见文末“本次运行记录”。

### 5. 实现幂等与失败恢复

- `webgis.activity_sources` 有 `UNIQUE (source, source_activity_id)`；`webgis.track_points` 主键 `(activity_id, sequence_no)`。
- 相同 SHA 再次出现：报告 `activities_unchanged`，不重写点。
- SHA 改变：在同一事务中删除该活动旧点后重新写入，避免追加造成混轨。
- 失败批次：`--rollback-run ID` 只清理该 run 的 staging 并把批次标为 failed；已成功 promote 的活动保留。修正后重跑整批时 SHA 未变的活动自动 unchanged；也可用 `--limit` / 指定新导出聚焦重导。
- `--stage-only` + `--commit-run` 提供两阶段提交；`--keep-staging` 仅用于调试。

**运行说明：** 验证重复导入不增加行数。

```bash
# 第二次导入同一活动（SHA 未变）
.venv/bin/python backend/scripts/import_postgis.py \
  --source data/newdata20261009/exportSportData_458438195749601300_20261008 --limit 1

# 核对行数不增长
docker compose -f deployment/springboot/compose.yaml -f /tmp/webgis-db-local.yaml exec -T db sh -c \
  'PGPASSWORD="$POSTGRES_PASS" psql -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DBNAME" -c "SELECT (SELECT count(*) FROM webgis.activities) AS activities, (SELECT count(*) FROM webgis.track_points) AS points;"'
```

**执行结果：** 第二次导入输出 `activities_unchanged: 1`、`points_inserted: 0`；行数保持 `activities=1`、`points=3376`。失败 run 1 用 `--rollback-run 1` 清理后重试成功。

## 预期运行摘要

导入器打印 JSON 摘要，字段与计划一致并补充 `source` 和 `dry_run`：

```text
import_run_id, source, dry_run, status,
source_files, activities_seen,
activities_inserted / activities_updated / activities_unchanged,
points_seen / points_inserted,
null_metrics, rejected
```

**运行说明：** 每次运行后可从 `import_runs.message` 读回同一份摘要。

```bash
docker compose -f deployment/springboot/compose.yaml -f /tmp/webgis-db-local.yaml exec -T db sh -c \
  'PGPASSWORD="$POSTGRES_PASS" psql -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DBNAME" -c "SELECT id, status, activity_count, point_count, error_count, message FROM webgis.import_runs ORDER BY id;"'
```

## 本阶段预期交付

- [x] Python 导入器与参数说明（`backend/app/postgis_import.py`、`backend/scripts/import_postgis.py`）。
- [x] 一场活动试导入和完整导入的运行日志摘要。
- [x] 可重复执行、不重复计数的证据。
- [x] 失败批次可以回滚/续跑的说明。

## 通过条件与停止条件

- 通过：dry-run 不写数据；小样本和全量导入都可追溯；第二次运行不会增加重复行。
- 停止：发现来源 ID 无法对齐、点序号不稳定、事务失败留下半条活动、数据集与报告计数不一致。保留源 FIT，先修导入器。

## 本次运行记录（2026-12-02）

**dry-run 全量**（`--dry-run`，约 20 秒）：`activities_seen=630`、`points_seen=1703587`、`source_files=630`、`rejected={}`。与 `data/processed/import-report.json` 的 630 场活动、1,703,587 条 record 完全一致，证明输入映射没有静默丢行。

**单活动试导入**（run 2，活动 `458509129818865664`）：`activities_inserted=1`、`points_inserted=3376`、staging 序号 1–3376、其中 3375 点有坐标。首次尝试因 `archive["parse"]["parser"]` 在 fitparse 归档中不存在而失败（run 1），已用 `--rollback-run 1` 清理并改为 `.get("parser", "fitparse")` 后成功。

**重复导入**（run 3，同一活动）：`activities_unchanged=1`、`points_inserted=0`，数据库行数保持 `activities=1`、`points=3376`。

**全量导入**（run 4）：

```json
{
  "import_run_id": 4,
  "source_files": 630,
  "activities_seen": 630,
  "activities_inserted": 629,
  "activities_unchanged": 1,
  "points_seen": 1700211,
  "points_inserted": 1700211,
  "rejected": {},
  "status": "succeeded"
}
```

`points_seen=1700211` 比全量 dry-run 的 1,703,587 少 3,376，正好是 run 2 已导入且 SHA 未变的活动点数；该活动在 run 4 中记为 unchanged，故未重复计数。

**数据库最终核对：**

```text
activities = 630, activity_sources = 630, track_points = 1703587,
geocoded_points = 1653740, activities_with_points = 630
```

与 `import-report.json` 的 620 场有 GPS 活动的差异说明：页面的 `has_gps` 判定是“至少有一条 record 同时含 position_lat/long”，而数据库 630 场活动都有 track_points 行（含无坐标 record）。有非空 geom 的点数为 1,653,740，对应 620 场有 GPS 活动；这一口径差异留待阶段 06 做逐项对照。

**调试说明：** run 2 后来为了清理 staging 执行过 `--rollback-run 2`，所以 `import_runs` 中显示 failed；但 promote 到正式表的事务已经提交，回滚只清理 staging、不删除已成功写入的业务数据。`--stage-only` + `--commit-run` 是本设计中的两阶段提交路径；本次全量导入使用单阶段直接 promote，未实际调用 `--commit-run`，该入口的端到端验证留待阶段 06 或需要分批提交时进行。

**后续重跑验证（2026-12-02 第二次）：** 用户按本 README 重跑流程后新增 run 34（单活动）、35（全量）、36（单活动），三者均为 `activities_unchanged`，`points_inserted=0`，`rejected={}`；数据库总数仍为 630 活动 / 1,703,587 点 / 1,653,740 有坐标点，staging 为 0。这再次证明同一来源重复导入不产生重复行。

重跑期间 db 容器使用 `/tmp/webgis-db-local.yaml` 临时映射 `127.0.0.1:15432->5432`；这是本机调试状态，`deployment/springboot/compose.yaml` 本身未发布数据库端口。收尾时用不带 override 的 `docker compose -f deployment/springboot/compose.yaml up -d db` 即可恢复。
