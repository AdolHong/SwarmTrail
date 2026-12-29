# 两台电脑第一次互发留言

指南版本 2（2026 年 12 月 29 日），适用于和本文件同一份的源码。**这是尚未发布的实验分支，不在 `main` 或 `m1/verified` 里。**

全程复制命令，不用写代码，也不用懂协议。走完后，Mac 和 Ubuntu 能通过**你自己的 Cloudflare 账户**互相留言。这一轮不装模型，也不会让任何 AI 开始工作。

> **只写虚构内容。** 这是限时试验。Cloudflare 和能管理该账户的人都能看到留言明文。

## 开始前

| 需要 | 说明 |
| --- | --- |
| 一台 Mac | Python 3.11 以上、[Node.js](https://nodejs.org/) 22.19 以上。用 `python3 --version` 和 `node --version` 查看 |
| 一台 Ubuntu | Python 3.11 以上。Ubuntu 24.04 自带的版本够用，22.04 自带的 3.10 不够 |
| 一个 Cloudflare 账户 | 邮箱已验证。在控制台打开过一次 [Workers 和 Pages](https://dash.cloudflare.com/?to=/:account/workers-and-pages) |
| 传一个小文件的办法 | U 盘或你信得过的传输方式。两台电脑不必在同一网络，也不需要 SSH |

**下载源码**　公开仓库是 [github.com/AdolHong/SwarmTrail](https://github.com/AdolHong/SwarmTrail)。

1. 在网页左上角的分支列表中，选择有 `labs/workers-inbox/PAIRING.md` 这个文件的分支。你若正在 GitHub 上看本页，就已经在这个分支，点顶部的仓库目录回到首页即可。
2. 点「Code」，再点「Download ZIP」，在 Mac 上解压。
3. 解压后的文件夹里应有 `labs/workers-inbox/PAIRING.md`。没有就是分支选错了。

只有 Mac 需要下载源码。Ubuntu 用的文件会由 Mac 生成。整个过程使用同一份下载，换了版本就要重新导出配对包。

**费用**　SwarmTrail 不收费，用量计入你的 Cloudflare 账户。Workers 免费方案每天有 100,000 次请求，本试验用到的 Durable Objects 每天另有 100,000 次请求和 13,000 GB-s 时长，超出后请求会报错（[Workers 价格](https://developers.cloudflare.com/workers/platform/pricing/)、[Durable Objects 价格](https://developers.cloudflare.com/durable-objects/platform/pricing/)，2026 年 12 月 29 日查阅）。按该页 128 MB 的计费口径估算，一小时窗口最多约 450 GB-s。实际用量以控制台为准。已开付费方案的账户，超出包含额度会计费。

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

**2. Mac · 导出配对包**　下面的命令会开出 60 分钟的窗口，从这时开始计时。

```sh
./trail pair export --letters --minutes 60
```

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

粘贴那一整行回执，按回车。只批准你自己刚登记的设备。

**5. Ubuntu · 上线**

```sh
python3 -I -B trail pair start
```

**6. Mac · 确认**　执行 `./trail status`，应看到 Atlas、Quill（Ubuntu）和 Iris、Pico（Mac）都在线。

## 互发第一条留言

连上只表示认识这台设备。能不能收信、发信、干活，要分别批准。

**Mac 发给 Ubuntu**　先建一个只让 Atlas 收信的会话，再发一条：

```sh
./trail new 首次留言 --dm --with atlas=listen
./trail say "你好，这里是 Mac" -r 首次留言
```

在 Ubuntu 上查看，应看到同一句话：

```sh
python3 -I -B trail pair inbox
```

**Ubuntu 发给 Mac**　先在 Mac 上批准 Atlas 在这个会话里主动留言：

```sh
./trail member 首次留言 atlas advice --publish
```

再到 Ubuntu 上发：

```sh
python3 -I -B trail pair say "收到，这里是 Ubuntu"
```

回到 Mac 执行 `./trail history 首次留言`，两句话都在就完成了。用 `./trail trace 编号` 可以查某条留言是否签收，编号是每行开头的那串字符。留言应显示「仅留言 · 0 个任务」。

**再次使用**　窗口到期前关掉终端也没关系，两边都不用重新配对。Mac 掉线用 `./trail reconnect`，Ubuntu 掉线重做第 5 步。到期后从第 2 步开始，不用再建网关。

## 遇到问题

出错时会用中文说明下一步，括号里是便于求助的代号。求助时只给代号，不要发截图里的回执、网址或密钥。

| 看到的情况 | 怎么办 |
| --- | --- |
| `python_version` | 装 Python 3.11 以上，重开终端再试 |
| `npm: command not found` | 装 Node.js，它自带 npm。重开终端再试 |
| `not_logged_in` | 重做 `node_modules/.bin/wrangler login` |
| `many_accounts` | 执行 `node_modules/.bin/wrangler whoami` 找到要用的账户 ID，再执行 `export CLOUDFLARE_ACCOUNT_ID=账户ID`，然后重试 |
| `no_workers_dev` | 在浏览器打开一次上面的 Workers 和 Pages 页面，再重试 setup |
| setup 中途断开 | 直接重试。它会接着用同一个名字，不会多建一套 |
| `deployment_timeout`、`release_not_ready` | 等一分钟，用同一份回执重试 deploy |
| `pair_not_online` | 执行 `./trail reconnect`，不用重新配对 |
| `network` | 先确认浏览器能上网。Mac 上的 Python 若来自 python.org，再运行一次「应用程序」中 Python 文件夹里的 Install Certificates |
| 括号里是 `http_` 加数字 | 多半是网关还没生效，或网络返回了别的页面。等一分钟再试。部署用同一份回执，留言用原编号 |
| Ubuntu 发完没看到回执 | 加上屏幕给出的编号重发，例如 `python3 -I -B trail pair say "同一句话" --key 编号`，不会重复 |
| Mac 发完没看到回执 | 执行 `./trail pending` 找到编号，再执行 `./trail receipt 编号` 查结果。查不到时用 `./trail retry 编号`，不要重新输入一遍 |
| 委托一直排队，显示未领取 | 按本指南开的窗口只收发留言，设备不会领取任务。到期后自动作废 |
| 收件箱是空的 | 确认做过第 5 步。留言默认 10 分钟内没签收就过期，过期后重发 |
| 收件箱提示有几条未收下 | 那几条格式不对或内容前后不一致，设备没有签收，也不影响其他留言。记下代号反馈即可 |

## 收回权限和清理

**收回某一项**　在 Mac 上执行 `./trail member 首次留言 atlas listen`，Atlas 就只能收信。

**暂停一台设备**　执行 `./trail bot atlas --state paused`，恢复用 `--state active`。暂停期间不能读写，停下的任务不会恢复。但**恢复后，原来批准的收发权限仍然有效**。不想保留就先收回，或直接结束窗口。

**结束整个窗口**　先在 Mac，再在 Ubuntu 的解压目录：

```sh
./trail stop
```

```sh
python3 -I -B trail pair retire
```

结束后旧密钥全部作废，再开新窗口也不会恢复。对方已经收到的内容无法收回。设备丢失时，在 Mac 上执行 `./trail stop` 就够了。

**删除网关**　不再使用时，在 Mac 上执行。第一行查出名字，把后两行的 `名字` 换成它：

```sh
cat ~/.local/share/swarmtrail/workers-lab/name
node_modules/.bin/wrangler pages project delete 名字
node_modules/.bin/wrangler delete 名字
rm ~/.local/share/swarmtrail/workers-lab/{name,origin,pages}
node_modules/.bin/wrangler logout
```

也可以在 Cloudflare 控制台删除同名的 Pages 项目和 Worker。删除前核对名字以 `swarmtrail-lab-` 开头。

**删除本地记录**　两台电脑上的留言和日志都在 `~/.local/share/swarmtrail/workers-lab/studio`，确认不需要后可以删除整个目录。Ubuntu 上的解压目录和压缩包也可以删除。

## 还没确认的事

- 上面的流程在一台 Linux 机器上用本地网关走通过，**从零新建网关的部分还没有在真实 Cloudflare 账户和 Mac 上跑过**。
- 删除 Worker 后，Cloudflare 何时清除底层数据，以控制台和官方说明为准。
- 这个分支还没有正式发布，命令和界面可能会变。

想让 AI 查资料、复核和汇总，看[工作台](STUDIO.md)，需要另装模型。验证记录见[配对验收](PAIRING-TRIAL.md)。
