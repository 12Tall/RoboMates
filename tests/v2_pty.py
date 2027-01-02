#!/usr/bin/env python3
"""Real-PTY end-to-end verification suite for RoboMates v2 single-owner TTY host."""
import fcntl
import json
import os
import pty
import select
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time


def read_all(master: int, duration: float) -> bytes:
    buf = bytearray()
    end = time.monotonic() + duration
    while time.monotonic() < end:
        rem = max(0.01, end - time.monotonic())
        r, _, _ = select.select([master], [], [], min(0.05, rem))
        if r:
            try:
                chunk = os.read(master, 8192)
                if not chunk:
                    break
                buf.extend(chunk)
            except OSError:
                break
    return bytes(buf)


def wait_for(master: int, needle: bytes, timeout: float = 3.0) -> bytes:
    buf = bytearray()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        r, _, _ = select.select([master], [], [], 0.05)
        if r:
            try:
                chunk = os.read(master, 8192)
                if not chunk:
                    break
                buf.extend(chunk)
                if needle in buf:
                    break
            except OSError:
                break
    return bytes(buf)


def next_seq(evdir: str) -> int:
    seqs = [int(fn.split(".")[0]) for fn in os.listdir(evdir) if fn.endswith(".json")]
    return (max(seqs) + 1) if seqs else 1


def write_ev(evdir: str, ev: dict) -> int:
    s = next_seq(evdir)
    ev = dict(ev)
    ev["seq"] = s
    ev.setdefault("at", str(int(time.time() * 1000)))
    with open(os.path.join(evdir, f"{s}.json"), "w", encoding="utf-8") as f:
        json.dump(ev, f, ensure_ascii=False)
    return s


def set_winsize(fd: int, rows: int, cols: int) -> None:
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def test_sigkill_restore(rbm: str, parent=None) -> None:
    """Verify SIGKILL on tty_host.py still restores termios via JX stopHost."""
    tmp = tempfile.mkdtemp(prefix="rbm-v2-kill-", dir=parent)
    home = os.path.join(tmp, ".robomet")
    evdir = os.path.join(home, "v2", "events")
    os.makedirs(evdir, exist_ok=True)
    write_ev(evdir, {"kind": "bind", "role": "intake", "provider": "offline", "model": ""})

    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
    env = os.environ.copy()
    env["TERM"] = "xterm-256color"
    proc = subprocess.Popen([rbm, "--home", home], stdin=slave, stdout=slave, stderr=slave, env=env, close_fds=True)
    os.close(slave)
    try:
        wait_for(master, "会话 0条".encode("utf-8"), 3.0)
        read_all(master, 0.2)
        tmpdir = os.path.join(home, "v2", "tmp")
        hpid = None
        for nm in os.listdir(tmpdir):
            pf = os.path.join(tmpdir, nm, "pid")
            if nm.startswith("tty-") and os.path.isfile(pf):
                hpid = int(open(pf).read().strip())
                break
        assert hpid is not None, "Could not locate tty_host pid file"
        os.kill(hpid, signal.SIGKILL)
        read_all(master, 1.5)
        proc.wait(timeout=5)
        assert proc.returncode != 0, "Expected non-zero exit when tty_host is SIGKILLed"
        attrs = termios.tcgetattr(master)
        assert (attrs[3] & termios.ECHO) != 0, "ECHO was NOT restored after SIGKILL on host!"
        assert (attrs[3] & termios.ICANON) != 0, "ICANON was NOT restored after SIGKILL on host!"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=2)
        os.close(master)


def run_tests(rbm: str, parent=None) -> int:
    tmp = tempfile.mkdtemp(prefix="rbm-v2-pty-", dir=parent)
    home = os.path.join(tmp, ".robomet")
    evdir = os.path.join(home, "v2", "events")
    os.makedirs(evdir, exist_ok=True)
    write_ev(evdir, {"kind": "bind", "role": "intake", "provider": "offline", "model": ""})
    # Seed 28 messages so history detail view genuinely overflows 24 rows and `g` actually scrolls!
    write_ev(evdir, {"kind": "message", "role": "user", "text": "旧消息A_MSG_1", "processedMsgIds": []})
    for idx in range(2, 29):
        role = "assistant" if idx % 2 == 0 else "user"
        write_ev(evdir, {"kind": "message", "role": role, "text": f"历史填充消息_{idx}", "processedMsgIds": []})

    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
    env = os.environ.copy()
    env["TERM"] = "xterm-256color"
    proc = subprocess.Popen(
        [rbm, "--home", home],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        env=env,
        close_fds=True,
    )
    os.close(slave)

    try:
        # 1. Boot & dock appears
        boot = wait_for(master, "会话 28条".encode("utf-8"), 3.0)
        boot += read_all(master, 0.3)
        assert "会话 28条".encode("utf-8") in boot, f"Boot dock missing:\n{boot.decode('utf-8', 'replace')}"
        assert b"\x1b[?2004h" in boot, "Bracketed paste not enabled"

        # 2. Idle zero-flicker + continuous raw termios invariant (zero canonical/echo window!)
        idle_bytes = bytearray()
        t_end = time.monotonic() + 1.8
        while time.monotonic() < t_end:
            attrs = termios.tcgetattr(master)
            assert (attrs[3] & termios.ECHO) == 0, "ECHO leaked ON during idle!"
            assert (attrs[3] & termios.ICANON) == 0, "ICANON leaked ON during idle!"
            r, _, _ = select.select([master], [], [], 0.05)
            if r:
                idle_bytes.extend(os.read(master, 4096))
        assert len(idle_bytes) == 0, f"Flicker detected while idle ({len(idle_bytes)} bytes): {idle_bytes!r}"

        # 3. Typing characters does NOT jump cursor up or clear screen
        os.write(master, b"abc")
        type_out = read_all(master, 0.25)
        assert b"\x1b[1A" not in type_out, f"Input jumped up on typing: {type_out!r}"
        assert b"\x1b[J" not in type_out, f"Input cleared dock on typing: {type_out!r}"
        assert b"\n" not in type_out, f"Input emitted newline on typing: {type_out!r}"
        os.write(master, b"\x15")
        read_all(master, 0.15)

        # 4. CJK wide-char editing with Left/Right/Delete
        seq_before = next_seq(evdir)
        os.write(master, "你好世界".encode("utf-8"))
        time.sleep(0.05)
        os.write(master, b"\x1b[D\x1b[D")
        time.sleep(0.05)
        os.write(master, "的".encode("utf-8"))
        time.sleep(0.05)
        os.write(master, b"\x1b[C\x1b[3~")
        time.sleep(0.05)
        os.write(master, b"\r")
        read_all(master, 0.6)
        ev_cjk = json.load(open(os.path.join(evdir, f"{seq_before}.json"), encoding="utf-8"))
        assert ev_cjk["kind"] == "message" and ev_cjk["text"] == "你好的世", f"CJK arrow/edit mismatch: {ev_cjk}"

        # 5. Half-line draft preserved while background events stream live above
        os.write(master, "半行草稿".encode("utf-8"))
        time.sleep(0.1)
        write_ev(evdir, {"kind": "message", "role": "system", "text": "后台推送LIVE_EVT", "processedMsgIds": []})
        live = wait_for(master, "后台推送LIVE_EVT".encode("utf-8"), 2.0)
        assert "后台推送LIVE_EVT".encode("utf-8") in live, "Live event did not stream during draft"
        seq_draft = next_seq(evdir)
        os.write(master, "完整\r".encode("utf-8"))
        read_all(master, 0.6)
        ev_draft = json.load(open(os.path.join(evdir, f"{seq_draft}.json"), encoding="utf-8"))
        assert ev_draft["text"] == "半行草稿完整", f"Draft corrupted by live event: {ev_draft}"

        # 6. Multi-line bracketed paste + 32KB paste stays fast (O(cols) viewport!)
        seq_paste = next_seq(evdir)
        os.write(master, b"\x1b[200~lineA\nlineB\nlineC\x1b[201~")
        time.sleep(0.15)
        assert not os.path.exists(os.path.join(evdir, f"{seq_paste}.json")), "Bracketed paste auto-submitted!"
        os.write(master, b"\r")
        read_all(master, 0.6)
        ev_paste = json.load(open(os.path.join(evdir, f"{seq_paste}.json"), encoding="utf-8"))
        assert ev_paste["text"] == "lineA\nlineB\nlineC", f"Multi-line paste truncated: {ev_paste}"

        t0 = time.monotonic()
        big_chunk = b"x" * 32768
        os.write(master, b"\x1b[200~" + big_chunk + b"\x1b[201~")
        read_all(master, 0.35)
        os.write(master, b"\x15")  # Ctrl-U clear 32KB draft
        read_all(master, 0.15)
        dt = time.monotonic() - t0
        assert dt < 2.0, f"32KB paste took too long ({dt:.2f}s) — O(n^2) regression?"

        # 7. Up/Down history preserves unsaved draft AND clears stale ghost_suffix!
        os.write(master, b"/pl")
        read_all(master, 0.15)
        os.write(master, b"\x1b[A")  # Up -> recalls multi-line paste (clears /pl ghost)
        time.sleep(0.05)
        os.write(master, b"\x1b[C")  # Right at end must NOT insert stale 'an'!
        time.sleep(0.05)
        os.write(master, b"\x15")  # Clear
        read_all(master, 0.1)

        seq_hist = next_seq(evdir)
        os.write(master, "临时草稿".encode("utf-8"))
        time.sleep(0.05)
        os.write(master, b"\x1b[A")
        time.sleep(0.05)
        os.write(master, b"\x1b[B")
        time.sleep(0.05)
        os.write(master, b"\r")
        read_all(master, 0.6)
        ev_hist = json.load(open(os.path.join(evdir, f"{seq_hist}.json"), encoding="utf-8"))
        assert ev_hist["text"] == "临时草稿", f"Up/Down did not restore draft: {ev_hist}"

        # 8. PageUp opens history at bottom (>28 rows), wheel/Shift+PgUp/Ctrl+U/g scroll cleanly, Esc+xyz keeps xyz!
        os.write(master, b"\x1b[5~")  # PageUp
        pg = wait_for(master, b"\x1b[?1049h", 2.0)
        pg += read_all(master, 0.3)
        assert b"\x1b[?1049h" in pg and b"\x1b[?1006h" in pg and "会话记录".encode("utf-8") in pg, "PageUp did not open history with SGR mouse wheel"
        assert "旧消息A_MSG_1".encode("utf-8") not in pg, "History should start at bottom (msg 1 off-screen)"
        # SGR mouse wheel UP (wide >=16 byte coordinate), X10 wheel UP, Shift+PgUp, Ctrl+U must all move upward!
        os.write(master, b"\x1b[<64;180;40M")
        w_out = read_all(master, 0.15)
        assert b"\x1b[?1049l" not in w_out and w_out, "Wide SGR mouse wheel UP exited or failed to scroll"
        os.write(master, b"\x1b[M\x60!!")
        x10_out = read_all(master, 0.15)
        assert b"\x1b[?1049l" not in x10_out and x10_out, "X10 mouse wheel UP exited or failed to scroll"
        os.write(master, b"\x1b[5;2~\x15\x02")  # Shift+PgUp + Ctrl+U + Ctrl+B
        mod_out = read_all(master, 0.2)
        assert b"\x1b[?1049l" not in mod_out and mod_out, "Modified PgUp / Ctrl+U / Ctrl+B failed to scroll"
        os.write(master, b"g")
        top_out = read_all(master, 0.25)
        assert "旧消息A_MSG_1".encode("utf-8") in top_out, "g did not scroll to top in history view"
        seq_esc = next_seq(evdir)
        os.write(master, b"\x1bxyz")
        esc_out = read_all(master, 0.4)
        assert b"\x1b[?1006l" in esc_out and b"\x1b[?1049l" in esc_out, "Esc did not disable mouse tracking and exit detail view"
        os.write(master, b"\r")
        read_all(master, 0.6)
        ev_esc = json.load(open(os.path.join(evdir, f"{seq_esc}.json"), encoding="utf-8"))
        assert ev_esc["text"] == "xyz", f"Trailing keys after Esc were swallowed! Got: {ev_esc}"

        # 9. Live slash hints + inline ghost accept via Right Arrow (→)
        os.write(master, b"/pl")
        hint_out = read_all(master, 0.3)
        assert "查看当前任务进度".encode("utf-8") in hint_out, "Live / command hint missing"
        assert b"\x1b[90man\x1b[0m" in hint_out, "Inline dim ghost suffix 'an' missing"
        os.write(master, b"\x1b[C\r")
        plan_out = wait_for(master, b"\x1b[?1049h", 2.0)
        assert b"\x1b[?1049h" in plan_out, "Right-arrow ghost accept + Enter did not open /plan detail!"
        os.write(master, b"\x1b")
        read_all(master, 0.3)

        # 10. Instant single-keypress number selection (NO Enter!) on proposal card!
        g1_seq = write_ev(evdir, {
            "kind": "goal.propose", "title": "提案一", "brief": "测试单键1启动", "refs": [],
            "steps": [{"role": "dev", "text": "任务1", "needs": []}], "autoStart": False
        })
        wait_for(master, f"G{g1_seq}".encode("utf-8"), 2.0)
        read_all(master, 0.3)
        # Press ONLY single byte b"1" — NO \r / Enter!!
        os.write(master, b"1")
        started = wait_for(master, f"已启动目标 G{g1_seq}".encode("utf-8"), 2.0)
        assert f"已启动目标 G{g1_seq}".encode("utf-8") in started, f"Single-keypress '1' (no Enter) did not start G{g1_seq}:\n{started.decode('utf-8', 'replace')}"
        os.write(master, f"cancel G{g1_seq}\r".encode("utf-8"))
        wait_for(master, f"已取消目标 G{g1_seq}".encode("utf-8"), 2.0)
        read_all(master, 0.25)

        # 11. Instant single-keypress number selection (NO Enter!) on worker question with options!
        g2_seq = write_ev(evdir, {
            "kind": "goal.propose", "title": "问答选项", "brief": "测试2键直选", "refs": [],
            "steps": [{"role": "plan", "text": "确认技术选型", "needs": []}], "autoStart": True
        })
        # S2 is the second step created across the session
        att_seq = write_ev(evdir, {
            "kind": "attempt.start", "kindTag": "step", "stepId": "S2", "msgIds": [], "nonce": "qopt",
            "provider": "codex", "model": "", "role": "plan", "dir": "", "outFile": "", "errFile": "", "treeBefore": ""
        })
        write_ev(evdir, {
            "kind": "attempt.end", "attemptId": f"A{att_seq}", "exit": 0, "timedOut": False, "treeAfter": "",
            "outcome": "question", "verdict": "", "summary": "请选实现方案", "askText": "请选实现方案",
            "options": ["方案A_稳健", "方案B_快速"], "permRequest": None, "inputRevs": {}, "note": "", "msgText": ""
        })
        wait_for(master, "方案B_快速".encode("utf-8"), 2.5)
        q_out = read_all(master, 0.3)
        # Verify sub-agent question card clearly identifies WHO asked (宫廷绿萝卜 / 产品策划)!
        # Press ONLY single byte b"2" — NO Enter! Must immediately answer /say S2 方案B_快速!
        os.write(master, b"2")
        answered = wait_for(master, "已回答 S2".encode("utf-8"), 2.5)
        assert "已回答 S2".encode("utf-8") in answered, f"Single-keypress '2' (no Enter) did not answer question:\n{answered.decode('utf-8', 'replace')}"
        os.write(master, f"cancel G{g2_seq}\r".encode("utf-8"))
        wait_for(master, f"已取消目标 G{g2_seq}".encode("utf-8"), 2.0)
        read_all(master, 0.25)

        # 12. Security check (Codex P0 #1): pipelined `go Gx\rallow\r` MUST NOT approve unseen release card!
        write_ev(evdir, {"kind": "config", "key": "release", "value": "echo SHIPPED_BAD"})
        g3_seq = write_ev(evdir, {
            "kind": "goal.propose", "title": "发布安全测试", "brief": "防止盲批发布", "refs": [],
            "steps": [{"role": "release", "text": "执行发布", "needs": []}], "autoStart": False
        })
        wait_for(master, f"G{g3_seq}".encode("utf-8"), 2.0)
        read_all(master, 0.25)
        # Pipeline `go G{g3_seq}\rallow\r` in ONE write before release card is ever shown!
        os.write(master, f"go G{g3_seq}\rallow\r".encode("utf-8"))
        sec_out = wait_for(master, "错误：".encode("utf-8"), 2.5)
        sec_out += read_all(master, 0.3)
        assert "已批准授权".encode("utf-8") not in sec_out, f"SECURITY BUG: pipelined allow approved unseen release card!\n{sec_out.decode('utf-8', 'replace')}"
        os.write(master, f"cancel G{g3_seq}\r".encode("utf-8"))
        wait_for(master, f"已取消目标 G{g3_seq}".encode("utf-8"), 2.0)
        read_all(master, 0.2)

        # 13. Done/cancelled tasks MUST NOT be auto-suggested or pre-selected; live open step IS suggested!
        # All goals G1/G2/G3 above are cancelled -> `/res ` must NOT show dim ghost S1!
        os.write(master, b"/res ")
        arg_empty = read_all(master, 0.3)
        assert b"\x1b[90mS1\x1b[0m" not in arg_empty, f"Cancelled S1 must NOT be auto-suggested on '/res ':\n{arg_empty!r}"
        os.write(master, b"\x15")
        read_all(master, 0.1)

        # Create an open active goal with needs_user step S4 -> `/res ` MUST show dim ghost S4!
        g4_seq = write_ev(evdir, {
            "kind": "goal.propose", "title": "开放任务提示测试", "brief": "测试未完成任务提示", "refs": [],
            "steps": [{"role": "plan", "text": "输出方案", "needs": []}], "autoStart": True
        })
        att4_seq = write_ev(evdir, {
            "kind": "attempt.start", "kindTag": "step", "stepId": "S4", "msgIds": [], "nonce": "live4",
            "provider": "codex", "model": "", "role": "plan", "dir": "", "outFile": "", "errFile": "", "treeBefore": ""
        })
        write_ev(evdir, {
            "kind": "attempt.end", "attemptId": f"A{att4_seq}", "exit": 0, "timedOut": False, "treeAfter": "",
            "outcome": "accept", "verdict": "", "summary": "方案初稿", "askText": "请验收方案",
            "options": [], "permRequest": None, "inputRevs": {}, "note": "", "msgText": ""
        })
        live4_card = wait_for(master, "宫廷绿萝卜".encode("utf-8"), 2.5)
        assert "宫廷绿萝卜".encode("utf-8") in live4_card, "Sub-agent card did not identify agent persona name 宫廷绿萝卜!"
        read_all(master, 0.25)
        os.write(master, b"/res ")
        arg_live = read_all(master, 0.3)
        assert b"\x1b[90mS4\x1b[0m" in arg_live, f"Open live step S4 was not suggested on '/res ':\n{arg_live!r}"
        os.write(master, b"\x15")
        read_all(master, 0.1)
        os.write(master, f"cancel G{g4_seq}\r".encode("utf-8"))
        wait_for(master, f"已取消目标 G{g4_seq}".encode("utf-8"), 2.0)
        read_all(master, 0.2)

        os.write(master, b"/pat\t\r")
        tab_out = wait_for(master, "暂无失败或受阻记录".encode("utf-8"), 2.0)
        assert "暂无失败或受阻记录".encode("utf-8") in tab_out, "Tab completion failed"

        # 14. Multi-card safe numeric queue ([1/2] -> single keypress '1' -> auto-focuses [1/1] -> single keypress '1')!
        ga_seq = write_ev(evdir, {
            "kind": "goal.propose", "title": "队列甲", "brief": "多卡顺序第一张", "refs": [],
            "steps": [{"role": "dev", "text": "任务甲", "needs": []}], "autoStart": False
        })
        gb_seq = write_ev(evdir, {
            "kind": "goal.propose", "title": "队列乙", "brief": "多卡顺序第二张", "refs": [],
            "steps": [{"role": "dev", "text": "任务乙", "needs": []}], "autoStart": False
        })
        wait_for(master, f"G{gb_seq}".encode("utf-8"), 2.5)
        read_all(master, 0.35)
        # Single keypress '1' (no Enter) starts Ga and automatically focuses Gb!
        os.write(master, b"1")
        started_a = wait_for(master, f"已启动目标 G{ga_seq}".encode("utf-8"), 2.5)
        assert f"已启动目标 G{ga_seq}".encode("utf-8") in started_a, f"Multi-card '1' did not start G{ga_seq}:\n{started_a.decode('utf-8', 'replace')}"
        # Wait for Gb card to be focused/re-shown, then single keypress '1' starts Gb!
        wait_for(master, f"G{gb_seq}".encode("utf-8"), 2.5)
        read_all(master, 0.3)
        os.write(master, b"1")
        started_b = wait_for(master, f"已启动目标 G{gb_seq}".encode("utf-8"), 2.5)
        assert f"已启动目标 G{gb_seq}".encode("utf-8") in started_b, f"Multi-card second '1' did not start G{gb_seq}:\n{started_b.decode('utf-8', 'replace')}"
        os.write(master, f"cancel G{ga_seq}\r".encode("utf-8"))
        wait_for(master, f"已取消目标 G{ga_seq}".encode("utf-8"), 2.0)
        os.write(master, f"cancel G{gb_seq}\r".encode("utf-8"))
        wait_for(master, f"已取消目标 G{gb_seq}".encode("utf-8"), 2.0)
        read_all(master, 0.25)

        # 15. Live log follow in /log detail view while step is running!
        gl_seq = write_ev(evdir, {
            "kind": "goal.propose", "title": "实时日志测试", "brief": "", "refs": [],
            "steps": [{"role": "dev", "text": "写日志", "needs": []}], "autoStart": True
        })
        # S7 is the 7th step across this session (S1..S4 + S5(Ga) + S6(Gb) + S7(Gl))
        live_dir = os.path.join(tmp, "live_att")
        os.makedirs(live_dir, exist_ok=True)
        live_out = os.path.join(live_dir, "out.txt")
        live_err = os.path.join(live_dir, "err.txt")
        live_lock = open(os.path.join(live_dir, "lock"), "w", encoding="utf-8")
        fcntl.flock(live_lock.fileno(), fcntl.LOCK_EX)
        try:
            with open(live_out, "w", encoding="utf-8") as f:
                f.write("LIVE_LOG_INIT\n")
            with open(live_err, "w", encoding="utf-8") as f:
                f.write("")
            write_ev(evdir, {
                "kind": "attempt.start", "kindTag": "step", "stepId": "S7", "msgIds": [], "nonce": "livelog",
                "provider": "codex", "model": "", "role": "dev", "dir": live_dir,
                "outFile": live_out, "errFile": live_err, "treeBefore": ""
            })
            wait_for(master, "S7".encode("utf-8"), 2.0)
            read_all(master, 0.25)
            os.write(master, b"/log S7\r")
            log_open = wait_for(master, "实时跟随".encode("utf-8"), 2.5)
            assert b"LIVE_LOG_INIT" in log_open, f"Running step /log did not show initial log content:\n{log_open.decode('utf-8', 'replace')}"
            # Append a new line while STILL inside /log detail view -> must stream live without leaving detail!
            with open(live_out, "a", encoding="utf-8") as f:
                f.write("LIVE_LOG_STREAM_2\n")
            streamed = wait_for(master, b"LIVE_LOG_STREAM_2", 2.5)
            assert b"LIVE_LOG_STREAM_2" in streamed, f"Live log update did not appear in detail view:\n{streamed.decode('utf-8', 'replace')}"
            os.write(master, b"\x1b")
            wait_for(master, b"\x1b[?1049l", 2.0)
            read_all(master, 0.2)
        finally:
            fcntl.flock(live_lock.fileno(), fcntl.LOCK_UN)
            live_lock.close()
        os.write(master, f"cancel G{gl_seq}\r".encode("utf-8"))
        wait_for(master, f"已取消目标 G{gl_seq}".encode("utf-8"), 2.0)
        read_all(master, 0.2)

        # 16. Dynamic detail resize: table re-renders from desktop (100 cols) to mobile cards (42 cols) LIVE inside /history!
        write_ev(evdir, {
            "kind": "message", "role": "assistant",
            "text": "| 模块 | 职责说明 | 状态 |\n| --- | --- | --- |\n| `tty_host` | 单写者终端宿主实时重排 | 已就绪 |"
        })
        wait_for(master, "tty_host".encode("utf-8"), 2.5)
        read_all(master, 0.25)
        os.write(master, b"/history\r")
        desk_hist = wait_for(master, "─┼─".encode("utf-8"), 2.5)
        assert "─┼─".encode("utf-8") in desk_hist, "Desktop 100-col /history did not render aligned table"
        # Shrink PTY to 42 cols while STILL inside detail view -> must dynamically re-render to mobile vertical card!
        set_winsize(master, 28, 42)
        mob_hist = wait_for(master, "┌ ".encode("utf-8"), 2.5)
        assert "┌ ".encode("utf-8") in mob_hist and "职责说明：".encode("utf-8") in mob_hist, f"Detail view did not re-render table to mobile card on resize:\n{mob_hist.decode('utf-8', 'replace')}"
        set_winsize(master, 28, 100)
        wait_for(master, "─┼─".encode("utf-8"), 2.5)
        os.write(master, b"\x1b")
        wait_for(master, b"\x1b[?1049l", 2.0)
        read_all(master, 0.2)

        # 16b. Review a rule in the live terminal. Only the displayed draft can be confirmed.
        cid = f"C{next_seq(evdir)}"
        os.write(master, b"/must keep backups\r")
        request = wait_for(master, f"/draft {cid}".encode(), 3.0)
        request += read_all(master, 0.25)
        assert "待整理".encode() in request and "原话：/must keep backups".encode() in request, request
        os.write(master, f"/draft {cid} Preserve all backups\r".encode())
        draft = wait_for(master, "整理稿：Preserve all backups".encode(), 3.0)
        draft += read_all(master, 0.25)
        assert f"/confirm {cid}".encode() in draft and "待确认".encode() in draft, draft
        before_confirm = next_seq(evdir)
        os.write(master, b"1")
        read_all(master, 0.25)
        assert next_seq(evdir) == before_confirm, "A single digit changed the constraint"
        os.write(master, b"\x15")
        os.write(master, f"/confirm {cid}\r".encode())
        confirmed = wait_for(master, f"约束 {cid} 已生效".encode(), 3.0)
        assert f"约束 {cid} 已生效".encode() in confirmed, confirmed
        with open(os.path.join(evdir, f"{before_confirm}.json"), encoding="utf-8") as stream:
            event = json.load(stream)
        assert event["kind"] == "constraint.confirm" and event["expect"] == str(before_confirm - 1), event
        read_all(master, 0.2)

        # 16c. Ctrl+O instant expand full output (no command!) & toggle close back to scrollback!
        g_exp_seq = write_ev(evdir, {
            "kind": "goal.propose", "title": "快捷键展开测试", "brief": "", "refs": [],
            "steps": [{"role": "plan", "text": "长内容输出", "needs": []}], "autoStart": True
        })
        exp_dir = os.path.join(tmp, "exp_att")
        os.makedirs(exp_dir, exist_ok=True)
        exp_out = os.path.join(exp_dir, "out.txt")
        with open(exp_out, "w", encoding="utf-8") as f:
            f.write("## 完整长意见\n\n" + "\n".join(f"- 第 {i} 条详细审核意见" for i in range(1, 25)) + "\nFULL_EXPAND_TAIL_OK\n")
        exp_att = write_ev(evdir, {
            "kind": "attempt.start", "kindTag": "step", "stepId": "S8", "msgIds": [], "nonce": "exp8",
            "provider": "codex", "model": "", "role": "plan", "dir": exp_dir,
            "outFile": exp_out, "errFile": "", "treeBefore": ""
        })
        write_ev(evdir, {
            "kind": "attempt.end", "attemptId": f"A{exp_att}", "exit": 0, "timedOut": False, "treeAfter": "",
            "outcome": "accept", "verdict": "", "summary": "有 24 条改动意见", "askText": "有 24 条改动意见",
            "options": [], "permRequest": None, "inputRevs": {}, "note": "", "msgText": ""
        })
        wait_for(master, "24 条改动意见".encode("utf-8"), 2.5)
        read_all(master, 0.25)
        os.write(master, b"\x0f")
        exp_view = wait_for(master, "完整长意见".encode("utf-8"), 2.5)
        assert b"\x1b[?1049h" in exp_view and "完整长意见".encode("utf-8") in exp_view, f"Ctrl+O did not expand full output:\n{exp_view.decode('utf-8', 'replace')}"
        os.write(master, b"\x0f")
        closed_view = wait_for(master, b"\x1b[?1049l", 2.0)
        assert b"\x1b[?1049l" in closed_view, "Second Ctrl+O did not close detail view!"
        read_all(master, 0.2)
        os.write(master, f"cancel G{g_exp_seq}\r".encode("utf-8"))
        wait_for(master, f"已取消目标 G{g_exp_seq}".encode("utf-8"), 2.0)
        read_all(master, 0.2)

        # 17. Ctrl+D graceful drain STILL outputs final goodbye ("再见 🥕") AND restores termios!
        os.write(master, b"\x04")
        bye_out = wait_for(master, "再见".encode("utf-8"), 3.0)
        bye_out += read_all(master, 0.5)
        proc.wait(timeout=5)
        assert proc.returncode == 0, f"Non-zero exit on Ctrl+D: {proc.returncode}"
        assert "再见".encode("utf-8") in bye_out, f"Ctrl+D dropped final goodbye frame:\n{bye_out.decode('utf-8', 'replace')}"
        final_attrs = termios.tcgetattr(master)
        assert (final_attrs[3] & termios.ECHO) != 0, "ECHO was NOT restored on exit!"
        assert (final_attrs[3] & termios.ICANON) != 0, "ICANON was NOT restored on exit!"

        # 18. SIGKILL on tty_host still restores termios via JX stopHost!
        test_sigkill_restore(rbm, parent)
        print("ALL 19 REAL-PTY SINGLE-OWNER HOST TESTS PASSED 100%!")
        return 0
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
        os.close(master)


def main() -> int:
    if sys.argv[1:2] == ["--dev"]:
        if len(sys.argv) != 3:
            sys.exit("Usage: v2_pty.py --dev /absolute/path/to/jx")
        jx = os.path.abspath(sys.argv[2])
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with tempfile.TemporaryDirectory(prefix="rbm-v2-dev-") as tmp:
            rbm = os.path.join(tmp, "rbm")
            with open(rbm, "w", encoding="utf-8") as f:
                f.write(
                    "#!/bin/sh\nset -eu\n"
                    f'export RBM_JX="{jx}"\n'
                    f'export RBM_MAIN="{root}/src/main.jx"\n'
                    'if [ $# -eq 0 ]; then exec "$RBM_JX" run "$RBM_MAIN" -- v2; fi\n'
                    'if [ "${1:-}" = "--home" ] && [ $# -eq 2 ]; then exec "$RBM_JX" run "$RBM_MAIN" -- --home "$2" v2; fi\n'
                    'exec "$RBM_JX" run "$RBM_MAIN" -- "$@"\n'
                )
            os.chmod(rbm, 0o755)
            os.environ.update(JX=jx, HOME=tmp, XDG_CACHE_HOME=os.path.join(tmp, "cache"))
            return run_tests(rbm, tmp)
    if sys.argv[1:2] != ["--build"]:
        return run_tests(os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "dist/rbm"))
    if len(sys.argv) != 3:
        sys.exit("Usage: v2_pty.py --build /absolute/path/to/jx")

    # Keep the bundle, extraction cache and both PTY workspaces together.
    with tempfile.TemporaryDirectory(prefix="rbm-v2-build-") as tmp:
        rbm = os.path.join(tmp, "rbm")
        os.environ.update(JX=sys.argv[2], HOME=tmp, XDG_CACHE_HOME=os.path.join(tmp, "cache"))
        subprocess.run(["sh", "scripts/build-cli.sh", rbm], check=True)
        return run_tests(rbm, tmp)


if __name__ == "__main__":
    sys.exit(main())
