# 阶段 04：启动空数据库、管理 schema 和恢复备份

## 目标

先证明“数据库容器能启动、PostGIS 可用、数据能持久保存、备份能恢复”，再导入真实训练数据。此时只使用空库或人为构造的小测试数据。

## 运行时机与前置条件

- 阶段 03 的镜像和 Compose 设计已完成，你自己已实现 db 服务和卷。
- Compose 配置通过检查，密码没有写入 Git。
- 真实 FIT 导入器尚未运行；本阶段只建空 schema/测试表。

**本阶段执行顺序（2026-12-01 实测）：** 前置落地 → 启动 db → 核验版本 → 版本化迁移 → 核验 PostGIS → 卷持久化 → 备份恢复。下面每步都给出可直接执行的命令和实际结果。

## 操作步骤

### 0. 前置：把阶段 03 的纸面设计写入 Compose

阶段 03 只做设计，本阶段开始前必须先把 `db` 服务和卷真正写进 `deployment/springboot/compose.yaml`。若已完成可跳过；完整命令见 [阶段 03 README](../03-postgis-compose/README.md) 第 4、5 点结果块。

检查前置是否就绪：

```bash
cd /Users/yhcbqc/Developer/marathon_training/webgis_for_running
grep -n -A 24 '^  db:' deployment/springboot/compose.yaml
git check-ignore -v deployment/springboot/.env.db
```

预期：`db` 服务含 `image: kartoza/postgis:18-3.7--v2026.11.15`、`volumes: db_data:/var/lib/postgresql`，且 `.env.db` 被 Git 忽略。

### 1. 只启动 db 服务

```bash
cd /Users/yhcbqc/Developer/marathon_training/webgis_for_running
docker compose -f deployment/springboot/compose.yaml config --quiet
docker compose -f deployment/springboot/compose.yaml up -d db
docker compose -f deployment/springboot/compose.yaml ps db
docker compose -f deployment/springboot/compose.yaml logs --tail 100 db
```

预期 `config --quiet` 无错误；`ps` 中 db 为 `Up (healthy)`。 unhealthy 时先看日志。这一步不要使用 `down -v`，也不要修改 FastAPI Compose。

**执行结果：** db 容器 `running-webgis-springboot-fullstack-db-1` 为 `Up (healthy)`，端口显示 `5432/tcp`（内部 expose，未发布到宿主机）。

### 2. 查看实际数据库版本

**关键坑：** `psql` 不带 `-h` 会走 Unix socket（`/var/run/postgresql/.s.PGSQL.5432`），触发 `Peer authentication failed`。镜像内 `pg_hba.conf` 对 `127.0.0.1/32` 是 `scram-sha-256`，所以必须显式 `-h 127.0.0.1` 走 TCP 回环。密码只在容器内展开，不进 shell 历史。

```bash
docker compose -f deployment/springboot/compose.yaml exec -T db sh -c \
  'PGPASSWORD="$POSTGRES_PASS" psql -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DBNAME" -c "SELECT version();"'
```

**执行结果：**

```text
PostgreSQL 18.7 (Debian 18.7-1.pgdg13+2) on aarch64-unknown-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit
```

后续所有 `psql` / `pg_dump` / `pg_restore` 命令都要带 `-h 127.0.0.1`。若嫌重复，可在 `sh -c` 内先 `export PGHOST=127.0.0.1`。

### 3. 选一种 schema migration 方法并创建第一个版本

**当前状态：已完成（2026-12-01）。** 采用独立 SQL 版本表方案（零额外依赖，阶段 07 再把 Flyway 集成进 Spring Boot）：迁移文件按 `V<序号>__说明.sql` 命名，用 `public.schema_migrations` 记录已应用版本；以后只新增版本文件，不改历史文件。

**执行结果：** `migration/04-database-bootstrap/sql/V1__init_schema.sql` 已创建；数据库中 `public.schema_migrations` 有一行 `V1__init_schema | initial webgis schema | 2026-12-01 11:57:05+00`，`webgis.migration_probe` 表存在。

```bash
# 3.1 建版本记录表（一次性；管理员账号执行）
docker compose -f deployment/springboot/compose.yaml exec -T db sh -c \
  'PGPASSWORD="$POSTGRES_PASS" psql -h 127.0.0.1 -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DBNAME"' <<'SQL'
CREATE TABLE IF NOT EXISTS public.schema_migrations (
  version TEXT PRIMARY KEY,
  description TEXT,
  applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
SQL

# 3.2 写第一个迁移文件
mkdir -p migration/04-database-bootstrap/sql
cat > migration/04-database-bootstrap/sql/V1__init_schema.sql <<'SQL'
CREATE SCHEMA IF NOT EXISTS webgis;
CREATE TABLE IF NOT EXISTS webgis.migration_probe (
  id integer PRIMARY KEY,
  note text
);
SQL

# 3.3 执行迁移（事务化，失败即回滚）
docker compose -f deployment/springboot/compose.yaml exec -T db sh -c \
  'PGPASSWORD="$POSTGRES_PASS" psql -h 127.0.0.1 -v ON_ERROR_STOP=1 --single-transaction -U "$POSTGRES_USER" -d "$POSTGRES_DBNAME"' \
  < migration/04-database-bootstrap/sql/V1__init_schema.sql

# 3.4 登记版本
docker compose -f deployment/springboot/compose.yaml exec -T db sh -c \
  'PGPASSWORD="$POSTGRES_PASS" psql -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DBNAME"' <<'SQL'
INSERT INTO public.schema_migrations(version, description)
VALUES ('V1__init_schema', 'initial webgis schema')
ON CONFLICT (version) DO NOTHING;
SELECT * FROM public.schema_migrations;
SQL
```

注意：PostGIS 扩展由 kartoza 镜像在空卷首次初始化时通过 `POSTGRES_MULTIPLE_EXTENSIONS=postgis` 自动安装（见第 4 步），不写进 V1；迁移文件只管业务 schema/表/角色。迁移账号用管理员，API 运行账号在阶段 07 单独创建并授予最小权限。

### 4. 检查 PostGIS 扩展

```bash
docker compose -f deployment/springboot/compose.yaml exec -T db sh -c \
  'PGPASSWORD="$POSTGRES_PASS" psql -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DBNAME" -c "SELECT PostGIS_Full_Version();"'
```

**执行结果：**

```text
POSTGIS="3.7.0 1fdbb1c" [EXTENSION] PGSQL="180" GEOS="3.15.0-CAPI-1.21.0" PROJ="9.6.0" ... LIBXML="2.9.14"
```

`cron.database_name` 为 `running_webgis`（kartoza 镜像默认启用 pg_cron），这点会影响第 6 步恢复，见该步说明。

### 5. 验证 named volume 持久化

在测试表中插入不含个人数据的假记录；删容器但保留卷，再启动并查询：

```bash
docker compose -f deployment/springboot/compose.yaml exec -T db sh -c \
  'PGPASSWORD="$POSTGRES_PASS" psql -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DBNAME"' <<'SQL'
INSERT INTO webgis.migration_probe (id, note)
VALUES (1, 'volume-persistence-test')
ON CONFLICT (id) DO NOTHING;
SQL

docker compose -f deployment/springboot/compose.yaml stop db
docker compose -f deployment/springboot/compose.yaml rm -f db
docker compose -f deployment/springboot/compose.yaml up -d db

docker compose -f deployment/springboot/compose.yaml exec -T db sh -c \
  'PGPASSWORD="$POSTGRES_PASS" psql -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DBNAME" -c "SELECT * FROM webgis.migration_probe;"'
```

**执行结果：** 容器重建后仍查到 `1 | volume-persistence-test`，证明 `db_data` 卷持久化生效。

停止服务只用不带 `-v` 的 `stop` / `rm` / `down`；`docker compose down -v` 会删除命名卷。

### 6. 练习备份与恢复

备份放仓库外（`~/.webgis-backups/` 已被本机忽略，不在 Git 内）。**不要**对正在使用的唯一数据库做覆盖式恢复。

```bash
mkdir -p ~/.webgis-backups
docker compose -f deployment/springboot/compose.yaml exec -T db sh -c \
  'PGPASSWORD="$POSTGRES_PASS" pg_dump -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DBNAME" -Fc' \
  > ~/.webgis-backups/webgis-test.dump
ls -lh ~/.webgis-backups/webgis-test.dump
```

直接把完整备份恢复到另一个空库时，若用 `pg_restore ... --no-owner` 不带过滤，会报 6 个 `pg_cron` 相关错误（`cron.database_name` 固定为 `running_webgis`，导致 `CREATE EXTENSION pg_cron` 和 `cron.job` 数据无法写入新库）。业务表其实已恢复成功，但这些 error 会污染恢复日志。

**干净恢复方案**（实测 `pg_restore` 退出码 0、无 error）：先建空库并手动建业务 schema（`pg_restore -n` 不会自动创建 schema），再只恢复 `webgis` schema：

```bash
# 6.1 新建空测试库
docker compose -f deployment/springboot/compose.yaml exec -T db sh -c \
  'PGPASSWORD="$POSTGRES_PASS" psql -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DBNAME" \
   -c "DROP DATABASE IF EXISTS webgis_restore_clean;" -c "CREATE DATABASE webgis_restore_clean;"'

# 6.2 先建 schema
docker compose -f deployment/springboot/compose.yaml exec -T db sh -c \
  'PGPASSWORD="$POSTGRES_PASS" psql -h 127.0.0.1 -U "$POSTGRES_USER" -d webgis_restore_clean -c "CREATE SCHEMA webgis;"'

# 6.3 只恢复业务 schema，绕开 pg_cron
docker compose -f deployment/springboot/compose.yaml exec -T db sh -c \
  'PGPASSWORD="$POSTGRES_PASS" pg_restore -h 127.0.0.1 -U "$POSTGRES_USER" -d webgis_restore_clean -n webgis --no-owner' \
  < ~/.webgis-backups/webgis-test.dump

# 6.4 验证恢复结果
docker compose -f deployment/springboot/compose.yaml exec -T db sh -c \
  'PGPASSWORD="$POSTGRES_PASS" psql -h 127.0.0.1 -U "$POSTGRES_USER" -d webgis_restore_clean -c "SELECT * FROM webgis.migration_probe;"'
```

**执行结果：** `pg_restore` 退出码 0，`webgis.migration_probe` 查到 `1 | volume-persistence-test`。注意此时尚未执行第 3 步，备份中还没有 `public.schema_migrations`；执行第 3 步后若要用 `-n webgis` 过滤，会漏掉 `public` schema 下的版本表，需要改用 TOC 过滤或单独恢复该表。

清理多余测试库（保留一个即可）：

```bash
docker compose -f deployment/springboot/compose.yaml exec -T db sh -c \
  'PGPASSWORD="$POSTGRES_PASS" psql -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DBNAME" \
   -c "DROP DATABASE IF EXISTS webgis_restore_test;" -c "DROP DATABASE IF EXISTS webgis_restore_clean;"'
```

## 常见误区

- Docker Desktop 显示容器 Up，只能说明进程运行；不能证明 PostGIS 扩展、迁移或数据正确。
- 数据卷不是备份。备份文件必须能从当前数据库独立恢复。
- 镜像首次初始化变量一般只在空数据目录上生效；换密码的方式要按数据库角色管理操作，不是只编辑 .env。
- PostGIS 扩展文件在镜像内可用，不代表当前数据库已执行 CREATE EXTENSION（本镜像已通过环境变量自动安装）。
- `psql` 不带 `-h` 会走 Unix socket 触发 peer 认证失败；一律显式 `-h 127.0.0.1`。
- kartoza 镜像默认带 pg_cron 且绑定 `running_webgis`；跨库恢复用 `-n webgis` 过滤，或接受 pg_cron 相关的 ignored errors。

## 本阶段预期交付

- [x] 空数据库可启动且通过健康检查。
- [x] PostgreSQL 和 PostGIS 版本核验结果。
- [x] 至少一个版本化 schema migration（`V1__init_schema.sql` + `public.schema_migrations` 记录）。
- [x] 测试卷重建后数据仍在；备份成功恢复到另一测试库/卷。

## 通过条件与停止条件

- 通过：新卷可创建 schema；PostGIS 函数可用；恢复演练成功；真实业务数据仍未导入。
- 停止：磁盘卷丢失、数据库健康检查失败、迁移不能从空库执行或备份恢复失败。修复后重新从空测试环境验证。
