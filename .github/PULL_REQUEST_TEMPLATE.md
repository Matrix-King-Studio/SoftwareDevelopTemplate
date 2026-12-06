## 变更说明

- 简述本次 PR 解决的问题或新增的能力：

## 自查清单

- [ ] **本地质量门禁**：后端通过 `make lint format-check typecheck coverage migrations-check requirements-check`；前端通过 `npm run lint format:check type-check test build`；部署脚本变更通过 `Deploy/tests`
- [ ] **契约同步**：若变更后端 API / 错误码，已重新生成 `Backend/openapi.yaml` 与 `Frontend/src/types/openapi.generated.ts`
- [ ] **零停机迁移**：若包含破坏性数据库迁移（删列/改名/收紧约束），已按 Expand-Contract 拆分并确认回滚安全
- [ ] **安全核查**：无硬编码密钥或真实 `.env.*` 凭据提交；新增接口已确认认证、权限、限流与输入校验
