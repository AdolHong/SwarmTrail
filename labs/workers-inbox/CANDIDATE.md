# M2 候选版

> **草稿。** ADO-24 和 ADO-79 各有一处修订尚未并入。来源提交、成绩和扫描结果都要在并入后的最后提交上重做，下列成绩只是发现问题用的一轮。

**这是等待独立验收的候选版，不是发布。** 没有部署，没有合入主线，没有真机结果。**线上首装未开放。ADO-25 的原标准仍未通过。**

## 来源

三个来源都用保留历史的合并并入，原提交没有改写。

| 分支 | 提交 | 内容 | 状态 |
|---|---|---|---|
| `dev/reverse-cancel` | 82dc89b | ADO-24、ADO-50、ADO-52：原号绑定首次保存的全部内容，反向留言期限和取消，拒绝码说明 | 有一处提示文字待修订 |
| `dev/first-install` | 9450011 | ADO-79、ADO-83：按编号首装、清理证据、两轮窗口 | 清理时对象被替换仍会误删，待修订 |
| ADO-25 显示与核权 | 4661945 | ADO-25：动作入口核对、后续核对、停止情况 | 已并入，原分支未改 |

## 各项状态

| 项目 | 候选里有什么 | 没有满足的 |
|---|---|---|
| ADO-24、ADO-50、ADO-52 | 离线留言、原号查询和重发、期限和逐笔取消 | 真机 O1 至 O12 未测 |
| ADO-25 | 动作入口和后续步骤核对许可，撤权后说明能证明什么 | **原标准未通过**，见下 |
| ADO-51 | 分支进度和部分结果 | 真机 R 组未测 |
| ADO-79、ADO-83 | 按编号首装、两轮窗口、三端加入，都只对本机替身走完 | 线上首装未开放，真机 P、T 组未测 |
| ADO-85 | 跨 Bot 只读复核，到期后不再交付正文 | 见下，真实额度未测 |
| ADO-86 | 状态目录保存和恢复 | 整机重启和 24 小时运行已延期 |

**ADO-25**　设备停在最后一次核对之后、动作之前，这时撤权或到期，恢复后仍会动作一次。“先停放行、设备停手后确认”的方案尚未获批，**没有实现**。任何显示都不表示设备已全部停止，依据见 [ACTION-GATE.md](ACTION-GATE.md#委托结束后显示什么)。

**跨 Bot 复核**，依据见 [LEASE-DECISIONS.md](LEASE-DECISIONS.md#唯一例外跨-bot-只读复核)：

- 委托到期后仍交付正文的缺陷已修好。到期没有例外，出现就记失败。
- 撤权恰好在正文交出之后，程序仍可能读到正文，单独计数。
- 到期定时在 Mac 上**没有实测**，只查了官方资料和源码。启动前会实际试一次，不可用就拒绝启动。

## 本机成绩

Linux，回环网关，虚构资料。没有真实账户、设备或模型。这一轮从 d59f799 开始，途中只改过测试和一处提示用词，所以**不是同一提交上的最终成绩**。最后几个套件运行时，机器还有别的任务。

| 套件 | 首跑 | 说明 |
|---|---|---|
| 仓库 `ci/check.py full` | 通过 | |
| `npm test` | 213/213 | |
| `unittest discover` | 249/249 | |
| 工作台浏览器 `local_desk.mjs` | 5/5 | |
| `local_intent.py` | 18/18 | |
| `local_target.py`、`local_timeout.py`、`local_sender.py` | 5/5、4/4、5/5 | |
| `local_delegate.py`、`local_claude.py` | 20/20、7/7 | |
| `local_consent.py` | 17/18 | 机器忙时切换命令超过测试给的 1 秒。时限放宽后复跑 18/18，断言没有改 |
| `local_delivery.py` | 0/13，全部报错 | 用例误把新加的定时探测当成复核程序。改正后 12/13，再改正一处判定后 13/13。之后机器负载约 19 时又跑一次，11/13，两例没等到停住点，单独复跑 2/2 |
| `local_order.py`、`local_stop.py`、`local_candidate.py` | 19/19、9/9、2/2 | |
| `local_lease.py` | 27/32 | 5 例已知失败 |
| `local_action_gate.py`，含随同运行的 19 例原租约用例 | 39/44 | 5 例已知失败 |
| `local_recheck.py` | 28/29 | 1 例已知失败 |
| `local_ownership.py` | 47/47 | |
| `local_three.py` | 17/18 | 撤销提示少了“停止”一词，是候选自己的改动造成的。改回后这一例复跑通过 |
| `local_offline.py`、`local_partial.py`、`local_preserve.py` | 8/8、8/8、5/5 | |
| `local_upgrade.py`、`local_handoff.py`、`local_conversations.py` | 2/2、2/2、1/1 | |
| `local_pairing.py` | 2 过，1 跳过 | |
| `local_research.py` | 0/2 | 没有本机模型 |
| `local_issued.py`、`local_install.py` 演练，各含普通、`--steps`、`--faults` | 6 次都通过 | |
| `local_older.py`、`local_older_m2.py` | 通过 | |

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

| 检查 | 用例 |
|---|---|
| 同一窗口升级、退回，来回两次 | `test/local_candidate.py` |
| 095b881 建立的专用服务和两轮窗口，候选版能查看、收发、停用和关闭 | `test/local_older_m2.py --isolated` |

## 没有测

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

`local_stop.py`、`local_candidate.py` 和 `local_intent.py` 也要用 `DESK_PLAYWRIGHT` 指定浏览器。仓库根目录另跑 `python3 ci/check.py full`。

## 退回

候选版没有部署，不采用时不合并这个分支即可。隔离环境里已用候选版的，先停止新委托，等在途项结清，停设备，再换回 095b881，继续用当前的执行库，不要恢复旧备份。原缺陷会随旧程序重新出现。首装的服务和记录不要用旧程序清理。
