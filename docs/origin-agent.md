# 独立发起进程

基线为 `3f24d92f66a681eb6ec05870d96472129fc494d2`。需要 Python 3.11+、SQLite、TLS 1.3。
发起侧只需 `swarmtrail` 和 `swarmtrail.access` 的包初始化文件，以及
`origin.py`、`origin_agent.py`、`access/client.py`。无其他常驻依赖。
只使用接入客户端默认的本机回环模式。旧版网关没有本轮约定的 submit、result、confirm 操作，
必须由集成人提供同版对外网关。缺接口时不会降级为无绑定请求。

## 复跑

从干净源码根目录运行本端回归。只用标准库，自动回收临时测试历史。

```sh
umask 077
env -i TMPDIR="$PWD" "$(command -v python3)" -ISB -c '
import sys, unittest
sys.path.insert(0, "src")
suite = unittest.defaultTestLoader.discover("tests/origin")
sys.exit(not unittest.TextTestRunner().run(suite).wasSuccessful())'
```

新增测试仅检查合成消息的验证函数和独立历史，不替换客户端或模拟网关。
覆盖授权方向、回执字段、ACK、执行号缺失、跨会话、换代、失效、丢失、逆序与重开去重。
没有调用模型、运行真实宿主或创建跨机连接。单元测试不能证明网关已接通。

## 对外接口

两个独立环境各用自己的私有工作目录（权限 0700），只放本端的临时
`ca.pem`、`cert.pem`、`key.pem`、`questions.json` 和最小源码包。证书文件不使用符号链接。
禁止共用账本、业务描述符、结果文件或会话目录。每个进程独立建连接并保持顺序处理。
由集成环境提供隔离，启动前清空环境并关闭无关文件描述符。若源码包放在该端工作目录的
`src` 中，可从该目录启动下列入口。启动命令不含任何业务参数。

```sh
env -i "$(command -v python3)" -ISB -c '
import sys
sys.path.insert(0, "src")
from swarmtrail.origin_agent import main
raise SystemExit(main())'
```

标准输入输出是私有控制通道，不作日志。每行一个 UTF-8 JSON 对象。
首行只给 port（整数）、agent_id、device_id、target（助理路由），由双向 TLS 校验后返回
state=ready 和 generation。题件为数组，每条只含非空字符串 id、target（固定本地别名
`desk`）、question、scope。只有 question 和 scope 进入请求正文。禁止向控制通道提供答案、
判分标准、预设运行号或回传历史。

| op | 唯一附加字段 | 作用 |
| --- | --- | --- |
| start | id | 新建本地用户事件，先保存授权和会话绑定，再提交一次。返回 submitted 与请求映射 |
| collect | request_id | 一次查询。只有原连接代次且未占用的请求可写原会话并确认 |
| read | request_id | 被动重查网关、原用户事件和已确认的助手事件，不追加、不确认 |
| invalidate | request_id | 仅本地测试历史可用。使原线程失效，后续不改投 |
| stop | 无 | 返回 stopped 并关闭客户端和账本。输入结束也会关闭 |

提交映射含 request_id、event_id、history（线程标识）和 host_generation。
读回另含 state、delivery、message_id、run_id、attempts、history_match、history_digest、
ref_sha256 和 evidence_mode。只有独立读回匹配并完成签收后才返回历史摘要。
若存在获准引用，ref_sha256 是重读结果中 ref 原样 UTF-8 字节的 SHA-256 小写十六进制，
只在验收端内存比对，不记录摘要或正文。状态和签收分别判断。失败提示签收仍然是执行失败。
waiting、message、unknown、not_started 均不签收，不补造执行号或子请求。

## 信任和验收边界

- 仅从实时 resolve、result、history 读取授权、受信运行号与参与者可见消息。
  原请求、授权方向、参与者、父消息、会话、审计号、正文与事件均须匹配。
  ACK 只能改变 delivery。根消息 execution 为 unknown，不能作为执行凭证。
  子链由网关核验，本端不请求也不合成隐藏链。普通对端自报不得进入受信 result。
- 本端 `origin.sqlite` 仅存绑定、摘要和占用状态。每条测试线程有独立历史库，
  重读使用新只读连接。首次投递前重新核对授权和结果，以原用户事件原子追加，
  随后再次核对网关，再独立读取用户和助手事件、正文、随机挑战、回复号及代次，
  最后发 confirm。网关不可用、历史缺失或签收不明都不能产生新的确认。
  跨系统提交不具备原子性，崩溃后的预留和占用不自动重试。
- 接入验收应分别启动两端，按各自本地 id 提交。逆序 collect 后比较各自 start 映射，
  重连后用 read 确认原映射和摘要保持一致且 attempts 没有增加。
  另用未收取请求验证重连不补投，用 invalidate 验证失效不改投。
  除本端私有控制消息外，两端只能经网关通信。结束后销毁临时身份、历史和私有目录。
- 默认 `LocalHistory` 是明确标记的 `local_test` 测试历史。原生适配可在可信进程内
  通过 `OriginAgent(home, config, host=...)` 提供 `History`，由宿主完成
  begin、current、read、append，保留原生标识与对外不透明标识的真实映射。
  append 必须按原事件和代次原子校验。read 必须从宿主独立取回原记录。
  控制输入不能选择证据等级。未验证真实宿主、模型或双机收取。

## 明确提交拒绝

仅对已认证 submit 的明确 forbidden 回执，发起端记录本次提交被拒。
start 以及重开后按同一本地 id 的 read 返回 submission=denied、
state=not_started、delivery=not_started，无根号、运行号或会话追加。
回查前仍须核对本地用户事件、设备、会话和当时绑定的授权。
已收到根后拒绝下游委托仍可按原根号查询，与拒绝提交分开。
断线、回执丢失、授权查询失败或普通异常不得推断提交被拒。

## 首次提交回执丢失后的被动回查

保留按 request_id 的原控制接口。新增 `{"op":"read","id":"<本地任务号>"}`，
不要求用户提供事件号、请求号或原文。重开时用同一私有目录和已认证主体、设备、目标。
本地任务号只用来找提交前持久化的绑定，不能补录或修改会话。原始输入以已绑定的用户事件
为准，回查不重新解析可变题件。再次 start 不会替代回查。

1. 检查原事件、会话实例、代次、原始内容摘要和当前授权方向。
   经双向 TLS 调用 bound_mapping，由网关检查认证主体、设备、原事件与连接代次。
2. 将映射的目标、授权及请求号与本地预留、参与者 history 中的原消息交叉核对。
   再查会话和当前原授权，缺根号时仅补齐根号和根消息摘要，保留原连接代次。
   仅靠回查补齐的请求永久禁止主动投递。旧账本首次打开时为此新增 recovered 标志，
   既有成功提交保持原规则。回查不调用 submit、confirm 或宿主追加接口。
3. 找不到可信映射、断线、会话换代、授权撤销或换授时保留未确认。
   未确认不能解释为未提交、可重试或执行失败。不要重建账本或复制旧授权。

| 字段 | 独立含义 |
| --- | --- |
| submission | mapped 说明找到了核对过的原请求，否则 unconfirmed |
| state、execution_verified | 只有实时 result 与历史匹配且有运行凭证才标记执行已核验。单靠原消息或 ACK 不能证明执行 |
| local_history_match | 从本端历史重新读到原助手事件，且关联、正文与随机挑战符合留存凭证及网关历史 |
| delivery、history_match | 只有原流程已签收并再次独立核对通过才为 confirmed、true |

**当前网关边界**　未签收的回复在连接换代后仍要求原代次，不能用新连接重取该执行凭证。
此时可以核对原请求、独立报告已匹配的本地历史，但 execution_verified 和 history_match
均为 false，delivery 为 unconfirmed。不会从已落盘的运行号推断新的执行证明。
如需跨代次核验未签收的执行结果，网关需另提供受原授权、事件及内容绑定约束的只读执行凭证，
不附带回传或签收权限。现有实现依赖可信本地存储，不抵抗多个信任源被协同篡改。

### 本机中断复验记录

从源码根目录，在隔离的 macOS 测试环境运行。要求可用的系统沙盒、已获准的 Python 3.11、
已有离线 uv 缓存、OpenSSL 和完整基线对象。使用临时空白 HOME 与预先指定的离线缓存，
禁止下载。脚本自动生成临时合成身份，结束清理。

```sh
sh tests/origin/check_lost_submit.sh
sh examples/integration/check_split.sh
```

首条命令将固定基线所需代码单独解入临时区，再用同一专属脚本运行基线和候选。
复用标准隔离实验的真实回环 TLS 网关、独立助理和接收进程以及临时虚构输入。
只在专属测试子进程中用 Python 行跟踪暂停真实客户端，不替换传输或返回数据。
发起程序仅收到本地任务号，其余角色的观测只用于验收断言。首响应中断点在应用层
读取前，不能据此推断内核是否已缓冲数据。测试在其他角色已完成处理后终止该进程，
随后以新连接查询两次。最后一个中断点位于助手历史写入并读回之后、发送 confirm 之前。

| 中断点 | 基线按本地号找回 | 候选按本地号找回 | 候选独立读回助手事件 | 回查新增业务写入 |
| --- | --- | --- | --- | --- |
| 提交报文发送前 | 否 | 未确认，无已提交请求 | 否 | 0 |
| 请求已提交，首响应未读 | 否 | 是 | 否 | 0 |
| 原会话已写，尚未确认 | 否 | 是 | 是，未签收 | 0 |

本机 Python 3.11.11、aiohttp 3.14.5 下，三种情况均通过。独立核对网关审计的请求、
启动、回复和签收事件，无新增业务写入。10 项本地错配检查均拒绝，正常签收后重开、
失效、撤销和重授检查通过。标准分进程回归及 31 项发起端测试通过。
原审核附件用替身传输复现了缺口，以上结果来自真实回环网关。
宿主仍为 local_test，无人工转述、模型调用或双机验收。
