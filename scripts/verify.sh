#!/bin/sh
set -eu

export PYTHONDONTWRITEBYTECODE=1

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT_DIR"

FULL=0
if [ "${1:-}" = "--full" ] || [ "${1:-}" = "--all" ]; then
    FULL=1
fi

resolve_jx() {
    cand="${JX:-${RBM_JX:-}}"
    if [ -z "$cand" ]; then
        cand=$(command -v jx 2>/dev/null || true)
    fi
    if [ -z "$cand" ]; then
        cache_base="${XDG_CACHE_HOME:-$HOME/.cache}/rbm"
        if [ -d "$cache_base" ]; then
            cand=$(ls -t "$cache_base"/*/jx 2>/dev/null | head -n 1 || true)
        fi
    fi
    if [ -z "$cand" ] || [ ! -x "$cand" ]; then
        echo "错误：未找到可执行的 jx（请设置 JX 或 RBM_JX，或先安装 rbm）" >&2
        exit 1
    fi
    if command -v readlink >/dev/null 2>&1; then
        readlink -f "$cand"
    else
        case "$cand" in
            /*) printf '%s\n' "$cand" ;;
            *) printf '%s/%s\n' "$ROOT_DIR" "$cand" ;;
        esac
    fi
}

JX_BIN=$(resolve_jx)
echo "[1/4] Python 语法检查..."
python3 -c 'import sys, pathlib
for path in sys.argv[1:]:
    compile(pathlib.Path(path).read_bytes(), path, "exec")' src/v2/tty_host.py tests/v2_pty.py

echo "[2/4] JX 严格检查（入口、全量 v2 模块与全部测试）..."
for f in src/main.jx src/doctor.jx src/v2/*.jx tests/*.jx; do
    [ -f "$f" ] || continue
    "$JX_BIN" check "$f" --strict >/dev/null
done

if [ "$FULL" -eq 1 ]; then
    echo "[3-4/4] 全量离线回归、临时打包与真实终端（PTY）测试..."
    "$JX_BIN" run tests/all.jx -- "$JX_BIN"
else
    echo "[3/4] 新版离线回归测试..."
    "$JX_BIN" run tests/v2_core.jx
    "$JX_BIN" run tests/v2_engine.jx
    "$JX_BIN" run tests/v2_ui.jx -- "$JX_BIN"
    echo "[4/4] 临时打包并运行真实终端（PTY）测试..."
    python3 tests/v2_pty.py --build "$JX_BIN"
fi

echo "✓ 自举核验全部通过（JX=$JX_BIN）"
