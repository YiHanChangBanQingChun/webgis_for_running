# 阶段 04：启动空数据库、管理 schema 和恢复备份

## 目标

先证明“数据库容器能启动、PostGIS 可用、数据能持久保存、备份能恢复”，再导入真实训练数据。此时只使用空库或人为构造的小测试数据。

## 运行时机与前置条件

- 阶段 03 的镜像和 Compose 设计已完成，你自己已实现 db 服务和卷。
- Compose 配置通过检查，密码没有写入 Git。
- 真实 FIT 导入器尚未运行；本阶段只建空 schema/测试表。

## 操作步骤

### 1. 只启动 db 服务

    docker compose -f deployment/springboot/compose.yaml config --quiet
    docker compose -f deployment/springboot/compose.yaml up -d db
    docker compose -f deployment/springboot/compose.yaml ps

预期 config --quiet 无错误；ps 中 db 为运行/healthy。若 Compose 提示没有 db 服务，说明阶段 03 配置还没写好；若 unhealthy，先查日志：

    docker compose -f deployment/springboot/compose.yaml logs --tail 100 db

这一步不要使用 down -v，也不要修改 FastAPI Compose。

### 2. 查看实际数据库版本

把下面的示例账号和库名换成你本机的配置；不要把真实密码放在命令参数中。

    docker compose -f deployment/springboot/compose.yaml exec -T db psql -U __DB_USER__ -d __DB_NAME__ -c "SELECT version();"

预期得到 PostgreSQL 版本行。认证失败时检查 Compose 环境变量和数据库首次初始化规则；改了初始化环境变量不会自动改已有数据卷里的旧密码。

### 3. 选一种 schema migration 方法并创建第一个版本

在 README/源码中说明你选 Flyway、Liquibase 或经过论证的其他版本管理方式。初学阶段建议选一种，不要同时维护两套。

若把 Flyway 集成进现有 Spring Boot，应先核实它与项目当前 Spring Boot 版本兼容，再由你添加依赖、数据源配置和第一个版本迁移文件。安装 PostGIS 扩展要使用有足够权限的数据库管理员/迁移账号；不要假定日常运行 API 的最小权限账号也能创建扩展。迁移文件负责创建扩展、schema、角色权限或表结构；以后只新增版本文件，不静默改写已经应用的历史迁移。

在空测试数据库上启动迁移后，预期日志能指出迁移版本及成功/失败。如果失败，修复迁移脚本并在可丢弃的测试库重新演练；不要直接对唯一数据卷试错。

### 4. 检查 PostGIS 扩展

确认 migration 或你选定的扩展初始化步骤已经执行，再查询：

    docker compose -f deployment/springboot/compose.yaml exec -T db psql -U __DB_USER__ -d __DB_NAME__ -c "SELECT PostGIS_Full_Version();"

预期返回 PostGIS 与 PostgreSQL 版本信息。若提示函数不存在，说明扩展未安装/启用；回到阶段 03 核对镜像，再检查数据库初始化或迁移日志。

### 5. 验证 named volume 持久化

在测试表中插入一条不会包含个人数据的假记录；停止并移除数据库容器但保留卷，再启动 db，重新查询这条记录。预期仍能看到记录。

停止服务时可以用不带 -v 的 Compose stop/down；命令前先核对项目名和卷名。删除卷会删除数据库数据。

### 6. 练习备份与恢复

备份目标放仓库目录之外。示意操作如下；路径、服务名、账号和数据库名由你按实际配置替换：

    docker compose -f deployment/springboot/compose.yaml exec -T db pg_dump -U __DB_USER__ -d __DB_NAME__ -Fc > /仓库外目录/webgis-test.dump

创建一个空测试库/新测试卷，再把备份恢复进去。不要把恢复命令对着正在使用的唯一数据库直接执行。预期 pg_restore 无致命错误，迁移历史、测试表和测试行都可查询。

例如，将占位账号、空测试库名和备份路径替换为实际值后，可从 Mac 终端把备份流入数据库容器：

    docker compose -f deployment/springboot/compose.yaml exec -T db pg_restore -U __DB_USER__ -d __EMPTY_TEST_DB__ --no-owner < /仓库外目录/webgis-test.dump

预期命令退出码为 0。该恢复目标必须是新建的空测试库；不要直接对当前唯一数据库运行。

## 常见误区

- Docker Desktop 显示容器 Up，只能说明进程运行；不能证明 PostGIS 扩展、迁移或数据正确。
- 数据卷不是备份。备份文件必须能从当前数据库独立恢复。
- 镜像首次初始化变量一般只在空数据目录上生效；换密码的方式要按数据库角色管理操作，不是只编辑 .env。
- PostGIS 扩展文件在镜像内可用，不代表当前数据库已执行 CREATE EXTENSION。

## 本阶段预期交付

- 空数据库可启动且通过健康检查。
- PostgreSQL 和 PostGIS 版本核验结果。
- 至少一个版本化 schema migration。
- 测试卷重建后数据仍在；备份成功恢复到另一测试库/卷。

## 通过条件与停止条件

- 通过：新卷可创建 schema；PostGIS 函数可用；恢复演练成功；真实业务数据仍未导入。
- 停止：磁盘卷丢失、数据库健康检查失败、迁移不能从空库执行或备份恢复失败。修复后重新从空测试环境验证。
