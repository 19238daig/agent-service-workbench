# React 聊天界面

React + TypeScript + Vite，接口由现有 FastAPI 提供。模型密钥始终保存在项目根目录 `.env`，不进入浏览器。

## 日常使用

完成构建后，在项目根目录双击“启动智能客服.cmd”，或运行：

```powershell
.\.venv\Scripts\python.exe start.py --open-browser
```

访问 <http://127.0.0.1:8000/>。FastAPI 同时提供前端页面和 API，日常不需要单独启动 Node 服务。

## 修改前端

要求 Node.js 22.12 或更高版本。进入本目录：

```powershell
npm ci
npm run dev
```

Vite 开发地址以终端输出为准，默认 5173；`/api`、`/health` 会代理到 `127.0.0.1:8000`。后端需要同时运行。

改动完成后：

```powershell
npm run build
```

产物写入 `frontend/dist`，刷新聊天页面即可加载。根目录 `.venv` 和 `.env` 继续管理 Python 后端。

## 浏览器检查

```powershell
npm run build
npm run test:e2e
```

检查使用本机 Edge 的独立浏览器实例（CI 使用 Chromium，可通过 `PLAYWRIGHT_BROWSER_CHANNEL` 指定），覆盖连续对话、会话恢复、错误重试、删除确认、配置缺失、手机侧栏、可拖拽协作分栏及不同屏幕宽度。
自动化功能检查使用固定接口响应，不消耗模型额度。真实模型联调仍使用后端的 `scripts/verify_local.py --chat`。

## 文件

- `src/App.tsx`：聊天、会话列表、发送反馈、复制与删除、可拖拽协作分栏。
- `src/workspace.ts`：浏览器本地记录及恢复校验。
- `src/tokens.css`：浅色设计令牌（含玻璃材质、实底与减透明降级）。
- `src/styles.css`、`src/workflow.css`：布局、基础组件、聊天与协作面板样式。
- `src/ui/motion.ts`、`src/ui/motion.css`：Anime.js 入场/状态动效封装，遵守 `prefers-reduced-motion`。
- `src/ui/upgrade.css`：分栏拖拽柄、Recharts 图表容器、骨架屏、标题层级与响应式细化。
- `src/ui/theme.ts`：浅色单主题与主题色同步。
- `src/product/OrdersOverview.tsx`：订单总览（消费趋势 Recharts 柱状图、退款资格）。
- `src/product/AdminOverview.tsx`：运营总览（Recharts 趋势/环形图、风险与动态）。
- `src/product/SelfServicePage.tsx`：售后自助处理（工作台内页面 `#/self-service`，保留侧栏）。
- `src/product/MemoryPage.tsx`：记忆与偏好（工作台内页面 `#/memory`）。
- `vite.config.ts`：开发代理和构建配置。
- `e2e/chat.spec.ts`：浏览器中的业务交互检查。
- `e2e/resizable.spec.ts`：协作分栏拖拽、方向键调整、布局持久化与视口无溢出。
- `e2e/overview.spec.ts`：运营总览、角色准入和移动端无横向溢出检查。

## 视觉系统

界面采用浅色企业工作台体系：冷调浅灰蓝画布 + 白色玻璃面板（≥90% 白）+ 靛蓝品牌主色，并辅以桃/黄绿/粉紫/青蓝粉彩渐变卡片、胶囊分段导航与真实数据 sparkline。模块样式集中在 `tokens.css`、`styles.css`、`workflow.css`、`product/product.css`、`auth.css` 与 `ui/upgrade.css`，支持减透明、强制色与低动效降级。

- 管理员登录后，侧栏「管理控制台」可进入 `#/overview` 运营总览。
- 界面为浅色单主题；`prefers-reduced-motion` 下入场与过渡动效关闭。
- 欢迎页、常用咨询、管理面板使用 Anime.js 轻量入场；趋势图、数字指标和 Agent 健康度带入场动效。
- 工单、知识管理、运行观测共用同一套后台卡片、分段标签、表格和状态徽标。

`scripts/visual-check.mjs` 提供固定接口数据的多尺寸布局 / 对比度检查，`scripts/real-check.mjs` 使用本机管理员账号验证真实数据页面；两者都不输出账号密码。

在线后端使用 PostgreSQL 产品历史和持久化图检查点；`src/history.ts` 映射服务器消息与恢复状态。刷新或清空浏览器缓存后仍可取回本人会话；中断时点击“恢复上轮处理”，不重新添加用户消息。旧图版本继续发送时建立新会话；服务器无旧正文时保留并标注浏览器旧缓存。详见 [第十步实施记录](../docs/implementation-history/10-conversations.md)。


## 协作过程面板

四 Agent 职责和执行路径已接入真实节点事件。宽屏常驻右侧（可拖拽或方向键调整宽度并记住布局），窄屏点击“协作过程”打开。
`src/workflow.ts` 解析 SSE，`WorkflowPanel.tsx` 展示路由与结构化结果，执行记录随每条回复保存。
失败请求保留已发生的节点；旧版本 JSON 服务可兼容，但不模拟执行进度。
`e2e/workflow.spec.ts` 通过真实分段 HTTP 响应检查中间状态、未调用分支、历史恢复和中断。
后端接口与事件约定见 [编排说明](../docs/agent-orchestration.md#聊天界面的实时协作过程)。


`e2e/persistence.spec.ts` 覆盖服务器历史恢复、显式恢复不重复提问、旧图版本和本地旧缓存。`verify-conversations-browser.mjs` 为本机已建立验收会话提供实际 Edge 页面检查，不调用模型。
