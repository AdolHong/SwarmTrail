# 两台电脑互发留言

一台 Mac 和一台 Linux 之间写留言、回复。配对一次一直有效，直到你撤销。对方不在线时先存在云端，最多 30 天。程序不调用 AI，也不替任何一方启动助手。

> **附条件通过，仍只写虚构内容。** 2027-01-01 核定 M2 核心九项附条件通过，只限同一所有者、同版的 Mac 和 Linux 两端与网关、原来那套服务和那次配对、逐封确认的虚构内部通信。新人照本页自己安装还没有证实，见[验收记录](M2-ACCEPTANCE.md)。看到的与下面不符就停下，不要换名重装。正文在云端没有加密到只有你能看。

从上到下照做。【Mac】在程序目录的 `labs/workers-inbox` 里执行，【Linux】在 `~/swarmtrail` 里执行。平时怎么用、代理和报错见[补充说明](LETTERS-MORE.md)，写入、费用和清理的细节见[开通方案](LETTERS-PLAN.md)。

## 必须你本人做的

- 在浏览器里登录 Cloudflare 并授权，只选一个账户，只给[第 3 节](#3-安装只做一次)列的权限。账户从没用过 `workers.dev` 的，先到控制台 Workers 页面取一个子域名。
- 安装时看清每次提示，再输入 `yes`，**共 4 次**。不要让助手或脚本代输。
- 核对两台显示的指纹，把撤销码抄在纸上。
- 不想要了，自己到控制台删除。**程序不提供删除。**

## 1. 准备

| | Mac | Linux |
|---|---|---|
| 要有 | Python 3.11 或更新，**带 pip**；Node.js 22.19 或更新，带 npm；git | Python 3.11 或更新，不用装别的 |
| 检查 | `python3 --version; python3 -I -m pip --version; node --version; npm --version; git --version` | `python3 --version` |
| 账户 | Cloudflare 免费方案 | 不需要 |
| 平时靠代理上网的 | 先打开代理，在终端执行右边那一行 | `export HTTPS_PROXY=http://127.0.0.1:7890`，端口换成你的。每次打开终端都要执行 |

另备一张纸和一支笔。

**Mac 的 Python 提示「externally-managed-environment」**（Homebrew 装的常见）：不用处理，也不要加 `--break-system-packages`。程序只用 pip 下载一个核对过摘要的文件，放在自己的目录里，不往系统里装东西。如果检查那一行说没有 pip，换成 Homebrew 或 python.org 的 Python，它们自带。

## 2. 取得程序并核对【Mac】

交接消息里有三个值，各 40 位，名字不要弄混：

| 名称 | 是什么 | 单独查看 |
|---|---|---|
| 提交号 | 这一版的编号 | `git rev-parse HEAD` |
| 根目录树 | 整个仓库全部文件的编号 | `git rev-parse 'HEAD^{tree}'` |
| 留言目录树 | 只算 `labs/workers-inbox` 这个目录 | `git rev-parse HEAD:labs/workers-inbox` |

具体的值不写在本页，因为写进来它们就变了。找一个空目录，把等号后面换掉，整段粘贴：

```sh
COMMIT=换成提交号
ROOT=换成根目录树
LETTERS=换成留言目录树
(
  git clone -q --no-checkout https://github.com/AdolHong/SwarmTrail.git "SwarmTrail-$COMMIT" &&
  cd "SwarmTrail-$COMMIT" && git checkout -q --detach "$COMMIT" &&
  [ "$(git rev-parse HEAD 'HEAD^{tree}' HEAD:labs/workers-inbox)" = "$(printf '%s\n' "$COMMIT" "$ROOT" "$LETTERS")" ] &&
  [ -z "$(git status --porcelain --ignored)" ]
) && cd "SwarmTrail-$COMMIT/labs/workers-inbox" && echo "三个值都相符" ||
  { echo "核对没有通过，请停下，不要安装"; false; }
```

看到「三个值都相符」才继续。装过依赖以后再核对目录是否干净会不符，所以只在这时做。

## 3. 安装（只做一次）

### 登录之前先检查

首次登录、程序叫你重新登录、以后更新或重新配对，**都从这里开始**。在程序目录的 `labs/workers-inbox` 里整段粘贴：

```sh
found=$(
  for x in CLOUDFLARE_API_TOKEN CF_API_TOKEN CLOUDFLARE_API_KEY CF_API_KEY CLOUDFLARE_EMAIL CF_EMAIL \
    CLOUDFLARE_API_BASE_URL CF_API_BASE_URL CLOUDFLARE_AUTH_PROFILE CLOUDFLARE_API_HEADERS \
    CLOUDFLARE_ACCESS_CLIENT_ID CLOUDFLARE_ACCESS_CLIENT_SECRET CLOUDFLARE_COMPLIANCE_REGION \
    WRANGLER_CF_AUTHORIZATION_TOKEN WRANGLER_API_ENVIRONMENT WRANGLER_AUTH_DOMAIN WRANGLER_AUTH_URL \
    WRANGLER_TOKEN_URL WRANGLER_REVOKE_URL WRANGLER_CLIENT_ID; do
    printenv "$x" >/dev/null && echo "$x"
  done
  for x in .env .env.local; do
    if [ -e "$x" ] || [ -L "$x" ]; then echo "$x"; fi
  done
)
if [ -n "$found" ]; then
  echo "发现别的认证来源，请停下："; echo "$found"
else
  echo "没有别的认证来源。这个目录是："; pwd -P
  npx wrangler auth list
fi
```

它只看有没有设，只显示名字，不读也不显示内容，不改你的设置。后半段列出本机已有的登录：左边是名字，右边是绑定的目录。**这一步不用你的登录，也不碰账户**，但可能联网检查新版本、上报命令用量，并在你的用户目录里写缓存和日志。

| 看到什么 | 怎么做 |
|---|---|
| 没有 `swarmtrail`，这个目录也没有绑定别的名字 | 往下，登录 |
| `swarmtrail` 绑定的正是这个目录，而且**你本人确认**是以前为这个程序登录的 | **直接续用，不用重登**，跳到第 3 步 |
| 有 `swarmtrail`，但你说不清来历，或它绑定在别的目录、没有绑定目录 | 停下，告诉我们 |
| 这个目录绑定了别的名字 | 停下，告诉我们 |
| 发现别的认证来源 | 停下。wrangler 会先用它们。要不要去掉由你决定，比如换一个没有设它们的终端，再从头检查 |
| 报错、看不懂、拿不准 | 停下，告诉我们 |
| 续用以后，程序仍说登录不对 | 停下，告诉我们 |

**停下就是：不登录、不覆盖、不删除。** 同一个名字再建一次、同一个目录再绑定一次，wrangler 都会不提示就换掉原来的。只有上级目录绑定了别的名字时可以继续：这里用自己的，上级的不变。

### 登录

只有上表第一行才做。整段粘贴：

```sh
npx wrangler auth create swarmtrail --scopes account:read user:read workers_scripts:write &&
  npx wrangler auth activate swarmtrail
```

浏览器的授权页上**只选要安装的那一个账户**，选了两个程序会停下，用环境变量指明也不行。核对只有下面几项，再点同意。看到账单或别的权限，不要同意。

| 权限 | 给了程序什么 | 能不能去掉 |
|---|---|---|
| `account:read` | 看账户名称、成员等信息 | 不能，要用它确认是哪个账户 |
| `user:read` | 看你的邮箱，显示在屏幕上请你核对 | 不能 |
| `workers_scripts:write` | 新建、改、删**这个账户里所有的** Workers，看它们的运行日志，不只这一个服务 | 不能，平台没有更窄的。程序只写自己那一个 |
| `offline_access` | 登录过期后自动续，不是对账户的权限 | wrangler 自己申请，去不掉。平台不一定报告它，屏幕会写「含自动续期」或「没有报告是否能自动续期」，两种都能装 |

**你原来的 wrangler 登录不会被覆盖。** 这是另存的一份，只在这个目录里用。程序每次先核对这个目录绑定的正是它，不是就停下，不会用你别的登录。不要用不带 `--scopes` 的登录命令，它会申请包括账单在内的全部权限，程序见到就停下。

| 步 | 执行 | 看到什么算成功 |
|---|---|---|
| 1【Mac】 | `npm ci` | 没有 `ERR!` |
| 2【Mac】 | 上面的检查，需要时再登录 | 可以续用，或终端先显示 `Successfully logged in.`，再显示 `activated` |
| 3【Mac】 | `./trail pair install` | 问 4 次：先是生成密钥，不写账户。再是 3 次写入，建空服务、部署程序、打开公开入口，**各问一次**。最后显示 `"state":"installed"` |
| 4【Mac】 | `./trail pair bundle` | `bot-b.zip` 的位置和一行给 Linux 的命令。把文件传到 Linux 的主目录 |
| 5【Linux】 | 整段粘贴那一行，不用改字 | `bot-b.zip: OK，已解包到 ~/swarmtrail`，和下一步的两条命令。这时**还没有配对**。看到 `STOP: … not found` 是包没有传到主目录，看到 `FAILED` 是传坏了，重新传一次。看到「停下」就照它说的做，见[不顺利的时候](LETTERS-MORE.md#不顺利的时候) |

- **第一次提问之前**，程序先核对登录的人、账户和权限。前三项缺一项、多出表外的权限、账户不是正好一个、读不到，都停下不写，告诉你差在哪里。每次提示里都有这三样，请核对是你自己的。
- **输入 `yes` 之后**，程序会再只读核对一次。和刚才展示的不一样，或读不清，就不写，下次重新问你。
- **直接回车**就停在那一步。屏幕分开写明这次有没有写、上次看到的状态和时间。「上次看到」不代表现在，请到控制台核对。
- 继续就再执行一次 `./trail pair install`，已经写过的不会重写。

## 4. 配对　只做一次

| 步 | 执行 | 看到什么算成功 |
|---|---|---|
| 1【Linux】 | `python3 -I -B trail pair join` | 8 位指纹，和 `{` 开头的一行。把这一行发给 Mac |
| 2【Mac】 | `./trail pair approve` | 粘贴那一行，**核对指纹与 Linux 上的相同**，输入 `yes` |
| 3【Mac】 | 屏幕显示 8 组撤销码，**只显示这一次** | 抄在纸上，不存电脑、不拍照。再输入最后一组四位，看到「已配对」和一长行字 |
| 4【Linux】 | `python3 -I -B trail pair accept` | 粘贴那一长行，看到「已上线」 |

## 5. 试一次

Linux 把 `./trail` 换成 `python3 -I -B trail`。

| 做什么 | 执行 |
|---|---|
| 写 | `./trail pair say "你好，收到请回一句"`，核对后输入 `yes` |
| 看收到的 | `./trail pair inbox`，每条前面是编号 |
| 回复 | `./trail pair say "收到了" --reply 编号` |
| 看是否送达 | `./trail pair receipt 编号`，「对方已签收」就是送达 |
| 看两台的情况 | `./trail pair status` |
| 看限额，或暂停对方唤醒助手 | `./trail limits`，见[收发限额](LIMITS.md) |

两台各写一条、各回一条，都送到，就是装好了。

**装好后收回登录**【Mac】：`npx wrangler auth delete swarmtrail`。收发不需要它。以后更新程序或重新配对，再从[登录之前先检查](#登录之前先检查)做起。

- 这一条**删掉本机凭据，并尝试让平台作废**。平台没有答应，它也照样显示成功，所以不能当作平台已撤权。你别的 wrangler 登录还在本机，不受影响。
- 想确认，到控制台的[已授权应用](https://dash.cloudflare.com/profile/access-management/authorization)看 Wrangler 还在不在。**在那里撤销是按应用撤，你其他的 wrangler 登录可能一起失效**，还要用它们就不要点。能不能只撤这一份，现场待验。

## 免费额度

免费方案预计 0 元。超出每天的额度时平台拒绝请求，不扣费，留言暂停，北京时间早上 8 点恢复。额度由整个账户共用，**第一天请在控制台看一眼运行时长**，一个共用信箱整天不休眠时约占每天额度的 85.1%，配对簿、旧信箱和账户里别的用量另算。付费方案会计费，先告诉我们。算法见[花多少钱](LETTERS-PLAN.md#花多少钱)。

## 停用和清理

| 情况 | 执行 | 结果 |
|---|---|---|
| 停用 Linux，或 Linux 丢了 | 【Mac】`./trail pair revoke bot-b`，输入 `yes` 和撤销码 | 它立即不能收发。要再用就重新配对，不用重装 |
| Mac 丢了，或不再配对 | 【Linux】`python3 -I -B trail pair revoke bot-a`，输入 `yes` 和撤销码 | Mac 立即不能收发。**这套服务也不能再配新电脑**，重新配对没有用，要重新安装一套服务。Mac 丢了要换一台，见[换新 Mac](LETTERS-MORE.md#换新-mac) |
| 从云端彻底移除，或安装停在半路不想要了 | 你到 Cloudflare 控制台，删除屏幕上那个 `swarmtrail-` 开头的服务，再确认它的两个存储也已删除 | 网址失效。**撤销不会删除服务** |

**撤销之后**，两台的 `pair status` 都会写明原因和下一步。只撤销了 Linux：重新配对，不用重装，从第 4 节再做一次，Mac 要先有登录。撤销过 Mac，或两台都撤销了：要重新安装一套服务。**但原来那台 Mac 上还留着安装记录，`pair install` 会停下**，程序没有「重装」这一步，也不能恢复原来那套。请不要自己删记录，先告诉我们。

撤销 30 天后，云端的留言记录会清除，但**几项没有内容的运行标记会一直留着**，直到你在控制台删除服务，见[云端留多久](LETTERS-PLAN.md#云端留多久)。删除后平台最长 30 天内仍可能恢复，操作记录会留痕，见[怎样停用，会留下什么](LETTERS-PLAN.md#怎样停用会留下什么)。两台电脑上的记录要自己删。
