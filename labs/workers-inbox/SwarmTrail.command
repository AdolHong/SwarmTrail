#!/bin/zsh -f
# Finder launches with a minimal environment. Use the same script as the terminal.
set -eu
cd -- "${0:A:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export PYTHONDONTWRITEBYTECODE=1
umask 077
if (( $# == 0 )); then
  set -- start
fi
if ! command -v python3 >/dev/null || ! command -v node >/dev/null; then
  echo "本机缺少 Python 或 Node，请看 STUDIO.md 中的准备说明。" >&2
  exit 1
fi
exec python3 -I -B trail "$@"
