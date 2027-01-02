# Connector

装在自己电脑上的小程序，替一个已有的 Bot 看信，并按你的设置决定要不要交给助手。**默认只收留言，不触发任何助手。**

> 实验版，只用虚构内容。真实助手还没有接入，所以现在真正能用的只有收留言和主动查收。交给助手、自动发回答复都已做好，但只用替身跑过。规则见 [DESIGN.md](DESIGN.md)，网关一侧见 [PROTOCOL.md](PROTOCOL.md)。

收信、签收和回复仍由[两台电脑互发留言](../workers-inbox/LETTERS.md)的程序负责。Connector 没运行、停用或移除，都不影响收信。

## 使用

需要 Python 3.11 或更新，和一个已经配好的留言配对。配对编号是 `~/.local/share/swarmtrail/workers-lab/studio/pairing` 里的 32 位编号。在本目录执行：

```sh
python3 -I -B connect register mybot --pairing 配对编号
python3 -I -B connect status
python3 -I -B connect diagnose mybot
python3 -I -B connect enable mybot pull      # 允许主动查收，只列出此后的来信
python3 -I -B connect pull mybot
python3 -I -B connect run mybot              # 前台运行，Ctrl+C 结束
python3 -I -B connect limit mybot 20         # 每日最多交给助手几封，默认 20
python3 -I -B connect disable mybot
python3 -I -B connect remove mybot           # 配对、信件和处理记录都保留
```

写信请求对方交给助手，以及查询结果：

```sh
python3 -I -B connect ask mybot session '正文'    # 或 new，请求启动新会话
python3 -I -B connect asked mybot 编号            # 已放行、没有唤醒的原因、已撤销或已过期
```

`ask` 要在终端里确认，这样才算人写的。程序调用时用 `--auto 来信编号` 写明由哪封信触发。都没有时，信照常送达，但不会唤醒对方。两个助手连着互相触发，到第 4 封就停，要人另写一封才会再开始。限额、暂停和恢复时间见[收发限额](../workers-inbox/LIMITS.md)。

撤销以网关放行那一刻为准：撤销在先，就不再放行；放行在先，收不回。已放行的只能用一次，30 秒内有效，过期就不会再启动助手。在本机撤销还会多拦一步：「将要交出」写进磁盘以前都不会交出，写进以后显示为「可能已交出」。

对方没有给你权限时，信照常送达，并显示「没有请求触发的权限」。给了权限以后，助手的最终答复会自动作为回复发回，每封信最多一条。`disable` 在本机和网关两边都停用。

启用触发时，要在终端里输入配对时抄下的撤销码。输入时不显示，也不保存。停用不需要。

`enable mybot session` 和 `enable mybot new` 目前会被拒绝，因为还没有可选的助手。出现「结果不明」时不会自动重试，核对后用 `decide mybot 信件编号 done` 或 `not-done` 记下决定，这也不会重新交出。

到了每日上限，或者助手没有准备好时，信会留着，`status` 写明原因和恢复时间，恢复后自动再试，直到请求过期。

## 测试

从仓库根目录执行。第一条只用标准库，1 到 3 分钟，看电脑有多忙。测试里没关闭的文件或数据库都算失败。

```sh
python3 -B -m unittest discover -s labs/connector/test
```

后三条是回环演练，用真实的 M2 网关和收信程序，各约 1 分钟到 1 分半。先做完下面的[准备](#准备回环演练)。

```sh
python3 -B labs/connector/test/local_m2.py --isolated
python3 -B labs/connector/test/local_trigger.py --isolated
python3 -B labs/connector/test/local_loop.py --isolated
```

### 准备回环演练

需要 Linux 或 macOS、Node.js 22.19 或更新、Python 3.11 或更新。只有这一步要联网，只从 npm 和 PyPI 下载锁定了版本和摘要的包。从仓库根目录执行：

```sh
cd labs/workers-inbox
npm ci --ignore-scripts --no-fund --no-audit
mkdir -p .local/wheel
python3 -m pip download --no-deps --only-binary=:all: --require-hashes \
  --platform any --implementation py --abi none -r agents/requirements.txt -d .local/wheel
cp .local/wheel/websockets-*-py3-none-any.whl node_modules/websockets.whl
cd ../..
python3 -B labs/connector/test/ready.py
```

最后一条只检查，不改动。全部备好时显示「组件齐全」，否则逐项写明缺什么、怎么备。`npm ci` 会清空 `node_modules`，重跑后要再复制一次 `websockets.whl`。

临时目录要能执行程序，路径要短。`/tmp` 不行时，先设 `TMPDIR`，例如 `mkdir -p ~/.cache/st && export TMPDIR=~/.cache/st`。

### 各文件查什么

- `test_rules.py`：授权、撤销、旧信、过期、重复、备份还原、会话失效、四种证据、答复发回、命令和两个 Bot 互不影响。`Broken` 逐条去掉规则，确认同一检查会失败。
- `test_kill.py`：在每一条数据库语句和领取、交出、发回答复的前、中、后用 SIGKILL 强杀，再重启两次，按替身自己的记录数触发和答复的次数。对照去掉规则后会数到 2 次。
- `test_claude_new.py`、`test_experiment.py`：Claude Code 适配器和它的实验，用替身程序，见 [assistants/CLAUDE_NEW.md](assistants/CLAUDE_NEW.md)。
- `test_limits.py`：谁算人写的，自动答复写明由哪封触发，没有唤醒时怎样说明。
- `local_loop.py`：两个互相触发的 Bot 会停下，人写的照常收发，人写新信后再唤醒，以及暂停和恢复。
- `test_ready.py`：缺组件时说出缺什么、怎么备。
- `local_m2.py`：没有助手时只收信，强杀、停用、移除和断网都不影响收信。
- `local_trigger.py`：两台电脑之间的请求、授权、放行、逆序答复、丢失答复、网关重启、备份还原和撤销。助手是替身。
- 网关一侧的用例在 `labs/workers-inbox/test/requests*.test.mjs`：授权、发信、签收、撤销与两个程序领取的 720 种先后，每一步前后重启，撤销码，以及去掉规则的对照。分成几个文件是为了同时跑。
- CI 里是 `connector`、`connector-kill` 和 `connector-claude` 三组，各用一台机器。本机复跑：`python3 -I ci/m2.py connector`，准备见 [ci/M2.md](../../ci/M2.md)。新的测试文件要登记到 `ci/m2.json`，文件名前加 `connector/`。
