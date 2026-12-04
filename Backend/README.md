# LangcogLab 后端

后端使用 Django 5.2、Django REST Framework、MySQL、Redis 和 Gunicorn。提供账号认证、JWT Bearer 令牌、统一响应和请求日志。后端统一通过 Docker 发布，GitHub Actions 与本地命令复用根目录 `Deploy/` 的部署控制器。

## 目录结构

```text
Backend/
├── Backend/
│   ├── apps/Account/          账号模型、认证、路由与测试
│   ├── apps/test_health.py    就绪检查回归测试
│   ├── health.py              数据库、Redis 与应用版本就绪检查
│   ├── settings/              dev/test/prod/unittest 配置
│   ├── utils/                 JWT、统一响应和日志
│   └── urls.py
├── .env.{dev,test,prod}.example
├── Dockerfile                 从仓库根目录构建
├── gunicorn_config.py
├── Makefile
├── pyproject.toml
├── uv.lock
└── requirements.txt

Deploy/
├── compose.yml                backend 与一次性 backend-init
├── compose.frontend.yml       可选 Nginx 前端
├── compose.mysql.yml          可选 MySQL 8.4
├── compose.redis.yml          可选 Redis 7.4
└── scripts/
    ├── backend-entrypoint.sh  只启动 Gunicorn
    ├── backend-init.sh        检查迁移、执行迁移或收集静态文件
    └── healthcheck.py         容器就绪探测
```

## 本地开发

使用 uv 管理 Python 3.10、依赖和虚拟环境：

```bash
cd Backend
uv sync
cp .env.dev.example .env.dev
uv run python manage.py migrate
uv run python manage.py createsuperuser
uv run python manage.py runserver
```

默认配置是 `Backend.settings.dev`，连接 `.env.dev` 指定的 MySQL、Redis。新增依赖必须同步提交 `pyproject.toml`、`uv.lock` 和导出的 `requirements.txt`：

```bash
uv add <包名>==<版本>
make requirements
```

## 统一部署

完整配置、三种前端目标和首次接入流程见 [Deploy/README.md](../Deploy/README.md)。从仓库根目录运行：

```bash
# 只读查看测试环境部署方案
bash Deploy/scripts/deploy.sh plan test --component backend

# 更新整个环境或只更新后端
bash Deploy/scripts/deploy.sh update test --component all
bash Deploy/scripts/deploy.sh update prod --component backend

# 回滚后端应用版本
bash Deploy/scripts/deploy.sh rollback prod --component backend
bash Deploy/scripts/deploy.sh rollback prod --component backend --version RELEASE_ID
```

`Backend/Makefile` 的 `deploy-test`、`deploy-prod`、`rollback-test`、`rollback-prod` 调用上述统一入口。旧 `up_test`、`restart_test` 和生产环境对应名称保留为更新别名。旧分环境 Compose 与启动脚本已合并；应用更新不执行 `compose down`，不移除 MySQL、Redis 数据卷。

镜像从仓库根目录构建：

```bash
docker build -f Backend/Dockerfile -t YOUR_REGISTRY/langcoglab-backend:VERSION .
```

镜像只复制应用代码、锁定的运行依赖和共享启动脚本。真实 `.env`、虚拟环境、日志和上传文件不进入镜像。

## 服务器私密配置

每个环境的服务器配置保存在 `DEPLOY_ROOT/backend.env`，由 Compose 使用 `format: raw` 读取，需要 Docker Compose 2.30 或更新版本。不要为值加外层引号；值中的 `$` 和 `#` 原样保留，不需要 shell 转义。文件权限设为 `0600`，不提交 Git、不写入发布记录。

首次部署时，将对应 `.env.test.example` 或 `.env.prod.example` 的内容安全复制为服务器上的 `backend.env` 并填写实际值。系统环境与 Compose 明确设置的变量优先；本地运行仍支持 `.env.<环境>`。发布控制器写入 `APP_VERSION` 与 `GUNICORN_ENV_NAME`，容器启动使用统一脚本。

关键配置：

| 配置 | 用途 |
| --- | --- |
| `SECRET_KEY`、`JWT_SECRET_KEY` | Django/JWT 签名密钥 |
| `ALLOWED_HOSTS` | 域名/IP 白名单，必须包含 `HEALTHCHECK_HOST` |
| `HEALTHCHECK_HOST` | 容器就绪探测 Host，默认 `127.0.0.1` |
| `CSRF_TRUSTED_ORIGINS`、`CORS_ALLOWED_ORIGINS` | 实际前端/API 来源 |
| `CORS_ORIGIN_ALLOW_ALL` | 生产环境使用 `false` |
| `MYSQL_HOST/PORT/NAME/USER/PASSWORD` | 外部或 Docker MySQL 连接 |
| `MYSQL_ROOT_PASSWORD` | Docker MySQL 首次初始化需要，外部服务不使用 |
| `MYSQL_CONNECT_TIMEOUT` | MySQL 建立连接超时，默认 5 秒 |
| `REDIS_HOST/PORT/DB/PASSWORD` | Redis 连接与认证 |
| `REDIS_KEY_PREFIX` | 按项目和环境隔离缓存 key |
| `REDIS_SOCKET_CONNECT_TIMEOUT`、`REDIS_SOCKET_TIMEOUT` | Redis 连接/读写超时，默认 5 秒 |
| `GUNICORN_WORKERS/THREADS/TIMEOUT/LOG_LEVEL` | Gunicorn 并发和超时 |

外部服务模式下，`MYSQL_HOST`/`REDIS_HOST` 必须是容器可达地址；容器中的 `127.0.0.1` 是自身，不是宿主机。Docker 模式的覆盖文件将主机与端口分别设为 `mysql:3306`、`redis:6379`。

MySQL、Redis 可分别选择 `external` 或 `docker`，支持四种组合。Compose 项目名按环境设置，网络及 `mysql-data`/`redis-data` 卷自动带项目名前缀。容器数据库没有默认对外发布的端口。MySQL 的 `MYSQL_NAME` 映射为官方镜像的 `MYSQL_DATABASE`；持久卷已有数据库时，修改初始化密码不会自动修改数据库账号。

Docker Redis 使用控制器生成的 `DEPLOY_ROOT/redis.conf`，认证值保存在文件中；启动命令不带密码参数，健康检查通过 `REDISCLI_AUTH` 传递认证。

## 初始化、就绪与回滚

`backend-entrypoint.sh` 只启动 Gunicorn。检查迁移、执行迁移及 `collectstatic` 由控制器通过一次性 `backend-init` 服务执行，每次容器重启不会重复迁移。

`backend-init.sh` 支持：

```text
check-migrations  -> python manage.py migrate --check --noinput
migrate           -> python manage.py migrate --noinput
collectstatic     -> python manage.py collectstatic --noinput
```

`GUNICORN_ENV_NAME=test|prod` 同时决定初始化和 Gunicorn 的 settings。数据库迁移必须提交到仓库；服务器不会自动生成 migrations。含新迁移的发布需要确认旧应用与新结构兼容，或先单独完成迁移；应用回滚不执行逆向迁移。

`GET /health/` 公开提供最少就绪信息，真正探测 MySQL 连接和 Redis `PING`，两者正常才返回 HTTP 200：

```json
{"status":"ok","version":"COMMIT_SHA","checks":{"database":"ok","redis":"ok"}}
```

依赖异常返回 HTTP 503，错误详情与凭据不返回给客户端；响应禁止缓存。代理后的路径是 `/api/health/`。容器健康检查与部署控制器同时核验版本，避免把旧实例误判为新发布成功。

持续数据放在 `DEPLOY_ROOT/shared/logs`、`shared/media` 和 `shared/static`。Docker 前端将后两者挂为只读并由 Nginx 提供 `/media/`、`/static/`。宝塔/API 域名对应的 Nginx 需按模板配置这些目录；COS 只托管前端，后端静态文件和上传文件仍由后端服务器提供。

回滚恢复指定版本的镜像和公开配置，保留数据库、Redis 及上传文件。数据库备份和数据恢复由运维流程独立处理。

## 认证接口

| 接口 | 方法 | 说明 |
| --- | --- | --- |
| `/auth/registration/` | POST | 注册 |
| `/auth/login/` | POST | 登录 |
| `/auth/user/` | GET | 当前用户，需要 access token |
| `/auth/logout/` | POST | 登出并递增 token_version |
| `/auth/token/refresh/` | POST | 刷新 access token |

同域代理时，前端请求 `/api/auth/login/`，Nginx 去掉 `/api` 前缀，后端收到 `/auth/login/`。认证响应保持现有 `{code, message, data, requestId}` 结构；就绪端点使用上文的独立结构。

## 测试与代码检查

```bash
cd Backend
make lint
make format-check
make test
uv run python manage.py check --settings=Backend.settings.unittest
```

测试用 `Backend.settings.unittest`，使用内存 SQLite 和本地缓存；就绪测试 mock 数据库与 Redis，验证成功、依赖失败、版本、禁止缓存和 GET 限制，不连接真实服务。

Gunicorn 默认测试环境 1 worker/1 thread、生产环境 3 workers/2 threads。日志落在持久化的 `logs` 目录，包括 Django 日志、错误日志及 Gunicorn access/error 日志。可使用 `GUNICORN_WORKERS` 等按服务器资源调整。
