# 网页会话隔离实机验收

对应 ADO-81 与 ADO-78。本页供未参与开发的人执行，结果尚未填写。只用虚构资料。不要记录令牌、配对编号、设备 `evidence` 以外的本机文件或完整网址。

本地 workerd 已经验证的规则见 [WEB-RESEARCH.md](WEB-RESEARCH.md) 的「网页会话隔离」。这里补的是真实 ChatGPT、Cloudflare、Mac 和 unknownpc 才能回答的部分。

## 准备

1. 三处使用同一提交。在 Mac 的 `labs/workers-inbox` 记录 `git rev-parse --short HEAD`。
2. Mac 执行 `./trail web up`，成功后再执行 `./trail research prepare` 和 `./trail research export`。先开 Mac 窗口，之后的研究部署会保留它。若提示 `another_window`，说明工作台正占用此项目，先由所有者决定是否结束，不要自行关闭。
3. 按 [WEB-RESEARCH.md](WEB-RESEARCH.md)「复现实验」第 1 至 3 步，把安装包交给 unknownpc，在设备上 `prepare`，回到 Mac 用 `./trail research deploy` 部署，再在设备上 `start`。
4. `./trail web status` 与 `./trail research status` 的 `online` 都应为 `true`。
5. 在 ChatGPT 准备两个新对话。对话 M 选 `@SwarmTrail Mac`，用 `./trail web approve` 核准。对话 U 选 `@SwarmTrail Research`，用 `./trail research approve` 核准。

每一步记下：北京时间、对话、标签、完整请求号前 12 位、网页显示原文、`status` 中的 `requests`。`requests` 就是网关累计收下的直接提问数，用来判断有没有多出任务。`status` 只留最近 64 条事件，每组做完就保存一次。

## 实验 1　两个会话同时在途，逆序完成

1. 在 unknownpc 先用 `pgrep -af '_bot .* atlas'` 确认只有本轮一个进程，有多个时停下核对。然后暂停它：`pkill -STOP -f '_bot .* atlas'`。五分钟内必须完成第 4 步，否则任务会到期。
2. 对话 U 输入：`用 ask_experiment 查今天得分第一，标签 WEB-810001。返回请求号，不要重试。` 预期约 8 秒后显示 queued 或 running。
3. 对话 M 输入：`用 send_to_mac 查 score，标签 WEB-810001。返回请求号和答案。` 预期先完成，答案带 `MAC-` 回执。
4. 在 unknownpc 恢复：`pkill -CONT -f '_bot .* atlas'`。对话 U 输入：`用 research_status 查刚才的请求号。` 预期答案带 `UB-` 回执。若设备已断线，等 `online` 恢复再查。
5. 把 M 的请求号给对话 U 用 `research_status` 查，再把 U 的请求号给对话 M 用 `read_mac_message` 查。预期两边都是 `not_found`。
6. 对话 U 输入：`用 ask_experiment 追问，标签 WEB-810002，metric=ms，rank=1，day=same_batch，parent_request_id 填刚才 U 的请求号。` 预期来源编号与首问相同。
7. 再用标签 WEB-810003 追问，但父请求填 M 的请求号。预期 `parent_unavailable`，`./trail research status` 的 `requests` 不增加。

通过条件：同一标签得到两个不同请求号，两边答案和回执不混，第 5 和第 7 步全部被拒，`requests` 在研究入口为 2。

## 实验 2　同一插件的两个对话

这一项用来查明 ChatGPT 的行为，没有预设答案。

1. 保持对话 U 已连接。新开对话 U2，选同一个 `@SwarmTrail Research`，先不要重新授权。
2. 在 U2 用 `research_status` 查实验 1 中 U 的请求号，记录能否读到。
3. 看 `./trail research status` 的事件里有没有新增 `token_issued`。

- 没有新增且能读到：两个对话共用一份授权，网关无法区分它们。记为「同插件多对话未隔离」，交所有者决定是否要做按对话隔离。
- 有新增：再回对话 U 查原请求号，预期旧授权被拒。这说明同一入口不能让两个授权并存。

## 实验 3　撤权

1. 对话 U 先完成一次查询，标签 WEB-830001，记下请求号和 `requests`。
2. Mac 执行 `./trail research revoke`。
3. 对话 U 依次用 `research_status` 查原号、用 `ask_experiment` 提交 WEB-830002。预期都要求重新连接或显示未授权，不显示旧答案。
4. `requests` 不变。unknownpc 上 `python3 -I -B device evidence` 的 `attempts` 不出现 WEB-830002。
5. 对话 M 仍能查到自己的 WEB-810001。

## 实验 4　重新登录与换身份

1. 撤权前先准备一封已回复的来信：unknownpc 执行 `python3 -I -B device letter`，对话 U 用 `list_inbox`、`prepare_reply`、`confirm_reply` 回复「虚构回复 840」，记下确认号和来信号。这一步要在实验 3 第 2 步之前做。
2. 实验 3 之后，在 ChatGPT 重新连接 `@SwarmTrail Research` 并核准。
3. 用新登录依次执行下表，每次之后核对 `requests` 不变。

| 操作 | 预期 |
|---|---|
| `research_status` 查 WEB-830001 的请求号 | `not_found` |
| 以该请求号为父请求追问，标签 WEB-840001 | `parent_unavailable` |
| 用原标签 WEB-830001 原样重提 | `tag_in_use` |
| `confirm_reply` 重放旧确认号 | `confirmation_expired`，不出现「虚构回复 840」 |
| `message_status` 查来信号 | 显示已回复和签收状态，`reply.body` 为 `null` |

4. 新登录提交 WEB-840002，预期正常完成。
5. 换身份：用另一个 ChatGPT 账号连接同一插件并核准，重复第 3 步。随后回到原账号查询，预期原账号已被替换。没有第二个账号时记为未测，不能用重新登录代替。

## 实验 5　授权自然到期

1. 完成一次查询，记下请求号和 `./trail research status` 的 `grantUntil` 与 `end`。两者至少相差 10 分钟，才能区分授权到期和窗口结束。授权最长一小时，窗口两小时，所以登录要在窗口开启后 50 分钟内完成。
2. 不撤权，不重新登录，等到 `grantUntil` 过后 1 分钟。
3. 对话 U 查原号并提交 WEB-850001。预期都要求重新连接，不显示旧答案。
4. `status` 此时仍能返回，`grantUntil` 为 `null`，`requests` 不变。若返回 `closed`，说明窗口已结束，本项作废重做。
5. 重新登录后查原号，预期 `not_found`。

## 核对与收尾

1. unknownpc 的 `python3 -I -B device evidence` 输出通过可信通道送入 Mac 的 `./trail research check`。每个已完成标签的 `starts` 应为 1。Mac 一侧用 `./trail web check`。
2. 被撤权或取消的任务会让 `check` 报 `execution_not_confirmed` 或 `incomplete_or_ambiguous`，所以在实验 3 之前先跑一次并保存。
3. 所有者同意后收尾：unknownpc 执行 `python3 -I -B device stop`，Mac 执行 `./trail research close` 和 `./trail web stop`。

任何一次读到另一会话或旧授权的内容，或者被拒的调用增加了 `requests` 或设备 `attempts`，本项即不通过。保存时间、请求号前缀和网页截图后停止。
