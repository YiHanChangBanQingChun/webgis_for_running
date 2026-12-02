# 阶段 03：选择 PostGIS 镜像并设计 Compose

## 目标

决定数据库容器运行哪个 Linux/PostgreSQL/PostGIS 版本，以及它如何加入已有 Compose 项目。这里先做选择和设计，再由你自己修改 Compose；本文件不是数据库 Dockerfile。

## 运行时机与前置条件

- 阶段 02 的字段模型已通过。
- 确认 Docker Desktop 可以正常运行。版本和标签是实施时需查证的信息，本指南不预先固定一个可能过时的版本。

## 先弄清 macOS 与 Linux 容器

Mac 是容器宿主机。PostgreSQL/PostGIS 进程会在 Linux 容器里运行；不是把数据库安装成 macOS 服务。选镜像时核对：

1. PostgreSQL 主版本。
2. PostGIS 版本及镜像是否已含所需扩展。
3. 镜像内 Linux 发行版/变体和维护状态。
4. 是否支持 Apple Silicon 对应的 linux/arm64 平台。
5. 镜像说明规定的数据目录、健康检查方式、初始化环境变量和升级限制。

不要用浮动的 latest 作为长期版本记录。固定到明确标签；重要部署还应记录 digest，并规定何时升级。

## Dockerfile 与 Compose 的分工

- 数据库的运行模板一般直接选带 PostGIS 的维护镜像。只是为了有 PostgreSQL + PostGIS 而另写 Dockerfile，通常是在重复安装工作。
- 仅当以后需要自定义扩展、组织证书、内部代理设置或审计要求时，再考虑自建 DB Dockerfile。
- Compose 描述 web、api、db 如何协同运行。数据库数据通过 named volume 保存，不复制进 image。

## 操作步骤

### 1. 记录 Docker 引擎和镜像平台

    docker version
    docker info

预期 Client 与 Server 都能返回版本信息。在 docker info 中找到 Docker Engine 的 OS 与 Architecture；Apple Silicon 上通常需要确认镜像清单包含 arm64。客户端平台与容器平台是两个概念。

**本次执行结果（2026-12-01）：**

- `docker version`：Client 29.9.2 / API 1.56 / `darwin/arm64` / context `desktop-linux`；Server 为 Docker Desktop 4.97.0 (244584)，Engine 29.9.2 / API 1.56 / `linux/arm64`，kernel 7.0.14-linuxkit。
- `docker info`：Server `OSType: linux`、`Architecture: aarch64`、CPUs 10、内存 7.748GiB、storage driver `overlayfs`；当前 4 个容器（均停止）、10 个镜像。插件含 buildx 0.38.1、Compose 5.6.1。
- 结论：宿主机是 Apple Silicon 的 macOS，容器引擎是 Linux/arm64；镜像必须提供 `linux/arm64` manifest，否则会走模拟或无法启动。

### 2. 查官方镜像资料与候选 tag

在 PostGIS 镜像维护方的官方页面/镜像仓库里核对候选标签、PostgreSQL 与 PostGIS 版本、Linux 变体、数据目录和支持平台。不要只根据博客中的旧命令选标签。

可用 Docker 的镜像工具查看候选标签公开的平台列表：

    docker buildx imagetools inspect postgis/postgis:替换为官方文档中确认的候选标签

预期输出包含 manifest 信息和可用平台。确认目标有 linux/arm64 后才继续。若命令不存在，先按本机 Docker Desktop 版本查 buildx 是否可用，不要临时换来源不明的镜像。

**本次执行结果（2026-12-01）：**

- 官方 `postgis/postgis` 资料（`github.com/postgis/docker-postgis`，版本页标注 2026-11-20）：当前稳定线是 PostgreSQL 14–19 + PostGIS 3.7.0，Debian 基础为 `trixie`、Alpine 变体为 `alpine:3.24`；`*-3.5` / `*-3.6` 稳定 tag 已不再更新（仅 `15-3.6-alpine` 例外）。官方仓库写明支持架构为 **amd64**，未列 arm64。
- 关键路径差异：PostgreSQL 18+ 数据目录为 `/var/lib/postgresql`，14–17 为 `/var/lib/postgresql/data`；初始化变量为 `POSTGRES_PASSWORD` / `POSTGRES_USER` / `POSTGRES_DB`，仅在空数据目录生效。
- `imagetools inspect` 实测（全部只有 `linux/amd64` + attestation，**没有 linux/arm64**）：`postgis/postgis:18-3.7`（index digest `sha256:6c3614d7…`）、`17-3.7`（`sha256:2b9c82af…`）、`16-3.7`（`sha256:16f09f89…`）、`19-3.7`、`15-3.7-alpine`、`14-3.7-alpine`、`15-3.6-alpine`。**因此官方镜像命中本阶段停止条件，不能用于本机。**
- 替代候选：`kartoza/postgis`，Docker Hub 最近 2 天仍有推送，GitHub `kartoza/docker-postgis` 持续维护。`imagetools inspect kartoza/postgis:18-3.7--v2026.11.15` 同时列出 `linux/amd64` 与 `linux/arm64`（index digest `sha256:5dc2a387…`；arm64 manifest `sha256:f2f9de0b…`）。PostgreSQL 17 线的 `kartoza/postgis:17-3.5--v2025.11.15` 也有 arm64，但 PostGIS 3.5 已不是当前稳定主线。
- kartoza 镜像文档要点（来自 `develop` 分支 README / Advanced-Configuration）：变量为 `POSTGRES_USER`、`POSTGRES_PASS`、`POSTGRES_DBNAME`、`POSTGRES_MULTIPLE_EXTENSIONS`；默认 admin 用户 `docker`、默认库 `gis`；PostGIS 默认安装；`DATADIR` 默认 `/var/lib/postgresql/<major>`，建议把 named volume 挂到父目录 `/var/lib/postgresql`；默认只允许 Docker 私网连接（`ALLOW_IP_RANGE`），SSL 默认启用但不强制（`FORCE_SSL=TRUE` 才强制）。

### 3. 填写镜像决策记录

    PostgreSQL 主版本：
    PostGIS 版本：
    Linux 变体：
    固定 image tag：
    linux/arm64 是否存在：
    数据卷目标路径（依据镜像文档）：
    版本升级来源与计划：

在最终版本选择前，先核对 Java JDBC 驱动支持和数据库版本支持周期；不要因为教程代码能连接就忽略生命周期。

**本次执行结果（2026-12-01）：镜像版本记录卡**

| 项目 | 选定值 | 依据 |
|---|---|---|
| 镜像来源 | `kartoza/postgis`（社区维护，持续推送） | 官方 `postgis/postgis` 无 arm64，命中停止条件 |
| PostgreSQL 主版本 | 18（当前次要版本 18.7） | PostgreSQL 官网：18 于 2025-09-25 发布，支持至 2030-11-14 |
| PostGIS 版本 | 3.7.0 | kartoza 18-3.7 线；PostGIS 当前稳定主线 |
| Linux 变体 | Debian `trixie` slim | kartoza Dockerfile：`ARG DISTRO=debian / IMAGE_VERSION=trixie / IMAGE_VARIANT=slim` |
| 固定 image tag | `kartoza/postgis:18-3.7--v2026.11.15` | 用带日期的固定 tag，不用 `latest` 或浮动 `18-3.7` |
| 已核验 manifest | index `sha256:5dc2a387…`；arm64 `sha256:f2f9de0b…` | `docker buildx imagetools inspect` 输出 |
| linux/arm64 是否存在 | 是 | 同上，明确列出 `linux/arm64` |
| 数据卷目标路径 | 容器内 `/var/lib/postgresql` | kartoza `DATADIR=/var/lib/postgresql/<major>`，挂父目录以兼容小版本升级 |
| 健康检查 | `pg_isready`，配合 `POSTGRES_USER` / `POSTGRES_DBNAME` | 镜像自带 PostgreSQL 客户端；不用 curl 探测端口 |
| 版本升级来源与计划 | Docker Hub kartoza/postgis tags + GitHub 仓库 README/Dockerfile | 升级前先 `pg_dump`，在副本测试；大版本升级不做“改 tag 即完成” |

- JDBC 兼容性核对：pgJDBC 官方说明当前驱动兼容 PostgreSQL 8.2 及以上，PostgreSQL 18 在支持范围内；阶段 07 引入驱动时仍要核对 Spring Boot 4.1.1 实际解析到的驱动版本。
- 升级策略补充：PostgreSQL 18 相对 17 数据目录结构不同（`/var/lib/postgresql` vs `/var/lib/postgresql/data`），因此卷必须挂父目录，且升级前必须备份、在空卷上演练恢复。

### 4. 规划 db 服务配置

在纸面上为现有 deployment/springboot/compose.yaml 增加一个 db 服务和一个 named volume。数据库 API 连接使用 Compose DNS 服务名 db 和容器内端口 5432。

配置至少要说明：

| 项目 | 规划 |
|---|---|
| image | 固定的 PostGIS tag；不要写 latest |
| 环境变量 | 数据库名、初始化管理员名、开发密码来源 |
| volume | named volume，挂到镜像文档规定的数据目录 |
| 网络 | 使用该 Compose project 自带网络 |
| healthcheck | 用数据库自带的 pg_isready 或镜像建议的探针 |
| restart | 采用明确策略 |
| ports | 联调时如需要，只绑定 127.0.0.1；默认部署不发布 5432 |

**本次执行结果（2026-12-01）：db service 配置草图**

下面是为 `deployment/springboot/compose.yaml` 设计的纸面草图，**本阶段尚未写入该文件**；实际添加在阶段 08 执行。

```yaml
# 追加到现有 running-webgis-springboot-fullstack 项目的 services 下
  db:
    image: kartoza/postgis:18-3.7--v2026.11.15
    env_file:
      - ./.env.db                              # 相对 compose 文件所在目录；未跟踪，仅本机保存凭据
    environment:
      POSTGRES_DBNAME: running_webgis          # 非秘密，写死即可
      POSTGRES_MULTIPLE_EXTENSIONS: postgis
      DATADIR_RECREATE_MODE: never             # 禁止重建已存在的数据目录
      # ALLOW_IP_RANGE 不设置：镜像默认只允许 Docker 私网连接
    volumes:
      - db_data:/var/lib/postgresql            # named volume，对齐 kartoza DATADIR 父目录
    expose:
      - "5432"                                 # 仅 Compose 内部可见；不写 ports
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U \"$$POSTGRES_USER\" -d \"$$POSTGRES_DBNAME\""]
      interval: 10s
      timeout: 5s
      retries: 12
      start_period: 60s
    restart: unless-stopped
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"

volumes:
  db_data:
```

| 项目 | 规划 |
|---|---|
| image | `kartoza/postgis:18-3.7--v2026.11.15`，固定 tag，不用 latest |
| 网络 | 复用现有项目默认网络；API 用服务名 `db:5432`，Mac 本机不作容器间地址 |
| 卷 | 单个 named volume `db_data` → `/var/lib/postgresql`；数据库数据不进镜像、不进 Git |
| 端口 | 不发布宿主机端口；仅 `expose: 5432` 给内部网络。QGIS 临时调试再单独绑定 `127.0.0.1` |
| 健康检查 | `pg_isready` 指向初始化账号与数据库，和 API 的 health 依赖联动 |
| 凭据 | `env_file` 指向未跟踪的 `.env.db`；`.env.example` 只给占位变量 |
| 应用账号 | 迁移用管理员账号；API 运行账号在阶段 04 单独创建并授予最小权限，不使用超级用户 |
| 与 web/api 的关系 | api 和 web 现有定义保持不动；本阶段不改端口 18083、不改 FastAPI Compose |

- 不编写数据库 Dockerfile：选现成维护镜像即可满足 PostgreSQL + PostGIS 需求，无自定义扩展或组织证书需求。
- 初始化扩展由镜像环境变量完成，属于“空卷首次初始化”；后续表结构变化交给阶段 04 的版本化迁移，不把初始化脚本当迁移工具。

### 5. 规划凭据和忽略规则

- 密码放本机未跟踪的环境文件或 Docker secrets；配置一个不含秘密的示例文件。
- 检查 .gitignore 是否忽略真实 .env 和数据库备份；不要把密码放 Dockerfile、Compose 示例或 shell 历史。
- 运行 API 的数据库账号使用最小权限，不使用超级用户。

**本次执行结果（2026-12-01）：**

- 仓库 `.gitignore` 现状：已忽略 `data/newdata*/`、`data/processed/`、`*.fit`、`*.sqlite3` 等，但**未忽略 `.env` 与数据库备份**。`git ls-files` 显示 `backend/.env`、`backend_springboot/api/.env`、`deployment/springboot/.env` 已被跟踪；检查其键名，当前只有镜像 tag、端口、路径，没有密码。
- 已在 `.gitignore` 追加规则：`deployment/**/.env.db*`、`**/*.dump`、`**/*.backup`、`backups/`。这样真实凭据文件、custom-format 备份和备份目录不会进入 Git；已跟踪的旧 `.env` 不含秘密，保持原样不动。
- 已在 `deployment/springboot/.env.example` 增加 `POSTGRES_USER` / `POSTGRES_PASS` / `POSTGRES_DBNAME`（管理员）和 `APP_DB_USER` / `APP_DB_PASS`（应用）占位注释。示例文件仍**不含真实密码**。
- 凭据方案：真实值只放本机未跟踪的 `deployment/springboot/.env.db`，Compose 通过 `env_file: ./.env.db`（相对 compose 文件目录）读取；库名 `running_webgis` 非秘密，直接写在 Compose 的 `POSTGRES_DBNAME`。不写进 Dockerfile、Compose 文件、README 或命令行历史。管理员账号仅用于初始化和迁移，API 使用单独应用账号。
- 生命周期约定已纳入草图：`DATADIR_RECREATE_MODE: never` 防止误重建；删容器不等于备份，`docker compose down -v` 会删除命名卷，日常停止只用不带 `-v` 的 stop/down。

**本阶段通过条件自检：** 已确认 Docker 引擎与 arm64 平台、固定镜像 tag 与架构、命名卷与内部网络、健康检查与重启策略、凭据来源；官方镜像因无 arm64 被排除并记录了替代依据。本阶段未创建数据库 Dockerfile、未写入真实密码、未生成数据库数据文件，也未修改 `deployment/springboot/compose.yaml`（留待阶段 08）。

## 本阶段预期交付

- 一张镜像版本记录卡。
- 一份 db service 配置草图。
- 一份卷/网络/端口/凭据说明。
- 无 Dockerfile、无真实密码、无数据库数据文件进入 Git。

## 通过条件与停止条件

- 通过：镜像版本、目标架构、数据路径和持久化卷都有官方依据；DB 不会意外向公网暴露。
- 停止：镜像没有 arm64、PostGIS 扩展不匹配、数据目录不确定或凭据无法安全管理。不要先启动一个“看起来能用”的镜像再补决策。
