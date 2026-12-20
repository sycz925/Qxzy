#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/python"
DST="$ROOT/resources/python"
fail=0
count=0

# 递归比对所有 .py（含 orchestrators/ factories/ 等子包），排除虚拟环境与缓存目录
list_py() {
  (cd "$1" && find . -type f -name '*.py' \
    -not -path '*/__pycache__/*' \
    -not -path '*/.venv/*' \
    -not -path './.venv/*' | sed 's|^\./||' | sort)
}

while IFS= read -r name; do
  [ -z "$name" ] && continue
  count=$((count + 1))
  if [ ! -f "$DST/$name" ]; then
    echo "❌ 缺少镜像: resources/python/$name"
    fail=1
  elif cmp -s "$SRC/$name" "$DST/$name"; then
    echo "✅ $name"
  else
    echo "❌ 不一致: python/$name ↔ resources/python/$name"
    fail=1
  fi
done < <(list_py "$SRC")

while IFS= read -r name; do
  [ -z "$name" ] && continue
  if [ ! -f "$SRC/$name" ]; then
    echo "❌ 孤儿文件: resources/python/$name"
    fail=1
  fi
done < <(list_py "$DST")

if [ "$fail" -ne 0 ]; then
  echo "Python 镜像校验失败：请逐字节同步 python/ 与 resources/python/（含子目录）"
  exit 1
fi
echo "Python 镜像逐字节一致：$count 个文件（含子目录）"
