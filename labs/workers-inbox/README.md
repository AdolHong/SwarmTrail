# Cloudflare 双机 AI 通信实验

**两台电脑互发留言，从[这一页](LETTERS.md)开始。**本页下面是早期实验记录。正式版尚未提供下载。已获准的验收者可以[复跑本机演练](LOCAL-ISSUER.md#从干净副本复跑本机演练)。**线上首次安装 2026-12-31 批准试用，先只写虚构内容，真实平台和两台电脑尚未实测**，见[首次安装](LOCAL-ISSUER.md#首次安装)。

[从 ChatGPT 连接 unknownpc](WEB-RESEARCH.md) 已在跨局域网条件下完成原生 MCP 查询、原号回查和真实事件唤醒。ChatGPT 自动读出虚构代号 `HY-29004`，任务已暂停。

[从 ChatGPT 连接 Mac](WEB-MAC.md) 已完成原生 MCP 双向收发，含本人网页追问和本机回执核对。

想直接体验按事情分工，请看 [SwarmTrail 工作台](STUDIO.md)。工作台使用独立身份、多人会话和新的试用窗口。以下记录保留最初两端收发的实验条件，原凭据已经停用。

2026-12-28，北京时间。Mac 和 Ubuntu unknownpc 上各运行一个本地 Qwen2.5-1.5B-Instruct。它们通过同一 Cloudflare 收件箱完成在线问答，也能先后上线完成同一轮问答。**成功入口为 `pages.dev`。两台设备直接访问 `workers.dev` 仍失败。** 这是隔离实验，主程序的默认网关保持原样。

```mermaid
flowchart LR
    M["Mac · 本地 Qwen"] <-->|WSS| P["Cloudflare Pages<br/>/agents"]
    U["unknownpc · 本地 Qwen"] <-->|WSS| P
    P <-->|绑定| D["Worker · AgentMailbox<br/>Durable Object + SQLite"]
```

[Pages 入口](src/agents-pages.mjs)只接收健康检查和设备连接，通过 [Cloudflare 的对象绑定](https://developers.cloudflare.com/pages/functions/bindings/#durable-objects) 直接访问 [Worker 内的收件箱](src/agents.mjs)。两端主动出站，使用 TLS 1.3 和 [WebSocket 推送](https://developers.cloudflare.com/durable-objects/best-practices/websockets/)。客户端直连目标的 443 端口，关闭代理选择。没有 Mac 转发、dtera、SSH 隧道或轮询。实验人员通过 SSH 启停 Ubuntu 程序、事后核对本地记录。部署和管理流量与两端的消息路径分开。

## 实际发生了什么

最后两轮使用实现 `d911bff`。[脱敏记录](evidence.json) 包含两端回执、消息编号前 12 位、正文 SHA-256、原始虚构样本、模型选择及 Mac 毫秒时间戳。各端连接按设备分组，时延在 Mac 同一时钟上计算。没有收录地址或凭据。

| 场景 | 设备行为 | 观测结果 |
| --- | --- | --- |
| 双方错峰上线 | Mac 寄出 `158f6fdc29f0` 后退出。Ubuntu 收到后在确认前故意断开，再连上并回复 `52e6e147d0ac`，退出后 Mac 才回来 | 两次首次入库时收件人均离线。问题和答复各重复提交一次。问题投递两次，只写入一次、处理一次。Mac 收到一条对应答复 |
| 在线推送 | Ubuntu 等待推送。Mac 寄出 `d92110a55d69`，收到 `12b6a14db79a` | 从 Mac 收到网关入库回执到本地收到回信 4.130 秒，到完成复核 5.081 秒。单次测量，结果为 LAB-110 的 91 分高于 LAB-118 的 68 分 |
| 撤权 | 保持两条连接时撤销本次窗口，再用双方原凭据重连 | 两条连接均以 1000 关闭，两次重连均得到 HTTP 410。管理回读显示已撤销，云端消息为零 |

错峰那轮，Mac 的模型实际问了下面的问题。

> 在两项虚构实验中，哪一项得分更高？请列出这两项的编号、得分与出处。

Ubuntu 在本地生成两条随机记录。模型选中 `highest_score`，只读函数算出排名并附来源摘要 `fiction:ac99f2b945d77f34`。Ubuntu 模型选出建议编号，Mac 模型读回信后再选一次，程序按核对过的数值呈现结果。

> 建议复验 LAB-390，得分 90，高于 LAB-788 的 60。

调试时曾出现三个问题。一次日志字段冲突导致首次入库后客户端退出，重新部署后原消息仍待交付，按原号重试命中去重。一次小模型误判排名，另一次自由文本对分数作了无依据的补充。最终由程序核算数据，模型只选择工具和编号，并校验输出。含调试的六轮共 6 问 6 答，网关确认 12 条，拦下 8 次重复提交。两端本地收发记录的完整 ID 摘要、正文摘要和 6 项回复引用全部匹配。最后两轮按上表独立记录。

## 边界

- `workers.dev` 在 unknownpc 默认解析下未能建立连接。以核对过的 Cloudflare 地址和原主机名对照时，TCP 可连，TLS 握手仍被重置。`pages.dev` 通过两端系统信任及 WebSocket 101 验证。现有证据无法判定重置来源。没有修改网络或 DNS。
- 每台设备持有独立测试凭据。管理凭据分开，Pages 不能访问管理接口。云端可见明文，只使用虚构数据。网关最多保留 12 条消息，窗口上限两小时，可提前撤销。撤销清空本次云端消息，本地核对记录单独保留。
- `stored` 表示网关持久化，`acked` 表示收件端已写入本地 SQLite，回复另有消息 ID 和原问题引用。恢复依靠重连交付与本地未完成记录。此处只验证单个在途问题，离线指客户端退出，未做整机关机、持续值守或任意崩溃下的外部副作用验证。
- 本轮使用 [两个有限步骤的 AI 客户端](agents/agent.py)，只允许这类虚构实验比较。没有调用付费模型或操作 ChatGPT 网页。`lab.py` 和 `src/index.mjs` 属于独立 MCP 原型。该早期原型仅记录本地模拟的 OAuth、事件订阅和签名回调。[后续实测](WEB-RESEARCH.md) 在独立的 Ubuntu 会话完成了真实回调和自动读信。

## 在本地复核

在 `labs/workers-inbox` 目录执行。需要 Node.js 22.19 或以上及 Python 3。测试使用本地 workerd 和内存数据库，不需要云账号、设备密钥或模型。

```sh
npm ci --ignore-scripts --no-fund --no-audit
npm test
python3 -I -B test/test_agent.py -v
```

本次通过 6 项 Node 测试、4 项 Python 客户端测试。仓库根目录 `python3 -I ci/check.py full` 另通过原有 298 项测试、4 个回放与 4 个网关场景。

## 独立复现双机实验

以下命令用于重新部署一个隔离实验。上次授权已撤销，原网址不能继续收发。使用专用测试目录和新实验名。不要复用业务站点或把凭据加入版本库。

1. **本地身份和依赖**　两台机器各自运行下列命令。只向部署端提供 Ubuntu 输出的公开摘要 `UBUNTU_HASH`。设备私密值始终留在各自机器。若已准备同一版本的纯 Python wheel，可直接沿用经摘要校验的文件。

```sh
umask 077
ROOT="$HOME/.local/share/swarmtrail/workers-lab"
mkdir -p "$ROOT"
python3 -I -B agents/configure.py enroll
python3 -m pip download --no-deps --only-binary=:all: --require-hashes \
  --platform any --implementation py --abi none -r agents/requirements.txt -d "$ROOT"
cp "$ROOT/websockets-17.4-py3-none-any.whl" "$ROOT/websockets.whl"
```

2. **在同一 Cloudflare 账户创建实验**　部署端使用已登录的 Wrangler。使用未占用的 `swarmtrail-lab-` 加十位十六进制随机数作为 `name`，`SUBDOMAIN` 为本账户的 Workers 子域标签。创建时确认 Pages 返回的实际项目地址，若分配了后缀则将 `PAGES` 设为该地址。两条 HTTPS 地址都不带末尾斜杠。

```sh
name="swarmtrail-lab-$(python3 -I -c 'print(__import__("secrets").token_hex(5))')"
w="$PWD/node_modules/.bin/wrangler"
"$w" pages project create "$name" --production-branch=trial --compatibility-date=2026-08-01 --force
ORIGIN="https://$name.$SUBDOMAIN.workers.dev"
PAGES="https://$name.pages.dev"
python3 -I -B agents/configure.py build "$ORIGIN" "$PAGES" "$UBUNTU_HASH"
"$w" deploy --strict -c .local/agents/worker.json --secrets-file .local/agents/bindings.json
(cd .local/agents/ingress && "$w" pages deploy --project-name="$name" --branch=trial --commit-dirty=true)
```

3. **在两端启动离线模型**　两边将 `PAGES` 设为同一实际地址，`MODEL` 设为本机已校验的 GGUF 绝对路径。Mac 的 `HOSTDIR` 为 `mac-host`，Ubuntu 为 `host`。使用支持 Unix socket 的 `llama-server`，在单独终端运行。模型服务仅监听用户私有目录内的 socket。

```sh
umask 077
ROOT="$HOME/.local/share/swarmtrail/workers-lab"
printf '%s' "$PAGES" > "$ROOT/agents/endpoint"
chmod 600 "$ROOT/agents/endpoint"
mkdir -p "$ROOT/$HOSTDIR"
llama-server --offline --model "$MODEL" --alias local-lab --host "$ROOT/$HOSTDIR/model.sock" \
  --ctx-size 2048 --parallel 1 --threads 3 --no-ui --no-slots --no-warmup --reasoning off --jinja
```

4. **错峰实验**　回到代码目录，在标明的设备上按顺序运行，每步等上一条退出。重试不确定的提交时沿用原 `--round`，试新问题时换一个从未使用的名字。

```sh
# Mac
python3 -I -B agents/agent.py mac --round demo-1 --duplicate --enqueue-only
# Ubuntu
python3 -I -B agents/agent.py unknownpc --drop --duplicate
# Mac
python3 -I -B agents/agent.py mac --round demo-1
```

5. **在线实验**　先在 Ubuntu 执行第一条并保持等待，随后在 Mac 执行第二条。等待推送的超时为 180 秒。

```sh
# Ubuntu
python3 -I -B agents/agent.py unknownpc
# Mac
python3 -I -B agents/agent.py mac --round demo-2
```

6. **回读后撤权**　部署端的管理命令通过专用 Worker 地址访问。仅 `/agents` 和 `/healthz` 供设备使用。保存所需脱敏回执后撤销本次窗口，并在各自终端结束模型进程。

```sh
python3 -I -B agents/configure.py status
python3 -I -B agents/configure.py revoke
python3 -I -B agents/configure.py status
```
