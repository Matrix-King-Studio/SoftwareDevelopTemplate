# 部署

本地命令和 GitHub Actions 使用同一个部署控制器。控制器复用 SSH 主连接并通过压缩增量 `rsync`（`--checksum --link-dest`）上传到服务器暂存目录，按组件复用 `DEPLOY_ROOT/.upload-cache/` 避免重复传输未变更资源（发布机与服务器均需安装 `rsync`）。

- 后端固定通过 Docker 发布。
- 前端每个环境单独选择一种部署方式：
  - 静态托管：宝塔、1Panel 等面板的静态网站 <!-- deploy-module:frontend-static:line -->
  - Docker：前端镜像自带 Nginx <!-- deploy-module:frontend-docker:line -->
  - 对象存储：腾讯云 COS <!-- deploy-module:frontend-cos:line -->
  - 对象存储：阿里云 OSS <!-- deploy-module:frontend-oss:line -->
- MySQL、Redis 可以连接已有的外部服务（按 IP 或域名）。
- MySQL 也可以随后端一起用 Docker 部署。 <!-- deploy-module:mysql-docker:line -->
- Redis 也可以随后端一起用 Docker 部署。 <!-- deploy-module:redis-docker:line -->
- 微信小程序只在推送标签时上传。 <!-- deploy-module:miniprogram:line -->

## 快速开始

在仓库根目录执行：

```bash
bash Deploy/scripts/deploy.sh init
```

向导依次配置测试环境和生产环境：

- 服务器 SSH 与主机指纹
- 前端部署方式与域名
- 服务器上的 Nginx 面板
- 后端端口与镜像仓库
- MySQL、Redis 与 Django 密钥
- 微信小程序 <!-- deploy-module:miniprogram:line -->

填写域名后，向导可以通过 SSH 只读检测服务器，识别宝塔或 1Panel、Docker Compose 版本以及站点的伪静态文件路径。结果写入 `Deploy/config/`（已被 Git 忽略，权限 600）：

| 文件 | 内容 |
| --- | --- |
| `<环境>.env` | 部署配置，含镜像仓库、对象存储凭据 |
| `<环境>.backend.env` | 后端运行配置（数据库密码、`SECRET_KEY` 等），部署到服务器 `DEPLOY_ROOT/backend.env` |
| `<环境>.known_hosts` | 核对过的服务器主机指纹 |
| `<环境>.deploy_key` | 写入 GitHub Secrets 时生成的 CI 专用 SSH 密钥 |

向导最后依次询问三件事，都可以跳过，以后用对应命令单独执行：

1. 把 `backend.env` 上传到服务器（`deploy.sh sync-env`）。
2. 把部署配置写入 GitHub Secrets（`deploy.sh secrets`），供 Actions 自动部署。
3. 删除测试和生产环境都没有使用的部署方式（`deploy.sh prune`）。

随后按向导输出的检查清单配置 DNS、在面板中创建站点并申请证书，再发布：

```bash
bash Deploy/scripts/deploy.sh plan test     # 只读：查看配置和将写入的 Nginx 配置
bash Deploy/scripts/deploy.sh update test   # 构建并发布前端和后端
```

重新运行 `init` 时，已有的值作为默认值，密码直接回车即保留。

## 命令

| 命令 | 作用 |
| --- | --- |
| `init` | 交互式配置测试和生产环境 |
| `plan <环境>` | 只读查看配置摘要和生成的 Nginx 配置；不管理 Nginx 时按此手动配置 |
| `update <环境> [--component all\|frontend\|backend] [--version ID] [--backend-env 文件]` | 发布当前代码；`--version` 复用历史制品；`--backend-env` 在发布后端前替换服务器 `backend.env` |
| `rollback <环境> [--component ...] [--version ID]` | 回到上一条（或指定的）成功发布 |
| `check <环境> [--component ...]` | 检查当前记录的版本是否仍然健康 |
| `preflight-backend <环境> [--backend-env 文件]` | 检查服务器上的 `backend.env` 是否存在且可读，或校验待同步的配置文件 |
| `sync-env <环境> [--backend-env 文件]` | 上传 `backend.env`（默认 `Deploy/config/<环境>.backend.env`），旧文件备份到 `.deploy-state/backend.env.previous`；下次发布后端时生效 |
| `secrets <环境>` | 用 `gh` 写入该环境的 GitHub Secrets |
| `prune [--yes]` | 删除未使用的部署方式 |
| `miniprogram <环境> --version 1.2.3 [--desc 备注]` | 构建并上传微信小程序开发版本 <!-- deploy-module:miniprogram:line --> |

所有命令都可以用 `--config 文件` 指定部署配置。`Backend/Makefile` 的 `deploy-test`、`deploy-prod`、`rollback-test`、`rollback-prod` 是只发布后端的快捷方式。

## 前端部署方式

每个环境的 `FRONTEND_TARGET` 选择一种方式。所有方式都发布同一份 `npm run build -- --mode <环境>` 产物：版本资源放在 `releases/<发布ID>/`，最后替换根目录 `index.html`。浏览器从 `releases/<发布ID>/config.json` 读取 API 地址，所以更换 API 地址只需重新发布前端。

<!-- deploy-module:frontend-static:begin -->
### 静态托管（`static`）

适用于宝塔、1Panel 等面板中的静态网站。在面板中创建站点并申请证书；网站目录即 `FRONTEND_ROOT`。Deploy 接管该站点的伪静态文件（`NGINX_SITE_FILE`），写入前端路由、缓存规则、`/api/` 反向代理，以及 Django `/static/`、`/media/` 目录。
<!-- deploy-module:frontend-static:end -->

<!-- deploy-module:frontend-docker:begin -->
### Docker（`docker`）

前端镜像自带 Nginx，把服务器上的版本目录只读挂载到 `/srv/frontend`，并在 Compose 网络内把 `/api/` 转发到 `backend:8000`。有面板时容器只监听 `127.0.0.1:FRONTEND_PORT`，Deploy 接管面板站点的伪静态文件，把请求转发到容器，证书仍由面板负责；没有面板时容器监听 `0.0.0.0:FRONTEND_PORT`，HTTPS 需由入口网关或负载均衡提供。
<!-- deploy-module:frontend-docker:end -->

<!-- deploy-module:frontend-cos:begin -->
### 腾讯云 COS（`cos`）

需要已有存储桶，开启静态网站并绑定自定义域名（默认域名会强制下载 HTML）。部署凭据需要读、写、删除对象权限：发布、入口备份和失败撤回都会用到。上传在服务器上执行，凭据只通过 SSH 标准输入传递。
<!-- deploy-module:frontend-cos:end -->

<!-- deploy-module:frontend-oss:begin -->
### 阿里云 OSS（`oss`）

需要已有 Bucket，开启静态网站托管并绑定自定义域名（默认域名会强制下载 HTML）。`OSS_REGION` 填地域 ID（例如 `cn-hangzhou`）；服务器是同地域 ECS 时可设 `OSS_INTERNAL=true` 走内网 Endpoint。请求使用 V4 签名，AccessKey 需要读、写、删除对象权限。
<!-- deploy-module:frontend-oss:end -->

<!-- deploy-module:frontend-object-storage:begin -->
### 对象存储的共同要求

- 对象存储不能代理 `/api`。默认使用独立 API 域名；只有 CDN 已配置把 `/api` 转发到后端时，才可设 `API_BASE_URL=/api` 与 `CDN_API_PROXY=true`。
- 前端深层路由（例如 `/signup_login`）需要 CDN 回源到 `/index.html` 并返回 200；`/releases/` 下缺失的文件保持 404；`releases/*/config.json` 不能被 CDN 缓存。
- 发布验证访问用户实际使用的 `FRONTEND_URL`。
- 桶原先没有根入口时，首次发布遇到健康检查失败会保留已上传的 `index.html` 和版本资源，便于检查 DNS 和 CDN。通过验证后才会记录成功发布。
<!-- deploy-module:frontend-object-storage:end -->

### API 地址

- `API_BASE_URL=/api`：前端同域，Nginx 把 `/api/xxx` 转发到后端 `/xxx`。
- `API_BASE_URL=https://api.example.com`：独立 API 域名。向导会询问它是否也由本服务器的面板代理；是的话 Deploy 接管该站点的伪静态文件（`NGINX_API_SITE_FILE`），把请求转发到 `127.0.0.1:BACKEND_PORT` 并提供 `/static/`、`/media/`。后端 CORS 只允许前端域名。

Django 管理后台位于 `/admin/`。静态和 Docker 同域部署通过前端域名访问，使用独立 API 域名时通过 API 域名访问。后台账号由 Django 的 `createsuperuser` 创建。

## 域名与 Nginx

面板负责域名、证书和站点的 `server` 块；Deploy 只接管站点的伪静态（rewrite）引入文件。每次发布按配置重新生成该文件，内容未变化时不改动；变化时写入后运行 `NGINX_TEST_COMMAND`，通过后执行 `NGINX_RELOAD_COMMAND`。检查失败或发布失败都会还原原文件并重新加载。文件头注明由 Deploy 生成，在面板里修改会在下次发布时被覆盖。

| `NGINX_PROVIDER` | 引入文件默认位置 | 检查/重载命令 |
| --- | --- | --- |
| `bt`（宝塔） | `/www/server/panel/vhost/rewrite/<站点>.conf` | `/www/server/nginx/sbin/nginx -t` / `-s reload` |
| `1panel` | `<OpenResty 网站目录>/sites/<站点>/rewrite/<站点>.conf` | `docker exec <容器> nginx -t` / `-s reload` |
| `custom` | 自行填写 | 自行填写 |
| `none` | 不管理；`plan` 输出配置，手动粘贴 | — |

1Panel 的 OpenResty 运行在容器中，只能读取挂载到容器 `/www` 的网站目录。向导会设置 `NGINX_PATH_MAP=<宿主机网站目录>=/www`，并把 `DEPLOY_ROOT` 默认放在该目录下，使 static/media 对 Nginx 可见。其他容器化的 Nginx 也用 `NGINX_PATH_MAP` 声明目录映射。

生成的配置用 `location ^~` 让 `/releases/`、`/api/`、`/static/`、`/media/` 优先于面板默认的图片、JS、CSS 正则规则；证书申请使用的 `/.well-known/` 仍由面板处理。后端容器默认只监听 `127.0.0.1:BACKEND_PORT`，公网请求必须经过 Nginx。

## MySQL 与 Redis

本地开发使用 [dev/compose.yml](dev/compose.yml) 启动独立的 MySQL 和 Redis，操作见[本地启动](../README.md#本地启动)。部署控制器打包时会跳过 `Deploy/dev/`。

`MYSQL_MODE`、`REDIS_MODE` 各自选择：

- `external`：连接已有服务，地址写在 `backend.env`。同一台服务器上的服务填 `host.docker.internal`（容器里的 `127.0.0.1` 指向容器自身），并确认服务监听 Docker 网桥地址、账号允许来自 Docker 网段（`172.16.0.0/12`）、防火墙放行。
<!-- deploy-module:mysql-docker:begin -->
- MySQL `docker`：在环境自己的 Compose 项目中启动 `mysql:8.4`（`MYSQL_IMAGE` 可调整），数据保存在命名卷 `mysql-data`，不对外发布端口，后端通过 `mysql:3306` 连接。`MYSQL_ROOT_PASSWORD` 等初始化参数只在数据卷首次创建时生效。
<!-- deploy-module:mysql-docker:end -->
<!-- deploy-module:redis-docker:begin -->
- Redis `docker`：启动 `redis:7.4-alpine`（`REDIS_IMAGE` 可调整），开启 AOF，数据保存在命名卷 `redis-data`。控制器从 `backend.env` 读取 `REDIS_PASSWORD`，生成权限 600 的 `DEPLOY_ROOT/redis.conf`，密码不出现在命令行参数中。
<!-- deploy-module:redis-docker:end -->

每个环境使用独立的 Compose 项目 `apptemplate-<环境>`、网络和数据卷；外部服务也要用不同的库名与 Redis DB/key 前缀。切换模式不会迁移已有数据。

## 配置文件

`Deploy/config/<环境>.env` 按字面读取，不执行变量展开。系统环境变量只能覆盖凭据、本机文件路径和 `APP_VERSION`/`BACKEND_IMAGE`/`FRONTEND_IMAGE`，其余字段以文件为准；未知字段会报错。主要字段：

| 字段 | 说明 |
| --- | --- |
| `REMOTE_HOST` / `REMOTE_USER` / `SSH_PORT` | 部署服务器 |
| `SSH_KEY_FILE` / `SSH_KNOWN_HOSTS_FILE` | 本机私钥和核对过的主机指纹，严格校验服务器身份 |
| `DEPLOY_ROOT` | 服务器部署目录，默认 `/srv/apptemplate/<环境>` |
| `FRONTEND_TARGET` / `FRONTEND_URL` | 前端部署方式与访问地址 |
| `FRONTEND_ROOT` | 前端网站目录，默认 `DEPLOY_ROOT/frontend` |
| `API_BASE_URL` | `/api` 或独立 API 地址 |
| `NGINX_PROVIDER` / `NGINX_SITE_FILE` / `NGINX_API_SITE_FILE` | 面板类型和 Deploy 接管的引入文件 |
| `NGINX_TEST_COMMAND` / `NGINX_RELOAD_COMMAND` / `NGINX_PATH_MAP` | 检查、重载命令与容器目录映射 |
| `BACKEND_PORT` / `BACKEND_BIND_ADDRESS` | 后端映射端口（测试默认 18080、生产默认 8000）与监听地址（默认 `127.0.0.1`） |
| `REGISTRY` / `BACKEND_IMAGE_REPOSITORY` / `IMAGE_PLATFORM` | 镜像仓库、后端镜像路径和服务器架构 |
| `REGISTRY_USERNAME` / `REGISTRY_PASSWORD` | 仓库凭据；本机可留空改用 `docker login` |
| `MYSQL_MODE` / `REDIS_MODE` | 连接方式，见“MySQL 与 Redis” |
| `HEALTH_TIMEOUT` / `RETAIN_RELEASES` / `MIGRATION_ROLLBACK_SAFE` | 健康检查等待秒数、保留的成功记录数、迁移兼容性确认 |
| `FRONTEND_PORT` / `FRONTEND_BIND_ADDRESS` / `FRONTEND_IMAGE_REPOSITORY` | Docker 前端端口、监听地址和镜像路径 <!-- deploy-module:frontend-docker:line --> |
| `COS_BUCKET` / `COS_REGION` / `COS_SECRET_ID` / `COS_SECRET_KEY` / `COS_SECURITY_TOKEN` | 腾讯云 COS 存储桶与凭据 <!-- deploy-module:frontend-cos:line --> |
| `OSS_BUCKET` / `OSS_REGION` / `OSS_INTERNAL` / `OSS_ACCESS_KEY_ID` / `OSS_ACCESS_KEY_SECRET` / `OSS_SECURITY_TOKEN` | 阿里云 OSS Bucket、地域与凭据 <!-- deploy-module:frontend-oss:line --> |
| `MP_ENABLED` / `MP_PROJECT_DIR` / `MP_APPID` / `MP_ROBOT` / `MP_API_BASE_URL` / `MP_BUILD_MODE` / `MP_PRIVATE_KEY_FILE` | 微信小程序 <!-- deploy-module:miniprogram:line --> |

`backend.env` 是 Compose raw 文件：每行 `KEY=value`，值按字面读取，不加引号，不写行内注释。向导以 `Backend/.env.<test|prod>.example` 为模板生成它，并按域名填写 `ALLOWED_HOSTS`、`CSRF_TRUSTED_ORIGINS`、`CORS_ALLOWED_ORIGINS`。

## 服务器目录

```text
DEPLOY_ROOT/
├── backend.env              # 后端私密配置，权限 600
├── shared/{logs,media,static}
├── frontend/                # 默认 FRONTEND_ROOT
├── releases/<发布ID>/        # 控制器、Compose 模板、前端归档和静态文件快照
└── .deploy-state/           # 当前状态、历史、失败记录、发布锁
```

## 发布、回滚与数据库迁移

- 发布 ID 由 Git 提交和时间生成；镜像固定到 `sha256` digest，前端制品和 Django 静态快照记录校验值，恢复前先校验。
- 后端发布在构建镜像前检查服务器上的 `backend.env`。指定 `--backend-env` 时先校验待上传文件。
- 后端发布先检查待执行迁移。已有成功后端版本时，检测到待迁移项默认停止。确认新结构兼容旧代码后设置 `MIGRATION_ROLLBACK_SAFE=true` 再发布。迁移和 `collectstatic` 在一次性 `backend-init` 容器中执行，长期运行的容器只启动 Gunicorn。
- 健康检查确认后端数据库、Redis 和版本。前端检查首页、深层路由、入口引用的同源 JS/CSS、版本配置与缓存头、API 和 CORS。检查失败时恢复先前的应用和配置并保留失败记录。
- 回滚只复用历史镜像、前端制品和公开配置，不逆向迁移数据库、不恢复业务数据。允许后端短暂重启，不承诺无中断切换。
- 同一环境的前端和后端可独立并行发布，分别持有组件锁。更新发布记录和重载面板 Nginx 时短暂串行。整套发布、回滚和历史版本操作持有环境锁。
- 默认保留最近 5 条成功记录（`RETAIN_RELEASES`）。旧的前端资源和镜像不会被自动删除，清理前先核对仍被引用的版本。

### 零停机数据库迁移规范（Expand-Contract）

由于应用回滚只切回旧镜像而不逆向回滚数据库，所有破坏性变更（删除列、重命名列、收紧非空约束）必须拆分为两阶段发布，确保新旧代码同时兼容当前库结构：

1. **Expand（扩展阶段，允许设置 `MIGRATION_ROLLBACK_SAFE=true`）**：
   - 新增列必须允许 `null=True` 或带数据库级默认值；
   - 重命名列改为「新增新列 → 双写同步 → 回填历史数据」；
   - 新旧版本应用均可无报错读写当前 Schema，任意时刻可安全回滚应用。
2. **Contract（收缩阶段，待新版本稳定且不再需要回滚至旧版后再执行）**：
   - 先发布不再读写旧字段的代码；
   - 再单独提交迁移删除废弃字段/旧索引，并提前完成一次数据库快照备份。

## 数据库定时热备

`Deploy/scripts/backup-mysql.sh` 提供生产级 MySQL 逻辑热备（`--single-transaction` 一致性快照 + gzip 压缩 + SHA-256 校验 + 按 `BACKUP_RETAIN_DAYS` 自动清理过期备份），可直接配置服务器 `crontab`：

```bash
30 3 * * * BACKEND_ENV_FILE=/srv/apptemplate/prod/backend.env \
  BACKUP_DIR=/srv/apptemplate/prod/backups \
  MYSQL_CONTAINER=apptemplate-prod-mysql-1 \
  /srv/apptemplate/prod/backup-mysql.sh >> /var/log/apptemplate-backup.log 2>&1
```

如使用外部宿主机/云数据库，去掉 `MYSQL_CONTAINER` 即可直连 `MYSQL_HOST:MYSQL_PORT` 备份。建议定期同步备份目录到独立对象存储并使用配套脚本做恢复演练：

```bash
# 恢复前自动校验 .sha256 与 gzip 完整性，需显式传入 --yes 防止误覆盖
BACKEND_ENV_FILE=/srv/apptemplate/prod/backend.env \
  MYSQL_CONTAINER=apptemplate-prod-mysql-1 \
  bash Deploy/scripts/restore-mysql.sh /srv/apptemplate/prod/backups/apptemplate_prod-YYYYMMDDTHHMMSSZ.sql.gz --yes
```

> 若使用腾讯云 COS 或阿里云 OSS 对象存储发布前端，请先安装官方 SDK 依赖（静态托管与 Docker 前端无需安装）：`pip install -r Deploy/requirements.txt` 或通过 `uv run --with-requirements Deploy/requirements.txt ...` 运行。

## 独立 Celery 异步任务容器

Celery Worker 与 Beat 使用独立的镜像（`Backend/Dockerfile.celery`）、独立入口脚本（`Deploy/scripts/celery-entrypoint.sh`）与独立编排文件（`Deploy/compose.celery.yml`），与 Web 后端容器完全解耦，可独立扩缩容与重启：

```bash
docker build -f Backend/Dockerfile.celery -t <CELERY_IMAGE> .
docker compose -f Deploy/compose.yml -f Deploy/compose.celery.yml up -d celery-worker celery-beat
```

`celery-worker` 与 `celery-beat` 复用 `DEPLOY_ROOT/backend.env`、共享日志/媒体卷，并各自配置了独立的内存/PID 限额与日志轮转。

## GitHub Actions

推送 `test` 或 `master` 分支时，`Deploy.yml` 分别为测试或生产环境比较整次推送前后的文件：

- `Frontend/` 或 `Backend/` 变更时发布对应组件，两者都变更时一起发布。
- 仅修改本地开发编排（`Deploy/dev/`）、部署控制器测试（`Deploy/tests/`）、仓库或组件的 `README.md` 或 CI 配置时只运行 CI。
- 其他共享部署文件（`Deploy/`、`.dockerignore`、`.github/workflows/Deploy.yml`）变更时发布前后端。新建分支或无法读取推送前的提交时也发布前后端。

推送的全量质量门禁由 `Deploy.yml` 调用 `CI.yml` 执行一次，Pull Request 仍直接触发 `CI.yml`。部署任务按环境和组件排队。手动触发仍可选择环境、`update`/`rollback`/`check`、组件和历史发布 ID。手动发布新代码也要通过相同的质量门禁。

`deploy.sh secrets <环境>` 写入以下仓库 Secrets（`<P>` 为 `TEST` 或 `PROD`）：

| Secret | 内容 |
| --- | --- |
| `<P>_DEPLOY_CONFIG` | `Deploy/config/<环境>.env`（去掉本机路径） |
| `<P>_SSH_PRIVATE_KEY` | CI 专用私钥（推荐）或当前私钥 |
| `<P>_SSH_KNOWN_HOSTS` | 服务器主机指纹 |
| `<P>_BACKEND_ENV` | 可选。保存后，Actions 每次发布后端前用它替换服务器 `backend.env`；不保存则只使用服务器上已有的文件 |
| `<P>_MP_PRIVATE_KEY` | 可选。小程序代码上传密钥 <!-- deploy-module:miniprogram:line --> |

推荐的 CI 专用密钥由向导生成，并在确认后追加到服务器用户的 `~/.ssh/authorized_keys`。生产 Secrets 缺失时不会回落到测试环境。

<!-- deploy-module:miniprogram:begin -->
## 微信小程序

小程序工程按 uni-app 的 Vue 3 + TypeScript 模板创建（`npx degit dcloudio/uni-preset-vue#vite-ts MiniProgram`），放在 `MP_PROJECT_DIR`（默认 `MiniProgram/`）。代码通过 `import.meta.env.VITE_API_BASE_URL` 读取 API 地址；部署时注入 `MP_API_BASE_URL`，同时注入 `VITE_APP_ENV` 和 `VITE_APP_VERSION`。

`.github/workflows/MiniProgram.yml` 只在推送标签时运行：

```bash
git tag mp-test-v1.2.0 && git push origin mp-test-v1.2.0   # 测试环境配置
git tag mp-prod-v1.2.0 && git push origin mp-prod-v1.2.0   # 生产环境配置
```

流程：`npm ci` → `npm run build:mp-weixin -- --mode <MP_BUILD_MODE>`（测试默认 `test`，生产默认 `production`）→ 把产物 `project.config.json` 的 AppID 设为 `MP_APPID` → 用 `miniprogram-ci` 以机器人 `MP_ROBOT` 上传开发版本。测试和生产默认用 2 号、1 号机器人，开发版本互不覆盖。也可在本地运行 `bash Deploy/scripts/deploy.sh miniprogram test --version 1.2.0`。

需要在微信公众平台：下载代码上传密钥；把 API 域名加入 request 合法域名；GitHub Actions 的出口 IP 不固定，需关闭代码上传 IP 白名单或使用固定 IP 的自托管 runner。上传结果是开发版本，设为体验版、提交审核和发布仍在公众平台操作。
<!-- deploy-module:miniprogram:end -->

## 删除未使用的部署方式

`deploy.sh prune` 读取 `Deploy/config/` 中所有环境的配置，列出没有环境使用的前端方式、Docker MySQL/Redis 和小程序模块，确认后删除对应代码、测试、Compose 文件和文档章节。例如测试用 Docker、生产用 COS 时，会删除静态托管与 OSS 的代码。删除后向导只提供剩下的方式；需要恢复时从 Git 历史找回。

## 首次部署检查

- 服务器已安装 Docker 与 Compose 2.30+（`env_file.format: raw` 需要）、Python 3.9+；SSH 用户能写部署目录、调用 Docker、修改面板 Nginx 引入文件。
- DNS 已解析，面板中已创建站点并申请证书，服务器能访问镜像仓库。
- `check <环境>` 返回目标版本；首页与 `/signup_login` 返回 200，`/releases/<发布ID>/config.json` 带 `Cache-Control: no-store`；`/api/health/` 或独立 API 域名的 `/health/` 返回 `status=ok`。
- 登录、刷新令牌、上传文件和 Django 静态文件可以访问，数据库与 Redis 属于正确的环境。
- 有上一条成功记录后，在测试环境演练一次 `rollback` 并复查。
