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

本次网关和客户端代码在 `labs/workers-inbox` 目录下复核。`npm test` 通过 29 项本地 workerd 测试，`python3 -I -B -m unittest discover -s test -p 'test_*.py' -q` 通过 35 项设备和启动器测试。二者不访问真实的 OpenAI 服务。仓库根目录的 `python3 -I -B ci/check.py full` 单独覆盖既有 298 项测试与 8 个场景。

此试验没有将 Cloudflare 设为产品默认网关。Mac 的 `/mcp` 和 Ubuntu 的 `/ubuntu/mcp` 各有独立凭据、授权、设备和持久化空间。不能将一个入口的凭据用于另一个。
