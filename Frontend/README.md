# AppTemplate 前端

前端基于 Vue 3 + TypeScript + Vite，内置 Pinia、Vue Router、Axios 请求层、Token 自动刷新、请求去重、GET 缓存、Trace ID 和基础账号页面。

前端已使用 `AppTemplate` 品牌名。开发使用 Vite 环境配置，部署使用版本绑定的公开配置；宝塔／静态目录、COS 和 Docker 复用同一份构建产物。

## 技术栈

- Vue 3 + `<script setup>` + TypeScript
- Vite 7
- Pinia
- Vue Router
- Axios
- ESLint + Prettier
- Node.js 内置测试运行器 + Vitest

## 项目标识和环境配置

- npm package：`apptemplate-frontend`
- 浏览器标题：开发 `AppTemplate (Dev)`、测试 `AppTemplate (Test)`、生产 `AppTemplate`
- API 基础地址：测试和生产默认使用 `/api`，由 Nginx 反向代理到后端

测试或生产的 API 地址在根目录 `Deploy/config/` 的环境配置中设置 `API_BASE_URL`。统一部署入口生成公开配置，详情见 [部署文档](../Deploy/README.md)。

### 2. API 地址

开发和构建环境文件：

| 文件               | 用途     | 关键变量                                     |
| ------------------ | -------- | -------------------------------------------- |
| `.env.development` | 本地开发 | `VITE_API_BASE_URL`、`VITE_PROXY_API_TARGET` |
| `.env`             | 默认构建 | `VITE_APP_TITLE`                             |
| `.env.test`        | 测试构建 | `VITE_APP_TITLE`                             |
| `.env.prod`        | 生产构建 | `VITE_APP_TITLE`                             |

开发环境通常保持：

```env
VITE_API_BASE_URL=/api
VITE_PROXY_API_TARGET=http://127.0.0.1:8000
```

这样浏览器请求 `/api/auth/login/`，Vite dev server 会代理到 `http://127.0.0.1:8000/auth/login/`。

部署环境有两种方式：

```env
# 方式一：前端直接请求后端域名
API_BASE_URL=https://api.example.com

# 方式二：保持 /api，由 Nginx 反向代理到后端
API_BASE_URL=/api
```

选方式二时，服务器必须配置 `/api` 反向代理并去掉 `/api` 前缀。`Deploy/nginx/` 提供 Docker 和宝塔模板，支持 WebSocket 和长连接。

生产入口的元信息将页面与公开配置绑定：

```html
<meta name="apptemplate-config" content="/releases/RELEASE_ID/config.json" />
<meta name="apptemplate-release" content="RELEASE_ID" />
```

```json
{
  "apiBaseUrl": "/api",
  "releaseId": "RELEASE_ID",
  "appVersion": "COMMIT_SHA"
}
```

应用先加载并校验配置，再导入 Vue 和 API 模块。普通请求与 Token 刷新统一读取该地址；配置缺失、HTTP 请求失败、JSON 无效或版本不匹配时，页面显示明确错误并停止启动。配置中只能放浏览器可见的信息，不能放服务器或云服务凭据。

构建使用相对资源路径，发布入口将资源地址改为 `/releases/RELEASE_ID/` 前缀。Vue Router 始终使用网站根路径，例如 `/signup_login`；不会因为资源前缀改变路由。版本目录中的缺失资源必须返回 404，避免返回 SPA 页面。配置 `no-store`、入口 `no-cache`、哈希资源 `immutable` 的缓存规则已包含在 Nginx 模板中；COS/CDN 也应使用相同规则。

直接运行 `vite preview` 预览原始生产 `dist` 时尚无发布配置，因此会显示缺少配置的错误。完整发布需要通过统一部署入口生成元信息和配置。

### 3. 后端接口契约

当前前端账号模块要求后端提供：

| 前端请求                        | 后端实际接口                | 说明       |
| ------------------------------- | --------------------------- | ---------- |
| `POST /api/auth/login/`         | `POST /auth/login/`         | 登录       |
| `POST /api/auth/registration/`  | `POST /auth/registration/`  | 注册       |
| `GET /api/auth/user/`           | `GET /auth/user/`           | 当前用户   |
| `POST /api/auth/logout/`        | `POST /auth/logout/`        | 登出       |
| `POST /api/auth/token/refresh/` | `POST /auth/token/refresh/` | 刷新 token |

统一响应结构：

```ts
interface ApiResponse<T> {
  code: number
  message: string
  data: T
  requestId?: string
  error?: {
    code: ErrorCode
    detail: string
    fieldErrors?: Record<string, string[]>
  }
}
```

请求层将失败响应包装为 `ApiError`。展示提示用 `message`，程序分流用 `errorCode`，表单按后端字段路径读取 `fieldErrors` 或调用 `getFieldError(field)`。

登录/注册返回：

```ts
{
  access_token: string
  refresh_token: string
  expires_in: number
  user: UserInfo
}
```

如果后端路径、字段名或认证方案变化，需要同步修改：

- `src/api/modules/account.ts`
- `src/types/auth.ts`
- `src/auth/token.ts`
- `src/auth/token-refresh.ts`
- `src/config/api.ts`

> **令牌存储安全取舍说明**：当前模板采用纯 Bearer JWT（`access_token` + `refresh_token` 存放于 `localStorage`），以统一兼容 Web SPA、跨域 API 与小程序等多端场景，并配套严格 `script-src 'self'` CSP、一次性刷新轮换、宽限并发锁与重放全端吊销机制。**若业务属于金融/政企等高敏场景**，建议将 `refresh_token` 升级为后端签发的 `HttpOnly + Secure + SameSite=Lax/Strict` Cookie（仅限 `/auth/token/refresh/` 路径携带），前端仅在内存中持有短效 `access_token`，以彻底阻断 XSS 窃取长效刷新凭证。

### 4. 页面和路由

默认路由：

- `/`：首页
- `/signup_login`：登录注册页

新项目通常需要修改：

- `src/router/index.ts`：业务路由。
- `src/views/Index.vue`：首页或工作台首页。
- `src/views/account/SignupLogin.vue`：登录注册页布局和文案。
- `src/components/account/*`：账号相关组件。
- `src/style.css`：主题变量、全局样式。

修改登录页路径时，在 `src/` 和 `tests/` 下搜索 `/signup_login`，同步更新路由守卫、页面链接和 `src/auth/token-refresh.ts` 中的登录过期跳转。

### 5. 权限和用户信息

当前用户类型在 `src/types/auth.ts`：

```ts
interface UserInfo {
  id: number
  username: string
}
```

如果后端增加组织、部门、菜单权限、按钮权限等字段，需要同步更新：

- `src/types/auth.ts`
- `src/stores/account.ts`
- 用户资料组件
- 路由守卫或权限判断逻辑

### 6. CI/CD

部署由根目录 `Deploy/` 统一管理，详见 [Deploy/README.md](../Deploy/README.md)。先运行 `bash Deploy/scripts/deploy.sh init` 为测试和生产环境选择部署方式、填写域名；之后推送 `test` 分支部署测试环境，推送 `master` 部署生产环境（`.github/workflows/Deploy.yml`）。

- 发布时执行 `npm run build -- --mode <环境>`，构建产物与 `.env.test`、`.env.prod` 的标题等配置对应。
- API 地址不写进构建产物，由部署配置 `API_BASE_URL` 生成 `releases/<发布ID>/config.json`，启动时读取；直接把 `dist` 拷到服务器打不开页面，必须经过部署控制器发布。
- 路由使用 history 模式，深层路由由 Deploy 生成的 Nginx 配置回落到 `index.html`。
- Docker 镜像使用已构建的 `Frontend/dist`，不在镜像内再次执行 npm 构建：`docker build -f Frontend/Dockerfile -t apptemplate-frontend:deployment-test .`（从仓库根目录运行）。 <!-- deploy-module:frontend-docker:line -->

## 本地开发

```shell
cd Frontend
npm install
npm run dev
```

默认开发服务由 Vite 启动。后端默认代理目标在 `.env.development` 中配置。

## 可用脚本

| 脚本                   | 说明                                                                                         |
| ---------------------- | -------------------------------------------------------------------------------------------- |
| `npm run dev`          | 启动开发服务器                                                                               |
| `npm run build`        | 类型检查 + 默认构建                                                                          |
| `npm run build:dev`    | 使用 development mode 构建                                                                   |
| `npm run build:test`   | 使用 test mode 构建                                                                          |
| `npm run build:prod`   | 使用 prod mode 构建                                                                          |
| `npm run type-check`   | TypeScript 类型检查                                                                          |
| `npm run lint`         | ESLint 检查                                                                                  |
| `npm run lint:fix`     | ESLint 自动修复                                                                              |
| `npm run format`       | Prettier 格式化                                                                              |
| `npm run format:check` | Prettier 格式检查                                                                            |
| `npm test`             | 依次执行运行时配置测试、请求工具测试和 Vitest 单元测试                                       |
| `npm run test:runtime` | 配置加载和校验（Node 22.6+，无需测试依赖）                                                   |
| `npm run test:utils`   | 请求缓存、取消、去重、认证刷新和路由守卫测试                                                 |
| `npm run test:unit`    | Vitest 单元测试                                                                              |
| `npm run test:nginx`   | Docker Nginx HTTP 集成测试（需要上面的测试镜像） <!-- deploy-module:frontend-docker:line --> |

## API 请求层与认证

请求机制集中在 `src/api/core/`，令牌管理和跨标签页同步集中在 `src/auth/`。`src/utils/` 只保留通用的消息提示和错误监控。

```text
src/
├── api/
│   ├── core/                  Request 类、拦截器、响应与错误处理
│   │   ├── request-cache.ts   GET 缓存与清理
│   │   ├── request-cancel.ts  请求去重与取消
│   │   └── request-helpers.ts 请求键、二进制数据判断与 Trace ID
│   ├── instance.ts            全局 request 实例
│   ├── modules/account.ts     账号接口
│   └── index.ts               API 出口
├── auth/
│   ├── token.ts               令牌读写与清理
│   ├── token-refresh.ts       令牌刷新与登录过期跳转
│   └── auth-sync.ts           跨标签页同步登录、登出和令牌刷新事件
├── config/api.ts              API 基础配置
├── types/                     响应、错误、认证类型
└── utils/
    ├── message.ts             消息提示
    └── error-monitor.ts       全局错误监控
```

内置能力：

- 统一响应解析。
- 统一错误包装为 `ApiError`。
- 401 自动刷新 access token。
- 并发 401 只刷新一次。
- 请求去重。
- GET 内存缓存。
- `X-Trace-Id` 注入。
- 开发环境请求日志脱敏。

新增业务模块时，在 `src/api/modules/` 下按业务域建文件，并从 `@/api/instance` 导入 `request`。

## 测试

在 `Frontend/` 下运行常规测试。

```shell
npm test
```

单独验证请求层和认证逻辑时，运行 `npm run test:utils` 和 `npm run test:unit`。前者覆盖请求键、去重、取消、缓存和 401 处理，后者还覆盖令牌刷新失败、路由守卫和登录表单。运行 `npm run test:runtime` 可单独验证配置加载顺序、版本匹配、开发回退和 API 地址校验。

<!-- deploy-module:frontend-docker:begin -->

Docker 前端的 Nginx 集成测试启动临时本地容器并自动清理，验证深层路由、缓存、资源 404、API 路径与 WebSocket 头转发、静态文件和上传文件路径。可通过 `APPTEMPLATE_NGINX_TEST_IMAGE` 指定已构建的测试镜像：

```shell
npm run test:nginx
```

<!-- deploy-module:frontend-docker:end -->

## 上线前检查清单

- `VITE_APP_TITLE` 已替换为真实项目名。
- 部署环境 `API_BASE_URL` 指向正确后端，公开配置与入口版本匹配。
- Nginx `/api` 代理规则与后端路由一致。
- 登录过期跳转路径正确。
- 首页、登录页和用户资料文案已替换。
- `npm run lint` 通过。
- `npm run format:check` 通过。
- `npm run type-check` 通过。
- `npm test` 通过。
- `npm run build:prod` 通过。
