# SwarmTrail M1 独立验收复核

2026-12-27，北京时间。按既有双机现场记录、当次执行脚本、对应源码和独立离线验算复核。本文全部事件时刻为 12 月 27 日 UTC。

**结论为六项链路 6/6 PASS。** 在受控双机私网、单个自托管 Gateway、临时身份、虚构资料和离线模型接口范围内，未发现影响这六项的阻塞。真实宿主对应 Ubuntu 的 Codex app-server 与 Mac 的 Pi。提问与批准由脚本驱动，模型响应由本地固定接口提供。此次结论覆盖宿主执行、关联和权限控制，不证明真实用户节省时间、主动复用、模型推理质量或线上运行可靠性。

## 评审依据和范围

- 以主工作区 `docs/milestones.md` 第 40–61 行及 `docs/product.md` 第 17–21、39–57 行为判据。两份标准文件的 SHA-256 分别为 `4436d9629e524d19b733e6ae4a275ba75a63545153cedfaa133b340117c345fc` 和 `90ef195a5a75e7d86103b34ed6f838d3b91a2f80cf1fc49580960957e735649f`。单端探针、P0 留言、回环测试与已存在的验收摘要均不计入六项双机通过证据。
- 实测提交 `7d7cab2b9ecd378debba82bfcfdc60411c3150cb`，评审快照 `4247cd0617c7d2c533d55657e5fd621acad589ba`，分支 `m1/mailbox`。两版只变更 `docs/mailbox.md`、`docs/m1-results.md`、`docs/m1-evidence.json`。独立比对 Git 树全部 234 份文件，逐一与现场目录的 `source/` 快照相符。
- 实测包 `swarmtrail-0.2.0.dev2-py3-none-any.whl`，SHA-256 为 `548c743a62c4faa0a55ba952be12fd603ad7e863e5322ba094e858ad891b2eca`。归档内 47 个运行文件与该版本源码逐字节一致，Ubuntu 收到的 11 个文件均与该包或现场适配器的摘要一致。
- 主场次记录行号对应 `records/m1-final.jsonl`，其 SHA-256 为 `c4af2998b12479b56104ca3b8c838bfd26f66d61a9e359f915efddac50a0d787`。逐行解析共 44 条，与评审提交的 `docs/m1-evidence.json` 下 `m1` 数组逐对象相等。第 41 行为 80 条选取的授权与行为审计，另有 2 条拒读审计。现场目录 289 项、回归快照 193 项、发布证据索引中 23 项摘要复算一致。
- 独立评审未操作远端设备或重跑双机场景。以下结论来自原始记录、具体脚本行为及独立计算。现场原生线程和临时文件已清退，无法从摘要重建其全部字节。摘要一致性和时序相符能发现错配，不提供独立的现场签名。

## 双端、宿主与模型边界

| 设备 | 程序和角色 | 身份、地址与实例 |
| --- | --- | --- |
| Ubuntu，Linux 7.0.0-56-generic x86_64，Python 3.14.4 | Codex CLI 0.179.0 的原生 app-server，发起人 A、C | `a@fixture.invalid` → `tmp-a-c28c57425a`，`c@fixture.invalid` → `tmp-c-c1e651622d`，各自独立的原生线程 |
| 同一 Ubuntu | SwarmTrail 助理 B，运行 Python `assistant.process` | `b@fixture.invalid` → `tmp-b-c491d39260`，同一在场进程处理两人请求 |
| Mac，macOS 27.2.1 arm64，Python 3.11.11 | 自托管 Gateway 0.2.0.dev2 和研究员 D 的 Pi 1.12.0 | `d@fixture.invalid` → `tmp-d-0f4a34b899`，连接代次 1，六次独立 Pi 任务 |

第 1–5 行和 `lab/pair.py` 第 34–87、194–240 行表明两台私网地址不同，SSH 引导核对来源、目的和目标机名，远端生成私钥，Mac 签发，私网监听限定两个 /32 来源。管理通道下发源码、公开证书与用例启动次序，业务由 `lab/remote.py` 第 37–67 行所给的连接及 `lab/transport.py` 的 TLS 客户端执行业务 RPC。Ubuntu 业务进程处于仅回环的 bubblewrap 环境，无桌面客户端依赖。初始化时登记与发证后进入持续工作流，完整 M1 期间只有一次 `private_gateway`，第 42–44 行为整场完成和两端清理。

`lab/origin_host.py` 第 66–119 行调用原生 `CodexHistory`。源码 `codex_history.py` 第 205–233、315–402 行实际启动 `app-server --stdio`、创建持久线程、读回首个问题并在原线程追加一次。重开时对原生 `thread/read` 返回的用户和助理项校验线程、轮次、问题与答案。独立模型接口 `lab/responses_fixture.py` 首轮回问题摘要，次轮仅投影受权结果，未内置本轮虚构决策答案。

Mac 的 `lab/pi_offline.py` 第 47–126 行调用 Pi CLI，并核对工具起止、参数、运行号、会话、工具结果与最终消息。`lab/offline_lookup.mjs` 第 69–96 行的工具实际读取已放行的私有管道并解析快照。驱动器提前计算期望值用于比对，传给 Pi 的是问题和单份资料，返回值取自 Pi 最终消息。工具读取前由 `pi_receiver.py` 第 24–54 行完成启动确认与历史核验。这里验证的是限定快照查询。现场并未让模型自由访问资料目录，也没有调用在线推理服务。

## 六项裁定

### 1 接入 — PASS

第 3–5、41 行给出同一所有者、四项登记、四个不同客户端叶证书及同一 CA 和服务器指纹。四个身份均以 TLS 1.3 连接，初次代次为 1。独立对照 `access/registry.py` 和 `access/server.py` 第 189–218 行的身份、证书、设备和连接代次校验。B 对 A/C/D 的解析结果、三条有效方向授权及主体均相符。D 对 B 从离线到在线的双次断言在 `lab/m1run.py` 第 46–62 行，两次原始返回未分别保存，若断言不成立则不会产生后续建联记录。

### 2 授权 — PASS

B→D 通信授权 `g_a71369fade1f0e23b59f72a2dd5be140` 下，旧留言 `m_35d079b348408913c936146a3645f08f` 于 09:48:17.262481 签收，执行仍为 `unknown`。09:48:17.766553 所有者以 `a_a9c6c54d0e153973fe86e2f90f2c0fea` 单独允许唤醒。旧信 09:48:18.002830 再签收后仍无启动、无答复。新信 `m_3d05fc4ae46839831e63c67bfc5c386d` 于 09:48:18.600700 签收，09:48:18.910450 首次确认启动。第 6–14、41 行以及 `workflow.py` 第 427–492 行支持该顺序。根请求冻结当次唤醒版本，旧授权不被追补。重复签收和 `consume` 均单独识别，未算作启动。

### 3 委托及原会话返回 — PASS

第 6–22、26–39 行有 8 次带唯一标记的提问、8 个不同原生线程摘要及 8 个独立会话别名。6 个实际执行的子请求分别有唯一的 Pi 任务、运行号、工具调用、回复号和原线程确认。逐条重算问题摘要、快照摘要、工具结果摘要、原生显示答案摘要及正例出处摘要。6 个 Pi 任务 UUIDv7 的毫秒时间均落在各自的 `consume` 和 `started` 审计之间。每次确认前重读原线程，关停写入进程后共 22 次只读读取，未启动新线程或回合。留言与撤权用例只有问题、零次追加。正例与三种边界结果对应如下。

| 用例 | 标记与实际资料 | 原会话中的结果 | 宿主查询状态 |
| --- | --- | --- | --- |
| first | design v1 | 甲，初测耗时短，D-01 | read |
| other | testplan v1 | 丙，样本覆盖多，T-07 | read |
| second | design v2 | 乙，复测耗时更短，D-02 | read |
| missing | absent 对 design v2 | 获准范围内的依据不足，无法核实。 | read，未找到对应标记 |
| restricted | review 对 unavailable | 当前授权范围不足，无法核实。 | denied |
| broken | 不完整 JSON | 请求处理失败，未取得可核验的结果。 | failed |

`workflow.py` 第 224–292、328–362 行和 `permissions.py` 第 466–538 行验证冻结的继续委托权、父子授权、限定正文与原回复方向。只有问题及范围进入委托正文，成功结果只含结论及记录标识。三个失败分类分别对应缺标记、资料范围不匹配和解析失败。原生线程为预制提问新建，原问和结果在同一线程内。已有报告长会话、真人交互和自主决策能力尚未实测。

### 4 Gateway 追溯 — PASS

B 是父子两段的共同参与者。由 B 按最终消息号调用一次 Gateway Trace 即取得两段请求、四条消息与四条创建审计，见 `lab/origin_host.py` 第 56–64 行、`assistant.py` 第 7–34 行及 `history.py` 第 32–81 行。对六条链独立逐字段核对 24 个消息号、请求号、会话号、父消息号、授权号、方向、创建时间与审计号，均一致。每段有各自的 Trace ID，子段通过 `parent_request_id` 和 `delegation_id` 关联根段。第 22 行的核查样例如下。

- 最终消息 `m_c5498ffece6621c2b437e682c09f1c11`，Trace `t_c2104f8e8ed384865b544403407ee5a3`。
- 根请求 `r_86c58b8b901e309d48817e5a1dba0440`，子请求 `r_7c351bd3307f35964898b7e72bdc27b5`，D 回复 `m_7e901e2d87a7a20d6f040762dea76318`。
- 每段请求的创建依据为 `grant`，回复依据为 `reply_to`。最终回复初查 `accepted`，原线程确认后复查为 `delivered`。执行结果取子段的 `execution` 和原生回读证据。根段的 `execution` 保持 `unknown`，未从签收推断完成。

完整可见范围限共同参与者 B。未把发起人 A 或 C 直接读取 B→D 的全部私有细节作为通过条件。委托绑定可查，唤醒和撤权另由所有者审计核对。

### 5 隔离与逆序返回 — PASS

第 15–25、41 行可见 09:48:20.086508 A 提交 design 二问，09:48:20.538225 C 提交 testplan。C 的最终答复于 09:48:20.905239 建立，09:48:21.288984 已确认。A 的最终答复于 09:48:22.005280 建立，09:48:22.407931 确认。A 在原线程取得 D-02，C 在另一原线程取得 T-07。两次均只有一次结果追加。

C 使用本人的同一证书和设备，在代次 2 按 A 的根请求号查询会话历史，在代次 3 按 A 的最终消息号查询 Trace。两次返回均只有 `{"error":"not_found"}`，审计 `a_7473b9d6eb67a99c8835a0add1890d6e` 与 `a_24fac175ab45fcc50d42c9cf2bf1a676` 均为 `deny / not_visible`，四个关联字段为空，各次仍能读取 C 自己的历史。`lab/drive.py` 第 97–112 行及 `access/server.py` 第 337–374 行表明查询进入网关，错误帧仅有错误码。限定传输进程没有自行虚构拒绝。当前接口按请求号读取独立会话，按消息号进入 Trace。

### 6 撤权 — PASS

第 38–41 行，09:48:29.897168 所有者撤销 B→D 通信授权，09:48:30.545517 A→B 以全新根号 `r_e5665633f7b5c51fb3ec6fe2059d4566` 仍成功。B 签收后于 09:48:30.585649 尝试委托，在 `a_2a76f4d48e03ebfd920777756cf87186` 被拒。拒绝依据 `delegation_revoked` 关联该新根号、原授权与 D，无子消息号或子请求，原线程无结果追加。

`lab/m1run.py` 第 176–198 行在撤权前后用同一 D 客户端核对空收件箱和同一代次在线身份。汇总保存了一份相同的 `same_device`，无连续心跳流水。其 `received` 计数取网关允许投向 D 的请求数，独立按 D 唯一签收消息号复核也为 7，旧信重复 ACK 去重。撤权前后均为 7，启动数均为 6。该结论针对新请求，未推断运行中任务被停止。

## 价值对照 — 同题改判验证 PASS，真实价值未知

**原场次的局限。** 主场次用第一次回复在 Ubuntu 重建 v1。虽然与源文件 118 字节及摘要完全相符，仍缺少对同一问题单独读取旧副本、原线程作答并计时的证据。首问和二问耗时不能充当上述对照。

**补充场次。** 另行核对一套独立身份和证书下的 48 条双机记录。原始 `trial.jsonl` 的 SHA-256 为 `741b7059c576cc379065de948a5238ed37dbf00f352c2f54a5a8da3223baee3f`。其 wheel、Codex、Pi 及 Node 摘要均与主场次一致。执行脚本仅变更 `drive.py`、`origin_host.py` 和 `m1run.py`。同一套独立验算在补充场次再次核对了六项、80 条筛选审计及两次拒读，核对通过，两端均记录清退成功。

第 15–17 行依次为改判前经隔离管理通道传输一份 v1、Mac 单端写入 v2、Ubuntu 在独立只读挂载的 v1 上用 Codex 原线程作答。第 18–26 行对相同问题发起真实委托，业务进程无法访问该旧副本。问题摘要均为 `b8c5ffd39203cb49e53f57ce6879d367d6e8b1e4b5784a773bb2c61e641a37f4`。两个独立线程分别重开核对。按需查询根号 `r_b2860e13c585b34d45b30ccd2ec24825`，子号 `r_c0975600ac280f8a9b2ccb6689ae6a9d`，最终消息 `m_8dfa5ea1a255d0542754e64ddd3ce2f1`。

| 观察项 | 预先同步副本 | 按需查询 |
| --- | --- | --- |
| 选择、依据、标识 | 甲，初测耗时短，D-01，三项均已过时 | 乙，复测耗时更短，D-02，三项均与最新记录一致 |
| 额外整份复制 | 1 次，118 字节，往返 4.395167 毫秒，未补同步 | 0 次整份跨设备同步，Pi 在资料端读取 121 字节新版 |
| 首次接入 | 复用场地的管理通道，未测独立同步系统冷启动 | 本场从准备到建联共 3.763 秒，不含依赖安装 |
| 提问至原线程可见 | 0.103926024 秒 | 2.822988945 秒，含安排 C 先返回的等待 |
| 批准与人工转述 | 无额外批准和人工转述 | 全场由脚本代表所有者批准唤醒一次，RPC 耗时 3.661292 毫秒，无人工转述 |
| 重试与排错 | 本场无人工重试或排错，未计开发期排错 | 本场无人工重试或排错，未计开发期排错 |

计时从发起问答到原线程内容可见，未包含首次启动宿主和事后只读重开。整场 19.661 秒，另含其他用例与验证。单次实验说明副本过时会改变结果，额外等待与逆序调度相互影响，不能据此估计一般延迟或实际净收益。真实需求、使用率、用户自主诊断与复用均待观察。

## 复核方法和后续限制

1. 对照两个提交的文件差异，把 wheel 中的 `swarmtrail/` 文件与实测版本 `src/` 逐字节比较。将 `source_match.digests` 中业务文件与包内文件比对，其他文件与相应场次的适配器比对。现场日志按行解析 JSON，拒绝重复键。
2. 按 `case` 配对 `submitted`、`pi_read` 和 `codex_readback`。用 `request_id` 对齐根请求，用 `delegation.child` 定位子请求，用 `run` 和 `reply_id` 核对研究员返回。对 `relay.chain` 中每条消息，用审计号关联创建事件，逐项核对发送方、接收方、请求、会话、父消息、授权和时间。在最终消息号上再检查原生回复事件及唯一签收。
3. 用 `UTF-8`、键排序、紧凑 JSON 复算问题及原生显示内容摘要。按虚构记录原始字段顺序重建紧凑快照，核对版本和 SHA-256。工具的 `result_tag` 按 `json.dumps(body, sort_keys=True)` 的默认编码计算。负例分别核对宿主结果与原会话的固定中文提示。
4. 按审计时间分割撤权前后，统计面向 D 的获准请求、D 签收的唯一消息号和以 D 为主体的启动事件。另在私有临时目录用虚构资料调用原版本的纯函数，验证旧版、新版、无依据和范围不足，并确认多余输入、错线程、错回复绑定、旧结论、旧出处和串答均被拒绝。这些离线反例只补充代码核对。
5. 公开源码中的主场次证据可用下列只读示例抽查。完整复核还需对应两场的原始记录、执行脚本和实测构建物。复核未据此扩大到断线重试、并发故障、终止既有任务、生产部署或正式发版。M1 范围内无剩余验收阻塞。

```sh
python3 -ISB - <<'PY'
from pathlib import Path
import json

records = json.loads(Path("docs/m1-evidence.json").read_bytes())["m1"]
events, = [r["events"] for r in records if r.get("step") == "authorizations"]
by_id = {e["audit_id"]: e for e in events}
assert len(events) == len(by_id) == 80
for row in records:
    if row.get("step") != "codex_readback" or not row["relay"]:
        continue
    trace = row["relay"]["chain"]
    root, child = trace["requests"]
    assert root["request_id"] == child["parent_request_id"] == row["receipt"]["request_id"]
    assert row["native"]["reply_id"] == row["after_ack"]["message_id"] == trace["messages"][1]["message_id"]
    for m, a in zip(trace["messages"], trace["authorizations"], strict=True):
        event = by_id[m["audit_id"]]
        assert all(event[k] == a[k] == m[k] for k in ("message_id", "request_id", "grant_id", "audit_id"))
        assert event["basis"] == a["basis"] and event["outcome"] == "allow"
    print(row["case"], trace["trace_id"], row["original"])
PY
```
