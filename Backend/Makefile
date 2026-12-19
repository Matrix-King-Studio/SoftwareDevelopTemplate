# 发布与回滚调用根目录 Deploy 的统一控制器；首次使用先运行 bash ../Deploy/scripts/deploy.sh init。
deploy-test:
	bash ../Deploy/scripts/deploy.sh update test --component backend

deploy-prod:
	bash ../Deploy/scripts/deploy.sh update prod --component backend

rollback-test:
	bash ../Deploy/scripts/deploy.sh rollback test --component backend

rollback-prod:
	bash ../Deploy/scripts/deploy.sh rollback prod --component backend

# ─── 本地一键依赖(MySQL + Redis) ───
DEV_COMPOSE := docker compose -f ../Deploy/dev/compose.yml

dev-deps-up:
	$(DEV_COMPOSE) up -d

dev-deps-down:
	$(DEV_COMPOSE) down

# ─── 依赖管理(uv:依赖声明见 pyproject.toml,锁定版本见 uv.lock) ───

# 从 uv.lock 导出 requirements.txt(不含 dev 依赖),供 Dockerfile 的 pip 安装使用。
# 增删依赖(uv add / uv remove)后执行,并与 pyproject.toml、uv.lock 一起提交。
requirements:
	uv export --format requirements-txt --no-dev --no-hashes --no-emit-project -o requirements.txt

# 校验 requirements.txt 与 uv.lock 一致(CI 与发布前使用)
requirements-check:
	uv export --format requirements-txt --no-dev --no-hashes --no-emit-project --no-header | diff -u -I '^#' requirements.txt -

# 导出 OpenAPI 3 Schema 到 Backend/openapi.yaml(供前端 openapi-typescript 生成类型)
schema:
	DJANGO_SETTINGS_MODULE=Backend.settings.unittest uv run python manage.py spectacular --validate --fail-on-warn --file openapi.yaml

# 校验模型变更均已生成对应 migration 文件
migrations-check:
	DJANGO_SETTINGS_MODULE=Backend.settings.unittest uv run python manage.py makemigrations --check --dry-run

# ─── 代码质量（可手动运行，.githook/pre-push 也会调用） ───
# ruff 配置见 pyproject.toml;命令均通过 uv run 在 .venv 中执行,无需手动激活虚拟环境。

BACKEND_CHECKS := uv run python scripts/checks.py

# 全量静态检查(pre-push 调用)
lint:
	$(BACKEND_CHECKS) lint

# 全量静态检查并自动修复
lint-fix:
	uv run ruff check --fix .

# 全量格式化
format:
	uv run ruff format .

# 仅检查格式是否合规(不改文件,适合 CI)
format-check:
	uv run ruff format --check .

# Django 单元测试:固定用 unittest settings(内存 SQLite + 本地内存缓存,不碰 MySQL/Redis)
# 自动发现 Backend/apps 下的应用测试与 tests 下的通用测试。
test:
	$(BACKEND_CHECKS) test

# 单元测试 + 覆盖率(pre-push 调用):总覆盖率低于 pyproject.toml 的 fail_under 时失败
coverage:
	$(BACKEND_CHECKS) coverage

# 类型检查(pre-push 调用):mypy + django-stubs,配置见 pyproject.toml 的 [tool.mypy]
typecheck:
	$(BACKEND_CHECKS) typecheck

.PHONY: deploy-test deploy-prod rollback-test rollback-prod dev-deps-up dev-deps-down requirements requirements-check schema migrations-check lint lint-fix format format-check test coverage typecheck
