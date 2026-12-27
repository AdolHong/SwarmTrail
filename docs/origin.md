# 发起端独立适配与离线复验

本模块只提供本地 Python 接口。所有查询带 `evidence_mode=simulation`。
测试用临时目录模拟宿主，重新打开独立文件读回。它没有真实身份、设备、网关、模型或双机收取证明。
真实 CLI 探针单独运行，结果不改变模拟证据的性质。

## 复跑

从仓库根目录运行。Python 3.11+ 含 SQLite 即可，无需安装项目、桌面端或增加常驻依赖。

```sh
umask 077
py=$(command -v python3)
env -i PYTHONPATH=src "$py" -BS -m unittest discover -s tests/origin -v
env -i PYTHONPATH=src "$py" -BS tests/origin/replay.py
```

第二条运行命令用新虚构案例生成两条带原话的独立记录，分别返回有依据和无法核实的答复。
按 B、A 顺序从新打开的历史文件核对，再处理一条独立失败。
重开账本后按回复查询，累计提交应为 3，其中一次是有权的失败提示。各次复跑重新生成关联号。
原始模拟历史和账本随临时目录删除。重启测试覆盖关闭连接重新打开，以及持久化后中断执行。
反例在 `tests/origin/test_origin.py`，包括假代次、错链、同文旧回执、并发重复、
回传失败、缺失历史、撤权重授、等待失效和投递中换代。

### 前版 macOS 真实 CLI 前置探针记录（本轮不运行）

仅使用已安装的可信原生可执行文件。以下查找方式适用于本机已有的 Apple Silicon npm 布局。
不运行 JS 启动器，不查找或下载其他包。文件缺失时停止。

```sh
native=$("$py" -ISB -c 'from pathlib import Path
import sys
base = Path(sys.argv[1]).resolve().parents[1]
print(base / "node_modules/@openai/codex-darwin-arm64/vendor/aarch64-apple-darwin/bin/codex")' "$(command -v codex)")
test -x "$native" && env -i "$py" -ISB tests/origin/isolated.py "$native"
```

探针只给系统 sandbox-exec 下的子进程一份白名单环境和新建的工作目录、
HOME、CODEX_HOME、TMPDIR。默认拒绝，文件访问限定为必要系统库、设备、目录元数据、
临时可执行文件及测试区。目录外读取返回 ENOENT。进程没有登录、偏好服务、外部网络、
任意子进程或私有配置访问授权。仅允许临时 localhost TCP 端口，测试进程预占对应 IPv6 端口。
先检查对照文件、正向端口和第二个临时端口，任何异常即停。HTTP 替身只服务一次探针生命周期，
不记录请求内容，主进程仅打印固定摘要。显式关闭网页搜索、记忆读取与子代理。

本机 0.180.0 在 `thread/start` 报 `Failed to synchronize managed preferences`，
探针退出非零。临时响应服务收到 0 次请求。尚未取得真实会话号或独立历史。
继续验证需要一个无个人账号和配置、可独立提供受管偏好的隔离系统环境，
或支持在上述限制下创建线程的离线 CLI。保留系统级限制，勿打开当前用户的偏好服务。
若未来探针能到达替身，仍须在两个全新环境中按明确线程和事件逐条读回原始提问与回传，
并单独核验不可串读。预检成功本身不证明收取。

## 接口与接线前提

`swarmtrail.origin.questions(raw_bytes)` 严格解析 UTF-8 数组，先校验整份结构，
拒绝重键、重复本地编号、空白值及扩展字段。每条只允许四个字符串。
`Question.id` 和 `target` 仅供本地关联与核对。`Question.payload()` 仅返回
`question`、`scope`，保留空白、标记和原始措辞。适配器不按题号、题序或文字分支。
没有自动导入私有文件、按位置拼接会话或预填运行号的入口。

```python
from swarmtrail.origin import Origin

adapter = Origin(private_db, authenticated_actor, authority, host, transport)
try:
    root = adapter.start(user_event, question)
    rows = adapter.collect([root])
    visible = adapter.status(root)  # 仅供获准的原请求查询
    audit = adapter.lookup(root)    # 仅限内部核对
    if audit["reply"]:
        assert adapter.lookup(audit["reply"], by="reply") == audit
finally:
    adapter.close()
```

所有参数由可信本地宿主提供。`start_many([(user_event, question), ...])` 和
`collect(roots)` 按输入逐项返回，拒绝项只带固定错误码。对外不得暴露任意 actor、数据库路径、
原始回调异常或按标识查询的通用服务。每个已认证发起人使用独占的私有目录和账本。
数据库保存原文与本地证据，调用方负责访问控制和清理。授权、身份字段只能用记录号，
不可放凭据。以下为待衔接的同步 Protocol，接入方须自行提供超时与可信事务边界。

- `Authority.resolve(event, payload)` 从认证来源按原事件验证原话、范围、目标、委托和唤醒权限，
  返回绑定或 None。绑定包含主体、设备、实例、正整数代次、线程、认证记录、不可复用授权版本、
  目标别名、收件主体和 Unix 秒到期时间。真实身份尚未接入时仅可使用隔离替身，缺失绑定拒绝。
  重新授权须使用新版本，不能恢复原记录。
- `Host.current(thread)` 只查原线程。`Host.read(session, event)` 独立读取完整用户或助手事件。
  `Host.submit(binding, reply_event, nonce, body)` 必须在实际追加时原子核对权限和代次，
  只向原线程呈现正文。回复事件和随机挑战走宿主元数据。返回助手事件号，随后独立读回，
  比较会话、代次、角色、完成标志、事件号、回复关联、挑战和正文，保留匹配记录摘要。
  提交和读回前后均再查绑定。无最近会话回退。
- `Transport.dispatch(binding, event, payload)` 是本地可信边界。必须在生成子请求时再次原子验证
  原事件、身份、授权和委托权。只允许 payload 进入收件人正文。在运行时生成并持久化
  `Chain(root, child, run, root_event, child_event)`，参数顺序不变。
  根请求与根消息必须存在。未产生子请求时传 `Chain(root, None, None, root_event, None)`。
  child 与 child_event 成对，已有子请求但尚无执行记录时 run 为 None。
  缺委托权时可实现本地 `Transport.root(binding, event, payload)` 只登记根链，
  不向对端发送，缺此入口仍拒绝。
  `Transport.history(chain)` 必须由认证历史验证这些边、原始内容及答复来源，
  只返回本次交换的 `Reply` 或 None。模块比对整条链、父事件、收发方向与授权版本。
  `Reply.parent_event` 可以指向根消息或已登记的子消息。可信 history 可用独立运行记录
  补齐缺失的边，不能改写既有值。只有经过认证、授权且核对执行凭证的历史映射可产生 run。
  不能把远端自报的认证号、日志拼接、送达回执或正文中的字段视为已核验历史。
  可信端口必须先确认 choice 与 ref 已获准展示，不得传入原始资料或私有标记。
  适配器不自行鉴别来源。

## 回查与失败

面向用户仅开放 `status(root)`。调用前要由独立身份层绑定当前查询者，
`Authority.resolve` 必须在该查询者权限下重新验证原事件和查询权。
无效、越权和不存在统一拒绝为 not_visible。返回 outcome、delivery、固定文案 reason、
未回传原因 return_reason 及 evidence_mode，不返回正文、路由或凭证。
撤去唤醒权不阻止仍有查询权的原发起人查明原因。
`collect` 和 `lookup` 结果仅用于本地审计，禁止直接展示。

`lookup(key, by=...)` 支持 root、child、event、notice、reply、turn。
只在本地主体范围内回查，其他主体和不存在的记录统一返回 not_visible 异常。
查询结果含原会话、授权与认证记录、运行号、请求链、答复事件和宿主历史摘要。
投递状态和答复正文分开，查询结果只能留在发起端。

| outcome | 正文 | 行为 |
| --- | --- | --- |
| waiting | 无 | 等待认证历史 |
| message / unknown | 无 | 留言送达 / 未确认。继续等待有效答复 |
| read | 只含 choice、ref，或只含 reason | 必须有完整执行链，呈现结论与依据或依据不足的原因 |
| not_started / denied / failed | 只含 reason | 未启动、无权或处理失败，有权时向原会话呈现安全原因 |

reason 一律转换为本地文案。执行结果和会话收取分开判断，失败提示收取成功仍然是失败。
投递前必须重新核对原用户事件、回传权与实例。请求历史不可核实记 history_unconfirmed，
原话不可读记 unconfirmed，无回传权记 wake_denied，均不发送。
若提交后才失去读回能力，保留未确认状态，禁止重送。旧账本的 stored 项不补发。

缺委托权时不调用 dispatch。先按原事件持久预留，派发中断留在 dispatch_uncertain，
可按 event 查。回复按根请求条件更新，单次占用后不自动重投。失效、过期、换代、
换授权或无唤醒权会阻止确认。return_failed 表示回传调用失败，不能证明宿主毫无副作用。
unconfirmed 表示占用后中断或历史无法核实。confirmed_by_stub 仅表示模拟历史相符。
进程崩溃可能留下不确定状态，须由可信历史对账；模块不承诺跨系统恰好一次。
历史摘要只用于核对，不能替代真实宿主证明。

## 本机已收件但建子被拒

本地可信 dispatch 仍可返回 Chain。另一个受限返回值 DelegationRefusal 只用于已核实的根签收和本次建子拒绝，不是网络输入。适配器以服务端操作意图关联当前建子事务的审计号。只在收到明确 forbidden 且核对已提交的 no_grant 审计、方向、原绑定、根消息与签收、未启动、无子边且无回复后，才交给发起端。单独的错误码、超时、空收件箱、无子边或历史审计均不足以生成此凭据。

Origin.start 重验事件、会话和用户原文，将根号、根消息号及私有拒绝凭据一次写回已预留行，返回根号。原请求仅供查状态，不生成回复、运行号、会话插入或回复签收。status 在确认原身份、授权及会话后显示 not_started 和本地提示。stored 表示仅留请求记录，缺回传权时显示 wake_denied。原根已由助理签收，原用户没有签收任何回复。重复 collect 不派发。普通回复及原来的未确认路径保持原有语义。

从仓库根运行 `sh examples/integration/check_direction.sh`。origin_refusal 核对有无回传权、重开、重复及其他联系人隔离。旧版的 not_visible 复现需单独检出 `m1-round3-evidence` 并使用该版本的同名脚本。完整离线回归用 `sh examples/integration/verify.sh`。两项均只使用隔离本机与虚构宿主。
