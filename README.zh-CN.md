# SwarmTrail

[English](README.md) · M1 私网预览版 · `0.2.0.dev2`

写代码时，如果手头的决策记录过期了，SwarmTrail 能让你的编程助手请另一台机器上的智能体就地查证，把答案和出处带回原会话。

> **你在 Ubuntu 上问 Codex**　“我手里这版写着选琥珀。复测后定了哪个方案？为什么？”<br>
> **Mac 上的 Pi 查证**　它调用本机工具，读取获准查看的那一份复测记录。<br>
> **原来的 Codex 会话收到答复**　“定了蔚蓝。复测用时更短。见复测记录 K-8。”

这段虚构对话取材于[双机实测](docs/m1-review.md)。实测运行了 Codex 和 Pi，脚本负责提问和批准，模型响应由本地程序预设。[复现整套问答](#答案怎样回到原会话)需要额外集成。下面的单机演示和[双机留言](#双机收发留言)都用不到 Codex 和 Pi。

## 快速上手

在**一台 Mac 或 Linux 电脑**上打开 Bash 或 zsh。需要 Git、Python 3.11 及以上版本（命令名为 `python3`）和 uv。已有 `m1/verified` 分支源码的话，在仓库根目录直接执行最后一条命令。

```sh
git clone --single-branch \
  --branch m1/verified \
  https://github.com/AdolHong/SwarmTrail.git
cd SwarmTrail
uv run --no-python-downloads \
  --python "$(command -v python3)" \
  examples/review.py
```

首次运行时，uv 可能会下载 `aiohttp==3.14.5` 及其依赖。[示例脚本](examples/review.py)在本机启动临时网关，通过 Unix 套接字收发消息。脚本扮演提问和审查双方，审查意见预先写好，退出时会清理临时数据。无需模型、账号凭据或第二台机器。

前三行会显示签收和答复顺序，最后一行应为 `PASS  Local CLI and gateway`。

```text
ACK   Both received. No replies yet.
MATCH R18 | Looks good to merge. | R17 pending
MATCH R17 | Add a test for duplicate refunds.
```

**ACK 只说明收到了请求。** 先获通过的是后提交的帮助页链接（R18），退款改动（R17）还得补测试。发送方按 `request_id` 匹配答复，先回哪条都能对上。

**没看到 PASS？** 先用 `python3 --version` 检查版本，再看依赖能否下载、当前目录是否为仓库根目录。若提示 `socket path too long`，且主目录路径较短、可写，在示例命令末尾加上 `--temp-parent "$HOME"`。

## 双机收发留言

下面从 Ubuntu 发一条留言到 Mac，验证私网收发。发送时对方可以离线。**留言不会唤醒智能体**，事后补授唤醒权限也不会让它执行。

**两台机器都要安装。** 使用同一分支，确认 Python 版本至少为 3.11 且支持 TLS 1.3。在各自的源码根目录创建虚拟环境，安装命令行工具。另开终端时记得重新激活环境。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
```

**管理员在 Mac 上配置网关。** 按[首次接入](docs/mailbox.md#首次接入)登记两个测试身份，授予 A 向 B 发信的权限，登记设备证书，用 `--mailbox` 参数启动一个私网网关。只放行这两台机器的来源地址，私钥各自保管。网关会把消息明文存入 SQLite，请用虚构资料。

**1. 在 Ubuntu 上发信（A）。** 将 `A_DIR` 设为 A 配好的设备目录，`RECIPIENT` 设为 B 登记的收件地址。记下标准错误输出里的提交号 `client_request_id`。提交成功时，标准输出中 `state` 为 `accepted`，并有消息号 `message.message_id`。

```sh
printf %s 'Please check test record K-8.' | \
  swarmtrail-mail --device "$A_DIR" \
  send "$RECIPIENT" --ttl 300
```

**2. 在 Mac 上取信（B）。** 将 `B_DIR` 设为 B 的设备目录，五分钟内执行取信命令。在 `messages` 中找到刚发的正文，按 `message_id` 去重并保存。把这条消息的号码赋给 `MESSAGE_ID`，再执行签收命令。

```sh
swarmtrail-mail --device "$B_DIR" inbox
```

```sh
swarmtrail-mail --device "$B_DIR" \
  ack "$MESSAGE_ID"
```

**3. 回到 Ubuntu 查状态（A）。** 将 `CLIENT_REQUEST_ID` 设为第一步的提交号。如果发送时丢了回执，可从 `$A_DIR/outbox/` 下的文件名找回提交号。再次执行 `send` 会另发一封。

```sh
swarmtrail-mail --device "$A_DIR" \
  status "$CLIENT_REQUEST_ID"
```

- **`acked`** 表示 B 已签收，双机留言到这里就完成了。
- **`accepted`** 表示信还在网关。核对 B 的身份、A 到 B 的授权和首次取信期限，确认 B 主动执行了 `inbox`。
- **`released`** 表示网关已放行，B 可能没收到响应。B 可再取信，核对已保存的消息号后签收。
- **`expired` 或 `cancelled`** 表示已无法首次取信。若查不到确切状态，保留原提交号，先找管理员核对，别直接重发。

## 答案怎样回到原会话

双机问答用了**另一套网关配置**。[网关](src/swarmtrail/access/server.py)不能同时启用留言模式和受信的宿主回调。[`swarmtrail-m1 once`](src/swarmtrail/m1.py) 需要受信启动器提供已建立的连接和独占终端。本分支没有收录实测所用的全套脚本和宿主适配器。

### 谁向谁发起连接

![Ubuntu 上的 Codex 和助理经私网主动连接 Mac 上的网关。Pi 从 Mac 本机连接同一网关。各端通过已认证的连接取回答复。](docs/images/network.zh-CN.svg)

只有网关监听跨机业务连接。各端的传输进程主动建立 TCP 连接，使用 TLS 1.3 双向认证，并通过这些连接取回答复。实测网关绑定固定的私网 IPv4 地址和端口，只放行两个指定来源。SSH 单独用于环境准备。消息未做端到端加密，网关能读到正文，需由可信任的人管理。

### 一个问题，四条消息

![Codex 请助理查证，助理委托 Pi。Pi 把蔚蓝方案和出处 K-8 交给助理，助理转回原来的 Codex 会话。四条消息都经过网关。](docs/images/question.zh-CN.svg)

[助理](src/swarmtrail/assistant.py)把新委托与原请求关联起来，委托正文只带问题和获准查询的范围。继续委托、唤醒 Pi、读取记录都要分别获准。工具在 Mac 上核对一份资料快照，助理转回结论和记录编号。发起端重新读取原来的 Codex 会话，确认答复已经写进去，才向网关签收。

**已接入任务环境，却没收到答复？** 保留本地任务号。仅凭签收无法判断任务是否执行，先请管理员核对委托和唤醒权限，别直接重发。

[同题对照](docs/m1-comparison.md)中，查旧副本和去资料端查新版得到了不同答案。脚本以两个身份交错提问，答复虽逆序返回，仍各自回到了正确的会话。撤权后再发起的委托被拒绝。中止运行中的任务、断线后恢复任务、真实用户的长会话和生产环境可靠性尚未验证。

[双机实测记录](docs/m1-results.md) · [本机命令行参考](docs/cli.md) · [MIT 许可证](LICENSE)
