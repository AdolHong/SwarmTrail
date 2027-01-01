# 两台电脑互发留言：补充说明

照着做请看[使用说明](LETTERS.md)，这里是平时用得到的细节。哪些已核实、哪些没有证实，见[验收记录](M2-ACCEPTANCE.md)。休眠唤醒和开机自动上线都没有在真实的休眠、重启中证实。

## 每天怎么用

两台的命令相同。Linux 把 `./trail` 换成 `python3 -I -B trail`。

| 想做什么 | 执行 | 看到什么 |
|---|---|---|
| 写 | `./trail pair say "你好，收到请回一句"` | 核对收件人和内容，输入 `yes`。返回的 `key` 是这条的编号 |
| 看收到的 | `./trail pair inbox` | `b8392f7d  bot-a  你好，收到请回一句`。`bot-a` 是 Mac，`bot-b` 是 Linux |
| 不让收信程序一直开着，只收一次 | `./trail pair fetch` | 收下几条、签收几条，有没有更多。它会签收 |
| 回复 | `./trail pair say "收到了" --reply b8392f7d` | 先显示你回的是哪一条，核对后输入 `yes` |
| 看回的是哪条 | `./trail pair inbox` | `bot-b  回复 b8392f7d「你好，收到请回一句」  收到了` |
| 查我写的那条 | `./trail pair receipt 编号` | 「对方已签收」就是已送达。有回复会写「已回复」 |
| 不想让对方收到了 | `./trail pair cancel 编号` | 「已取消，未送达」。已经送达的收不回 |
| 看两台的情况 | `./trail pair status` | 谁在线、什么时候看到的，今天还能写几条。有一方被撤销后不显示条数，写明是谁。太久没有消息的写「待确认」 |
| 用网页看和写 | `./trail pair desk` | 打开只有本机能访问的页面 |

每台电脑 24 小时内最多写 200 条，每条最多 4000 字。


让自己写的程序来收发、取机器可读的结果，见[用命令行和程序收发留言](CLI.md)。

## 离线，再上线

- 下线：`./trail pair stop`。上线：`./trail pair start`。关机也一样。**配对都不变，不用重来。**
- 对方离线时照常写，会写明「离线」。对方上线后只收到一份，照样可以回复。
- 自己离线时写不了，程序会把原文还给你。
- **突然断网或断电后**，旧连接在云端最多还占 90 秒左右。这时会显示「正在连接，还没有确认」，等一两分钟会自己连上，不用处理。


## 开机后自动上线

默认关。打开：`./trail pair autostart on`。关闭：`./trail pair autostart off`。

登录系统后才启动，只启动收信程序，用上次手动上线时的代理。Linux 想在没人登录时也上线，要自己再执行 `loginctl enable-linger`。


## 撤销码怎样保管

- **只写在纸上，不要存进任何一台电脑，也不要拍照。** 以后停用一台电脑、换一个新码，都要用它。
- 拿到它的人不能看留言，也不能发，但如果还能用到其中一台电脑，就能把配对停掉。
- 想换新码：【Mac】`./trail pair recode`，先输入旧码。
- 丢了不影响收发，但不能再撤销或换码。要停用只能到 Cloudflare 控制台删除服务，见[停用](LETTERS.md#停用和清理)，再重新安装、重新配对。

## 停用以后

撤销后，对方已经收到的内容收不回来。没被撤销的那台，网页和命令都不能再写和回复，会写明「对方已被撤销」和下一步，也不再显示还能写几条，历史还可以看。云端的留言记录 30 天后清除，运行标记会一直留着，见[云端留多久](LETTERS-PLAN.md#云端留多久)。不要把程序目录复制到别的电脑上用，两边会抢收留言。

## 换新 Mac

Mac 丢了，换一台新的。旧服务不能再配新电脑，所以新 Mac 要另装一套服务，再和这台 Linux 重新配对。原来那台 Mac 装不了第二套，这里说的是另一台。

1. 【Linux】撤销旧 Mac：`python3 -I -B trail pair revoke bot-a`，要撤销码。
2. 【Linux】**先看旧信。** 收到的旧信，接入新配对后没有命令或网页能看，现在用 `pair desk` 看完或另存。自己写的旧信，以后只能用 `pair receipt 编号` 查，先记下编号。
3. 【Linux】执行 `pair autostart off` 和 `pair stop`，再把 `~/swarmtrail` 改名为 `~/swarmtrail-old`。不要删。**旧目录是早期版本，或分不出来的，第 2、3 步改做下面的[旧目录是早期版本](#旧目录是早期版本)。**
4. 【新 Mac】照[使用说明](LETTERS.md)第 1 到第 3 节安装，把新的 `bot-b.zip` 传到 Linux，换掉旧的那一份，按安装说明的解包步骤解开。
5. 照[使用说明](LETTERS.md)第 4 节配对。核对三处的网址相同：新 Mac 安装时显示的、`pair approve` 显示的、Linux 上 `pair status` 显示的。
6. 【Linux】`pair accept` 以后，屏幕会写登录后自动上线是开还是关。新配对默认关，要不要打开由你决定。

- **丢的那台 Mac 还存着 wrangler 登录的**（安装后没有按[使用说明](LETTERS.md)第 4 节末尾收回登录），尽快到 Cloudflare 控制台的[已授权应用](https://dash.cloudflare.com/profile/access-management/authorization)撤销 Wrangler。撤销配对不会收回它。你别的 wrangler 登录可能一起失效。
- **撤销码找不到**，就不能撤销旧 Mac，第 1 步做不了。先停在这里告诉我们，不要删记录。
- **旧服务会留在账户里**，程序不提供删除。新配对收发正常以后，想删就到控制台删，先核对名称是旧的那个。
- **等批准的时候**，Linux 分不出 Mac 批准没有，`pair status` 会把两种情况的下一步都写出来。登记的那一行丢了，在新目录里再执行 `pair join`，给的还是同一行。
- **一个程序目录只管它自己的那个服务。** 这一条只对带保护的版本成立，早期版本的旧目录不会自己停下。登记以后只在新的 `~/swarmtrail` 里执行命令。进错了目录，会改动的命令和网页里的发送、取消都会在动作之前停下，写「没有执行」，登记和配对都不变，已经批准的照样能接入。照屏幕上写的目录回去，再执行一次。`status`、`inbox`、`pending`、`receipt` 和 `desk` 仍可以看，只看本机记录，不问服务。
- **旧 Mac 还没撤销**，在新目录里不能登记。先回旧目录做第 1 步。
- **忘了第 3 步就换了目录**，旧目录带保护的不要紧。旧目录是早期版本的，不要在里面再执行任何命令，先告诉我们。带保护的，还没登记的，回 `~/swarmtrail-old` 执行 `pair autostart off` 和 `pair stop`。已经登记的，不用管，`pair accept` 会先停下旧的收信程序，关掉旧的自动上线，再接入新的。

### 旧目录是早期版本

早期版本不核对目录。换过去以后在旧目录里误执行 `pair join`，会顶掉新登记；误执行 `pair stop`、`pair autostart on`，作用的是新配对。**新旧两个目录都带保护，才会自己停下。**

怎样分辨，【Linux】执行：

```sh
grep -c 'class Misplaced' ~/swarmtrail/studio/shown.py
```

显示 `1` 是带保护的。显示别的，或拿不准，都按早期版本做，多做也没有坏处。先做完上面的第 1 步，撤销旧 Mac，再【Linux】依次做：

1. **看完旧信**，要留的另存，记下自己写的旧信的编号。换机以后没有查看收到的旧信的入口。
2. 关掉浏览器里所有的旧工作台网页。到每个还在运行旧程序的终端按 `Ctrl+C`。
3. 在 `~/swarmtrail` 里执行 `python3 -I -B trail pair autostart off`，再执行 `python3 -I -B trail pair stop`。
4. 整段粘贴下面这条命令，不用改任何字。它先核对收信、自动上线和旧程序都停了，再把 `~/swarmtrail` 改名为 `~/swarmtrail-old`，把里面的启动文件 `trail` 改名为 `trail.DO-NOT-RUN`。不删任何东西。

<!-- switch:aside -->
```sh
python3 -I -B -c '
import fcntl,json,os,sys
def stop(why): sys.exit("STOP, nothing was changed: "+why)
def fail(e): raise e
H=os.path.expanduser("~")
A,B=H+"/swarmtrail",H+"/swarmtrail-old"
T,N="/trail","/trail.DO-NOT-RUN"
S=H+"/.local/share/swarmtrail/workers-lab/studio"
U=H+"/.config/systemd/user"
for x in (B,A+N):
    if os.path.lexists(x): stop(x+" already exists")
if os.path.islink(A) or not os.path.isfile(A+T): stop(A+T+" not found")
try:
    now=json.load(open(S+"/pairing"))
    all=[x for x in os.listdir(S) if os.path.lexists(S+"/"+x+"/pairing")]
    if now not in all: raise ValueError("current pairing")
    for x in all:
        if json.load(open(S+"/"+x+"/pairing"))["space"] not in (x,): raise ValueError("pairing "+x)
        with open(S+"/"+x+"/lock") as f:
            try: fcntl.flock(f,fcntl.LOCK_SH|fcntl.LOCK_NB)
            except BlockingIOError: stop("still receiving, run pair stop first")
    for at,dirs,files in os.walk(U,onerror=fail) if os.path.lexists(U) else ():
        for x in dirs+files:
            if x.startswith("swarmtrail-lab-"): stop("autostart is on, run pair autostart off first: "+x)
    for p in os.listdir("/proc"):
        try:
            if not p.isdigit() or int(p)==os.getpid() or os.stat("/proc/"+p).st_uid-os.getuid(): continue
            words=open("/proc/"+p+"/cmdline","rb").read().split(b"\0")
        except (FileNotFoundError,ProcessLookupError): continue
        for x in words[1:]:
            if os.path.basename(x)==b"trail" and os.path.realpath(os.path.join(os.readlink("/proc/"+p+"/cwd"),x.decode()))==os.path.realpath(A+T): stop("the program is still running, close it first: process "+p)
except (OSError,ValueError,KeyError,TypeError) as e: stop("cannot tell the state: "+str(e))
try: os.rename(A+T,A+N)
except OSError as e: stop(str(e))
try: os.rename(A,B)
except OSError as e:
    os.rename(A+N,A+T)
    stop(str(e))
print("OK: kept in "+B+", trail is now trail.DO-NOT-RUN")
'
```

5. 看到 `OK` 开头的一行，才回到上面第 4 步，安装新 Mac 和解包。看到 `STOP`，什么都没有改：

| `STOP` 后面写着 | 怎么做 |
|---|---|
| `still receiving`、`autostart is on` | 再做第 3 步，然后重新粘贴 |
| `still running` | 还有旧工作台或旧命令开着，做第 2 步，然后重新粘贴。找不到是哪个，可以重启这台电脑，重启后不要再启动旧程序 |
| `already exists`、`not found`、`cannot tell the state` 和其他 | 停在这里，不要删，也不要自己改名，告诉我们 |

**改回来**　只在还没有解开新包时可以，例如还想看旧信。整段粘贴：

<!-- switch:back -->
```sh
python3 -I -B -c '
import json,os,sys
def stop(why): sys.exit("STOP, nothing was changed: "+why)
H=os.path.expanduser("~")
A,B=H+"/swarmtrail",H+"/swarmtrail-old"
T,N="/trail","/trail.DO-NOT-RUN"
S=H+"/.local/share/swarmtrail/workers-lab/studio"
for x in (A,B+T):
    if os.path.lexists(x): stop(x+" already exists")
if os.path.islink(B) or not os.path.isfile(B+N): stop(B+N+" not found")
try:
    if os.path.lexists(S+"/answer"): stop("a registration is open")
    now=json.load(open(S+"/"+json.load(open(S+"/pairing"))+"/pairing"))["issued"]["service"]
    if now not in (json.load(open(B+"/service.json"))["service"],): stop("this computer has moved on to another service")
except (OSError,ValueError,KeyError,TypeError) as e: stop("cannot tell the state: "+str(e))
try: os.rename(B,A)
except OSError as e: stop(str(e))
try: os.rename(A+N,A+T)
except OSError as e:
    os.rename(A,B)
    stop(str(e))
print("OK: back in "+A)
'
```

改回来以后，要接着换机，从本节第 1 步重新做。**解开新包以后，不要再改回来，也不要启动旧程序。**这条命令那时会停下，但手工改名它拦不住。

**挡不住的**　改名只让以后照旧命令启动的都找不到文件。已经在运行的程序和已打开的网页不会停，所以要先做第 2 步。故意运行 `trail.DO-NOT-RUN`，自己写代码调用 `studio` 里的程序，或另有一份旧程序、旧的 `bot-b.zip`，都不受影响。

## 不顺利的时候

| 看到 | 怎么做 |
|---|---|
| 「结果不明，可能已经入库」 | 用 `pair receipt 编号` 查。仍要发，就用原内容再写一条，对方可能收到两条 |
| 「没有发出，也没有保存」 | 原文就在下面，网络好了复制再发 |
| 「到期仍未收到签收，对方可能已存下」 | 对方可能看过。先问对方，再决定要不要重写 |
| 「无法核实，没有采用」 | 网关的答复和本机记录对不上。本机记录没有改动，过一会儿用 `pair receipt 编号` 再查，不要重发 |
| 留言写着「待核」 | 网关给过和本机记录对不上的答复，没有采用。程序会按原编号再查几次，对上了就自动去掉。一直不去掉就直接问对方，不要重发 |
| 「不能确定要回复哪一封」 | `--reply` 后面的编号是空的、不对，或对应好几条。用 `pair inbox` 核对。没有发出，也没有改成新留言 |
| 解包时说 `STOP: bot-b.zip not found in home directory` | 先把 Mac 上的 `bot-b.zip` 传到 Linux 的主目录，再粘贴一次 |
| 解包时说「~/swarmtrail 已经存在」 | 这台 Linux 以前装过。没有解包，原来的内容没有动。先不要删，也不要改名。在换新 Mac 的，从[换新 Mac](#换新-mac) 第 1 步做起。不是，或拿不准，告诉我们 |
| 解包时说「包里有」重复、越界或链接 | 包不对，没有解包。停下，告诉我们 |
| 安装或更新时说权限不一样、读不到权限 | 从[登录之前先检查](LETTERS.md#登录之前先检查)做起。权限见[登录给了什么权限](LETTERS-PLAN.md#登录给了什么权限) |
| 说发现别的认证来源 | 环境里设了别的 Cloudflare 认证，或程序目录里有 `.env`。程序还没有用任何登录。由你决定要不要去掉，再从[登录之前先检查](LETTERS.md#登录之前先检查)做起 |
| 找不到编号 | `pair pending` 列出还没有结果的 |
| 「正在连接，还没有确认」或「待确认」超过几分钟 | 确认代理开着，再 `pair stop`、`pair start` |
| 换了代理 | 设好新地址，再 `pair stop`、`pair start` |
| 「已写满 200 条」 | 这条没有发出。提示里写了什么时候能再写，收信不受影响 |
| 两台都连不上，写不了也收不了 | 可能是当天的免费次数用完了，见下 |
| 「版本不一致」 | 两台要用同一份程序。先不要重新配对，按[换版本](LOCAL-ISSUER.md#换版本)做 |
| 配对第 3 步没有等到结果 | 再执行一次 `./trail pair approve`，会接着原来那次 |

**网址是公开的。** 陌生人不带凭证反复访问，读不到任何内容，但会占用你账户每天的免费次数。最坏是当天的留言暂停，北京时间早上 8 点重新计数后恢复。免费方案不会因此扣费。


## 连接方式

程序沿用这台电脑已有的代理，不改任何设置，也不要求你关代理。

- 先看终端里的 `HTTPS_PROXY` 和 `NO_PROXY`，Mac 再看系统网络设置。上线那一刻读一次并记下，后台程序都照它走。
- 代理断了就报错重连，不会悄悄改成直连。直连不通也不会自己去找代理。
- 代理只帮忙接通，看不到内容。代理若要拆开加密，程序会拒绝。例外是你或公司已经把代理的证书装进系统并设为信任，那样程序分辨不出来。
- 只支持 `http://` 形式的地址，SOCKS 和自动代理脚本用不了。


## 先在一台电脑上看

不需要账户。先按[准备步骤](LOCAL-ISSUER.md#从干净副本复跑本机演练)装好依赖，然后执行：

```sh
npm run rehearse -- --isolated --steps
```

一台电脑扮演两端，每一步等你输入 `yes`，最后自动清理。看到「全部通过」就是走通了。它不能证明真实网络、真实代理和真实服务可用。
