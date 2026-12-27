# 发起端 Codex History 交接

只把 `src/swarmtrail/codex_history.py` 加入发起端安装清单，依赖同版
`swarmtrail.origin` 和 Python 3.11+ 标准库。保留集成人的包内资源清单。
本增量不带模型服务、接收端、网关、测试样例或试验包。无需新增常驻进程。

## 边界与调用

由受信启动方在专用 Linux 隔离中提供经核验的 Codex CLI 0.179.0 绝对路径、
仅在该命名空间内有效的已分配回环端口和本次模型接口的短期环境值。
不得由用户参数、业务消息或地址解析结果配置。端口范围为 1024 到 65535。
启动方须在系统级限制本角色只能使用其专用业务 Unix 流及获准本机模型接口，
阻断外联、其他服务、工具执行和个人目录，隔离传输角色、私钥、管理口及其他
角色的文件。Python 接口不能提供这种系统隔离。缺少约束时禁止启动。

home 是该发起主体、设备及本次隔离环境独占的目录 Path，首次为空、权限
0700、掩码 077。后续保持原挂载及所有者。单进程串行调用，打开期排他。
启动方负责核实 BusinessClient.identity 和操作批准。仅在得到本次 ask
批准后使用写入模式。每次 view 重新取得只读批准，传 read_only=True，
不允许模型接口提供任何新响应。不得让终端用户直接调用宿主或查看绑定库。

```python
from swarmtrail.codex_history import CodexHistory

with CodexHistory(home, binary=binary, model_port=model_port,
                  model_token=model_token, read_only=read_only) as host:
    run_approved_operation(host)
```

其中 run_approved_operation 表示集成人的调用位置。把 host 传给同一授权
范围的 OriginAgent。启动方在内存中注入模型参数，禁止从命令行、个人配置、
业务文件或日志取值。子进程仅获新建空白环境目录、白名单系统变量和本次
模型环境值。模型目标限定为 IPv4 回环。关闭继承描述符，使用独立 stdio。
临时配置独占创建，关闭时删除。每次关闭结束 app-server 并释放数据库及锁。
即使只读也需允许宿主自身的临时运行文件，绑定库只读，宿主业务接口只读。
异常须停止并由外层核实进程组退出和回收整套隔离临时目录，禁止补发。

## 接口和校验

* begin(actor, device, payload) 返回原生读回后的用户 Turn。actor 和 device
  只来自已认证身份。payload 恰含 question 和 scope。每次新建独立持久
  thread 并等待对应 turn/completed。禁止指定旧线程或回退到最近会话。
* current(thread) 返回活动 Session 或 None。这里 thread 是原生线程和首轮
  标识与本地身份、打开实例绑定的别名。每个新会话代次从 1 开始，失效后
  永不复用。运行模块不提供停用接口。失效绑定仅由离线契约测试在临时库中构造，
  读写模式均拒绝向失效目标投递。
* read(session, event) 返回指定原生 Turn 或 None。snapshot(session) 从
  thread/read(includeTurns=true) 核对完整记录，返回原问题和范围以及可选的
  choice 与 ref 或 reason。两者只可在新获准的原任务范围内调用。失效时
  snapshot 拒绝，read 无内容。绑定库没有问题或结果正文，不能替代原生读取。
* append(original, reply, nonce, body) 返回第二轮事件别名。仅由上层复核
  当前授权、方向、原事件和真实网关结果后调用。只接受本次打开期新建的
  活动线程。写前重读首轮，持久登记唯一回执及摘要后才发起回合。任何
  不确定写入保持占用。重开可核对已完成记录，禁止续投旧任务。
* 非预期、缺证或异常按未确认处理。禁止向用户展示原始异常。stats() 只有
  本次打开期的 threads_started、turns_started 和 thread_reads。模式为
  codex_native_local_provider，模型调用数由独立接口另计。

## 受控接口与验收

沿用原试验的 Responses 流契约和 local-fixture 模型名。规范 JSON 用
`json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))`。
第一轮用户项为原问题与范围，助手项仅有 received 字段，值为用户项 UTF-8
文本的 SHA-256 小写十六进制。第二轮用户项为适配器注入的 authorized_result
与 binding，后者是规范 JSON 数组 [reply, nonce] 的同类摘要。助手实际可见项
必须等于规范编码的授权结果。上层负责在入参前裁剪错误正文。模型接口由运维
隔离提供，不得预置回答或读取其他角色资料。

由指定运维在同版安装件用两条不同提问按授权逐条验证。对每条核对原用户
项、注入项、可见结论及出处。完整退出后同 home 每次新开只读进程，按原
Session 各取一次 snapshot，重复两次，检查每次 thread_reads 为 2、
threads_started 和 turns_started 为 0，模型请求总数不增长。分别验证失效、
无授权与中断时无新增写入。仅报告计数和布尔匹配结果。原生持久化、
真实网关及操作批准需现场独立取证。

## Mac 离线复跑

在独立候选根目录，PYTHON 指向已授权的解释器。下式只运行独立契约测试。

```sh
env -i TMPDIR="$PWD" "$PYTHON" -ISB -W error::ResourceWarning -c 'import sys,unittest;sys.path[:0]=["src","tests"];import test_codex_history;unittest.main(module=test_codex_history)'
```

本次 Python 3.14.6 共 10 项通过。使用随机合成协议记录和替代 RPC 边界，
验证真实适配逻辑及临时绑定库。未启动宿主、模型、网关或其他设备。
不据此声称真实会话收取或跨机验收。
