# 用命令行和程序收发留言

## 差距表

2027-01-01，读基线 `9bd7a80` 的代码得出。行号都是该基线的。表里写的是补齐以前的情况，补齐以后见下文。

| 要求 | 基线 | 依据 |
| --- | --- | --- |
| 找到可联系的对象 | 部分有，只有文字 | `studio/pair.py:150` `status`；撤销和在线的判断在 `studio/shown.py:93` |
| 发留言并拿到原号 | 部分有。成功时已输出一行 `{"id","key"}`；失败只有文字，还把原文打到标准错误 | `studio/pair.py:58`、`:89`、`:182` |
| 指定收件人 | 没有。发给这次配对里的其他电脑，现在只有一台 | `studio/pair.py:75` |
| 按原号查结果 | 部分有，只有文字。只读、不重发 | `studio/pair.py:95`；网关 `src/mailbox.mjs` 的 `status` |
| 按原号取回回复 | 没有。`receipt` 只写「已回复」，正文要到 `inbox` 里自己对 | `studio/shown.py:121`、`studio/pair.py:145` |
| 拿回复号来查时明确拒绝 | 没有。当作不认识的编号去问网关 | `studio/pair.py:99` |
| 未决的单独列出，不联网 | 已有，只有文字 | `studio/pair.py:131` |
| 签收未知不写成没送达 | 已有 | `studio/shown.py:14` |
| 从退出码分清结果 | 没有。出错一律 1，参数错误 2；`receipt` 查到什么都是 0 | `trail:86`、`trail:92` |
| 固定的错误类别 | 部分有。有稳定的代号和中文说明，没有归类 | `studio/pair.py:295`、`:386` |
| 一次说清接入卡在哪 | 没有。分散在 `status`、`receipt` 和报错里 | `studio/pair.py:150`、`:95` |
| 命令用完就退出 | 已有 | `trail:80` |
| 重开后按原号查到同一条 | 部分有。来信先写盘再签收，按原号能跨配对找到；回复正文同上 | `studio/endpoint.py:179`、`:321` |
| 不开收信程序也能收新回复 | 没有。网关只经连接推送，收信程序要在线 | `studio/endpoint.py:243`、`src/mailbox.mjs` 的 `pump` |
| 给程序调用者的示例 | 没有 | |

## 怎么用

在 Linux 上把 `./trail` 换成 `python3 -I -B trail`。先按[使用说明](LETTERS.md)配对。本页只写虚构内容。

| 想做什么 | 命令 | 联网 |
| --- | --- | --- |
| 找可联系的对象 | `./trail pair status --json` | 问一次网关 |
| 发一条 | `./trail pair say --json --yes --to bot-b -- "内容"` | 提交一次 |
| 按原号查结果、取回复 | `./trail pair receipt 原号 --json` | 没有结论时问一次，有结论时只读本机 |
| 列出还没有结果的 | `./trail pair pending --json` | 不联网 |
| 列出收到的来信 | `./trail pair inbox --json` | 不联网 |
| 卡在哪里 | `./trail pair diagnose [原号] [--json]` | 问一到两次网关 |

- **不加 `--json` 时，原有命令的文字、`say` 成功时那一行 JSON 和退出码（失败 1，参数错误 2）都不变。** 下面的退出码只用于 `--json` 和新命令 `diagnose`。
- 原号是 `say` 返回的 `confirmed.key`。来信、回复和网关消息各有自己的编号 `id`。拿 `id` 来查会被拒绝，代号 `not_original`。
- **旧号只能查。** 没有重发命令。调用方自己超时或被中断、没拿到原号时，先看 `pending`，不要直接再发。
- 命令做完就退出。收到过的回复已写在本机，收信程序没开、网关连不上、重启以后，按原号都能取回同一条。
- **收新回复要让收信程序在线**：`pair start`，收到后可以 `pair stop`。网关只向在线的连接推送，命令本身不收信。
- `say` 的内容写在命令参数里，同一台电脑上的其他程序可能从进程列表看到。

### 给程序的最短示例

[`examples/ask.py`](examples/ask.py) 只用标准库：发一条、先印出原号、最多等约 30 秒取回复。Linux 的程序包里也有它。

```sh
python3 -I -B examples/ask.py bot-b "虚构问题"
python3 -I -B examples/ask.py --again 原号
```

## 输出

标准输出只有一行 ASCII JSON，标准错误为空。退出码非 0 时也从标准输出读。

| 字段 | 含义 |
| --- | --- |
| `format`、`version` | 固定为 `swarmtrail-pair` 和 1。删字段或改含义才升版本，加字段不升。请忽略不认识的字段 |
| `command`、`exit_code` | 哪条命令；与进程退出码相同 |
| `state` | 结论，见下表。连不上时是最后知道的结论。列表是 `listed`；`status` 是 `ready` 或错误类别；`diagnose` 是第一项发现 |
| `confirmed` | **已确认的事实**。某项是 `null` 表示不知道，不表示没有 |
| `unknown` | **未知**的事项：`accepted` 是否入库、`signed` 是否签收、`delivered` 对方是否已存下、`reply` 有没有回复、`peers` 对方现状、`earlier_same_text` 同样内容的上一条结果不明 |
| `error` | **错误**，没有就是 `null`。`kind` 见退出码表，`code` 是具体代号。可能另有 `retry_at`、`connection`、`cause` |
| `seen_at` | 上次得到网关答复的时间，毫秒 |
| `next` | 给人看的下一步，文字可能调整，程序不要据此判断 |

`confirmed` 里关于一条留言的字段：

| 字段 | 含义 |
| --- | --- |
| `key`、`id` | 原号；网关给这条的消息编号 |
| `by`、`kind`、`reply_to` | `me` 本方写的；`letter` 或 `reply`；它回的是哪条来信 |
| `accepted`、`accepted_at`、`until` | 网关是否已保管、何时、保管到何时 |
| `handed_over` | 到 `seen_at` 为止，网关有没有把它交给对方的连接 |
| `signed_at`、`ended_at` | 对方签收的时间；停止投递的时间 |
| `replies` | 对方的回复，每条有自己的 `id`、`by`（`peer`）和 `reply_to`。**`reply_to` 等于上面的 `id` 才是回这条的** |

`inbox` 的每条来信另有 `my_replies`，是本方回过它的原号。`status` 的 `peers` 里，`name` 用于 `--to`，`can_write` 为真才可联系；对方离线也可以写，网关会保管。

## 一条留言的结论

| `state` | 退出码 | 说明 |
| --- | --- | --- |
| `accepted` | 0 | 留言已被网关接受。**签收未知，不等于没送达** |
| `signed` | 0 | 留言已到对方电脑。不表示已读或已处理 |
| `replied` | 0 | 留言有对方的回复，在 `replies` 里 |
| `unknown` | 5 | 留言结果未知：没有得到答复、没有记录、有冲突，或本机没有这个原号。有冲突的回复不列出 |
| `expired` | 6 | 留言已到期。`unknown` 有 `delivered` 时对方可能已存下 |
| `cancelled` | 6 | 留言已取消，同上 |
| `stopped` | 6 | 留言因撤销停止投递，同上 |
| `not_sent` | 7 | 留言没有从本机发出。`say` 被拒绝或连不上时也是它，退出码改用错误类别的 |

**退出码 0 只表示这次查到了，不表示对方已签收。** 要看 `state`。

## 退出码

| `error.kind` | 退出码 | 说明 |
| --- | --- | --- |
| `input` | 2 | 参数、编号或内容不对，没有执行 |
| `refused` | 3 | 网关明确拒绝，例如今天已写满 |
| `unauthorized` | 3 | 网关不认这台电脑的凭证 |
| `unreachable` | 4 | 连不上。`say` 得到它就是没有发出 |
| `unknown` | 5 | 结果未知，或没有这个对象 |
| `revoked` | 6 | 本机或对方已被撤销 |
| `setup` | 7 | 本机还没配对、记录损坏或版本不同 |
| `busy` | 7 | 本机正在处理别的命令，可以重试同一条查询 |
| `internal` | 1 | 本机程序出错。发送时得到它，先查 `pending` |

`error` 非空时按它的类别退出，否则按 `state`。完整代号在 [`studio/machine.py`](studio/machine.py) 的 `KIND`。非 0 的输出不含任何留言正文，任何输出都不含凭据。

**和离线演练包的差别**　演练包里 2 是参数错误，3 是可见但不可联系，5 是缺证、冲突、不可见与查无对象，这里大体相同。不同的有：已撤销、到期和取消单独用 6；对方撤销后是 6，不是 3；拿回复号来查是 2，不是 5；本机没准备好用 7；内部错误沿用真实程序的 1。本机没写过的原号和别处的编号，输出完全一样，也不去问网关。

## 诊断

`diagnose` 只读。它问网关两台的状况和未决留言的状态，**不产生新留言，不签收，不取消，不重发**。网关在处理任何请求时会顺便结清已到期的留言，本机会记下这次看到的状况和时间。

| `findings` 里的 `code` | 情况 | 下一步 |
| --- | --- | --- |
| `network` | 本机连不上网关 | 核对网络和代理，稍后按原号再查 |
| `peer_offline` | 对方电脑不在线 | 照常写，请对方执行 `pair start` |
| `receiver_off` | 本机收信程序没有运行 | `pair start` |
| `unauthorized`、`wrong_key`、`wrong_grant`、`not_paired` 等 | 未授权 | 在 Mac 上核对配对，需要时重新配对 |
| `revoked`、`no_recipient`、`pairing_gone` | 本机或对方已撤销 | 按 `said` 里的步骤重新配对或重装 |
| `held` | 网关在保管，还没有交给对方 | 等对方上线 |
| `unsigned` | 已交给对方，签收未知 | 稍后再查或直接问对方 |
| `ready` | 没有发现问题 | |

带原号时，退出码就是那一条的。不带原号时，退出码只说现在能不能收发。

## Connector 管理命令的命名建议

本次没有实现。建议单独用 `trail connector`，不放进 `trail pair`，避免和两台电脑的配对混淆：`connector list`、`connector show 名称`、`connector add 名称`、`connector check 名称`（只读）、`connector remove 名称`。查询类同样支持 `--json`，用同一套外层字段和退出码。

## 复跑和范围

依赖按 [ci/M2.md](../../ci/M2.md) 备好，在 `labs/workers-inbox` 里执行：

```sh
python3 -I -B test/local_cli.py --isolated       # 真实进程和本机 workerd，一台机器扮两端，约一分钟
python3 -I ../../ci/m2.py program                # 含 test_machine.py
```

- `local_cli.py` 比对网关和两台的全部留言与投递记录，证明查询没有新写入；同一场里另写一条，证明这个比对看得见变化。
- 没有验证：两台真实电脑、macOS 本身、真实 Cloudflare、真实网络和代理。
- 还没有做：不开收信程序、由命令一次性取回新回复；`cancel` 等其他命令的 `--json`；从标准输入读正文；Connector 管理命令。
