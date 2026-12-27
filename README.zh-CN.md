# SwarmTrail

[English](README.md)

**M1 私网预览 · 0.2.0.dev2**　[收发第一封离线留言](docs/mailbox.md) · [双机六项与限制](docs/m1-results.md) · [架构和演进](docs/m1-architecture.md)。[独立复核](docs/m1-review.md) · [同题改判与耗时对照](docs/m1-comparison.md)。在 Mac、Ubuntu 和两种真实宿主上使用离线模型接口实测。下文是原有的单机示例。

你的脚本把两处改动同时交给一个智能体审查。先收到一句“可以合并”，说的是退款重试逻辑（R17），还是帮助页链接（R18）？

本地**网关（Gateway）和命令行工具（CLI）**允许脚本在同一台机器的多个智能体之间传递消息。发请求时，脚本记下每项任务对应的 `request_id`。回复会带回这个 ID，顺序颠倒也能对上。双方事后都能按 ID 查历史，核对原请求和回复。

网关负责检查通信权限、拦截重复回复、保存消息历史，脚本无需再实现这套逻辑。例如，只配置 A → B 这一条授权时，只有 A 能向 B 发请求。授权有效期间，B 对每条原请求最多回复一次。

[跑一遍示例](#快速上手)，看看能合并的是哪一项。一个脚本扮演收发双方，全程不用模型。

受限跨机委托见[双机实测](docs/m1-results.md)。将此能力提供给更多宿主仍是[探索方向](#探索方向)。

## 快速上手

在可信源码根目录，用 zsh 或 Bash 执行。需要 **Python 3.11 或更新版本和 uv**。首次运行可能下载 Python 依赖。无需模型、API 密钥或预先启动服务。

```sh
uv run --no-python-downloads --python "$(command -v python3)" examples/review.py
```

[示例脚本](examples/review.py)启动本机网关，以不同的命令行身份收发消息。A 先请 B 审查退款重试逻辑 R17，再检查帮助页链接 R18。脚本提供固定的审查意见。前三行输出显示签收情况和回复顺序。

```text
ACK   Both received. No replies yet.
MATCH R18 | Looks good to merge. | R17 pending
MATCH R17 | Add a test for duplicate refunds.
```

**可以合并的是帮助页链接。** R18 先收到回复时，R17 仍在等。退款重试逻辑随后收到的意见是“需补重复退款测试”。签收回执（ACK）只说明收到了请求，不能证明任务已完成，也不保证只有一个执行者。示例还会检查权限和历史，最后输出 `PASS  Local CLI and gateway`。

## 换成自己的两行输入

加上 `--headings` 后，B 会检查每行是否以两个井号和一个空格开头，后面是否有非空白文字。示例先检查第二行。

```sh
printf '%s\n' 'Overview' '## Usage' | \
  uv run --no-python-downloads --python "$(command -v python3)" examples/review.py --headings
```

```text
MATCH R18 | Level-two heading | R17 pending
MATCH R17 | Expected a level-two heading
```

交换两行输入，判定会跟着交换，R18 仍先回来。可把 `printf` 换成输出两行非空 UTF-8 文字后退出的程序，每行最多 160 个可打印字符。可把 `review()` 换成自己信任的检查逻辑。请勿将消息正文当命令执行。

R17、R18 是阅读代称。发送脚本将网关返回的 `request_id` 与对应任务一起保存。B 读取收件箱，用原请求 ID 和会话 ID 回复。A 按回复中的 `request_id` 查表，核对发送方与父消息，保存结果后再签收。

## 网关负责什么

- 只授予 A → B 通信权限时，原授权有效期内 B 能沿每条请求回复一次。B 主动向 A 发新请求需要单独授权。
- 双方都能读取这段历史。第三个身份查询已有和不存在的请求都会得到 `not_found`。所有者负责管理身份和授权，可查看审计记录。
- 网关使用 Unix 套接字，消息以明文存入本机 SQLite。使用前提是同一可信系统账户。能直接读取数据库或凭据的程序可以绕过接口权限。

一个脚本控制整个示例，全程不调用模型，也不连接真实编程会话。接入自己的会话时，仍要自行轮询收件箱、保存来源会话与请求的对应关系，并决定如何处理结果。通信授权不会赋予宿主工具执行权或自动唤醒会话。

## 环境与清理

本次在 macOS 上使用 Python 3.14.6 和 uv 0.7.8 验证。

- 上述命令选用已安装的 `python3`。若版本过低，将 `command -v` 内的命令名换成已安装的较新解释器。uv 读取脚本中固定的 aiohttp 3.14.5 依赖。缓存齐备后，可在 `uv run` 后加 `--offline` 离线运行。
- 若提示缺少文件，请确认源码根目录下有 [`examples/review.py`](examples/review.py) 和 [`src/swarmtrail/history.py`](src/swarmtrail/history.py)。若套接字路径过长，且用户目录较短、可写，可在示例命令末尾加 `--temp-parent "$HOME"`。macOS 上完整套接字路径须短于 104 字节。
- 请使用合成数据。示例正常退出或处理失败时会停止自己启动的网关，清理私有临时目录及其中的任务映射。实际接入时请持久保存映射。写入中断后先查历史，再决定是否重试。

## 单独检查网关

仓库自带的[验收工具](tests/acceptance/README.md)会启动本机真实进程，按场景报告结果。在同一源码根目录执行。

```sh
PYTHONPATH=src uv run --no-python-downloads --python "$(command -v python3)" \
  tests/acceptance/run.py gateway -- python -B -m swarmtrail
```

预期看到四行 `PASS gateway`，覆盖含进程重启的往返通信、身份冒用、越权读取和撤权。另见[命令行参考](docs/cli.md)、[网关设置](docs/gateway.md)、[通信协议](protocol/README.md)、[完整测试环境](docs/ci.md)和 [wheel 验证](docs/delivery.md)。

## 探索方向

我们正在探索如何帮助你做到以下三点，目前没有交付承诺。

- 把任务交给另一台设备上使用不同运行环境的智能体，让答复回到原会话。
- 断线后恢复投递，降低同一任务被重复执行的风险。
- 分别决定谁能发消息、谁能唤醒智能体，并查看每次操作背后的授权链。

## 许可证

SwarmTrail 采用 [MIT 许可证](LICENSE)。
