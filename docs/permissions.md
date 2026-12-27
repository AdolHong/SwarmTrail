# ADO-22 分权和执行记录

## 交接范围

只新增 `swarmtrail.permissions`、离线测试和本说明。没有路由、探针、迁移、自动调度、外发或默认启用。服务端目前仍须封住原始 M0 request、reply 和不带可信上下文的子请求入口。单独注册子请求回调不能保护其余路由。

| 固定输入 | 可复用的接口 | 本轮边界 |
| --- | --- | --- |
| ADO-34 `cce4ca8217709e502ba5409b8fdcbdecc3a4f8c4` | 真实 Store、认证、定向 grant、票据、映射、历史和审计、ACK、直接子请求及回复 | 实际调用离线事务。独立仓从 MIT 提交 `f44aecd` 起保留五个基线提交，子委托变更基于 `7def537` |
| ADO-21 `37120cf6058d14bbe2df7a325a37d311ef4778cf` | Origin、Scope、事件指纹、原历史和已核绑定 | 只读对照。离线夹具构造两端现场，无真实宿主证明 |
| ADO-33 `8b808445072d136288aa991d8ee2408aa811ece1` | 服务端 Connection、接管锁、verify_issue、record_ticket、verify_commit | 只读对照。测试用同步 Lease 替身，未联调 TLS 或设备 |

模块信任进程内的授权源、宿主适配器、受控启动器、独立私有目录和唯一 Gateway 写入者。客户端不得构造下表对象、覆写适配器、传入任意启动命令或直接调用消费接口。缺少独立证明即拒绝。仅以已认证现场回查。所有输入均须来自本次任务。重放本地私有文件、篡改全部信任源、跨主机原子提交和完整崩溃恢复不在本轮证明范围。

## 接入顺序

1. 每个可信网关实例固定一份 `Permissions(directory, gateway, authority, launch)`。目录预建为 0700，私有日志 `permissions.sqlite` 为 0600。重建沿用同一目录、网关身份和独立留存的事件。换库、日志损坏或缺失时停止消费，禁止从旧消息补权。全局唯一事件号，固定 Gateway 内唯一请求号。快照仅存摘要，执行行只留请求、随机占用号、启动与退出证据、本次结果和候选回复审计号。不得把日志交给客户端。
2. ADO-21 取得宿主一次性事件并私有留存，授权源同时固定原方向、权限版本和具体资料。先在已认证的 Store 回调内调用 `prepare(tx, event_id)`。已有票据、重复事件、身份或通信权失效均拒绝。签发和消费前由受信适配器分别调用 `check_send(tx, event_id, connection=..., recipient_id=..., text=..., expected_grant_id=...)`，只接受 True。消费时从私有 ticket 对应关系找回事件。两次检查均须与 ADO-21 的现场校验及 ADO-33 的同一服务端连接绑定。不能用新 grant 替换旧 ID。
3. 各次操作的外层先取统一锁，锁内核验并保持至 Gateway 提交或回滚，取消时也要等工作线程结束。ADO-33 继续调用 ADO-34 的 `issue_bound_ticket` 和 `commit_bound_request`。票据消费、请求、映射与创建审计由原事务一次提交。私有快照不参与该原子提交。结果不明只能用 `bound_mapping`、授权历史及独立原事件对账。缺映射、未绑定或单有 ACK 均不得消费。
4. 仅接收端受控入口在明确调度时调用 `consume(store, event_id, request_id)`。这是同步调用，内部自己取锁和进入 Store，不得嵌套 Store 回调或在事件循环中直接阻塞。忙碌由接收端提供，返回 `deferred` 后只允许受控入口重新发起完整检查，不自动排队重试。没有唤醒、执行或该资料权限时返回 `mail_only`。无效现场或原权返回 `denied`。已有占用且仍满足原现场时返回 `query_only`。其他情况见状态表。
5. 内部 `query(tx, event_id, request_id)` 只读返回 Status，不返回正文或运行票据。签收走既有 ACK。所有接受 tx 或 ctx 的方法均要求调用者在外层持相同的锁，使用已认证、带审计的 Store 操作，失败按 Denied 或服务不可用处理。测试中的 `Store.inspect` 仅用于私有离线读取。异常或丢响应后先对账，不推断未开始。
6. `delivery.register(..., authorize_child=gate.authorize_child)` 接入 ADO-34。受信调用必须把本次宿主委托意图与本次已认证 ctx 绑定，取不到时回调返回 None。仅 ADO-34 在事务内消费预分配的 `d_...` 决策，创建直接子请求、边与审计，重复提交不增边。该回调仍只建边，不提供子消费资格。要消费时改用下节的预留回调。
7. 本轮不外发。日后仅在已认证回复事务中，先让 `authorize_reply(ctx)` 核验可信启动器保留的本次候选结果，再在**同一事务**内进入既有单次 reply 处理。调用者不得把布尔值当作后续凭据。原版 register 尚无此回复钩子，须由集成方提供受保护入口。测试直接在临时库调用原处理函数。候选审计号本身不证明提交，须精确匹配已提交消息的授权历史。

## 一层子委托的最小接入

1. A → B 根事件仍走原票据流程。B 的可信适配器独立提供 B → C 子事件和当时的 Rights，使用新的全局唯一事件号。子 Scene 初始 link=None，origin 等于父 executor，子端不得再委托。子 grant、目标及正文摘要必须与父事件预先固定的 Child 一致。资料键和授权范围来自独立子事件，不能复制父级执行权。
2. 建边事务用 `authorize_child=lambda ctx: gate.prepare_child(ctx, child_event_id)`。Authority.intent(ctx) 此时给出父事件号，child_event_id 由同次受信操作提供，不读客户端参数。此回调与 authorize_child 共用委托判定，额外在私有 child_events 表预留子事件摘要、父事件号和本次 Gateway 创建审计号。回滚可能留下无效预留，禁止复用或手工补绑。没有创建审计和实际边的预留不能消费。
3. 提交后独立核对并保存子 Scene.link 为 `Link(request_id, root_message_id, conversation_id)`，三项均取子请求。之后调用原 `consume(store, child_event_id, request_id)`、`query(tx, child_event_id, request_id)`。每次主动操作验证两段当前现场、原策略与原 grant、父票据映射、父请求仍开放、唯一真实子边、子消息和预留的创建审计。没有子票据降级通道。旧版仅建边请求不能事后补权。
4. 已在外层持统一锁的集成入口可在 Store 事务内调用 `result = gate.start(tx, child_event_id, request_id)`，自行做认证、审计并等事务结束。若 `callable(result)`，**释放事务和锁后**再调用 `result()` 等待并记录本次结果，第二次调用只返回 query_only。其他返回值为状态字符串。未实际启动不生成运行证明。denied、deferred、mail_only、launch_failed 只做本地状态提示，unknown 不重启。原 consume 已封装上述步骤。
5. C → B 时用原 `authorize_reply(ctx)`，意图是子事件，须有子 reply 权和匹配的本次真实执行结果。B 无本地占用时可用 `authorize_reply(ctx, child_event_id=...)` 沿父请求回 A，意图是父事件。此时必须两段权限仍在，子回复已提交且匹配子结果与审计，父回复仅允许原样正文和 `execution="unknown"`。每次授权后均在同一事务进入原单次 reply 处理。父 query 保持 started=False、not_started，回传证据另按匹配的父回复审计与正文摘要判定。

## 参数与授权表

`Authority.read(event_id)` 同步独立复核并返回 Scene，无法证明则返回 None。不得用消息正文、客户端 sender、模型自报、可猜运行号或路径反查结果构造信任。适配器须自行验证原历史前缀、事件指纹、目标资料摘要、当前登录及权限来源，线程安全且不在 Store 内做网络调用。

| 输入 | 约束 |
| --- | --- |
| Event | gateway、event_id、evidence（ADO-21 事件指纹）、origin、executor、grant_id、text_digest（原正文 UTF-8 的 SHA-256 小写十六进制）、record（单个逻辑记录键）、rights。全事件固定摘要，不能改投或变更资料 |
| Endpoint | agent_id/address 对应 Agent.actor/address，user、device_id、host、adapter、host_generation、session、history、model 对应 Origin，另存 connection_generation。两代次均为正整数，拒绝 bool。实例和连接代次分别管理 |
| Scene | 原 event、独立当前 current、live_origin/live_executor、服务端 sender/receiver 连接、busy，绑定后提供 Link(request_id, root_message_id, conversation_id)。连接须有 agent_id、device_id、generation、同步 is_current()。两端按原现场严格匹配，本模块保守要求两端均可核实。仅查询允许同主体同设备连接代次升高，其他字段含宿主代次、模型、会话及历史均不变 |
| Authority.intent(ctx) | 由可信服务端关联到该次调用的独立宿主操作事件，核对动作、执行主体、实际设备连接、原请求、目标和内容后返回原 event_id。不得用用户指定 ID、全局最近事件或仅凭已登录身份匹配。无此受控通道保持关闭 |
| Authority.confirmed(event, reply) | 原会话历史中独立回读唯一相同事件、请求、回复消息及内容，返回严格 True。只查，无插入、唤醒或 ACK |

下列权限均取原始 Rights。每个动作须核对原事件和原方向，当前策略与原版本及全部范围一致。策略权威须在每次变更、撤销重授时分配永不复用的 version。Gateway 用独立 grant_id 固定原方向。查询已提交历史不依赖当前策略，但仍需原现场及有效身份。

| 权限 | 允许的动作与额外门槛 |
| --- | --- |
| communicate | A → B 仅送达。双方凭据有效，方向与 grant 一致 |
| wake | 允许请求启动。此最小入口不单独唤醒空宿主 |
| execute | 与 wake 同时满足且接收端空闲才可执行，ACK 不参与判定 |
| records | 元组内精确命中 event.record。只向受控入口传该键，不接收路径、命令或通配符，实际资料隔离由入口执行 |
| delegate | 可独立于执行权。仅允许 Child(delegation_id, recipient_id, grant_id, text_digest) 明示的一次 B → C 委托，父请求未回复、父子原方向均有效 |
| reply | 只沿原请求 B → A，原 conversation 且未回复。已认证 ctx 的 sender、正文及执行状态逐一匹配本次证据。无结果、未知、撤权或重授均不得发送 |

## 并发与证据

`Authority.fence()` 是外层统一裁决边界，整合宿主替换、忙碌状态、策略变更及连接接管。所有写者按相同顺序先持该边界，再进入 Gateway 的即时写事务，最后短时访问私有日志。授权变更先完成则拒绝启动。占用前核对原票据映射、消息和授权历史，日志按请求唯一持久占用，再核验现场并同步进入启动器。启动后才释放事务和锁，等待结果在锁外。已经开始的操作不能因后来撤权消失，完成后仅保留本地结果，回传重新裁决。锁不能阻止物理断线，启动器必须在实际操作入口检查同一现场，不能延后排队启动。缺统一裁决或认证绑定时禁止开放跨端消费。

`launch(Job(request_id, attempt, record, event_id, executor))` 须是预装的受控入口。仅在确有开始证据后返回 `Started(job, wait)`，原 job 必须是同一个对象。私有 wait 闭包只等这次启动，返回 `Exit(code, result)`。不得将 job 或运行号当作持有即授权的凭据。确知从未启动才可抛 NotStarted。入口负责回收进程，包括审计异常和丢响应。无公开提交执行结果的接口。

| 阶段 | 来源与状态 |
| --- | --- |
| Message | Gateway 已提交根消息、映射和授权历史。存在即可查 message_id，不能推断宿主收取 |
| ACK | 既有 delivery 从 accepted 到 delivered。Status.ack 和 reply_ack 分别记录两条消息，重复签收不增计数 |
| Trigger | none 或 deferred 尚未占用。claimed 表示占用已提交。最后核验拒绝变 blocked，明确未能启动变 launch_failed，均不再领取 |
| Execution | 未启动为 started=False / not_started。占用后无开始证据为 None / unknown。可信启动为 True / unknown。获得真实退出码后为 succeeded（0）或 failed（非零）。无合规结果正文仍记退出码，禁止回传 |
| Reply | none 无记录。仅自报或未匹配候选审计为 unverified。原请求回复与本次结果和已提交审计一致为 returned。独立回读原历史才为 confirmed，ACK 不能替代 |

日志和进程启动之间无分布式事务。占用后崩溃可能漏执行，启动后丢证据也可能只剩 unknown。两者都只查，不保证必达。这里没有实际 ADO-35 宿主、模型或双机执行证据。

[离线复跑及脱敏结果](permissions-report.md)
