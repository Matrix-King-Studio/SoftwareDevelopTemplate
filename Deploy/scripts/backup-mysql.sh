#!/usr/bin/env bash
# 生产/测试环境 MySQL 逻辑热备脚本（支持宿主机或 Docker Compose MySQL）
#
# 特性：
# - 使用 --single-transaction --routines --triggers 保证 InnoDB 一致性热备不锁表
# - 自动 gzip 压缩并生成 .sha256 校验文件，权限锁定 0600
# - 按 BACKUP_RETAIN_DAYS（默认 14 天）自动清理过期历史备份
#
# 典型 crontab（每日凌晨 03:30 备份）：
#   30 3 * * * BACKEND_ENV_FILE=/srv/apptemplate/prod/backend.env \
#       BACKUP_DIR=/srv/apptemplate/prod/backups \
#       MYSQL_CONTAINER=apptemplate-prod-mysql-1 \
#       /srv/apptemplate/prod/backup-mysql.sh >> /var/log/apptemplate-backup.log 2>&1

set -euo pipefail
umask 077

BACKEND_ENV_FILE="${BACKEND_ENV_FILE:-}"
BACKUP_DIR="${BACKUP_DIR:-./backups/mysql}"
BACKUP_RETAIN_DAYS="${BACKUP_RETAIN_DAYS:-14}"
MYSQL_CONTAINER="${MYSQL_CONTAINER:-}"

if [[ -n "$BACKEND_ENV_FILE" ]]; then
  if [[ ! -f "$BACKEND_ENV_FILE" ]]; then
    echo "[backup] backend.env 不存在: $BACKEND_ENV_FILE" >&2
    exit 1
  fi
  while IFS='=' read -r key value; do
    [[ -z "$key" || "$key" =~ ^[[:space:]]*# ]] && continue
    key="${key// /}"
    value="${value%\"}"
    value="${value#\"}"
    value="${value%\'}"
    value="${value#\'}"
    case "$key" in
      MYSQL_HOST|MYSQL_PORT|MYSQL_NAME|MYSQL_USER|MYSQL_PASSWORD|MYSQL_ROOT_PASSWORD)
        export "$key=$value"
        ;;
    esac
  done < "$BACKEND_ENV_FILE"
fi

MYSQL_HOST="${MYSQL_HOST:-127.0.0.1}"
MYSQL_PORT="${MYSQL_PORT:-3306}"
MYSQL_NAME="${MYSQL_NAME:?请配置 MYSQL_NAME}"
MYSQL_USER="${MYSQL_USER:?请配置 MYSQL_USER}"
MYSQL_PASSWORD="${MYSQL_PASSWORD:?请配置 MYSQL_PASSWORD}"

mkdir -p "$BACKUP_DIR"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT_FILE="${BACKUP_DIR}/${MYSQL_NAME}-${TIMESTAMP}.sql.gz"
TMP_FILE="${OUT_FILE}.tmp"

cleanup() {
  rm -f "$TMP_FILE"
}
trap cleanup EXIT

DUMP_OPTS=(
  --single-transaction
  --quick
  --routines
  --triggers
  --events
  --hex-blob
  --default-character-set=utf8mb4
  "$MYSQL_NAME"
)

echo "[backup] 开始备份数据库 ${MYSQL_NAME} -> ${OUT_FILE}"
if [[ -n "$MYSQL_CONTAINER" ]]; then
  docker exec -e MYSQL_PWD="$MYSQL_PASSWORD" "$MYSQL_CONTAINER" \
    mysqldump --protocol=TCP -h 127.0.0.1 -P 3306 -u "$MYSQL_USER" "${DUMP_OPTS[@]}" \
    | gzip -9 > "$TMP_FILE"
else
  MYSQL_PWD="$MYSQL_PASSWORD" mysqldump \
    --protocol=TCP -h "$MYSQL_HOST" -P "$MYSQL_PORT" -u "$MYSQL_USER" "${DUMP_OPTS[@]}" \
    | gzip -9 > "$TMP_FILE"
fi

mv "$TMP_FILE" "$OUT_FILE"
sha256sum "$OUT_FILE" > "${OUT_FILE}.sha256"
echo "[backup] 备份完成: $(du -h "$OUT_FILE" | awk '{print $1}')"

if [[ "$BACKUP_RETAIN_DAYS" =~ ^[0-9]+$ ]] && (( BACKUP_RETAIN_DAYS > 0 )); then
  find "$BACKUP_DIR" -maxdepth 1 -type f \( -name "${MYSQL_NAME}-*.sql.gz" -o -name "${MYSQL_NAME}-*.sql.gz.sha256" \) \
    -mtime "+${BACKUP_RETAIN_DAYS}" -delete
  echo "[backup] 已清理超过 ${BACKUP_RETAIN_DAYS} 天的历史备份"
fi
