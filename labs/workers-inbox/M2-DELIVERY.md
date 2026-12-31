# M2 工作台的内部交付

M2 工作台以**固定提交的干净源码副本**在内部交付，不另做安装包，也不并入主项目轮包。只给已获准的验收者，不是发布，**线上首装仍未开放**。候选里有什么、哪些没通过，见 [CANDIDATE.md](CANDIDATE.md)。

按本文走通，只说明这份副本能装好、能跑本机演练，**不代表新人自助安装通过**，也不代表真机、外网或真实模型可用。

## 1. 收到什么

交验消息会给出四个值。提交号没法写进它自己的提交里，所以本文不写具体值，也不要从分支名去猜。

| 值 | 交付方怎样得到 |
|---|---|
| 完整提交号，40 位 | `git rev-parse HEAD` |
| 整个仓库的目录摘要 | `git rev-parse "HEAD^{tree}"` |
| 工作台目录的摘要 | `git rev-parse HEAD:labs/workers-inbox` |
| 源码包的 SHA-256 | `git archive --format=tar --prefix=swarmtrail/ HEAD \| sha256sum` |

交付方先确认 `git status --porcelain` 没有输出。

## 2. 取得并核对

需要 Git。来源是公开仓库，或交付方给的 `git bundle` 文件。提交还没有推送时，只有后一种能用。新建一个空目录，在里面执行，把等号后面换成收到的值：

```sh
COMMIT=换成40位提交号
SOURCE=https://github.com/AdolHong/SwarmTrail.git   # 或 bundle 文件的路径
git clone --no-checkout "$SOURCE" swarmtrail
cd swarmtrail
git checkout --detach "$COMMIT"
```

逐项与收到的值比对，**有一项不同就停下**：

```sh
git rev-parse HEAD
git rev-parse "HEAD^{tree}"
git rev-parse HEAD:labs/workers-inbox
git fsck --full --no-dangling
git status --porcelain --ignored
```

`git fsck` 不应报错，最后一条应当没有输出，表示没有改动，也没有别人留下的依赖或本机记录。源码包的摘要用同一条命令核对，Mac 上把 `sha256sum` 换成 `shasum -a 256`。源码包的摘要可能随 Git 版本不同，前三项以 Git 对象为准。

这些只能证明副本与那个提交相同。提交是否可信，要看交验消息是否来自你信得过的人。

## 3. 准备依赖

```sh
cd labs/workers-inbox
```

环境要求见[准备电脑](LOCAL-ISSUER.md#准备电脑)。接着做[第 2 步，安装主依赖](LOCAL-ISSUER.md#第-2-步安装主依赖)和[第 3 步，准备通信轮包](LOCAL-ISSUER.md#第-3-步准备通信轮包)。两步都要联网，只装锁定的版本：

| 依赖 | 由什么锁定 |
|---|---|
| Miniflare、workerd、wrangler 和间接依赖 | `package-lock.json`，每个包都有摘要 |
| websockets 17.4 | `agents/requirements.txt` 里的 SHA-256 |

第 3 步放好的轮包只供演练。工作台和测试还要求 Python 能直接导入 websockets，用同一个轮包在本目录建一个单独环境，不联网，也不改系统的 Python：

```sh
mkdir -m 700 .local
python3 -m venv .local/venv
.local/venv/bin/python -m pip install --no-index --no-deps --require-hashes -r agents/requirements.txt --find-links "$W"
```

`$W` 是第 3 步的临时目录，要在同一个终端里做。`.local` 只能由本人读写，权限不是 700 时程序会报 `not_private`。

## 4. 验证

先验证，再启动工作台。启动失败留下的窗口会影响测试。

```sh
npm test
.local/venv/bin/python -I -B -m unittest discover -s test
```

临时目录要能运行程序，否则先把 `TMPDIR` 指向一个可以的短路径。完整套件和已知失败见 [CANDIDATE.md](CANDIDATE.md#复查命令)。

## 5. 启动

| 想做什么 | 命令 | 还需要什么 |
|---|---|---|
| 在一台电脑上走完两轮收发 | `npm run rehearse -- --isolated` | 不需要账户和模型 |
| 打开本机工作台 | `.local/venv/bin/python -I -B trail start --local` | 本机已有固定摘要的模型和推理程序，家目录路径要短 |
| 真实双机或三端窗口 | 不在本次交付范围 | 要另行批准，按 [M2-ACCEPTANCE.md](M2-ACCEPTANCE.md) 进行 |

**没有模型就不要启动工作台。** 程序不会自动下载，会停在 `model_missing`。启动半途失败会留下一个没有证实停用的本机窗口，之后 `trail stop` 也会一直报 `stop_incomplete`，再次启动会沿用这个窗口。直接用系统的 `python3`、缺少 websockets 时，提示是「缺少试用依赖」，同样会留下窗口。

## 6. 换版本

每个版本各用一个目录，不要在原目录里换提交，也不要用另一个版本打开原窗口。

1. 停止新委托，等在途项结清，记下 `./trail pending` 里还没确认的项目。
2. 在当前目录运行 `./trail stop`，关闭窗口。
3. 网关和全部设备换成同一版本，再新开窗口。

规则见 [LEASE-DECISIONS.md](LEASE-DECISIONS.md#一个窗口只用一个版本)。只跑过演练的，删掉这个目录即可，演练不留下窗口。
