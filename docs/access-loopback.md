# 设备接入与回环验证

本页保留回环实验和底层协议说明。受控双机已在私有预览版完成，[实测记录](m1-results.md)和[私网留言](mailbox.md)分别给出证据和现用入口。

这是可选的开发入口。原 `python -m swarmtrail --home DIR gateway start` 仍然只监听私有 Unix socket。新入口在**同一个网关进程**中保留该 socket，额外提供显式开启的 TLS 1.3 端口。回环与受限私网二选一，不提供管理转发、代理、模型或官方服务。仅用虚构数据和临时身份。

## 从源码复验

需要 macOS 或 Linux、Python 3.11+（含 TLS 1.3）、uv 离线缓存中的 aiohttp 3.14.5，以及能执行 `req -addext` 和 `x509` 的 OpenSSL CLI。全量检查另需本地 Python 3.11 和原 CI 缓存。缺缓存即停。

```sh
PYTHONPATH=src uv --offline --no-config --no-python-downloads run --no-project \
  --python "$(command -v python3)" --with 'aiohttp==3.14.5' \
  python -B -m unittest discover -v -s tests/access
python3 -I ci/check.py full
```

首条命令运行接入测试。私网配置只做离线校验和注入测试，所有真实 TCP 均使用回环。测试工具在私有临时目录里离线签发一天有效的 CA、网关和各设备证书，启动 M0 初始化虚构代理和单向授权，停机登记后启动带接入的网关。两个客户端分别运行 `python -I -S -B src/swarmtrail/access/client.py`，独立工作目录、证书、密钥、TLS 连接和进程。只需已有 Python 和单个客户端文件，无需安装包、常驻客户端服务或本地 M0 凭据。进程共用一个可信 OS 账户，文件系统没有做用户级隔离。客户端只在运行期间保持连接。

测试 stdout 是逐行 JSON 证据，包含虚构地址、设备、实例代次、授权、请求、回执和拒绝依据。标准错误给出 unittest 结果。私钥、CA 和 M0 临时目录随测试清理。全量检查沿用原入口，自动发现新增的测试文件，另跑原单机用例和回放。

## 本地控制面

下列命令在已经装好 M0 依赖的同一解释器环境执行，源码运行时先设置 `export PYTHONPATH=src`。仅用新的临时工作目录。可直接使用测试的签发函数生成虚构证书。

```sh
umask 077
export PYTHONPATH=src
LAB=$(mktemp -d)
DIR="$LAB/home"
PYTHONPATH=src:tests/access python3 -B -c '
import os, sys
from pathlib import Path
from test_loopback import issue
issue(Path(sys.argv[1]).resolve(), {"PATH":os.environ["PATH"], "HOME":sys.argv[1]})
' "$LAB"
python3 -m swarmtrail --home "$DIR" gateway start
```

在另一个终端用相同的 `LAB`、`DIR` 和 `PYTHONPATH`，按 [M0 CLI](cli.md) 创建 `a@local`、`b@local`，保留公开的 `agent_id`，分别记作 `A` 和 `B`。每个代理的 M0 profile 仅保存在网关本机。

```sh
python3 -m swarmtrail --home "$DIR" --as owner agent register a@local --profile a
python3 -m swarmtrail --home "$DIR" --as owner agent register b@local --profile b
python3 -m swarmtrail --home "$DIR" --as owner grant "$A" "$B"
```

用 Ctrl+C 正常停止 M0。登记和禁用都要取得同一 home 的独占锁。不要在运行中编辑数据库。预先核对各自客户端公开叶证书来源。签发密钥留在离线测试环境中。

```sh
for name in a b; do
  python3 -m swarmtrail.access --home "$DIR" enroll --profile "$name" \
    --device-id "box-$name" --cert "$LAB/$name.pem"
done
python3 -m swarmtrail.access --home "$DIR" serve --enable-loopback \
  --ca "$LAB/lab.pem" --cert "$LAB/server.pem" --key "$LAB/server.key"
```

端口默认由系统分配，启动输出含 `host` 和 `port`。只接收 127.0.0.1，客户端验证该 IP 的 SAN。可以在本机用原 `gateway status` 检查 M0。把端口记为 `PORT`，在两个终端分别启动下列命令，将第二端改为 `b.pem`、`b.key`、`$B`、`box-b`。每个进程只传自己的叶证书、私钥和公开的 CA 证书。

```sh
python3 -I -S -B src/swarmtrail/access/client.py --port "$PORT" \
  --ca "$LAB/lab.pem" --cert "$LAB/a.pem" --key "$LAB/a.key" \
  --agent-id "$A" --device-id box-a
```

先读取身份结果，再逐行输入 JSON，每行输出 `{"result":...}` 或 `{"error":"..."}`。例如 A 输入 `{"op":"resolve","address":"b@local"}`，将返回的主体 ID 填入 `{"op":"request","recipient_id":"agt_example","text":"FICTION-33-COMET"}`。B 输入 `{"op":"inbox"}`。EOF 关闭连接，60 秒无请求也会断开。停止网关后安全清理本次临时目录。

## 可调用接口

`swarmtrail.access.client.Client(port, ca, cert, key, agent_id, device_id)` 是同步上下文管理器。三个证书文件参数使用 `Path`。单连接按顺序调用，无自动重试。客户端入口的 JSON 与 `call(op, **fields)` 使用相同字段。示例由 A 端运行，收到的文本只作数据。

```python
from swarmtrail.access.client import Client

with Client(port, ca, cert, key, agent_id, "box-a") as session:
    local = session.call("whoami")
    peer = session.call("resolve", address="b@local")
    receipt = session.call("request", recipient_id=peer["agent_id"], text="FICTION-33-COMET")
    request_id = receipt["message"]["request_id"]
    history = session.call("history", request_id=request_id)
```

| 调用方可用操作 | 参数 | 返回与约束 |
| --- | --- | --- |
| ADO-21 身份和实例 | `session.identity`、`call("whoami")` | 建连时快照、实时校验。含稳定 `address`、M0 `agent_id`、登记 `device_id`、整数 `generation`、`online` |
| ADO-22 解析和关系 | `call("resolve", address=...)` | 本人或与本人有任一方向有效授权的已启用设备。返回上述字段和 `grant`，含方向、ID 和 active；本人为 null，双向优先返回本人发起方向 |
| ADO-34 消息入口 | `call("request", recipient_id=..., text=...)`、`call("inbox")` | M0 `message` 或 `messages`。收件人离线也能投递，发送权以实际写入时的 M0 判断为准 |
| ADO-35 处理与回执 | `call("ack", message_id=...)`、`call("reply", request_id=..., conversation_id=..., execution=..., text=...)` | ACK 仅确认接收。回复沿用原授权且最多一次，execution 可取 unknown、succeeded、failed |
| ADO-36 关联与复核 | `call("history", request_id=...)` | 参与方按提交顺序读请求和回复。用 message_id、parent_message_id、trace_id、grant_id、audit_id 关联本机 owner 审计 |

这些是同一套共享接口，未联调其他组模块。身份回执供当次连接使用，不能将离线复制的 JSON 当作授权凭据。新建 Client 触发新代次。原始 TLS 帧为 UTF-8 JSON 对象加换行。首帧为 `{"op":"hello","agent_id":"agt_example","device_id":"box-a"}`，后续每帧由客户端附加服务端返回的 `generation`，请求上限 256 KiB，响应上限 8 MiB。只允许表中字段，不能指定请求路径、token、发送人或管理动作。

## 信任、错误和撤回

- 两端只加载指定实验 CA，要求 TLS 1.3，服务端要求客户端证书，客户端验证服务端名称和证书链。证书外加本机登记的叶证书 DER SHA-256 指纹确定设备，hello 声明只作一致性校验。登记从本机有效 M0 agent 凭据和库中取得主体和地址，禁止 owner。一个主体同时绑定一个设备，一个设备和一张叶证书各自只能占一个绑定。私有 `access.sqlite3` 单独保存绑定、profile 名、启用状态和代次，不存密钥或 M0 token。保留 M0 的 0700 home 和 0600 文件要求。
- 有效建连才推进持久计数，零表示尚未连接。网关按实际 TLS 会话和当前整数双重检查，在转发 M0 操作和新会话接管之间串行处理。旧连接关闭不会清除新连接。断开或超时后仍能查到末次代次和离线状态。在线只表示观察到有效连接，不能证明程序正在执行或完成任务。持有同一有效私钥的进程仍可重新认证并接管。此版本没有硬件绑定或跨网关防回滚。
- 解析在 M0 已认证事务中核对当前关系并写入 `access_lookup` 审计。收发用网关内的 agent profile 经原 Unix socket 进入 M0 授权、交付和历史路径。凭据轮换后旧会话失效。不会经 TLS 暴露 owner、审计列表、设备管理或任意 HTTP 转发。
- CLI 报 `tls_or_connection_failed` 时核对端口、双方 CA、用途、SAN、有效时间和密钥。SDK 连接阶段也可能抛出 `OSError` 或 `ssl.SSLError`。业务拒绝抛出 `Rejected`。`unregistered` 含未登记或已禁用，`identity_mismatch` 表示声明不符，`stale_generation` 表示会话已替换或代次不符。`unauthenticated`、`forbidden`、`not_found`、`conflict` 沿用 M0 边界。未知地址和无关主体都不可见。大响应报 `response_too_large`，需本机检查。遇到 `submission_unknown_do_not_retry` 或写入断线先查历史和本机审计，禁止自动重发。
- 撤回发送权可在原本机 CLI 用 `--as owner revoke GRANT_ID`。停用主体用 `--as owner agent revoke AGENT_ID`。设备撤回先停止接入网关，然后执行 `python3 -m swarmtrail.access --home "$DIR" disable --device-id box-b`，需要换证时再用新叶证书登记。要完全关闭接入，只启动原 M0。不要删除登记库重置代次。

## 受控私网配置

上面的示例只用回环。私网不解析主机名，不接受通配地址，不回退到公网或 IPv6。下列 Python 示例只在内存中检查虚构配置，不会创建监听或发起连接。

```python
from swarmtrail.access.network import Listener

policy = Listener(port=4433, enable_private=True, bind_ip="192.168.42.7",
                  allow_peer=("192.168.42.11/32", "192.168.42.12/32"))
assert policy.accepts(("192.168.42.11", 12345))
assert not policy.accepts(("192.168.42.13", 12345))
```

| 位置 | 必需配置 | 拒绝条件 |
| --- | --- | --- |
| 网关 serve | 将回环开关替换为 `--enable-private`，仅一个 `--bind-ip`，显式 `--port` 1–65535，至少一个 `--allow-peer`，可重复 | 地址必须为规范 RFC 1918 IPv4 单地址。来源必须为规范 CIDR，限制 /24 至 /32，优先逐机 /32。任一错误使整份配置失效 |
| 轻量端 | 原六个参数外增加 `--enable-private`、`--server-ip`、`--server-cert`。SDK 对应 `enable_private=True`、`server_ip` 和 Path 类型的 `server_cert` | 目标 IP 同时用于 TCP 和 TLS 的 IP SAN 校验。独立核对并预置服务端公开叶证书，链与名称校验成功后还须完全匹配叶证书，才发送 hello |
| 可信端 | 专用短期 CA、serverAuth 证书、逐设备独立密钥与 clientAuth 证书，网关本地 enroll | 仅持有 CA 签发的证书不能接入。撤回时停机 disable，已撤回指纹独立保留，须发新证再登记。服务端换证须独立更新客户端信任的叶证书 |

来源取已接受连接的 peername。asyncio 完成 TLS 握手后先校验地址，再读取应用帧和签发连接代次。来源限制不替代外部防火墙，未授权来源仍可能触及 TLS 握手。私网关闭原始 request，缺少受信票据链时拒绝创建新请求。原始本机回环演示仍按 M0 离线投递。

**双机接入前提**

- 安装。网关需要 Python 3.11+ 和 M0 依赖。端侧仅需已有支持 TLS 1.3 的 Python、单文件 client.py 与独立信任材料。OpenSSL CLI 仅供离线签发，签发密钥不分发给设备。
- 常驻。一个网关进程持有登记库与本机 M0 Unix socket。轻量端按需维持连接，宿主自行轮询和保管事件证据。跨端发起还需受信宿主适配器及支持票据事务的投递实现。
- 网络。另获授权的两台隔离设备、明确的私网单地址和来源范围、有限定向 TCP 通路、正确时钟及匹配 SAN。管理仅本机，禁止公网、隧道或转发 M0。停止接入并恢复原 gateway start 即撤去额外端口。
- 验收。记录虚构设备、版本、安装及常驻依赖、来源限制、双方认证、在线和断线、请求标记、关联 ID、回执、错配和撤回结果。当前没有真实宿主、跨设备连通性、路由或网络隔离证据。

## 票据模式与 ADO-21、ADO-34 的交接

`--require-tickets` 可在回环启用票据模式。私网或注入适配器时始终启用。三者都会拒绝原始 `request`，返回 `bound_request_required`，不能通过去掉票据字段走旧路径。原有普通回环模式仅用于独立的 M0 消息，拒绝票据操作。禁止将原会话或票据请求降级到普通回环或直接调用 Unix 写入。CLI 无法装载任意插件，签发和提交须在受信端通过 Python 注入适配器。

在网关进程中调用 `await swarmtrail.access.server.serve(home, ca, cert, key, port, ticket_adapter=adapter)` 即可在回环运行票据入口。私网后续另需关键字参数 `enable_private=True, bind_ip=ip, allow_peer=peers`，其中 peers 为 CIDR 字符串元组。仅将受信的服务端对象传入 ticket_adapter。此独立分支没有合入其他组的存储、投递或宿主实现。

| 客户端调用 | 受信服务器回调及结果 |
| --- | --- |
| `c.call("issue_bound_ticket", event_id=event, recipient_id=target, text=body, expected_grant_id=grant)` | 先调用 `await adapter.verify_issue(connection=..., event_id=..., recipient_id=..., text=..., expected_grant_id=...)` 校验已持久化的宿主证据。delivery 签发后调用 `await adapter.record_ticket(connection=..., event_id=..., ticket_id=...)`，成功后才返回 ticket_id |
| `c.call("commit_bound_request", ticket_id=ticket, recipient_id=target, text=body, expected_grant_id=grant)` | `await adapter.verify_commit(connection=..., ticket_id=..., recipient_id=..., text=..., expected_grant_id=...)` 重验原会话和内容。delivery 事务完成后返回 message |
| `c.call("bound_mapping", event_id=event)` | 交给 delivery 按当前主体及设备查已提交映射，返回 request_id、grant_id、recipient_id。接收方可离线。查到关联不授予执行权 |

1. 适配器在签发前保存唯一事件 ID、原会话、host_generation、历史、模型、正文摘要及原授权，在消费前重新检查。event_id 只接受 1–128 位 ASCII 字母、数字、下划线或连字符。三个回调均须显式返回 True，其他结果拒绝；已知业务错误可抛 `swarmtrail.client.ClientError(403)`。所有回调在接管锁内执行，不能递归调用本接入服务。
2. 服务器从 mTLS 和登记记录构造 connection，提供 agent_id、device_id、generation、线程安全同步 `is_current()`。连接 EOF、异常、接管、网关关闭或证书到期使检查失效。它反映网关已观察到的状态，无法提前感知网络分区。事件循环从校验帧的连接代次起一直持锁至 delivery 返回，数据库工作线程无需等待该锁。连接对象和本机 token 不接受客户端输入。
3. access 将与客户端操作同名的 delivery 协程调用为 `await operation(store, token=profile.token, connection=connection, **fields)`。原样转交 expected_grant_id，绝不替换成最新授权。ADO-34 负责在同一事务认证、校验原授权 ID 与方向、票据期限（约定 60 秒）、摘要、双方、设备、原连接代次及守卫，原子保存消费结果、投递和映射。先前撤销后重授的同方向授权不能替代原授权。预检查不能代替事务内复核。
4. generation 只表示每次认证连接的持久递增代次，和 ADO-21 的宿主实例 host_generation 独立。即便宿主允许同代重连，新连接也必须重新认证。原票据、会话和执行权不自动延续。可先被动回查已提交事件，未提交事件需由宿主重验原会话证据、当前实例和授权后决定是否重新签发，禁止盲目重放。
5. 缺适配器报 `adapter_required`，缺投递函数报 `bound_delivery_unavailable`，不回退。断连、写入异常或结果未知必须先查映射和本机审计。测试中的交接替身仅证明字段转交、回调拒绝及连接失效行为。撤权重授竞态、真实票据到期及映射原子性须结合 ADO-34 和实际适配器复验。

## 正式业务接口与单次启动确认

网关进程用 `await swarmtrail.access.server.serve(home, ca, cert, key, port, hooks=hooks)` 装配。参数从私有运行环境提供。原 `Client.call` 调用方式不变。本轮仅在本机短时回环上验证。不要将普通演示模式用于受信事件或跨端任务。

- hooks 由网关固定，不能从业务数据动态选择。指定 hooks 时自动要求票据，hooks 同时作为 `access.ticket_adapter`，不能另传 ticket_adapter。同步 `hooks.register(app, store, authenticate)` 取代默认投递路由，只能注册读取路由，例如收件箱。挂入非读取路由会使启动失败。原本机身份、授权、历史管理入口不转发给端侧。
- 端侧通用读取仅保留 `whoami`、`resolve`、`inbox`、`history`、`bound_mapping`。原始请求、回复、ACK、自行签发或消费票据及任意管理动作均不可调用。发起端可用 `bound_mapping(event_id)` 找回已提交根请求号，再通过 `history(request_id)` 回查。两者均通过 `Client.call` 传入同名关键字参数。
- 仅 `submit`、`delegate`、`claim`、`finish`、`relay`、`result`、`confirm`、`trace` 进入 `await hooks.dispatch(access, session, op, fields)`。网关先在接管锁内校验同一 TLS 会话、证书期限、服务端连接代次及当前 M0 主体。fields 为去掉 op 与 generation 的 JSON 字典，可含嵌套业务数据。任何来自客户端的字段均不构成身份证明或授权。只信任网关持有的 session.connection 及独立的宿主与权限来源。
- 业务装配负责逐项限定字段、验证原事件和当前实例，按原方向与原授权走签发、消费和原子映射。转交和回复须由可信意图、权限快照和对应执行或回传证据约束，按号追溯须过滤非参与者。不能凭报文构造这些证据。只返回可公开的 dict，拒绝使用固定的 ClientError。未知异常和不确定写入不重试。
- 只有 claim 可返回 `swarmtrail.access.server.Challenge(payload, accept)`。先持久占用、结束写事务，再返回挑战。端侧收到首次结果后，须在同一 Client 上调用 `call("started", **fields)`。只有网关在三秒内收到同连接同代次的这一帧并再次认证主体，才会调用一次 `await accept(fields)` 返回第二个 dict。accept 必须独立验明真实启动证明，不能把任意确认帧当作已执行。接管锁保护领取与确认两个事务。发送挑战和等待读取下一帧时释放锁，其他连接可以查询，同主体也可以接管。收到帧后重新取锁，复核原连接、代次、期限和主体。重取锁和认证的耗时计入原三秒期限，超过期限不再进入确认回调。已进入的确认事务不会因网络等待期限被中途取消。禁止回调重入或等待其他连接。
- `accept` 必须在同一事务复核原请求、占用号、当前授权及现场。已装配的 `reserve` / `attest_start` 负责持久唯一占用和启动核验，无须修改接口。明确拒绝某次确认，不代表已经证明没有启动。超时、断开、错帧或证据丢失后保留原占用，未证明的执行状态保持未知，仅可核对，不能重发启动指令。

### 独立复验

在临时空 HOME、已缓存原依赖、可执行 OpenSSL CLI 的隔离环境中运行。不要保存原始输出或临时目录。

```sh
PYTHONPATH=src uv --offline --no-config --no-python-downloads run --isolated --no-project \
  --python "$(command -v python3)" --with 'aiohttp==3.14.5' \
  python -B -m unittest discover -s tests/access -p test_hooks.py
```

测试用独立的标准库客户端进程，分别持有临时证书和私有目录。真实回环网关使用原 M0、票据事务及 Permissions.prepare/check_send。虚构授权源仅证明一件独立生成的事件，单次挑战仅验证接入时序。没有真实宿主启动、模型、业务答案或双机证据。完整的转交、回执与追溯须由装配方的独立场景验证。

### 慢接收端回归

同一入口内的 `ClaimGateway` 使用三条真实回环 mTLS 连接。仅 A 向 B 有授权，C 已认证且与两者无授权关系。A 通过原票据投递，B 用真实权限日志占用请求，测试回调模拟确认帧，未启动宿主。B 晚 400 毫秒确认和 B 不确认两种场景，都在 C 收到 `whoami` 时检查 B 连接仍有效且启动尚未确认。迟发场景同时要求 C 先于 B 发出确认帧收到结果。断言以事件顺序为准，无固定吞吐或毫秒门槛。

另测同主体接管、原授权撤权重授、确认前撤销主体、断线、错帧、过期迟到及错误占用号。合法确认只接受一次，重复领取只读。错误占用号被拒后，同一请求仍仅能回查，执行状态未知。完整装配可在支持 Mac 沙箱的隔离环境用 `sh examples/integration/check_split.sh` 自动生成独立虚构资料复验。
