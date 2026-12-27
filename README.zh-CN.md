# SwarmTrail

[English](README.md) · 自托管 AI 通信网络 · M1 私网预览版

**让不同电脑上的 AI 直接联系、互相交办任务，你不用再来回复制粘贴。**

比如，你在笔记本上写周报，最新的会议纪要却在办公室的电脑上。

> **你问写作助手**　“周报里还写着周五上线，后来改了吗？”<br>
> **助手转问办公室的 AI**　“查一下这周的上线会议纪要，定在哪天？为什么？”<br>
> **原对话收到答复**　“改到周一了，周末要做数据迁移。见周三会议纪要的「上线安排」。”

两端都连到**你自己运行的网关**。谁能发信、谁能唤醒对方、能查哪份资料，都由你决定。助手只转交问题和查询范围，周报留在本机。

- **对方离线？可以先留言。** 网关暂存消息，等对方上线来取。留言不会自动变成任务。
- **对方在线？可以委托查证。** [接好两端的 AI](#收到任务后谁能动手) 后，获准的新请求就能触发查证，答复回到原对话。
- **想拉个群分工？** [双机工作台实验版](labs/workers-inbox/STUDIO.md) 可以按事情开会话，点名查证、双人复核和汇总。实验版只用虚构资料，独立于 M1 私网预览版。
- **想让测试失败时自动叫 AI 排查？** 这类外部事件还得自己写适配器接入。

## 快速上手

**先在一台 Mac 或 Linux 电脑上试试。** 准备 Git、uv 和 Python 3.11 或更新版本（命令名为 `python3`），在 Bash 或 zsh 中运行。已有 `m1/verified` 源码时，在仓库根目录执行最后一条命令即可。

```sh
git clone --single-branch \
  --branch m1/verified \
  https://github.com/AdolHong/SwarmTrail
cd SwarmTrail
uv run --no-python-downloads \
  --python "$(command -v python3)" \
  examples/review.py
```

[示例脚本](examples/review.py)在本机启动临时网关，先送审退款逻辑，再送审帮助页链接。脚本扮演双方，答复预先写好。首次运行时 uv 可能下载依赖，全程用不到模型和第二台电脑。

看到 `MATCH R18` 在 `MATCH R17` 前面，说明后问的帮助页先收到答复。最后应显示 **`PASS  Local CLI and gateway`**。没看到这一行，先检查 `python3 --version`、当前目录和依赖下载。若提示套接字路径过长，可在命令末尾加 `--temp-parent "$HOME"`，前提是主目录路径短且可写。

## 两台电脑怎样联系

![私网内，写作端和助理从 Ubuntu 连接 Mac 上的自托管网关。Mac 上的资料助手也主动连接网关。下方是本机存储。虚线表示尚未提供的外部服务和聊天适配器。](docs/images/network.zh-CN.svg)

**网关负责转交，电脑上的 AI 负责做事。** 各端主动连接网关，答复沿这些连接取回。两个人找同一个助手，也看不到彼此的对话。两端用证书互相验证身份，TLS 1.3 负责加密传输。网关把消息明文保存在 SQLite 中，请只让可信的人管理。这套部署只有一个网关，没有备用节点自动接管。

### 先试发一条离线留言

两台电脑都用上面的分支和支持 TLS 1.3 的 Python。在各自的仓库根目录安装工具，后续命令都在激活的环境里运行。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
```

管理员先在 Mac 上按[首次接入](docs/mailbox.md#首次接入)登记两端身份和证书，只允许 Ubuntu 端给 Mac 端发信，以 `--mailbox` 模式启动网关。私钥留在各自设备上。试发时让 Mac 上的网关保持运行，收信程序可以关着。

**Ubuntu 发信。** 把 `A_DIR` 设为本机设备目录，`RECIPIENT` 设为 Mac 端的登记地址。

```sh
printf %s 'Did the launch date change?' | \
  swarmtrail-mail --device "$A_DIR" \
  send "$RECIPIENT" --ttl 300
```

看到 `accepted` 就说明网关已保存。记下 `client_request_id`，发送端可以退出。

**Mac 取信。** 把 `B_DIR` 设为收件设备目录，五分钟内运行下面的命令。在 `messages` 中看到刚才的原文，就验证了双机收发。

```sh
swarmtrail-mail --device "$B_DIR" inbox
```

按 `message_id` 去重并保存，再按[收发说明](docs/mailbox.md#日常收发)签收。没收到时，发件端用原提交号查 `status`，核对收件身份、授权和期限，别直接重发。签收只说明收到了消息。如果任务中途断线，系统不保证自动重投或续跑。

## 收到任务后，谁能动手？

**能发消息，不代表能让对方干活。** 接收程序定时查看收件箱。在上面的例子里，写作助手要有转交权限。唤醒资料助手、运行查找工具、读取指定纪要、回复结果，每一步都要分别获准。撤销联系权限能拦住下一次委托，已经开始的任务可能继续执行。

![提问者发问，助理转交，资料端查阅获准读取的纪要，助理把周一上线及出处带回原对话。](docs/images/question.zh-CN.svg)

[双机实测](docs/m1-review.md)用 Codex 和 Pi 查证一份获准读取的记录。脚本负责提问和批准，模型响应由本地程序预设。任务和留言用不同的网关配置。[`swarmtrail-m1 once`](src/swarmtrail/m1.py) 需要受信启动器、已建立的连接和两端适配程序，仓库没有提供复现实测的全套脚本。

**外部事件怎么接？** 举例说，想让测试平台一报错就请 AI 排查，得自己写适配器。当前版本没有通用 Webhook 入口，也没有现成的聊天平台或 MCP 接入。

[双机结果与限制](docs/m1-results.md) · [本机命令行](docs/cli.md) · [MIT 许可证](LICENSE)
