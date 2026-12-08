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

检查使用本机 Edge 的独立浏览器实例，覆盖连续对话、会话恢复、错误重试、删除确认、配置缺失、手机侧栏及不同屏幕宽度。
自动化功能检查使用固定接口响应，不消耗模型额度。真实模型联调仍使用后端的 `scripts/verify_local.py --chat`。

## 文件

- `src/App.tsx`：聊天、会话列表、发送反馈、复制与删除。
- `src/workspace.ts`：浏览器本地记录及恢复校验。
- `src/styles.css`：布局与基础组件。
- `src/theme.css`：深松绿 + 暖白视觉令牌、暗色主题、滚动显现与页面覆盖样式。
- `src/ui/reveal.ts`：IntersectionObserver 滚动显现，异步渲染的卡片也会被观察。
- `src/ui/theme.ts`：浅色 / 深色主题持久化与主题色同步。
- `src/product/AdminOverview.tsx`：管理控制台「运营总览」仪表盘。
- `vite.config.ts`：开发代理和构建配置。
- `e2e/chat.spec.ts`：浏览器中的业务交互检查。
- `e2e/overview.spec.ts`：运营总览、角色准入和移动端无横向溢出检查。

## 视觉系统与管理控制台

界面采用「深松绿 + 暖白」体系：侧栏为暖米色，内容区为暖白，深色只用于欢迎横幅、登录介绍和运营总览首屏。`theme.css` 统一了圆角、阴影、字体层级、状态色和动效曲线；低动效偏好下会自动关闭位移与滚动动画。

- 管理员登录后，侧栏「管理控制台」可进入 `#/overview` 运营总览。
- 顶栏主题按钮位于侧栏底部，可在浅色与深色间切换；选择会写入 `localStorage`。
- 欢迎页、常用咨询、管理面板使用滚动显现；趋势图、数字指标和 Agent 健康度带入场动效。
- 工单、知识管理、运行观测共用同一套后台卡片、分段标签、表格和状态徽标。

`scripts/visual-check.mjs` 提供固定接口数据的多尺寸布局 / 对比度检查，`scripts/real-check.mjs` 使用本机管理员账号验证真实数据页面；两者都不输出账号密码。

在线后端使用 PostgreSQL 产品历史和持久化图检查点；`src/history.ts` 映射服务器消息与恢复状态。刷新或清空浏览器缓存后仍可取回本人会话；中断时点击“恢复上轮处理”，不重新添加用户消息。旧图版本继续发送时建立新会话；服务器无旧正文时保留并标注浏览器旧缓存。详见 [第十步实施记录](../docs/implementation-history/10-conversations.md)。


## 协作过程面板

四 Agent 职责和执行路径已接入真实节点事件。宽屏常驻右侧，窄屏点击“协作过程”打开。
`src/workflow.ts` 解析 SSE，`WorkflowPanel.tsx` 展示路由与结构化结果，执行记录随每条回复保存。
失败请求保留已发生的节点；旧版本 JSON 服务可兼容，但不模拟执行进度。
`e2e/workflow.spec.ts` 通过真实分段 HTTP 响应检查中间状态、未调用分支、历史恢复和中断。
后端接口与事件约定见 [编排说明](../docs/agent-orchestration.md#聊天界面的实时协作过程)。


`e2e/persistence.spec.ts` 覆盖服务器历史恢复、显式恢复不重复提问、旧图版本和本地旧缓存。`verify-conversations-browser.mjs` 为本机已建立验收会话提供实际 Edge 页面检查，不调用模型。
