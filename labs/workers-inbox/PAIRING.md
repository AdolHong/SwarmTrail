# 两台电脑第一次互发留言

**先区分三种情况**

- 原服务的有效三端窗口只凭原批准、双端回执、身份、版本、发送时间及停用记录核验后续用，不自动转用单服务。
- 隔离单服务仅供本机虚构演练。按[从干净副本复跑本机演练](LOCAL-ISSUER.md#从干净副本复跑本机演练)逐步操作，依赖怎样准备也写在那里。首装由替身完成一次。前窗结束经核实后才能另行明确批准下一轮。批准和恢复只报状态，乙丙逐人领取，不合并交付。成员到期后先核实服务登记，再从原包分别重新登记。普通关窗只结束本轮，永久停用只阻止后续开窗，当前窗仍须单独确认关闭。
- 未安装且无原窗时不能真实建服或开窗。结果无法确认就停下，保留原件及批准和停用证据，请所有者只读核对。不得重发或用另一条流程绕过。

**候选版能做什么**　已有三端窗口掉线时，A 在原管理设备上执行 `./trail reconnect`。也可以用 `./trail pair start` 或 `./trail pair resume`。三条命令核验同一份原批准、两端回执、原身份、有效发送时间、服务和入口版本、存储归属及剩余期限，通过后只启动原成员。B、C 各自在原配对包内执行 `python3 -I -B trail pair start`，只取得本人的原权限。不会重发页面、创建任务、延时或补造授权。

**先判断是否有原窗。** 三端导出缺通信组件时核对原安装包。缺部署工具时只补齐原窗核验所需依赖，未登录时仅核对原管理端授权。没有获准的服务或有效原窗时，反复安装、登录、重新导出或重批都不能开窗。建立会话也需要有效原窗。

**一侧已生效、另一侧未决时**，保留原批准和登记。由所有者先核对两侧发布记录，再用 `./trail pair setup` 核对未决项。只有确认未生效才能结清，历史仍保留，不能重发。原批准缺失或变化时，请核对原设备和原回执，不要补造批准。两侧未同时生效时无法恢复。

**没有已批准的原窗时请停在这里。** 本版禁止新建、首次发布、换窗和强制重发。下文涉及这些操作的旧流程仅供隔离演练。即使所有者核对了两端指纹，也不能解除禁写。首次安装需要把每次写入都限制在同一不可变目标上。现有服务把窗口、期限与授权固定在发布内容里，没有独立开新窗的操作。专用服务已能在本机替身上按编号首装并另开新窗，但**线上首装还没有开放**，见[首次安装](LOCAL-ISSUER.md#首次安装)。

**恢复失败时**　保留原登记、批准和设备材料。缺失、不一致、已撤权或到期时不能靠重新配对、改时钟或重装恢复。只暂停本机程序用 `./trail pair stop`。若已请求停用整个窗口但未收到确认，A 只能用 `./trail stop` 续核，确认前不要清除凭据。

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

**源码从哪里来**　**正式版尚未提供，现在没有可下载的入口。** 版本 6 预留的文件名是 `refs/heads/pairing-6.zip`，目前尚未开放，下载不到。也不要退回旧版或改用开发分支。

| 你是谁 | 怎么做 |
| --- | --- |
| 普通用户 | 在这里停下，等正式版开放 |
| 已获准的验收者 | 向验收安排方要受验的 40 位提交号，按[取得并核对源码](LOCAL-ISSUER.md#第-1-步取得并核对源码)取得完整副本，只做本机演练 |
| 手上已有同版源码压缩包的人 | 按同一节核对提交号，再做本机演练 |

三种情况都不能自行首次安装。

正式版开放后，只有 Mac 需要源码，里面应有 `labs/workers-inbox/PAIRING.md`。Ubuntu 用的配对包由 Mac 生成，只含设备程序，不能用来跑演练。**网关、Mac 和 Ubuntu 三部分必须用同一版本，并且先更新网关。** 按本指南操作时顺序是对的：Mac 用这份源码导出配对包，第 4 步先更新网关，Ubuntu 再上线。

不要混用版本。回退前停止读写并保留完整原件，仅在隔离副本中使用与原数据匹配的程序。旧程序无法识别新状态时不要打开它，不能借降级恢复已撤销的权限或推进清退。

**提前下载模型，可选**　想做第二段，可以现在就在 Ubuntu 上开始[下载模型](#拿到第一份查证结果)，不影响前面的步骤。

**费用**　SwarmTrail 不收费，用量计入你的 Cloudflare 账户。Workers 免费方案每天有 100,000 次请求，本试验用到的 Durable Objects 每天另有 100,000 次请求和 13,000 GB-s 时长，超出后请求会报错（[Workers 价格](https://developers.cloudflare.com/workers/platform/pricing/)、[Durable Objects 价格](https://developers.cloudflare.com/durable-objects/platform/pricing/)，2026 年 12 月 29 日查阅）。按该页 128 MB 的计费口径，**一个对象连续运行一小时**估算约 450 GB-s。这是在上述假设下的单个对象估算，不是总用量的上限。多次开窗、同时运行的其他对象和请求数都另计，以控制台为准。已开付费方案的账户，超出包含额度会计费。

**谁能看到什么**

| 位置 | 保存的内容 | 何时清除 |
| --- | --- | --- |
| 你的 Cloudflare 账户 | 窗口内的留言明文、签收时间、每台设备密钥的摘要 | 执行 `./trail stop` 时清空业务记录。Cloudflare 提供把这类数据库[恢复到过去 30 天内某一时刻](https://developers.cloudflare.com/durable-objects/api/sqlite-storage-api/#pitr-point-in-time-recovery-api)的接口，所以不能当作立即彻底销毁 |
| 每台电脑 | 自己的设备密钥、收到的留言、日志 | 密钥在停用时删除，其余留到你手动删除 |
| SwarmTrail 项目方 | 无。没有官方账号或中转服务器 | 不适用 |

## 连接两台电脑

以下首次安装及发布说明仅供隔离演练，候选版会在首次写入前停止。

每一步标明了在哪台电脑上做。

**1. Mac · 准备**　打开「终端」，进入源码里的 `labs/workers-inbox` 目录，然后执行：

```sh
npm ci --ignore-scripts --no-fund --no-audit
node_modules/.bin/wrangler login
./trail pair setup
```

第二条会打开浏览器，请登录并同意。第三条仅用于核对原登记。首次安装即使确认也会停止，不能据此开窗。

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

粘贴那一整行回执。本版会在首次写入前停止。 只批准你自己刚登记的设备。

- **有时限**　配对包和回执只在第 2 步开出的窗口内有效，到期作废，要从第 2 步重来。
- **发布中断**　按文首未决流程核对，不要重新部署。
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
| 操作编号，`key` | 只在当前窗口有效。没看到结果时按原号只查。提示「没有发出」时，查无记录且会话和权限没有变化，才由你确认后用原号提交。提示「结果未知」时请勿重发。**在哪台设备发的，就在哪台找**：Ubuntu 上用 `python3 -I -B trail pair pending`，Mac 上用 `./trail pending`，后者不列出 Ubuntu 发的留言。关闭窗口并重新配对后，旧编号无效，先核对再决定是否新发 |
| 留言编号，`id` | 用 `./trail trace` 查这条留言到了哪里 |
| 签收 | 对方设备已保存。只有它能证明送达 |

### 给自己发出的留言设期限或逐笔取消

在发件设备上，可以给 `trail pair say` 加 `--ttl 60`。确认时会列出期限。可选 5 至 3600 整秒，从网关首次入库算起，最迟到窗口结束。省略时新信保留到窗口结束，原号重试沿用原期限，不能延期。

要取消一笔，请在原发件设备上用完整的操作编号 `key`。先查询，确认仍在等待签收且确实要取消，再执行第二条。

```sh
python3 -I -B trail pair receipt 原操作编号
python3 -I -B trail pair cancel 原操作编号
```

取消只停止尚未签收的部分，不能收回已经到达设备的内容。只有原发件成员仍在原会话且有发言权时可以操作。撤销发言权不会追回已保管的留言。查看会话不代表可以发言。指定的会话不再允许发言时，程序会停止，不会改发到其他会话或发起委托。

同一端有人正在确认时，另一条命令可能提示正在处理其他操作。请等前一条结束，再按原操作编号查回执，请勿重发。「本次未发送」只说明这次未取得本地处理权，不能据此推断先前提交的结果。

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

窗口到期前关掉终端也没关系，两边都不用重新配对。Mac 掉线用 `./trail reconnect`，Ubuntu 掉线重做第 5 步。到期后原授权失效，本版不能开另一个窗口。

## 三台设备互发留言

适合三台各自独立的设备，每台一个成员：**A** 在这台 Mac，**B** 和 **C** 可以是 Linux，也可以是另一台 Mac。默认只收发留言，不装模型，也不会启动任何任务。三端在同一个窗口里，消息直接经你的网关送达，不用人转发。它和上面的两台设备做法二选一，换用前先执行 `./trail stop`。

**以下导出及开窗步骤仅供隔离演练。** 已有原窗请直接按文首步骤恢复。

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

**换人或换设备时**，重新解压可以生成新身份，但原窗口不会替换已经批准的身份。由 A 核实旧窗口已停用，再开新窗口，重新发包、核对和授权。不要复制已登记设备的私有数据，副本可以冒用原身份。配对包不包含 A 的管理权限，也不包含复核程序。

**3. A · 批准并开启**

```sh
./trail pair deploy
```

粘贴两行回执，先后不限。核对列出的两个指纹后输入 `yes`。本版仍会在发布前停止。 缺一份、重复或指纹不符时不要继续，直接回车就不会部署。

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

核对收件人和原文后输入 `yes`。命令一开始就显示操作编号，编号、原文和首次时间已存在本机，忘了记就用 `trail pair pending` 找回。直接回车返回时会一并删除。最后一条只查询，不重发：「等待对方签收」表示对方还没收到，「即已送达」表示对方设备已保存，「不再投递」表示不会送达，不说明原因。别人的编号和不存在的编号显示相同。没看到结果时先用它查询，查到了就到此为止，不用重发。待核列表保留首次和最近原因。列为「结果待核」、缺证或结果不一致时请勿重发，稍后按原号再次查询。列为「没有发出」的，查无记录且会话和权限没有变化时，才能用原文加 `--key 操作编号`，工具会先提示确认。已结案后查无仍不重发。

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
| 更换一台设备 | 先撤销旧的，另两端可以继续用。新设备要等下一个窗口，三端重新配对 |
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

**未决或缺证时先保留原件。** 保留原登记、本地批准、双端回执及停用证据，由所有者在原管理端核实原操作和归属。未核实前不要重配、重批、清理或重发。停用待确认时只续核停用结果。本版禁止首建和跨窗发布，登录或重装都不能解除限制。

出错时会用中文说明下一步，括号里是便于求助的代号。求助时只给代号，不要发截图里的回执、网址或密钥。

| 看到的情况 | 怎么办 |
| --- | --- |
| `wheel_missing` | 先核对原安装包和固定组件，不要重新配置。演练缺依赖时，按[停住了怎么办](LOCAL-ISSUER.md#停住了怎么办)补齐 |
| `python_version` | 装 Python 3.11 以上，重开终端再试 |
| `npm: command not found` | 装 Node.js，它自带 npm。重开终端再试 |
| `not_logged_in` | 仅在核实原管理登录确已失效时，用 `node_modules/.bin/wrangler login` 重新登录原账户，再核对原窗登记与权限 |
| `many_accounts` | 执行 `node_modules/.bin/wrangler whoami` 找到要用的账户 ID，再执行 `export CLOUDFLARE_ACCOUNT_ID=账户ID`，然后重试 |
| `no_workers_dev` | 请所有者核对原服务登记与归属，缺少原服务时停止 |
| `unbound_write`、`name_in_use` | 写入目标无法锁定或同名冲突。不要继续，不要换旧版重试 |
| `gateway_changed`、`wrong_account`、`record_changed` | 目标或登记发生变化。核对原归属，不要按名称删除 |
| `live_unknown`、`cloudflare_read`、`cloudflare_answer` | 未读到完整的线上状态。保留原记录，稍后只重试原窗恢复 |
| `dependency_unknown`、`dependency_found` | 依赖未核清，保留全部资源 |
| `deploy_pending`、`release_not_ready`、`deploy_failed`、`deploy_unknown`、`create_unknown` | 保留记录，核实原操作是否已生效，不要重发 |
| `record_damaged`、`identity_missing`、`approval_changed`、`invalid_sent` | 原材料缺失或不符。核对原件，不要手工补写 |
| `cleanup_unknown` | 缺少正面移除凭据。保留登记及剩余资源，停止清退 |
| `pair_not_online` | 执行 `./trail reconnect`，不用重新配对 |
| `stop_incomplete` | 没有证实窗口停用，**旧密钥可能仍然有效**。过一会儿再执行 `./trail stop`，直到显示「窗口已关闭」 |
| `stop_expired` | 本机时钟认为已到期，但没有证实远端停用。先核对这台 Mac 的时间，再执行一次 `./trail stop`。确实过了到期时间的，网关不再给出可核验的答复，保留记录，不要重发 |
| `stop_no_key` | 本机的管理密钥已经不在，无法再核验。保留登记，请所有者核对 |
| `never_published` | 配对包还没有部署过，没有窗口需要关闭 |
| `owner_stop` | 在持有管理密钥的 Mac 上用了设备的退出命令。没有删除密钥，改用 `./trail stop` |
| `key_kept` | 这台设备没有证实窗口已停用，密钥已保留。先在 Mac 执行 `./trail stop`，再重试 |
| `socket_path`、`host_unready`、`host_busy`、`model_unusable` | 这台设备的本机程序现在启动不了，已在写入云端之前停下。按提示处理后重试 |
| `window_open` | 未确认关闭时仅供核对，不提供清退清单。保留原件及停用证据，用 `./trail stop` 续核 |
| `gateway_outdated` | 混用了不同版本，网关比设备旧。留言存在本机，网关没有收下。保留原件，核对原窗版本和原号回执，勿重发 |
| `reply_unavailable` | 不能回复这个编号。先用 `pair inbox` 核对，只能回复本机收到并签收过的消息 |
| `three_receipts` | 需要 B 和 C 各一份回执。保留原批准，核对原两端回执，不要重新批准或发布 |
| `no_recipient` | 会话里没有其他能收信的成员。在 Mac 用 `./trail member 首次留言 iris listen` 加入后再发 |
| `model_missing`、`model_mismatch` | 模型没有装完整。重做「拿到第一份查证结果」的第 1、2 步 |
| `network` | 先确认浏览器能上网。发留言时等约 12 秒仍无答复也会这样提示：写明「没有发出」的是确证没有提交，按原号核对，查无记录且会话和权限没有变化时，由你确认后才提交。写明「结果未知」的可能已经入库，只按原号查询，请勿重发。Mac 上的 Python 若来自 python.org，再运行一次「应用程序」中 Python 文件夹里的 Install Certificates |
| 括号里是 `http_` 加数字 | 无法确认答复。保留原材料，核对原发布记录，留言按原编号只查，勿重发 |
| Ubuntu 发完没看到回执，**窗口没有关闭过** | 在 Ubuntu 上用 `python3 -I -B trail pair pending` 找到操作编号。先用 `python3 -I -B trail pair receipt 编号` 查询，或在 Mac 执行 `./trail receipt 编号 --from atlas`。列为「结果待核」的只查询，请勿重发。列为「没有发出」的，查无记录且会话和权限没有变化时，由你确认后才按原号提交，例如 `python3 -I -B trail pair say "同一句话" --key 编号`。文字必须和原来相同，只会有一份 |
| 没看到回执，**之后关闭窗口并重新配对了** | 旧编号在新窗口无效，不要带过去重发。先查旧窗口留下的记录或问对方是否收到。查不到不表示没有送达，不要改用新编号补发 |
| 提示 `http_200` 或 `http_101` | 答复不能确认来自本窗口的网关，可能是网关版本较旧，也可能是别的页面。编号、原文和首次时间已存在发出的设备上。先核对网关版本并查询，请勿重发，稍后按原号再次查询 |
| Mac 发完没看到回执 | 执行 `./trail pending` 找到编号，再执行 `./trail receipt 编号` 查结果。缺证时按原号只查。仅在明确查无、未结案且仍获准时确认是否重试 |
| 委托一直排队，显示未领取 | Ubuntu 还没有装模型，或装好后没有重启。仅留言窗口不能查证，请保留原窗材料，不要重新配对 |
| 收件箱是空的 | 确认做过第 5 步。按原号核对签收和期限，不要因收件箱为空就重发 |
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
| A，只限三端 | 暂停本机程序，保留密钥 | `./trail pair stop`，恢复用 `./trail pair start` |
| Ubuntu，三端时是 B、C | 暂停本机程序，保留密钥 | `python3 -I -B trail pair stop`，恢复用 `pair start` |
| Ubuntu，三端时是 B、C | 窗口关闭后，核对并删除本机密钥 | `python3 -I -B trail pair retire` |

`pair retire` 不会关闭窗口，在 Mac（A）上会被拒绝。

**不能同时使用的选项**

| 命令 | 规则 |
| --- | --- |
| `pair export` | `--letters`、`--ubuntu-model`、`--three` 只能选一个 |
| `pair deploy` | `--again` 不能解除禁写。恢复原窗请用 `pair resume` |
| `pair say` | `--reply` 已经确定了会话。同时写 `--to` 或 `-r` 时必须与原消息所在的会话一致，否则拒绝 |
| `./trail start` | `--local` 和 `--service` 不能一起用 |
| `./trail ask` | `--parallel`、`--panel`、`--audit` 只能选一个 |

### 核对网关与保留登记

**核对网关**　先结束窗口。用以下命令只读复核清单。

```sh
./trail pair cleanup
```

**命令不会删除任何资源。** 列出第一项前检查关闭证据、项目身份、服务身份、版本、存储及所有依赖。每一步都需要上一项的明确移除凭据。当前接口没有这种凭据，查不到、反复等待或本机时钟提前都不能放行下一项。首项未移除时请原样保留。首项已被外部移除时，请所有者保存原始移除凭据和本机登记，等待能按原身份验证凭据的工具。不要删除下一项、改写登记或切换旧版本继续。

- 结构化结果中的 `review_only` 只表示当前核对项，即使名称、编号和版本全部吻合也不授权删除。
- **不要用 `wrangler delete`。** 依赖检查被拒绝时它仍会删除，还会按名称删除其他存储。
- 核对没有通过时，命令会停下，不告诉你删除什么。没有证实窗口已关闭时也一样。窗口自然到期的，按 Cloudflare 的时间核对，不看这台 Mac 的时钟。

最后可用 `node_modules/.bin/wrangler logout` 退出登录。

**删除本地记录**　两台电脑上的留言和日志都在 `~/.local/share/swarmtrail/workers-lab/studio`，确认不需要后可以删除整个目录。Ubuntu 上的解压目录和压缩包也可以删除。不要删上一级目录里的 `gateway.json`，没有逐项移除凭据时必须保留登记。模型在 `~/.local/share/swarmtrail/m21-lab`，不再查证时可以删除。

## 已有旧网关的 Mac

只有名称的旧登记不能证明归属。保留旧记录，使用原版核实原窗的停用结果。到期和仅凭名称查不到都不能证明关闭或删除。已被接管的旧登记不能用于本版的三端原窗恢复或清退。

## 还没确认的事

- 三台设备的做法只在一台 Linux 机器上用三个独立目录和进程走通过，Mac 部分是模拟的。
- 上面的流程在一台 Linux 机器上用本地网关和真实模型走通过。**新建和删除网关还没有在真实 Cloudflare 账户和 Mac 上跑过**。模型部分用的是同一版本的 arm64 程序，x86-64 版只核对了官方摘要，没有运行。
- Cloudflare 真实接口的答复是否与本机模拟的一致，还没有核对。不一致时程序会停下。
- 删除 Worker 后，Cloudflare 何时清除底层数据，以控制台和官方说明为准。
- 这个分支还没有正式发布，命令和界面可能会变。

想让多位 AI 查证、复核和汇总，看[工作台](STUDIO.md)。验证记录见[配对验收](PAIRING-TRIAL.md)。
