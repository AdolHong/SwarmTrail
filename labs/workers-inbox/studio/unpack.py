"""Unpacks bot-b.zip on a computer that has nothing but Python. It travels inside the package. The line that `pair bundle` prints
reads the file once, compares its SHA-256, and only then runs this on those same bytes. So it imports nothing of the program."""
import io
import os
import stat
import sys
import tempfile
import zipfile


def need(ok,why):
    if not ok: sys.exit("停下：没有解包，"+why)


def unpack(data):
    """All of it or nothing. The folder gets its name when everything is in it, and one that is there is never touched."""
    # Where the terminal cannot show these words, they come out spelled. It is no reason to fail after everything is done.
    sys.stdout.reconfigure(errors="backslashreplace")
    home=os.path.expanduser("~")
    to=home+"/swarmtrail"
    need(not os.path.lexists(to),"~/swarmtrail 已经存在，里面的内容没有动。这台电脑可能以前装过，先不要删，也不要改名。"
         "如果是在换新 Mac，请在 Mac 的程序目录里打开 LETTERS-MORE.md，从「换新 Mac」一节的第 1 步做起。不是，或拿不准，请联系我们。")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as pack, tempfile.TemporaryDirectory(prefix=".swarmtrail-",dir=home) as tmp:
            files=pack.infolist()
            need(len(files)==len({x.filename for x in files}),"包里有重复的文件名。请联系我们。")
            for x in files:
                need(not {"",".",".."}&{*x.filename.split("/")},"包里有越界的路径。请联系我们。")
                need(stat.S_IFMT(x.external_attr>>16) in (0,stat.S_IFREG),"包里有链接或特殊文件。请联系我们。")
            new=tmp+"/new"
            os.mkdir(new)
            for x in files:
                path=new+"/"+x.filename
                os.makedirs(os.path.dirname(path),exist_ok=True)
                with open(path,"xb") as f: f.write(pack.read(x))
                os.chmod(path,x.external_attr>>16&0o777)
            os.chmod(new,0o700)
            os.rename(new,to)
    except (Exception,KeyboardInterrupt) as e: need(False,"中途出错（"+type(e).__name__+"），没有留下半份。请核对磁盘空间和主目录的权限，再执行一次。")
    print("bot-b.zip: OK，已解包到 ~/swarmtrail。还没有配对。\n下一步，依次执行：\n  cd ~/swarmtrail\n  python3 -I -B trail pair join")
