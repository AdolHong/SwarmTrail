# 按原号查看分支进度与部分结果

一条委托点名多位成员时，每位成员是一个分支。发起人凭原委托编号查看各分支，不重发、不重跑。本页结果来自本机回环网关和虚构数据，不能代替文末的真机检查。

## 在哪里看

- 终端：`./trail trace 原委托编号`。加 `--json` 时，`jobs[].progress` 是各分支证据，`answers` 是各分支回信。
- 工作台：委托下方的汇总、右侧「最近的委托」和「详情」。
- ChatGPT：`research_status`、`delegation_status`、`read_mac_message` 返回 `last_evidence`（步骤和 UTC 时间）、`confirmed`，需要时另带 `next_step`。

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
| 获准启动或启动未记录，租约已过 | 结果未知 | 已获准启动或已领取 | 未确认 | 按子任务编号核对设备执行记录 |
| 设备重启后报告无法判断 | 结果未知 | 执行端已上报 | 未确认 | 同上 |
| 获准启动或启动未记录后，被取消或撤权 | 已取消 | 已获准启动或已领取 | 未确认 | 同上 |
| 过期，或领取前被取消 | 已过期、已取消 | 已存网关或已签收 | 已确认未获准开始 | 如仍需要，由本人新开委托 |
| 执行端报告失败 | 失败 | 执行端已上报 | 已确认 | 先看执行记录 |
| 明确拒绝、缺依据、有冲突 | 已答复，没有结论 | 已收到回信 | 已确认 | 看回信里的原因 |
| 有结论的回信 | 已回复 | 已收到回信 | 已确认 | 无 |

- 领取不是启动。任何入口都不用领取时间代替启动时间，两者的含义见 [LEASE-DECISIONS.md](LEASE-DECISIONS.md)。
- 签收和答复分开计数，都由网关判断。签收按发送时的全部收件人计，规则见 [OFFLINE-CUSTODY.md](OFFLINE-CUSTODY.md)「多人会话的签收汇总」。答复只按被点名的分支计。例如三人群点名两位，可以同时显示「部分签收 2/3」和「1 / 2 已回复」。
- 只有全部分支都是「已回复」时，终端汇总才不带「未全部完成」。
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
| 明确拒绝或缺依据也计为「已回复」 | `test_delivery_a_wait_and_a_refusal_are_not_called_success`、`a refusal and a delivered branch do not count as answered` |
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

前两行包含在 `npm test` 和 `unittest discover` 中。最后一项约 15 秒，准备要求同 `local_handoff.py`，自行清理临时目录。其中「断开」是停止并重启网关，不是真实断网。工作台检查运行原始 `desk.js`，页面是替身，只核对生成的内容。

网关与客户端需用同一提交。旧网关不返回 `progress`，此时只保留结果未知的核对提示。

## 需要真机或真实网络的检查

以下均未执行。各项使用同一提交，只用虚构资料，记录提交号、原委托编号、子任务编号和两端 `attempts`。

1. **物理断网，逆序**　对两台设备各派一个分支，两支都领取后断开设备网络，两分钟内恢复，让后点名的先答。通过条件：两支各启动 1 次，`trace` 中回信与子任务逐一对应，回信共 2 条。
2. **断网超过租约**　一支开始动作后断网超过 120 秒，另一支正常。通过条件：前者为结果未知，最后证据是获准启动时间。恢复后设备记录有动作时间，迟到结果被拒，状态和获准时间不变。没有获准和动作的证据时，只能记为到期后启动 0，不算通过。另一支保持已回复。
3. **重开并重放**　第 1 项完成后退出并重开工作台和两端进程，重放一份已收完成包。通过条件：网关返回重复和原回信编号，启动次数不变，`trace` 前后一致。
4. **真实浏览器**　打开一条部分完成的委托，先加载更早记录，再等迟到回信。通过条件：原委托汇总随之更新，每条回信只出现一次，刷新后相同。
5. **真实 ChatGPT**　设备离线、已签收未领取、已领取未确认启动、已获准启动、结果未知时各查一次原请求号。通过条件：ChatGPT 说出最后证据、时间和下一步，不说已完成或失败，网关 `requests` 不增加。
6. **旧连接缩权**　保持成员设备在线，移出会话后由另一成员答复。另在 ChatGPT 重新登录，再用被取代的旧授权查原号。隔离单位是授权，不是对话。通过条件：旧设备连接收不到新内容，旧授权返回未授权，两处都看不到答案。
7. **Cloudflare 重部署**　一支完成、一支待签收时重新部署同一项目。通过条件：两支状态、时间和回信编号不变，待签收的分支随后只启动 1 次。
