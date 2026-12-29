# 两台电脑第一次互发留言

**指南版本 6**（2026 年 12 月 29 日），适用于和本文件同一份的源码。这是实验版，不在 `main` 或 `m1/verified` 里。

全程复制命令，不用写代码，也不用懂协议。Mac 和 Ubuntu 会通过**你自己的 Cloudflare 账户**联系，分两段完成：

1. [互发第一条留言](#互发第一条留言)，不需要模型，也不会让任何 AI 开始工作。
2. [拿到第一份查证结果](#拿到第一份查证结果)，Ubuntu 上的 AI 查一批虚构记录，你按原编号取回结果并核对来源。需要另下约 1.1 GB 的模型。

> **只写虚构内容。** 这是限时试验。留言没有端到端加密。Cloudflare、能管理该账户的人，以及持有窗口管理密钥的 Mac（三端时是 A），都能看到所有会话的正文。

## 开始前

| 需要 | 说明 |
| --- | --- |
| 一台 Mac | Python 3.11 以上、[Node.js](https://nodejs.org/) 22.19 以上。用 `python3 --version` 和 `node --version` 查看 |
| 一台 Ubuntu | Python 3.11 以上。Ubuntu 24.04 自带的版本够用，22.04 自带的 3.10 不够。第二段还要求 x86-64 处理器和约 2 GB 空闲磁盘 |
| 一个 Cloudflare 账户 | 邮箱已验证。在控制台打开过一次 [Workers 和 Pages](https://dash.cloudflare.com/?to=/:account/workers-and-pages) |
| 传一个小文件的办法 | U 盘或你信得过的传输方式。两台电脑不必在同一网络，也不需要 SSH |

**下载源码**　固定下载地址是 [pairing-6.zip](https://github.com/AdolHong/SwarmTrail/archive/refs/heads/pairing-6.zip)，末尾的数字就是指南版本。打不开说明这一版还没有发布，请不要改用其他分支。在 Mac 上解压，里面应有 `labs/workers-inbox/PAIRING.md`。

只有 Mac 需要下载源码。Ubuntu 用的文件会由 Mac 生成。**网关、Mac 和 Ubuntu 三部分必须用同一版本，并且先更新网关。** 按本指南操作时顺序是对的：Mac 用这份源码导出配对包，第 4 步先更新网关，Ubuntu 再上线。

换了新版本，先在旧窗口执行 `./trail stop`，再从第 2 步重新导出和配对，不要混用旧的解压目录。

**提前下载模型，可选**　想做第二段，可以现在就在 Ubuntu 上开始[下载模型](#拿到第一份查证结果)，不影响前面的步骤。

**费用**　SwarmTrail 不收费，用量计入你的 Cloudflare 账户。Workers 免费方案每天有 100,000 次请求，本试验用到的 Durable Objects 每天另有 100,000 次请求和 13,000 GB-s 时长，超出后请求会报错（[Workers 价格](https://developers.cloudflare.com/workers/platform/pricing/)、[Durable Objects 价格](https://developers.cloudflare.com/durable-objects/platform/pricing/)，2026 年 12 月 29 日查阅）。按该页 128 MB 的计费口径，**一个对象连续运行一小时**估算约 450 GB-s。这是在上述假设下的单个对象估算，不是总用量的上限。多次开窗、同时运行的其他对象和请求数都另计，以控制台为准。已开付费方案的账户，超出包含额度会计费。

**谁能看到什么**

| 位置 | 保存的内容 | 何时清除 |
| --- | --- | --- |
| 你的 Cloudflare 账户 | 窗口内的留言明文、签收时间、每台设备密钥的摘要 | 执行 `./trail stop` 时清空业务记录。Cloudflare 提供把这类数据库[恢复到过去 30 天内某一时刻](https://developers.cloudflare.com/durable-objects/api/sqlite-storage-api/#pitr-point-in-time-recovery-api)的接口，所以不能当作立即彻底销毁 |
| 每台电脑 | 自己的设备密钥、收到的留言、日志 | 密钥在停用时删除，其余留到你手动删除 |
| SwarmTrail 项目方 | 无。没有官方账号或中转服务器 | 不适用 |

## 连接两台电脑

每一步标明了在哪台电脑上做。

**1. Mac · 准备**　打开「终端」，进入源码里的 `labs/workers-inbox` 目录，然后执行：

```sh
npm ci --ignore-scripts --no-fund --no-audit
node_modules/.bin/wrangler login
./trail pair setup
```

第二条会打开浏览器，请登录并同意。第三条会说明将新建什么，输入 `yes` 才继续。看到一行以 `{"name":"swarmtrail-lab-` 开头的结果，说明网关已建好，此时它对所有人都是关闭的。以后不用重做这一步。

**这一步会写入什么**　只新建两样东西：一个 Pages 项目和一个 Worker，名称相同，都以 `swarmtrail-lab-` 开头。Worker 自带一个数据存储。不会注册域名，不会改动其他项目。

它们会记在这台 Mac 的 `~/.local/share/swarmtrail/workers-lab/gateway.json` 里，请不要改动或用旧备份覆盖。以后每次部署前，程序都会核对账户、项目、线上版本和数据存储，对不上就停下。

这台 Mac 以前用过 SwarmTrail 的，先看[已有旧网关的 Mac](#已有旧网关的-mac)。

**2. Mac · 导出配对包**　下面的命令会开出 60 分钟的窗口，从这时开始计时。

```sh
./trail pair export --ubuntu-model --minutes 60
```

这样导出后，Ubuntu 没装模型时只收发留言，装好后重启就能查证，不用重新配对。确定不做第二段，把 `--ubuntu-model` 换成 `--letters`。

把结果里 `file` 指向的 `studio-device.zip` 传到 Ubuntu，并记下 `sha256` 后面的字符。

**3. Ubuntu · 登记这台设备**　把文件放进一个新建的空目录，在该目录打开终端：

```sh
umask 077
sha256sum studio-device.zip
python3 -I -m zipfile -e studio-device.zip .
python3 -I -B trail pair join
```

第二条的结果要和 Mac 上的 `sha256` 完全一致，不一致就停下重传。最后一条会输出一整行回执，把它原样发回 Mac。回执里没有密钥，但不要公开。

**4. Mac · 批准并开启**

```sh
./trail pair deploy
```

粘贴那一整行回执。**这一步会覆盖第 1 步那个 Worker 和 Pages 项目的线上版本，不碰其他项目。按下回车就会立即部署并开启窗口，没有第二次确认。** 只批准你自己刚登记的设备。

- **有时限**　配对包和回执只在第 2 步开出的窗口内有效，到期作废，要从第 2 步重来。
- **可以重试，但只认同一份回执**　部署中断或没看到结果，就用原来那份回执重做本步。程序会先核对云端，已经生效的不会再部署一次。查不到结果时会停在 `deploy_unknown`，不会自动重发，因为查不到不等于没有部署。换一份回执会被拒绝。
- **按回车前想放弃**　按 Ctrl+C，此时没有部署任何东西。再到 Ubuntu 的解压目录执行 `python3 -I -B trail pair retire`。它会说明没有证实窗口停用，输入 `yes` 才删除刚生成的密钥。
- **按回车后想放弃**　在 Mac 执行 `./trail stop`，看到「窗口已关闭」为止。

**5. Ubuntu · 上线**

```sh
python3 -I -B trail pair start
```

**6. Mac · 确认**　执行 `./trail status`，应看到 Atlas、Quill（Ubuntu）和 Iris、Pico（Mac）都在线。

## 互发第一条留言

连上只表示认识这台设备。能不能收信、发信、干活，要分别批准。

**Mac 发给 Ubuntu**　先建一个有两位成员的会话：Ubuntu 上的 Atlas 和 Mac 上的 Iris，现在都只能收信。再发一条：

```sh
./trail new 首次留言 --with atlas=listen,iris=listen
./trail say "你好，这里是 Mac" -r 首次留言
```

在 Ubuntu 上查看，应看到同一句话：

```sh
python3 -I -B trail pair inbox
```

**Ubuntu 发给 Mac**　留言只投递给会话里的其他成员，所以会话中必须有 Mac 上的成员，这里是 Iris。先在 Mac 上核对成员，再批准 Atlas 在这个会话里主动留言：

```sh
./trail rooms
./trail member 首次留言 atlas advice --publish
```

第一条应显示「首次留言」有 `atlas、iris` 两位。第二条只给 Atlas 发言的权利，不能让别人干活。Iris 只需能收信。然后到 Ubuntu 上发：

```sh
python3 -I -B trail pair say "收到，这里是 Ubuntu" -r 首次留言
```

屏幕会列出会话、收件人数、收件人和原文。核对是「1 位：Iris」后输入 `yes` 发送。**直接回车就是返回，什么都不会提交。** 会话里没有其他能收信的成员时，程序会说明并拒绝，不保存也不发送。设备看不到对方是否被暂停，若发出后才发现没有人能收，程序会写明「没有投递给任何设备」。

命令一开始，屏幕会先显示「本次编号」和首次保存时间，这就是操作编号，已经存在 Ubuntu 上。忘了记，就在 Ubuntu 上执行 `python3 -I -B trail pair pending` 找回。直接回车返回时，这个编号会一并删除。发出后的结果里，`key` 是同一个操作编号，`id` 是留言编号。回到 Mac，用留言编号确认 Iris 真的收到了：

```sh
./trail trace 留言编号
```

看到 `iris` 一行写着「已签收」，以及「仅留言 · 0 个任务」，才算完成。`./trail history 首次留言` 里有这句话，只说明网关存下了，不等于对方收到。

| 编号 | 用来做什么 |
| --- | --- |
| 操作编号，`key` | 只在当前窗口有效。没看到结果时先查，再用原文和原编号提交，不会重复。**在哪台设备发的，就在哪台找**：Ubuntu 上用 `python3 -I -B trail pair pending`，Mac 上用 `./trail pending`，后者不列出 Ubuntu 发的留言。关闭窗口并重新配对后，旧编号无效，先核对再决定是否新发 |
| 留言编号，`id` | 用 `./trail trace` 查这条留言到了哪里 |
| 签收 | 对方设备已保存。只有它能证明送达 |

## 拿到第一份查证结果

这一段让 Ubuntu 上的 Atlas 用本地模型查一批自动生成的虚构实验记录。Mac 不用装模型。

**费用和时间单独算**　模型和推理程序都免费，在你的 Ubuntu 上运行，不产生 Cloudflare 或 AI 服务的费用。要下载约 1.1 GB。按 100 Mbps 的网速约需 2 分钟，按 20 Mbps 约需 8 分钟。只需下载一次。

**1. Ubuntu · 下载并核对**　在任意目录打开终端：

```sh
umask 077
mkdir -p ~/swarmtrail-model/llama && cd ~/swarmtrail-model
curl -fL -o model.gguf https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf
curl -fL -o llama.tar.gz https://github.com/ggml-org/llama.cpp/releases/download/b13368/llama-b13368-bin-ubuntu-x64.tar.gz
echo "6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e  model.gguf
20bc773e5520fd593df1cd7f51d9845f4b7e565296fbda940db739727358ba83  llama.tar.gz" | sha256sum -c
```

最后应显示两个文件都是 `OK` 或「成功」。不是就删掉那个文件重新下载。文件来自 [Qwen 官方模型页](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF)和 [llama.cpp 官方发布页](https://github.com/ggml-org/llama.cpp/releases/tag/b13368)。

**2. Ubuntu · 安装**　核对通过后再执行：

```sh
tar xzf llama.tar.gz -C llama --strip-components=1
llama/llama-server --version
mv ~/swarmtrail-model ~/.local/share/swarmtrail/m21-lab
```

第二条应显示版本。若提示缺少 `libgomp.so.1`，先执行 `sudo apt install libgomp1`。第三条要在完成「连接两台电脑」第 3 步之后执行。

**3. Ubuntu · 重启本机程序**　回到配对包的解压目录。不用重新配对：

```sh
python3 -I -B trail pair stop
python3 -I -B trail pair start
```

**4. Mac · 提问**　新建一个允许 Atlas 查证的会话，再点名委托：

```sh
./trail new 查证 --dm --with atlas
./trail ask "昨晚实验得分最高的是哪一项？" -r 查证 --to atlas
```

先显示「已入库」和这次委托的编号，随后显示结果。

**5. Mac · 按原编号取回**　把编号换成上一步的那个。随时可以再查，不会重新执行：

```sh
./trail wait 查证 委托编号
```

结果会写明日期、实验、得分和依据，依据是 `fixture-` 加 12 个字符。

**6. Ubuntu · 核对来源**

```sh
for f in ~/.local/share/swarmtrail/workers-lab/studio/*/fixture.json; do cat "$f"; head -c -1 "$f" | sha256sum | cut -c1-12; done
```

会列出三条原始记录和一段 12 个字符的摘要。结果里的实验得分确实最高，摘要也和依据一致，就全部完成了。

## 再次使用

窗口到期前关掉终端也没关系，两边都不用重新配对。Mac 掉线用 `./trail reconnect`，Ubuntu 掉线重做第 5 步。到期后从第 2 步开始，不用再建网关。

## 三台设备互发留言

适合三台各自独立的设备，每台一个成员：**A** 在这台 Mac，**B** 和 **C** 可以是 Linux，也可以是另一台 Mac。默认只收发留言，不装模型，也不会启动任何任务。三端在同一个窗口里，消息直接经你的网关送达，不用人转发。它和上面的两台设备做法二选一，换用前先执行 `./trail stop`。

**首次部署**　只支持本机按「连接两台电脑」第 1 步新建、只含已过期占位服务且从未发布页面的专用网关。先完成那一步，再按下面六步操作。这一节仅适用于随本次改动提供的源码，不能混用旧下载包。

**复用已有服务**　仅能恢复本版已批准、未到期且未停用的原窗口。在 A 执行 `./trail pair resume`，B 和 C 在各自原目录执行 `python3 -I -B trail pair start`。A 会重新核对管理权限、项目、存储、两侧发布版本、原批准和两个身份回执。成功后沿用原编号和截止时间，不发布，不重置权限。曾经申请停用的窗口请继续核实停用。

A 的 `./trail reconnect` 和 `./trail pair start` 也做相同核对。B、C 只核对各自的原配对包、本机身份和网关答复，无需管理权限。若提示 `invalid_sent` 或原批准不完整，请保留记录并核对原设备、文件权限和开窗时的同版程序，不要补写时间、重新登记或重发部署。若提示 `stop_incomplete`，请在 A 用 `./trail stop` 继续核验，不能直接恢复。

**需要换窗时**　当前页面固定转发到一个窗口，服务的身份和时限也在发布时固定。不能免发布换窗。若看到 `dedicated_required`、`approval_changed` 或结果未知，请保留原记录，停止写入并核对。不要强制重发、移除旧项目或改用其他模式覆盖。下文有关到期后直接覆盖旧版本的说明只适用于两端。

**1. A · 导出**

```sh
./trail pair export --three --minutes 60
```

得到 `bot-b.zip` 和 `bot-c.zip`。一个包只给一台设备，不要互换。

**2. B 和 C · 各自登记**　把自己的包放进一个新建的空目录，在该目录执行。下面以 B 为例，C 把 `bot-b` 换成 `bot-c`：

```sh
umask 077
shasum -a 256 bot-b.zip
python3 -I -m zipfile -e bot-b.zip .
python3 -I -B trail pair join
```

第二条的结果要和 A 上对应的 `sha256` 一致。最后一条显示本机指纹，并输出一行回执。密钥在本机生成，不会离开这台设备。把回执发回 A，再用另一种方式（例如电话）报出指纹。

**持有人能独立完成哪一步？** B 和 C 各自核对包的摘要、登记、保管本机身份并交回回执。收发留言只需对应的配对包和受支持的 Python，通信组件随包提供。登记时会先检查本机程序能否启动，检查失败就停下。持有人还需能把回执交回 A，并通过另一渠道核对指纹。A 批准并建立会话后，两端才可以互发留言。

**换人或换设备时**，重新解压可以生成新身份，但原窗口不会替换已经批准的身份。先撤销旧身份。当前版本不支持在原网关上换窗。不要复制已登记设备的私有数据，副本可以冒用原身份。配对包不包含 A 的管理权限，也不包含复核程序。

**3. A · 批准并开启**

```sh
./trail pair deploy
```

粘贴两行回执，先后不限。核对列出的两个指纹后输入 `yes`。**这一步更新占位 Worker 并首次发布 Pages。** 缺一份、重复或指纹不符时不要继续，直接回车就不会部署。首次部署中断时，用两份原回执核查，已生效的部分不会重复发布。

**4. B 和 C · 上线**，各自执行 `python3 -I -B trail pair start`。

**5. A · 核对并建立会话**

```sh
./trail status
./trail pair connect
```

第一条逐行列出三个成员、设备和是否在线。第二条列出 A–B、A–C、B–C 三个两人会话，输入 `yes` 建立。没有加入某个会话的设备看不到它。**这只限于 B、C 这样的普通成员。** A 持有管理密钥，用 `./trail history` 能看 B 和 C 之间的正文，能管理 Cloudflare 账户的人也能。

**6. 任意一端 · 发信、收信、查签收**　A 用 `./trail`，B 和 C 用 `python3 -I -B trail`。例如 B 发给 C：

```sh
python3 -I -B trail pair say "你好，这里是 B" --to bot-c
python3 -I -B trail pair inbox
python3 -I -B trail pair receipt 操作编号
```

核对收件人和原文后输入 `yes`。命令一开始就显示操作编号，编号、原文和首次时间已存在本机，忘了记就用 `trail pair pending` 找回。直接回车返回时会一并删除。最后一条只查询，不重发：「等待对方签收」表示对方还没收到，「即已送达」表示对方设备已保存，「不再投递」表示不会送达，不说明原因。别人的编号和不存在的编号显示相同。没看到结果时先用它查询，查到了就到此为止，不用重发。查不到再用原文加 `--key 操作编号` 提交，它也会先查一次，不会重复。

**回复某一条**　收件箱每行开头是消息编号的前 8 位。用 `--reply` 填这个编号，不用再写 `--to`：

```sh
python3 -I -B trail pair say "收到，这是答复" --reply 1a2b3c4d
```

发送前会显示你在回复哪一条。对方的收件箱会写明「回复」和原文开头，先回哪一条都不会混。引用只是标明对应关系，不会启动任何任务。

- 只能回复本机收到过、你仍在的会话里的消息。网关以这台设备的签收记录为准，不需要有人读过。其他编号一律显示 `reply_unavailable`，不说明原因，也不会发送。
- 签收回执丢了不用处理。发送回复前，命令会先按原消息编号补一次签收，重复签收不会多记。
- 三人会话里，没有收到原消息的成员只看到一条普通留言，看不到它是回复，也看不到原编号。所有者能看到全部对应关系。
- 重发时正文、`--reply` 和 `--key` 都要与原来相同，否则会被拒绝。
- 对方只是不能再发言时，仍能收到你的回复。对方已被撤销时，两人会话里没有收件人，不会发送。三人会话里，其余成员仍会收到。
- 你被撤销或不能再发言之前已存进网关的回复，会继续送达。

| 情况 | 会怎样 |
| --- | --- |
| 一端离线 | 留言存在网关，等它回来签收一次。另两端照常收发 |
| 一端重启 | 重新执行 `pair start`，不用重新配对 |
| 撤销一端 | 在 A 上执行 `./trail bot bot-c --state revoked`，看清说明后输入 `yes`。它立刻不能读取和发送，没签收的不再投递。已收到的内容收不回，其他两端不受影响。**不能以同一身份恢复** |
| 更换一台设备 | 先撤销旧的，另两端可以继续用。不能在原窗口加入新设备 |
| 结束 | A 执行 `./trail stop`，看到「窗口已关闭」后，B 和 C 各执行 `python3 -I -B trail pair retire`。A 不能用这条设备命令，见[谁用哪个退出命令](#谁用哪个退出命令) |

**可选 · B 请 C 做一次只读复核**　只有 C 能担任复核。C 只看你写的正文，给一份文字意见，不能打开文件。默认关闭，要由所有者和 C 各开一次。**它会在 C 上启动 Claude Code，消耗 C 登录账号的额度。**

1. **A · 授权**
   ```sh
   ./trail member 'B–C' bot-c review --wake --publish
   ./trail member 'B–C' bot-b advice --publish --delegate
   ```
   两条都要带 `--publish`，否则会关闭这一方的留言。
2. **C · 启用**　会显示单次和合计的最坏用量，输入 `yes` 才生效。只对之后发出的委托有效，以前的不补跑：
   ```sh
   python3 -I -B trail reviewer on bot-c --claude Claude程序的绝对路径
   ```
3. **B · 发起**　在 Codex 或 Claude Code 的对话里，让助手运行。普通终端里会被拒绝：
   ```sh
   echo '规则写着上限是 40，我准备按 30 执行。这样说得通吗？' | python3 -I -B trail delegate bot-b bot-c --stdin
   ```

答复直接回到这个对话。中断后，在**同一个对话**里按显示的原编号执行 `python3 -I -B trail delegation bot-b 原编号`，它只查询。其他对话查不到。A 不会收到这次委托和答复，但所有者能在工作台看到。收回时，在 A 上重新执行第 1 步的两条命令，去掉 `--wake` 和 `--delegate`。C 用 `reviewer off bot-c` 关闭。限制、计数表和验收步骤见 [DELEGATE.md](DELEGATE.md)。

不要复制任何一端的用户目录。网关不会让两份同时在线，但原来那台停下后，副本就能用它的身份收信。设备或目录可能被别人拿到时，撤销这一端。

## 遇到问题

出错时会用中文说明下一步，括号里是便于求助的代号。求助时只给代号，不要发截图里的回执、网址或密钥。

| 看到的情况 | 怎么办 |
| --- | --- |
| `python_version` | 装 Python 3.11 以上，重开终端再试 |
| `npm: command not found` | 装 Node.js，它自带 npm。重开终端再试 |
| `not_logged_in` | 重做 `node_modules/.bin/wrangler login` |
| `many_accounts` | 执行 `node_modules/.bin/wrangler whoami` 找到要用的账户 ID，再执行 `export CLOUDFLARE_ACCOUNT_ID=账户ID`，然后重试 |
| `no_workers_dev` | 在浏览器打开一次上面的 Workers 和 Pages 页面，再重试 setup |
| setup 中途断开 | 直接重试。它会按记录接着做，不会多建一套 |
| `name_in_use` | 有一个同名项目，不能证明是本次创建的。程序没有使用它。重试 setup 会换一个名字，那个项目保持原样 |
| `gateway_changed`、`wrong_account`、`record_changed` | 云端或本机记录对不上，程序已停下，没有继续写入。先核对登录的账户，再到 Cloudflare 控制台查看。不要按名字手动删除 |
| `live_unknown`、`cloudflare_read`、`cloudflare_answer` | 没有读到完整、确定的线上状态，没有写入。稍后原样重试 |
| `dependency_unknown`、`dependency_found` | 依赖检查没有通过，没有删除任何内容。先在控制台查清谁在使用 |
| `record_damaged` | 执行 `./trail pair setup`，它会另存坏掉的记录并新建网关。原网关留在云端，不会被动到 |
| `deploy_pending`、`release_not_ready` | 等几分钟，用同一份回执重试 deploy |
| `deploy_failed` | 这次部署没有生效，线上仍是原来的版本。用同一份回执重试 |
| `deploy_unknown`、`create_unknown` | 上一次写入的结果未知，没有重发。等几分钟原样重试，它只查询。仍然未知时，在控制台查看这个 Worker 和 Pages 项目的部署记录，确认没有生效，再执行 `./trail pair setup` 并按提示输入完整名称，之后才允许再发送一次 |
| `identity_missing` | 网关登记缺少归属证据，没有写入。执行 `./trail pair setup`，逐项核对后由你确认补全。补全后可以开窗，但 `pair cleanup` 不会列出它 |
| `approval_changed` | 目标网关、部署内容或原批准不符。先保留记录，核对管理账户和原网关 |
| `cleanup_unknown` | 暂时不能确认网关的状态，没有列出内容，也没有改动记录。稍后再执行 `./trail pair cleanup` |
| `pair_not_online` | 执行 `./trail reconnect`，不用重新配对 |
| `stop_incomplete` | 没有证实窗口停用，**旧密钥可能仍然有效**。过一会儿再执行 `./trail stop`，直到显示「窗口已关闭」 |
| `stop_expired` | 本机时钟认为已到期，但没有证实远端停用。先核对这台 Mac 的时间，再执行一次 `./trail stop`。确实过了到期时间的，网关不再给出可核验的答复，可以直接开新窗口，新的部署会取代旧窗口 |
| `stop_no_key` | 本机的管理密钥已经不在，无法再核验。直接开新窗口，新的部署会取代旧窗口 |
| `never_published` | 配对包还没有部署过，没有窗口需要关闭 |
| `owner_stop` | 在持有管理密钥的 Mac 上用了设备的退出命令。没有删除密钥，改用 `./trail stop` |
| `key_kept` | 这台设备没有证实窗口已停用，密钥已保留。先在 Mac 执行 `./trail stop`，再重试 |
| `socket_path`、`host_unready`、`host_busy`、`model_unusable` | 这台设备的本机程序现在启动不了，已在写入云端之前停下。按提示处理后重试 |
| `window_open` | 没有证实窗口已关闭，所以不列出可以删除的内容。先执行 `./trail stop` |
| `gateway_outdated` | 混用了不同版本，网关比设备旧。留言存在本机，网关没有收下。在 Mac 执行 `./trail stop`，用同一份源码从第 2 步重新配对，再发一次 |
| `reply_unavailable` | 不能回复这个编号。先用 `pair inbox` 核对，只能回复本机收到并签收过的消息 |
| `three_receipts` | 需要 B 和 C 各一份回执。没有部署，重新执行 deploy 并粘贴两行 |
| `no_recipient` | 会话里没有其他能收信的成员。在 Mac 用 `./trail member 首次留言 iris listen` 加入后再发 |
| `model_missing`、`model_mismatch` | 模型没有装完整。重做「拿到第一份查证结果」的第 1、2 步 |
| `network` | 先确认浏览器能上网。Mac 上的 Python 若来自 python.org，再运行一次「应用程序」中 Python 文件夹里的 Install Certificates |
| 括号里是 `http_` 加数字 | 多半是网关还没生效，或网络返回了别的页面。等一分钟再试。部署用同一份回执，留言用原编号 |
| Ubuntu 发完没看到回执，**窗口没有关闭过** | 在 Ubuntu 上用 `python3 -I -B trail pair pending` 找到操作编号。先在 Mac 执行 `./trail receipt 编号 --from atlas` 查询。没有记录，再用原文提交一次，例如 `python3 -I -B trail pair say "同一句话" --key 编号`。文字必须和原来相同，只会有一份 |
| 没看到回执，**之后关闭窗口并重新配对了** | 旧编号在新窗口无效，不要带过去重发。先查旧窗口留下的记录或问对方是否收到。确认仍需要，再作为新留言发送，不带旧编号。查不到不表示没有送达 |
| 提示 `http_200` 或 `http_101` | 答复不能确认来自本窗口的网关，可能是网关版本较旧，也可能是别的页面。编号、原文和首次时间已存在发出的设备上。先核对网关版本并查询，不要马上重发。核对后再用原编号提交 |
| Mac 发完没看到回执 | 执行 `./trail pending` 找到编号，再执行 `./trail receipt 编号` 查结果。查不到时用 `./trail retry 编号`，不要重新输入一遍 |
| 委托一直排队，显示未领取 | Ubuntu 还没有装模型，或装好后没有重启。用 `--letters` 导出的窗口不能查证，需要重新导出 |
| 收件箱是空的 | 确认做过第 5 步。留言默认 10 分钟内没签收就过期，过期后重发 |
| 收件箱提示有几条未收下 | 那几条格式不对或内容前后不一致，设备没有签收，也不影响其他留言。记下代号反馈即可 |

## 收回权限和清理

**收回某一项**　在 Mac 上执行 `./trail member 首次留言 atlas listen`，Atlas 就只能收信。

**暂停一位成员，可恢复**　执行 `./trail bot atlas --state paused`，恢复用 `--state active`。暂停期间不能读写，停下的任务不会恢复。**恢复后，原来批准的收发权限仍然有效。** 暂停不是撤销，不要用它处理丢失的设备。

**永久撤销一位成员**　执行 `./trail desk` 打开工作台，在「管理 Bot」里选「撤销本次身份」。它会被移出全部会话，本次窗口内不能恢复。一台 Ubuntu 上有 Atlas 和 Quill 两个身份，要分别撤销。

**结束整个窗口，永久**　所有设备的密钥一起作废，再开新窗口也不会恢复。先在 Mac 上执行：

```sh
./trail stop
```

它会清空网关里的业务记录，并删除这台 Mac 上本次窗口的密钥。只有网关答复窗口已关闭，并且以此拒绝了本机每个旧身份的读取和发送，才会显示「窗口已关闭」。到期、网络中断或本机时钟都不算。没有证实时，密钥会保留，可以重试。

屏幕会逐个列出「已核验」和「未核验」的成员。另一台设备的密钥不在这台 Mac 上，所以总是「未核验」，要到那台设备上核对。

想核对 Ubuntu 也已失效，先在它的解压目录执行 `python3 -I -B trail pair start` 和 `python3 -I -B trail pair say "关闭之后" -r 首次留言`，两条都应被拒绝。再执行下面的命令。它先用这台设备自己的密钥核对，显示「已核验」后删除本机的密钥。没有证实时会先问你，不输入 `yes` 就保留密钥：

```sh
python3 -I -B trail pair retire
```

对方已经收到的内容无法收回。设备丢失时，在 Mac 上执行 `./trail stop` 并看到「窗口已关闭」就够了。

### 谁用哪个退出命令

| 在哪台设备 | 想做什么 | 命令 |
| --- | --- | --- |
| Mac，三端时是 A | 结束整个窗口 | `./trail stop` |
| Mac，三端时是 A | 重新连上本机成员 | `./trail reconnect` |
| A，只限三端 | 暂停本机程序，保留密钥 | `./trail pair stop`，恢复原窗口用 `./trail pair resume` |
| Ubuntu，三端时是 B、C | 暂停本机程序，保留密钥 | `python3 -I -B trail pair stop`，恢复用 `pair start` |
| Ubuntu，三端时是 B、C | 窗口关闭后，核对并删除本机密钥 | `python3 -I -B trail pair retire` |

`pair retire` 不会关闭窗口，在 Mac（A）上会被拒绝。

**不能同时使用的选项**

| 命令 | 规则 |
| --- | --- |
| `pair export` | `--letters`、`--ubuntu-model`、`--three` 只能选一个 |
| `pair deploy` | `--again` 仅限两端验收。三端拒绝强制重发 |
| `pair say` | `--reply` 已经确定了会话。同时写 `--to` 或 `-r` 时必须与原消息所在的会话一致，否则拒绝 |
| `./trail start` | `--local` 和 `--service` 不能一起用 |
| `./trail ask` | `--parallel`、`--panel`、`--audit` 只能选一个 |

### 删除网关和本地记录

**删除网关**　不再使用时，先结束窗口，再在 Mac 上执行：

```sh
./trail pair cleanup
```

**这条命令自己不删除云端的任何内容。** 它核对账户、线上版本、数据存储和依赖，确认后告诉你下一项要在 Cloudflare 控制台手动删除什么。共两项，先 Pages 项目，后 Worker。每删完一项再执行一次，两项都删完后会显示 `unconfirmed`：查不到不等于已经删除，记录会保留。十分钟后再执行一次，仍然都查不到，才显示 `removed`。

- 手动删除 Worker 时，它的数据存储会一起永久删除。
- 名称、项目编号或版本与屏幕显示的不同，就不要删。
- **不要用 `wrangler delete`。** 依赖检查被拒绝时它仍会删除，还会按名称删除其他存储。
- 核对没有通过时，命令会停下，不告诉你删除什么。没有证实窗口已关闭时也一样。窗口自然到期的，按 Cloudflare 的时间核对，不看这台 Mac 的时钟。

最后可用 `node_modules/.bin/wrangler logout` 退出登录。

**删除本地记录**　两台电脑上的留言和日志都在 `~/.local/share/swarmtrail/workers-lab/studio`，确认不需要后可以删除整个目录。Ubuntu 上的解压目录和压缩包也可以删除。不要删上一级目录里的 `gateway.json`，清理完成后它会自动改名保留。模型在 `~/.local/share/swarmtrail/m21-lab`，不再查证时可以删除。

## 已有旧网关的 Mac

以前的版本只记下网关的名称，没有记录它是不是你创建的。这时开窗会停在 `record_missing`，不会写入云端。**先别急着继续，按下面选一条。**

**旧窗口还开着**　用当初开窗的那份源码执行 `./trail stop`，或等它到期。新版本收不到旧网关能证明身份的答复，不会替你宣布已经关闭。

**继续使用旧网关**　以下几点都确认，才执行 `./trail pair setup` 并输入 `yes`：

1. 你记得它是自己用 SwarmTrail 创建的，不是别人或别的工具创建的。
2. 屏幕显示的 Worker 版本、数据存储和 Pages 部署，与控制台中的当前版本一致，也与你最后一次部署的时间相符。
3. 没有其他 Worker、页面或人在使用它。这个 Pages 地址只给 SwarmTrail 用，上面没有别的内容。
4. 里面的数据可以被覆盖，或已经另外备份并试过能恢复。

能登录 Cloudflare 账户，**只说明你有管理权限**。它不能证明线上是哪个版本，不能证明有独立的备份，也不能证明这是一个专用的空白页面。

输入 `yes` 只在本机记录，不部署。下次开窗会覆盖这个 Worker 和 Pages 项目的线上版本。这样登记的网关，`pair cleanup` 不会处理。

**不想继续，或有一点不确定**　直接按回车，云端和本机都不会改变。旧网关保持原样，由你自己在控制台处理。

**程序提出要新建一个**　说明本机没有可用的记录。不想新建就直接按回车，不会写入任何内容。想新建再输入 `yes`，会用一个新的随机名称，旧项目不会被使用或删除。损坏的旧记录会改名为 `gateway.old-` 开头的文件，保留在原目录。

**名称冲突**　会停在 `name_in_use`。即使同名项目是空的，程序也不会当成自己的。再执行一次 setup 会换一个名称。

## 还没确认的事

- 三台设备的做法只在一台 Linux 机器上用三个独立目录和进程走通过，Mac 部分是模拟的。
- 上面的流程在一台 Linux 机器上用本地网关和真实模型走通过。**新建和删除网关还没有在真实 Cloudflare 账户和 Mac 上跑过**。模型部分用的是同一版本的 arm64 程序，x86-64 版只核对了官方摘要，没有运行。
- Cloudflare 真实接口的答复是否与本机模拟的一致，还没有核对。不一致时程序会停下。
- 删除 Worker 后，Cloudflare 何时清除底层数据，以控制台和官方说明为准。
- 这个分支还没有正式发布，命令和界面可能会变。

想让多位 AI 查证、复核和汇总，看[工作台](STUDIO.md)。验证记录见[配对验收](PAIRING-TRIAL.md)。
