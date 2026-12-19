# AppTemplate（Django + Vue 3 工程化开发模板）

AppTemplate 是一套生产级前后端分离软件开发模板，内置 Django REST 后端、Vue 3 + TypeScript 前端、完整账号生命周期（注册/登录/刷新轮换/改密/密码重置/多设备会话管理/防爆破锁定）、独立 Celery 异步任务容器、OpenAPI 契约与前端类型自动生成、可观测性（JSON 日志 + Prometheus `/metrics/` + 钉钉/飞书 5xx 告警）、Vitest 组件测试闭环与多环境 CI/CD 部署体系。

仓库默认中性标识为 `AppTemplate` / `apptemplate`，开新项目时运行 `scripts/init-project.py` 一键替换为你的业务名称。仓库只保存示例配置，不保存真实凭据。

## 项目配置

| 项目 | 当前值 |
| --- | --- |
| 应用名称 | `AppTemplate` |
| Docker namespace | `apptemplate` |
| 前端 package | `apptemplate-frontend` |
| 数据库 | `apptemplate_dev` / `apptemplate_test` / `apptemplate_prod` |
| 后端端口 | 测试 `18080`，生产 `8000` |
| 浏览器 API 地址 | 每个环境独立配置 `/api` 或独立 API 域名，发布时注入 |

### 本地和部署环境

- 本地开发的 MySQL、Redis 默认地址为 `127.0.0.1`；数据库账号和 Django 密钥需在 `Backend/.env.dev` 中设置。
- 测试和生产的部署参数由 `bash Deploy/scripts/deploy.sh init` 交互生成，保存在未提交的 `Deploy/config/` 中；后端私密配置 `backend.env` 以 `Backend/.env.test.example`、`Backend/.env.prod.example` 为模板生成，部署到服务器 `DEPLOY_ROOT/backend.env`。
- 不要提交真实 `.env.*` 文件、密码、密钥或连接串。
- 后端详细配置见 [Backend/README.md](Backend/README.md)，前端配置见 [Frontend/README.md](Frontend/README.md)。

### 分支和 CI/CD

所有部署相关内容都在 [Deploy/](Deploy/README.md)：后端固定 Docker 部署，前端、MySQL、Redis 按环境选择部署方式，Deploy 接管面板站点的 Nginx 伪静态配置。可选的方式见 [Deploy/README.md](Deploy/README.md) 开头。

先运行交互式向导配置测试和生产环境，结束时可选择上传 `backend.env` 到服务器、写入 GitHub Secrets，以及删除两个环境都没用到的部署方式：

```bash
bash Deploy/scripts/deploy.sh init
bash Deploy/scripts/deploy.sh plan test
bash Deploy/scripts/deploy.sh update test
bash Deploy/scripts/deploy.sh rollback test
```

[Deploy 工作流](.github/workflows/Deploy.yml) 在推送 `test` / `master` 时分别更新测试和生产环境，也可手动选择环境、操作、组件和历史版本。镜像按发布版本构建并固定 digest；发布失败自动恢复此前的应用版本，数据库数据和持久化文件持续保留。

[小程序工作流](.github/workflows/MiniProgram.yml) 只在推送 `mp-test-v*` / `mp-prod-v*` 标签时上传微信小程序。 <!-- deploy-module:miniprogram:line -->

## 快速开始

### 新项目一键初始化（从本模板派生）

如果基于本仓库创建新项目，可先用 `--dry-run` 预览，再一键替换默认项目标识并生成含随机强密钥的 `Backend/.env.dev`：

```bash
python3 scripts/init-project.py --name AcmePlatform --slug acme --registry-namespace acme-org --dry-run
python3 scripts/init-project.py --name AcmePlatform --slug acme --registry-namespace acme-org --init-dev-env
```

### 仓库初始化

首次克隆后，在仓库根目录初始化 Git hooks。安装脚本通过 Git 配置当前仓库。

Windows 使用 Git for Windows 和 PowerShell 7。

```powershell
pwsh -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\install-git-hooks.ps1 -Bootstrap
```

Linux、macOS 和 Git Bash 可以运行以下命令。

```bash
bash scripts/bootstrap.sh
```

脚本将当前仓库的 `core.hooksPath` 设为 `.githook` 并显示前后端依赖安装命令。已有克隆可以重复运行。配置完成后，在各自终端正常使用 `git commit` 和 `git push` 即可触发 Hook。

### Git Hooks

三个 Hook 共用 Python 3.10+ 的检查脚本，负责读取暂存区、校验提交信息并检查实际推送的版本。

| Hook | 检查内容 |
| --- | --- |
| `pre-commit` | 从暂存区读取待提交文件，运行前端 ESLint、Prettier 和后端 Ruff 检查。支持部分暂存，修复后由开发者重新暂存。 |
| `commit-msg` | 校验单行提交信息的 `type`、`scope` 和中文主题。 |
| `pre-push` | 按各个待推送版本的变更范围检查。前端按锁文件安装依赖并运行构建（含类型检查），后端运行 lint、mypy、单元测试和覆盖率检查。安装、构建和测试在临时目录运行。 |

提交前端文件前先在 `Frontend` 执行 `npm ci`，提交后端 Python 文件前先在 `Backend` 执行 `uv sync` 或将 Ruff 加入 `PATH`。推送检查使用本机的 npm、uv 及其依赖缓存。

提交信息使用以下格式。

```bash
<type>(<scope>): <subject>
```

- `type` 可用 `feat`、`fix`、`docs`、`style`、`refactor`、`perf`、`test`、`chore`。
- `scope` 必填，使用英文字母、数字、下划线或连字符。
- `subject` 须包含中文汉字，整条提交信息只写一行。

例如以下提交信息符合格式。

```bash
git commit -m "feat(account): 新增用户注册接口"
git commit -m "fix(auth): 修复 token 刷新逻辑"
git commit -m "docs(readme): 更新快速开始说明"
```

团队默认开关在 `.git-hooks.config`，个人覆盖写在 `.git-hooks.config.local`，进程环境变量优先级最高。可以在个人配置中设置 `HOOKS_AUTO_INSTALL=1`，让 Django 命令在需要时调用安装器。

```bash
# 关闭推送检查
HOOKS_PRE_PUSH=0

# 关闭仓库内的全部 Hook 检查
HOOKS_ENABLED=0
```

## 本地启动

### 一键启动本地依赖（MySQL 8.4 + Redis 7.4）

在仓库根目录使用 [Deploy/dev/compose.yml](Deploy/dev/compose.yml) 启动本地 MySQL 和 Redis。

```shell
docker compose -f Deploy/dev/compose.yml up -d
```

停止服务时运行 `docker compose -f Deploy/dev/compose.yml down`，默认保留数据卷。在 `Backend/` 目录也可以用 `make dev-deps-up` 和 `make dev-deps-down` 启停服务。

### 后端

后端使用 [uv](https://docs.astral.sh/uv/) 管理 Python 版本、虚拟环境和依赖，详见 [Backend/README.md](Backend/README.md#本地开发)。

```shell
cd Backend
uv sync
uv run python manage.py migrate
uv run python manage.py runserver
```

开发环境默认开启 OpenAPI 文档：`/docs/`（Swagger UI）、`/redoc/`、`/schema/`；运维指标位于 `/metrics/`（未配置 `METRICS_TOKEN` 时仅限环回地址访问）。

### 异步任务（Celery Worker / Beat，独立容器）

异步任务与 Web 后端容器完全独立，本地联调或生产均可单独启停与扩缩容：

```shell
# 本地开发启动 Worker / Beat
cd Backend
uv run celery -A Backend worker --loglevel=info
uv run celery -A Backend beat --loglevel=info

# 容器独立构建与编排（参见 Deploy/compose.celery.yml）
docker build -f Backend/Dockerfile.celery -t apptemplate-celery:latest .
```

### 告警推送（钉钉 / 飞书 Webhook）

在 `Backend/.env.<env>` 或服务器 `backend.env` 中配置 `ALERT_DINGTALK_WEBHOOK`（及可选 `ALERT_DINGTALK_SECRET`）或 `ALERT_FEISHU_WEBHOOK`（及可选 `ALERT_FEISHU_SECRET`），后端发生 5xx 异常时自动按 `ALERT_COOLDOWN_SECONDS`（默认 60 秒）去重并异步推送告警（含环境、版本、请求摘要与 `requestId`）。

### 前端

```shell
cd Frontend
npm install
npm run dev
```

开发环境默认通过 `/api` 代理到 `http://127.0.0.1:8000`。

### OpenAPI 契约与前端类型同步

后端接口变更后，导出 OpenAPI 3 Schema 并一键重新生成前端 TypeScript 类型定义（`Frontend/src/types/openapi.generated.ts`）：

```shell
cd Backend && make schema
cd ../Frontend && npm run api:types
```

## 质量检查

后端的 Makefile 和 `pre-push` 共用 [Backend/scripts/checks.py](Backend/scripts/checks.py)。测试目录和单独运行检查的方法见[后端测试与代码检查](Backend/README.md#测试与代码检查)。

```shell
cd Backend
make lint
make format-check
make typecheck
make coverage
make migrations-check
make requirements-check
make schema
```

前端：

```shell
cd Frontend
npm run lint
npm run format:check
npm run type-check
npm test            # 运行运行时配置测试 + Vitest 单元与 Vue 组件测试
npm run build
```

## 项目信息登记

新项目初始化后请补全以下信息，便于交接和运维。

### 服务器

- 测试环境服务器地址：
- 测试环境登录用户：
- 测试环境项目路径：
- 生产环境服务器地址：
- 生产环境登录用户：
- 生产环境项目路径：

### 域名

- 测试环境前端域名：
- 测试环境后端域名：
- 生产环境前端域名：
- 生产环境后端域名：

### 外部文档

- 需求文档：
- 原型/设计稿：
- 接口文档：
- 测试用例：
- 运维手册：

### 账号

- 测试环境普通账号：
- 测试环境管理员账号：
- 生产环境管理员账号：

不要把真实密码、密钥、数据库连接串写进 README 或代码仓库。真实敏感信息放在 GitHub Secrets、服务器环境变量或未提交的 `.env.*` 文件中。
