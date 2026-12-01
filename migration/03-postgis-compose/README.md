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

### 2. 查官方镜像资料与候选 tag

在 PostGIS 镜像维护方的官方页面/镜像仓库里核对候选标签、PostgreSQL 与 PostGIS 版本、Linux 变体、数据目录和支持平台。不要只根据博客中的旧命令选标签。

可用 Docker 的镜像工具查看候选标签公开的平台列表：

    docker buildx imagetools inspect postgis/postgis:替换为官方文档中确认的候选标签

预期输出包含 manifest 信息和可用平台。确认目标有 linux/arm64 后才继续。若命令不存在，先按本机 Docker Desktop 版本查 buildx 是否可用，不要临时换来源不明的镜像。

### 3. 填写镜像决策记录

    PostgreSQL 主版本：
    PostGIS 版本：
    Linux 变体：
    固定 image tag：
    linux/arm64 是否存在：
    数据卷目标路径（依据镜像文档）：
    版本升级来源与计划：

在最终版本选择前，先核对 Java JDBC 驱动支持和数据库版本支持周期；不要因为教程代码能连接就忽略生命周期。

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

### 5. 规划凭据和忽略规则

- 密码放本机未跟踪的环境文件或 Docker secrets；配置一个不含秘密的示例文件。
- 检查 .gitignore 是否忽略真实 .env 和数据库备份；不要把密码放 Dockerfile、Compose 示例或 shell 历史。
- 运行 API 的数据库账号使用最小权限，不使用超级用户。

## 本阶段预期交付

- 一张镜像版本记录卡。
- 一份 db service 配置草图。
- 一份卷/网络/端口/凭据说明。
- 无 Dockerfile、无真实密码、无数据库数据文件进入 Git。

## 通过条件与停止条件

- 通过：镜像版本、目标架构、数据路径和持久化卷都有官方依据；DB 不会意外向公网暴露。
- 停止：镜像没有 arm64、PostGIS 扩展不匹配、数据目录不确定或凭据无法安全管理。不要先启动一个“看起来能用”的镜像再补决策。
