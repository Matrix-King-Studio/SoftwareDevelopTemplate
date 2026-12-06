#!/usr/bin/env bash
# MySQL 备份恢复与演练脚本（配套 Deploy/scripts/backup-mysql.sh 使用）
#
# 安全与可靠性特性：
# - 必须显式传入 --yes 才会执行覆盖恢复，防止误操作覆盖生产库
# - 恢复前自动校验 .sha256 摘要（若同目录存在）与 gzip -t 压缩流完整性
# - Docker 模式下通过 0600 临时 --env-file 传入 MYSQL_PWD，严禁把密码暴露在命令行参数中
# - 恢复后输出目标库表数量便于快速核对
#
# 用法示例：
#   BACKEND_ENV_FILE=/srv/apptemplate/prod/backend.env \
#   MYSQL_CONTAINER=apptemplate-prod-mysql-1 \
#   bash Deploy/scripts/restore-mysql.sh /srv/apptemplate/prod/backups/apptemplate_prod-20261206T033000Z.sql.gz --yes

set -euo pipefail
umask 077

if [[ $# -lt 1 ]]; then
  echo "用法: $0 <backup.sql.gz> --yes" >&2
  exit 2
fi

BACKUP_FILE="$1"
shift
CONFIRMED="false"
for arg in "$@"; do
  case "$arg" in
    --yes) CONFIRMED="true" ;;
    *)
      echo "[restore] 未知参数: $arg" >&2
      exit 2
      ;;
  esac
done

if [[ "$CONFIRMED" != "true" ]]; then
  echo "[restore] 恢复操作会覆盖目标数据库数据，请确认备份文件后附加 --yes 参数执行。" >&2
  exit 2
fi

if [[ ! -f "$BACKUP_FILE" ]]; then
  echo "[restore] 备份文件不存在: $BACKUP_FILE" >&2
  exit 1
fi

BACKEND_ENV_FILE="${BACKEND_ENV_FILE:-}"
MYSQL_CONTAINER="${MYSQL_CONTAINER:-}"

if [[ -n "$BACKEND_ENV_FILE" ]]; then
  if [[ ! -f "$BACKEND_ENV_FILE" ]]; then
    echo "[restore] backend.env 不存在: $BACKEND_ENV_FILE" >&2
    exit 1
  fi
  while IFS='=' read -r raw_key raw_value || [[ -n "${raw_key:-}" ]]; do
    raw_key="${raw_key%$'\r'}"
    raw_value="${raw_value%$'\r'}"
    [[ -z "$raw_key" || "$raw_key" =~ ^[[:space:]]*# ]] && continue
    key="${raw_key//[[:space:]]/}"
    case "$key" in
      MYSQL_HOST|MYSQL_PORT|MYSQL_NAME|MYSQL_USER|MYSQL_PASSWORD)
        export "$key=$raw_value"
        ;;
    esac
  done < "$BACKEND_ENV_FILE"
fi

MYSQL_HOST="${MYSQL_HOST:-127.0.0.1}"
MYSQL_PORT="${MYSQL_PORT:-3306}"
MYSQL_NAME="${MYSQL_NAME:?请配置 MYSQL_NAME}"
MYSQL_USER="${MYSQL_USER:?请配置 MYSQL_USER}"
MYSQL_PASSWORD="${MYSQL_PASSWORD:?请配置 MYSQL_PASSWORD}"

# 1. 摘要校验（若同路径存在 .sha256 文件；兼容原始绝对路径与当前路径）
SHA_FILE="${BACKUP_FILE}.sha256"
if [[ -f "$SHA_FILE" ]]; then
  expected_sha="$(awk '{print $1}' "$SHA_FILE")"
  actual_sha="$(sha256sum "$BACKUP_FILE" | awk '{print $1}')"
  if [[ "$expected_sha" != "$actual_sha" ]]; then
    echo "[restore] SHA-256 校验失败，备份文件可能已损坏或被篡改！" >&2
    exit 1
  fi
  echo "[restore] SHA-256 校验通过: $actual_sha"
fi

# 2. 压缩包完整性校验
gzip -t "$BACKUP_FILE"
echo "[restore] gzip 完整性校验通过: $BACKUP_FILE"

DOCKER_ENV_FILE=""
cleanup() {
  if [[ -n "$DOCKER_ENV_FILE" ]]; then
    rm -f "$DOCKER_ENV_FILE"
  fi
}
trap cleanup EXIT

echo "[restore] 开始恢复数据库 ${MYSQL_NAME} <- ${BACKUP_FILE}"
if [[ -n "$MYSQL_CONTAINER" ]]; then
  DOCKER_ENV_FILE="$(mktemp "/tmp/.mysql-restore-pwd.XXXXXX")"
  chmod 600 "$DOCKER_ENV_FILE"
  printf 'MYSQL_PWD=%s\n' "$MYSQL_PASSWORD" > "$DOCKER_ENV_FILE"
  gzip -dc "$BACKUP_FILE" | docker exec -i --env-file "$DOCKER_ENV_FILE" "$MYSQL_CONTAINER" \
    mysql --protocol=TCP -h 127.0.0.1 -P 3306 -u "$MYSQL_USER" "$MYSQL_NAME"
  table_count="$(docker exec --env-file "$DOCKER_ENV_FILE" "$MYSQL_CONTAINER" \
    mysql --protocol=TCP -h 127.0.0.1 -P 3306 -u "$MYSQL_USER" -N -B \
    -e "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='${MYSQL_NAME}';")"
else
  gzip -dc "$BACKUP_FILE" | MYSQL_PWD="$MYSQL_PASSWORD" \
    mysql --protocol=TCP -h "$MYSQL_HOST" -P "$MYSQL_PORT" -u "$MYSQL_USER" "$MYSQL_NAME"
  table_count="$(MYSQL_PWD="$MYSQL_PASSWORD" \
    mysql --protocol=TCP -h "$MYSQL_HOST" -P "$MYSQL_PORT" -u "$MYSQL_USER" -N -B \
    -e "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='${MYSQL_NAME}';")"
fi

echo "[restore] 恢复完成，目标库 ${MYSQL_NAME} 当前数据表数量: ${table_count}"
