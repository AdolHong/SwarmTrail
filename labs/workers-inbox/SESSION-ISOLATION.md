# 授权隔离实机验收

> **不在 M2 范围，默认不开放。** 早期实验的记录，代码保留。M2 只有[两台电脑互发留言](LETTERS.md)，本页的命令在那里用不了。文中提到的真机步骤没有做，也不安排。

对应 ADO-81 与 ADO-78。本页供未参与开发的人执行，结果尚未填写，步骤也还没有在真机上试过。只用虚构资料。不要记录令牌、配对编号或完整网址。

## 先分清授权和对话

- **授权**是一次网页登录换来的令牌。网关按授权隔离请求、答案和追问。
- **对话**是 ChatGPT 里的一个聊天。网关收不到对话标识，**不提供按对话隔离**。同一授权下的另一个调用方，给出请求号就能读到答案。
- 新授权仍能看到窗口内的来信正文、已回复状态和签收状态，这是预期行为，不算失败。它不能看到旧授权的请求、答案和回复正文。

本地已验证的规则见 [WEB-RESEARCH.md](WEB-RESEARCH.md) 的「授权之间的隔离」。

## 准备

1. 三处使用同一提交。在 Mac 的 `labs/workers-inbox` 记录 `git rev-parse --short HEAD`。
2. Mac 执行 `./trail web up`，成功后再执行 `./trail research prepare` 和 `./trail research export`。先开 Mac 窗口，之后的研究部署会保留它。若提示 `another_window`，说明工作台正占用此项目，先由所有者决定是否结束，不要自行关闭。
3. 按 [WEB-RESEARCH.md](WEB-RESEARCH.md)「复现实验」第 1 至 3 步，把安装包交给 unknownpc，在设备上 `prepare`，回到 Mac 用 `./trail research deploy` 部署，再在设备上 `start`。
4. `./trail web status` 与 `./trail research status` 的 `online` 都应为 `true`。
5. 在 ChatGPT 准备两个新对话。对话 M 选 `@SwarmTrail Mac`，用 `./trail web approve` 核准。对话 U 选 `@SwarmTrail Research`，用 `./trail research approve` 核准。

## 每组实验都要记的数

每组开始前和结束后各取一次，**只比较本组增量**，不要用累计值判断。

1. 网关：`./trail research status`。`requests` 是直接提问，`delegations` 是定向委托。`work` 另列 `jobs`（任务）、`claims`（领取）、`clearances`（获准启动）、`starts_reported`（设备随结果上报的启动）和 `results_refused`（结果交来时已失权或到期，没有收下）。`events` 只留最近 64 条，不能用来计数。
2. 设备：在 unknownpc 的解包目录执行 `python3 -I -B device evidence`，取 `counts`。`records` 是执行记录行数，`claims` 是领取数，`starts` 是**实际启动次数**，要有动作时间或执行结果才计入。`starts_unsure` 是只有启动标记的次数，正在执行或无法确定，不计为启动，也不能当作没有启动。任务都结束后它仍增加的，按[人工核对](LEASE-DECISIONS.md#结果未知时人工核对)处理。`claims` 为 `null` 表示旧记录没有保存领取数。`attempts` 列表会略去部分记录，不能用来计数。

**是否启动只看设备的 `starts`。** 领取、获准启动和执行记录行数都不是启动，不能代替它。网关的 `starts_reported` 只作对照，启动后没能交回结果的不会计入。结果被拒不表示没有启动。

样本日期所在的目录：

```sh
SPACE=$(python3 -I -c 'import json; print(json.load(open("manifest.json"))["space"])')
ST="$HOME/.local/share/swarmtrail/workers-lab/studio/$SPACE"
```

同时记下北京时间、对话、标签、请求号前 12 位和网页显示原文。

## 实验 1　先查到排名，再追问

1. 对话 U 输入：`用 ask_experiment 查 score 第一，day=yesterday，标签 WEB-810001，parent_request_id=null。` 样本日期是样本生成时的前一天，跨过零点后 `yesterday` 会查不到。
2. 在 unknownpc 执行 `cat "$ST/fixture.date.json"`，取其中的 `day` 作为样本日期。若第 1 步返回 `missing`，必须换新标签 WEB-810002，并把 `day` 写成这个日期再问一次。沿用旧标签会得到 `tag_in_use`。这次多问会使 `requests`、`jobs` 和设备 `starts` 各多 1，属于预期。
3. 必须先得到 `result_type=ranking`，且 `sample_date` 与样本日期一致，才能继续。`missing` 不能作为追问的父请求。
4. 对话 U 追问：`用 ask_experiment，标签 WEB-810003，metric=ms，rank=1，day=same_batch，parent_request_id 填刚才返回 ranking 的请求号。` 预期 `ranking`，来源编号与首问相同。

通过条件：来源和日期相符。`requests`、`jobs` 和设备 `starts` 的增量都等于本组实际提问数，即 2，若因 `missing` 多问过 WEB-810002 则为 3。

## 实验 2　两份授权同时在途，逆序完成

1. 在 unknownpc 用 `pgrep -af '_bot .* atlas'` 确认只有本轮一个进程，有多个时停下核对。然后暂停它：`pkill -STOP -f '_bot .* atlas'`。五分钟内必须完成第 4 步，否则任务会到期。
2. 对话 U 输入：`用 ask_experiment 查 score 第一，day 填样本日期，标签 WEB-820001，parent_request_id=null。返回请求号，不要重试。` 预期约 8 秒后显示 queued。
3. 对话 M 输入：`用 send_to_mac 查 score，标签 WEB-820001。返回请求号和答案。` 预期先完成，答案带 `MAC-` 回执。
4. 在 unknownpc 恢复：`pkill -CONT -f '_bot .* atlas'`。对话 U 用 `research_status` 查原请求号，预期答案带 `UB-` 回执。若设备已断线，等 `online` 恢复再查。
5. 把 M 的请求号给对话 U 用 `research_status` 查，再把 U 的请求号给对话 M 用 `read_mac_message` 查。预期都是 `not_found`。
6. 对话 U 用标签 WEB-820002、`day=same_batch` 追问，父请求填 M 的请求号。预期 `parent_unavailable`。

通过条件：同一标签得到两个请求号，答案和回执不混。研究入口的 `requests`、`jobs` 和设备 `starts` 各增加 1。

## 实验 3　同一插件的两个对话

只记录事实，没有通过或不通过。**不要在这一步重新登录。** 若 ChatGPT 要求连接或授权，不要点，记下「要求连接」并结束本组。

1. 记下 `./trail research status` 的 `grantUntil`。
2. 新开对话 U2，选同一个 `@SwarmTrail Research`，用 `research_status` 查实验 1 中 ranking 的请求号。
3. 再取一次 `status`，分别填写下面两项。两项互不推断。

| 观察 | 怎么看 | 结果 |
|---|---|---|
| 是否签发了新授权 | `grantUntil` 是否改变，`events` 是否新增 `token_issued` | |
| U2 能否读到旧请求号 | 网页原文是答案、`not_found` 还是要求连接 | |

没有新授权且能读到，说明两个对话共用一份授权。这符合网关目前的设计，交所有者决定是否要做按对话隔离。若已签发新授权，对话 U 的旧授权会失效，做实验 4 前要在对话 U 重新连接并核准。

## 实验 4　先完成合法回复，再撤权

撤权前，在对话 U 当前授权下依次完成下面几步。

1. unknownpc 执行 `python3 -I -B device letter`。对话 U 用 `list_inbox` 取得来信号。
2. 对话 U 用 `prepare_reply` 起草「虚构回复 840」，核对后用 `confirm_reply` 发送。记下确认号和回复号。
3. 同一授权下再用同一确认号调用一次 `confirm_reply`。预期 `duplicate=true`，回复号不变。
4. 用 `message_status` 查来信号。预期 `delivered=true`，有签收时间，能看到自己写的正文。unknownpc 的 `device evidence` 中 `replies` 只有一份。
5. 用标签 WEB-840001 按样本日期完成一次 ranking 查询，记下请求号。
6. 现在运行一次「核对」并保存。撤权之后被取消的任务会让核对报错。

然后撤权。

7. 重新取一次计数，再在 Mac 执行 `./trail research revoke`。
8. 对话 U 查 WEB-840001 的请求号，提交新标签 WEB-840002，再重放旧确认号。预期都要求重新连接，不显示旧内容。此时不要点连接。
9. 再取一次计数。

通过条件：第 7 到第 9 步之间 `requests`、`delegations`、`jobs` 和设备 `records`、`starts`、`starts_unsure` 的增量全为 0。对话 M 仍能查到自己的 WEB-820001。

## 实验 5　新授权

1. 在对话 U 重新连接并核准。取一次计数。
2. 依次执行下表，然后再取一次计数。

| 操作 | 预期 |
|---|---|
| `research_status` 查 WEB-840001 的请求号 | `not_found` |
| 以该请求号为父请求追问，用从未用过的新标签 WEB-850001，`day=same_batch` | `parent_unavailable` |
| 用旧标签 WEB-840001 原样重提 | `tag_in_use` |
| `confirm_reply` 重放旧确认号 | `confirmation_expired`，不出现「虚构回复 840」 |
| `message_status` 查来信号 | 能看到来信正文、已回复和签收状态，`reply.body` 为 `null` |

   旧标签会先被判为冲突，看不出旧父请求是否被拒，所以这两行要分开做。
3. 通过条件：`requests`、`delegations`、`jobs` 和设备 `records`、`starts`、`starts_unsure` 的增量全为 0。随后用标签 WEB-850002 按样本日期提问，应正常完成，`requests`、`jobs` 和设备 `starts` 各增加 1。
4. 换身份：用另一个 ChatGPT 账号连接同一插件并核准，先重新取一次计数，再重复第 2 步。旧请求号换成第 3 步的，追问用从未用过的新标签 WEB-850003，旧标签一行用 WEB-850002。没有第二个账号时记为未测，不能用重新登录代替。

## 实验 6　授权自然到期

授权最长一小时，窗口两小时。登录要在窗口开启后 50 分钟内完成，否则另开窗口单独做。

1. 完成一次 ranking 查询，记下请求号、`grantUntil` 和 `end`。`end` 至少要比 `grantUntil` 晚 10 分钟。**等这次查询完成后重新取一次计数，作为本组基线。** 不要用提问之前的数。
2. 不撤权，不重新登录。等到 `grantUntil` 过后，**再多等 1 分钟**。
3. 先取 `./trail research status`。必须正常返回 `requests` 等字段，`grantUntil` 为 `null`，且当前时间早于 `end`。若返回 `closed`，窗口已经结束，本组作废重做。
4. 对话 U 查原请求号，再提交新标签 WEB-860001。预期都要求重新连接，不显示旧答案。此时不要点连接。
5. 再取一次计数。窗口仍须开着，与第 1 步的基线相比，`requests`、`delegations`、`jobs` 和设备 `records`、`starts`、`starts_unsure` 的增量全为 0。
6. 重新连接并核准后查原请求号，预期 `not_found`。

## 核对与收尾

1. 核对：unknownpc 的 `python3 -I -B device evidence` 输出通过可信通道送入 Mac 的 `./trail research check`。`checked` 中每个已完成标签的 `starts` 应为 1，取自设备执行记录。`totals` 分列网关与设备的累计数。Mac 一侧用 `./trail web check`。
2. 所有者同意后收尾：unknownpc 执行 `python3 -I -B device stop`，Mac 执行 `./trail research close` 和 `./trail web stop`。

除实验 3 外，读到另一份授权的请求、答案或回复正文，或被拒的调用使 `requests`、`delegations`、`jobs` 或设备 `records`、`starts` 增加，即不通过。保存时间、请求号前缀和网页截图后停止。
