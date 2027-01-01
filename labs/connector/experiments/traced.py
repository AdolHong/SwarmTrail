"""Reads what strace wrote. One file per process (-ff), file descriptors with their paths (-y)."""
from pathlib import Path
import os
import re

CALLS="open,openat,openat2,execve,connect,sendto,sendmsg,sendmmsg,chdir,io_uring_setup"
OPEN=re.compile(r'^(open|openat|openat2)\((?:(AT_FDCWD|\d+)(?:<([^>]*)>)?, )?"((?:[^"\\]|\\.)*)"(.*)$')
RESULT=re.compile(r"\) += (-?\d+|\?)")


def command(program,folder): return [program,"-ff","-y","-o",str(Path(folder)/"t"),"-e","trace="+CALLS]


def text(quoted): return quoted.encode("latin-1","replace").decode("unicode_escape").encode("latin-1","replace").decode("utf-8","replace")


def read(folder,place):
    """opened: paths that were really opened. asked: addresses, also of attempts that failed. blind: reasons why something may be missing."""
    opened,asked,blind,ran=set(),set(),set(),0
    for path in Path(folder).iterdir():
        for line in path.read_text(errors="replace").splitlines():
            line=re.sub(r"^\d+ +","",line)
            end=RESULT.findall(line)
            worked=bool(end) and not end[-1].startswith("-") and end[-1]!="?"
            if line.startswith("execve("): ran+=worked
            elif line.startswith("io_uring_setup("):
                if worked: blind.add("程序用了 io_uring，它打开的文件不会出现在记录里")
            elif line.startswith("chdir("):
                if worked: blind.add("程序换过目录，相对路径无法还原")
            elif m:=OPEN.match(line):
                if not worked: continue
                name=text(m[4])
                if not name.startswith("/"):
                    base=m[3] or (place if m[2] in (None,"AT_FDCWD") else None)
                    if not base:
                        blind.add("有相对路径无法还原")
                        continue
                    name=base+"/"+name
                opened.add(os.path.normpath(name))
            elif re.match(r"(connect|sendto|sendmsg|sendmmsg)\(",line):
                for port,v4 in re.findall(r'sin_port=htons\((\d+)\), sin_addr=inet_addr\("([^"]+)"\)',line): asked.add(v4+":"+port)
                for port,v6 in re.findall(r'sin6_port=htons\((\d+)\).*?inet_pton\(AF_INET6, "([^"]+)"',line): asked.add("["+v6+"]:"+port)
                if worked:
                    for name in re.findall(r'sun_path=(@?"[^"]*")',line): asked.add("unix:"+name.replace('"',""))
    return dict(opened=opened,asked=asked,blind=blind,ran=ran)
