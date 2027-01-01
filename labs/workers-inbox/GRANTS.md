# 网关里的授权

ADO-53 的后端部分。规则见 [RULES.md](../m3_rules/approvals/RULES.md)，行为以那里的 `model.py` 为准。

**还没有接进邮箱。** 模块、命令行和测试都已有，`src/mailbox.mjs`、`studio/pair.py` 和 `trail` 一个字没改。接法已在邮箱代码的副本上跑通，见[怎样合进去](#怎样合进去)。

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
- **收件的那台电脑决定，** 它代表所有者。发件的那台只能申请和撤回，不能批准自己。这和连接器现在「只有收信方能给」一致。网关认的是电脑的凭据，不是坐在电脑前的人。
- 只有一位所有者，所以「被拒后只有所有者能再批」自然成立。首版要做的是记住被拒过，并在批准前提醒。
- 次数在网关受理时扣，不在交出时扣。取消了也不退。

## 许可和限额怎么分

| | 许可（`src/grants.mjs`） | 限额（`limits.mjs`，由 `AdolHong/m3-limits` 做，写本文时还没有这个文件） |
| --- | --- | --- |
| 回答什么 | **能不能**：谁对谁、做什么、哪个对话、到什么时候、一共几次 | **多快、多少**：一段时间几条、多长、同时等着几条 |
| 次数 | 某一份许可批了几次。用完要重新申请 | 每天、每小时几条。过了时间自己恢复 |
| 谁定 | 所有者，一份一份地批 | 程序的防护值 |
| 被拒时 | 要所有者批准才行，重试没有用 | 等一会儿再来 |
| 申请本身太多 | 不管 | 归它管：一天能提几份申请，最多几份在等 |

**先问许可，再问限额，两个都过了才写。** 三件事在同一个事务里，哪个不过都不留痕迹，也不扣次数。例外是唤醒没有许可：信照收，只把唤醒记为被拒。

## 存储

都在邮箱自己的存储里，名字以 `grant_` 开头。

| 表 | 放什么 |
| --- | --- |
| `grant_requests` | 每份申请一行：内容、合并键、状态、现在第几版、用了几次、谁在哪台电脑批的、是否被拒过 |
| `grant_numbers` | 每个编号属于哪一份。合并进来的编号也在这里 |
| `grant_versions` | 每份许可每一版的范围、期限、次数。旧版不改 |
| `grant_limits` | 三道限制 |
| `grant_uses` | 每条留言和每次唤醒一行：依据哪一份第几版、结果、什么时候交出、第一次领取的编号。**没有正文** |
| `grant_history` | 每份的经过，每份最多 200 行 |
| `grant_removed`、`grant_clock` | 被撤销的电脑，见过的最晚时刻 |

- 一步要么全写，要么全不写。读不需要写，唯一的例外是顺手结清已到期的。
- 每封普通留言约多写 10 行（受理 7，交出 3），带唤醒再多约 9 行。在本机 workerd 里有 500 封留言和 500 次唤醒时量得，真实账单没有验证。
- 随留言的记录一起清除，配对清理后不留一行，编号计数也不留。

## 怎样合进去

目标分支是 `AdolHong/m3-connector`，读到 `d471b2a`。它已有 `rights` 表、`requests` 表和 `allow`、`disallow`、`permit` 等操作。**合并后只留一套授权：它的操作和答复不变，底下换成这里的表。**

### 哪张表换成什么

| 连接器现有的 | 换成 | 说明 |
| --- | --- | --- |
| `rights` 整张表 | `grant_requests` | 删掉旧表。`right` 编号就是许可编号，`since` 就是批准时间，`ended` 就是结束时间 |
| `requests` 整张表 | `grant_uses` 里两种唤醒的行 | 删掉旧表，免得同一件事记两处。`waiting`、`refused`、`stopped`、`expired`、`cancelled` 同名，`permitted` 就是 `delivered`，`claim` 同名 |
| `deliveries` | 保留 | 留言到哪一步仍以它为准。`grant_uses` 里留言那一行记依据，和它在同一步里改 |
| `allow` 里的每天 200 份 | `limits.mjs` | 属于「多少」 |

使用编号：留言是 `留言的 key:收件接入点:note`，唤醒是 `留言的 key:收件接入点:wake`。

### 在哪一步调用

全部在邮箱已经打开的那个事务里用 `take`，不另开事务。

| 邮箱里的步骤 | 调用 |
| --- | --- |
| 建表 | `create()` |
| `open` 开通配对 | `open(配对, 接入点, [对话], 时间)`。写好三道限制，两个方向各给一份留言许可 |
| `store` 存一封信，查完重复编号以后 | 每个收件人先问 `answer(contact)`。一个都不允许就拒绝 `no_grant`，不存。然后问限额。再写留言，对每个收件人 `take(use contact)` |
| 同一步，`wants` 不是 `note` 时 | 再 `take(use wake.session)` 或 `take(use wake.new)`。结果 `refused` 就是现在的「写信时没有权限」 |
| `end` 签收 | `take(deliver 留言)`。已交给连接但没有签收的，不算交出 |
| `cancel` | 留言和唤醒各 `take(cancel)` |
| `permit` | 先照旧查已签收，再 `hand(唤醒编号, 接入点, claim, 时间)`。第二次来问得到第一次的 `claim` |
| `allow` | `give(新编号, 内容, 时间, 接入点)`，等于申请加批准，在一步里。同样内容已有效时返回原来那份 |
| `disallow` | 把这个方向、这种处理所有有效的许可逐份 `take(revoke)`，再按 `grant_uses` 数出停下的和已放行的 |
| `rights`、`requests` | 从新表读，答复的字段不变 |
| `revoke` 撤销一台电脑 | `take(remove)`，已受理的留言也停 |
| `sweep` | `sweep(时间)` |
| `drop`、撤销满 30 天清理 | `forget(编号)`、`clear()` |
| 操作名单 | 加 `grants`、`grant`、`grant_ask`、`grant_decide`，交给 `operate(配对, 接入点, 请求, 时间)` |

`test/grants-wiring.mjs` 就是这张表在本分支邮箱上的写法，除了连接器才有的几行。

### 已有许可怎样迁移

**不在原地迁移。** 新操作和新拒绝改变了协议，要升版本号：`0.4` 还没发布就并进 `0.4`，否则用 `0.5`。版本不同的配对本来就要重新配对，`open` 会写好默认许可。旧的触发授权要由所有者重新批一次。

万一要保留 `0.4` 的配对，只能在停机时一步转完：先调用 `open`，再逐行转 `rights`（编号不变，期限为直到撤销，次数不限，已结束的记为已撤销），然后转 `requests`。已放行的保留 `claim`，否则旧信可能再放行一次。**这条路没有写，也没有测。**

### 另外要改的文件

| 文件 | 改什么 |
| --- | --- |
| `src/mailbox.mjs`、`src/shared.mjs`、`studio/link.py` | 上面的调用，版本号 |
| `studio/install.py` 的 `MODULES`，`test/issued-service.mjs`、`test/issued-local.mjs` | 加 `grants` |
| `trail` | 加两行：`cmd=="grants"` 时调用 `studio.grants.main(sys.argv[2:])`，并以它的返回值退出 |
| `studio/pair.py` | `FILES` 加 `grants`，Linux 程序包里才有它。`HINTS` 加 `no_grant` 的说明，现在只显示代号 |
| `studio/machine.py` | 代号表加 `no_grant`，归 `refused`。两处相同的外层字段和退出码改为引用它 |
| `labs/connector/connector/m2.py` | 不用改，操作和答复都不变 |

### 合并前要定的两处

1. **回复也要留言许可。** 连接器的自动答复是普通留言，走对方到本方的许可。默认是开的。但所有者撤销了那个方向，答复就发不回去。规则里没有写回复，现在按「没有许可就不送」。
2. **连接器的 `enable` 一次给出直到撤销、不限次数的唤醒许可。** 新的许可可以带期限和次数，要不要在 `enable` 里开放，由连接器那边定。

## 命令

合并以前这样执行，要在两台都装了同一版程序、网关也带授权的情况下才有用。合并以后改为 `./trail grants …`。

```sh
python3 -I -B studio/grants.py list            # 等决定的和有效的。--all 连同已结束的
python3 -I -B studio/grants.py show 编号       # 经过、版本、交出几次、各依据第几版
python3 -I -B studio/grants.py approve 编号    # 先显示全部内容，输入 yes 才批准
python3 -I -B studio/grants.py reject 编号
python3 -I -B studio/grants.py revoke 编号
python3 -I -B studio/grants.py withdraw 编号   # 撤回自己的申请，或放弃自己的许可
python3 -I -B studio/grants.py ask --to bot-b --action session --until 2027-02-01T18:00 --uses 5
```

- 批准前显示：谁、对谁、做什么、范围、期限、次数，以及以前有没有拒绝过相同或相近的。
- 只授权留言时写明「只允许送留言，不会叫醒助手」。
- 唤醒交出只说「请求已交到对方电脑」，不说助手醒了。
- 每个决定只提交一次。没有得到答复时说「可能已经生效」，用 `show` 查，不重发。

### 给程序用

每条命令都支持 `--json`。外层字段和退出码沿用 `AdolHong/m3-cli` 的 `CLI.md`，`command` 写成 `grants list` 这样。

- 改变授权的命令要加 `--yes`。没加就返回 2，代号 `confirm_required`，要确认的内容已在 `confirmed` 里，可以先给人看。
- `state` 是这份许可的状态。`confirmed.result` 是这一次的结果。

| 退出码 | 代号 |
| --- | --- |
| 2 | `bad_arguments`、`bad_id`、`bad_until`、`bad_uses`、`recipient_unavailable`、`confirm_required` |
| 3 | `not_yours`、`over_limit`、`grant_closed`、`grant_expired`、`removed`、`not_supported`、`bad_operation`（网关还没有授权功能） |
| 4 | `network` |
| 5 | `grant_unavailable`（没有这个编号，或与本机无关，两者不区分），`decision_unknown`、`ask_unknown`（可能已经生效，`confirmed.number` 是要查的编号） |
| 6、7、1 | 与 `CLI.md` 相同 |

不加 `--json` 时，失败是 1，参数错误是 2。

## 测试

依赖按 [ci/M2.md](../../ci/M2.md) 备好，在 `labs/workers-inbox` 里执行：

```sh
node --test test/grants.test.mjs          # 判例、随机长序列、写坏的对照，约半分钟
node --test test/grants-disk.test.mjs     # 真实 workerd 存储，约半分钟
python3 -I -B -m unittest discover -s test -p test_grants.py
python3 -I -B test/local_grants.py --isolated      # 两台虚构电脑走一遍命令，约 20 秒
```

- **判例**　参考模型的 101 个里覆盖 61 个，两种唤醒各跑一遍，逐步对照。判例里的审批人林和莫在这里都当作所有者。
- **未覆盖 40 个**　没做的动作 15 个，角色 11 个，不止一位审批人 9 个，「核对不了」5 个。名单在 `test/grants.test.mjs` 的 `OPEN`。它们也都执行，没做的每一步都必须被拒绝，而且什么都不允许。
- **随机长序列**　60 轮，每轮 120 步，每步与 `model.py` 比对结果、全部答案和原因、状态、次数、版本和提醒，最后比对交出的依据。种子固定，换种子用 `SEED=数字`。模型只有一种唤醒，第二种用规则完全相同的「转发」代替。
- **存储**　在每一步的每一次写入之前杀掉 workerd，重启后必须和这一步之前完全一样，再做一次能做完。相反的决定同时到达 40 次，领取和撤销同时到达 30 次，结果都只有一个先后。
- **写坏的对照**　模块 33 条，网关一侧 6 处，命令行 8 处，逐条写盘 1 处，每条都必须被发现。

没有覆盖：真实 Cloudflare、真实设备和 macOS；与连接器的 `request`、`permit` 一起跑；限额；不止两台电脑的配对。
