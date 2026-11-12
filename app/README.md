# 多人共享记账系统：最小工程

React前端已接通真实登录、会话恢复、改密入口及账本创建／列表／详情，展示组件通过props／回调组合；原内存演示保留在独立入口。FastAPI后端已提供账号认证及账本创建／列表／详情；PostgreSQL另支持首次收支草稿／编辑／提交／撤回／驳回的内部命令与同事务审计，收支HTTP尚未开放。领域对象、认证规则、SQL映射及HTTP适配分别承担职责。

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

前端：`http://127.0.0.1:5173/`，默认进入真实业务；原型首页：`#/prototype`，17页原型目录：`#/design`。API文档：`http://127.0.0.1:8000/api/docs`。`GET /api/health`仅返回进程状态；Vite将`/api`代理至本机8000端口。Ctrl+C停止对应服务。

应用服务每次通过注入的加载函数读取可信账本快照，不缓存审核权；操作者账号须由认证会话解析；当前收支存储尚未开放HTTP入口。`storage/transactions.py`的`PostgresTransactions`在单次连接事务内加载并锁定账本、重查权限、校验修订号，保存版本／分配及审计，失败整体回滚。收支API、当前生效版本指针及正式预算／余额更新尚未接入，不能把局部审核状态转换视为完整业务审核。

## PostgreSQL持久化（第四步）

仅新增实际使用的`psycopg[binary]`驱动，直接参数化SQL，不引入ORM或迁移框架。`storage/repository.py`负责关系数据映射；`storage/transactions.py`组合现有应用服务与事务；领域对象不导入数据库驱动。初始SQL只建立当前命令需要的表，不生成其余目标模型的空表。

准备一个专用PostgreSQL数据库后，从仓库根执行：

```bash
export DATABASE_URL="host=你的数据库地址 dbname=专用数据库 user=你的数据库用户"
uv --directory app/backend run --locked python -m app.storage
```

连接凭据由本机环境或PostgreSQL凭据文件提供，不写入仓库。初始化在事务锁下应用`storage/001_initial.sql`并顺序记录结构版本1、2、3，重复调用不会清空数据；版本2新增账号／会话，版本3新增账本元信息及创建回执；已应用的旧SQL文件保持原样。它不是通用迁移工具。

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

本机二进制与数据不随代码提交，其他环境自行准备PostgreSQL。`ledger_dev`只有初始结构，没有示例业务记录。账号由可信本机流程开通；账本、首次成员／角色及初始分类由已认证的建账接口建立，当前没有公开种子接口。

持久化命令由`PostgresTransactions(dsn)`提供`create_draft`、`edit`、`submit`、`withdraw`、`reject`；修改命令必须传原`expected_revision`，冲突抛出`RevisionConflict`。操作者ID须由认证会话取得；所有后续账本写操作也须先锁同一账本行。此层未提供完整审核通过；SQL拒绝保存APPROVED，待生效版本、审计与账务联动齐备后再扩展。收支请求幂等回执、账务查询授权及收支业务API尚未实现；认证已有独立入口，尚未与收支调用贯通。

本批实际核对了PostgreSQL读写、双连接撤回／驳回竞争、审计失败时版本和分配一起回滚，以及数据库重启后数据保留。未执行前端重复构建、全面并发或性能验收，没有新增测试文件。

## 账号与认证（后续最小批次）

先启动PostgreSQL并按上一节设置`DATABASE_URL`、执行结构初始化，再由具备本机数据库访问权的维护人员按已核验名单开通账号：

```bash
uv --directory app/backend run --locked python -m app.provision_account
```

命令交互录入账号、显示名称、登记领用人及本人交付渠道，临时密码输入不回显、需重复确认，不接收命令行密码，也不会自动发送凭据。账号区分大小写；当前密码策略为8～128字。维护人员须通过本人登记渠道单独交付，不提供公开注册。开通及账号操作单独留审计，不把密码、派生值、Cookie或交付渠道放进API返回／普通审计。

设置连接后重新启动API，环境变量须在启动进程前设置：

```bash
export APP_ORIGIN="http://127.0.0.1:5173"
uv --directory app/backend run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000
```

`DATABASE_URL`未设置时健康接口仍可用，认证接口返回503。`APP_ORIGIN`是允许写请求的精确来源，默认如上；直接从8000端口Swagger尝试时须将其改为`http://127.0.0.1:8000`再启动。HTTPS部署设置对应HTTPS来源，Cookie随之启用Secure；当前本地开发使用HTTP。

| 端点 | 当前行为 |
| --- | --- |
| `POST /api/auth/login` | JSON账号`account`／`password`；第五次连续失败暂停15分钟，暂停重试不延期，到期／成功清零；失败计数提交后才返回401 |
| `GET /api/auth/session` | Cookie解析本人ID、账号、显示名、`must_change_password`、会话CSRF凭据和到期时间；不返回凭据派生值或联系渠道 |
| `POST /api/auth/change-password` | JSON`current_password`／`new_password`，来源和`X-CSRF-Token`匹配；改密清除全部旧会话，签发新Cookie和新CSRF |
| `POST /api/auth/logout` | 来源和CSRF匹配后撤销当前会话、清除Cookie，返回204 |

登录写请求也须带匹配的`Origin`；改密及退出还须带从当前会话读取的`X-CSRF-Token`。Cookie为8小时绝对期限、HttpOnly、SameSite=Lax、路径`/api`，不通过JSON返回会话承载令牌。会话每次重查账号是否可用、凭据修订及到期时刻，认证响应禁止缓存；校验错误不回显输入密码。临时凭据只用于读取会话、改密和退出，`PostgresAuth.current_session`默认拒绝将其用于业务，账本入口已复用此守卫，收支HTTP后续接入时也须复用。

`User`封装不可变账号状态与失败暂停规则，`AuthService`协调标准库scrypt密码派生和判断，`PostgresAuth`负责账号锁／会话／事务，`api/auth.py`只适配HTTP。会话撤销与改密均先锁账号，再以新语句重查会话，避免锁等待期间已退出的会话继续改密。本批没有新增依赖；账号维护HTTP和忘记密码重置尚未实现。

## 账本创建与私有读取（当前批次）

| 端点 | 当前行为 |
| --- | --- |
| `POST /api/ledgers` | 已改密会话、匹配的Origin／CSRF及UUID格式的`Idempotency-Key`；JSON仅含必填`name`和选填`purpose` |
| `GET /api/ledgers` | 本人在册且未删除的有名称账本列表；只含元信息及本人身份／角色 |
| `GET /api/ledgers/{ledger_id}` | 同范围的单本元信息；账本外与不存在统一404；已归档仍可读 |

名称和用途去除首尾空白后保存，名称1～100字、用途最多200字，币种固定CNY。`Ledger.create`初始化创建者的成员身份（首次加入序号1、仅ADMIN）及水电／日用品／餐饮／其他四个支出分类；不会自动授予审核权。创建响应201并含账本ID、本人身份／角色、`operation_id`和Location头，客户端不能指定创建者、角色或币种。

`PostgresLedgers`在一笔事务中锁账号并重新解析会话，然后保存账本、成员、角色、分类、创建审计与回执。幂等键按账号隔离：同键同规范化内容返回同一账本／操作ID，同键不同内容409；新键可创建同名的另一真实账本。回放重新检查当前会话与在册关系，元信息按当前状态读取；已退出或删除后不可借回执绕过权限。审计失败时所有相关写入一起回滚。

`003_ledger_opening.sql`保留旧内部快照中未记录的名称／创建时刻为NULL；新建账本始终提供有效名称。旧无名称数据待权威资料补齐后再进入本批查询，不生成占位历史。当前没有维护专用账号分支，所有已开通账号为普通业务账号；维护专用账号建账口径仍保留G08待确认。退出成员历史入口、账本修改／删除／归档操作、邀请与角色管理、独立创建回执查询均未实现；当前前端已接入本节三个端点。本批不新增依赖或测试文件。

## 最小前端入口

当前HashRouter路由：`#/login`登录，`#/change-password`改密，`#/ledgers`本人在册账本，`#/ledgers/new`创建，`#/ledgers/:ledgerId`元信息详情。打开根路径会转入账本入口，未登录则转登录页；首次改密前无法进入业务页面。密码输入不写入浏览器存储；Cookie由浏览器保存，CSRF凭据仅在内存中，刷新通过会话接口恢复。业务请求遇到会话／凭据错误会重查会话；退出后收起私有页面。连接失败展示重连入口，不展示示例业务数据。

`src/api/ledger-api.ts`的`LedgerApi`封装HTTP、错误响应和CSRF传输；`src/state/session.tsx`负责会话生命周期，忽略早于后续登录／退出的异步会话读取结果；页面协调调用。`CreateLedgerForm`通过props／回调组合，复用现有Input／Textarea／Button等基础件，不读取演示reducer。原型按需加载，真实页面不读取演示余额、成员或角色。

创建前把待确认的UUID键、名称和用途按账号保存在当前标签页的`sessionStorage`；结果不明时锁定内容，用原请求重试，刷新或重新登录同一账号后仍可恢复。成功后清除，字段422允许修正；确认前不把编辑后的内容作为另一次创建。关闭标签页会结束该存储生命周期，本批不提供跨设备回执恢复。浏览器不持久缓存账本列表、密码或会话承载令牌。详情目前只呈现元信息与本人角色，收支／余额／待办及成员管理仍待接入。

本批实际通过类型检查与生产构建；在隔离数据库和本地浏览器核对登录失败、首次改密拦截、建账／刷新读取、退出／账号隔离及过期会话。模拟服务端已提交但返回503后，刷新重试仍为同一账本／请求键／操作ID且只有一条创建审计。合成账号改密通过真实HTTP核对；浏览器未提交改密表单，完整移动端／兼容性验收未开展。没有新增依赖、测试文件或测试框架。

## 开发原则与检查

- 最小实现：只增加当前功能需要的代码和依赖。
- 面向对象：领域对象封装状态、行为及不变量，应用服务协调流程。
- 组件化：基础组件、业务组件和页面职责单一，通过明确的props／回调组合。
- 解耦：领域规则独立于Web框架、界面和存储；有实际替换需求时再引入抽象。

后端检查：`uv --directory app/backend run --locked ruff check app`、`uv --directory app/backend run --locked python -m compileall -q app`；前端构建：`npm --prefix app/frontend run build`。不编写不必要测试，不做哈希检查。

第二步曾提前加入的数据库封装、迁移、部署、状态展示及分发配置均已移除，当时的临时PostgreSQL及其缓存已清理；第四步因真实持久化需要重新准备上述本机实例。本步说明统一保留在此。后续领域职责与业务映射见[实验三设计](../docs/lab3/README.md)。
