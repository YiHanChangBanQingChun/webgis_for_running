# WebGIS 数据库迁移学习路线

这组文档把 FIT → PostgreSQL/PostGIS → Spring Boot → Vue 的迁移拆成可学习、可验收的小阶段。请从阶段 00 开始，先完成一个阶段并保存记录，再进入下一个阶段。

**本轮只编写学习说明，没有创建 Dockerfile、Compose 数据库服务、SQL 迁移、FIT 导入程序或 Java 数据访问代码。** 文档中的示例命令用于检查或说明未来操作；标注“实现后”的命令当前不能运行。所有真正的代码和配置由你按步骤亲自编写。

## 开始前先看这里

- [总 TODO 清单](todos.md)：阶段目标与待办的总表。
- [阶段 00：现状盘点](00-baseline/README.md)：确认当前仓库、数据和 Compose 配置。
- [阶段 01：FIT 数据审计](01-data-audit/README.md)：确认输入导出、解析质量、去重口径和单位。
- [阶段 02：表结构设计](02-schema-design/README.md)：决定活动、逐点数据和来源如何关联。
- [阶段 03：PostGIS 镜像与 Compose 设计](03-postgis-compose/README.md)：选版本并规划 db 服务、卷、网络和密码。
- [阶段 04：建库、迁移与备份](04-database-bootstrap/README.md)：启动空数据库、建表、验证 PostGIS 和练习恢复。
- [阶段 05：FIT 导入器](05-fit-import/README.md)：编写可重复执行的批量导入流程。
- [阶段 06：数据与空间质量验证](06-data-validation/README.md)：确认数据库内容与源 FIT、旧页面结果相符。
- [阶段 07：Spring Boot 数据访问](07-springboot-db/README.md)：从文件 Repository 逐步改成数据库查询。
- [阶段 08：Fullstack 联调](08-fullstack-deploy/README.md)：把 db 加入现有 Spring Boot Compose 项目。
- [阶段 09：切换与运维](09-cutover-operations/README.md)：演练备份、恢复、回滚并整理日常操作。

## 全流程关系

    现状盘点
       ↓
    审计 FIT 与训练数据口径
       ↓
    设计表结构与空间字段
       ↓
    选择 PostGIS 镜像并规划 Compose
       ↓
    建立空库、迁移和备份恢复
       ↓
    Python 离线导入 FIT 解析结果
       ↓
    核对数据质量和空间查询
       ↓
    Spring Boot Repository 改查数据库
       ↓
    同一 Compose 项目启动 web + api + db
       ↓
    备份、切换、回滚和运维记录

每一段都有一个“通过条件”。若阶段结果不符合预期，应停在当前阶段，查清原因后再继续；不要用后续阶段的修改掩盖数据问题。

## 已核实的项目起点

- **deployment/springboot/compose.yaml** 的 Compose 项目名为 **running-webgis-springboot-fullstack**，配置了 **web** 与 **api** 两个服务；本路线是在这套配置上增加 **db**，不改动 FastAPI 联合站点。
- **backend_springboot/api** 当前是 Java 21 的 Spring Boot API。**ActivityRepository** 从派生 JSON/GeoJSON 文件读取，不是数据库 Repository。
- 当前 **data/processed/import-report.json** 中的报告生成时间是 2026-11-04，记录 630 个 FIT 活动、620 个有 GPS、约 170 万条 FIT record 消息。它只是旧快照，不能代替阶段 01 对本次源目录重新审计。
- 配置文件描述的是预期服务结构；本轮没有检查 Docker Desktop 里此刻是否有容器正在运行。

## 初学者常见名词

| 名词 | 在这个项目中的意思 |
|---|---|
| 镜像 image | 容器运行所需的模板；PostGIS 镜像已经含 PostgreSQL 和 PostGIS。 |
| 容器 container | 镜像启动后的进程实例；数据库容器可以重建，数据卷要单独保留。 |
| Compose service | Compose 配置里的服务，例如 web、api、db。 |
| Compose project | Docker Desktop 中的一组服务；项目名不是容器名，也不是 Kubernetes 集群。 |
| named volume | Docker 管理的持久化目录；数据库数据应该放这里，不放进镜像。 |
| schema migration | 有版本号的数据库结构变更记录；以后加列时按版本升级，而不是手工忘记改某个数据库。 |
| staging | 导入暂存区；先收数据、检查数据，再把通过检查的批次正式写入。 |
| 幂等 | 相同来源重复执行导入，结果不多出第二份活动或轨迹点。 |

## 执行和记录约定

1. 在每个阶段文档的“运行时机”确认当前阶段的前置条件。
2. 复制命令前先读说明，确认路径和数据源是本次目标；尖括号或双下划线形式的占位符要先替换。
3. 把阶段结论记录在自己的学习笔记中：命令、摘要、异常和解决过程即可。不要把密码、完整 GPS、原始 FIT、个人日志贴进 Git 或公开截图。
4. 数据导入、结构迁移、恢复操作只能先在测试库/可回退副本上练习。不可把 **docker compose down -v** 当成普通停止命令，它会删除命名卷。
5. 确认对应阶段的“预期结果”和“通过条件”后，再勾选 **todos.md** 中相应项目。
