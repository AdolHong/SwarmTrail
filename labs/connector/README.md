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
python3 -I -B connect disable mybot
python3 -I -B connect remove mybot           # 配对、信件和处理记录都保留
```

写信请求对方交给助手，以及查询结果：

```sh
python3 -I -B connect ask mybot session '正文'    # 或 new，请求启动新会话
python3 -I -B connect asked mybot 编号            # 已放行、没有权限、已撤销或已过期
```

对方没有给你权限时，信照常送达，并显示「没有请求触发的权限」。给了权限以后，助手的最终答复会自动作为回复发回，每封信最多一条。`disable` 在本机和网关两边都停用。

`enable mybot session` 和 `enable mybot new` 目前会被拒绝，因为还没有可选的助手。出现「结果不明」时不会自动重试，核对后用 `decide mybot 信件编号 done` 或 `not-done` 记下决定，这也不会重新交出。

## 测试

从仓库根目录执行。第一条只用标准库，约 1 分钟。后两条另需 `labs/workers-inbox` 的离线组件，用真实的 M2 网关和收信程序在本机回环上跑，各不到 1 分钟。

```sh
python3 -B -m unittest discover -s labs/connector/test
python3 -B labs/connector/test/local_m2.py --isolated
python3 -B labs/connector/test/local_trigger.py --isolated
```

- `test_rules.py`：授权、撤销、旧信、过期、重复、备份还原、会话失效、四种证据、答复发回、命令和两个 Bot 互不影响。`Broken` 逐条去掉规则，确认同一检查会失败。
- `test_kill.py`：在每一条数据库语句和领取、交出、发回答复的前、中、后用 SIGKILL 强杀，再重启两次，按替身自己的记录数触发和答复的次数。对照去掉规则后会数到 2 次。
- `local_m2.py`：没有助手时只收信，强杀、停用、移除和断网都不影响收信。
- `local_trigger.py`：两台电脑之间的请求、授权、放行、逆序答复、丢失答复、网关重启、备份还原和撤销。助手是替身。
- 网关一侧的用例在 `labs/workers-inbox/test/requests.test.mjs`：授权、发信、签收、撤销与两个程序领取的 720 种先后，每一步前后重启，以及去掉规则的对照。
