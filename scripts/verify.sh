#!/bin/sh
set -eu

export PYTHONDONTWRITEBYTECODE=1

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT_DIR"

FULL=0
FAST=0
while [ $# -gt 0 ]; do
    case "$1" in
        --full|--all) FULL=1 ;;
        --fast|--quick) FAST=1 ;;
    esac
    shift
done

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

JX_BIN=$(resolve_jx)
echo "[1/4] Python 语法检查..."
python3 -c 'import sys, pathlib
for path in sys.argv[1:]:
    compile(pathlib.Path(path).read_bytes(), path, "exec")' src/v2/tty_host.py tests/v2_pty.py

echo "[2/4] JX 严格检查（并行校验入口、全量 v2 模块与全部测试）..."
python3 - "$JX_BIN" <<'PY'
import concurrent.futures, glob, os, subprocess, sys

jx = sys.argv[1]
files = []
for pat in ("src/main.jx", "src/doctor.jx", "src/v2/*.jx", "tests/*.jx"):
    files.extend(sorted(glob.glob(pat)))
files = [f for f in files if os.path.isfile(f)]

def check_one(path: str):
    r = subprocess.run([jx, "check", path, "--strict"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return path, r.returncode, r.stderr.decode("utf-8", "replace")

workers = min(len(files) or 1, os.cpu_count() or 4)
failed = []
with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
    for path, rc, err in ex.map(check_one, files):
        if rc != 0:
            failed.append((path, rc, err))
if failed:
    for path, rc, err in failed:
        sys.stderr.write(f"jx check 失败 ({rc}): {path}\n{err}\n")
    sys.exit(1)
PY

if [ "$FULL" -eq 1 ]; then
    echo "[3-4/4] 全量离线回归、打包与真实终端（PTY）测试..."
    "$JX_BIN" run tests/all.jx -- "$JX_BIN"
elif [ "$FAST" -eq 1 ]; then
    echo "[3-4/4] 快速并行验证（核心单测 + 真终端 PTY）..."
    python3 - "$JX_BIN" <<'PY'
import concurrent.futures, subprocess, sys

jx = sys.argv[1]
jobs = [
    ("v2_core", [jx, "run", "tests/v2_core.jx"]),
    ("v2_pty", [sys.executable, "tests/v2_pty.py", "--dev", jx]),
]

def run_job(item):
    name, cmd = item
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return name, r.returncode, r.stdout.decode("utf-8", "replace")

failed = False
with concurrent.futures.ThreadPoolExecutor(max_workers=len(jobs)) as ex:
    for name, rc, out in ex.map(run_job, jobs):
        if out:
            sys.stdout.write(out if out.endswith("\n") else out + "\n")
        if rc != 0:
            sys.stderr.write(f"测试套件失败：{name} (exit {rc})\n")
            failed = True
if failed:
    sys.exit(1)
PY
    echo "✓ 快速核验通过（JX=$JX_BIN）"
    exit 0
else
    echo "[3-4/4] 并行运行离线回归（core / engine / ui）与真实终端（PTY）测试..."
    python3 - "$JX_BIN" <<'PY'
import concurrent.futures, subprocess, sys

jx = sys.argv[1]
jobs = [
    ("v2_core", [jx, "run", "tests/v2_core.jx"]),
    ("v2_engine", [jx, "run", "tests/v2_engine.jx"]),
    ("v2_ui", [jx, "run", "tests/v2_ui.jx", "--", jx]),
    ("v2_pty", [sys.executable, "tests/v2_pty.py", "--dev", jx]),
]

def run_job(item):
    name, cmd = item
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return name, r.returncode, r.stdout.decode("utf-8", "replace")

failed = False
with concurrent.futures.ThreadPoolExecutor(max_workers=len(jobs)) as ex:
    for name, rc, out in ex.map(run_job, jobs):
        if out:
            sys.stdout.write(out if out.endswith("\n") else out + "\n")
        if rc != 0:
            sys.stderr.write(f"测试套件失败：{name} (exit {rc})\n")
            failed = True
if failed:
    sys.exit(1)
PY
fi

# 记录已核验内容指纹，install-self.sh 在源码未改动时可直接复用，避免重复跑第二遍 verify.sh。
CACHE_BASE="${XDG_CACHE_HOME:-$HOME/.cache}/rbm"
if mkdir -p "$CACHE_BASE" 2>/dev/null; then
    STAMP=$(compute_tree_stamp "$JX_BIN" 2>/dev/null || true)
    if [ -n "$STAMP" ]; then
        printf '%s\n' "$STAMP" > "$CACHE_BASE/.verified-stamp" 2>/dev/null || true
    fi
fi

echo "✓ 自举核验全部通过（JX=$JX_BIN）"
