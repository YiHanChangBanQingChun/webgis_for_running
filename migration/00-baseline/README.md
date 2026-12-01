# 阶段 00：现状盘点与迁移边界

## 目标

在改任何配置或数据之前，先回答三个问题：这次要读哪份 FIT 导出？现在页面由哪套 API 提供？现有 Compose 文件管理哪些服务？这一阶段以只读检查为主。

## 运行时机与前置条件

- 先读 [迁移路线总览](../README.md) 和 [TODO](../todos.md)。
- 在 WebGIS 仓库根目录打开 macOS 终端。
- 这一阶段不需要启动或停止容器，也不需要数据库。

## 操作步骤

### 1. 确认终端位置和工作区状态

    pwd
    git status --short

预期第一条路径以 **webgis_for_running** 结尾。第二条显示当前尚未提交的文件；先记下它们，后续只改本次要做的文件，不覆盖用户已有改动。

### 2. 确认本次源目录存在

    find data/newdata20261009 -maxdepth 2 -type d -name 'export*' -print
    find data/newdata20261009 -type f -iname '*.fit' | wc -l
    find data/newdata20261009 -type f -iname '*.fit' | head -n 10

预期能看到一个或多个已解压导出目录、FIT 文件总数和少量文件名。如果没有 FIT 文件，先找到新的导出实际解压位置；不要把 ZIP 文件直接当作 source 目录。

### 3. 查看现有导入报告

    python3 -m json.tool data/processed/import-report.json | sed -n '1,100p'

预期看到 JSON 格式的 generated_at、fit_file_count、解析状态、GPS 覆盖和 api_ready。当前仓库快照的报告日期是 2026-11-04。它只用于理解旧数据；重新导入之后要读新生成的报告。

### 4. 看清 Spring Boot Compose 和数据访问方式

    sed -n '1,180p' deployment/springboot/compose.yaml
    rg -n 'class ActivityRepository|派生数据的只读访问层|requireArray|track\(' backend_springboot/api/src/main/java

预期 Compose 顶层项目名为 running-webgis-springboot-fullstack，含 api、web，没有 db。代码搜索会显示当前 Repository 读文件。

如果本机已安装 Docker Desktop，可再运行只读的配置展开检查：

    docker compose -f deployment/springboot/compose.yaml config --quiet

成功时通常没有输出。失败时先看错误是否为缺环境变量、路径或 Docker 命令；不要据此直接改现有配置。

### 5. 建立当前 API 接口清单

至少记录页面当前依赖的下列接口：

| 功能 | API 路径 |
|---|---|
| 活动列表 | GET /api/activities |
| 活动详情与逐点轨迹 | GET /api/activities/{id}、GET /api/activities/{id}/track |
| 训练洞察 | GET /api/activities/{id}/insights |
| 日历与统计 | GET /api/calendar、GET /api/stats/monthly、GET /api/stats/range |
| 地图探索 | GET /api/map/heat-grid |
| 数据就绪与配置 | GET /api/health、GET /api/quality-report、GET /api/athlete-profile |

后续数据库改造要尽量保持这些 URL 和响应字段稳定，避免 Vue 与 API 同时大改。

## 本阶段预期交付

自己写一份不含秘密信息的简短记录，至少包含源目录候选、FIT 数量、当前 Compose 服务、API 路径和当前 Git 未提交文件。精确家庭/单位位置或轨迹不要写入记录。

## 通过条件与停止条件

- 通过：知道唯一要导入的已解压目录；知道本轮数据库属于 Spring Boot fullstack；清楚旧派生数据和当前 API 的入口。
- 停止：发现源目录不完整、FIT 数量与导出软件报告明显不符，或工作区里有自己尚未保存的编辑。先处理这些问题，不进入数据导入。
