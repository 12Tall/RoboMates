#!/bin/sh
set -eu

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
JX_BIN=${JX:-${RBM_JX:-$(command -v jx || true)}}
if [ -z "$JX_BIN" ]; then
    CACHE_BASE="${XDG_CACHE_HOME:-$HOME/.cache}/rbm"
    if [ -d "$CACHE_BASE" ]; then
        JX_BIN=$(ls -t "$CACHE_BASE"/*/jx 2>/dev/null | head -n 1 || true)
    fi
fi
OUT_PATH=${1:-"$ROOT_DIR/dist/rbm"}

if [ -z "$JX_BIN" ] || [ ! -x "$JX_BIN" ]; then
    echo "错误：未找到可执行的 jx，请先设置 JX=/path/to/jx" >&2
    exit 1
fi

STAGE_DIR=$(mktemp -d)
trap 'rm -rf "$STAGE_DIR"' EXIT INT TERM

cp -L "$JX_BIN" "$STAGE_DIR/jx"
chmod +x "$STAGE_DIR/jx"
TAR_GZ="$STAGE_DIR/payload.tar.gz"
GZIP_LEVEL="${RBM_GZIP_LEVEL:-1}"
if command -v pigz >/dev/null 2>&1; then
    tar -cf - --exclude='__pycache__' --exclude='*.pyc' --exclude='*.pyo' \
        -C "$STAGE_DIR" jx -C "$ROOT_DIR" src assets | pigz -"$GZIP_LEVEL" > "$TAR_GZ"
else
    tar -cf - --exclude='__pycache__' --exclude='*.pyc' --exclude='*.pyo' \
        -C "$STAGE_DIR" jx -C "$ROOT_DIR" src assets | gzip -"$GZIP_LEVEL" > "$TAR_GZ"
fi

if command -v sha256sum >/dev/null 2>&1; then
    PAYLOAD_ID=$(sha256sum "$TAR_GZ" | cut -c1-16)
else
    PAYLOAD_ID=$(cksum "$TAR_GZ" | tr ' ' '-')
fi

OUT_DIR=$(dirname -- "$OUT_PATH")
mkdir -p "$OUT_DIR"
TMP_OUT="$OUT_DIR/.$(basename -- "$OUT_PATH").tmp.$$"
trap 'rm -rf "$STAGE_DIR" "$TMP_OUT"' EXIT INT TERM

cat > "$TMP_OUT" <<EOF
#!/bin/sh
set -eu

PAYLOAD_ID="$PAYLOAD_ID"
CACHE_BASE="\${XDG_CACHE_HOME:-\$HOME/.cache}/rbm"
BUNDLE_DIR="\$CACHE_BASE/\$PAYLOAD_ID"

if [ ! -f "\$BUNDLE_DIR/.ready" ]; then
    mkdir -p "\$CACHE_BASE"
    TMP_DIR="\$CACHE_BASE/.extract.\$\$"
    rm -rf "\$TMP_DIR"
    mkdir -p "\$TMP_DIR"
    ARCHIVE_LINE=\$(awk '/^__ARCHIVE_BELOW__\$/ {print NR + 1; exit 0}' "\$0")
    tail -n +"\$ARCHIVE_LINE" "\$0" | gzip -dc | tar -xf - -C "\$TMP_DIR"
    chmod +x "\$TMP_DIR/jx"
    : > "\$TMP_DIR/.ready"
    if [ -d "\$BUNDLE_DIR" ] && [ ! -f "\$BUNDLE_DIR/.ready" ]; then
        BROKEN_DIR="\$CACHE_BASE/.broken.\$\$"
        mv "\$BUNDLE_DIR" "\$BROKEN_DIR" 2>/dev/null || true
        rm -rf "\$BROKEN_DIR" 2>/dev/null || true
    fi
    if [ ! -e "\$BUNDLE_DIR" ] && mv "\$TMP_DIR" "\$BUNDLE_DIR" 2>/dev/null; then
        :
    else
        rm -rf "\$TMP_DIR"
    fi
fi

if [ "\${1:-}" = "--jx" ]; then
    shift
    exec "\$BUNDLE_DIR/jx" "\$@"
fi

export RBM_JX="\$BUNDLE_DIR/jx"
export RBM_MAIN="\$BUNDLE_DIR/src/main.jx"

if [ \$# -eq 0 ]; then
    exec "\$BUNDLE_DIR/jx" run "\$BUNDLE_DIR/src/main.jx" -- v2
fi

if [ "\${1:-}" = "--home" ] && [ \$# -eq 2 ]; then
    exec "\$BUNDLE_DIR/jx" run "\$BUNDLE_DIR/src/main.jx" -- --home "\$2" v2
fi

exec "\$BUNDLE_DIR/jx" run "\$BUNDLE_DIR/src/main.jx" -- "\$@"
__ARCHIVE_BELOW__
EOF

cat "$TAR_GZ" >> "$TMP_OUT"
chmod +x "$TMP_OUT"
mv -f "$TMP_OUT" "$OUT_PATH"

echo "已生成内置 jx 的独立 CLI：$OUT_PATH"
ls -lh "$OUT_PATH"
