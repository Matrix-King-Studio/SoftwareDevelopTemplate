# 部署操作说明

后端通过 Docker 部署。每个环境独立选择前端 `static`、`cos` 或 `docker`，并分别选择 MySQL、Redis 使用外部服务还是 Docker。GitHub Actions 与本地命令复用 `scripts/deploy.sh`：构建制品、发布、验证、保存完整版本记录，以及失败恢复。

## 工具和资源

| 位置 | 要求 |
| --- | --- |
| 本地发布机器 | Python 3.9+、Git、SSH、SCP；构建前端需要 Node 22 与 npm；构建应用镜像需要 Docker 与 Buildx，并能访问镜像仓库 |
| Linux 服务器 | Python 3.9+、Docker、Docker Compose 2.30+；SSH 用户需能写部署目录并调用 Docker |
| 静态网站 | 已配置的宝塔／Nginx 站点、可写网站目录与访问域名 |
| COS | 已有存储桶、读写权限、HTTPS 访问域名；SPA 路由需由现有静态托管／CDN／网关正确处理 |

`plan` 完全在本地读取配置；`check`、`rollback` 和指定历史 `--version` 的操作不构建应用，不要求本机 Node 或 Docker 构建环境。远端更新及回滚后端或 Docker 前端仍需要服务器 Docker。COS 发布也通过 SSH 在服务器执行，需要服务器访问 COS 和前端/API 域名。

工具、域名、证书、COS 桶和 CDN 使用现有资源，控制器不会安装工具或创建云资源。Compose 2.30+ 用于 `env_file.format: raw`，确保密码中的 `$`、`#` 和引号保持原值。

## 配置文件

在仓库根目录执行：

```bash
cp Deploy/config/test.env.example Deploy/config/test.env
cp Deploy/config/prod.env.example Deploy/config/prod.env
chmod 600 Deploy/config/test.env Deploy/config/prod.env
```

这两个真实配置文件已被 Git 忽略。替换模板中的占位值后运行 `plan` 检查环境、路径、前端目标、API 地址及基础服务模式。配置优先级为：非空系统环境变量、指定配置文件、默认值；未知字段会报错。控制器按字面读取文件，不执行 `source`、变量展开或命令替换。额外环境可增加同名 `.env` 或使用 `--config`；环境名称使用小写字母、数字、下划线和连字符，并配置独立端口与目录，settings 默认使用 `prod`，可通过 `GUNICORN_ENV_NAME` 调整。

主要字段：

| 字段 | 含义与默认行为 |
| --- | --- |
| `REMOTE_HOST` / `REMOTE_USER` / `SSH_PORT` | 部署服务器；用户默认 `root`，端口默认 `22` |
| `SSH_KEY_FILE` / `SSH_KNOWN_HOSTS_FILE` | 本机私钥及已经核对指纹的主机记录；默认使用 `~/.ssh/known_hosts`，严格校验服务器身份 |
| `DEPLOY_ROOT` | 独立部署目录，默认 `/srv/langcoglab/test` 或 `/srv/langcoglab/prod` |
| `BACKEND_ENV_FILE` | 服务器私密配置，默认 `DEPLOY_ROOT/backend.env` |
| `FRONTEND_TARGET` | `static`、`cos`、`docker`，默认 `static` |
| `FRONTEND_ROOT` | 静态／Docker 前端公开目录，默认 `DEPLOY_ROOT/frontend` |
| `FRONTEND_URL` | 静态站点真实访问地址，`static` 必填；Docker 可配置现有域名，否则检查服务器 `FRONTEND_PORT` |
| `API_BASE_URL` | `/api` 或绝对 HTTP(S) API 地址，默认 `/api` |
| `API_UPSTREAM` | Nginx 代理目标，格式 `host:port`，不带协议或路径；Docker 同源默认 `backend:8000`，静态模式默认 `127.0.0.1:BACKEND_PORT` |
| `BACKEND_PORT` / `FRONTEND_PORT` | 后端测试默认 `18080`、生产默认 `8000`；Docker 前端默认 `8080`，同机部署需分别配置不冲突端口 |
| `MYSQL_MODE` / `REDIS_MODE` | 每项独立选择 `external` 或 `docker`，默认 `external` |
| `REGISTRY` / `BACKEND_IMAGE_REPOSITORY` / `FRONTEND_IMAGE_REPOSITORY` | 镜像仓库与完整镜像路径，默认保留阿里云仓库 |
| `REGISTRY_USERNAME` / `REGISTRY_PASSWORD` | 仓库凭据；也可使用本机已有 Docker 登录记录 |
| `IMAGE_PLATFORM` | 默认 `linux/amd64`；目标为 ARM 时使用 `linux/arm64` 并配置相应 Buildx builder |
| `FRONTEND_DIST` | 可选预构建目录，例如 `Frontend/dist`，设置后不重复执行 npm 构建 |
| `RETAIN_RELEASES` | 保留成功状态记录数量，默认 `5` |
| `HEALTH_TIMEOUT` / `HEALTHCHECK_HOST` | 健康检查等待默认 `90` 秒；后端检查 Host 默认 `127.0.0.1`，需列入后端 `ALLOWED_HOSTS` |
| `MIGRATION_ROLLBACK_SAFE` | 默认 `false`；只有确认迁移后的结构仍兼容旧应用时才设为 `true` |

前端公开配置只包含 `apiBaseUrl`、`releaseId`、`appVersion`。服务端密码、令牌、Django 密钥放在服务器私密配置或部署凭据中。更换 API 地址无需修改业务代码，再发布前端即可生成新的版本配置。

## 服务器私密配置与持久化

按环境将 [后端测试模板](../Backend/.env.test.example) 或 [生产模板](../Backend/.env.prod.example) 的内容放到服务器 `DEPLOY_ROOT/backend.env`。文件在服务器提前准备，权限设置为 `600`；工作流不会上传或覆盖它。

`backend.env` 是 Compose raw 文件。每行使用 `KEY=value`，密码中的 `$`、`#`、反斜杠和引号均为字面值；无需 shell 转义，也不要为了包裹密码额外添加引号。注释单独占一行，不能在值后追加行内注释。例如 `MYSQL_PASSWORD=literal$#value` 的完整密码就是 `literal$#value`。

至少检查 Django `SECRET_KEY`、域名、数据库连接、Redis、CORS、CSRF 及 Gunicorn 参数。`HEALTHCHECK_HOST` 需出现在 `ALLOWED_HOSTS` 中；同域代理会将前端域名作为 Host 转发，亦需允许该域名。外部 MySQL／Redis 地址必须能从容器访问；容器中的 `127.0.0.1` 指向容器本身。

服务器布局：

```text
DEPLOY_ROOT/
├── backend.env                 # 私密运行配置，持续保留
├── redis.conf                  # Docker Redis 模式自动生成，权限 600
├── shared/
│   ├── logs/
│   ├── media/
│   └── static/
├── releases/RELEASE_ID/         # 控制器、编排和完整前端归档
├── frontend/                   # 默认 FRONTEND_ROOT，可改为宝塔目录
│   ├── index.html
│   └── releases/RELEASE_ID/
└── .deploy-state/              # 当前状态、历史、失败记录和发布锁
```

应用更新及回滚持续保留共享目录和基础服务数据卷。数据库模式或连接地址变化不会复制外部数据；数据库迁移、备份与恢复需要单独执行。

## 三种前端目标

### 宝塔／服务器静态目录

```dotenv
FRONTEND_TARGET=static
FRONTEND_ROOT=/www/wwwroot/langcoglab-prod
FRONTEND_URL=https://app.example.com
API_BASE_URL=/api
API_UPSTREAM=127.0.0.1:8000
```

站点根目录指向 `FRONTEND_ROOT`，保持现有域名和 TLS 配置。根据 [static.conf.example](nginx/static.conf.example) 手动调整 Nginx：

- `root`、`server_name`、`/static/` 和 `/media/` 的 alias 使用实际路径。
- `/api/` 代理到后端并保留 `proxy_pass` 末尾 `/`，使 `/api/health/` 访问后端 `/health/`。
- 示例中的 `map` 放在 `http` 层；宝塔只允许编辑站点 `server` 时，先在主配置的 `http` 层加入该 map，再复制 location。
- `/signup_login` 等前端深层路由返回根入口及 HTTP 200；不存在的 `/releases/` 文件返回 404。
- 入口短缓存／重新验证，版本配置 `Cache-Control: no-store`，哈希资源长期缓存。

通过 `nginx -t` 检查后再重载现有 Nginx。控制器发布资源和入口，不会修改宝塔配置。版本目录先写入，最后原子替换根 `index.html`；站点始终指向根目录。

### COS

```dotenv
FRONTEND_TARGET=cos
API_BASE_URL=https://api.example.com
COS_BUCKET=langcoglab-prod-1234567890
COS_REGION=ap-shanghai
COS_FRONTEND_URL=https://app.example.com
COS_SECRET_ID=CHANGE_ME
COS_SECRET_KEY=CHANGE_ME
COS_SECURITY_TOKEN=
```

每个环境使用独立站点根目录的桶或入口，`COS_PREFIX` 当前不支持子目录部署。初始化已有桶的静态网站索引、域名、读取权限和 CDN 配置。发布先上传 `releases/RELEASE_ID/` 下全部文件及配置，最后替换桶根 `index.html`；回滚重传保留的完整历史制品及对应配置。

部署凭据需对目标桶具备读取、写入及删除对象权限，用于入口备份、制品发布和失败撤回。切换桶后，自动恢复仍需能访问旧桶；临时凭据可通过 `COS_SECURITY_TOKEN` 传入。

COS 静态网站设置错误页为 `index.html` 可能仍返回 HTTP 404。需要配置现有 CDN／网关，将 SPA 路由（例如 `/signup_login`）交给 `index.html` 并返回 HTTP 200，同时保持缺失版本资源为 404。入口允许重新验证；`releases/*/config.json` 必须返回 `Cache-Control: no-store`。CDN 不能覆盖该缓存策略，必要时刷新入口缓存。发布检查访问用户实际使用的 `COS_FRONTEND_URL`。

普通 COS 静态托管默认使用独立 API 域名。只有已经配置同源 `/api` 网关时，才能使用：

```dotenv
API_BASE_URL=/api
COS_API_GATEWAY=true
```

该开关只声明现有网关能力，不会创建代理；发布检查会实际请求前端域名下的 `/api/health/`。

### Docker 前端

```dotenv
FRONTEND_TARGET=docker
FRONTEND_PORT=8080
FRONTEND_ROOT=/srv/langcoglab/prod/frontend
FRONTEND_URL=https://app.example.com
API_BASE_URL=/api
API_UPSTREAM=backend:8000
```

控制器构建并推送 Nginx 镜像，将服务器版本目录只读挂载到 `/srv/frontend`，共享 Django static／media 亦只读挂载。现有宝塔／入口 Nginx 可将域名转发至 `FRONTEND_PORT`，继续负责 TLS。镜像和前端配置均随发布记录恢复。首次使用同域 API 时应发布 `--component all`，使后端与前端共同建立可验证状态。

### 独立 API 域名

`static` 与 `docker` 也可设置 `API_BASE_URL=https://api.example.com`。后端需允许真实前端 Origin：通常设置 `CORS_ORIGIN_ALLOW_ALL=false`、`CORS_ALLOWED_ORIGINS=https://app.example.com`、`CORS_ALLOW_CREDENTIALS=true`，同时配置 `ALLOWED_HOSTS` 和 `CSRF_TRUSTED_ORIGINS`。API 域名需正确转发实际后端路径。

HTTPS 前端应访问 HTTPS API。发布检查验证 API 就绪与 CORS 返回的允许来源，不只是检查静态首页能打开。前端启动前读取版本绑定的公开配置；生产配置缺失、版本不匹配或字段非法会显示启动错误。

## MySQL 与 Redis 的四种组合

| `MYSQL_MODE` | `REDIS_MODE` | 行为 |
| --- | --- | --- |
| `external` | `external` | 读取 `backend.env` 中现有两项连接 |
| `docker` | `external` | 启动独立 MySQL，Redis 连接现有服务 |
| `external` | `docker` | MySQL 连接现有服务，启动独立 Redis |
| `docker` | `docker` | 启动环境内两项基础服务并等待就绪 |

Docker MySQL 使用 `MYSQL_NAME` 创建数据库，使用普通应用账号 `MYSQL_USER`／`MYSQL_PASSWORD`，还需设置 `MYSQL_ROOT_PASSWORD`。默认镜像为 `mysql:8.4`，可通过 `MYSQL_IMAGE` 调整。初始化参数仅在空数据卷首次创建时生效，修改密码文件不会自动更改已有数据库账号。

Docker Redis 默认 `redis:7.4-alpine`，可配置 `REDIS_IMAGE`。控制器从 raw `backend.env` 读取 `REDIS_PASSWORD`，生成权限为 `600` 的 `DEPLOY_ROOT/redis.conf`，配置密码和 AOF 持久化；密码不放进 Redis 命令参数。连接主机和端口由 Compose 覆盖为服务名与容器端口。

每个环境使用 `langcoglab-ENV` Compose 项目、独立网络和数据卷。外部模式也需使用不同数据库名、Redis DB／key 前缀，避免环境互相影响。同机环境需使用不同端口和目录。启用 Docker 不会自动迁移旧外部数据库或 Redis 数据，也不会自动替换基础服务大版本；这些变化应在独立维护中处理。

## 本地更新、检查和回滚

以下命令均在仓库根目录执行：

```bash
# 只读预览配置
bash Deploy/scripts/deploy.sh plan test
bash Deploy/scripts/deploy.sh plan prod --config /path/to/prod.env

# 当前代码发布，默认 component 为 all
bash Deploy/scripts/deploy.sh update test --component all
bash Deploy/scripts/deploy.sh update prod --component frontend
bash Deploy/scripts/deploy.sh update prod --component backend

# 检查已经记录的当前版本
bash Deploy/scripts/deploy.sh check prod --component all

# 全量回到前一条成功记录；单组件回到该组件的上一版本
bash Deploy/scripts/deploy.sh rollback prod --component all
bash Deploy/scripts/deploy.sh rollback prod --component frontend --version RELEASE_ID

# 重新使用保留的历史制品；效果与指定版本恢复一致，不重新构建
bash Deploy/scripts/deploy.sh update prod --component all --version RELEASE_ID
```

`--version` 使用成功发布 ID，不是 Git SHA 或可变镜像 tag。控制器输出当前状态；服务器 `.deploy-state/current.json` 和 `history/*.json` 可用于查询 ID。每条成功状态保存两端完整引用，单组件更新继承另一组件；部分回滚恢复指定组件，其他组件保持当前引用。恢复操作生成新的成功状态，引用原来的制品与公开配置。

新发布按 Git 提交标识应用版本，生成独立发布 ID，应用镜像固定到 `sha256` digest。前端上传制品、留存归档和 Django 静态快照记录 SHA-256 校验值，恢复前先验证完整性；静态模式会从完整归档补齐发布目录资源。服务器共享锁覆盖 CI 与本地操作，同一环境有发布正在进行时新操作报错，可在前一次完成后重试。

健康检查确认后端数据库／Redis就绪和目标版本；前端确认入口、深层路由、配置版本与缓存头、API 和 CORS。检查失败恢复此前应用状态并重新验证；失败记录保留恢复结果。允许后端短暂重启，不承诺无中断切换。

### 数据库迁移和回滚边界

后端初始化在一次性 `backend-init` 服务执行，检查待迁移项、执行必要迁移及 `collectstatic`；长期运行的容器只启动 Gunicorn。已有成功环境若检测到待执行迁移，默认停止发布，需先审查兼容性或单独完成迁移。只有确认新结构仍兼容旧应用时，才设置 `MIGRATION_ROLLBACK_SAFE=true` 允许部署迁移。

首次初始化可创建数据库结构，但没有上一条成功记录可恢复。回滚只复用历史应用镜像、前端制品及公开配置，不逆向迁移数据库、不恢复业务数据，也不覆盖持续使用的 `backend.env`。数据库结构兼容性不满足时不会承诺应用恢复成功；备份恢复另行执行。

默认保留最近 5 条成功状态记录，可调整 `RETAIN_RELEASES`。旧版本资源、归档和镜像不会随着元数据机械删除，因为当前状态可能引用早前单组件发布的资源，浏览器也可能仍使用旧入口。清理空间时先核对保留状态引用、客户端缓存和恢复需要，再单独整理。

## GitHub Actions 配置

[Deploy.yml](../.github/workflows/Deploy.yml) 是唯一主动部署工作流：推送到 `test` 更新 `test`，推送到 `master` 更新 `prod`，默认发布 `all`。Actions 的手动入口提供 `environment`、`action=update|rollback|check`、`component=all|frontend|backend` 和可选 `version`。本地操作调用同一脚本。原 `Frontend.yml`、`Backend.yml` 的独立自动部署已删除。

前缀 `PREFIX` 在测试为 `TEST`、生产为 `PROD`。在仓库级 Secrets 和 Variables 中设置以下名称：

| GitHub Secrets | 用途 |
| --- | --- |
| `PREFIX_SSH_PRIVATE_KEY` | 保留原部署私钥 |
| `PREFIX_REMOTE_HOST` / `PREFIX_REMOTE_USER` / `PREFIX_DEPLOY_TARGET` | 保留原服务器、用户及部署根目录；用户亦支持同名 Variable，目录亦支持 `PREFIX_DEPLOY_ROOT` Variable |
| `PREFIX_SSH_KNOWN_HOSTS` | 新增，经过独立核对的完整 known_hosts 条目；亦兼容 `PREFIX_KNOWN_HOSTS` |
| `ALI_DOCKER_USERNAME` / `ALI_DOCKER_PASSWORD` | 保留原阿里云仓库凭据 |
| `PREFIX_REGISTRY_USERNAME` / `PREFIX_REGISTRY_PASSWORD` | 可选按环境覆盖仓库凭据 |
| `PREFIX_COS_SECRET_ID` / `PREFIX_COS_SECRET_KEY` / `PREFIX_COS_SECURITY_TOKEN` | COS 凭据；永久密钥不设置 token |

| GitHub Variables | 用途 |
| --- | --- |
| `PREFIX_FRONTEND_TARGET` / `PREFIX_FRONTEND_ROOT` / `PREFIX_FRONTEND_URL` | 前端方式、网站目录和健康检查域名；静态模式需填写实际域名 |
| `PREFIX_API_BASE_URL` / `PREFIX_API_UPSTREAM` | 浏览器 API 入口与内部代理目标 |
| `PREFIX_MYSQL_MODE` / `PREFIX_REDIS_MODE` | 可选 Docker 基础服务模式 |
| `PREFIX_REGISTRY` / `PREFIX_BACKEND_IMAGE_REPOSITORY` / `PREFIX_FRONTEND_IMAGE_REPOSITORY` / `PREFIX_IMAGE_PLATFORM` | 镜像路径和服务器架构；后端路径亦兼容 `PREFIX_IMAGE_REPOSITORY` |
| `PREFIX_SSH_PORT` / `PREFIX_BACKEND_PORT` / `PREFIX_FRONTEND_PORT` | SSH／服务端口 |
| `PREFIX_COS_BUCKET` / `PREFIX_COS_REGION` / `PREFIX_COS_FRONTEND_URL` | COS 桶、区域、真实访问入口；COS URL 未设置时使用 `PREFIX_FRONTEND_URL` |
| `PREFIX_COS_API_GATEWAY` | 已有同源 COS API 网关的声明，默认 `false` |
| `PREFIX_MYSQL_IMAGE` / `PREFIX_REDIS_IMAGE` | 可选基础服务镜像，变更版本需单独评估数据兼容性 |
| `PREFIX_HEALTH_TIMEOUT` / `PREFIX_HEALTHCHECK_HOST` | 健康检查等待时间和后端检查 Host |
| `PREFIX_RETAIN_RELEASES` / `PREFIX_MIGRATION_ROLLBACK_SAFE` | 记录保留数量、经确认的迁移兼容性 |

其他本地配置字段能否由 CI 覆盖，以工作流执行步骤中的 `env` 映射为准。服务器私密应用配置始终留在 `backend.env`。SSH 密钥和 known_hosts 写入临时权限 `600` 文件并清理；Actions 不在连接时自动接受未核对的主机密钥。生产字段缺失不会回落到测试环境凭据。

新制品发布前执行前端 lint、类型检查与构建，以及后端 Ruff、格式检查和 Django 单元测试。已构建的 `Frontend/dist` 直接传给控制器；历史恢复和 `check` 跳过 npm／应用镜像构建。Actions 按环境串行化，不中断已经运行的发布；服务器锁同时防止本地并发。

## 从旧部署迁移

首次切换需要安排一次维护，确认测试环境后再处理生产：

1. 备份服务器私密 `.env`、数据库以及现有 media、日志与静态文件；记录旧镜像、容器启动方式、网站目录和代理配置。仅保留镜像 tag 不能保证恢复同一个内容，宜记录 digest。
2. 创建独立 `DEPLOY_ROOT` 与 `backend.env`，将原数据库、Redis、域名和 Django 密钥复制到新文件。初次迁移建议继续连接现有基础服务，避免把应用切换和数据迁移合并处理。
3. 将原后端 `./log` 或实际日志目录迁至 `shared/logs`，media 迁至 `shared/media`，已有 static 迁至 `shared/static`，检查服务器用户和容器的目录读写权限。
4. 核对旧 `django` 容器占用的端口。新项目名不会替换旧容器，旧实例若仍占用 `8000`／`18080`，新后端会启动失败。维护时先停止旧应用容器，再进行首次 `update --component all`，持续保留旧配置和数据备份。
5. 静态模式将 Nginx 指向新 `FRONTEND_ROOT` 并应用路由／缓存规则；Docker 模式核对入口转发端口；COS 模式先配置域名、SPA HTTP 200 与缓存规则。
6. 执行 `plan`、首次 `update` 和 `check`，通过用户实际域名验证登录、刷新登录状态、深层路由和上传文件访问，再启用新的自动部署配置。

首次发布尚无托管历史记录。失败时会撤下本次受管应用，恢复发布前已存在的静态／COS 入口和 Django 静态文件，并保留诊断；不会自动重启未纳入记录的旧容器，也不会逆向迁移数据库。首次迁移仍需保留步骤 1 中的备份和旧启动方式。后续有成功记录后，才具备完整自动应用回退与本地历史恢复能力。

前端目标切换只发布新目标，不会自动修改域名／宝塔／CDN配置或删除旧前端容器；根据实际访问入口完成切换后，再安排旧资源清理。

## 首次线上核验与验证范围

代码改造期间已验证 Nginx 容器中的路由、代理和缓存，以及 MySQL／Redis 可选编排和特殊字符密码。生产前端制品也已在浏览器从深层路由启动并刷新，成功加载版本配置和业务资源。尚未对真实 SSH 服务器或 COS/CDN 执行发布；后端镜像完整构建曾被本机 Docker Desktop 代理故障阻断，因此需在目标构建环境确认镜像构建。

首次实际发布前确认 Docker 能访问基础镜像与目标仓库、服务器使用 Compose 2.30+、主机指纹已核对、私密配置和持久化目录已准备。测试环境发布成功后检查：

- `check test --component all` 返回目标应用版本，后端 `/health/` 返回 `status=ok`。
- 前端域名首页及 `/signup_login` 为 HTTP 200，入口与 `/releases/RELEASE_ID/config.json` 的版本一致，配置响应为 `no-store`。
- 同域 `/api/health/` 路径正确；独立 API 域名返回匹配前端 Origin 的 CORS 头。
- 登录、token 刷新、上传文件和 Django 静态文件可访问；数据库与 Redis 属于正确环境。
- 有上一条成功记录后，在测试环境执行指定版本恢复并复检，确认本地及 CI 使用同一份配置契约。

本地可先检查部署配置：

```bash
bash Deploy/scripts/deploy.sh plan test
```
