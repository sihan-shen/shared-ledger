# 独立前端工程

复用实验二React原型，保留原有HashRouter路由、SDS主题和内存演示状态。默认入口已接入真实账号、账本、成员邀请／角色、支出审核和余额／线下还款API；原内存演示位于#/prototype等独立入口。真实还款页为src/pages/connected-settlement-page.tsx，#/settlement仍为原型。

```bash
npm ci --ignore-scripts
npm run dev
npm run build
```

默认访问`http://127.0.0.1:5173/`，`#/design`为17页目录。Vite将`/api`代理至本机8000端口。完整启动说明见[应用说明](../README.md)。

主题使用工程内的`src/styles/tokens/sds-theme.css`，不跨目录依赖实验二文件。shadcn来源与许可保留在`shadcn-sources.json`及`SHADCN-LICENSE.md`；第三方基础组件不计入自有业务代码量。
