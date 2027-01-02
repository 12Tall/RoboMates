#!/bin/sh
set -eu

export PYTHONDONTWRITEBYTECODE=1

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT_DIR"

SKIP_VERIFY=0
FORCE_VERIFY=0
DEV_MODE=0
TARGET="${RBM_INSTALL_TARGET:-$HOME/.local/bin/rbm}"
while [ $# -gt 0 ]; do
    case "$1" in
        --skip-verify) SKIP_VERIFY=1 ;;
        --force-verify) FORCE_VERIFY=1 ;;
        --dev) DEV_MODE=1 ;;
        --target)
            shift
            [ $# -gt 0 ] || { echo "错误：--target 缺少路径参数" >&2; exit 2; }
            TARGET="$1"
            ;;
        *) TARGET="$1" ;;
    esac
    shift
done

case "$TARGET" in
    */*) ;;
    *) TARGET="./$TARGET" ;;
esac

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

compute_tree_stamp() {
    jx_path="$1"
    python3 - "$ROOT_DIR" "$jx_path" <<'PY'
import hashlib, os, sys
root, jx_path = sys.argv[1], sys.argv[2]
h = hashlib.sha256()
try:
    st = os.stat(jx_path)
    h.update(f"jx:{jx_path}:{st.st_size}:{st.st_mtime_ns}\n".encode())
except OSError:
    h.update(f"jx:{jx_path}\n".encode())
for sub in ("src", "assets", "tests", "scripts"):
    base = os.path.join(root, sub)
    if not os.path.isdir(base):
        continue
    for cur, dirs, files in os.walk(base):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for fn in sorted(files):
            if fn.endswith((".pyc", ".pyo")):
                continue
            p = os.path.join(cur, fn)
            rel = os.path.relpath(p, root)
            h.update(rel.encode("utf-8", "replace"))
            h.update(b"\0")
            try:
                with open(p, "rb") as f:
                    h.update(f.read())
            except OSError:
                pass
            h.update(b"\0")
print(h.hexdigest()[:24])
PY
}

CACHE_BASE="${XDG_CACHE_HOME:-$HOME/.cache}/rbm"
mkdir -p "$CACHE_BASE"
LOCK_FILE="$CACHE_BASE/.install.lock"
if command -v flock >/dev/null 2>&1; then
    exec 9>"$LOCK_FILE"
    flock -x 9
fi

JX_BIN=$(resolve_jx)
export JX="$JX_BIN"

if [ "$SKIP_VERIFY" -eq 0 ]; then
    NEED_VERIFY=1
    if [ "$FORCE_VERIFY" -eq 0 ] && [ -f "$CACHE_BASE/.verified-stamp" ]; then
        CUR_STAMP=$(compute_tree_stamp "$JX_BIN" 2>/dev/null || true)
        PREV_STAMP=$(cat "$CACHE_BASE/.verified-stamp" 2>/dev/null || true)
        if [ -n "$CUR_STAMP" ] && [ "$CUR_STAMP" = "$PREV_STAMP" ]; then
            echo "✓ 源码自上次 verify.sh 通过后未改动，跳过重复核验（强制重跑可加 --force-verify）"
            NEED_VERIFY=0
        fi
    fi
    if [ "$NEED_VERIFY" -eq 1 ]; then
        sh "$ROOT_DIR/scripts/verify.sh"
    fi
fi

TARGET_DIR=$(dirname -- "$TARGET")
mkdir -p "$TARGET_DIR"
STAGE="$TARGET_DIR/.$(basename -- "$TARGET").stage.$$"
BACKUP="${TARGET}.bak"
SMOKE_DIR=$(mktemp -d)
trap 'rm -rf -- "$STAGE" "$SMOKE_DIR"' EXIT INT TERM

if [ "$DEV_MODE" -eq 1 ]; then
    cat > "$STAGE" <<EOF
#!/bin/sh
set -eu
if [ "\${1:-}" = "--jx" ]; then
    shift
    exec "$JX_BIN" "\$@"
fi
export RBM_JX="$JX_BIN"
export RBM_MAIN="$ROOT_DIR/src/main.jx"
if [ \$# -eq 0 ]; then
    exec "$JX_BIN" run "$ROOT_DIR/src/main.jx" -- v2
fi
if [ "\${1:-}" = "--home" ] && [ \$# -eq 2 ]; then
    exec "$JX_BIN" run "$ROOT_DIR/src/main.jx" -- --home "\$2" v2
fi
exec "$JX_BIN" run "$ROOT_DIR/src/main.jx" -- "\$@"
EOF
    chmod +x "$STAGE"
else
    DIST_BIN="$ROOT_DIR/dist/rbm"
    sh "$ROOT_DIR/scripts/build-cli.sh" "$DIST_BIN"
    cp "$DIST_BIN" "$STAGE"
    chmod +x "$STAGE"
fi

smoke_test() {
    bin="$1"
    tag="$2"
    case "$bin" in
        */*) ;;
        *) bin="./$bin" ;;
    esac
    rc=0
    HOME="$SMOKE_DIR/home-$tag" XDG_CACHE_HOME="$SMOKE_DIR/cache" "$bin" --jx --version >/dev/null 2>&1 || \
        HOME="$SMOKE_DIR/home-$tag" XDG_CACHE_HOME="$SMOKE_DIR/cache" "$bin" --jx help >/dev/null 2>&1 || rc=1
    if [ "$rc" -eq 0 ]; then
        out=$(printf '/tools\n/q\n' | HOME="$SMOKE_DIR/home-$tag" XDG_CACHE_HOME="$SMOKE_DIR/cache" "$bin" --home "$SMOKE_DIR/rbm-$tag" 2>&1) || rc=1
        case "$out" in
            *"项目环境与本机专业工具清单"*) ;;
            *) rc=1 ;;
        esac
    fi
    return "$rc"
}

echo "[安装前] 隔离缓存冒烟检查..."
if ! smoke_test "$STAGE" pre; then
    echo "错误：新构建的 rbm 冒烟检查未通过，已中止安装" >&2
    exit 1
fi

HAD_PREV=0
if [ -f "$TARGET" ]; then
    cp -p "$TARGET" "$BACKUP"
    HAD_PREV=1
fi

mv -f "$STAGE" "$TARGET"

echo "[安装后] 校验已安装的 $TARGET ..."
if ! smoke_test "$TARGET" post; then
    echo "错误：安装后冒烟检查失败，正在自动回滚..." >&2
    if [ "$HAD_PREV" -eq 1 ] && [ -f "$BACKUP" ]; then
        mv -f "$BACKUP" "$TARGET"
        echo "已自动回滚至备份版本：$TARGET" >&2
    else
        rm -f -- "$TARGET"
        echo "已清理未通过校验的安装文件：$TARGET" >&2
    fi
    exit 1
fi

if [ "$DEV_MODE" -eq 1 ]; then
    echo "✓ 已安装开发直连版 rbm 至 $TARGET（改动 src/ 即刻生效，发布前请运行不带 --dev 的 install-self.sh）"
else
    echo "✓ 已安全安装新版 rbm 至 $TARGET"
fi
if [ "$HAD_PREV" -eq 1 ]; then
    echo "  旧版已备份至 $BACKUP（如需手动回滚：cp -f \"$BACKUP\" \"$TARGET\"）"
fi
echo "  请退出当前 rbm 并重新打开以切换到新版本。"
