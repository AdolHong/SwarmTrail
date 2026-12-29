# 在 ChatGPT 询问 unknownpc

在连接过的测试对话中选中 `@SwarmTrail Research`，可以问「请查本批虚构实验里最高分是哪一项，附回执和来源，再按原号核对一次」。可用问题包括最高分、最短耗时、最低损失和打招呼。打招呼不调用模型。设备离线时，保存工具返回的请求号，设备重新上线后按原号查询即可。

只用虚构资料。Cloudflare 能看到请求和答复，ChatGPT 能看到授权工具的结果。插件无权读取任意文件、浏览其他收件箱、使用远程终端或管理设备。

## 本次实测

2026 年 12 月 28 日，北京时间。Mac 和 Ubuntu 分处不同局域网。使用现有 Cloudflare 测试项目，公众入口为 `pages.dev`，由 Pages 的对象绑定转给 Worker 的 SQLite Durable Object。Ubuntu 使用直连 HTTPS 与 WSS。Mac 用来控制指定 Chrome 对话、核准配对和核对记录，未代传请求、答复或事件。设备启停使用已有的远端管理通道。

| 路径 | 证据 |
| --- | --- |
| 网页 OAuth | 10:55:39 签发令牌，随后 ChatGPT 请求工具列表和事件列表 |
| 网页发问 | 10:56:31 网关接受 `WEB-740291`，10:56:36 返回。网关内计时 4.884 秒，其中设备模型调用 2.944 秒 |
| 按原号回查 | 10:56:39 返回相同答案。网页显示最高分 `LAB-689`，93 分，回执 `UB-862CAA5B`，来源 `fixture-7ee81457eed7`。网页的完整请求号、回信号与设备记录相符。设备只启动一次 |
| 单独的离线测试 | 暂停 Ubuntu 消费进程，操作端连续提交两次相同的 `WEB-000001` 问候。网关只留一项工作。重连后设备签收、执行一次并回复。未调用模型，未作为网页发问统计 |

首问由实施人员通过指定 Chrome 会话发送。设备执行本地模型选择指标、受限函数核对并排序本轮三条虚构记录。八秒内有结果时直接返回，否则可用原请求号回查。仅验证了受限问题，未授予模型任意工具选择权。用户自选问题、七天日用观察、全天运行及生产环境可靠性由其他测试记录。详见[脱敏记录](research-evidence.json)。

## 主动查收与确认回复（本地候选）

候选版本在 `unknownpc` 原生 MCP 入口增加了主动收件与回复工具。本节只记录本地回归，尚未在目标 ChatGPT 对话里实测，不计入 ADO-84 验收。

| 工具 | 行为 |
| --- | --- |
| `list_inbox` | 列出本窗口内获准联系人送来的虚构来信、已读及回复状态；不启动任何任务 |
| `read_message` | 按 `message_id` 读取一封来信；未获准或已失效的授权不能读 |
| `prepare_reply` | 为非副作用草稿，返回收件人、原文与正文供本人确认；不发送 |
| `confirm_reply` | 仅在本人确认后发送；同一确认号重复调用只返回原结果，不重复发送 |
| `message_status` | 按原信或回信号查询对方签收状态；回复推送后仍需设备确认签收 |

设备端用 `python3 -I -B device letter` 生成并提交一封 `虚构来信 XX-00000`，提交失败时按原编号原样重试；`device evidence` 另外输出本地已发送的 `letters` 以及已签收的 `replies`，其中 `parent` 和 `root` 指向原请求。回复作为普通消息经主动出站的 WebSocket 推送并签收，不创建执行任务。

本地回归覆盖：离线时先存两封不同来信、登录后按编号读取；未获准身份、旧授权和撤权后被拒绝；未确认不发、错号或过期确认被拒；重复确认不新增回复；两封逆序确认的回复分别归回原信；设备签收后状态变为已实收；全过程任务数为零。已补做真实 Cloudflare + unknownpc 工程实测（见下节），仍待真实 ChatGPT 网页对话补证。

## 成员查询与定向委托（本地候选）

同一候选在 `unknownpc` 入口增加了受限成员目录和定向委托工具。本节同样只记录本地回归，尚未在目标 ChatGPT 对话里实测，不计入 ADO-85 验收。

| 工具 | 行为 |
| --- | --- |
| `list_members` | 只列可发现的启用成员及其获准能力：可通信、可唤醒、可委托、可读资源和可转发；隐藏未发现成员及设备等元数据 |
| `prepare_delegation` | 必须点名一个精确成员 id、`WEB-` 编号及受支持指标；只生成待确认草稿，不创建任务 |
| `confirm_delegation` | 本人确认收件人和正文后才创建一个定向任务；重复确认不新增任务，目标撤权、暂停或越权时拒绝 |
| `delegation_status` | 按原请求号查询目标、签收、执行状态和原回复；不重新启动任务 |

目录来自部署配置（`RESEARCH_MEMBERS`），默认只包含 `AutoResearch`。没有明确目标、给成员显示名或额外转发字段都会被拒绝；不会代选或广播。能力边界分开记录为 `discoverable`、`communicate`、`wake`、`delegate`、`read_resources` 和恒为 `false` 的 `forward`。任务仍由既有 Durable Object 任务队列和受限执行器处理，目标宿主在领取任务前重新检查成员状态、房间关系、角色和唤醒权限。

本地回归覆盖：已获准成员可被点名；同名成员必须按 id 区分；仅可发现成员可见但拒绝委托；隐藏成员不可见且拒绝委托；目标在确认前被撤权则确认被拒且零任务；把 Mac 成员放进待确认草稿时未发送，确认后才创建任务；任务确认后、领取前撤权会使领取被拒且任务取消；两笔定向请求逆序完成仍各自按原号返回正确回复；重复确认和同号换指标被拒；旧授权换登录后不能读取旧委托。已补做真实 Cloudflare + unknownpc 工程实测（见下节）；五类成员边界及真实 ChatGPT 对话仍待现场补证。

### 定向委托修复后的验收边界

以下修复从本地提交 `e49b763` 开始。早期多成员实现仅限制了执行者，共享会话仍会将请求和回信排给其他成员。新版本为每个目标单独使用固定私聊，确认前再次核对会话版本、身份及展示的设备和名称。打开旧存储时先归档旧共享会话，停止其未完成任务和未签收投递，保留所有者历史和既有签收。此前已送达设备的内容无法追回。

撤销或替换网页授权时，同一事务关闭旧授权下的直接请求及定向委托。已签收的记录保留，未领取的任务不能再启动。有效期受网页授权上限约束。已经开始的外部操作无法由网关回滚。本次多成员与发起方撤权复验在本地 workerd 完成，下面的云端记录仅覆盖旧版单成员场景。

### 按日期查证和关联追问（本地候选）

`ask_experiment` 沿用现有只读虚构实验范围。部署时网关和 Ubuntu 端需要同时升级，新的日期样本在新窗口中生成。旧的 `ask_unknownpc` 参数和回查方式保持兼容。

| 参数 | 含义 |
|---|---|
| `tag` | WEB- 加六位数字。原样重试保留标签，新的追问使用新标签 |
| `metric` 和 `rank` | score 得分由高到低，ms 耗时与 loss 损失由低到高。名次为 1、2 或 3 |
| `day` | yesterday、today、day_before_yesterday、YYYY-MM-DD 或 same_batch。按北京时间理解相对日期 |
| `parent_request_id` | 首问传 null，追问传原请求号。same_batch 必须引用已查证的回答 |

网关只在当前授权和同一设备私聊中解析父请求，用原回信号挂接追问。每次查证重新读取对应样本。按 `research_status` 回查不创建任务。先核对任务状态，再看 `result_type`。只有 ranking 提供实验编号、日期、名次、数值和来源。missing、conflict、refused 分别表示缺证、来源冲突及拒绝。隔离单位是网关授权和试验私聊，见下节。本节没有计入真实网页验收。

### 网页会话隔离（本地回归）

| 情形 | 本地 workerd 已验证的行为 |
|---|---|
| Mac 与 Ubuntu 两个入口同时登录 | 各有授权和私聊。使用相同标签、逆序完成时，各自按原请求号读回自己的答案。Ubuntu 的追问只挂接本会话的父请求，用对方的请求号回查或追问均被拒绝 |
| 撤权、重新登录、授权自然到期 | 旧授权的读取和提交均为 401，包括正在等待设备的调用。未完成的任务关闭，设备迟到的结果不入库 |
| 之后的新登录 | 旧请求和旧委托查不到，不能追问，旧确认号不能重放。被拒绝的调用不创建任务，也不返回旧内容 |

- 同一入口同时只有一份有效授权，后一次登录会替换前一次。因此 `/ubuntu/mcp` 不支持两个各自授权的网页会话并存。
- 若 ChatGPT 的两个对话共用同一份连接授权，网关会把它们视为同一会话。真实网页如何分配授权尚未验证。
- 来信箱属于整个试验窗口。新登录仍可看到窗口内的来信、已回复状态和签收状态。旧登录写的回复正文只供旧登录读取，`message_status` 对新登录返回 `body: null`。
- 真机和真实网页的复验步骤见 [网页会话隔离实机验收](SESSION-ISOLATION.md)。

## 真实 Cloudflare 与 unknownpc 工程实测

2026 年 12 月 28 日，使用候选 `28bfa12` 部署到现有 Cloudflare 测试项目和真实 unknownpc 设备。本次由操作端用本地 HTTPS 客户端完成 OAuth/PKCE 和原生 MCP 调用，**没有使用 ChatGPT 网页**；未知机主动出站连接 `pages.dev`，Mac 未中转消息。只使用虚构资料。脱敏记录见 [ado84-85-evidence.json](ado84-85-evidence.json)。

| 检查 | 实测 |
| --- | --- |
| 主动查收 | unknownpc 连续生成两封不同来信；`list_inbox`、按号 `read_message` 返回原文，本机 `device evidence` 记录两封信均已发送 |
| 确认回复与实收 | 先确认回第二封、再确认回第一封；`message_status` 按原号/回信号返回两条回复，设备本机 SQLite 收到对应 `parent/root`，等待约 0.64 秒后标记已签收；重复确认未新增消息 |
| 定向委托 | `list_members` 只返回获准的 `atlas`/`AutoResearch`/`unknownpc`；`prepare_delegation` 未发送；确认后创建 `WEB-500001`，unknownpc 本地模型运行一次（3012 毫秒），返回 `LAB-907`、93 分、来源 `fixture-166f135494af`、回执 `UB-F959B749`。网关状态与设备尝试记录一致 |
| 重复与拒绝 | 重复确认返回同一请求号；缺目标返回 JSON-RPC `-32602`；未知目标返回 `not_found`；同号换指标返回 `tag_in_use`；新登录后旧令牌 401，新授权不能读取旧委托；本地撤销后旧令牌立即 401 |

信件、回复和委托路径均由真实 Cloudflare Durable Object 与真实设备执行。设备包来自 `28bfa12`；回复之后仅把证据读取修正 `b856672` 临时复制到设备以读到本机已收回复，消息路径代码相同。真实 ChatGPT 网页工具调用、页面显示与用户本人首用仍待补验，不作为工单验收通过。

## 真实事件触发结果

**用户在「连接测试」发起监听后没有追加指令。ChatGPT 按号读取正文并在同一对话的「unknownpc 首条实验来信」下给出 `HY-29004`，与设备本地留存的原信完全相同。** 代号在订阅成功之后由 Ubuntu 随机生成，没有写进用户指令或事件载荷。

| 北京时间 | 观测 |
| --- | --- |
| 11:01:30.124 | Cloudflare 回连 OpenAI 完成签名挑战，成功登记 `message.created`，过滤条件为 `sender=unknownpc` |
| 11:01:44.265 | unknownpc 向 Cloudflare 直接提交一封测试信，编号前缀 `0f815733efd4` |
| 11:01:44.716 | Worker 第一次直接回调 OpenAI 即获 HTTP 200，距入库 451 毫秒 |
| 11:02:09.768 | 网关收到带正确消息号的 `read_message` 并返回正文，距入库 25.503 秒 |
| 11:02:24.838 | 网关收到退订 |
| 11:02:34.497 | 9.659 秒后网关又收到登记请求，任务仍处于启用状态，原因未定 |
| 11:03:26.973 | unknownpc 原样重发已入库的同一封信，命中去重。总计一封信、一次回调和一次读信 |
| 11:04:17.120 | 用户批准只暂停这条任务。界面显示 `Resume`，网关再次退订，之后复核没有有效监听 |

浏览器在读信和第一次退订之后手动刷新了一次，才看到保存好的任务回答。因此已验证云端自动处理和正文读取，未验证页面实时刷新、系统推送或锁屏通知。这里的 25.503 秒是单次读信时间，未包含 UI 显示时间。管理端仅复核审计事件，不用定时查收、脚本注入答案或 Mac 代转回调。

首次实测后增加了一个保护。单信窗口一旦完成收信并退订，重复登记会被拒绝，即使换一轮授权也不能重新使用旧信。正常问答不受影响。该保护已通过本地回归并在原网关部署，暂停五分钟后关闭远程管理终端，再查原窗口，设备在线且 `signalUsed=true`、`listenerUntil=null`，没有为测试保护再创建云端任务。它只能约束网关，无法代替 ChatGPT 暂停任务或保证释放名额。若需新的信件实验，使用新窗口。

本次九项最小验证覆盖了独立逻辑网关、设备直连、网页 OAuth、事件登记、设备发信、Worker 回调、自动读信、无中转且无轮询、离线恢复与重复投递。复用了已有项目并独立分配持久化空间。设备直连成功的是 Pages 地址，不能由此推断 `workers.dev` 已恢复。离线恢复单独用设备问候测试，未模拟整机断电或跨天重启。

## 问答和事件各走哪条路径

```mermaid
sequenceDiagram
    participant C as ChatGPT 网页
    participant G as Cloudflare 网关
    participant U as unknownpc 本地模型
    U->>G: 主动建立 WSS
    C->>G: ask_unknownpc，附虚构标签和指标
    G->>G: 持久化并去重
    G-->>U: 推送待处理问题
    U->>U: 保存收件，查本地记录
    U->>G: 回信和随机回执
    G-->>C: 返回请求号及结果
    C->>G: research_status 按原号回查
    G-->>C: 同一回信
    Note over C,U: 以下仅在用户启动事件监听后进行
    C->>G: events/subscribe
    G->>C: 签名校验回调
    C-->>G: 回显挑战值
    U->>G: 提交独立测试信
    G->>C: 签名 Webhook 只携带事件标识、发件人及消息号等元数据
    C->>G: read_message 按消息号读正文
    G-->>C: 返回测试代号
```

### 观察一次 Trigger

由用户在可运行云端任务的对话里选中插件，发送下面的指令。[OpenAI MCP Events 文档](https://developers.openai.com/plugins/build/mcp-events) 说明了支持范围和回调校验。账户的任务余量及工作区设置仍适用。

> 用 SwarmTrail Research 监听 message.created，筛选 sender 为 unknownpc，只处理第一条。收到后立即用 read_message 按事件的 message_id 读取正文，告诉我代号。不要轮询，不用 Chrome，不用其他插件。

1. 等待网页确认监听。操作端用 `./trail research status` 查看 `event_subscribed` 和 `listenerUntil`。只有 `events_list` 代表发现了能力，尚未完成订阅。
2. 在 Ubuntu 运行一次 `python3 -I -B device signal`。这个操作只在设备本地生成并保存一封随机测试信。命令输出仅含消息编号前缀与存储状态。重复提交同一封信会去重。
3. 不再向对话发问。核对网关的 `stored`、`delivery_started`、`webhook_ack`、`note_read` 是否依次出现。签名回调的目标受主机名限制，禁用重定向。回调包中不含正文。若 webhook 已获 2xx 但没有按号读信，记录为「已送达回调，未验证读信」。
4. 网页给出代号后，用 Ubuntu 的 `python3 -I -B device evidence` 独立核对原信。仅有网页答案和原信相符，且中间没有再次输入指令或人工搬运正文，才算自动读信成功。

## 复现实验

运行前提是操作端已配置试验项目，Ubuntu 已安装离线运行环境。参见[已校验的本地模型、运行库及 WebSocket 依赖](STUDIO.md)。该实验复用现有的 Cloudflare 免费项目与部署凭据，不创建新账户、付费资源、隧道或 DNS 记录。操作端在 `labs/workers-inbox` 工作。设备在其私有目录工作。

1. 操作端执行 `./trail research prepare`，再执行 `./trail research export`。使用现有可信通道只把输出的 `device.zip` 交给 Ubuntu，按操作端 SHA-256 核对。压缩包包括指定设备程序和不含令牌的本轮配置。不要复制整个控制目录。
2. Ubuntu 建立单独的私有目录，执行 `umask 077` 后解包，进入解包目录运行 `python3 -I -B device prepare`。把输出的一行设备凭据摘要通过可信通道传给操作端的 `./trail research deploy` 标准输入。设备令牌留在 Ubuntu。操作端运行 `./trail research manifest` 可在本地查看本次站点和窗口。不要公开输出的地址或窗口标识。
3. 在 Ubuntu 运行 `python3 -I -B device start`，用 `python3 -I -B device status` 确认 `model` 和 `atlas` 在运行。操作端 `./trail research status` 的 `online` 应为真。需要重连时重用原目录和启动命令。Linux 进程不监听公网端口。
4. ChatGPT 私人插件的 Server URL 取本轮站点加 `/ubuntu/mcp`。OAuth 客户端类型为 User-Defined，公共客户端 ID 为 `swarmtrail-unknownpc`，无客户端密钥，令牌端点认证 `none`，PKCE S256。四个权限为 `research.read`、`research.submit`、`desk.notify`、`desk.read`。核对 issuer 为站点加 `/ubuntu`，授权端点和令牌端点在该路径下，回调精确为 `https://chatgpt.com/connector_platform_oauth_redirect`。仅使用本人的私人插件。
5. 核对当前授权页内容后在操作端执行 `./trail research approve`，从标准输入提交本页 16 位配对编号。回到原页点「已核准，允许连接」。网页授权最长一小时，设备窗口最长两小时。重新授权会替换旧授权，旧请求不能从新授权回查。
6. `ask_unknownpc` 仅接受 `WEB-` 加六位数字的标签，以及 `score`、`ms`、`loss`、`hello` 四个枚举值之一。重试时沿用同一标签和指标，换问题须换标签。每个窗口最多 24 个标签，问题在途最多五分钟，受授权和设备窗口限制。`research_status` 按请求号读取本人答复，`read_message` 按事件消息号读取测试信。两者不能互换。
7. 将 Ubuntu 的 `device evidence` 输出通过可信通道提供给 `./trail research check` 标准输入，可核对网页提交、签收、执行次数、回信和原号读取。它使用近期最多 64 条审计事件，不能代替核对网页最终显示。若包含事件正文，等网页报告后再读取。
8. `./trail research revoke` 可立即撤销网页授权。结束窗口先在 Ubuntu 运行 `python3 -I -B device stop`，再在操作端运行 `./trail research close`。两者只作用于本次试验。已安装的私人插件、聊天记录及本地实验日志保留。

在 `labs/workers-inbox` 目录下运行 `npm test` 和 `python3 -I -B -m unittest discover -s test -p 'test_*.py' -q`。两组回归分别覆盖本地 workerd 和设备程序，均不访问真实的 OpenAI 服务。另有 `python3 -I -B test/local_research.py -v` 使用已安装的本机模型跑工作台查证流程。仓库根目录的 `python3 -I -B ci/check.py full` 单独覆盖既有 298 项测试与 8 个场景。

此试验没有将 Cloudflare 设为产品默认网关。Mac 的 `/mcp` 和 Ubuntu 的 `/ubuntu/mcp` 各有独立凭据、授权、设备和持久化空间。不能将一个入口的凭据用于另一个。
