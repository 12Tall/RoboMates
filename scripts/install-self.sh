#!/bin/sh
set -eu

export PYTHONDONTWRITEBYTECODE=1

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT_DIR"

SKIP_VERIFY=0
TARGET="${RBM_INSTALL_TARGET:-$HOME/.local/bin/rbm}"
while [ $# -gt 0 ]; do
    case "$1" in
        --skip-verify) SKIP_VERIFY=1 ;;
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

CACHE_BASE="${XDG_CACHE_HOME:-$HOME/.cache}/rbm"
mkdir -p "$CACHE_BASE"
LOCK_FILE="$CACHE_BASE/.install.lock"
if command -v flock >/dev/null 2>&1; then
    exec 9>"$LOCK_FILE"
    flock -x 9
fi

if [ "$SKIP_VERIFY" -eq 0 ]; then
    sh "$ROOT_DIR/scripts/verify.sh"
fi

DIST_BIN="$ROOT_DIR/dist/rbm"
sh "$ROOT_DIR/scripts/build-cli.sh" "$DIST_BIN"

smoke_test() {
    bin="$1"
    case "$bin" in
        */*) ;;
        *) bin="./$bin" ;;
    esac
    sdir=$(mktemp -d)
    rc=0
    HOME="$sdir/home" XDG_CACHE_HOME="$sdir/cache" "$bin" --jx --version >/dev/null 2>&1 || \
        HOME="$sdir/home" XDG_CACHE_HOME="$sdir/cache" "$bin" --jx help >/dev/null 2>&1 || rc=1
    if [ "$rc" -eq 0 ]; then
        out=$(printf '/tools\n/q\n' | HOME="$sdir/home" XDG_CACHE_HOME="$sdir/cache" "$bin" --home "$sdir/rbm-home" 2>&1) || rc=1
        case "$out" in
            *"项目环境与本机专业工具清单"*) ;;
            *) rc=1 ;;
        esac
    fi
    rm -rf "$sdir"
    return "$rc"
}

TARGET_DIR=$(dirname -- "$TARGET")
mkdir -p "$TARGET_DIR"
STAGE="$TARGET_DIR/.$(basename -- "$TARGET").stage.$$"
BACKUP="${TARGET}.bak"
trap 'rm -f -- "$STAGE"' EXIT INT TERM

cp "$DIST_BIN" "$STAGE"
chmod +x "$STAGE"

echo "[安装前] 隔离缓存冒烟检查..."
if ! smoke_test "$STAGE"; then
    echo "错误：新打包的 rbm 冒烟检查未通过，已中止安装" >&2
    exit 1
fi

HAD_PREV=0
if [ -f "$TARGET" ]; then
    cp -p "$TARGET" "$BACKUP"
    HAD_PREV=1
fi

mv -f "$STAGE" "$TARGET"

echo "[安装后] 校验已安装的 $TARGET ..."
if ! smoke_test "$TARGET"; then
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

echo "✓ 已安全安装新版 rbm 至 $TARGET"
if [ "$HAD_PREV" -eq 1 ]; then
    echo "  旧版已备份至 $BACKUP（如需手动回滚：cp -f \"$BACKUP\" \"$TARGET\"）"
fi
echo "  请退出当前 rbm 并重新打开以切换到新版本。"
