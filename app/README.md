# 多人共享记账系统：最小工程

第二步仅保留可启动的React前端、FastAPI入口及依赖锁。前端复用实验二内存原型，业务数据尚未持久化；数据库、迁移及部署随实际业务需要引入。

## 启动

从仓库根安装依赖：

```bash
uv --directory app/backend sync --locked
npm --prefix app/frontend ci --ignore-scripts
```

分别在两个终端运行：

```bash
uv --directory app/backend run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

```bash
npm --prefix app/frontend run dev
```

前端：`http://127.0.0.1:5173/`，17页目录：`#/design`。API文档：`http://127.0.0.1:8000/api/docs`。`GET /api/health`仅返回进程状态；Vite将`/api`代理至本机8000端口。Ctrl+C停止对应服务。

## 开发原则与检查

- 最小实现：只增加当前功能需要的代码和依赖。
- 面向对象：领域对象封装状态、行为及不变量，应用服务协调流程。
- 组件化：基础组件、业务组件和页面职责单一，通过明确的props／回调组合。
- 解耦：领域规则独立于Web框架、界面和存储；有实际替换需求时再引入抽象。

后端检查：`uv --directory app/backend run --locked ruff check app`、`uv --directory app/backend run --locked python -m compileall -q app`；前端构建：`npm --prefix app/frontend run build`。不编写不必要测试，不做哈希检查。

第二步曾提前加入的数据库封装、迁移、部署、状态展示及分发配置均已移除，临时PostgreSQL及其缓存已清理；本步说明统一保留在此。后续领域职责与业务映射见[实验三设计](../docs/lab3/README.md)。
