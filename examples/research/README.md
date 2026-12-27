# M2.1 · 有出处的实验查询（0.2.1.dev1）

在已开窗的设备上，先问“昨晚的实验结果和依据是什么？”，记下提交号。输入 `?原号` 回查，`+原号 这次的 loss 是多少？` 用新号追问。网络中断先查原号。同一授权内，同号同内容只受理一次，异内容拒绝。终端与浏览器身份分开，撤权后重开不继承旧号。

模型只能选择按日期、按实验编号、复核上次证据或拒绝。记录读取器只打开设备目录中的 `nightly.jsonl`，核对行号、原始行 SHA-256、实验编号、指标、事实和建议。无匹配记录为 `no_result`，资料不可核实为 `unknown`，越界为 `refused`。已受理和查找中需要稍后再查。仅收录获准公开给提问者的虚构数据，勿放入私人资料。日期按北京时间解释，单次最多返回六条记录。

## 复现

在仓库根目录按 [CI 说明](../../docs/ci.md) 准备离线依赖。已有 Python 3.11 和项目依赖时可以单跑组件测试。

```sh
PYTHONPATH=src python3 -m unittest discover -s tests/research
python3 -I ci/check.py full
```

真实联调另需一台已授权设备、一个独立网关和可信 HTTPS。以下变量均指隔离目录。先安装当前版本，在网关准备两端互信的 `cert.pem`、`key.pem`、`peer.pem`，设备保留自己的私钥。反向代理只转发两种受保护资源发现路径、授权服务器发现、`/authorize`、`/token`、`/mcp`、`/research-device`，保留 Host，关闭访问日志。管理只在网关本地执行，公开端口仅 443。

```sh
umask 077
swarmtrail-research --home "$G" init
swarmtrail-research --home "$G" grant console --submit --hours 1
swarmtrail-research --home "$G" serve --issuer "$ISSUER" --behind-proxy
```

`ISSUER` 是证书覆盖的 HTTPS 根地址，无尾斜杠。回环上保留私有 mTLS 通道，直连设备从原 443 主动取件，另用 32 字节一次生成的随机密钥签名，请求绑定端点、正文、时间和一次性随机数。通过可信管理通道把同一密钥写入设备的 `device.key`（0600），并在网关通过标准输入交给 `swarmtrail-research --home "$G" enable-device --hours 1`。设备的 `gateway-ip` 仅含证书对应的 IPv4 地址。新建私有目录后在设备运行以下命令，已安装的 llama.cpp 应支持离线模式和 Unix socket。只用新的空目录生成示例。

```sh
umask 077
python3 examples/research/fixture.py > "$DEVICE/nightly.jsonl"
llama-server --host "$DEVICE/model.sock" --offline --no-webui --no-agent --no-slots --no-mmproj --no-cache-prompt --log-disable -m "$MODEL" -c 2048 -t 3 -np 1
# 另一终端
python3 -m swarmtrail.research.device --home "$DEVICE" --direct
```

在已授权终端将 `$ISSUER/mcp` 完整地址放在私有的 `$ENDPOINT` 文件内，运行 `python3 examples/research/probe.py --endpoint-file "$ENDPOINT"`。在网关管理终端运行 `swarmtrail-research --home "$G" approve console`，输入刚才显示的配对编号，回到客户端按回车。令牌仅在内存中，最长一小时。管理端运行 `swarmtrail-research --home "$G" pause` 撤销两个身份及设备权限，另在设备停止这两个进程并删除本次设备密钥。重新使用时重建授权和设备密钥。

### ChatGPT 可选接入

1. 在私人插件中填完整 MCP URL，选择 OAuth、预登记 public client `swarmtrail-chatgpt`、none、PKCE S256，作用域 `research.read research.submit`。资源为完整 MCP URL，issuer 为同源根，授权与令牌端点分别为 `/authorize`、`/token`。无动态注册。
2. 从本人插件管理页面逐字核对回调，在网关执行 `swarmtrail-research --home "$G" set-redirect < "$PRIVATE_REDIRECT"`。私有文件只含该 URI。更换回调会撤销原浏览器授权，再运行 `swarmtrail-research --home "$G" grant browser --submit --hours 1`。
3. 本人发起连接，在管理端运行 `swarmtrail-research --home "$G" approve browser` 并输入该页面五分钟配对编号，然后在原页确认。仅在换票和工具调用都成功后才算接通。用 `revoke browser` 单独撤权，并在插件设置断开。重新配对前先确认仍有有效授权窗口。

## 范围与实测记录

沿用 M1 的监听边界、文件权限检查、严格 JSON 解析、设备证书校验和按号回查原则。M2.1 独立的 SQLite 授权与任务表只服务一个实验目标，新增 MCP、OAuth、设备主动取件和模型只读查证。原有邮箱、CLI 和私网委托仍走 M1。网关会暂存问题和结果，过期或撤权清除，历史事件仅含时间、事件和可选摘要。

2026-12-27，macOS → 正式 HTTPS 网关 → Linux 设备，llama.cpp b13729 + Qwen2.5-1.5B-Instruct Q4_K_M 离线。以下为虚构测试，不含本人会话。

| 检查 | 预期与实测 |
| --- | --- |
| 昨晚、原号查回、临时追问 loss | `by_date` 选中第 2 行 LAB-042，score 0.81。原号一致，`follow_up` 复核同一条记录，loss 0.44 |
| 前天和按编号查 | 第 1 行 LAB-041，loss 0.51。按 LAB-042 编号查回第 2 行 |
| 缺失、越界 | recall 未知，删除或启动实验被拒绝。指定无记录日期初次被模型误选，校验拒用错误证据，调整提示后复测为无匹配 |
| 授权 | 无凭据、撤权后和重开后用旧令牌列工具均为 401。重开后新令牌可问可查 |
| 本地离线回归 | 262 项测试，另有 4 个回放和 4 个网关场景通过 |
| ChatGPT | 私人插件已安装，浏览器配对确认返回 303。多次未见对应换票请求到达网关应用，连接未确认，无法归因到客户端或网络。本人独立首问、临时追问、七天观察及连续 24 小时运行均未验证 |
