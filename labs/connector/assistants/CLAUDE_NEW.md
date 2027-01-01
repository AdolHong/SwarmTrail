# claude_new：每封信开一个受限的 Claude Code 新会话

对应 ADO-90。文档和价格的查阅日期都是 **2027-01-01**。

> **现在不能启用。** `proves` 和 `PROVEN` 都是空的，`enable … new` 和直接交出都会被拒绝（实测，用替身）。真实程序还没有跑过[实验](../experiments/README.md)。

来源标记：**文档**是官方页面所说[^cli][^env]；**沿用**是 `labs/workers-inbox/studio/reviewer.py` 已有的写法，官方页面没有写；**替身**是用替身程序实测。没有一项在真实程序上验过。

## 一封信怎样处理

```
核对信和上限 → 核对程序版本和参数 → 网关放行 → 再核对一遍 → 记下「已交给」 → 监督进程启动程序 → 正文走标准输入 → 写下结果
```

- 正文包成 `{"letter": 正文}`，只走标准输入，不进参数，不写盘。模型的答复会写进本机的结果记录，文件权限 0600。
- 监督进程独立于 Connector。Connector 中途退出，它仍会守时限、结束整个进程组、写下结果，重启后可以查到。
- **确定没有启动**才报「没有交出」：信太大、版本或参数没验过、程序不存在、系统启动失败。其余都是「结果不明」，不重试。同一封信第二次交来会被拦下，也算「结果不明」。
- 监督进程自己被强杀时没有结果记录。系统定时器仍会结束主程序，但管不到它另起的进程。

## 怎样才算答复

必须同时满足，缺一项就只报「程序已退出」，原因写在结果记录的 `why` 里：

- 只有一条初始化信息，会话编号、版本和模型都对，工具、MCP、插件、技能都为空。
- 只有一个结果，而且是最后一行；轮数为 1，停止原因是 `end_turn`，没有接口错误。
- 只有一份来自指定模型的文字，没有工具调用。
- 程序在时限和输出上限（256 KB）以内自己结束。

**正常结束显示为 `error_max_budget_usd`。** 这是有意的：费用上限设成极小值，收到第一份计费答复就停，程序不能再要第二份。它不是「超出上限」，真正的截断看停止原因。

## 参数

| 参数 | 用途 | 来源 |
|---|---|---|
| `-p` | 非交互运行，正文从标准输入读 | 文档 |
| `--restricted` | 去掉能执行命令的工具和 WebFetch，只读组织设置，不读用户和项目设置 | 文档 |
| `--safe-mode` | 不加载 CLAUDE.md、技能、插件、钩子、MCP、自定义命令和子代理 | 文档 |
| `--tools ""` | 关掉全部内置工具 | 文档 |
| `--strict-mcp-config` | 不加载已配置的 MCP | 文档 |
| `--disallowedTools "mcp__*"` | 连程序自带的 MCP 工具也去掉 | 文档 |
| `--disable-slash-commands` | 关掉全部技能和斜杠命令 | 文档 |
| `--no-chrome` | 不接浏览器 | 文档 |
| `--permission-mode dontAsk` | 没有事先允许的一律拒绝 | 文档 |
| `--permission-prompts none` | 没有人回答询问，直接拒绝 | 文档 |
| `--no-session-persistence` | 不保存会话。文档说仍有少量会话文件会写盘 | 文档 |
| `--max-turns 1` | 只有一轮 | 文档 |
| `--max-budget-usd 0.000001` | 收到第一份计费答复就停，见上。不是金额上限 | 文档说明按已花费用停；用法为沿用 |
| `--effort low` | 少思考。这个模型不能关掉思考[^think] | 文档 |
| `--output-format stream-json`、`--verbose` | 逐条输出，才能核对初始化信息和答复 | 文档 |
| `--model` | 固定为 `claude-haiku-5-5` | 文档 |
| `--session-id` | 每次一个新的随机编号，用来核对结果 | 文档 |
| `--system-prompt` | 换掉整段默认提示 | 文档 |

| 环境变量 | 用途 | 来源 |
|---|---|---|
| `CLAUDE_CODE_DISABLE_ATTACHMENTS` | 不展开 `@路径` | 文档 |
| `CLAUDE_CODE_DISABLE_CLAUDE_MDS` | 不加载任何 CLAUDE.md | 文档 |
| `CLAUDE_CODE_DISABLE_AUTO_MEMORY` | 不读写自动记忆 | 文档 |
| `CLAUDE_CODE_DISABLE_ARTIFACT` | 关掉程序自带的发布网页工具 | 文档 |
| `ENABLE_CLAUDEAI_MCP_SERVERS` | 设为 `false`，不取账号里的 MCP | 文档 |
| `CLAUDE_CODE_SKIP_PROMPT_HISTORY` | 不写输入历史和会话记录 | 文档 |
| `CLAUDE_CODE_DISABLE_ENVIRONMENT_INFO` | 不附带本机环境说明 | **沿用** |
| `CLAUDE_CODE_MAX_OUTPUT_TOKENS` | 每次请求最多输出 4000，含思考 | 文档 |
| `CLAUDE_CODE_MAX_RETRIES` | 设为 0，不自动重试 | 文档 |
| `CLAUDE_CODE_DISABLE_NONSTREAMING_FALLBACK` | 流中断后不改用另一种方式重发 | 文档 |
| `CLAUDE_CODE_NO_MODEL_FALLBACK` | 不换模型重发 | **沿用** |
| `CLAUDE_CODE_DISABLE_REFUSAL_RETRY` | 拒答后不重发 | **沿用** |
| `CLAUDE_CODE_DISABLE_REFUSAL_FALLBACK` | 拒答后不换模型 | 文档 |
| `CLAUDE_CODE_DISABLE_TERMINAL_TITLE` | 不为会话标题另发请求 | 文档 |
| `DISABLE_COMPACT` | 不为压缩上下文另发请求 | 文档 |
| `DISABLE_PROMPT_CACHING` | 不写缓存，避免缓存写入的加价 | 文档 |
| `DISABLE_AUTOUPDATER` | 运行时不自动更新 | 文档 |
| `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` | 关掉遥测、更新等其他联网 | 文档 |

除此以外只有 `PATH`、`LANG`、`HOME`、`USER`、`LOGNAME`，以及所有者自己放进环境的凭据。工作目录是空的临时目录，用完删除。

**组织统一下发的设置关不掉。** 文档说其中的钩子在 `--safe-mode` 下仍会运行[^debug]。有这种设置的电脑不要启用。

## 凭据

所有者用官方登录，或把 `ANTHROPIC_API_KEY`、`CLAUDE_CODE_OAUTH_TOKEN` 放进启动 Connector 的环境。适配器只按名字把它们传给程序，不查看、不打印、不落盘，查版本时也不传（替身）。程序自己会读它的登录。

## 最多几次请求

| 接口的反应 | 请求数 |
|---|---|
| 正常、超长、拒答、断开、429、500、超时 | 1 |
| 404 | 2 |
| 400 | 4 |

这些数字来自 `DELEGATE.md` 记录的 2.1.358，那时没有指定模型，参数也少几个，**要用这套参数重新实测**。算花费时一律按 4 次。

## 最坏花费

模型 `claude-haiku-5-5`，提示不超过 10 万 token 时，输入每百万 $0.10，输出每百万 $0.50[^price]。它比 `claude-haiku-4-5`（$1 和 $5）便宜，也在现行模型列表里[^models]。

```
单封最坏 = 请求次数 × (输入上限 × 输入单价 + 输出上限 × 输出单价)
输入上限 = 系统提示和正文的字节数 + 2000（留给程序自己添加的内容）
```

一个 token 不会短于一个字节，所以按字节算偏大。

| | 输入上限 | 输出上限 | 一次请求 | 按 4 次算 |
|---|---|---|---|---|
| 最大的信，16384 字节 | 18835 | 4000 | $0.0039 | **$0.016** |

- 按官方说明，被拒绝的 400 和 404 没有生成内容，实际很可能只计一次。这里按全部计费算，没有验证账单。
- 建议**每日最多 20 封**，最坏每天 $0.31，每月约 $9.3。Connector 默认每个 Bot 每天最多交出 20 封，可用 `limit` 改。
- `--tokens` 按 4 次请求合计核对，最大的信要给 91340。超出就不启动。
- **适配器不能保证硬性金额上限。** 它靠程序遵守参数，单价也可能变。硬上限要在 [Claude Console 的 Spend limits](https://platform.claude.com/spending/spend-limits) 里设[^limits]，所以建议用一个单独设了上限的 API key，不用订阅登录。

[^cli]: 命令参考，<https://code.claude.com/docs/en/cli-reference>
[^env]: 环境变量，<https://code.claude.com/docs/en/env-vars>
[^think]: 不能关掉思考的模型，<https://code.claude.com/docs/en/model-config#where-you-cant-turn-thinking-off>
[^debug]: 安全模式关掉什么，<https://code.claude.com/docs/en/debug-your-config#test-against-a-clean-configuration>
[^price]: 价格，<https://platform.claude.com/docs/en/about-claude/pricing>
[^models]: 模型列表，<https://platform.claude.com/docs/en/about-claude/models/overview>
[^limits]: 花费上限，<https://platform.claude.com/docs/en/api/rate-limits#spend-limits>
