# 阶段 08：把 db 加入 Spring Boot Fullstack Compose

## 目标

在 Docker Desktop 中得到同一个 Compose 项目管理的 web、api、db 三个服务。Vue 仍经 Nginx 访问 API；API 用内部网络连接 PostGIS。

## 运行时机与前置条件

- 阶段 03-07 全部通过。
- API 本机连接测试库时已能正常读取数据。
- 新 API 镜像可以独立构建；旧的 JSON 版 API 镜像仍保留。

## 必须保持的项目边界

- 目标文件是 **deployment/springboot/compose.yaml**，顶层项目名目前为 **running-webgis-springboot-fullstack**。
- 不要把数据库塞进 FastAPI 的 **deployment/web/compose.yaml**。
- Compose project 自带网络中，API 使用服务名 **db:5432**。API 容器里用 localhost 会连回 API 容器自身。
- 只让 Web 对 Mac 发布当前站点端口 18083；数据库默认不发布宿主机端口。

## 操作步骤

### 1. 修改 Compose 服务定义

由你将已有 Compose 配置扩成 web、api、db：

- db 使用阶段 03 固定的 PostGIS 镜像、命名卷、健康检查和 secret/env 配置。
- api 环境变量指向 db service 和数据库；把健康依赖指向 db，但也在 Java 端设置连接重试。
- web 仍依赖 API health，并继续通过 Nginx 代理 API。
- 确认当前 api 服务是否需要 build 配置，或者你是否先单独构建并标记新镜像。当前部署 Compose 只有 image 字段，不能假设 --build 会自动找到源码。
- 迁移稳定前可保留原 JSON 挂载，确认新 API 不再依赖它之后再移除。

### 2. 展开 Compose 配置

    docker compose -f deployment/springboot/compose.yaml config --quiet
    docker compose -f deployment/springboot/compose.yaml config

预期展开结果中项目名仍是 running-webgis-springboot-fullstack；服务为 web、api、db；端口、卷、变量替换符合预期。检查输出时不要把真实密码复制到公开日志。

### 3. 按顺序启动并观察

确认命令与镜像 build 定义匹配后，再启动整套服务。不要先执行 down -v。

    docker compose -f deployment/springboot/compose.yaml up -d
    docker compose -f deployment/springboot/compose.yaml ps
    docker compose -f deployment/springboot/compose.yaml logs --tail 100 db api web

预期三项服务均在目标 Compose project 下；db healthy、api healthy、web healthy。启动顺序不能代替 API 的数据库重试。

### 4. 浏览器和 API 联调

    curl -i http://127.0.0.1:18083/api/health
    curl -i 'http://127.0.0.1:18083/api/activities?limit=1'

预期 health 是 HTTP 200 且报告真实 DB 数据就绪；活动接口返回一条活动摘要。再打开 http://127.0.0.1:18083，检查地图、活动详情、心率/高程曲线、日历、统计和地图探索。

### 5. 检查数据库没有误公开

在 Compose 展开配置和 Docker Desktop 中确认没有 0.0.0.0:5432 或公网发布。若本机 QGIS 调试需要连接，只在本机临时绑定回环地址，并在结束后撤销。

## 预期 Docker Desktop 结构

项目分组 **running-webgis-springboot-fullstack** 内有：

| 服务 | 职责 | 宿主机入口 |
|---|---|---|
| web | Nginx 静态前端与 API 代理 | 127.0.0.1:18083 |
| api | Spring Boot REST API | 不直接发布，供 web/db 内部访问 |
| db | PostgreSQL + PostGIS 和持久化卷 | 默认无宿主机端口 |

项目分组只是 Compose 服务集合，不是 Kubernetes 或多机高可用集群。

## 本阶段预期交付

- Compose 配置能解析，三项服务在同一项目运行。
- Web 页面的接口访问真实数据库结果。
- Compose 日志和 health 状态正常，数据库端口未对外发布。
- 重启 web/api 不影响 DB 卷，重建 db 容器后数据仍存在。

## 通过条件与停止条件

- 通过：页面到 API 到 PostGIS 的链路完整；数据持久化有效；旧 FastAPI 栈保持原样。
- 停止：Compose 产生第二个意外项目、API 连接错误主机、数据库端口暴露、数据卷为空或页面请求超时。先定位网络/配置/健康检查。
