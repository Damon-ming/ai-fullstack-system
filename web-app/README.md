# web-app

React 前端 —— 知识库 AI 问答 SPA，与 app-server 通过加密协议通信。
架构分层、模块职责与 UI 规范见本文；服务端接口与加密协议见 [app-server README](../app-server/README.md)。

## 开发指南

```bash
cd web-app
pnpm install
pnpm dev          # 开发服务器
pnpm build        # 生产构建
```

## 前端架构设计

### 依赖层次

```
app → features → {ui-common, data-layer(可选), biz-common, store, i18n} → core
```

- **biz-common** 是项目所有公共业务逻辑的封装模块
- **data-layer** 是可选中间层：提供 TanStack Query 的 queryFactory 和 DataApiResponse 统一解包。需要 Query 缓存/解包的模块走 data-layer，不需要的（如 encryption）直接走 biz-common-net-api
- **features 之间通过 api/ 层互相依赖**，不能直接 import 其他 feature 的具体实现
- **biz-common 内部同级子模块可以按职责单向依赖**，例如 `net → storage`；biz-common 与 i18n、store 之间仍保持模块边界
- **data-layer → biz-common/net-api** 是唯一的跨组例外：data-layer 的职责是对 netClient 进行 Query 解包封装，因此依赖 `@ming/biz-common-net-api` 获取 `netClient` 和 `BizResult` 类型。这是组合关系，非业务耦合
- 所有网络调用必须走 **biz-common/net-api** 或 **data-layer**（app、features 均适用）
- **除网络模块外，app 和 features 可以直接调用 biz-common 和 core 模块**
- **app 和 features 可以直接依赖 ui-common**；ui-common 只提供跨 feature 的展示组件，不包含业务能力
- **core 层可被任意层直接依赖**（纯技术能力，与业务无关）
- 避免循环依赖

### 模块职责

#### features 三层分离

| 层 | 职责 | 禁止 |
|----|------|------|
| **api/** | 网络请求（dataApi / netClient）、打印日志、LocalStorage 读写、返回原始 DataApiResponse | 业务逻辑、数据转换、字段映射、响应解包 |
| **hook/** | 业务逻辑、数据转换、状态管理、编排 api 层 | 直调 `@ming/data-layer` 或 `@ming/biz-common-net-*`、UI 渲染 |
| **ui/** | 纯页面展示 | 业务逻辑、数据转换、格式化计算 |

#### api/ 层细则

- 网络请求和持久化（LocalStorage）的原始入口，每个 feature 的 api/ 仅包含**本模块**的网络请求和存储原语 re-export，不引用其他 feature 的 `-api`
- 网络请求只能通过 `@ming/data-layer` 和 `@ming/biz-common-net-api` 进行
- api/ 层只做 **原始读写（透传）**：
  - 网络：发请求，返回原始 `DataApiResponse`，不解包、不转换、不做业务判断
  - 存储：re-export 存储原语（如 `getSessionContext`），不附加任何逻辑
- **禁止在 api/ 层做业务编排**——不含条件判断、不含"有缓存就跳过"、不含"失败了怎么办"
- `request` / `response` 为请求服务端的入参/出参或本地存储的 bean

#### hook/ 层细则

- **所有涉及存储读写的业务决策都在 hook/ 层**：何时读缓存、何时调 API、何时写缓存、失败如何处理
- **hook/ 层可包含 UI 相关的业务逻辑和展示工具函数**：消息格式化、时间格式化、traceId 截断等供 UI 直接渲染的函数，放在 hook/ 层而非 ui/ 层。ui/ 层只做 JSX 渲染和样式绑定
- 同模块下 ui 与 hook 之间的通讯类型（非网络请求）放在 `hook/types.ts`
- 通过 api/ 层提供的接口调用网络请求和持久化，不直接依赖存储实现（如 `@ming/biz-common-storage`）
- **hook/ 层是跨模块业务调用的唯一发起层**——通过 `@ming/feature-x-api` 获取其他模块的业务能力（hooks / 函数）；不直接 import `@ming/biz-common-net-api` 或 `@ming/data-layer`，需要的工具函数由本模块的 `api/` 层 re-export（如 `isFailure`、`EncryptionSession`），hook/ 层从 `../api` 获取，保持 api/hook 边界完整

#### ui/ 层细则

- 可直接读取 **i18n**（`t` 函数），无需通过 hook 层
- **store 的读取必须通过 hook/ 层**：store selector 可能包含业务派生逻辑（computed、derived state），且 store API 可能变更；hook/ 层封装 store 订阅，ui/ 层只消费 hook 返回的数据和 action，不直接 import store
- 可直接导入其他模块 `-api` 暴露的**纯展示组件**进行页面组合（如 `ChatChatroom`、`ChatDrawer` 等无业务逻辑的 UI 组件）
- **跨模块业务能力**（hooks / 函数）通过 hook 层透传获得，ui/ 层不直接调用其他模块 `-api` 中的业务逻辑

#### ui-common 公共展示层

- `ui-common` 位于 `web-app/src/packages/ui-common`，包名为 `@ming/ui-common`
- 只放跨 feature 可复用的视觉原语，例如 `Dialog`、`Button`、`TextField`、`Icon` 和动效样式
- `ui-common` 不得依赖 feature、hook、store、API、i18n 或 biz-common；组件通过 props 接收文案、状态和回调
- 领域 UI（如聊天消息、历史记录、语料树）留在各自 feature 的 `ui/`，不要为了复用而搬入 ui-common
- 设计 token 和基础动效由 ui-common 样式集中维护，feature 可以组合组件并传入少量布局 className

### 跨模块通信

#### 跨模块调用链路

```
ui/ → hook/ → {module}-api/ → 目标模块
```

核心原则：**api/ 层是"能力原子"（能做什么），hook/ 层是"业务编排"（什么时候做、做了之后怎么办）。**

- 跨模块**业务能力调用**（hooks / 函数）必须通过 **模块 -api** 层进行，在 **hook/** 层发起，不直接在 UI 层发起
- **不能**直接依赖另一个 feature 模块的具体实现；复用其他模块的页面也必须通过该模块的 `-api` 层暴露
- `-api` 是纯透通讯道，**不做任何业务逻辑处理**，只透传具体模块的能力。透传方式可以是 `re-export`（`export { fn } from`）或**签名一致的薄包装**（`export const fn = (...args) => origFn(...args)`），两者等价
- UI 层可以直接导入其他模块 `-api` 暴露的**纯展示组件**（无业务逻辑）进行页面组合，不视为跨模块业务调用

#### 模块间信息通信 — 通过 store 订阅通知

- 所有模块间的 **UI 状态同步**（当前选中的会话、弹窗开关、上传进度等）都通过 `@ming/store` 模块
- store 是**推模式**的跨模块通信渠道：模块 A 更新 store → 模块 B/C 通过订阅自动收到通知
- store 与 `-api` 是互补关系：`-api` 用于**拉模式**的业务能力调用（"帮我做某事"），store 用于**推模式**的状态广播（"某个状态变了"）

### 目录规范

```
features/{module}/
├── src/
│   ├── api/                # 纯透传：网络请求 + 存储原语 re-export（按需）
│   │   ├── index.ts
│   │   ├── {module}.api.ts
│   │   ├── types/          # request / response / bean
│   │   └── {module}-query.ts  # query/mutation hooks (queryFactory 在此)
│   ├── hook/               # 业务编排：状态管理 + 存储决策 + 数据转换（必须）
│   │   ├── index.ts
│   │   ├── {Module}Hook.ts
│   │   └── types.ts        # 模块内部 UI↔Hook 通讯类型
│   ├── ui/                 # 纯展示（按需）
│   │   ├── index.ts
│   │   └── {Module}.tsx
│   └── locales/            # 多语言词条（按需）
│       ├── en.json
│       └── zh.json
```

```
features/{module}-api/      # 跨模块通信中间件
└── src/
    ├── index.ts
    └── api/
        └── {module}-api.api.ts  # 纯透传（re-export 或签名一致的薄包装）
```

```
web-app/src/packages/ui-common/
├── package.json
└── src/
    ├── index.ts
    ├── styles.css
    └── ui/                   # 通用展示原语，不承载业务状态
```

> **按需原则**：`api/` 和 `ui/` 目录根据模块实际职责决定是否创建。
> - **无 api/**：模块无网络请求或持久化需求，数据全部来自其他模块（如 `chat` 作为主页面仅编排其他 feature，hook/ 层通过跨模块 `-api` 获取能力）。
> - **无 ui/**：模块无独立页面，UI 由其他模块组合消费（如 `upload`、`encryption`、`history` 的组件被 `chat-drawer` 组合使用）。

## 公共能力归属

#### 基础能力模块（core）

纯技术能力，与业务无关，可被任意层直接调用，无需通过中间层。核心原则是只跟技术有关，不包含任何业务逻辑：

core 层没有聚合包，按子包直接引用：

- `@ming/core-log` — 日志
- `@ming/core-encryption` — 加密原语
- `@ming/core-util` — 通用工具
- `@ming/core-network` — 网络基础
- `@ming/core-storage` — 存储基础能力

#### 公共展示模块

- `@ming/ui-common` — 跨 feature 的通用展示组件、图标和基础动效；不包含业务状态与 API 调用

#### 公共业务模块

业务相关的公共封装，供 features 和 app 层复用：

- `@ming/biz-common` — 公共业务逻辑
  - `@ming/biz-common-net-api` — 网络公共业务对外调用的 api 模块
  - `@ming/biz-common-storage` — 存储抽象层
  - `@ming/biz-common-net` — 网络请求客户端
  - `@ming/biz-common-debug` — 调试工具
- `@ming/data-layer` — HTTP 客户端 + TanStack QueryFactory
- `@ming/store` — 全局状态管理
- `@ming/i18n` — 国际化

## UI 设计规范

### 视觉基础

- 全站使用统一的 slate 中性色、蓝色主操作色、rose 错误色；圆角、边框、阴影和动效基础样式集中在 `@ming/ui-common`。
- 页面优先使用舒适留白：表单字段之间约 `20px`，卡片内部约 `24–32px`，同组控件间距约 `8–12px`；小屏适当收紧并保证内容不横向溢出。
- 内容层级通过字号、字重、间距和轻量边框表达，避免同一视图里堆叠多层强阴影或过多强调色。
- 图标统一使用 `@ming/ui-common` 的线性 SVG `Icon`；避免 emoji、字符画或混用不同风格的图标。

### 组件与交互

- 跨 feature 的通用弹窗、按钮、输入框使用 `Dialog`、`Button`、`TextField` 等公共组件；组件文案由 feature 的 i18n 提供，通用组件不写业务词条。
- 按钮使用语义化 `button` 和明确的 `primary`、`secondary`、`danger`、`ghost` 变体；所有交互控件需有 hover、focus-visible、disabled 状态。
- 表单使用语义化 `label`、可见错误提示和清晰的键盘焦点状态；弹窗使用 `role`、`aria-modal`、标题关联和背景点击关闭（适用时）。
- 动效用于表达打开、聚焦和状态变化，时长保持轻量；遵守 `prefers-reduced-motion`，避免影响操作与阅读。
- 通用组件只处理展示和无障碍结构；数据读取、业务判断、提交、关闭策略等仍由 feature hook 或调用方控制。

### 复用边界

- 同一视觉模式被多个 feature 使用且语义一致时，再抽入 ui-common；单 feature 的领域组件保留在 feature 内。
- 抽取时提供小而清楚的 props API，不把整段业务 JSX 或可变 className 组合器变成通用组件。
