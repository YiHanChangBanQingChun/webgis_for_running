#!/usr/bin/env bash
# 阶段 07：以 database 模式启动 Spring Boot API。
# 用法：./run_database_mode.sh [端口，默认 18002]
# 凭据从仓库根的 deployment/springboot/.env.db 读取，不接受命令行密码参数。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
ENV_FILE="${PROJECT_DIR}/deployment/springboot/.env.db"
JAR="${SCRIPT_DIR}/target/running-webgis-api-0.0.1-SNAPSHOT.jar"
PORT="${1:-18002}"

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "缺少凭据文件：${ENV_FILE}" >&2
  echo "请先按阶段 03 生成 deployment/springboot/.env.db。" >&2
  exit 1
fi
if [[ ! -f "${JAR}" ]]; then
  echo "缺少可执行 jar：${JAR}" >&2
  echo "请先运行：./mvnw -B -ntp -Dmaven.repo.local=../../.maven-cache package" >&2
  exit 1
fi

# 读取凭据（只在本脚本进程内导出，不回显密码）
set -a
# shellcheck disable=SC1090
. "${ENV_FILE}"
set +a

for key in POSTGRES_USER POSTGRES_PASS POSTGRES_DBNAME; do
  if [[ -z "${!key:-}" ]]; then
    echo "凭据文件缺少或留空 ${key}，请检查 ${ENV_FILE}" >&2
    exit 1
  fi
done

JDBC_URL="jdbc:postgresql://127.0.0.1:15432/${POSTGRES_DBNAME}?connectTimeout=2000&socketTimeout=2000"

echo "以 database 模式启动 API"
echo "  端口: ${PORT}"
echo "  数据库: ${POSTGRES_DBNAME}（用户 ${POSTGRES_USER}，密码长度 ${#POSTGRES_PASS}）"
echo "  本机调试端口映射需已启用：127.0.0.1:15432 -> 5432"

cd "${SCRIPT_DIR}"
export RUNNING_WEBGIS_DATA_SOURCE=database
export SPRING_DATASOURCE_URL="${JDBC_URL}"
export SPRING_DATASOURCE_USERNAME="${POSTGRES_USER}"
export SPRING_DATASOURCE_PASSWORD="${POSTGRES_PASS}"
export SERVER_PORT="${PORT}"

exec java -jar "${JAR}"
