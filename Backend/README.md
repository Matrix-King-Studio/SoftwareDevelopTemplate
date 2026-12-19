# AppTemplate 后端

后端使用 Django 5.2、Django REST Framework、MySQL、Redis 和 Gunicorn。提供账号认证、JWT Bearer 令牌、统一响应和请求日志。后端统一通过 Docker 发布，GitHub Actions 与本地命令复用根目录 `Deploy/` 的部署控制器。

## 目录结构

```text
Backend/
├── Backend/
│   ├── apps/account/          账号模型、认证、路由与测试
│   │   └── tests/             注册、登录、当前用户与令牌测试
│   ├── framework/             后端应用共用的基础设施
│   │   ├── access/            身份认证、权限与密码校验
│   │   ├── api/               统一响应、异常处理与分页
│   │   ├── concurrency/       幂等控制与分布式锁
│   │   ├── logging/           请求 ID、日志记录与脱敏
│   │   ├── models.py          审计与软删除模型基类
│   │   ├── observability/     健康检查、指标与错误告警
│   │   │   ├── alerting.py    错误告警
│   │   │   ├── health.py      存活检查和数据库、Redis 就绪检查
│   │   │   └── metrics.py     Prometheus 指标
│   │   └── storage/           文件上传安全校验
│   ├── settings/              dev/test/prod/unittest 配置
│   └── urls.py
├── .env.{dev,test,prod}.example
├── Dockerfile                 从仓库根目录构建
├── gunicorn_config.py
├── manage.py                  Django 管理命令入口
├── Makefile
├── pyproject.toml
├── scripts/                   后端开发脚本
│   └── checks.py              代码检查、类型检查、测试与覆盖率
├── tests/                     后端公共测试
│   ├── helpers.py             通用测试断言
│   ├── runner.py              Django 测试发现范围
│   └── test_*.py              统一响应、请求日志、安全与就绪检查等测试
├── uv.lock
└── requirements.txt

Deploy/
├── compose.yml                backend 与一次性 backend-init
├── dev/compose.yml            本地开发用 MySQL 和 Redis
└── scripts/
    ├── backend-entrypoint.sh  只启动 Gunicorn
    ├── backend-init.sh        检查迁移、执行迁移或收集静态文件
    └── healthcheck.py         容器就绪探测
```

## 本地开发

如需本地 MySQL 和 Redis，先在 `Backend/` 运行 `make dev-deps-up`。该命令使用 [Deploy/dev/compose.yml](../Deploy/dev/compose.yml)。开发结束后运行 `make dev-deps-down`，数据卷会保留。

使用 uv 管理 Python 3.10、依赖和虚拟环境：

```bash
cd Backend
uv sync
cp .env.dev.example .env.dev
uv run python manage.py migrate
uv run python manage.py runserver
```

默认配置是 `Backend.settings.dev`，连接 `.env.dev` 指定的 MySQL、Redis。新增依赖必须同步提交 `pyproject.toml`、`uv.lock` 和导出的 `requirements.txt`：

```bash
uv add <包名>==<版本>
make requirements
```

## 统一部署

完整配置、前端部署方式和 Nginx 管理见 [Deploy/README.md](../Deploy/README.md)。从仓库根目录运行：

```bash
# 首次使用：交互式配置测试和生产环境（含 backend.env）
bash Deploy/scripts/deploy.sh init

# 只读查看测试环境部署方案
bash Deploy/scripts/deploy.sh plan test --component backend

# 更新整个环境或只更新后端
bash Deploy/scripts/deploy.sh update test --component all
bash Deploy/scripts/deploy.sh update prod --component backend

# 回滚后端应用版本
bash Deploy/scripts/deploy.sh rollback prod --component backend
bash Deploy/scripts/deploy.sh rollback prod --component backend --version RELEASE_ID
```

`Backend/Makefile` 的 `deploy-test`、`deploy-prod`、`rollback-test`、`rollback-prod` 调用上述统一入口，只发布后端。应用更新不执行 `compose down`，不移除 MySQL、Redis 数据卷。

镜像从仓库根目录构建：

```bash
docker build -f Backend/Dockerfile -t YOUR_REGISTRY/apptemplate-backend:VERSION .
```

镜像只复制应用代码、锁定的运行依赖和共享启动脚本。真实 `.env`、虚拟环境、日志和上传文件不进入镜像。

## 服务器私密配置

每个环境的服务器配置保存在 `DEPLOY_ROOT/backend.env`，由 Compose 使用 `format: raw` 读取，需要 Docker Compose 2.30 或更新版本。不要为值加外层引号；值中的 `$` 和 `#` 原样保留，不需要 shell 转义。文件权限设为 `0600`，不提交 Git、不写入发布记录。

`deploy.sh init` 以对应的 `.env.test.example` 或 `.env.prod.example` 为模板生成 `Deploy/config/<环境>.backend.env`，按域名填写主机与跨域白名单；用 `deploy.sh sync-env <环境>` 上传到服务器，或保存到 GitHub Secrets 由 Actions 在发布后端前同步。新增后端配置项时更新这两个模板，向导会保留其中的默认值和注释。系统环境与 Compose 明确设置的变量优先；本地运行仍支持 `.env.<环境>`。发布控制器写入 `APP_VERSION` 与 `GUNICORN_ENV_NAME`，容器启动使用统一脚本。

关键配置：

| 配置 | 用途 |
| --- | --- |
| `SECRET_KEY`、`JWT_SECRET_KEY` | Django/JWT 签名密钥；test/prod 缺少或仍是仓库开发密钥时拒绝启动，未配 `JWT_SECRET_KEY` 时 JWT 用 `SECRET_KEY` 签名 |
| `ALLOWED_HOSTS` | 域名/IP 白名单，必须包含 `HEALTHCHECK_HOST` |
| `HEALTHCHECK_HOST` | 容器就绪探测 Host，默认 `127.0.0.1` |
| `CSRF_TRUSTED_ORIGINS`、`CORS_ALLOWED_ORIGINS` | 实际前端/API 来源 |
| `CORS_ORIGIN_ALLOW_ALL` | 生产环境使用 `false` |
| `MYSQL_HOST/PORT/NAME/USER/PASSWORD` | 外部或 Docker MySQL 连接 |
| `MYSQL_ROOT_PASSWORD` | Docker MySQL 首次初始化需要，外部服务不使用 |
| `MYSQL_CONNECT_TIMEOUT` | MySQL 建立连接超时，默认 5 秒 |
| `MYSQL_CONN_MAX_AGE` | test/prod 数据库连接复用秒数，默认 60；复用前检测连接是否可用 |
| `REDIS_HOST/PORT/DB/PASSWORD` | Redis 连接与认证 |
| `REDIS_KEY_PREFIX` | 按项目和环境隔离缓存 key |
| `REDIS_SOCKET_CONNECT_TIMEOUT`、`REDIS_SOCKET_TIMEOUT` | Redis 连接/读写超时，默认 5 秒 |
| `GUNICORN_WORKERS/THREADS/TIMEOUT/LOG_LEVEL` | Gunicorn 并发和超时 |

连接外部服务时，`MYSQL_HOST`/`REDIS_HOST` 必须是容器可达的地址：容器中的 `127.0.0.1` 是容器自身，同一台服务器上的服务填 `host.docker.internal`。MySQL、Redis 随后端用 Docker 部署时的行为见 [Deploy/README.md](../Deploy/README.md) 的“MySQL 与 Redis”。

## 初始化、就绪与回滚

`backend-entrypoint.sh` 只启动 Gunicorn。检查迁移、执行迁移及 `collectstatic` 由控制器通过一次性 `backend-init` 服务执行，每次容器重启不会重复迁移。

`backend-init.sh` 支持：

```text
check-migrations  -> python manage.py migrate --check --noinput
migrate           -> python manage.py migrate --noinput
collectstatic     -> python manage.py collectstatic --noinput
```

`GUNICORN_ENV_NAME=test|prod` 通过 `DJANGO_SETTINGS_MODULE` 为初始化命令和 Gunicorn 选择 settings。Gunicorn 统一加载 `Backend.wsgi:application`。数据库迁移必须提交到仓库；服务器不会自动生成 migrations。含新迁移的发布需要确认旧应用与新结构兼容，或先单独完成迁移；应用回滚不执行逆向迁移。

`GET /health/` 公开提供最少就绪信息，真正探测 MySQL 连接和 Redis `PING`，两者正常才返回 HTTP 200：

```json
{"status":"ok","version":"COMMIT_SHA","checks":{"database":"ok","redis":"ok"}}
```

依赖异常返回 HTTP 503，错误详情与凭据不返回给客户端；响应禁止缓存。代理后的路径是 `/api/health/`。容器健康检查与部署控制器同时核验版本，避免把旧实例误判为新发布成功。

持续数据放在 `DEPLOY_ROOT/shared/logs`、`shared/media` 和 `shared/static`。Docker 前端将后两者挂为只读并由 Nginx 提供 `/media/`、`/static/`。宝塔/API 域名对应的 Nginx 需按模板配置这些目录；COS 只托管前端，后端静态文件和上传文件仍由后端服务器提供。

回滚恢复指定版本的镜像和公开配置，保留数据库、Redis 及上传文件。数据库备份和数据恢复由运维流程独立处理。

## Django 管理后台

Django 后台使用内置 `auth.User` 和 Session 登录，数据库迁移负责初始化 `auth_user` 表。在 `Backend/` 执行以下命令后，打开 [本地管理后台](http://127.0.0.1:8000/admin/) 登录。

```bash
uv run python manage.py migrate
uv run python manage.py createsuperuser
uv run python manage.py runserver
```

部署后通过站点的 `/admin/` 访问。使用独立 API 域名时，在 API 域名下访问 `/admin/`。在服务器创建后台账号时，用 `--settings=Backend.settings.test` 或 `--settings=Backend.settings.prod` 指定目标环境。

已有数据库升级前先备份并停旧后端，然后执行完整的 `migrate`。迁移会补齐缺失的内置用户表。引用业务账号的旧后台操作记录保存在 `django_admin_log_legacy`，新后台操作使用内置账号记录。

## 认证接口

| 接口 | 方法 | 说明 |
| --- | --- | --- |
| `/auth/registration/` | POST | 注册 |
| `/auth/login/` | POST | 登录 |
| `/auth/user/` | GET | 当前用户，需要 access token |
| `/auth/logout/` | POST | 登出并使此前签发的令牌失效 |
| `/auth/token/refresh/` | POST | 刷新 access token |

同域代理时，前端请求 `/api/auth/login/`，Nginx 去掉 `/api` 前缀，后端收到 `/auth/login/`。账号接口使用下文的统一响应结构。就绪端点使用上文的独立结构。

`account.User` 继承 `Backend.framework.models.BaseModel`，包含 `username`、`email`、`role`、`password`（哈希）与 `token_version`，并已在 Django Admin（`account/admins/user.py`）注册治理面板（支持软删停用并强踢、恢复、解除防爆破锁定与安全改密）。接口使用 Bearer JWT，用户信息为 `{id, username, email, roles}`。业务模型关联 API 用户时引用 `account.User`。软删除的账户无法登录或使用令牌。

> **高敏业务安全升级建议**：当前模板默认返回 JSON 形式双令牌以统一适配 Web/App/小程序并关闭跨域 Cookie（`CORS_ALLOW_CREDENTIALS=false`）。若为金融或高敏 Web 应用，可将 `refresh_token` 改为后端签发 `HttpOnly + Secure + SameSite=Strict` Cookie（绑定 `Path=/auth/token/refresh/`），前端仅内存持有短效 `access_token`。

已有实例升级会保留用户 ID、用户名和密码哈希。旧的停用账号迁为软删除，从使用 `token_version` 的版本升级时需要重新登录换发 JWT。迁移会删除旧的扩展字段，已有实例应先备份数据库并停止旧后端，再迁移和启动新后端。

注册提交用户名和两次密码。密码至少 8 位，须通过 Django 的常见密码、纯数字和用户名相似度校验。登录、注册和刷新令牌按客户端 IP 限流，默认分别为每分钟 10、5、20 次，超出返回 429，速率在 `REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]` 中调整。令牌与账号的 `updated_time` 关联，登出时更新该时间以撤销旧令牌。

普通 Django 表单受 CSRF 中间件保护，跨站提交的受信来源可配置在 `CSRF_TRUSTED_ORIGINS`。生产环境识别 Nginx 传来的 `X-Forwarded-Proto`，CSRF Cookie 只走 HTTPS。DRF 接口只返回 JSON。

## 统一响应与日志

DRF 接口返回 `{code, message, data, requestId}`，`code` 与 HTTP 状态码一致。错误响应附加 `error` 对象，`data` 缺省为空对象。

```json
{
  "code": 400,
  "message": "username: 该用户名已被注册",
  "data": {},
  "requestId": "9f0c3e5b6a7d4e2f8a1b2c3d4e5f6a7b",
  "error": {
    "code": "AUTH_USERNAME_TAKEN",
    "detail": "username: 该用户名已被注册",
    "fieldErrors": {"username": ["该用户名已被注册"]}
  }
}
```

- `message` 可直接展示给用户。校验失败时取第一条提示，`error.detail` 包含完整描述。
- `error.fieldErrors` 只在有字段级错误时返回。表单按字段取消息数组，嵌套字段路径形如 `items[1].name`。
- 视图通过 `self.error(message, status_code, data=None, detail=None, error_code=ErrorCode.…)` 返回业务错误。若传入附加业务数据，仍放在 `data`。
- 通用视图、ViewSet 或直接返回 `Response(data)` 时，渲染器自动补成统一结构，`message` 为 `success`；列表分页结构为 `{count, page, page_size, results}`。204 响应保持无响应体。
- 按主键取对象用 `self.get_object_or_404(Model, pk, label="用户")`，不存在时返回 404，`message` 为 `用户不存在`。
- 未处理异常返回 500，数据库或 Redis 不可用返回 503。开启 `DEBUG` 时 `error.detail` 包含异常描述，关闭时返回公开提示。
- `DEBUG=False` 时，未匹配的路由和 Django 层错误同样返回该 JSON 结构。

### 业务错误码

在 [`ErrorCode`](Backend/framework/api/error_codes.py) 中登记稳定的错误码和说明。OpenAPI 根据该枚举生成 `ApiErrorCode`。新增业务场景时先登记，再在视图中传 `error_code=ErrorCode.…`，或在 DRF 校验异常中传 `code=ErrorCode.….value`。多个字段错误共享同一个业务原因时返回该错误码，原因不同时使用 `VALIDATION_ERROR` 并保留全部字段提示。

| HTTP | 业务场景和错误码 |
| --- | --- |
| 400 | 请求无效 `BAD_REQUEST`，请求体无法解析 `REQUEST_PARSE_ERROR`，一般字段校验失败 `VALIDATION_ERROR` |
| 400 | 用户名占用 `AUTH_USERNAME_TAKEN`，两次密码不一致 `AUTH_PASSWORD_MISMATCH`，密码不符合规则 `AUTH_PASSWORD_POLICY_VIOLATION`，原密码错误 `AUTH_OLD_PASSWORD_INVALID`，新旧密码相同 `AUTH_PASSWORD_UNCHANGED` |
| 400 | 登录凭据不匹配 `AUTH_INVALID_CREDENTIALS`，重置令牌无效或过期 `AUTH_RESET_TOKEN_INVALID` |
| 400 | 幂等键缺失或无效 `IDEMPOTENCY_KEY_REQUIRED` / `IDEMPOTENCY_KEY_INVALID` |
| 400 | 上传缺少文件 `FILE_REQUIRED`，文件为空 `FILE_EMPTY`，超出大小限制 `FILE_TOO_LARGE`，类型不允许 `FILE_TYPE_NOT_ALLOWED`，内容校验失败 `FILE_VALIDATION_ERROR` |
| 401 | 未认证 `AUTH_REQUIRED`，访问令牌过期或无效 `AUTH_TOKEN_EXPIRED` / `AUTH_TOKEN_INVALID`，刷新令牌无效 `AUTH_REFRESH_INVALID` |
| 401 / 403 | 账号停用 `AUTH_USER_DISABLED` |
| 403 | 无权执行操作 `PERMISSION_DENIED`，角色不足 `PERMISSION_ROLE_REQUIRED`，无权操作该对象 `PERMISSION_OWNERSHIP_REQUIRED` |
| 404 | 路由或资源不存在 `NOT_FOUND`，设备会话不存在或失效 `AUTH_SESSION_NOT_FOUND` |
| 405 / 406 | HTTP 方法不允许 `METHOD_NOT_ALLOWED`，响应格式不可接受 `NOT_ACCEPTABLE` |
| 409 | 数据冲突 `CONFLICT`，请求正在处理 `IDEMPOTENCY_CONFLICT`，幂等键被不同请求复用 `IDEMPOTENCY_KEY_REUSED` |
| 415 | 请求体格式不支持 `UNSUPPORTED_MEDIA_TYPE` |
| 429 | 登录锁定 `AUTH_ACCOUNT_LOCKED`，密码重置锁定 `AUTH_RESET_LOCKED`，通用限流 `RATE_LIMITED` |
| 500 | 服务器异常 `INTERNAL_ERROR` |
| 503 | 数据库不可用 `DATABASE_UNAVAILABLE`，缓存不可用 `CACHE_UNAVAILABLE`，服务不可用 `SERVICE_UNAVAILABLE` |

### 日志与请求 ID

`requestId` 复用前端传入的 `X-Trace-Id`（字母、数字和 `._-`，最长 64 位），不合规时由后端生成，并写入响应头 `X-Request-Id`。每行日志带 `[rid:<requestId>]`，按前端报错中的 requestId 即可检索同一请求的全部日志。

| 位置 | 内容 |
| --- | --- |
| `logs/django.log` | 全部应用日志：请求摘要、业务代码 `logging.getLogger(__name__)`、Django 日志 |
| `logs/error.log` | ERROR 及以上，含异常堆栈 |
| `logs/gunicorn-access.log` | 每个请求的访问记录，末尾带耗时和 `rid=` |
| `logs/gunicorn-error.log` | Gunicorn 进程自身日志（启动、worker 超时与重启） |
| 终端 / `docker logs` | 应用日志与 Gunicorn 进程日志，用于实时查看；容器日志按 20MB × 5 个轮转 |

`logs/` 下的文件按 `DJANGO_LOG_MAX_BYTES`（默认 300MB）轮转，保留 `DJANGO_LOG_BACKUP_COUNT`（默认 10）个历史文件。多个 Gunicorn worker 写同一文件时，ConcurrentRotatingFileHandler 用文件锁协调轮转；目录中的 `.__*.lock` 是锁文件，不要删除。

请求摘要每个请求一行：4xx 记 WARNING，5xx 记 ERROR，并附 `error=`、脱敏后的 `query=` 和 `body=`。密码、token、secret 等字段替换为 `***`，multipart 请求体不读取。成功请求按 `REQUEST_LOG_SUCCESS_MIN_DURATION_MS` 过滤，dev/test 默认 0，prod 默认 1000。设置 `DJANGO_DB_LOG_LEVEL=DEBUG` 可输出 SQL。

## 测试与代码检查

每个应用的测试放在 `Backend/apps/<应用名>/tests/`，公共测试放在与 `manage.py` 同级的 `tests/`，按功能拆成 `test_*.py` 文件。

运行 `manage.py test` 时，[测试运行器](tests/runner.py) 默认只扫描 `Backend/apps/` 和 `tests/`，避免把环境配置 `Backend/settings/test.py` 当成测试模块。指定测试目录或用例时，按指定范围运行。

```bash
cd Backend
make lint
make format-check
make typecheck   # mypy + django-stubs
make test
make coverage    # 测试并统计覆盖率，总覆盖率低于 80% 时失败
uv run python manage.py check --settings=Backend.settings.unittest
```

测试用 `Backend.settings.unittest`，使用内存 SQLite 和本地缓存；就绪测试 mock 数据库与 Redis，验证成功、依赖失败、版本、禁止缓存和 GET 限制，不连接真实服务。单测环境把限流放宽到每分钟 1000 次，限流行为由专门的用例临时调低速率验证。

Makefile 和 `pre-push` 共用 [scripts/checks.py](scripts/checks.py)。在 Windows 等没有 Make 的环境中，可以在 `Backend/` 目录直接运行 `uv run python scripts/checks.py lint typecheck coverage`。只跑单元测试时使用 `uv run python scripts/checks.py test`。覆盖率下限在 `pyproject.toml` 的 `[tool.coverage.report] fail_under` 中调整。

Gunicorn 默认测试环境 1 worker/1 thread、生产环境 3 workers/2 threads。日志落在持久化的 `logs` 目录，包括 Django 日志、错误日志及 Gunicorn access/error 日志。可使用 `GUNICORN_WORKERS` 等按服务器资源调整。

## 内置工程化公共能力速查

以下通用能力已内置并通过单元测试，新业务模块按需直接复用即可：

| 能力 | 位置 | 典型接入方式 |
| --- | --- | --- |
| 软删除与审计模型基类 | [`Backend/framework/models.py`](Backend/framework/models.py) | 业务模型继承 `SoftDeleteModel`，默认 `objects` 自动过滤已删除数据，`delete()` 执行逻辑删除 |
| 存活与就绪检查 | [`Backend/framework/observability/health.py`](Backend/framework/observability/health.py) | `/health/live/` 检查进程存活，`/health/` 检查数据库与 Redis 并返回应用版本 |
| RBAC 与对象归属权限 | `Backend/framework/access/permissions.py` | 视图声明 `permission_classes = [HasRolePermission]` + `required_roles = ("admin",)`，或使用 `IsOwnerOrAdmin` |
| 写接口幂等保护 | `Backend/framework/concurrency/idempotency.py` | 下单/支付等写视图多继承 `IdempotencyMixin`（在 `StandardAPIView` 之前），配合请求头 `Idempotency-Key` |
| Redis 分布式锁 | `Backend/framework/concurrency/distributed_lock.py` | `with distributed_lock("order:123", timeout=10, blocking_timeout=3):`（已用于 `TokenService` 并发刷新与会话锁） |
| 文件上传安全校验 | `Backend/framework/storage/upload.py` | 上传接口调用 `ext = validate_uploaded_file(file)` + `build_safe_upload_path("avatars", ext)` |
| Prometheus 多进程指标 | `Backend/framework/observability/metrics.py` | 基于官方 `prometheus_client`，Gunicorn 多 Worker 自动启用 mmap 聚合并在 `child_exit` 清理退出进程 |
| 平台用户后台治理 | `Backend/apps/account/admins/user.py` | 登录 `/admin/`（或自定义 `ADMIN_URL_PATH`）直接管理业务用户角色、改密、软删停用与解除防爆破锁定 |
