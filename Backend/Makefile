# 发布与回滚调用根目录 Deploy 的统一控制器；首次使用先运行 bash ../Deploy/scripts/deploy.sh init。
deploy-test:
	bash ../Deploy/scripts/deploy.sh update test --component backend

deploy-prod:
	bash ../Deploy/scripts/deploy.sh update prod --component backend

rollback-test:
	bash ../Deploy/scripts/deploy.sh rollback test --component backend

rollback-prod:
	bash ../Deploy/scripts/deploy.sh rollback prod --component backend

# ─── 依赖管理(uv:依赖声明见 pyproject.toml,锁定版本见 uv.lock) ───

# 从 uv.lock 导出 requirements.txt(不含 dev 依赖),供 Dockerfile 的 pip 安装使用。
# 增删依赖(uv add / uv remove)后执行,并与 pyproject.toml、uv.lock 一起提交。
requirements:
	uv export --format requirements-txt --no-dev --no-hashes --no-emit-project -o requirements.txt

# ─── 代码质量(被 .husky/ 的 git hooks 调用,也可手动执行) ───
# ruff 配置见 pyproject.toml;命令均通过 uv run 在 .venv 中执行,无需手动激活虚拟环境。

# 全量静态检查(pre-push 调用)
lint:
	uv run ruff check .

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
# 指向 Backend/apps 目录做 discovery:覆盖该目录下所有 app 的 tests,新增 app 无需改命令。
test:
	DJANGO_SETTINGS_MODULE=Backend.settings.unittest uv run python manage.py test Backend/apps

# 单元测试 + 覆盖率(pre-push 调用):总覆盖率低于 pyproject.toml 的 fail_under 时失败
coverage:
	DJANGO_SETTINGS_MODULE=Backend.settings.unittest uv run coverage run manage.py test Backend/apps
	uv run coverage report

# 类型检查(pre-push 调用):mypy + django-stubs,配置见 pyproject.toml 的 [tool.mypy]
typecheck:
	uv run mypy

.PHONY: deploy-test deploy-prod rollback-test rollback-prod requirements lint lint-fix format format-check test coverage typecheck
