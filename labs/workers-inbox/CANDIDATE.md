# M2 候选版

> **这是中间版，供先验其他工单。ADO-24 未通过。** 缺证重提、错配回执、拒绝后再交三组正在 `dev/reverse-cancel` 返修。ADO-25 的停止确认另在 `dev/stop-confirm` 返修。两者之后作为后续提交并入，并在新提交上重跑全套。

**这是等待独立验收的候选版，不是发布。** 没有部署，没有合入主线，没有真机结果。**线上首装未开放。ADO-25 的原标准仍未通过。**

## 来源

三个来源都用保留历史的合并并入，原提交没有改写。

| 分支 | 提交 | 内容 | 状态 |
|---|---|---|---|
| `dev/reverse-cancel` | 9142e1f | ADO-24、ADO-50、ADO-52：原号能否再提交只由一处判断，绑定首次保存的全部内容，反向留言期限和取消，拒绝码说明 | 已并入，**ADO-24 未通过**，返修中 |
| `dev/first-install` | 9f7c48c | ADO-79、ADO-83：按编号首装、两轮窗口，真实入口不清理 | 已并入 |
| ADO-25 显示与核权 | 4661945 | ADO-25：动作入口核对、后续核对、停止情况 | 已并入，原分支未改 |

候选自己另有几处改动：到期后不交付正文（ADO-85），查回执遇到状态变化时重读，拒绝清理时不查登录身份，CI 失败时给出脱敏原因。

## 交付的是什么

M2 工作台按现有代码只在 `labs/workers-inbox` 的源码副本里使用，版本是整个仓库的提交号，还没有可下载的正式版。给其他设备的压缩包由 `trail` 命令从这份源码生成。

| 制品 | 版本 | 含不含 M2 工作台 | 状态 |
|---|---|---|---|
| 主项目 Python 轮包 `swarmtrail` | 0.2.1.dev1 | **不含**，两边代码互不引用 | 能演练，**没有批准交付** |
| 同上，首个候选 | 0.1.0.dev0 | 不含 | 摘要早已批准，只能从该版本的源码生成 |
| `labs/workers-inbox` 源码 | 按提交号，`package.json` 的 0.1.0 不对外发布 | 就是它 | 本中间版 |

手动制品入口是 `ci/candidate.py` 和托管工作流 “Verify wheel candidate”。它原来写死 0.1.0.dev0、13 个模块和一个整包摘要，项目升到 0.2.1.dev1 后第一步就报 `project mismatch`，后面的六项拒绝测试、安装和卸载都没有机会运行。固定摘要是有意的，新内容要有人审过才能交付，所以没有放松：版本、成员和摘要改由 `ci/candidates.json` 列出，没列入的一律拒绝，列入但没批准的只能用 `--rehearse` 演练，不留下制品。用法见[制品说明](../../docs/delivery.md)。

**要由产品方决定**：0.2.1.dev1 的轮包该含哪些模块、是否批准，以及工作台是继续按源码使用、单独打包，还是装进轮包。

## 编号只提交一次

下表的测试结果来自更早的提交。此后按负责人 2026-12-30 的决定去掉了按原号重发：每个编号只由程序生成，只提交一次，之后只能查询，要再发就用原内容另发一条，见 [PAIRING.md](PAIRING.md#编号只提交一次)。只为重提服务的 `test_again.py`、`local_table.py`、`local_retry.py`、`local_target.py`、`local_closed.py` 和 `local_intent.py` 已删，仍成立的判据在 `test_once.py` 和 `local_once.py`。

查回执时对方恰好签收，会重新读取并确认。重新确认失败按答复不完整处理，不结案。

## 各项状态

| 项目 | 候选里有什么 | 没有满足的 |
|---|---|---|
| ADO-24、ADO-50、ADO-52 | 离线留言、原号查询和重提判断、期限和逐笔取消 | **ADO-24 未通过**，三组返修中。真机 O1 至 O12 未测 |
| ADO-25 | 动作入口和后续步骤核对许可，撤权后说明能证明什么 | **原标准未通过**，见下 |
| ADO-51 | 分支进度和部分结果 | 真机 R 组未测 |
| ADO-79、ADO-83 | 按编号首装、两轮窗口、三端加入，都只对本机替身走完 | 线上首装未开放，真机 P、T 组未测 |
| ADO-85 | 跨 Bot 只读复核，到期后不再交付正文 | 见下，真实额度未测 |
| ADO-86 | 状态目录保存和恢复 | 整机重启和 24 小时运行已延期 |

**ADO-25**　设备停在最后一次核对之后、动作之前，这时撤权或到期，恢复后仍会动作一次。撤权的“确认停止”新标准已获负责人批准，正在 `dev/stop-confirm` 单独返修，**本候选不含**。任何显示都不表示设备已全部停止，依据见 [ACTION-GATE.md](ACTION-GATE.md#委托结束后显示什么)。

**首装和清理**　真实首装未开放。真实入口不提供任何清理，因为平台没有条件删除，也排除不了同账户的其他写入，需所有者人工核对。本机替身保留清理对照。

**跨 Bot 复核**，依据见 [LEASE-DECISIONS.md](LEASE-DECISIONS.md#唯一例外跨-bot-只读复核)：

- 委托到期后仍交付正文的缺陷已修好。到期没有例外，出现就记失败。
- **正文交出之后才撤权，程序仍会读到正文，没有解决。** 独立验收读到 53 字节，没有回信。批准的例外只覆盖撤权与启动恰好重叠，不含这一种，所以单独计数，不算通过。
- 到期定时在 Mac 上**没有实测**，只查了官方资料和源码。启动前会实际试一次，不可用就拒绝启动。

## 独立验收提出的三件事

**1. 托管 CI 在 9f7c48c 上失败，原因证据不足。** 只有 `access/test_loopback.py` 退出 1，日志没有断言。`src`、`tests`、`ci`、`protocol` 在 6ecf073 和 9f7c48c 上完全相同，但这不等于查明原因。本机用 Python 3.11 和同版本依赖反复跑，处理器是 arm64，托管是 x86-64，**环境不同**：

| 条件 | 6ecf073 | 9f7c48c | e538a44 |
|---|---|---|---|
| 不加压，机器负载 4.6 至 11.5 | 4/4 | 4/4 | 4/4 |
| 限 2 核，另加 2 个占满处理器的进程 | 2/2 | 2/2 | 2/2 |
| 限 1 核，加 3 个占满处理器的进程，只跑单例 | 0/2 | 0/4 | 0/4 |

第三行的 10 次失败都是同一句 `M0 unavailable`：用例等网关启动的上限是 2 秒，机器极忙时不够。这说明该用例会因为慢而失败，**不能证明托管那次就是它**。断言、时限都没有改，也没有加重试。限 2 核时整个文件要跑 115 至 131 秒，已接近或超过 `check.py` 每项 120 秒的上限。

`check.py` 原来不打印，是有意防止泄露。原始输出现在仍然丢弃，失败时改为给出用例名、经过的本仓库代码行和断言文字。文字里只保留仓库中已公开的词和短数字，其余隐去。超时仍只有名称。

**2. 离线补收报“证据不全”，是产品缺陷，已修。** 位置是 `test/local_three.py` 第 346 行，在等 B 签收。查回执分两步，先读状态，再请网关按这份状态确认。B 恰好在两步之间签收，确认就被拒绝，回执其实没有缺失，也不是超时。在两步之间加 0.3 秒，修复前 10 轮出现 9 次，修复后 10 轮 0 次。不加延迟时本机 10 轮 0 次。独立验收那三次与此症状一致，但没有当时的请求记录可以逐次对应。现在只有状态确实变了、其他内容不变时才重读，并重新完整确认，最多三轮。其他情况仍报“证据不全”。

**3. 拒绝清理之前查了登录身份，已修。** 真实入口在任何读取之前就拒绝，已核实。隔离替身里，可能已部署的服务原来会先查一次登录身份再拒绝，测试没有计入。现在先看本机记录，平台请求和身份读取都是 0，用例两者都计数。删除请求丢了答复之后再运行清理，每次会查 1 次登录身份，平台请求是 0，用例现在按次核对。第二窗重核回执时确实会查身份，常规演练 1 次，故障演练 2 次，按命令计。真实命令一次会发几个请求未实测。

## 本机成绩

Linux，回环网关，虚构资料。没有真实账户、设备或模型。**全部首跑在同一提交 fe5e5b1 上完成**，并行 3 个，负载 2 至 8。之后只改了本文件。首跑只有已知失败，没有需要复跑的新失败。

| 套件 | 首跑 | 说明 |
|---|---|---|
| 仓库 `ci/check.py full` | 通过 | |
| `npm test` | 214/214 | |
| `unittest discover` | 257/257 | 前一提交 718affc 上 256/257，见下 |
| 工作台浏览器 `local_desk.mjs` | 5/5 | |
| `local_table.py`、`local_retry.py` | 58/58、29/29 | 原号重提判断表、工作台重试 |
| `local_closed.py`、`local_intent.py` | 17/17、18/18 | |
| `local_target.py`、`local_timeout.py`、`local_sender.py` | 5/5、4/4、5/5 | |
| `local_delegate.py`、`local_claude.py`、`local_consent.py` | 20/20、7/7、18/18 | |
| `local_delivery.py`、`local_order.py`、`local_stop.py` | 13/13、19/19、9/9 | |
| `local_lease.py` | 27/32 | 5 例已知失败 |
| `local_action_gate.py`，含随同运行的 19 例原租约用例 | 39/44 | 5 例已知失败 |
| `local_recheck.py` | 28/29 | 1 例已知失败 |
| `local_ownership.py`、`local_three.py` | 47/47、19/19 | |
| `local_offline.py`、`local_partial.py`、`local_preserve.py` | 8/8、8/8、5/5 | |
| `local_upgrade.py`、`local_handoff.py`、`local_conversations.py` | 2/2、2/2、1/1 | |
| `local_pairing.py` | 2 过，1 跳过 | |
| `local_research.py` | 0/2 | 没有本机模型 |
| `local_issued.py`、`local_install.py` 演练，各含普通、`--steps`、`--faults` | 6 次都通过 | |
| `local_candidate.py`、`local_older.py`、`local_older_m2.py` | 2/2、通过、通过 | |

**中断**　机器重启两次，当时没跑完的测试都算中断，已在 fe5e5b1 上重跑。

**改过的测试**
- `test_origin.py`：718affc 上首跑失败一次。用例在网关记下首次提交之前就计数，把迟到的计数当成重发。加 50 毫秒延迟，旧写法 7 种操作全部失败，改正后通过。现在还要求恰好 1 次。
- `test_newcomer.py`：新增重新确认失败时提交 0 的用例，从未交出和可能交出各四种答复。
- 按新规则改的旧用例都来自 9142e1f，涉及 `local_closed.py`、`local_intent.py`、`local_timeout.py`、`test_desk.py`、`test_lease.py`、`test_newcomer.py`、`test_offline.py`、`test_origin.py`、`test_studio.py`、`test_timeline.py` 和 `desk-partial.test.mjs`。候选自己的用例没有依赖“查无后再交”的。

**早先出现过的偶发失败**　在 e538a44 上，机器负载 4 至 14 时，`local_lease.py` 的 `test_25_and_80_ms_after_the_clearance`、`local_action_gate.py` 的 `test_N3_expired_before_the_first_read`、`local_three.py` 的 `test_5b` 各失败一次，这轮首跑都通过。前两例连不上本机网关，后一例得到“结果未知”，**原因未知**。

### 中间版 48b655f 之后的改动

只跑了受影响的部分，**全套要等两处返修并入后再跑**。

| 检查 | 首次 | 之后 |
|---|---|---|
| 制品入口，改动前 | `project mismatch`，后面都没运行 | |
| 制品入口演练，0.2.1.dev1 | 通过，六项 6/6 | |
| 用 0.1.0.dev0 的源码走新入口，完整交付并核对 | 通过，摘要与原批准的一致 | |
| 版本规则 `ci/test_candidate_versions.py` | 5/5 | |
| 工作流 `ci/test_candidate_workflow.py` | **3 项都没跑成**，本机没有 Ruby 和 jq，不算通过 | |
| `local_delivery.py`，改用不依赖 `/proc` 的做法 | 12/13 | 改正后 13/13 |
| `unittest discover` | 257/257 | |
| `ci/check.py full` | 通过 | |

`local_delivery.py` 改写期间另有几次失败，机器负载 4 至 10：

- 第一次启动错过 20 毫秒时限，监督进程停住的位置随之后移。原写法会超时，也可能停错位置却算通过。现在核对位置，不对就报“没有触发”，计为未通过。
- 一次没有停到要停的位置，原因未知，单独连跑 8 次没有再现。现在会写出当时已发生的步骤。
- 12/13 的那次是改写时新加的断言过严：程序在读之前就被结束。现在两种结果都要有凭据。

### 已知失败，照实计

| 用例 | 数量 | 原因 |
|---|---|---|
| `local_lease.py` 的 `KnownGap` | 4 | O6、R2、L9 两种。停在新核对处动作为 0，但原用例等的 `refused` 不出现而超时 |
| `test_after_the_last_check_the_record_tells_the_truth` | 1 | 与上一组要求相反，不可能同时通过 |
| `local_action_gate.py` 的 N1 | 4 | 停在最后一次核对之后，仍动作一次 |
| `local_recheck.py` 的 Q7 | 1 | 停在核对之后、读取之前，仍读取一次 |
| `local_research.py` | 2 | 没有本机模型，不能算通过 |

`local_pairing.py` 有 1 项跳过，也不算通过。

## 与 095b881 的升级和退回

在 fe5e5b1 上首跑都通过。

| 检查 | 用例 |
|---|---|
| 同一窗口升级、退回，来回两次 | `test/local_candidate.py` |
| 095b881 建立的专用服务和两轮窗口，候选版能查看、收发、停用和关闭 | `test/local_older_m2.py --isolated` |

## 没有测

- 本提交的托管 CI。推送后才会运行，首次结果由验收记录另报。
- 真机、真实网络、Mac、休眠、整机重启。
- 真实 Cloudflare 账户，包括首装、清理和重新部署。
- 真实模型、真实 Claude Code 额度。`local_claude.py` 只用假接口。
- ChatGPT 连接。真机检查单见 [M2-ACCEPTANCE.md](M2-ACCEPTANCE.md)。

## 复查命令

先按 [LOCAL-ISSUER.md](LOCAL-ISSUER.md) 装好锁定依赖和通信轮包，临时目录要可执行，路径要短。在 `labs/workers-inbox` 执行：

```sh
npm test
python3 -I -B -m unittest discover -s test
for f in test/local_*.py; do
  case $f in
    *issued.py|*install.py|*older.py|*older_m2.py) python3 -I -B "$f" --isolated ;;
    *) python3 -I -B "$f" -v ;;
  esac
done
python3 -I -B test/local_issued.py --isolated --faults
python3 -I -B test/local_install.py --isolated --faults
DESK_PLAYWRIGHT=/path/to/playwright/index.mjs node --test test/local_desk.mjs
```

`local_stop.py`、`local_candidate.py` 和 `local_once.py` 也要用 `DESK_PLAYWRIGHT` 指定浏览器。仓库根目录另跑 `python3 ci/check.py full`。

## 退回

候选版没有部署，不采用时不合并这个分支即可。隔离环境里已用候选版的，先停止新委托，等在途项结清，停设备，再换回 095b881，继续用当前的执行库，不要恢复旧备份。原缺陷会随旧程序重新出现。首装的服务和记录不要用旧程序清理。
