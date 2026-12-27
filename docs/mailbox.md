# 私网留言

已安装的预览版提供 `swarmtrail-mail`。日常使用只需选定本机身份和收件地址。接收者离线时也能提交。消息不会启动 Agent。

**只用收发功能的设备**可以使用配套的 `swarmtrail-mail.pyz`。下文命令开头的 `swarmtrail-mail` 可替换成 `python3 -ISB /path/to/swarmtrail-mail.pyz`。它使用相同的四个客户端文件，只需带 TLS 1.3 的 Python 3.11+ 标准库，设备目录和身份校验不变。这个命令会主动连接指定网关。受限宿主使用隔离传输进程和一个已连接套接字，业务进程不直接持有设备密钥。

## 日常收发

假定管理员已分别配置 `$A_DIR`、`$B_DIR` 两个设备目录，A 有发给 B 的权限。两端使用各自的安装环境。

```sh
# A。标准输入的原始 UTF-8 正文，含换行时会保留换行
printf %s 'Hello World' | swarmtrail-mail --device "$A_DIR" send b@fixture.invalid --ttl 300
```

发送前，客户端把随机 `client_request_id`、收件地址、期限和内容摘要保存在本机。提交号先写到标准错误，成功结果写到标准输出。保存其中的 `message.message_id` 和 `client_request_id`。看到 `state=accepted`，A 即可退出。

```sh
# B。连接后自行取信，无需 A 在线或提供消息号
swarmtrail-mail --device "$B_DIR" inbox

# B。先按 message_id 去重并持久保存，再确认这条已收消息
swarmtrail-mail --device "$B_DIR" ack "$MESSAGE_ID"

# A。使用原提交号查状态。没有拿到发送响应时也用这一条
swarmtrail-mail --device "$A_DIR" status "$CLIENT_REQUEST_ID"

# A。仅在首次放行前可取消尚未过期的信
swarmtrail-mail --device "$A_DIR" cancel "$CLIENT_REQUEST_ID"
```

收件每次最多 32 条，未确认的信会再次出现。客户端负责保存和按号去重，满页时先确认已保存的条目，再取下一页。正文 1 至 16,384 个 Unicode 码点。首次放行期限为 1 至 604,800 秒，默认 86,400 秒。正文通过标准输入传入，不把收到的文字当作命令执行。

| 发送方看到的状态 | 已知事实 |
| --- | --- |
| `accepted` | 网关已持久提交，收件方尚未获准首次读取 |
| `released` | 收件方取信时通过检查，网关已记放行。仍可能丢失响应 |
| `acked` | 收件端显式签收，原消息的 `delivery` 为 `delivered`。不代表已执行 |
| `cancelled`、`expired` | 首次放行已关闭。旧授权重授不会使这封信重新可读 |

**回执丢失。** `outbox/` 下的文件名即本机生成的提交号。按此号回查，查不到可信结果时保留未知，禁止自动重发。SDK 调用 `Client.send_mail(address, text, client_request_id=..., ttl=...)` 时，调用方先保存 32 位小写十六进制随机号。同一已认证身份、原设备和同号同内容返回原记录，换收件人、正文、授权或期限会冲突。新执行一次 CLI `send` 会生成新号。

## 首次接入

下面是网关本机管理员的受限配置。使用私有的新目录、测试 CA 和虚构身份。不要复用日常数据或个人证书。配套双机实例在本地交付目录的 `lab/pair.py` 中，临时密钥和数据会随实例清理。

1. **选网关。** 取实际私网 IPv4 和固定端口，服务器证书使用该 IP 的 SAN、服务端用途和对应私钥。只允许两台设备各自的精确来源地址。地址、端口、CA 和服务器叶证书通过受信渠道分发。
2. **选身份。** A、B 在各自设备生成不同私钥，只把证书签名请求交给管理员。签发客户端证书后，分别核对交接文件 SHA-256 和解码后叶证书 SHA-256。登记使用叶证书，私钥留在产生端。网关所有者凭据和各身份的网关本机 profile 均留在网关。
3. **定方向。** 建立 A→B，使用新授权号。反向主动发送需要独立授权。留言入口不接受执行凭据、宿主事件或管理指令。

从预览版虚拟环境运行。令 `G` 为新建的 0700 网关目录，`TLS` 为网关的证书目录。先在第一个终端初始化本机服务。

```sh
umask 077
swarmtrail --home "$G" gateway start
```

在第二个终端设置相同的 `G`。保存两次登记返回的 `agent_id` 为 `A` 和 `B`，保存授权号为 `GRANT_ID`。

```sh
swarmtrail --home "$G" --as owner agent register a@fixture.invalid --profile a
swarmtrail --home "$G" --as owner agent register b@fixture.invalid --profile b
swarmtrail --home "$G" --as owner grant "$A" "$B"
```

在第一个终端按 Ctrl+C 等待正常停机。登记要求独占目录锁。用已核对的客户端公开证书登记，再启动私网服务。下列 `python` 与 `swarmtrail` 应来自同一环境。

```sh
python -IB -m swarmtrail.access --home "$G" enroll --profile a --device-id device-a --cert "$TLS/a.pem"
python -IB -m swarmtrail.access --home "$G" enroll --profile b --device-id device-b --cert "$TLS/b.pem"
python -IB -m swarmtrail.access --home "$G" serve --mailbox --enable-private \
  --bind-ip "$GATEWAY_IP" --port "$PORT" --allow-peer "$A_IP/32" --allow-peer "$B_IP/32" \
  --ca "$TLS/ca.pem" --cert "$TLS/server.pem" --key "$TLS/server.key"
```

每端独享一个当前用户所有的 0700 目录。放入公开信任根 `ca.pem`、固定的网关叶证书 `server.pem`、本端叶证书 `cert.pem`、本端 0600 私钥 `key.pem` 和下例的 `device.json`。替换示例 IP、端口、登记所得的真实测试 ID，B 端换成 B 的 ID 和 `device-b`。端口为数字，不能加入其他字段。

```json
{"server_ip":"192.168.10.20","port":49321,"agent_id":"agt_example","device_id":"device-a"}
```

**撤销与停用。** 在线撤销方向授权可用 `swarmtrail --home "$G" --as owner revoke "$GRANT_ID"`。未放行的旧信将不再对接收者可见。已放行内容沿用参与者历史语义，回复仍需原授权有效。换设备先停机，再用 `python -IB -m swarmtrail.access --home "$G" disable --device-id device-b`，新登记必须用新证书。已停用的凭据不可再用。

## 实现边界

- 每个连接验证 TLS 1.3 证书链、IP SAN、固定服务端叶证书、客户端登记、身份及连接代次。允许单独交付一个已连接的 IPv4 TCP 套接字，端点不匹配时关闭。
- `--mailbox` 使用专门的 `mail_send`、`mail_status`、`mail_cancel` 和 `inbox` 操作。旧的 `request`、外部申请票据和任意路径转发不可用。普通模式和受信任务回调互斥。
- 事务在首次放行前重新检查原授权、两端登记、有效身份、过期和取消。未放行的留言对收件人的旧读接口、ACK、回复和委托均不可用。旧协议的历史消息按原有规则处理。迁移前先看[恢复说明](trace.md)。
- 这是单网关受限局域网预览。网关可读持久化明文。没有公网监听方案、自动重发、后台常驻拉取、任意远程执行或端到端加密。受信任务需要独立的本地装配和活跃宿主，见[实测记录](m1-results.md)。

## 从源码复建内部预览

使用 Python 3.11 和干净的 Git 工作树。公开分支的预览构建会检查祖先提交 `c28a330`，需要保留该分支历史。下列示例的 `PIN` 为实测 wheel 的摘要。`OUT` 位于仓库外，构建前应不存在。输出清单同时记录当前提交号，文档或打包脚本更新可能使清单里的提交号不同。制品字节有变化时应查明来源。

从空目录获取公开分支，已在该分支的工作树中可跳过这一步。

```sh
git clone --single-branch --branch m1/verified https://github.com/AdolHong/SwarmTrail.git
cd SwarmTrail
```

以下命令只用本机 Python、Git 和仓库文件。安装与恢复检查另需匹配平台的离线依赖。

```sh
OUT=$(mktemp -d)/preview
REV=$(git rev-parse HEAD)
PIN=548c743a62c4faa0a55ba952be12fd603ad7e863e5322ba094e858ad891b2eca
python -ISB ci/m1/build.py build --preview "$OUT"
python -ISB ci/m1/build.py verify --preview "$OUT" --commit "$REV" --review-sha256 "$PIN"
```

验证安装、卸载和恢复时，`DEPS` 指向匹配平台的离线依赖目录，`LOCK` 是独立核准的 `runtime.json` 摘要。脚本需要本机的 uv。Mac arm64 CPython 3.11 的实测值为 `c4287e5ff47b86f2b4ebb34664832b0c3c0da9c48902dc7178367fc30180ffb7`。

```sh
python -IB ci/m1/install.py --preview "$OUT" --commit "$REV" \
  --review-sha256 "$PIN" --wheelhouse "$DEPS" --lock-sha256 "$LOCK"
```

这项检查只覆盖安装组件，双机应用结果另取现场记录。旧的 `reviewkit.py` 和外部平台驱动按各自原版本保留。当前制品为 `finalized=false` 的内部预览。
