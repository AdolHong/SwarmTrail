# 按原号查看分支进度与部分结果

一条委托点名多位成员时，每位成员是一个分支。发起人凭原委托编号查看各分支，不重发、不重跑。本页结果来自本机回环网关和虚构数据，不能代替文末的真机检查。

## 在哪里看

- 终端：`./trail trace 原委托编号`。加 `--json` 时，`jobs[].progress` 是各分支证据，`answers` 是各分支回信。
- 工作台：委托下方的汇总、右侧「最近的委托」和「详情」。
- ChatGPT：`research_status`、`delegation_status`、`read_mac_message` 返回 `last_evidence`（步骤和 UTC 时间）、`confirmed`，需要时另带 `next_step`。

## 从原编号找到子任务和设备记录

1. **原编号 → 子任务**　在 Mac 执行 `./trail trace 原编号`，每个分支一行，写有成员、状态和「子任务 …」。供程序读取时用 `./trail --json trace 原编号`，`jobs[]` 的 `root` 等于原编号，`id` 是子任务编号，`bot` 是成员，`reply` 是回信编号。只有回信编号时，对它执行 `trace` 会给出「原委托」和所属的子任务。
2. **成员 → 设备**　`./trail people` 列出每个成员所在的设备。默认 Atlas、Quill 在 unknownpc，Iris、Pico 在 Mac。
3. **子任务 → 设备记录**　到那台设备，用子任务编号只读查询。目录为 `~/.local/share/swarmtrail/workers-lab/studio/窗口编号/`，执行库是 `成员.sqlite3`，日志是 `成员.log`。查询命令和结果含义见 [LEASE-DECISIONS.md](LEASE-DECISIONS.md)「结果未知时人工核对」。设备执行库只认子任务编号，用原编号查不到。日志的 `starting`（准备询问网关，还没有动作）和 `started`（动作做过之后才写）都带有 `job`（子任务）和 `root`（原编号），可用来反查。

没有领取过的分支在执行库里没有记录，这时查询输出 `null`，不是出错。

## 每个分支显示什么

最后证据由网关按已存记录推导，三个入口共用。「未确认」表示之后发生了什么没有证据。

| 情况 | 状态 | 最后证据 | 是否确认 | 下一步 |
|---|---|---|---|---|
| 只有网关保存 | 已入队 | 已存网关，提交时间 | 未确认 | 等设备上线，不重发 |
| 只有送达 | 已入队 | 已签收，签收时间 | 未确认 | 等设备领取。签收不等于完成 |
| 已领取，网关还没有确认启动 | 已领取，启动未确认 | 已领取，领取时间 | 未确认 | 等设备在启动前再核对一次，不重发 |
| 已获准启动，没有后续 | 已获准启动 | 已获准启动，获准时间 | 未确认 | 等回信。实际启动随结果上报，等待到期不代表失败 |
| 旧版设备领取，或领取于升级前 | 已领取，启动未记录 | 已领取，领取时间 | 未确认 | 等回信。到期仍无回信，先核对执行记录 |
| 已领取未启动，随后过期、取消或撤权 | 已过期、已取消 | 已领取 | 已确认未启动 | 如仍需要，由本人新开委托 |
| 获准启动后又来询问并被拒，随后过期、取消或撤权 | 已过期、已取消 | 设备重新核对时确认没有执行，网关时间 | 已确认设备没有执行 | 「该支已获准但未执行」。如仍需要，由本人新开委托 |
| 结果交来时已失权或到期，网关没有收下 | 结果未知、已取消 | 结果已被网关拒收，网关时间 | 未确认 | 按子任务编号核对设备执行记录，不重派 |
| 获准启动或启动未记录，租约已过 | 结果未知 | 已获准启动或已领取 | 未确认 | 按子任务编号核对设备执行记录 |
| 设备重启后报告无法判断 | 结果未知 | 执行端已上报 | 未确认 | 同上 |
| 获准启动或启动未记录后，被取消或撤权 | 已取消 | 已获准启动或已领取 | 未确认 | 同上 |
| 过期，或领取前被取消 | 已过期、已取消 | 已存网关或已签收 | 已确认未获准开始 | 如仍需要，由本人新开委托 |
| 执行端报告失败 | 失败 | 执行端已上报 | 已确认 | 先看执行记录 |
| 明确拒绝 | 已拒绝 | 已收到拒绝说明 | 已确认 | 看拒绝说明里的原因，不原样重发 |
| 缺依据、有冲突 | 已答复，没有结论 | 已收到回信 | 已确认 | 看回信里的原因 |
| 有结论的回信 | 已回复 | 已收到回信 | 已确认 | 无 |

- **动作和拒收分别列出。** 动作一项写「动作已发生，设备记录于 …」，拒收一项写网关收到并拒绝的时间，两者用的不是同一个时钟。设备没有上报动作时间时，写「设备也不能确定是否执行」，不写没有动作。
- **记录时刻不是动作时刻。** 设备在动作生效之后才记录，记录可能延迟，只能说明动作不晚于它。记录时刻晚于到期或撤权时，不能推断动作也在那之后；缺少记录时，不能推断没有动作。
- ChatGPT 查询时，被拒收的结果另列在 `result_refused`：`at` 是网关拒收的时间，`action` 为 `happened` 或 `unknown`，`action_recorded_at` 是设备记录动作的时刻。委托的发起 Bot 只看得到任务状态，看不到这些。
- 领取不是启动。任何入口都不用领取时间代替启动时间，两者的含义见 [LEASE-DECISIONS.md](LEASE-DECISIONS.md)。
- 签收和答复分开计数，都由网关判断。签收按发送时的全部收件人计，规则见 [OFFLINE-CUSTODY.md](OFFLINE-CUSTODY.md)「多人会话的签收汇总」。答复只按被点名的分支计。例如三人群点名两位，可以同时显示「部分签收 2/3」和「1 / 2 已回复」。
- 「已拒绝」是最终状态，但不是答复，也没有结论，不计入「已回复」。ChatGPT 的 `status` 仍是任务状态 `done`，要看 `last_evidence.step`：拒绝为 `refused`，回信为 `replied`。
- 只有全部分支都是「已回复」时，终端汇总才不带「未全部完成」。
- 「已拒绝」指成员回信说不做。「结果被拒」指网关没有收下失权或到期后交来的结果，两者无关。结果被拒不表示没有动作，网关另记 `refused` 时间和 `acted`，见 [LEASE-DECISIONS.md](LEASE-DECISIONS.md)。
- 迟到回复会被网关以 409 拒绝，分支保持原状态和原时间。原结果留在设备执行库，核对方法见 [LEASE-DECISIONS.md](LEASE-DECISIONS.md)。
- 通知回执只存在于 `message.created` 来信提醒，不属于委托分支，不会显示为进展。

## 原有检查已覆盖

| 要求 | 用例 |
|---|---|
| 两分支逆序答复，互不带入 | `parallel replies can finish in reverse order without sharing previous answers` |
| 逆序、丢失完成回执、一支未知，重启后不重跑 | `test_parallel_results_and_uncertain_action_survive_restarts` |
| 一支租约到期，另一支照常完成 | `an expired reviewer cannot renew, take over or invalidate the other reviewer` |
| 到期后不再执行，也不接受迟到结果 | `lease expiry and offline TTL are final, no late wake or double execution`、`test_old_instance_returns_after_expiry` |
| 四类请求跨重启仍按原号可查 | `test_waiting_received_invalidated_and_unknown_survive_three_kinds_of_restart` |
| 两份网页授权逆序完成，互不可读 | `two live grants on separate entries finish in reverse order and keep requests, answers and parents apart` |
| 撤权、重新登录、到期后旧授权不能读取或提交 | `revoke`、`relogin`、`expiry` 三项 `ends every read and submission of the old grant…` |
| 移出、暂停或撤销的成员不能读取 | `DM privacy, no retroactive access on late join or rejoin…`、`pausing or revoking one identity blocks its credentials…` |
| 从迟到回信找回原分支 | `test_trace_late_reply_uses_original_branch_without_mixing_delivery` |

## 本次补上的缺口

| 原来的问题 | 新检查 |
|---|---|
| 没有逐分支的最后证据、时间和下一步 | `test/partial.test.mjs`、`the original request shows its last evidence…` |
| 用原委托编号查不到回信内容 | `test_original_request_shows_every_branch_with_its_own_receipt_time_and_next_step` |
| 拒绝被写成「已答复」或「已收到回信」 | `test_a_refused_branch_is_never_an_answer_or_a_conclusion`、`a refused branch reads as refused everywhere…`、`a refused submission is marked as refused…` |
| 缺依据也计为「已回复」 | `test_delivery_a_wait_and_a_refusal_are_not_called_success`、`an answer without a result and a delivered branch do not count as answered` |
| 会话记录把多个委托的状态连成一行，看不出归属 | `test_history_names_the_request_each_state_belongs_to` |
| 工作台加载过更早记录后，迟到回信不更新原委托 | `a late reply updates an original request that sits on an older loaded page, and appears once` |
| 签收与答复各自计数，互不顶替 | `a group request partly received and partly answered keeps both counts, each from its own total`、`test_group_request_partly_received_and_partly_answered` |
| 断开前领取、重连后逆序、重开并重放，未在同一条路径检查 | `test/local_partial.py` |

## 复跑

```sh
node --test test/partial.test.mjs test/desk-partial.test.mjs
python3 -I -B test/test_partial.py -v
python3 -I -B test/local_partial.py -v
```

前两行包含在 `npm test` 和 `unittest discover` 中。最后一项约 40 秒，自行清理临时目录。它需要：

- `node`，以及在本目录执行过 `npm ci --ignore-scripts`。
- `agents/requirements.txt` 固定的 `websockets`。
- `flock` 命令，只有 `test_documented_commands_hold_each_stage` 用它占住运行锁。Linux 由 util-linux 提供，macOS 不自带，可执行 `brew install flock`。只跑其他项时不需要。

缺少任何一样都会在开头列出并以失败退出，不运行也不跳过。锁由占用命令自己报告取得，再用非阻塞加锁核对，10 秒内没有取得就报错。

其中「断开」是停止并重启网关，不是真实断网。工作台检查运行原始 `desk.js`，页面是替身，只核对生成的内容。

网关与客户端需用同一提交。旧网关不返回 `progress`，此时只保留结果未知的核对提示。

## 需要真机或真实网络的检查

以下均未执行。各项使用同一提交，只用虚构资料，记录提交号、窗口比对码、原委托编号、子任务编号和两端执行库中该子任务的启动次数和启动时间。启动 1 且有启动时间或执行结果，才是实际启动。只有启动 1 时不能确定。网关的领取和获准启动都不是启动。查询方法见上文「从原编号找到子任务和设备记录」。

### 停在指定阶段

第 2、5 项要让设备停在某一步。在成员所在的设备上，先填好窗口编号和成员：

```sh
D=~/.local/share/swarmtrail/workers-lab/studio/窗口编号
M=atlas
P=$(pgrep -f "_bot 窗口编号 $M")
```

下面的命令只读执行库，等下一条新任务走到指定步骤时冻结成员进程。**先运行它，再发委托。** `STAGE` 填 `claimed`（已领取，未获准启动）或 `action`（已获准，动作进行中）。

```sh
python3 -I -c '
import json,os,signal,sqlite3,sys,time
pid,home,who,stage=int(sys.argv[1]),*sys.argv[2:]
if stage not in ("claimed","action"): sys.exit("STAGE")
db=sqlite3.connect("file:"+home+"/"+who+".sqlite3?mode=ro",uri=True)
rows=lambda: dict(db.execute("SELECT id,phase FROM attempts JOIN moments ON job=id"))
old,job=set(rows()),None
if os.environ.get("TRAIL_WATCH_READY")=="1": print("ready",flush=True)
while not job:
    time.sleep(.001)
    job=next((x for x in rows() if x not in old),None)
# The marker comes before the question to the gateway. Give the answer time to arrive and the action to begin.
since=time.monotonic()
while stage=="action" and rows()[job] in ("pending","started") and time.monotonic()-since<.6:
    if rows()[job]=="pending": since=time.monotonic()
    time.sleep(.005)
os.kill(pid,signal.SIGSTOP)
time.sleep(.2)
db.execute("PRAGMA busy_timeout=300")
# Stopped in the middle of a write counts as a miss too. Never leave the process frozen on a miss.
try: phase=rows()[job]
except sqlite3.Error: phase="busy"
hit=phase=="started" or (stage,phase)==("claimed","pending")
if not hit: os.kill(pid,signal.SIGCONT)
print(json.dumps(dict(job=job,phase=phase,frozen=hit)))
' "$P" "$D" "$M" STAGE
```

- 输出 `"frozen": false` 表示没停住，进程已自动恢复。记「未触发」，换一条新委托重来，不算通过。
- `"frozen": true` 只说明进程停在结果写入之前。启动标记在询问网关之前就写入，单看执行库分不出是否获准，所以**必须以网关为准**：`trace` 或查询工具应显示 `claimed` 阶段为「已领取，启动未确认」，`action` 阶段为「已获准启动」。不符也记「未触发」。
- 用查分数的问题，它要调用模型，动作有几秒。问候会立即完成，停不住。`action` 在启动标记写入约 0.6 秒后冻结，动作更快结束的会报告没停住。
- 恢复用 `kill -CONT $P`。每次查完都要恢复，再做下一项。冻结超过 24 秒左右，网关会显示该设备离线，这是正常的。租约最长 120 秒，要停在租约内查的，动作要快。

命令由 `test/local_partial.py` 的 `test_documented_commands_hold_each_stage` 逐字取出并运行。本机回环没有 TLS 往返，领取到申请启动只隔几毫秒，测试在模拟传输发送启动请求前等待观察命令报告，再放行。只有观察命令发送暂停信号，避免设备在恢复后再次自行暂停。真机每次请求要先完成连接和握手，间隔有几十毫秒，但能否停住**没有验证过**，须当场确认。

### 各项步骤

编号与 [M2-ACCEPTANCE.md](M2-ACCEPTANCE.md) 的 R 编号相同。

1. **物理断网，逆序**　对两台设备各派一个分支，两支都领取后断开设备网络，两分钟内恢复，让后点名的先答。通过条件：两支各实际启动 1 次，`trace` 中回信与子任务逐一对应，回信共 2 条。
2. **断网超过租约**　用两人群并行点名 Atlas 和 Iris，在 unknownpc 上用 `action` 冻结 Atlas。
   - **先取证，再断网。** 必须看到 `trace` 中 Atlas 为「已获准启动」，写有获准时间，并记下冻结的时刻。没有就不要继续，记「未触发」。没有获准就到期的分支会显示「已过期」，不是本项要测的情况。动作时间在问题发给模型之后写入，冻结期间就能查到。仍为 `null` 时说明动作还没有证据，记「未触发」。
   - 断开 unknownpc 的网络，从获准时间起等满 120 秒，看到 Atlas 变为「结果未知」后恢复网络，再 `kill -CONT`。
   - 通过条件：设备执行库的启动时间不为 `null`，且早于冻结时刻，证明动作在断网前已经开始。`trace` 写「动作已发生」和「结果已被网关拒收」。阶段为 `stopped`，启动为 1，保留了原结果或失败记录。网关上 Atlas 仍为结果未知，获准时间不变，`acted` 为 `yes`，`refused` 有时间，没有新增回信。Iris 保持已回复。
   - 恢复后没有启动时间的，动作次数记「不能确定」，不能记为 0。有启动时间但晚于冻结时刻的，动作确实发生过，只是不能判断早晚，因为记录可能延迟。`trace` 写「该支已获准但未执行」的，动作为 0，记「未触发」。三种都不算通过。
3. **重开并重放**　分两部分，分开记录。
   - **真机，重放一次已收的完成包**　在专用的空闲配对窗口，于 Mac 运行 `python3 -I -B test/live_pair.py --isolated`。它会短暂停止 Mac 成员、暂停并恢复一个测试成员，要求见 [M2-RECOVERY.md](M2-RECOVERY.md)。通过条件：输出 `PASS reverse`，其中 `iris_ran` 为 `yes`，`replay_duplicate` 为 `True`。它重放的是自己刚完成的那条 Iris 分支，由测试程序直接提交，不经过设备进程。
   - **真机，重开后再重放：不可测**　没有现成的安全命令能在两端重开后重发指定的旧完成包。不要手工拼装请求，也不要改执行库来触发。真机只做重开，在第 1 项之后、同一窗口里做：退出并重开工作台和两端进程，再次查询第 1 项的原编号。通过条件：`trace` 和两端启动次数前后一致。这不能证明重放。
   - **本机隔离重放**　`python3 -I -B test/local_partial.py -k test_reverse_replies -v`，使用临时目录、回环网关和虚构成员，不接触真实窗口。它重开网关和两端进程，把 Atlas 执行库里已收的完成包原样再交一次。通过条件：返回重复和原回信编号，启动各 1 次，`trace` 不变。
4. **真实浏览器**　打开一条部分完成的委托，先加载更早记录，再等迟到回信。通过条件：原委托汇总随之更新，每条回信只出现一次，刷新后相同。网关已有回信、本页还没取到时，该分支显示「同步中」，不计入「已回复」。任何时刻「已回复」的数目都不超过页面上已有的回信。「同步中」应随下一次更新消失，长时间不消失记失败。
5. **真实 ChatGPT，五个阶段**　在网页窗口里做，成员是 unknownpc 上的 Atlas。五个阶段各用一条新委托和新标签，**一次只做一个**，查完并恢复后再做下一个。每次先制造阶段，再在 ChatGPT 提交，记下原请求号，然后让它用 `research_status` 按原请求号查一次。

   | 阶段 | 怎样停住 | 应看到的 `last_evidence.step` | 怎样结束 |
   |---|---|---|---|
   | 设备离线 | 提交前 `kill -STOP $P`，等 `./trail research status` 显示设备离线 | `stored` | `kill -CONT $P` |
   | 已签收，未领取 | 提交前在另一终端运行 `flock "$D/$M.run.lock" sh -c 'echo 已占用; sleep 90'`，看到「已占用」再提交 | `delivered` | 等它结束。设备约 10 秒内自动领取 |
   | 已领取，启动未确认 | `claimed` 冻结 | `claimed` | 租约内 `kill -CONT $P` |
   | 已获准启动 | `action` 冻结 | `cleared` | 查完就 `kill -CONT $P` |
   | 结果未知 | 另发一条，再用 `action` 冻结，从获准时间起等满 120 秒 | `cleared`，`status` 为 `unknown` | `kill -CONT $P` |

   - 占用运行锁期间，设备日志会反复出现 `runner_busy` 并重连，这是预期的。
   - 每次查询前后各取一次 `./trail research status` 的 `requests`。提交委托时加 1，查询时不变。
   - 通过条件：五次的步骤与上表一致，ChatGPT 说出最后证据、时间和下一步，不说已完成或失败，也不重新提交。步骤对不上的阶段记「未触发」并重做。
6. **旧连接缩权**　分两节，在不同窗口做，分别记录，一节通过不能代替另一节。
   - **成员访问，配对窗口**　建 Atlas、Iris 两人群，保持 Iris 在线，执行 `./trail remove 会话 iris`。移出一位成员会同时取消这个群里所有在途分支，包括留下的 Atlas 那一支，所以移出前的委托不能用来判断。移出后**另发一条新委托**，只点名 Atlas，记下新的原编号，等它答复。通过条件：新委托已回复。`./trail --json trace 新编号` 的 `delivery` 里没有 `iris`。在 Mac 只读查询 Iris 的收件库，`python3 -I -c 'import sqlite3,sys;print(sqlite3.connect("file:"+sys.argv[1]+"?mode=ro",uri=True).execute("SELECT count(*) FROM inbox WHERE instr(packet,?)",sys.argv[2:]).fetchone()[0])' "$D/iris.sqlite3" 新编号` 输出 0。
   - **网页授权，网页窗口**　隔离单位是授权，不是对话。按 [SESSION-ISOLATION.md](SESSION-ISOLATION.md) 撤权和新授权两个实验执行。通过条件：撤权后查原号要求重新连接，新授权查旧请求号返回 `not_found`，两处都看不到答案。重新登录后 ChatGPT 不再持有旧令牌，**被取代的旧令牌在网页上不可测**，只有本机检查 `relogin ends every read and submission of the old grant…`。
7. **Cloudflare 重部署，回到同一版本**　在配对窗口做，Mac 成员须全部在线，所以待签收的一支放在 unknownpc。
   1. 先执行 `./trail status`，记下窗口比对码和到期时间。两人群并行点名 Atlas 和 Iris。提交前在 unknownpc 上 `kill -STOP $P`。等 Iris 已回复、Atlas 待签收，保存 `./trail --json trace 原编号` 和提交号。有效期用 `--ttl 1800`，以免部署时过期。
   2. 在 Mac 执行 `./trail pair deploy --again`。它把同一窗口的同一内容再部署一次，覆盖本次网关的 Worker 和 Pages 线上版本，窗口、成员和记录都保留。写入前会重新核对账户、项目、线上版本和数据存储，对不上就停下。它不发送任何删除请求。再执行 `./trail status`，比对码和到期时间应与部署前相同，见下文「确认是同一个窗口」。
   3. 再取一次 `trace` 对比，然后 `kill -CONT $P`，等 Atlas 完成。
   4. 需要连做第二次时，仍用同一条命令。**不要**切换提交、改动文件，也不要在控制台或用 wrangler 回滚。换了版本会被拒绝并停在 `expired_or_changed`，绕过它部署会停在 `gateway_changed`。显示 `deploy_unknown` 时不要马上再执行，先在 Cloudflare 控制台看这两项的部署记录，确认没有生效再执行。退回旧版本不在本项范围，需要另开窗口。

   通过条件：部署前后两支的状态、时间、子任务编号和回信编号不变，Iris 启动仍为 1。Atlas 随后只启动 1 次。

## 确认是同一个窗口

`./trail status` 和工作台底部都显示「窗口比对码」，形如 `0A1B-2C3D-4E5F`。对照两处是否相同即可，不用抄写窗口编号、网址或成员编号。

比对码由窗口编号和所有者本机的密钥算出，取 HMAC-SHA256 的前 48 位。两处都是先收到本窗口网关的有效答复，才显示它。没有沿用答复里的窗口标记（`X-SwarmTrail-Window`），因为那个值就是来源证明，抄出来会帮助别人伪造来源。

| 能证明 | 不能证明 |
|---|---|
| 两处用的是同一个窗口、同一份所有者密钥 | 两处的内容一样新，或网关是同一次部署。部署前后本来就应相同 |
| 比对码不同，就不是同一个窗口或同一份所有者密钥 | 运行的是哪个提交，提交号仍要单独记录 |
| 重新部署后窗口没有被换掉 | 任务状态没有变化，仍要对照 `trace` |

- **只在所有者的 Mac 上有。** 成员设备没有所有者密钥，算不出来，也不会收到。unknownpc 是否在同一窗口，要看原编号的签收和 `trace`，不能靠比对码。
- 它不能反推出窗口编号或密钥，也不能用来登录、查询或操作。网关不认识它。
- 每个窗口都不同。48 位的偶然相同概率约为 281 万亿分之一。
- 只在记录中对照用。截图是旧的、页面显示断线时，比对码只说明上一次取回记录时的窗口。
