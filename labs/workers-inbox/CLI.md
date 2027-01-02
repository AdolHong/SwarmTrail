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
| 发一条 | `printf %s '内容' \| ./trail pair say --json --yes --stdin --to bot-b` | 提交一次 |
| 收一次信（会签收） | `./trail pair fetch [--json]` | 连一次，最长约一分钟 |
| 按原号查结果、取回复 | `./trail pair receipt 原号 --json` | 没有结论时问一次，有结论时只读本机 |
| 列出还没有结果的 | `./trail pair pending --json` | 不联网 |
| 列出收到的来信 | `./trail pair inbox --json` | 不联网 |
| 取消还没签收的 | `./trail pair cancel 原号 --json` | 提交一次。结果不明时再只读查一次 |
| 卡在哪里 | `./trail pair diagnose [原号] [--json]` | 问一到两次网关 |

- **不加 `--json` 时，原有命令的文字、`say` 成功时那一行 JSON 和退出码（失败 1，参数错误 2）都不变。** 下面的退出码只用于 `--json` 和新命令 `diagnose`、`fetch`。
- 原号是 `say` 返回的 `confirmed.key`。来信、回复和网关消息各有自己的编号 `id`。拿 `id` 来查会被拒绝，代号 `not_original`。
- **旧号只能查。** 没有重发命令。调用方自己超时或被中断、没拿到原号时，先看 `pending`，不要直接再发。
- 命令做完就退出。收到过的回复已写在本机，收信程序没开、网关连不上、重启以后，按原号都能取回同一条。
- **收新回复有两种办法**：`pair fetch` 收一次就退出；`pair start` 让收信程序一直在线。两种只用一种，收信程序已在线时 `fetch` 不另外连接，说明后返回 0。
- **`fetch` 会签收，查询类命令都不收信，也不签收。** 另外，`say --reply` 回复一条还没签收的来信时，会先签收那一条。
- **`say --json` 和 `--stdin` 都不算人写的**，信照常送达，但占自动信的限额，也不能凭它唤醒助手。由某封来信触发时，用 `--auto 来信编号` 写明，编号取 `inbox` 里的 `id`。没有「我是人」的开关，原因见[谁算人写的](LIMITS.md#谁算人写的)。
- 正文从标准输入传：`say --stdin --yes`。写在命令里的内容，同一台电脑上的其他程序可能从进程列表看到。两种写法要选一个，都给或都不给会被拒绝。标准输入的内容原样发出，末尾的换行也算；要是 UTF-8，最长 4000 字。没有发出时不显示读到的内容。

### 给程序的最短示例

[`examples/ask.py`](examples/ask.py) 只用标准库：从标准输入读内容，发一条、先印出原号、等约 30 秒取回复。收信程序没开时用 `fetch` 取，做完什么都不留在后台。Linux 的程序包里也有它。

```sh
printf %s '虚构问题' | python3 -I -B examples/ask.py bot-b
python3 -I -B examples/ask.py --again 原号
```

## 输出

标准输出只有一行 ASCII JSON，标准错误为空。退出码非 0 时也从标准输出读。

| 字段 | 含义 |
| --- | --- |
| `format`、`version` | 固定为 `swarmtrail-pair` 和 1。删字段或改含义才升版本，加字段不升。请忽略不认识的字段 |
| `command`、`exit_code` | 哪条命令；与进程退出码相同 |
| `state` | 结论，见下表。连不上时是最后知道的结论。列表是 `listed`；`fetch` 是 `fetched`、`receiving`（收信程序已在线）或错误类别；`status` 是 `ready` 或错误类别；`diagnose` 是第一项发现 |
| `confirmed` | **已确认的事实**。某项是 `null` 表示不知道，不表示没有 |
| `unknown` | **未知**的事项：`accepted` 是否入库、`cancelled` 取消有没有生效、`signed` 是否签收、`delivered` 对方是否已存下、`reply` 有没有回复、`peers` 对方现状、`letters` 还有没有来信、`earlier_same_text` 同样内容的上一条结果不明 |
| `error` | **错误**，没有就是 `null`。`kind` 见退出码表，`code` 是具体代号。可能另有 `retry_at`、`connection`、`cause`、`set_by` |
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

`status`、`diagnose`、`inbox` 和 `pending` 另有 `place`：`stage` 是 `active` 表示程序目录和配对都正常，其他值见[目录不对或正在换机](#目录不对或正在换机)；`said` 是给人看的说明，没有就是 `null`。

`inbox` 的每条来信另有 `my_replies`，是本方回过它的原号。`status` 的 `peers` 里，`name` 用于 `--to`，`can_write` 为真才可联系；对方离线也可以写，网关会保管。

## 收一次信

`fetch` 用收信程序的同一套代码：连上网关，每条来信先写进本机，再签收，当时等着的收完就退出。

- **什么时候结束**　已交来的都处理完，又问过一次，再等 1 秒仍没有新的。正在写的下一条可能没赶上，再执行一次就会收到。
- **时限**　60 秒后不再开始新的请求，正在进行的那一个最多再等约 12 秒。到时限返回 5，代号 `time_up`。
- **收到一半被中断**　已写进本机的都在，再执行一次会补上签收和剩下的，不会重复入账。断开后网关可能要过一会儿才放开原来的连接，这时会等最多 10 秒，仍不行就返回 7，代号 `already_connected`，过约 90 秒再试。
- **同时执行两个**　只有一个收信，另一个返回 7。收信期间，别的要联网的命令也会报忙。这几秒里 `inbox` 的 `receiver_running` 也是真。

| `confirmed` 的字段 | 含义 |
| --- | --- |
| `received`、`signed` | 这次新收下几条；签收几条，含上次收下还没签收的 |
| `complete` | 真：当时等着的都收下并签收了。假：可能还有，`unknown` 里有 `letters`。`null`：没有由这条命令收信 |
| `letters` | 新收下的来信，字段同 `inbox`。退出码非 0 时不含正文，用 `inbox` 看 |

有来信没通过核对或还没签收，返回 5，代号 `letters_open`。收信程序开着却没有确认连上网关，返回 4，代号 `receiver_offline`，不另开连接。

## 取消

`cancel --json` 只提交一次取消，**从不重试**。

| 结果 | `state` | `error.code` | 退出码 |
| --- | --- | --- | --- |
| 取消成功，或以前已经取消 | `cancelled` | 无 | 6 |
| 已签收、到期或停止，取消不了 | 实际的结论 | `already_final` | 3 |
| 没有得到答复，再查一次仍看不出 | 最后知道的 | `cancel_unknown`，原因在 `cause` | 5 |
| 没有连上，取消没有发出 | 最后知道的 | `network` | 4 |
| 本机没有这个原号，或属于以前的配对 | 最后知道的 | `not_found`、`old_pairing` | 5 |

- **判断成功要看 `state` 是 `cancelled` 而且 `error` 是 `null`**，不要只看退出码：撤销和到期也是 6。沿用同一张表，所以成功不是 0。
- 没有得到答复时会接着只读查一次。查到已取消就按成功返回，查到已签收就是 `already_final`。
- 得到 `cancel_unknown` 以后用 `receipt` 查，不要再取消一次。

## 目录不对或正在换机

一台 Linux 换新 Mac 时，可能同时有新旧两个程序目录。带不带 `--json`，判断都是同一处做的（`studio/shown.py` 的 `Place`），结论一样，说明文字在 `next` 和 `place.said` 里。

| `error.code` | 情况 | 退出码 |
| --- | --- | --- |
| `wrong_folder` | `say`、`fetch`、`cancel` 在动作之前就停下了，没有发出，也没有改动 | 7 |
| `not_asked` | `status`、`diagnose`、`receipt` 只看了本机记录，没有去问服务。`state` 是最后知道的 | 7 |
| `not_paired_here` | 还没有配对，可能已经登记在等批准 | 7 |
| `not_joined_yet`、`join_first`、`missing_manifest` | 还没接入，还没登记，或不在程序包目录里。来自不带 `--json` 的接入命令 | 7 |

`place.stage`：`fresh` 新目录还没登记，`waiting` 已登记等批准，`misplaced` 在等批准但进错了目录，`elsewhere` 这是以前配对的目录，`unclear` 读不出来。旧配对已撤销时，退出码是 6，`next` 里写的是换机的下一步。做法见[换新 Mac](LETTERS-MORE.md#换新-mac)。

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

**退出码 0 只表示这次查到了，不表示对方已签收。** 要看 `state`。`cancel` 怎样算成功，见[取消](#取消)。

## 退出码

| `error.kind` | 退出码 | 说明 |
| --- | --- | --- |
| `input` | 2 | 参数、编号或内容不对，没有执行 |
| `refused` | 3 | 网关明确拒绝，例如今天已写满 |
| `unauthorized` | 3 | 网关不认这台电脑的凭证 |
| `unreachable` | 4 | 连不上。`say` 得到它就是没有发出 |
| `unknown` | 5 | 结果未知，或没有这个对象 |
| `revoked` | 6 | 本机或对方已被撤销 |
| `setup` | 7 | 本机还没配对、目录不对或正在换机、记录损坏、缺组件或版本不同 |
| `busy` | 7 | 本机正在处理别的命令，或网关还留着刚断开的连接。可以稍后重试 |
| `internal` | 1 | 本机程序出错。发送时得到它，先查 `pending` |

`error` 非空时按它的类别退出，否则按 `state`。完整代号在 [`studio/machine.py`](studio/machine.py) 的 `KIND`。非 0 的输出不含任何留言正文，任何输出都不含凭据。

**和离线演练包的差别**　演练包里 2 是参数错误，3 是可见但不可联系，5 是缺证、冲突、不可见与查无对象，这里大体相同。不同的有：已撤销、到期和取消单独用 6；对方撤销后是 6，不是 3；拿回复号来查是 2，不是 5；本机没准备好用 7；内部错误沿用真实程序的 1。本机没写过的原号和别处的编号，输出完全一样，也不去问网关。

## 超出限额

没有保存，也没有发出，不会自动重发。数值和恢复办法见 [LIMITS.md](LIMITS.md)。`retry_at` 是最早恢复的时间，没有就表示等也不会恢复。`set_by` 是谁的限制：`gateway` 总限额，`sender` 本方自己设的，`receiver` 对方设的。

| `error.code` | 情况 | 退出码 |
| --- | --- | --- |
| `letter_limit`、`auto_letter_limit` | 24 小时内的新信，或其中自动发出的，已到上限 | 3 |
| `reply_limit`、`auto_reply_limit` | 这段往来的回复，或其中自动的，已经用完 | 3 |
| `letter_paused` | 有一方暂停了信 | 3 |
| `recipient_limit`、`hands_limit`、`passes_limit`、`letter_unavailable` | 收件人太多，或转发不合规则。现在的命令不会遇到 | 3 |
| `rule_limit` | 24 小时内放宽太多次。来自不带 `--json` 的 `./trail limits` | 3 |
| `bad_rule` | 收紧的数值不对，同上 | 2 |
| `bad_cause` | `--auto` 后面不是来信编号，没有执行 | 2 |

## 没有许可

`no_grant`，退出码 3：现在没有给对方留言的许可，可能已被撤销、到期或用完。没有保存，也没有发出，以后也不补发。查看、申请和批准用 `./trail grants`，同样支持 `--json`，见 [GRANTS.md](GRANTS.md#命令)。撤销以后还有几次唤醒可能启动，用 `./trail grants live --json` 查。

## 诊断

`diagnose` 只读。它问网关两台的状况和未决留言的状态，**不产生新留言，不签收，不取消，不重发**。网关在处理任何请求时会顺便结清已到期的留言，本机会记下这次看到的状况和时间。

| `findings` 里的 `code` | 情况 | 下一步 |
| --- | --- | --- |
| `network` | 本机连不上网关 | 核对网络和代理，稍后按原号再查 |
| `peer_offline` | 对方电脑不在线 | 照常写，请对方执行 `pair start` |
| `receiver_off` | 本机收信程序没有运行 | `pair fetch` 收一次（会签收），或 `pair start` |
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
python3 -I -B test/local_fetch.py --isolated     # 两台都不开收信程序
python3 -I ../../ci/m2.py program                # 含 test_machine.py
```

- `local_cli.py` 比对网关和两台的全部留言与投递记录，证明查询没有新写入；同一场里另写一条，证明这个比对看得见变化。
- 没有验证：两台真实电脑、macOS 本身、真实 Cloudflare、真实网络和代理。
- 还没有做：其他命令的 `--json`；Connector 管理命令。
