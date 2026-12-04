# LangcogLab

LangcogLab 是一个面向语言与认知探索的前后端分离项目。当前代码提供 Django REST 后端、Vue 3 前端、账号注册/登录、JWT 认证、CI/CD 工作流和基础部署配置。

项目标识已统一为 `LangcogLab` / `langcoglab`。运行前仍需按实际环境配置 MySQL、Redis、域名、密钥和部署 secrets；仓库只保存示例配置，不保存真实凭据。

## 项目配置

| 项目 | 当前值 |
| --- | --- |
| 应用名称 | `LangcogLab` |
| Docker namespace | `langcoglab` |
| 前端 package | `langcoglab-frontend` |
| 数据库 | `langcoglab_dev` / `langcoglab_test` / `langcoglab_prod` |
| 后端端口 | 测试 `18080`，生产 `8000` |
| 浏览器 API 地址 | 每个环境独立配置 `/api` 或独立 API 域名，发布时注入 |

### 本地和部署环境

- 本地开发的 MySQL、Redis 默认地址为 `127.0.0.1`；数据库账号和 Django 密钥需在 `Backend/.env.dev` 中设置。
- 测试和生产的部署参数分别放在未提交的 `Deploy/config/test.env`、`Deploy/config/prod.env`，可从同目录的 `.env.example` 模板复制。后端私密配置放在服务器 `DEPLOY_ROOT/backend.env`，参考 `Backend/.env.test.example`、`Backend/.env.prod.example`；示例中的 `CHANGE_ME` 需替换为实际值。
- 不要提交真实 `.env.*` 文件、密码、密钥或连接串。
- 后端详细配置见 [Backend/README.md](Backend/README.md)，前端配置见 [Frontend/README.md](Frontend/README.md)。

### 分支和 CI/CD

统一的 [Deploy 工作流](.github/workflows/Deploy.yml) 在推送到 `test` / `master` 时分别更新测试和生产环境，并支持手动选择环境、组件以及历史版本。工作流和本地命令调用同一个部署控制器，前端按环境选择宝塔／服务器静态目录、COS 或 Docker；后端固定 Docker，MySQL 和 Redis 分别可选外部服务或 Docker。

部署前需要配置以下 GitHub Secrets，并核对目标服务器的 SSH 主机指纹：

- `ALI_DOCKER_USERNAME` / `ALI_DOCKER_PASSWORD`
- `TEST_SSH_PRIVATE_KEY` / `TEST_REMOTE_HOST` / `TEST_REMOTE_USER` / `TEST_DEPLOY_TARGET`
- `PROD_SSH_PRIVATE_KEY` / `PROD_REMOTE_HOST` / `PROD_REMOTE_USER` / `PROD_DEPLOY_TARGET`
- `TEST_SSH_KNOWN_HOSTS` / `PROD_SSH_KNOWN_HOSTS`

前端模式、API 地址、镜像仓库和站点路径通过 `TEST_` / `PROD_` 前缀的 Variables 配置；COS 模式另需对应凭据。镜像按发布版本构建并记录不可变 digest。发布失败自动恢复此前应用版本，数据库数据和持久化文件持续保留。

本地可先预览配置，再更新或回滚：

```bash
cp Deploy/config/test.env.example Deploy/config/test.env
bash Deploy/scripts/deploy.sh plan test
bash Deploy/scripts/deploy.sh update test --component all
bash Deploy/scripts/deploy.sh rollback test --component all
```

完整配置、三种前端方案、数据库迁移边界和旧环境迁移步骤见 [Deploy/README.md](Deploy/README.md)。

## 快速开始

### 仓库初始化

首次 clone 后，请先在仓库根目录执行：

```bash
sh scripts/bootstrap.sh
```

这个脚本会完成两件事：

- 安装仓库级 Git hooks，把当前仓库的 `core.hooksPath` 指向 `.husky`
- 输出 Frontend、Backend 的后续依赖安装命令

说明：

- Git hooks 文件本体位于仓库根目录 `.husky/`
- 安装结果写入当前仓库的 `.git/config`，不会影响全局配置
- 如果需要为 Git hooks 固定 Python 解释器，可在 `.git-hooks.config.local` 中设置 `HOOKS_PYTHON`

### Git Hooks

本项目配置了以下 Git hooks，帮助保证代码质量：

- **pre-commit**：增量 lint、format、type-check（仅检查暂存文件）
- **commit-msg**：校验提交信息格式（Conventional Commits + 中文主题 + 必填 scope）
- **pre-push**：全量构建、lint、单元测试（推送前最后一道门禁）
- **post-merge**：合并后自动提示依赖同步（可选自动执行）
- **pre-rebase**：禁止在受保护分支（master/test/release/*）上直接 rebase

提交信息格式要求：

```bash
<type>(<scope>): <subject>
```

- `type`: feat/fix/docs/style/refactor/perf/test/chore
- `scope`: 必填，表示影响范围（如 account、api、auth）
- `subject`: 必须包含中文，不能带正文或尾签

示例：

```bash
git commit -m "feat(account): 新增用户注册接口"
git commit -m "fix(auth): 修复 token 刷新逻辑"
git commit -m "docs(readme): 更新快速开始说明"
```

如需临时禁用某个 hook，可在 `.git-hooks.config.local` 中设置：

```bash
# 临时禁用 pre-push（跳过构建和测试，加快推送速度）
HOOKS_PRE_PUSH=0

# 或者完全禁用所有 hooks
HOOKS_ENABLED=0
```

## 本地启动

### 后端

后端使用 [uv](https://docs.astral.sh/uv/) 管理 Python 版本、虚拟环境和依赖，详见 [Backend/README.md](Backend/README.md#本地开发)。

```shell
cd Backend
uv sync
uv run python manage.py makemigrations
uv run python manage.py migrate
uv run python manage.py createsuperuser
uv run python manage.py runserver
```

后端 `dev` 环境也使用 MySQL 和 Redis。启动前需要确保本机或远程 MySQL、Redis 可访问，并配置 `Backend/.env.dev`。

### 前端

```shell
cd Frontend
npm install
npm run dev
```

开发环境默认通过 `/api` 代理到 `http://127.0.0.1:8000`。

## 质量检查

后端：

```shell
cd Backend
make lint
make format-check
make test
uv run python manage.py check --settings=Backend.settings.dev
uv run python manage.py check --settings=Backend.settings.test
uv run python manage.py check --settings=Backend.settings.prod
```

前端：

```shell
cd Frontend
npm run lint
npm run format:check
npm run type-check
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
