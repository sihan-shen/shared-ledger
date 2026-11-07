# 多人共享记账系统：最小工程

第二步保持可启动的React前端、FastAPI入口及依赖锁。第三步在`backend/app/domain/`实现分配守恒、收支版本和账本／成员／分类规则，`backend/app/application/transactions.py`协调当前权限校验与领域命令。前端保留内存演示，已修复录入校验和录入人自审判断，展示组件通过props／回调组合；尚未接入后端业务API。第四步新增PostgreSQL存储适配，保存草稿／编辑／提交／撤回／驳回及同事务审计；前端仍未连接这部分后端业务。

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

应用服务每次通过注入的加载函数读取可信账本快照，不缓存审核权；操作者账号须由未来认证入口解析。`storage/transactions.py`的`PostgresTransactions`在单次连接事务内加载并锁定账本、重查权限、校验修订号，保存版本／分配及审计，失败整体回滚。尚未接入登录、业务API、当前生效版本指针或正式预算／余额更新，不能把局部审核状态转换视为完整业务审核。

## PostgreSQL持久化（第四步）

仅新增实际使用的`psycopg[binary]`驱动，直接参数化SQL，不引入ORM或迁移框架。`storage/repository.py`负责关系数据映射；`storage/transactions.py`组合现有应用服务与事务；领域对象不导入数据库驱动。初始SQL只建立当前命令需要的表，不生成其余目标模型的空表。

准备一个专用PostgreSQL数据库后，从仓库根执行：

```bash
export DATABASE_URL="host=你的数据库地址 dbname=专用数据库 user=你的数据库用户"
uv --directory app/backend run --locked python -m app.storage
```

连接凭据由本机环境或PostgreSQL凭据文件提供，不写入仓库。初始化在事务锁下应用`storage/001_initial.sql`并记录结构版本1，重复调用不会清空数据；它不是通用迁移工具。

当前工作区已准备忽略目录中的本机PostgreSQL 18.6（二进制位于`.cache/postgresql-runtime/`，数据位于`.cache/postgresql/data/`），验证后已停止。需使用时，在一个终端从仓库根运行：

```bash
task_pg="$PWD/.cache/postgresql"
.cache/postgresql-runtime/usr/bin/postgres -D "$task_pg/data" -k "$task_pg/socket" -h '' -p 55432
```

此实例仅监听权限受限的Unix套接字，以本机sihan身份认证。另一个终端可设置：

```bash
export DATABASE_URL="host='$PWD/.cache/postgresql/socket' port=55432 user=sihan dbname=ledger_dev"
uv --directory app/backend run --locked python -m app.storage
```

本机二进制与数据不随代码提交，其他环境自行准备PostgreSQL。`ledger_dev`只有初始结构，没有示例业务记录。表中的账本、成员、角色及分类须由后续可信开通流程建立，当前没有公开种子接口。

持久化命令由`PostgresTransactions(dsn)`提供`create_draft`、`edit`、`submit`、`withdraw`、`reject`；修改命令必须传原`expected_revision`，冲突抛出`RevisionConflict`。操作者ID须由未来认证层取得；所有后续账本写操作也须先锁同一账本行。此层未提供完整审核通过；SQL拒绝保存APPROVED，待生效版本、审计与账务联动齐备后再扩展。请求幂等回执、会话认证、查询授权及业务API尚未实现。

本批实际核对了PostgreSQL读写、双连接撤回／驳回竞争、审计失败时版本和分配一起回滚，以及数据库重启后数据保留。未执行前端重复构建、全面并发或性能验收，没有新增测试文件。

## 开发原则与检查

- 最小实现：只增加当前功能需要的代码和依赖。
- 面向对象：领域对象封装状态、行为及不变量，应用服务协调流程。
- 组件化：基础组件、业务组件和页面职责单一，通过明确的props／回调组合。
- 解耦：领域规则独立于Web框架、界面和存储；有实际替换需求时再引入抽象。

后端检查：`uv --directory app/backend run --locked ruff check app`、`uv --directory app/backend run --locked python -m compileall -q app`；前端构建：`npm --prefix app/frontend run build`。不编写不必要测试，不做哈希检查。

第二步曾提前加入的数据库封装、迁移、部署、状态展示及分发配置均已移除，当时的临时PostgreSQL及其缓存已清理；第四步因真实持久化需要重新准备上述本机实例。本步说明统一保留在此。后续领域职责与业务映射见[实验三设计](../docs/lab3/README.md)。
