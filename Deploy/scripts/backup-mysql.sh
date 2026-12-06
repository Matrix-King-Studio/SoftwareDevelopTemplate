#!/usr/bin/env bash
# 生产/测试环境 MySQL 逻辑热备脚本（支持宿主机或 Docker Compose MySQL）
#
# 安全与可靠性特性：
# - 使用 --single-transaction --no-tablespaces --routines --triggers 保证 MySQL 8.4 普通账号热备不报错、不锁表
# - Docker 模式下通过 0600 临时 --env-file 传入 MYSQL_PWD，严禁把密码写入宿主机 ps 可见的命令行参数
# - 严格按 Compose raw 格式解析 backend.env（不剥离密码首尾引号，兼容 CRLF 与末尾无换行）
# - 内置 flock 防并发重入、gzip -t 完整性验证、-- Dump completed 尾部核验与 .sha256 摘要
# - 按 BACKUP_RETAIN_DAYS（默认 14 天）自动清理过期历史备份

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

mkdir -p "$BACKUP_DIR"
LOCK_FILE="${BACKUP_DIR}/.${MYSQL_NAME}.backup.lock"
if command -v flock >/dev/null 2>&1; then
  exec 9>"$LOCK_FILE"
  if ! flock -n 9; then
    echo "[backup] 已有备份任务正在运行，跳过本次触发" >&2
    exit 1
  fi
fi

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT_FILE="${BACKUP_DIR}/${MYSQL_NAME}-${TIMESTAMP}.sql.gz"
TMP_FILE="${OUT_FILE}.tmp"
DOCKER_ENV_FILE=""

cleanup() {
  rm -f "$TMP_FILE"
  if [[ -n "$DOCKER_ENV_FILE" ]]; then
    rm -f "$DOCKER_ENV_FILE"
  fi
}
trap cleanup EXIT

DUMP_OPTS=(
  --single-transaction
  --no-tablespaces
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
  DOCKER_ENV_FILE="$(mktemp "${BACKUP_DIR}/.mysql-pwd.XXXXXX")"
  chmod 600 "$DOCKER_ENV_FILE"
  printf 'MYSQL_PWD=%s\n' "$MYSQL_PASSWORD" > "$DOCKER_ENV_FILE"
  docker exec --env-file "$DOCKER_ENV_FILE" "$MYSQL_CONTAINER" \
    mysqldump --protocol=TCP -h 127.0.0.1 -P 3306 -u "$MYSQL_USER" "${DUMP_OPTS[@]}" \
    | gzip -9 > "$TMP_FILE"
else
  MYSQL_PWD="$MYSQL_PASSWORD" mysqldump \
    --protocol=TCP -h "$MYSQL_HOST" -P "$MYSQL_PORT" -u "$MYSQL_USER" "${DUMP_OPTS[@]}" \
    | gzip -9 > "$TMP_FILE"
fi

# 校验 gzip 压缩流完整性与 mysqldump 结束标记（先截尾入变量避免 pipefail + grep -q 触发 SIGPIPE 误失败）
gzip -t "$TMP_FILE"
tail_output="$(gzip -dc "$TMP_FILE" | tail -n 5 || true)"
if [[ "$tail_output" != *"Dump completed"* ]]; then
  echo "[backup] 备份文件缺少 mysqldump 结束标记，已中止并丢弃临时文件" >&2
  exit 1
fi

mv "$TMP_FILE" "$OUT_FILE"
sha256sum "$OUT_FILE" > "${OUT_FILE}.sha256"
echo "[backup] 备份完成: $(du -h "$OUT_FILE" | awk '{print $1}')"

if [[ "$BACKUP_RETAIN_DAYS" =~ ^[0-9]+$ ]] && (( BACKUP_RETAIN_DAYS > 0 )); then
  find "$BACKUP_DIR" -maxdepth 1 -type f \( -name "${MYSQL_NAME}-*.sql.gz" -o -name "${MYSQL_NAME}-*.sql.gz.sha256" \) \
    -mtime "+${BACKUP_RETAIN_DAYS}" -delete
  echo "[backup] 已清理超过 ${BACKUP_RETAIN_DAYS} 天的历史备份"
fi
