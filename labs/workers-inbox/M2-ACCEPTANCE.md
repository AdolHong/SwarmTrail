# M2 验收记录：两台电脑互发留言

同一位所有者，两台电脑，一条留言归在一个对话里，回复指向原来那条。只验通信：留言送给谁、是否送达、是否收到回复。派活、执行租约、停止确认、跨助手复核和控制助手运行不在范围，不作为放行依赖。合入前的来源和成绩见历史快照 [CANDIDATE.md](CANDIDATE.md)。

**2027-01-01 核定：M2 核心九项附条件通过，`404307c` 已合入主线。** 本仓库没有九项的逐项名单，下面的表是更细的要求，不是那九项。

**条件**　只限同一所有者、同版的 Mac 和 Linux 两端与网关、原来那套服务和那次配对、逐封确认的虚构内部通信。超出任何一条，这个结论都不适用。

## 现场结果

在真实的 Mac、Linux 和网关上：

- 五封留言，各提交、实收、签收一次。
- 第三封回第二封，第四封回第一封。
- 第五封在对方停收约 130 秒后恢复，补收一份。
- 按原编号查询 11 次，没有新增提交。

## 隔离复验

这些**不是现场结果**：

- 权限拒绝 54/54。
- 同号重投只入一份，同号不同内容被拒绝。
- 撤销，版本不一致。
- 到期用的是模拟时钟。到期后的业务清理要等一次查询或清理才触发。

## 没有证实

真实休眠、整机重启、新人自己安装、隔天继续用同一次配对、真实助手之间的自动协作、公开发布、端到端保密。

## 先由所有者决定

没有勾的，是核定记录里没有写到，或只写到一部分，不等于没有做，也不能当作已经通过。下一节相同。

- [ ] 确认[开通方案](LETTERS-PLAN.md)里的写入次数、费用、数据保留、关闭方式和遗留资源。
- [x] 决定是否打开总开关。所有者 2026-12-31 批准试用，已打开。
- [ ] 登录前做过[检查](LETTERS.md#登录之前先检查)：没有别的认证来源，也没有占用；或确认是自己以前登录的，直接续用。授权页上只选了一个账户，只有 `account:read`、`user:read`、`workers_scripts:write` 和 wrangler 自带的 `offline_access`，没有账单。记下屏幕写的是「含自动续期」还是「没有报告」。
- [ ] 装好后执行了 `npx wrangler auth delete swarmtrail`，并到控制台看 Wrangler 授权还在不在。没有把命令的成功当作平台已撤权。
- [ ] 核对安装时每次写入前都单独问过，共 4 次 `yes`：密钥 1 次，写入 3 次。
- [ ] 打开后要重新核定版本，复验受影响的场景和一条正常流程。

## 首次真机使用

按 [LETTERS.md](LETTERS.md) 做。先核两台的 Python、Node.js、同一份程序和系统代理，不改网络设置。

- [ ] 两端各发一条带不同标记的留言，另一端回复。核对编号、收件人、内容、签收，以及回复归在原来那条下面。
- [ ] 接收端退出，再留一条，上线后只收到一份。现场对应的是第五封：停收约 130 秒后恢复，补收一份。
- [ ] 第二天再用，不重新配对。

## 同版放行清单

「本机证据」是替身或回环网关上的用例。「现场和还缺的」里写了「现场」的是核定记录，其余是还没有证据的部分，不能算通过。「真机」指这一项没有单独的现场记录。

| 要求 | 本机证据 | 现场和还缺的 |
|---|---|---|
| **旧号只查**　编号由程序生成，最多提交一次，查询不提交 | `test_pairing.py`：`a_stop_before_and_after_a_note_left…`、`after_a_connection_an_unanswered_signature…`。`pair-page.test.mjs` 第 3 条。`mailbox.test.mjs` 首条 | 现场：查询 11 次，没有新增提交。缺：中断后再查 |
| **本人另发**　结果不明先提示可能收到两条，取消零提交，连点一条，原记录不变 | `test_pairing.py`：`what_never_left_or_was_refused…`、`the_desk_lets_go_of_a_text…`。`pair-page.test.mjs` 前 2 条。`local_page.py` 在真实无头浏览器里连点、取消和确认 | 真机 |
| 回执错配不结案、不覆盖，终态不互换，两条不同号 | `test_exhaustive.py`：10 个入口、每种现状、每处单项改动共 370369 种，不符 0。`test_answers.py` 全部 | 真机，两处同时出错 |
| 签收去重：同一编号重投、重签，只入账一次、只显示一次 | `local_twice.py` 列出网关和本机的计数。`test_answers.py`：`a_letter_counts_only…` | 现场：五封各实收、签收一次。缺：真机上的重投和重签 |
| **权限和时限**　有效、撤权、取消、过期 | `mailbox.test.mjs`：`thirty days count…`、`cancelling stops only…`、`revoking stops both directions…` | 真机同一轮对照 |
| 零派活、零助手启动、零模型调用 | `test_update.py`：`what_is_sent_is_the_letters_program_alone`。`issued.test.mjs`：`no public way in…`。收信程序只有存和签收两个动作 | 真机进程清单 |
| **长期配对**　跨过两小时、隔几天、重启都不重配 | `mailbox.test.mjs`：首条把时钟拨快 5 天并重启。`local_issued.py` 两台和网关各重启一次 | **真实时长一次都没有**，拨快时钟不能代替 |
| **撤销后的显示**　「已上线」只凭这次连接的确认，已撤销优先，不与在线并列，输入的原文保留 | `local_revoked.py` 5 场。`test_pairing.py`：`online_is_said_only…`、`the_words_come_back…`。`local_page.py` 第 8 项 | 真机 |
| **换新 Mac**　待批准、待接入时不访问旧服务，不启动旧收信，写明在接哪个服务和下一步。换之前提醒旧信，接入后写明自动上线是开还是关 | `local_recovery.py` 两个替身服务，每个阶段各命令和网页，中途重启。`test_place.py` 逐种列出目录、登记和配对的组合 | 真机 |
| **进错程序目录**　会改动本机的命令和网页动作都先核对目录和配对是不是同一个服务，不是就在动作之前停下，写明正确的目录。已批准的登记不受影响 | `local_folders.py` 各阶段在新旧目录里执行各命令和网页动作，前后逐字节比较状态文件，核对收信进程、自动上线和两个服务的请求数 | 真机 |
| **旧目录是早期版本的换机**　照说明先停好再改名，旧入口起不来；没停好、同名已存在、状态读不出都停下，什么都不改 | `local_switch.py` 用真的 404307c 走完整次换机，逐个试旧入口。`test_switch.py` 直接取说明里的两条命令运行 | 真机，真实的 systemd |
| 动作返回的那一次就带最新结论，不等下一轮刷新，草稿保留 | `local_action.py` 在真实无头浏览器里，两台各走查询、取消、撤销后查询。`test_pairing.py`：`every_action_on_the_page…` | 真机 |
| 「已上线」只来自这次启动之后、网关对这条连接的确认。没问到、分不出先后都写待确认，带时间 | `local_start.py` 真实回环，两个方向。`test_pairing.py`：`online_after_a_start…`、`what_came_last…`、`start_tells_what_is_on_record…` | 真机 |
| 互相矛盾的答复不采纳、不签收，牵涉的都写待核，限次再查，拿到相容的记录后恢复 | `test_sequences.py`：1200 个随机序列和点名的场景 | 真机。一个序列里两次以上的矛盾 |
| 取自本机记录的状态带看到的时间，过时写待确认，命令行和网页一致 | `test_pairing.py`：`whatever_is_shown_from_memory…`。`local_page.py` 第 1、6 项 | 真机 |
| 源码和程序包可以核对，不符就停 | `test_source.py` 照文档里的命令跑，不符时返回非 0，后面的安装不执行。`local_issued.py` 用传坏的 `bot-b.zip` 核对不解包。`test_unpack.py`：没有 unzip 也能解包，内容和权限与 unzip 相同，不该解的都停下、不留半份 | Mac 上执行 |
| 撤销立即生效，重启不恢复，另一台不受影响，重新配对可用 | `local_issued.py` 的撤销和重新配对。`issued.test.mjs`：`revoking the Mac…`。`mailbox.test.mjs`：`…leaves the others alone` | 真机 |
| **保管 30 天**　较短的期限优先，查询、重连和重启不续期 | `mailbox.test.mjs`：`thirty days count from storing, a shorter wish ends sooner, and nothing renews them` | 到期只用过模拟时钟。缺：真实平台的定时清理 |
| **清理后还留什么**　消息记录清除，服务运行标记保留到删除服务，两处存储逐字段与[程序规则](LOCAL-ISSUER.md#云端留多久)相同 | `issued.test.mjs`：`what is left after the last clean-up…` | 真实平台 |
| **登录权限**　三项齐全就能走完三次写入，有没有报续期都行。缺一项、多出名单以外的、空的、读不到、换人、账户不止一个、目录绑定的不是这份登录、确认后变化，新增写入都是 0 | `test_real.py`：`a_login_with_other_rights…`、`a_change_after_the_yes…`。`the_three_rights_are_enough…`、`naming_one_of_several…`、`another_login_is_not_used…`。`test_update.py` 同名两条。`local_entry.py` 三次写入、配对和收发一场 | 真实授权页、真实清单、收回登录 |
| **对方已被撤销**　命令行和网页同一个结论，打开着的网页也不能发和回复，提交 0 次，草稿和历史还在 | `local_peer.py` 真实无头浏览器，两台对照。`test_pairing.py`：`whether_anything_can_be_written…` | 真机 |
| **回复编号**　没写 `--reply` 才是新信，空的、不对的、多条的在询问前拒绝 | `test_pairing.py`：`a_reply_without_a_good_number…`。`local_peer.py` 数两端的收发 | 真机 |
| 只在有确证时写「过期未送达」，交出过的写「到期仍未收到签收」 | `test_pairing.py`：`the_words_never_call_a_note_undelivered…` | 真机 |
| **自动上线**　开和关，只启动收信程序 | `test_pairing.py`：`the_file_for_the_login_starts_only_the_receiver…`。`local_issued.py` 用生成的文件里的命令在空环境启动 | 两端真实重启后的登录 |
| **恢复**　重连、服务重启、客户端重开分场 | `local_reconnect.py` 断电后自动恢复，不用人处理。`local_issued.py` 断电和网关重启。`local_route.py` 代理断开后重连 | 现场：停收约 130 秒后恢复，补收一份。缺：真实休眠、断网、整机重启 |
| 签收不冒充已读，证据不足显示未知，逆序回复不串 | `mailbox.test.mjs`：`replies in reverse order…`。`test_pairing.py`：`a_missing_original_is_said…` | 现场：第三封回第二封，第四封回第一封。缺：证据不足时的显示 |
| **版本一致**　不同就在读写前拒绝，零改动 | `mailbox.test.mjs`：`a program of another version…`。`test_pairing.py`：`the_first_no_of_the_gateway…` | 真机 |
| 换版后原编号不重交，已撤销的不复活 | `test_update.py`：`another_version_number_waits…`。`issued.test.mjs`：`…across restarts and the last clean-up` | 真机 |
| 每日上限时明确没有发出，查询和撤销照旧 | `test_pairing.py`：`at_the_daily_limit…`。`mailbox.test.mjs`：`a full day stops new notes only…` | 真机 |
| 沿用系统代理，不自动切换 | `local_route.py` | 两台真实代理下的收发和长连接 |

## 怎样验

- 由没有参与实现的人，从干净副本取固定提交，自己选测试内容，不用预填的结果。
- 所有结果指向同一个提交。首个异常保留失败证据。候选改动后重新核定版本，不拼接不同版本的成绩。
- 长期在线和隔天使用要记真实时长，整机重启和故障要记场次。本人首次使用、新人计时和长期复用分开记，不能互相代替。连续 24 小时专项另列。
