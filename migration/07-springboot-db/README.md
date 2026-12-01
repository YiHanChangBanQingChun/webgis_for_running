# 阶段 07：Spring Boot 从 JSON Repository 改为数据库

## 目标

保留现有 HTTP 接口与 Vue 页面行为，逐步把数据读取从本地 JSON/GeoJSON 切换到 PostgreSQL/PostGIS。

## 运行时机与前置条件

- 阶段 04 的 schema migration 已能建库。
- 阶段 05 全量导入完成，阶段 06 的质量门通过。
- 保留现有 JSON/GeoJSON 数据和原 API 镜像，作为对比与回滚依据。

## 当前代码从哪里开始看

在 **backend_springboot/api/src/main/java/dev/runningatlas/api/activity/ActivityRepository.java** 中，当前 Repository 读取活动 JSON、质量报告、空间网格和轨迹 GeoJSON，并做缓存。Controller 和 Service 已形成分层；改造优先替换数据访问层，不要一次重写所有 Controller。

## 操作步骤

### 1. 先列接口输入/输出契约

从现有 API 和测试响应记录以下项：URL、请求参数、分页默认值、字段名、空值约定、错误 HTTP 状态码。主要包括活动分页、日历、月度/范围统计、单活动详情、轨迹、insights、空间网格、profile、quality report 和 health。

预期这份清单能作为 JSON 版与 DB 版的对照标准。轨迹数据量大，必须保留分页/单活动加载方式，不能让首页一次读取所有 track_points。

### 2. 增加数据库依赖和安全配置

由你在 pom.xml 中加入与当前 Spring Boot 版本兼容的 PostgreSQL JDBC 驱动，以及前一阶段选定的迁移工具。通过环境变量配置 JDBC URL、用户名和密码。

容器内 URL 的主机名应是 Compose service 名 db；在 Mac 上本机运行 API 时，才通过本机回环地址和临时映射端口连接。容器内的 localhost 指向 API 自己，不指向数据库。

不要把真实口令放入 application.properties、Dockerfile、测试资源或 Git。

### 3. 分小步替换 Repository

建议按此顺序，一次只改一类查询：

1. readiness/quality report：从数据库是否可连、schema 版本和导入批次状态判断数据是否就绪。
2. 活动列表与详情：实现分页、排序和现有筛选参数。
3. 单次轨迹：按 activity_id 和 sequence_no 查询，生成现有页面接受的 GeoJSON/指标结构。
4. 日历、统计、insights 和空间网格：决定哪些从表实时聚合，哪些由导入阶段预计算。
5. 运动员 profile：确定其来源与更新路径；不能假设它自然存在于 FIT 数据库。

SQL 必须使用参数化查询。不要把 URL 参数直接拼接成 SQL 字符串。

### 4. 保持 API 契约并逐接口对照

先用一个小数据库和固定活动样例运行 JSON 版与数据库版接口。检查字段名、排序、分页 total、日期、单位、缺少 GPS 的行为、错误码和 GeoJSON 坐标顺序。

如需切换数据实现，可用明确的配置开关；默认值、回滚方式和移除开关的条件要写下来。不要让 Vue 同时兼容两个完全不同的响应结构。

### 5. 更新 health 与连接失败行为

数据库不可用时，health/readiness 应返回非就绪，而不应报告 api_ready。设置连接池超时、连接失败日志和启动重试策略；不要让健康检查无限等待。

### 6. 执行项目已有检查

在 API 工作目录按项目约定运行：

    cd backend_springboot/api
    ./mvnw -B -ntp -Dmaven.repo.local=../../.maven-cache test

预期构建和测试通过。然后本机启动 API，使用现有健康/活动/轨迹接口检查数据库连接。每增加一种查询，增补对应测试并对照旧数据响应。

## 本阶段预期交付

- PostgreSQL JDBC 与迁移工具配置。
- 数据库 Repository/查询层和必要 DTO/映射。
- 健康检查、错误处理、参数化查询和连接配置。
- API 契约对比记录及自动化回归测试。

## 通过条件与停止条件

- 通过：所有页面使用的 API 结果与 JSON 版一致到业务字段/口径；请求只加载所需活动；数据库故障能清晰报告。
- 停止：页面数据排序/时区/统计口径变化、逐点指标错位、接口无故改变、凭据进入仓库。先修 Repository/映射，不继续做 fullstack 发布。
