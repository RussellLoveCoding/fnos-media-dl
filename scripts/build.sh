#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

chmod +x fnos/cmd/* fnos/app/server/app.py
python3 -m py_compile fnos/app/server/app.py
if command -v node >/dev/null 2>&1; then
  node --check fnos/app/server/static/app.js
fi

if ! command -v fnpack >/dev/null 2>&1; then
  echo "未找到 fnpack，请先从 https://static2.fnnas.com/fnpack/ 下载 fnpack-1.2.3 并加入 PATH。"
  exit 1
fi

VER=$(grep -E '^version' fnos/manifest | awk -F'=' '{print $2}' | tr -d '[:space:]')
mkdir -p dist
(cd fnos && fnpack build)
mv -f fnos/media-dl.fpk "dist/media-dl-${VER}.fpk"
(cd dist && sha256sum "media-dl-${VER}.fpk" > "media-dl-${VER}.fpk.sha256")
echo "构建完成: dist/media-dl-${VER}.fpk"
