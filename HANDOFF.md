# 当前交接

## 当前目标与进展

2026-11-13：按用户“继续推进直到完成下一步”的授权，完成REQ-015已审核记录作废申请本批实现及API／数据库／客户端模块验证。真实入口已接通申请→独立通过／驳回→本人撤回→终结后新申请；通过后原版本VOID并退出计算。浏览器连接连续两次超时，页面实测未完成，不能宣称浏览器验收通过。完整预算和退出历史仍属未实现／未验收范围。

已分批本地提交：e349cd7（领域／结构10／事务接口）、5d3fb2d（前端生效作废入口与终态）；开发文档与本交接随最后一批提交。未推送。此前REQ-014的f2a7749、02406db、885c321及REQ-013提交保留。

开发库ledger_dev已9→10，全部原表记录数不变，业务仍为空。隔离库ledger_approved_void_verify和/tmp/approved-void-fixtures.json已删除；本轮API8011（PID12188）和套接字PostgreSQL均已停止，未启动前端服务。没有保留合成账号、验证脚本或注入约束。

## 重要决定与相关文件

- 继续最小实现、面向对象、组件化与解耦；本批在原ChangeRequest增加ChangeKind.CORRECTION／VOID，不新增表、服务、依赖、通用工作流、测试文件或文件哈希检查。领域不依赖HTTP／SQL／UI。
- domain/changes.py区分提案与结果：更正必须有完整TransactionContent，通过必须关联新版本；作废无提案／新版本，移除关系为空。继续共用PENDING／APPROVED／REJECTED／WITHDRAWN、修订和申请次数；作废不开放PATCH改原因，需撤回后新申请，保留旧尝试。原CREATE请求省略kind仍是CORRECTION，规范化命令不额外加入默认kind，旧回执可重放。
- 原收支创建者或当前ADMIN可发起；其他成员只限本人创建的收支。处理人有REVIEWER且同时不是申请人和依据版本录入人，实际经手人不因此被排除。通过时重验申请人当前在册／发起资格。撤权提案仍可独立驳回清理；已归档只读，删除／外账本不可访问。
- TransactionVersion.approve_void仅供独立申请通过路径处理APPROVED，保存voided_from_status=APPROVED，保留原内容、分配、录入和原审核人。原未生效void入口仍只允许DRAFT／REJECTED／WITHDRAWN，不能绕过申请。VOID为终态，无恢复／删除／零金额新版本。
- storage/changes.py复用PostgresChanges、ChangeRepository、VersionRepository和AccountingRepository.reconcile。通过时在账号→账本锁内原子保存VOID、清空生效指针、保存处理结果／根审计／必要统一还款撤销和回执；原创建者、first_approved_at及真实已确认还款不改。余额按剩余生效账和已确认还款重算，可能产生反向差额。
- APPROVE_CHANGE根审计对VOID指向原依据版本，before／after保存原版本和申请；没有伪造新版本。version_info分别读取原审核与本次作废处理人／时间，原审核时间查询排除kind=VOID的根审计。原更正审计缺少kind的历史数据仍按非VOID处理。
- 010_approved_void.sql只扩展原申请kind、可空提案／结果一致性和APPROVED作废来源，旧申请补CORRECTION；单一PENDING部分唯一索引跨更正／作废共同生效。原复合外键禁止VOID恢复为生效指针。旧001～009未改，API启动不跑DDL。
- 收支列表有指针取当前版本，无指针取最高业务版本号，V2作废后不回落到V1 SUPERSEDED。曾生效的VOID对在册成员继续可见；默认生效列表排除VOID，全部／原创建者／历史仍可查。未生效草稿作废仍保留原隐私。
- API复用POST /api/ledgers/{L}/transactions/{T}/change-requests，作废传kind=VOID、base_version_id、依据修订、1～200字reason，不附提案。approve／reject／withdraw及列表／详情共用原路径；既有会话、Origin／CSRF、UUID键、修订与权限回放规则不变。kind／提案伪造422，互斥／旧依据／终态409；无资格403，不可见404。
- 前端只加/ledgers/:L/transactions/:V/void-request路由；ChangeEntryPage内原因表单、申请详情／列表、原useChangeCommand／usePendingCommand继续复用。VOID确认提示不可恢复、保留原账与真实还款；结果current_version_id为空时展示无生效版本，不跳null。历史显示VOID；还款触发动作显示“收支更正／作废生效”。未改独立原型。
- 当前端点／启动／验证见app/README.md，计划映射见docs/lab3/。报告须本人独立撰写，不用AI辅助；课程截止北京时间2026-11-29 23:59，不凑代码行数。

## 实际验证

- 隔离结构9→10及重复初始化：transactions、transaction_versions、allocations、change_requests、audit_logs、change_request_commands六表原行逐项保留；新kind默认CORRECTION，旧CREATE更正回执原键重放保持原申请／操作ID。开发库升级前后全部原表记录数一致。
- 104项真实HTTP／数据库断言：申请／驳回／撤回时旧120元仍有效；通过后支出为零，原内容／分配／原审核人及时间／创建归属／首次生效时间保留，作废处理人和时间单列；不生成新版本。真实已确认10元还款保留产生反向差额，两笔待确认还款固定快照统一撤销。三处约束注入失败（根审计、自动撤销审计、成功回执）均核对所有相关表逐行和金额整体回滚，解除后原键可用；同键并发创建／通过仅一次。覆盖互斥、双重自审、来源／CSRF／游客／权限、提案伪造和终态拒绝。
- 51项真实HTTP／数据库断言：收入9000→6000更正后V2作废，原更正审核时间保留，V1 SUPERSEDED／V2 VOID历史正确，列表只显示最终V2；更正编辑回归、跨类型申请竞争及相反处理竞争只一次。原申请ADMIN撤权后通过及创建回放拒绝但可独立驳回；退出／停用分类不阻止原账作废；经手审核员可处理、撤权回放拒绝；归档只读、删除／外账本隔离、未生效草稿VOID隐私保留。
- SQL直接按指定约束拒绝VOID附提案、VOID关联新版本及将VOID恢复生效指针三种非法写入，所有合成写入回滚。
- 实际LedgerApi类经真实本机HTTP通过17项断言：作废能力按当前操作者读取、提交成功但响应丢失原键恢复无重复、撤回／驳回／新申请／通过、同键回放、空结果、原审核时间及终态／正式列表／已通过隐私。属于客户端模块联调，不是浏览器自动化或页面验收。
- Ruff check／format（35文件）、compileall、含tsc --noEmit的生产构建和diff空白检查通过，已检查最终代码差异；未新增依赖或测试／验证脚本文件。
- CUA两次getState均连接超时，已提交completion_summary结束本轮；没有本批页面截图或实测。窄屏／实机兼容、完整预算与退出历史、性能、备份恢复验收均未开展。

## 下一步与阻塞

下一批按原计划进入REQ-016商家退款的原支出调整，再推进REQ-025已确认还款纠错。退款仅管理员发起，须保留退款金额、实际收款人、分配结果和协商结论；部分退款更正减额、全额退款作废，仍独立审核，原日期预算／真实已确认还款及统一撤销口径不变。不能把普通作废reason当成全部退款资料，也不能新增“退款收入”抵消原消费；本批不预建这些字段。

浏览器恢复后补REQ-013／014／015真实页面验收，包括原键恢复、前后对照及V2作废历史。预算及其更正／作废联动、分类管理、成员退出／移除、完整查询／日志和归档生命周期仍待实现。

G08维护专用账号建账资格、G09退出历史预算范围及实际名单／交付渠道、备份资源、实机和五名验收人员、旧数据存量、正式交付日期仍待落实；缺少的外部验收不记作通过。
