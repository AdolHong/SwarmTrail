# 从 ChatGPT 给自己的 Mac 发消息

**先在 ChatGPT 输入 `@SwarmTrail Mac`，选中插件，再发一句“这批虚构实验里，哪个耗时最短？”** Mac 上的 Iris 会查本轮的三条虚构记录，返回实验编号、数值和随机回执。也可以问哪项得分最高、哪项损失最低，或请它向 Mac 说 Hello。开始新一轮试用后样本会改变。

只用虚构资料。Cloudflare 能看到消息内容，ChatGPT 能看到工具返回的结果。不要填写个人资料、文件路径或密钥。

## 在 Mac 上操作

双击 [ChatGPT-Mac.command](ChatGPT-Mac.command) 进入中文菜单。直接回车退出菜单，连接会保留到期。下列命令在 `labs/workers-inbox` 下执行。

| 菜单 | 命令 | 用途 |
| --- | --- | --- |
| 1 | `./trail web up` | 开启新窗口并发送第一封问候。若本轮仍有效，复用原窗口，必要时恢复设备进程，不延长到期时间 |
| 2 | `./trail web approve` | 核对当前网页显示的范围和 16 位配对编号，在本机输入编号。回到原页点击「已核准，允许连接」 |
| 3 | `./trail web check` | 比较近期网关事件、Mac 收件箱和本机生成的回执，显示两项到期时间 |
| 4 | `./trail web note` | 由 Mac 主动发送一封新测试信。再在 ChatGPT 点名插件，请它读取最新问候 |
| 5 | `./trail web revoke` | 撤销网页授权，取消尚未完成的网页任务。保留试用窗口 |
| 6 | `./trail web stop` | 停止设备进程，清除本轮网关记录和本机试用令牌。ChatGPT 内的私人插件、对话和本机测试记录会保留 |

窗口默认两小时，可用 `./trail web up --minutes 30` 缩短。配对页有效五分钟，授权最长一小时，受窗口截止时间限制。授权过期后在 ChatGPT 重新连接原插件并完成新的配对。窗口到期先选 1。Mac 休眠后可以用 `./trail reconnect` 重连。新授权不能查询旧授权的实验回信。

工具调用发生在用户发问时。**当前没有订阅通知。** Mac 寄出的问候保存在网关，用户下次可以主动领取。

## 首次配置

本实验复用 [已准备好的 Cloudflare 实验项目和 Mac 本地模型](STUDIO.md)。运行前需有既有的免费测试 Worker 和 Pages、本机 Wrangler 登录、Node 依赖和已校验的模型。没有配置时将报告缺少的条件。本模式和双机工作台共用同一测试部署，不能同时占用。切换前保存需要保留的记录并结束原窗口。

选 1 以后使用终端打印的完整 HTTPS 地址，在 ChatGPT 中添加私人 MCP 服务器。已安装时直接查找 `SwarmTrail Mac`。本次实际配置如下。

- 使用 Server URL，末尾为 `/mcp`。选择 OAuth 和 User-Defined OAuth Client。
- 填入公开客户端标识 `swarmtrail-chatgpt`，不填 secret，令牌端点认证为 `none`。启用 PKCE S256。
- 仅选择 `mac.read` 和 `mac.send` 两项。它们也是本次使用的基础范围。
- 本次回调为 `https://chatgpt.com/connector_platform_oauth_redirect`。若界面要求不同回调，请先核对兼容性。服务器只支持精确匹配。
- 检查发现的授权服务器、`/authorize`、`/token` 和资源 `/mcp` 均为同一测试站点。在插件中发起连接，进入本轮配对页后选 2。配对编号只在自己的 Mac 上输入。

## 消息怎样往返

```mermaid
sequenceDiagram
    participant C as ChatGPT 私人插件
    participant G as Pages 与 Worker 收件箱
    participant M as Mac 上的 Iris
    M->>G: 主动建立 WSS，发一封随机问候
    C->>G: OAuth 认证后调用 read_mac_message
    G-->>C: 返回 Mac 问候
    C->>G: send_to_mac，附编号和指标
    G->>G: 同一授权内去重并保存
    G-->>M: 推送问题
    M->>M: 持久化并核对本地虚构记录
    M->>G: 按原请求回复，附随机回执
    G-->>C: 返回原请求号和当前结果
    C->>G: 可按请求号回查
    G-->>C: 返回同一条回信
```

- `send_to_mac` 只接受 `WEB-` 加六位数字和 `hello`、`score`、`ms`、`loss` 四选一。每轮最多 24 条不同请求。相同编号和指标重试会得到原请求，不再派发。换指标须用新编号。
- `read_mac_message` 不带参数只读 Mac 最近的固定格式问候。传 `request_id` 只查当前授权的对应任务。它无法列出其他收件箱。
- Mac 通过主动出站的 WebSocket 收到消息。在线时网关最多等待 8 秒，未完成时可稍后凭原号查询。离线待处理时长最多五分钟，受授权和试用截止时间限制。撤权或更换授权会取消未完成的工作。已经开始的本地运算可能完成，网关拒绝接收被取消任务的回信。
- 得分、耗时和损失由本地模型选择查询指标，受限函数排序并给出答案。Hello 路径只回执。Mac 无需暴露公网端口，也没有开放文件浏览、命令执行或通用网络访问工具。
- `./trail web status` 输出最近 64 条脱敏事件。`check` 仅核对仍在近期事件和当前消息页内的记录。“网关已返回”指网关生成了响应，网页最终显示的内容须单独比较。

## 现场记录

2026-12-28，北京时间。Chrome 中的 ChatGPT 完成原生 OAuth 登录、列出工具并读到 Mac 事先发送的 `MAC-393FE7B8`。[脱敏记录](mac-evidence.json) 省略了接入地址、账号、会话链接、配对参数和凭据。

| 问题 | ChatGPT 显示 | Mac 回执 | 网关耗时 | 本机启动次数 |
| --- | --- | --- | ---: | ---: |
| 首问 `WEB-581327`，最高得分 | LAB-352，98 分 | `MAC-3E66364A` | 2.209 秒 | 1 |
| 本人追问 `WEB-581328`，耗时最短 | LAB-538，55 毫秒 | `MAC-264010EE` | 2.274 秒 | 1 |

首问由受控 Chrome 发起，网页另按原号读回相同答案。追问由用户本人在网页发起，用户提供的结果与 Mac 记录一致。两笔均核对了本机收件、模型调用、回信正文及网关关联编号。两次实验使用同一批样本。表中耗时自网关收单至网关返回，不含 ChatGPT 生成回复的时间。首问后收紧了授权到期和可读取问候的边界，保留原授权，追问在更新后完成。

这次验证覆盖 ChatGPT 网页、Cloudflare 和 Mac。未触发定时任务或事件订阅，未通过浏览器搬运回答。没有使用 dtera、临时隧道、付费模型 API 或 unknownpc。其他设备通过 Cloudflare 协作的结果单列于[双机工作台实测](STUDIO-RESULTS.md)。本实验没有更改产品默认网关。
