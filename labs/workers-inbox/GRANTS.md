# 网关里的授权

规则见 [RULES.md](../m3_rules/approvals/RULES.md)，行为以那里的 `model.py` 为准。

代码是 [`src/grants.mjs`](src/grants.mjs)，由 [`src/mailbox.mjs`](src/mailbox.mjs) 在存信的同一个事务里调用。协议见 [PROTOCOL.md](../connector/PROTOCOL.md)，限额见 [LIMITS.md](LIMITS.md)。

## 首版有什么

| 有 | 没有，遇到就明确拒绝（`not_supported`） |
| --- | --- |
| 一位所有者 | 多个审批人 |
| 送普通留言（`contact`） | 查阅、转发 |
| 请求唤醒，分两项各批各的：交给已有会话（`wake.session`），启动新会话（`wake.new`） | 观测的采集、查询、订阅和按字段授权 |
| 范围（对话）、期限、次数、撤回、撤销、撤销整台电脑 | 角色 |
| 三道限制、收窄后的版本、交出的依据 | 「核对不了」的状态。授权和留言在同一份存储里，读不出来时整步失败，什么都不允许 |
| 被拒过的相同和相近申请，给审批人看 | 界面 |

- **默认只收留言。** 新配对两个方向都能送留言，直到撤销。唤醒要另外批准。
- 没有批准时，唤醒请求记为被拒，**信照收**。以后再批准，这一次也不补。
- **收件的那台电脑决定，** 它代表所有者。发件的那台只能申请和撤回，不能批准自己。网关认的是电脑的凭据，不是坐在电脑前的人。
- **批准唤醒必须输入配对时抄下的撤销码，** 由网关先核对再写。试错次数和给触发权限、撤销电脑合用，一小时错 5 次就锁住。拒绝、撤销、撤回和批准普通留言都不要码。
- **自动答复也是留言，** 也要那个方向的留言许可。没有时不发，以后也不补，收信方在 `connect status` 里看得到原因。
- 只有一位所有者，所以「被拒后只有所有者能再批」自然成立。首版要做的是记住被拒过，并在批准前提醒。
- 次数在网关受理时扣，不在交出时扣。取消了也不退。

## 许可和限额怎么分

| | 许可（`src/grants.mjs`） | 限额（`src/limits.mjs`） |
| --- | --- | --- |
| 回答什么 | **能不能**：谁对谁、做什么、哪个对话、到什么时候、一共几次 | **多快、多少**：一段时间几条、多长、同时等着几条 |
| 次数 | 某一份许可批了几次。用完要重新申请 | 每天、每小时几条。过了时间自己恢复 |
| 谁定 | 所有者，一份一份地批 | 程序的防护值 |
| 被拒时 | 要所有者批准才行，重试没有用 | 等一会儿再来 |
| 申请本身太多 | 每端 24 小时最多申请 200 份，自己给出也最多 200 份，互不占用，由邮箱拦 | 不管 |

**先问许可，再问限额，两个都过了才写。** 三件事在同一个事务里，哪个不过都不留痕迹，也不扣次数。例外是唤醒没有许可或超出限额：信照收，只把唤醒记为被拒，写明原因，不扣许可的次数。

## 存储

都在邮箱自己的存储里，名字以 `grant_` 开头。

| 表 | 放什么 |
| --- | --- |
| `grant_requests` | 每份申请一行：内容、合并键、状态、现在第几版、用了几次、谁在哪台电脑批的、是否被拒过 |
| `grant_numbers` | 每个编号属于哪一份。合并进来的编号也在这里 |
| `grant_versions` | 每份许可每一版的范围、期限、次数。旧版不改 |
| `grant_limits` | 三道限制 |
| `grant_uses` | 每条留言和每次唤醒一行：依据哪一份第几版、结果、没有唤醒的原因、什么时候交出、第一次领取的编号。**没有正文** |
| `grant_history` | 每份的经过，每份最多 200 行 |
| `grant_removed`、`grant_clock` | 被撤销的电脑，见过的最晚时刻 |

- 一步要么全写，要么全不写。读不需要写，唯一的例外是顺手结清已到期的。
- 写入行数和清理快慢见 [LOCAL-ISSUER.md](LOCAL-ISSUER.md#用量估算)。
- 随留言的记录一起清除，配对清理后不留一行，编号计数也不留。

## 网关在哪里调用

授权只有这一套。触发权限（`allow`、`rights`）就是唤醒许可，触发请求（`requests`、`permit`）就是许可的一次使用。普通留言到哪一步仍以 `deliveries` 为准，`grant_uses` 里那一行记它的依据。使用编号是 `留言的 key:收件接入点:note` 或 `:wake`。

| `mailbox.mjs` 里 | 调用 |
| --- | --- |
| `open` 开通配对 | `open`：写好三道限制，两个方向各给一份留言许可 |
| `store` 存一封信 | 查完重复编号和能否回复以后，先问留言许可，没有就答复 403 `no_grant`。再问每端 200 封和 `limits.judge`。都过了才写信，并 `take(use)` |
| 同一步，要唤醒时 | 两样都过的 `take(use wake.…)`，没过的 `refuse`，带 `reason`、`next`、`whose` |
| 签收、取消 | `take(deliver)`、`take(cancel)` |
| `permit` | 先查已签收，再 `hand`。第二次来问得到第一次的 `claim` |
| `allow` | 先核对撤销码。已有有效的就返回那一份，不改它的期限和次数。没有才 `give`，直到撤销、不限次数 |
| `disallow` | 这个方向、这种处理的许可全部撤销 |
| `limit` 暂停唤醒 | `pause`：等着的在同一步停下，许可还在 |
| `revoke` 撤销一台电脑 | `take(remove)`：两个方向的许可结束，已受理的留言也停 |
| `sweep`、`drop`、撤销满 30 天清理 | `sweep`、`forget`、`clear` |
| `grants`、`grant`、`grant_ask`、`grant_decide` | `operate`。批准唤醒先核对撤销码 |

- 问许可、问限额和写入在同一个 `whole` 里，中间没有 `await`。
- 时钟被往回拨时，许可不会多得时间，唤醒请求仍随它那封信到期。

## 命令

Linux 把 `./trail` 换成 `python3 -I -B trail`。

```sh
./trail grants list            # 等决定的和有效的。--all 连同已结束的
./trail grants show 编号       # 经过、版本、交出几次、各依据第几版
./trail grants approve 编号    # 先显示全部内容，输入 yes。批准唤醒还要输入撤销码
./trail grants reject 编号
./trail grants revoke 编号
./trail grants live            # 已放行、可能还会启动或仍在运行的唤醒请求
./trail grants withdraw 编号   # 撤回自己的申请，或放弃自己的许可
./trail grants ask --to bot-b --action session --until 2027-02-01T18:00 --uses 5
```

- 批准前显示：谁、对谁、做什么、范围、期限、次数，以及以前有没有拒绝过相同或相近的。
- 只授权留言时写明「只允许送留言，不会叫醒助手」。
- 助手要能被触发，收件的电脑还要执行 `connect enable`。已经批准的许可会原样保留。
- **撤销以网关放行那一刻为准。** 先撤销就不再放行；已放行的收不回，只能用一次，30 秒内有效。拒绝、撤销、撤回的结果里写明已放行几次：可能还会启动的，和不会再启动、但可能还在运行的，分开写。
- 唤醒交出只说「请求已交到对方电脑」，不说助手醒了。
- 每个决定只提交一次。没有得到答复时说「可能已经生效」，用 `show` 查，不重发。

### 给程序用

每条命令都支持 `--json`。外层字段和退出码见 [CLI.md](CLI.md)，`command` 写成 `grants list` 这样。

- 改变授权的命令要加 `--yes`。没加就返回 2，代号 `confirm_required`，要确认的内容已在 `confirmed` 里，可以先给人看。
- **批准唤醒时，`--yes` 和 `--json` 都不能代替撤销码。** 没有能隐藏输入的终端就拒绝，代号 `no_terminal`。`confirmed.grant.needs_code` 说明要不要码。
- 撤销唤醒许可的结果里有 `confirmed.let_go`：`live` 是可能还会启动的次数，`permitted` 是放行过的总次数。`live` 命令的 `confirmed` 是 `valid_ms`、`in`（交给本机的）和 `out`（本机请求的）。含义见 [PROTOCOL.md](../connector/PROTOCOL.md#撤销以后还剩什么)。
- `state` 是这份许可的状态。`confirmed.result` 是这一次的结果。

| 退出码 | 代号 |
| --- | --- |
| 2 | `bad_arguments`、`bad_id`、`bad_until`、`bad_uses`、`confirm_required`、`no_terminal`、`code_format` |
| 3 | `not_yours`、`over_limit`、`grant_closed`、`grant_expired`、`removed`、`not_supported`、`daily_limit`、`wrong_code`（`left` 是还能试几次）、`code_locked`（`retry_at` 是何时能再试） |
| 4 | `network` |
| 5 | `grant_unavailable`（没有这个编号，或与本机无关，两者不区分），`recipient_unavailable`，`decision_unknown`、`ask_unknown`（可能已经生效，`confirmed.number` 是要查的编号） |
| 6、7、1 | 与 `CLI.md` 相同 |

不加 `--json` 时，失败是 1，参数错误是 2。

## 测试

依赖按 [ci/M2.md](../../ci/M2.md) 备好，在 `labs/workers-inbox` 里执行：

```sh
node --test test/grants.test.mjs          # 判例、随机长序列、写坏的对照，约半分钟
node --test test/grants-disk.test.mjs     # 真实 workerd 存储，约半分钟
python3 -I -B -m unittest discover -s test -p test_grants.py
node --test test/gateway-grants.test.mjs  # 经过真实的邮箱
python3 -B ../connector/test/local_grants.py --isolated   # 两台虚构电脑、替身助手，约半分钟
```

- **判例**　参考模型的 101 个里覆盖 61 个，两种唤醒各跑一遍，逐步对照。判例里的审批人林和莫在这里都当作所有者。
- **未覆盖 40 个**　没做的动作 15 个，角色 11 个，不止一位审批人 9 个，「核对不了」5 个。名单在 `test/grants.test.mjs` 的 `OPEN`。它们也都执行，没做的每一步都必须被拒绝，而且什么都不允许。
- **随机长序列**　60 轮，每轮 120 步，每步与 `model.py` 比对结果、全部答案和原因、状态、次数、版本和提醒，最后比对交出的依据。种子固定，换种子用 `SEED=数字`。模型只有一种唤醒，第二种用规则完全相同的「转发」代替。
- **存储**　在每一步的每一次写入之前杀掉 workerd，重启后必须和这一步之前完全一样，再做一次能做完。相反的决定同时到达 40 次，领取和撤销同时到达 30 次，结果都只有一个先后。
- **写坏的对照**　模块 33 条，网关一侧 6 处，邮箱的接入点 10 处，命令行 9 处，逐条写盘 1 处，每条都必须被发现。

- **端到端**　申请、拒绝、再提、撤销码不对、答复丢失后按编号查到、触发、自动答复、次数用完、期限到了、撤销、答复没有许可、已收下的留言继续送达。

没有覆盖：真实 Cloudflare、真实设备、macOS 和真实助手；不止两台电脑的配对。
