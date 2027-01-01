# Connector

装在自己电脑上的小程序，替一个已有的 Bot 看信，并按你的设置决定要不要交给助手。**默认只收留言，不触发任何助手。**

> 实验版，只用虚构内容。真实助手还没有接入，M2 网关也还不能授权触发，所以现在真正能用的只有收留言和主动查收。原因和规则见 [DESIGN.md](DESIGN.md)。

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
python3 -I -B connect disable mybot
python3 -I -B connect remove mybot           # 配对、信件和处理记录都保留
```

`enable mybot session` 和 `enable mybot new` 目前会被拒绝。出现「结果不明」时不会自动重试，核对后用 `decide mybot 信件编号 done` 或 `not-done` 记下决定，这也不会重新交出。

## 测试

从仓库根目录执行。前一条只用标准库，约 15 秒。后一条另需 `labs/workers-inbox` 的离线组件，用真实的 M2 网关和收信程序在本机回环上跑，约 12 秒。

```sh
python3 -B -m unittest discover -s labs/connector/test
python3 -B labs/connector/test/local_m2.py --isolated
```

- `test_rules.py`：授权、撤销、旧信、过期、重复、会话失效、四种证据、命令和两个 Bot 互不影响。`Broken` 逐条去掉规则，确认同一检查会失败。
- `test_kill.py`：在每一条数据库语句和每次交出的前、中、后用 SIGKILL 强杀，再重启两次，按替身助手自己的记录数触发次数。两个对照分别改成「事后才记」和「不明就重试」，都会数到 2 次。
