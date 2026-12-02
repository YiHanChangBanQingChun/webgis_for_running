# 阶段 07：Spring Boot 从 JSON Repository 改为数据库

## 目标

保留现有 HTTP 接口与 Vue 页面行为，逐步把数据读取从本地 JSON/GeoJSON 切换到 PostgreSQL/PostGIS。

## 运行时机与前置条件

- 阶段 04 的 schema migration 已能建库（V1 + V2）。
- 阶段 05 全量导入完成，阶段 06 的质量门通过。
- 保留现有 JSON/GeoJSON 数据和原 API 镜像，作为对比与回滚依据。

**前置检查：** 确认 db 可连、导入批次成功、质量验证通过。

```bash
cd /Users/yhcbqc/Developer/marathon_training/webgis_for_running
docker compose -f deployment/springboot/compose.yaml ps db
.venv/bin/python backend/scripts/validate_postgis.py all
```

## 当前代码从哪里开始看

数据访问层已抽成接口 `dev.runningatlas.api.activity.ActivityDataRepository`，两个实现：

- `ActivityRepository`：读取 JSON/GeoJSON，带文件缓存，原类名不变。
- `DatabaseActivityRepository`：从 PostgreSQL/PostGIS 查询，返回与 JSON 版同形的 `JsonNode`。

Service 与 Controller 只依赖接口，通过 `running-webgis.data-source` 切换，默认 `json`。改造前建议先读：

```bash
cd backend_springboot/api
sed -n '1,80p' src/main/java/dev/runningatlas/api/activity/ActivityDataRepository.java
sed -n '1,120p' src/main/java/dev/runningatlas/api/activity/DatabaseActivityRepository.java
sed -n '1,90p' src/main/java/dev/runningatlas/api/common/DataReadinessService.java
```

## 操作步骤

### 1. 先列接口输入/输出契约

页面依赖的端点与关键字段可从前端与回归基线核对：活动分页、详情、轨迹、insights、日历、月度/范围统计、空间网格、profile、quality report、health。筛选排序、聚合与 insights 计算都在 Service 层，数据访问层只需返回同形 `JsonNode`。

**运行说明：** 从现有测试响应记录和前端调用提取契约清单。

```bash
cd /Users/yhcbqc/Developer/marathon_training/webgis_for_running
grep -rn 'apiFetch(' frontend/src
sed -n '1,60p' backend_springboot/api/src/test/resources/service-responses.json
```

预期能列出每个 URL 的参数、分页默认值、字段名、空值约定与错误状态；轨迹按单活动加载，不能一次读取全部 track_points。

### 2. 增加数据库依赖和安全配置

`pom.xml` 已加入 `spring-boot-starter-jdbc` 与运行时 `org.postgresql:postgresql`；`application.properties` 通过环境变量配置数据源，不含真实口令。

**关于迁移工具的调整说明：** 阶段 07 原建议"加入 JDBC 与前一阶段选定的迁移工具"，但本项目在阶段 04/05 已用版本化 SQL 文件（V1、V2 + `public.schema_migrations`）管理 schema，计划也明确"不要同时维护两套"。因此这里**不再引入 Flyway/Liquibase**，由应用读取 `schema_migrations` 判断是否就绪。若以后要引入自动化迁移，应先把 V1/V2 纳入该工具，而不是并存两套。

**运行说明：** 检查依赖与配置，确认密码未进入仓库。

```bash
cd backend_springboot/api
grep -A 4 'spring-boot-starter-jdbc\|postgresql' pom.xml
grep -n 'datasource\|data-source\|schema-version' src/main/resources/application.properties
cd ../..
git grep -n 'POSTGRES_PASS=' || true    # 预期没有输出：真实密码不在 Git 跟踪的文件中
```

预期 JDBC URL 默认是 `jdbc:postgresql://db:5432/running_webgis?connectTimeout=2000&socketTimeout=2000`（容器内服务名 `db`），用户名/密码为空并由环境变量注入；本机调试才用回环地址与临时映射端口。

### 3. 分小步替换 Repository

替换顺序与文档一致：readiness/quality report → 活动列表与详情 → 单次轨迹 → 日历/统计/insights/网格 → profile。所有 SQL 使用 JdbcTemplate 参数化占位符。

**关于 profile 与 spatial-grid 的调整说明：** `athlete-profile.json` 是手工同步的配置，`spatial-grid.json` 是 Python 离线预计算的 250 米 Web Mercator 网格；两者都不来自 FIT，数据库没有对应表，也没有重新实现的离线算法。因此 DB 版对这两个接口仍读派生文件，保持与 JSON 版完全一致。强行用 SQL 重算会改变网格口径，违反"接口结果一致"的通过条件。

**字段映射要点：** `id←activity_key`、`date←activity_date`、`start_time←started_at`（UTC，输出 `+00:00`）、`sport←sport_type`（数字代码还原为数字）、`elapsed_s←elapsed_seconds`、`average_heart_rate←average_heart_rate_bpm`、`include_in_running_stats←training_included`、`has_gps` 保持页面口径（有非空 geom）。

**运行说明：** 用数据库模式启动 API 并检查各接口。

```bash
cd /Users/yhcbqc/Developer/marathon_training/webgis_for_running
# 先构建包含数据库访问层的 jar
cd backend_springboot/api
./mvnw -B -ntp -Dmaven.repo.local=../../.maven-cache package
cd ../..

# 本机调试：临时把 db 端口映射到回环（不写入 compose.yaml）
# 注意：下面三行必须保留缩进（services 下 2 空格，db 下 4 空格，ports 项 6 空格）
cat > /tmp/webgis-db-local.yaml <<'YAML'
services:
  db:
    ports:
      - "127.0.0.1:15432:5432"
YAML
cat /tmp/webgis-db-local.yaml   # 自检：确认缩进没有被复制工具吃掉
docker compose -f deployment/springboot/compose.yaml -f /tmp/webgis-db-local.yaml up -d db

# 以数据库模式启动 API：只需一条命令，脚本内部读取 .env.db 并校验凭据
cd /Users/yhcbqc/Developer/marathon_training/webgis_for_running/backend_springboot/api
./run_database_mode.sh 18002
```

另一个终端检查接口：

```bash
curl -i http://127.0.0.1:18002/api/health
curl 'http://127.0.0.1:18002/api/activities?limit=2'
curl 'http://127.0.0.1:18002/api/activities/479208985377931673/track' | head -c 300
```

预期 health 200；活动列表返回 `total` 与 `items`；轨迹返回单场 FeatureCollection，坐标按 `sequence_no` 排序。

**排错：启动失败并提示 `database 模式缺少 SPRING_DATASOURCE_PASSWORD`，或日志出现 `The server requested SCRAM-based authentication, but no password was provided`**

这表示 Spring Boot 收到的密码是空的，不是数据库或代码问题。**最常见原因是手工拼命令时依赖了 shell 变量**：例如 `DB_PASS=$(grep ...)` 只在你执行那行命令的终端有效；换一个终端、重新打开窗口，或在另一个 shell 里启动 API，`$DB_PASS` 就是空字符串。反斜杠续行、复制时换行被改写也会导致同样结果。

**正确做法：不要手工拼 `SPRING_DATASOURCE_PASSWORD=...`，只运行启动脚本：**

```bash
cd /Users/yhcbqc/Developer/marathon_training/webgis_for_running/backend_springboot/api
./run_database_mode.sh 18002
```

脚本会自己读取 `deployment/springboot/.env.db`、校验三个必需变量非空、打印非敏感的确认信息（用户与密码长度），再启动 API。如果凭据文件或 jar 缺失，脚本会给出明确提示。

若脚本仍报凭据错误，按下面顺序自检：

```bash
cd /Users/yhcbqc/Developer/marathon_training/webgis_for_running
# 1) 凭据文件是否存在、非空（不回显密码）
grep -c '^POSTGRES_PASS=' deployment/springboot/.env.db    # 预期 1

# 2) jar 是否最新（改过 Java 代码后必须重新 package）
cd backend_springboot/api
./mvnw -B -ntp -Dmaven.repo.local=../../.maven-cache package
```

**为什么不再推荐手工命令：** 旧写法 `SPRING_DATASOURCE_PASSWORD="$DB_PASS"` 依赖你在同一个 shell 会话里定义过 `DB_PASS`。shell 变量不跨终端、不跨会话，且续行符后多一个空格就会让命令断裂。脚本把这些都封装掉，是可复现的唯一推荐入口。

`DatabaseStartupValidator` 在 database 模式启动时检查用户名与密码：若为空，应用**立即失败**并提示运行 `./run_database_mode.sh`，而不是静默用空密码连库产生 SCRAM 错误。

### 4. 保持 API 契约并逐接口对照

同一份代码用开关启动两个实例：JSON 版（默认）与 DB 版。对照字段名、排序、分页 total、日期、单位、缺 GPS 行为、错误码和 GeoJSON 坐标顺序。

**运行说明：** 两个实例分别在不同端口启动，再逐端点比对。

```bash
cd /Users/yhcbqc/Developer/marathon_training/webgis_for_running/backend_springboot/api
# 终端 A：JSON 版（默认数据源，无需凭据）
RUNNING_WEBGIS_DATA_SOURCE=json SERVER_PORT=18003 java -jar target/running-webgis-api-0.0.1-SNAPSHOT.jar

# 终端 B：DB 版（用启动脚本，避免手工变量）
./run_database_mode.sh 18002
```

对照脚本（只比较结构，不打印完整轨迹）：

```bash
cd /Users/yhcbqc/Developer/marathon_training/webgis_for_running
.venv/bin/python - <<'PY'
import json, urllib.request
def get(port, path):
    with urllib.request.urlopen(f'http://127.0.0.1:{port}{path}', timeout=40) as r:
        return json.load(r)
cases = [
    '/api/activities?limit=2&offset=0',
    '/api/activities/479208985377931673',
    '/api/activities/479208985377931673/track',
    '/api/activities/479208985377931673/insights',
    '/api/calendar',
    '/api/stats/monthly?month=2026-10',
    '/api/stats/range?start=2026-10-01&end=2026-10-07',
    '/api/map/heat-grid?min_visits=1',
    '/api/athlete-profile',
]
for path in cases:
    j, d = get(18003, path), get(18002, path)
    if j == d:
        print('EXACT', path)
    elif isinstance(j, dict) and isinstance(d, dict):
        differ = sorted(k for k in set(j) & set(d) if j[k] != d[k])
        print('DIFF ', path, 'keys=', differ[:8])
    else:
        print('DIFF ', path, 'top-level type')
PY
```

**判据与已知差异：** 业务字段应一致；以下为已识别且可接受的非业务差异，不要据此回滚：

| 差异 | 原因 | 处理 |
|---|---|---|
| `original_start_time` 个别活动带/不带 `+00:00` | DB 只存规范化 UTC 时间，JSON 版保留 FIT 原始文本 | 页面未使用该字段；记录为已知差异 |
| track `stance_time` / `vertical_oscillation` / `vertical_ratio` 数组为 NULL | 阶段 05 只导入已确认需要的指标，归档中这三列无值 | insights 不依赖这三列；保持页面 series 长度一致即可 |
| calendar 个别浮点末位不同（如 `0` vs `0.0`） | Python 与 Java double 累加顺序不同，数值等价 | 业务口径一致，不追求字节级相同 |

切换开关与回滚：默认 `json` 即回退路径；把环境变量 `RUNNING_WEBGIS_DATA_SOURCE` 改回 `json` 即可切回原数据源，无需改代码或数据库。数据库验收完成前不要把默认值改为 `database`。

### 5. 更新 health 与连接失败行为

`DataReadinessService` 统一读取当前数据源的 `qualityReport().readiness.api_ready`。DB 版在 `requireDatabase()` 失败时抛 503，不报告 api_ready。

**运行说明：** 故意用不可达地址启动 DB 模式，验证健康检查返回非就绪。

```bash
cd backend_springboot/api
java -jar target/running-webgis-api-0.0.1-SNAPSHOT.jar \
  --server.port=18004 \
  --running-webgis.data-source=database \
  --spring.datasource.url='jdbc:postgresql://127.0.0.1:19999/none?connectTimeout=2000&socketTimeout=2000' \
  --spring.datasource.username=x --spring.datasource.password=x

# 另一个终端
curl -i --max-time 12 http://127.0.0.1:18004/api/health
```

预期 HTTP 503、`status=not_ready` 或明确的"数据库不可用"detail；不应返回 200。JDBC URL 必须带 `connectTimeout` 与 `socketTimeout`，否则连接失败可能长时间阻塞。

### 6. 执行项目已有检查

**运行说明：**

```bash
cd backend_springboot/api
./mvnw -B -ntp -Dmaven.repo.local=../../.maven-cache test
```

预期构建和测试通过。测试使用临时目录与人工样本，不依赖个人数据，也不要求数据库在线。每增加一种查询，应补对应测试并与旧数据响应对照。

## 本阶段预期交付

- [x] PostgreSQL JDBC 配置（无 Flyway/Liquibase，沿用版本化 SQL 迁移）。
- [x] `ActivityDataRepository` 接口与 `DatabaseActivityRepository` 实现。
- [x] 健康检查、错误处理、参数化查询和连接配置。
- [x] 切换开关与逐接口对照说明（对照命令可复现，运行结论由执行者填写）。

## 通过条件与停止条件

- 通过：所有页面使用的 API 结果与 JSON 版一致到业务字段/口径；请求只加载所需活动；数据库故障能清晰报告。
- 停止：页面数据排序/时区/统计口径变化、逐点指标错位、接口无故改变、凭据进入仓库。先修 Repository/映射，不继续做 fullstack 发布。

请按上面各小节顺序自行执行并保存自己的对照记录；本 README 不预置运行结果。确认通过后再进入阶段 08 接入 fullstack Compose。
