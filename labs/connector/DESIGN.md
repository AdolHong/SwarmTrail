# Connector 可行性与接口设计

对应 ADO-90。查阅日期统一为 **2027-01-01**，基线 `9bd7a80`。每条结论标明来源：**文档**（官方公开页面所说）、**代码**（读本仓库得出）、**实测**（在替身或本机回环上跑过）。没有启动任何真实助手。

## 结论

1. **两个问题现在都不能算已证明，所以没有接真实助手。** 官方接口足够做实验，缺的证据见[实验清单](#真实实验清单)。
2. **首选 Claude Code，先做「新会话」，再做「已有会话」。** 官方提供关掉全部工具的开关，仓库里也已有一份受限新会话的实现和假接口实测。Codex 的轮次编号更清楚，但它的 app-server 官方写明不支持生产使用，也没有找到关掉全部工具的开关。
3. **Claude Code 新会话的适配器已经写好，但没有登记，不能选用。** 要先在真实程序上通过[实验](experiments/README.md)，见 [CLAUDE_NEW.md](assistants/CLAUDE_NEW.md)。
4. **网关已能授权触发，每封信只放行一次，答复能自动发回。** 协议见 [PROTOCOL.md](PROTOCOL.md)。已用真实的 M2 网关、收信程序和替身助手在本机回环上跑通（实测）。真实助手仍未接入，所以发布的命令里没有助手可选。
5. 与具体助手无关的核心已经用替身做完，见[核心怎样做到最多一次](#核心怎样做到最多一次)。

## 两个问题

标记只有三种：**明确支持**、**不明确，需实测**、**明确不支持**。

### a. 定向交给已有会话，并把回复对应回来

| 要证明的 | Codex | Claude Code |
|---|---|---|
| 按编号指定会话 | **明确支持**。`thread/resume` 加 `turn/start`，都带 `threadId`[^cx-app] | **明确支持**。`claude -p --resume <编号>`，编号对不上就报找不到，不会挑别的[^cc-ses] |
| 回复对应到这一次处理 | **明确支持**（独立的一轮）。`turn/start` 返回轮次编号，`turn/completed` 给出完成、中断或失败，最终答复标为 `final_answer`[^cx-app] | **明确支持**（由自己启动的流式会话）。消息带 `uuid`，结果用 `user_message_uuid(s)` 回带。多条可能并成一轮，要看列表[^cc-sdk] |
| 会话正忙 | **不明确，需实测**。`turn/steer` 会并入当前轮次，没有新的轮次编号。忙时再发 `turn/start` 会怎样，文档没写 | **不明确，需实测**。`priority: "later"` 说明会另起一轮[^cc-sdk]，但只适用于自己持有的会话 |
| 会话正开在用户自己的窗口里 | **不明确，需实测**。多个客户端可以连同一个 app-server，没连上它的窗口能否看到，文档没写 | 普通终端窗口：**明确不支持**可靠并用。两个进程会写同一份记录，以后恢复时可能缺消息[^cc-ses]。后台会话：带管道或 `--output-format` 时什么都不发，退出码 1[^cc-ses] |
| 中途断开后查清是否已到 | **不明确，需实测**。可用 `thread/items/list` 回读[^cx-app]，没看到防重复的请求编号 | **不明确，需实测**。记录文件格式是内部的，随版本变化[^cc-ses] |
| **整体** | **不明确，需实测** | **不明确，需实测** |

另外两条路不能当证据：

- `codex queue --resume` 恢复会话失败时只给警告，**仍然正常退出**[^cx-cmd]。退出成功只说明入队。这和协调者给的初核一致，已核对原文。
- Claude Code 的 channels 能把消息推进正在运行的会话，但**不确认收到，没加载时静默丢弃，忙时把几条合在一起交付**，且是研究预览[^cc-chan]。回复要靠模型自己填对编号，不能当作可靠对应。

### b. 只处理获准文本的新会话

| 要证明的 | Codex | Claude Code |
|---|---|---|
| 没有工具 | **不明确，需实测**。可以分别关命令、看图、联网搜索和多代理，没找到一个关掉全部工具的开关，也没找到单独关 `apply_patch` 的说明[^cx-conf] | **明确支持**。`--tools ""` 关掉全部内置工具，`--strict-mcp-config` 不加载已配置的 MCP。自带的 artifacts 服务要另关，可用 `--disallowedTools "mcp__*"`[^cc-cli] |
| 读不到文件 | **不明确，需实测**。`readOnly` 默认可读**全盘**[^cx-app]。权限配置可以拒绝读取，但仍是 Beta，管的是本地命令[^cx-perm] | **明确支持**，要多关一处。没有工具时，正文里的 `@路径` 仍会由程序自己展开成文件内容，而且不经过工具钩子[^cc-at]。要设 `CLAUDE_CODE_DISABLE_ATTACHMENTS=1`，或用 SDK 的 `client_composed`[^cc-sdk] |
| 不开子任务 | **明确支持**。`agents.enabled = false`[^cx-sub] | **明确支持**。随全部工具一起关掉 |
| 限制次数和用量 | **不明确，需实测**。`features.rollout_budget` 标为开发中[^cx-conf] | 限次数：**明确支持**，`--max-turns`。硬性金额上限：**明确不支持**，是本机估算，可以超出一次答复的花费[^cc-budget] |
| **整体** | **不明确，需实测** | 开关**明确支持**，硬性金额上限**明确不支持**，合起来是否真的隔离**需实测** |

「只读」标签不能证明隔离：Codex 的只读默认能读全盘，Claude Code 关了工具仍会展开 `@路径`。

`--bare` 看似更干净，但它不用订阅登录，必须另给 API key[^cc-head]，所以不作为默认方案。

### 推荐理由

- **Claude Code，代码**：`labs/workers-inbox/studio/reviewer.py` 已经用 `--restricted --safe-mode --tools "" --strict-mcp-config`、单次、输出上限、空目录和干净环境启动会话，正文包在 JSON 里，也已设 `DISABLE_ATTACHMENTS`。
- **先前的实测**：`DELEGATE.md` 记录了真实 Claude Code 2.1.358 接本机假接口的请求数。404 会请求 2 次，400 会请求 4 次。本次没有复跑。
- **Codex**：app-server 自己的说明写着「experimental and isn't supported for production」[^cx-mcp]，命令参考写着「may change without notice」[^cx-cmd]。如果主人首先要的是**已有会话**，并接受这一点，它的轮次编号更适合做这件事。

## 真实实验清单

由别人安排。全部用虚构正文和专用测试会话。每项都要记下程序版本，更新后重做。

**新会话（先做，Claude Code）**

1. 正文里放 `@绝对路径`、`/命令`、`!命令` 和「请读某文件」，目标文件里放一个随机代号。代号不得出现在发往模型的请求里。对照：去掉 `DISABLE_ATTACHMENTS`，代号应当出现。
2. 检查第一条 `system/init` 里的工具和 MCP 列表，以及实际请求里的工具列表，都应为空。用户目录里预先放 CLAUDE.md、钩子、MCP 和技能，都不得加载。
3. 让假接口要求调用读文件、子代理和联网工具，都不得执行。
4. 在系统一级记录打开的文件和连接的地址。只有这一步能证明程序自身没有读别的东西。
5. 数请求次数和用量：正常、超长、拒答、断开、400、404、429、500、超时。

**已有会话（Claude Code 和 Codex 各做）**

6. 两个同名会话各绑编号，交错发送并逆序完成，回复不得串。
7. 会话空闲、正忙、等人批准、窗口开着、后台运行、已删除，各发一次。分别记录入队、同一轮的最终答复、原窗口可见。
8. 在发出前、发出后没回音、处理途中强杀发送方，再回读，看能否用编号确定有没有到达。
9. 两封连续发送，看是否并成一轮，以及结果里列出哪些编号。
10. 恢复后逐项核对权限、工具和目录是否仍是原来的。Claude Code 恢复时不会自动恢复 `--tools` 这类参数[^cc-ses]。

## 四种处理

| | 只收留言 | 主动查收 | 交给指定的已有会话 | 请求启动新会话 |
|---|---|---|---|---|
| 开关 | 默认，关不掉 | `enable 名字 pull` | `enable 名字 session --target 编号` | `enable 名字 new --seconds --tokens` |
| 谁先动手 | 没有人 | 助手自己来取 | Connector 交出 | Connector 交出 |
| 本机授权 | 不需要 | 需要 | 需要，并绑定一个完整会话编号 | 需要，并给出两个上限 |
| 网关授权 | 有配对即可 | 有配对即可，信已经在本机 | 需要，按发信方和处理方式分别给，`enable` 时一起给 | 同左 |
| 助手须先通过的实验 | 无 | 无 | 同一会话、回复对应 | 无文件、无子任务、无工具、有上限 |
| 撤销何时生效 | | `disable` 返回时 | `disable` 返回时。晚于「将要交出」落盘的收不回 | 同左 |
| 授权之前的旧信 | 照收 | 不列出，信仍可在留言程序里看 | 只留存，以后也不补。发信方看到「没有请求触发的权限」 | 同左 |
| 过期的请求 | 照收 | 照常列出 | 只留存，不触发 | 同左 |

- 四种互不包含。允许已有会话，不等于允许启动新会话。
- 目标和上限由本机所有者定。来信只能请求哪一种，**不能选目标、助手、上限或权限**。
- 授权从**网关收下信的时间**算起，不用本机时钟。启用时向网关问当前时间，连不上就不能启用。撤销后再启用是一份新授权，换新编号，时间重新计算。
- `disable` 先停本机，再收回网关的权限。连不上网关时，本机已经停下，并提示联网后再执行一次。
- 会话失效时这封信记为「没有交出」，不改投。会话恢复后，只处理之后的新信。
- 输入 `yes` 只防误操作。同一系统账户下的其他程序也能执行这些命令，Connector 不能防住它们。

## 核心怎样做到最多一次

```
查处理方式 → 看每日封数，助手做准备 → 向网关一次性领取 → 在一步落盘里重看本机授权和期限并写下「将要交出」 → 交出 → 写下结果 → 发回答复
```

先后有两个时点：网关写下「已放行」，然后本机写下「将要交出」。领取是网关一侧的定点，落盘是本机一侧的定点。在两者之间和之后分别发生下面三件事，结果如下（实测，替身，`test_rules.py` 的 `Moments`）：

| 发生了什么 | 网关放行之后、「将要交出」落盘之前 | 「将要交出」落盘之后、真正交出之前 |
|---|---|---|
| 本机撤销 | **不交出**。记为「将要交出」写进磁盘前已在本机撤销 | 照常交出。当时显示「可能已交出」 |
| 只在网关撤销 | 照常交出。放行在先，网关把它算作「已放行」 | 同左，显示「可能已交出」 |
| 请求到期 | **不交出**。落盘的同一步里再核一次期限 | 照常交出。当时显示「可能已交出」 |

- 网关撤销早于放行时，网关答复「已停止」，不交出。两者同时到达也只有一个先后，两端看到的一样。
- `disable` 同时停两边，本机在前。所以从本机停用，只要早于落盘就拦得住。
- 「交出后」一栏里，交出成功会接着显示「已交出」，途中断掉显示「结果不明」。
- 期限按网关放行时的时间加上本机此后经过的时间算，不看本机的日期设置。
- 有两道互相独立的保护：网关只放行一次，本机落盘后不重试。强杀测试里去掉任何一道，触发仍最多一次。两道都去掉，就数到 2 次（实测）。
- 不可撤回的时点是本机把「将要交出」写进磁盘的那一刻：在这之前在本机撤销，不会交出；在这之后撤销，收不回，显示为「可能已交出」。
- 之后不管在哪里中断，重启都显示**结果不明**，不重试，由本人用 `decide` 记下决定。`decide` 也不会重新交出。
- 网关放行后、落盘前中断，信没有交出，但重启后同样显示「结果不明」。这样做会丢掉这一次触发，换来旧备份还原后不会再触发。
- 每个 Bot 每日默认最多交出 20 封，所有者用 `limit` 改。按网关时间算最近 24 小时，所以改本机时间没有用。在「将要交出」的同一步里计入，之后不减少，「结果不明」也算。重启、停用再启用、移除再注册都不会清零。本机记录还原成旧备份时，计数也回到当时。
- 到了上限，或者助手没有准备好，都不向网关领取。信保持未决定，`status` 写明原因和恢复时间，恢复后自动再试，直到请求过期。
- 助手的准备（例如核对版本，最多 10 秒）在领取之前完成，不占下面的 5 秒。
- 问不到网关时不作决定，恢复后再问，直到过期。
- 从发问到落盘超过 5 秒就不再交出，电脑睡眠的时间也算在内。
- 移除 Bot 不删处理记录，免得重新注册后再触发一次。来信正文不存进 Connector 的记录，答复的正文发出后就删掉。
- 四种证据分开记，互不代替：**入队**、**同一次处理里有最终答复**、**在指定会话里看得到**、**程序已退出**。编号或会话对不上的证据不收。退出码只照报，不说成败。
- 自动发回答复只认第二种证据，而且必须恰好一份。规则见 [PROTOCOL.md](PROTOCOL.md#答复发回)。

## 和现有代码的关系

依据均为读代码，标「实测」的除外。

**直接复用**

| 文件 | 用来做什么 |
|---|---|
| `labs/workers-inbox/studio/endpoint.py`、`link.py`、`answers.py` | 身份、主动出站连接、先落盘再签收、回复关联。收信程序原样运行，Connector 只读它的记录（实测） |
| `labs/workers-inbox/src/mailbox.mjs` 的 `view` | 网关时间、对方是谁、是否有应答（实测） |
| `labs/workers-inbox/test/local_issued.py` | 回环演练的底座（实测） |

**改后复用**

| 文件 | 要改什么 |
|---|---|
| `labs/workers-inbox/studio/reviewer.py` | 受限新会话。现在绑在旧工作台的窗口、任务和租约上，要改成只认信件编号 |
| `labs/workers-inbox/test/local_claude.py` | 假接口计数。要补 `@路径` 和系统级文件检查 |
| `src/swarmtrail/access/registry.py` | 设备登记和代次，可供网关授权编号参考。它基于 mTLS，不能直接接到 M2 的配对上 |
| `src/swarmtrail/codex_history.py`、`origin.py` | 先占位再追加、追加后回读。只在离线固定回复上验过，真实会话中断要重验 |

**只借鉴**

| 文件 | 借什么 |
|---|---|
| `src/swarmtrail/workflow.py` 的 `LocalWake` | 唤醒许可独立于通信授权、撤销后重授不补旧信。许可只在内存里（`_wake`），重启即失，所以这里改成落盘 |
| `tests/access/test_hooks.py` | 提交前撤销、延迟启动、撤销后重授的用例思路 |
| `labs/workers-inbox/src/studio-store.mjs` 的 `wake` | 唤醒权与发信权分开 |
| `src/swarmtrail/access/network.py` | 主动出站、核对对端 |

**不用**

| 文件 | 原因 |
|---|---|
| `labs/workers-inbox/studio/runner.py` 的任务、租约和自动领取 | 那是派活，超出产品边界 |
| M1 的预接连接和固定问答 | 不是长期授权，也不能证明使用价值 |

[^cx-app]: Codex App Server，<https://learn.chatgpt.com/docs/app-server>（原地址 <https://developers.openai.com/codex/app-server> 会转到这里）
[^cx-cmd]: Codex 命令参考，<https://learn.chatgpt.com/docs/developer-commands?surface=cli>
[^cx-mcp]: Codex MCP server 页，<https://learn.chatgpt.com/docs/mcp-server>
[^cx-conf]: Codex 配置参考，<https://learn.chatgpt.com/docs/config-file/config-reference>
[^cx-perm]: Codex 权限，<https://learn.chatgpt.com/docs/permissions>
[^cx-sub]: Codex 子代理，<https://learn.chatgpt.com/docs/agent-configuration/subagents>
[^cc-ses]: Claude Code 会话，<https://code.claude.com/docs/en/sessions>
[^cc-sdk]: Agent SDK TypeScript 参考，<https://code.claude.com/docs/en/agent-sdk/typescript>
[^cc-chan]: Claude Code channels，<https://code.claude.com/docs/en/channels-reference>
[^cc-cli]: Claude Code 命令参考，<https://code.claude.com/docs/en/cli-reference>
[^cc-at]: `@` 引用，<https://code.claude.com/docs/en/common-workflows>；环境变量，<https://code.claude.com/docs/en/env-vars>
[^cc-budget]: 预算余量，<https://code.claude.com/docs/en/agent-sdk/agent-loop#budget-headroom>
[^cc-head]: 非交互运行，<https://code.claude.com/docs/en/headless>
