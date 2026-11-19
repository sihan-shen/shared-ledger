# 独立前端工程

基于实验二 SDS 主题与 shadcn 基础组件构建的独立 React 前端，已移除原演示原型与静态假数据，全部路由均接入真实后端 API。

```bash
npm ci --ignore-scripts
npm run dev
npm run build
```

默认访问 `http://127.0.0.1:5173/`，Vite 将 `/api` 代理至本机 `8000` 端口；完整初始化与启动顺序见 [应用说明](../README.md)。

- 路由入口位于 `src/App.tsx`，页面协调在 `src/pages/`，展示组件在 `src/components/domain/`。
- HTTP 客户端与契约类型在 `src/api/ledger-api.ts`；待确认幂等命令暂存（含对旧版 `sessionStorage` 格式的兼容恢复）及异步加载钩子位于 `src/state/`；金额计算、日期校验与通用格式化位于 `src/lib/`。
- 主题使用工程内的 `src/styles/tokens/sds-theme.css`，不跨目录依赖实验二文件。shadcn 来源与许可保留在 `shadcn-sources.json` 及 `SHADCN-LICENSE.md`，第三方基础组件不计入自有业务代码量。
