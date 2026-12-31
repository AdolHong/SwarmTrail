# M2 候选版：两台电脑互发留言

使用说明见 [LETTERS.md](LETTERS.md)，还差的一步见[开通方案](LETTERS-PLAN.md)，验收见 [M2-ACCEPTANCE.md](M2-ACCEPTANCE.md)，程序规则见[长期配对的契约](LOCAL-ISSUER.md)。

**这是待总验的候选，不是发布。** 没有部署，没有合入主线，没有真机结果。真实安装的总开关 `studio/real.py` 的 `OPEN` 是 `False`。提交号由交验消息给出。

## 有什么，没有什么

配对一次一直有效，直到用撤销码撤销。双向留言和回复，离线补收，期限，取消，开机自动上线，沿用系统代理，按编号给已装好的服务换程序。

**不在 M2 范围，默认不开放**：派活、停止确认、跨 Bot 复核、选指标和日期查实验记录（ADO-80）、旧工作台。代码保留，留言程序和它的命令里没有这些入口，发到平台的只有 `issued-worker.mjs`、`mailbox.mjs`、`shared.mjs` 三个文件，由 `test_update.py` 的 `test_what_is_sent_is_the_letters_program_alone` 固定。

## 来源

都用保留历史的合并并入，原提交没有改写。

| 分支 | 提交 | 内容 |
|---|---|---|
| `dev/always-on` | d382f36d715ddc89fc3f92df98e32da2b5d78bef | 长期配对：收发程序、撤销码、网页、自动上线 |
| `dev/same-version` | 2ff91626ff5e705153225d152d7ca6fb2dfad6ac | 只用一个版本 |
| `dev/simple-resend` | 71219748681d2a85f29a2fdf87b767b0218db189 | 编号只提交一次 |
| `dev/first-install` | 9f7c48c | 按编号首装 |
| `dev/reverse-cancel` | c34d719142826b2e57f78bfdd12358da54495c59 | 早期的期限和取消，留言部分已由长期配对取代 |
| 显示与核权、`dev/stop-confirm` | 4661945、a7bebb7 | 不在本版开放 |

候选自己做的：总开关和放行判断、第三次写入、按编号更新、代理、断电后自动恢复、另发提醒、文档。

合并时发现并改正的：

- 断电后旧连接还占着时，原来要 124 秒才恢复，现在 92 秒，两台都不用人处理。
- 结果不明时原来只说「不要重发」，没有提示另发可能收到两条。命令行和网页都已补上，取消就不发。

## 上一版退回后改了什么

上一版 96bffaa 独立验收没有通过，三组问题合在这一版里改。先在 96bffaa 上用同一份用例复现，再修。规则写在[契约](LOCAL-ISSUER.md#网关的答复怎样采纳)里。

| 问题 | 96bffaa | 这一版 | 用例 |
|---|---|---|---|
| 两条的网关编号互换，或已知编号被另一条的有效编号替换 | 改了，两条可以同号 | 整份不采纳，记录不变。编号有唯一约束 | `test_answers.py` |
| 一次查多条，其中一条不合格 | 前面合格的已经写入 | 全部合格才一起写入 | 同上 |
| 对话、写的一方、回复指向、入库时间、期限、收件人不符 | 照样结案。只有摘要不符会拒绝 | 都不采纳 | 同上 |
| 提交或取消时收到另一条的完整回执 | 改了另一条 | 两条都不改，写结果不明 | 同上 |
| 签收的答复指向另一行，或把已签收改成别的 | 改了 | 只写所问的，已签收的不改 | 同上 |
| 已签收、过期、取消、撤销停止互相覆盖，共 12 种 | 12 种都覆盖 | 都保留原记录，旁边写待核 | 同上 |
| 撤销后立即上线 | 4 场都误报「已上线」 | 4 场都写已被撤销 | `local_revoked.py` |
| 本机已写入撤销后仍标着在线 | 4 场，每场约 10 秒 | 0 秒 | 同上 |
| 撤销后没有人操作 | 没有单独量 | 1.6 秒后本机自己写入 | 同上 |
| 从记录里读出的在线状态没有时间 | 一直写在线 | 带看到的时间，过了 90 秒写待确认 | `test_pairing.py`、`local_page.py` |

迟约 10 秒的原因：网关关掉连接以后，底层要等这么久才把连接断开，收信程序原来等到那时才知道。现在 2 秒内就看关闭通知，并马上向网关核实。

**没有改的一点**　网页提交后答复丢了，原文已经和编号一起存进本机记录，显示在上面的列表里，所以输入框会清空，以免再点一次又发一条。没有存下的，被撤销、断线、连不上，输入框里的字都保留。

### 两次投递、一次入账、两次签收

查清了，是重连后再次确认，**不是两次有效签收**。签收还没到网关，连接就断了。重连后网关再交一次，本机先补签，又对重新交来的签一次。同一编号的计数由 `local_twice.py` 固定：

| | 签收没有到达网关 | 签收到了，答复丢了 |
|---|---|---|
| 网关交出 | 2 次 | 1 次 |
| 本机发出签收 | 3 次，第 1 次没有到达 | 2 次，第 1 次的答复丢了 |
| 网关的投递记录 | 1 行，签收时间前后不变 | 1 行，签收时间前后不变 |
| 本机入账 | 1 行 | 1 行 |
| `inbox` 和网页显示 | 各 1 次 | 各 1 次 |

### 包的摘要为什么不同

不是 GitHub 压缩出了变化。两个数算的不是同一种文件，**里面的内容相同**：

| 摘要开头 | 是什么 |
|---|---|
| `823dafaf` | 本机用 `git archive` 打的 tar，没有压缩，外层目录叫 `swarmtrail/` |
| `358ed3a7` | GitHub 给的 `tar.gz`，压缩过，外层目录叫 `SwarmTrail-提交号/`。当天下载 3 次都是这个数 |

把 GitHub 那份解压，和本机用同样目录名打的 tar 逐字节相同。GitHub 的另一个下载地址又给出第三个数。所以以后不再用包的摘要，见[取得和复验](#取得和复验)。

## 成绩

Linux arm64，回环网关和本机平台替身，虚构资料。没有真实账户、真机、真实代理或模型。全部在同一提交 ca23e38 上，从干净副本跑，并行 3 个。之后只改了本文件和 `M2-ACCEPTANCE.md`。

| 套件 | 首跑 | 复跑 |
|---|---|---|
| 主项目 `ci/check.py full` | **没有跑成**：它固定用 `/tmp`，而这台机器的 `/tmp` 不能执行程序 | 同一提交，只把临时目录换到别处，301/301 和全部重放通过 |
| `npm test` | 226/226 | |
| `unittest discover` | 274/274 | |
| 两端演练 `local_issued.py`，平常、故障、分步 | 3 次都通过 | |
| 按编号首装和更新 `local_install.py`，平常、故障、分步 | 3 次都通过 | |
| 撤销后的显示 `local_revoked.py`，新 | 5 场都通过 | |
| 签收丢失 `local_twice.py`，新 | 2 种都通过 | |
| 留言网页，真实无头 Chromium，`local_page.py`，新 | 8/8 | |
| 断电后自动恢复 `local_reconnect.py` | 通过，96 秒 | |
| 代理 `local_route.py` | 9/9 | |
| `local_ownership.py` | 40/40 | |
| 旧工作台浏览器 `local_desk.mjs` | 5/5 | |
| `local_once.py`、`local_offline.py`、`local_partial.py` | 22/22、8/8、8/8 | |
| `local_version.py`、`local_preserve.py` | 7/7、5/5 | |
| `local_handoff.py`、`local_candidate.py` | 2/2、1/1 | |

托管 CI 只跑主项目检查，不跑这里的留言套件，它通过不能代替上面的成绩。

开发途中只跑受影响的套件，不算在内。

### 照走一遍说明

从 `git clone` 得到的干净副本和两个空的家目录开始，按 [LETTERS.md](LETTERS.md) 的顺序执行。由写说明的一方自己走，**不代表新人能自助装好**。29 条命令都成功。这是在上一版上走的，**这一版没有整篇重走**，只由用例执行了改过的两处：源码核对，以及核对并解开程序包。

| 要人动手的 | 次数 | 这次怎样做的 |
|---|---|---|
| 装依赖 `npm ci`，下载通信组件 | 各 1 | 真的执行，npm 用了本机缓存 |
| `npx wrangler login` 和真实安装的 3 次确认 | 各 1 | **没有做**，安装由替身完成 |
| 传程序包到 Linux 并解开 | 1 | 在同一台电脑上解到另一个目录 |
| 两台之间各传一行字，核对指纹 | 2 | 程序代为粘贴 |
| 抄撤销码并输入最后四位 | 每次配对或换码 1 | 程序读屏幕后输入 |
| 每次写留言、撤销时输入 `yes` | 每次 1 | 程序输入 |

### 不算在本版成绩里

派活类套件不在 M2 范围。合并后跑了一次，没有复跑，也没有修。

| 套件 | 首跑 | 说明 |
|---|---|---|
| `local_door.py`、`local_order.py`、`local_consent.py`、`local_delivery.py`、`local_claude.py`、`local_conversations.py` | 25/25、19/19、18/18、13/13、7/7、1/1 | |
| `local_action_gate.py` | 19/23 | 4 条是早已知道的：停在最后一次核对之后仍动作一次 |
| `local_lease.py` | 26/32 | 5 条是早已知道的。另有 1 条 `test_reconnect_pulse_and_gateway_restart…` 是新的，原因没查 |
| `local_recheck.py` | 27/28 | 早已知道 |
| `local_stop.py` | 8/9 | 新的：用例仍想重用编号，被新规则拒绝（`not_new`） |
| `local_delegate.py` | 15/19 | 3 条是文字与用例不同，1 条请求次数多 1，原因没查 |
| `local_research.py` | 0/2 | 没有本机模型 |

### 没有测

| 项目 | 为什么 |
|---|---|
| 两台真机、真实代理、真实网络、休眠、整机重启 | 真实安装没有批准 |
| 真实 Cloudflare 账户，包括安装、更新、用量和账单 | 同上 |
| 第 3 次开通写入在真实平台上的效果，和打开后能否从外面访问 | 只对平台替身验过请求和各种中断，见[第 3 次写入](LOCAL-ISSUER.md#总开关和放行范围) |
| 在 Mac 的终端里执行源码核对和 `pair bundle` | 命令只在 Linux 上跑过 |
| 真实时长：超过两小时的在线、隔天使用、30 天和 1 年的清理 | 只拨快过时钟 |
| Mac 的系统代理读取和登录后自动上线 | 只在 Linux 上用替身模拟 |
| 产品方早先一次旧留言的独立验收 | 中途断了，清场没有最终确认，与本机无关，不能写成已清理 |

逐项要求缺哪些证据，见[验收清单](M2-ACCEPTANCE.md#同版放行清单)。

## 已知问题

| 问题 | 影响 |
|---|---|
| 网址公开，没有凭证的访问也占每天的请求数 | 最坏当天留言暂停，不扣费，读不到内容 |
| 程序目录被复制到另一台电脑时，网关分辨不出来 | 留言会被其中一边收走，发现后撤销 |
| 代理证书已被系统信任时，程序分辨不出加密被拆开 | 见[连接方式](LETTERS.md#连接方式) |
| 没有人操作时，被撤销的电脑约 2 到 5 秒才得知 | 这几秒里仍写着带时间的「在线」，网关已经拒绝它收发。这时执行任何联网命令会立即得知 |
| 对方突然断电，网关不会马上知道 | 「对方在线」写着看到的时间，过了 90 秒写「待确认」 |
| 更新程序时在发出前的一瞬间断掉，本机分不清 | 一直停着不重发。收发照旧，以后不能再用命令更新 |
| 撤销码丢了，不能撤销也不能换码 | 只能到控制台停掉服务，重新安装 |
| 托管 CI 在 9f7c48c 上失败过一次，只有 `access/test_loopback.py` | 原因证据不足，没有加重试 |

## 取得和复验

需要 Git、Node.js 22.19 或更新、Python 3.11 或更新。先核对，**以提交号和目录树编号为准**，两个都写在交验消息里：

- 源码：照[第 1 步](LOCAL-ISSUER.md#第-1-步取得并核对源码)的命令做。有 git 和没有 git 各有一段，看到「内容相符」才继续，不符就停下，不要装依赖。没有 git 的那段核对解开后的每个文件，不看压缩包。
- `bot-b.zip`：Mac 上 `pair bundle` 会显示它的 SHA-256，和一行在 Linux 上用的命令。那一行先核对，不符就不解包。这个文件只生成一次、原样传过去，所以可以用摘要。

然后按[准备步骤](LOCAL-ISSUER.md#从干净副本复跑本机演练)装好依赖。测试还要求 Python 能导入 websockets，在 `labs/workers-inbox` 建一个单独环境：

```sh
mkdir -m 700 .local && python3 -m venv .local/venv
.local/venv/bin/python -m pip install --require-hashes --only-binary=:all: -r agents/requirements.txt
PY="$PWD/.local/venv/bin/python -I -B"; export PATH="$PWD/.local/venv/bin:$PATH"
```

临时目录要能运行程序，路径要短，否则先设 `TMPDIR`。

```sh
npm test
$PY -m unittest discover -s test
for s in issued install; do for m in "" --faults; do $PY test/local_$s.py --isolated $m; done; done
for s in reconnect revoked twice; do $PY test/local_$s.py --isolated; done
for s in route once offline ownership partial preserve version handoff candidate; do $PY test/local_$s.py -v; done
export DESK_PLAYWRIGHT=/path/to/playwright/index.mjs
$PY test/local_page.py --isolated && node --test test/local_desk.mjs
cd ../.. && python3 ci/check.py full
```

用到浏览器的套件要设 `DESK_PLAYWRIGHT`，没有就会明说没有检查。

## 退回

没有部署，不采用时不合并这个分支即可。演练自己清理，不留下东西。真实安装以后，换回另一份同版本号的程序用 `pair update`，停用见 [LETTERS.md](LETTERS.md#停用)。
