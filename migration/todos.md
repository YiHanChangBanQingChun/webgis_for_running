# WebGIS → PostgreSQL / PostGIS 迁移 TODO

整理日期：2026-12-01

目标：保留现有 Vue + Spring Boot 页面，在 Docker Compose 的 `running-webgis-springboot-fullstack` 项目中增加 PostgreSQL/PostGIS，把 FIT 运动活动、逐点轨迹及心率/高程等属性迁入数据库，再让 Spring Boot 从数据库查询。

## 阶段学习说明

先从 [迁移路线总览](README.md) 阅读，再按阶段进入对应文件夹。每个阶段文档说明运行时机、操作顺序、预期结果和停止条件；其中写着“实现后”的命令当前并不存在，实际 Docker/SQL/Python/Java 配置由你按说明完成。

| 阶段 | 说明 |
|---|---|
| 0 现状盘点 | [00-baseline](00-baseline/README.md) |
| 1 FIT 数据审计 | [01-data-audit](01-data-audit/README.md) |
| 2 数据模型 | [02-schema-design](02-schema-design/README.md) |
| 3 PostGIS 镜像与 Compose | [03-postgis-compose](03-postgis-compose/README.md) |
| 4 空数据库、迁移与备份 | [04-database-bootstrap](04-database-bootstrap/README.md) |
| 5 FIT 导入器 | [05-fit-import](05-fit-import/README.md) |
| 6 数据质量与空间验证 | [06-data-validation](06-data-validation/README.md) |
| 7 Spring Boot 数据访问 | [07-springboot-db](07-springboot-db/README.md) |
| 8 Fullstack 部署 | [08-fullstack-deploy](08-fullstack-deploy/README.md) |
| 9 切换与运维 | [09-cutover-operations](09-cutover-operations/README.md) |

## 当前状态与边界

- 当前数据链是“原始 FIT → Python 解析与质量检查 → JSON/GeoJSON → Spring Boot/FastAPI → Vue”；Spring Boot 的 `ActivityRepository` 仍从派生文件读取数据，尚未连接 PostgreSQL。
- `deployment/springboot/compose.yaml` 已定义 `running-webgis-springboot-fullstack`，里面有 `web` 与 `api` 两个服务；本计划是在这套 Compose 配置中增加 `db`，不改动 FastAPI 联合站点 `running-webgis-fullstack`。
- 当前 `data/processed/import-report.json` 记录了 630 场活动、其中 620 场有 GPS、约 170 万条 FIT record 消息。它是一个导入快照；正式导入前要重新对指定新导出做审计，以审计结果为准。
- FIT 解析与清洗继续由 Python 离线完成；数据库负责保存规范化后的活动、轨迹点和来源信息。API 请求时不解析 FIT。
- 原始 FIT、个人 GPS 数据、数据库卷、密码和备份都不提交 Git。JSON/GeoJSON 在迁移验收完成前保留为回退来源。

## 先修正两个实施概念

- **数据库容器通常不需要自建 Dockerfile。** 先选用带 PostGIS 扩展的维护中镜像并固定 PostgreSQL/PostGIS 版本与镜像变体；只有要加入自定义扩展或组织内构建步骤时，才考虑自建 Dockerfile。镜像标签和目标架构要在实施时核对，不在本计划里预先猜版本号。
- **macOS 是容器宿主机，数据库容器运行 Linux。** 需要确定的是容器镜像所用的 Linux 发行版/变体、PostgreSQL 主版本、PostGIS 版本和 Apple Silicon (`linux/arm64`) 支持；不需要把数据库容器改写成 macOS 程序。

## 阶段 0：盘点现状并定迁移边界

- [ ] 核对当前有效的新 FIT 导出目录、文件数、活动 ID、FIT 解析报告和已有派生数据的生成时间；记录本次导入的来源路径标识与清单摘要。
- [ ] 检查 `deployment/springboot/compose.yaml`、API 镜像构建流程、现有端口、网络、卷和健康检查；确认本轮只扩展 Spring Boot fullstack。
- [ ] 记下当前 API 对外接口与页面依赖的响应格式，尤其活动列表、活动详情、轨迹、insights、统计、质量状态和空间网格接口。
- [ ] 明确迁移期间保留 JSON/GeoJSON 与最近可用数据备份；数据库验证通过前不切换唯一数据源。

**验收条件：** 有一份可复查的源数据清单、当前接口清单和回退点；不把旧导出、测试文件或运行中 Docker 容器误当成新数据源。

## 阶段 1：审计 FIT、去重规则与质量口径

- [ ] 重新运行现有完整导入/质量检查流程，读取 `import-report.json` 和逐活动解析状态；分类记录完整、带警告、无 GPS、部分字段缺失和解析失败的活动。
- [ ] 明确活动唯一键与来源字段：活动 ID 按字符串保存；记录来源设备/平台、来源活动 ID、原始 FIT 文件 SHA-256、导入批次。不得只凭名称、日期或距离合并活动。
- [ ] 审核 FIT 与其他来源的重复活动处理规则；区分“同一源文件重复导入”和“同一运动被不同设备重复记录”。后者保留来源证据，并按已有确认规则决定主记录，不自动丢弃轨迹。
- [ ] 盘点 `data/activity-overrides.json` 等人工确认的混合运动/排除说明，确定数据库如何保留标注、原始运动类型与正式训练统计口径。
- [ ] 统计记录点数、每场轨迹点数、坐标范围、时间顺序/重复时间、距离单调性、心率/高程/速度等字段缺失比例和异常值；抽查 FIT 警告活动及特殊活动。
- [ ] 确认时间语义与单位：FIT `date_time` 的 UTC 处理、显示用中国日期、距离米、速度米/秒、高程米、心率 bpm；未知或缺失值存 `NULL`，不伪造为 0。

**验收条件：** 有明确的字段字典、单位/时区说明、重复数据决策表和可量化的导入前质量基线。解析失败项有处理策略，不能静默消失。

## 阶段 2：先设计关系模型与空间表达

- [ ] 设计 `activities`：活动主键、source/source_activity_id、运动类型、开始/结束时间、时长、距离、来源/解析状态和人工标注等。
- [ ] 设计 `track_points`：`activity_id`、点序号、采样时间、`geometry(Point,4326)`、距离、心率、高程、速度、步频、功率及其他实际存在的 FIT 指标；可空指标使用可空列。
- [ ] 设计来源/导入审计结构（如 `activity_sources`、`import_runs`），保留文件哈希、导入时间、解析器版本、批次状态和行数，方便追溯与重复执行。
- [ ] 用字符串类型保存 FIT/平台活动 ID；建立能表达来源命名空间的唯一约束，例如 `(source, source_activity_id)`，并为轨迹点设置 `(activity_id, sequence_no)` 唯一约束。
- [ ] 评估是否需要单独保存整条 LineString。逐点几何与逐点属性应作为保留心率/高程/时间等信息的基础；LineString 可由有序点生成或作为派生缓存，不能替代点表。
- [ ] 决定高程是否同时写入几何 Z。缺失高程常见时，优先把高程保存在普通数值列；只有确有 3D 空间查询需求时再定义一致的 Z 规则。
- [ ] 设计索引：轨迹几何 GiST 索引；活动与序号、活动与时间等 B-tree 索引。按实际页面查询再决定是否增加其他索引。
- [ ] 用少量真实样本验证 API 所需的轨迹 GeoJSON 与统计 SQL，确认 GeoJSON 坐标顺序为 `[经度, 纬度]`、SRID 为 4326。

**验收条件：** ER 图/表字段说明、主键/唯一约束、单位和索引方案经过样例查询验证；能说明一条 FIT sample 如何变成一行数据库记录。

## 阶段 3：确定镜像版本与数据库容器配置

- [ ] 根据阶段 2 的需求选择受维护的 PostGIS 镜像，固定 PostgreSQL 主版本、PostGIS 版本和 Linux 镜像变体；确认镜像支持 Mac Apple Silicon 的 `linux/arm64`，并记录镜像来源与升级策略。
- [ ] 确认数据库容器只在 Docker 内部网络提供 `5432`；本机调试如需直连，只临时绑定 `127.0.0.1`，部署配置不向外网发布数据库端口。
- [ ] 在 `deployment/springboot/compose.yaml` 规划 `db`：命名卷保存数据、健康检查、重启策略、资源/日志边界；服务名使用 `db` 供 API 在内部网络发现。
- [ ] 将开发凭据放入未跟踪的环境文件或 Docker secrets；提供不含密码的 `.env.example`，数据库应用账号遵循最小权限，不使用超级用户连接 API。
- [ ] 把卷、容器和镜像的生命周期写清：删容器不等于备份；`docker compose down -v` 会删除数据库卷，日常停止/重建不得误删卷。
- [ ] 仅在确有定制需求时编写数据库 Dockerfile；初始化扩展/权限与后续结构变化分开管理，不能把只在空数据卷首次运行的初始化脚本当作版本迁移工具。

**验收条件：** Compose 配置可解析；镜像版本、目标架构、数据卷、内部网络、健康检查和凭据来源均明确。Mac 重建数据库容器后数据仍在。

## 阶段 4：建库、版本化迁移与备份恢复

- [ ] 启动空数据库，确认 `db` healthy，并核实容器实际 PostgreSQL/PostGIS 版本和 `postgis` 扩展可用。
- [ ] 用版本化迁移工具管理表、约束、索引和扩展；迁移文件纳入源码控制，记录数据库迁移版本。不要只依赖容器首次启动脚本维护长期 schema。
- [ ] 创建数据库、schema、应用角色及权限；确认应用角色不能执行不必要的超级用户操作。
- [ ] 验证命名卷在数据库容器重新创建后保留数据；记录查看日志、连接数据库、停止和启动服务的基本操作。
- [ ] 定义 `pg_dump` 备份频率/文件位置、备份保留规则、恢复命令和恢复验收；备份放在 Git 仓库之外，至少完成一次恢复到空卷的演练。

**验收条件：** 空环境可从迁移脚本重建 schema；PostGIS 查询可运行；数据库容器重建不会清空卷；备份能恢复出可查询数据。

## 阶段 5：实现可重复的 FIT → PostGIS 导入

- [ ] 保持现有 Python FIT 解析/质量检查流程；新增独立数据库导入步骤，将规范化活动与 sample 导入 PostGIS，不在 Spring Boot 启动时导入原始 FIT。
- [ ] 支持先写 staging（暂存）表/批次，再校验后事务提交；大批量轨迹点优先使用 PostgreSQL `COPY` 或分批写入，避免逐点网络往返。
- [ ] 按来源和活动键实现幂等 upsert；同一批数据重复运行不产生重复活动/轨迹点。数据发生变化时有明确定义的更新/替换策略并记录来源 SHA。
- [ ] 处理无 GPS 活动：保留活动摘要，不创建虚构轨迹；逐点指标缺失时存 `NULL`。导入程序应报告跳过、警告和失败数量及原因。
- [ ] 导入失败不得覆盖最后一版有效数据；记录批次状态，保证整批回滚或可安全续跑，并保留原始 FIT 为不可变来源。
- [ ] 将原始 FIT、完整归档 JSON 与派生展示 JSON 的职责区分清楚；数据库只装入当前查询和分析确实需要的标准化字段，不把 FIT 所有消息无差别展开成业务表。

**验收条件：** 同一批至少重复导入两次，行数不增长；失败批次可以回滚/续跑；导入程序输出可审计报告，原始数据未被改写。

## 阶段 6：核对数据质量和空间查询

- [ ] 对比源文件数、解析成功/警告/失败数、数据库活动数、含 GPS 活动数及轨迹点总数；差异逐项可解释。
- [ ] 按活动核对 sample 数、序号连续性、时间范围、坐标有效性、经纬度顺序、SRID、距离和摘要字段；检查异常点与重复点策略。
- [ ] 抽样对比普通跑步、长距离、缺失字段、解析警告、无 GPS、人工标注/混合运动等活动与 FIT/JSON 原始结果。
- [ ] 验证 GeoJSON 轨迹输出与现有页面一致；验证 PostGIS 空间范围过滤（如 bbox/`ST_DWithin`）确实能用 GiST 索引，并观察查询计划与耗时。
- [ ] 比较数据库大小、导入时长、主要 API 查询耗时；依据实测调整批量大小、索引和轨迹读取方式，不预先过度索引。
- [ ] 生成导入质量报告，包含导入批次、源文件清单摘要、行数、缺失率、异常项、耗时和可回退版本。

**验收条件：** 数据计数与抽样对照通过；地图轨迹位置正确；空间查询和索引有效；异常均有报告，不以“容器启动成功”代替数据验收。

## 阶段 7：改造 Spring Boot 数据访问层

- [ ] 为 Spring Boot API 增加 PostgreSQL JDBC 驱动和数据库连接配置；从环境变量读取连接地址、数据库名和凭据，不把秘密写进镜像或 Git。
- [ ] 让 Spring Boot 使用版本化 schema migration；区分数据库初始化管理员与运行时应用账号，并处理 API readiness：数据库不可用时健康状态应准确反映依赖未就绪。
- [ ] 替换当前从 `ActivityRepository` 读取 JSON/GeoJSON 的实现为数据库查询；先维持 Controller 与 Vue 依赖的 API 响应结构，避免前后端同时大改。
- [ ] 选择清晰的数据访问方式：可先用 Spring JDBC/参数化 SQL 学习关系与空间查询；仅在对象关系映射确有收益时再引入 JPA/Hibernate Spatial。
- [ ] 用 SQL/PostGIS 生成或读取 GeoJSON 轨迹，并保留轨迹点顺序及心率/高程等 series 对齐关系；分页读取活动列表，避免一次取回全部 170 万 sample。
- [ ] 对照现有回归样例检查活动分页、详情、轨迹、insights、统计、质量状态和空间网格接口；补数据库容器不可用、空库、缺字段和无 GPS 活动的错误处理。
- [ ] 在 JSON 版与 DB 版接口并行比对期间保留明确切换开关/回滚方式；确认页面功能和结果一致后再把数据库设为默认数据源。

**验收条件：** Spring Boot 能从 `db` 查询；现有页面接口契约不意外改变；主要 API 结果与 JSON 版本核对一致；数据库断连时 readiness 与日志能说明原因。

## 阶段 8：接入 `running-webgis-springboot-fullstack`

- [ ] 将 `db` 服务和命名卷加入现有 `deployment/springboot/compose.yaml`；让 `api` 通过 Compose 服务名 `db:5432` 连接，不使用 Mac 的 `localhost` 作为容器间地址。
- [ ] 为 API 配置 DB 环境变量；配置健康依赖和启动顺序。Compose 的启动顺序不能替代应用连接重试与数据库 readiness 检查。
- [ ] 更新 API 镜像构建配置，使 JDBC/迁移代码进入镜像；不把数据库数据复制进 API 镜像，也不在 Dockerfile 中写个人路径。
- [ ] 维持 Web 入口现有端口 `18083`；数据库不公开端口，API 只在 Compose 内由 web/Nginx 访问。
- [ ] 首次联调使用测试数据或可回退的个人数据副本；检查 Compose 项目分组、服务名解析、健康状态、日志和重启行为。
- [ ] 不将 db 单独启动在另一个默认 Compose 网络后，期待现有 API 自动找到它。若确需分开 Compose 文件，必须明确设计并管理共享 external network；本项目优先在同一 fullstack Compose 项目管理 web/api/db。

**验收条件：** Docker Desktop 中 `running-webgis-springboot-fullstack` 项目包含 web、api、db；网页能访问数据库版 API；DB 无外部发布端口；重启整组服务不会丢数据。

## 阶段 9：切换、回滚与长期维护

- [ ] 完成数据库版全链路验收后，再决定是否停止 API 对 JSON 派生数据的依赖；原始 FIT 与至少一份 JSON/GeoJSON 回退快照继续保留。
- [ ] 写下从旧 API 镜像/配置回滚的步骤、数据库 schema 回滚策略、数据恢复流程及已知数据损失边界；应用镜像和数据库 schema 要一并考虑。
- [ ] 记录本地启动、导入、状态查看、日志、备份、恢复和安全停止命令；为版本升级注明先备份、执行迁移、验证、失败回退的顺序。
- [ ] 明确这套 Compose 用于本地/学习部署；它是单机容器编排，不等同于 Kubernetes 集群或自动高可用数据库。若以后面向生产，再单独评估托管 PostgreSQL、访问控制、TLS、监控、异地备份和故障恢复目标。

**最终完成条件：** 新导出数据可重复、可审计地导入 PostGIS；Spring Boot 使用数据库提供现有页面需要的数据；备份恢复及版本回退有实际演练记录；个人运动数据和凭据未进入 Git。
