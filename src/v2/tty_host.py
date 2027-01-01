#!/usr/bin/env python3
"""RoboMates v2 single-owner persistent TTY host.

Owns stdin, stdout, termios, cursor, bottom dock, line editor, history,
Tab completion, bracketed paste, and alternate-screen detail viewer for the
entire interactive session. Zero termios toggling, zero input jumping.
"""
import codecs
import json
import os
import select
import shutil
import signal
import sys
import termios
import time
import unicodedata

NARROW_SYMBOLS = set("│─┌┐└┘┼├┤┬┴·▸›‹…✓✗◐●‖→⇄•⚠↵")
SYNC_ON = "\x1b[?2026h"
SYNC_OFF = "\x1b[?2026l"


def char_width(ch: str) -> int:
    if not ch:
        return 0
    o = ord(ch)
    if o < 32 or o == 127:
        return 0
    if unicodedata.combining(ch):
        return 0
    if ch in NARROW_SYMBOLS:
        return 1
    eaw = unicodedata.east_asian_width(ch)
    return 2 if eaw in ("W", "F") else 1


def is_cluster_ext(ch: str) -> bool:
    o = ord(ch)
    if unicodedata.combining(ch):
        return True
    if o in (0x200D, 0xFE0E, 0xFE0F):
        return True
    if 0x1F3FB <= o <= 0x1F3FF:
        return True
    return False


def split_clusters(text: str) -> list[str]:
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        buf = [ch]
        i += 1
        # Regional indicator pairs (flags)
        if 0x1F1E6 <= ord(ch) <= 0x1F1FF and i < n and 0x1F1E6 <= ord(text[i]) <= 0x1F1FF:
            buf.append(text[i])
            i += 1
        while i < n:
            nxt = text[i]
            if nxt == "\u200d" and i + 1 < n:
                buf.append(nxt)
                buf.append(text[i + 1])
                i += 2
                continue
            if is_cluster_ext(nxt):
                buf.append(nxt)
                i += 1
                continue
            break
        out.append("".join(buf))
    return out


def cluster_width(g: str) -> int:
    if g == "\n":
        return 1  # displayed as ↵ in single-line editor
    if g == "\t":
        return 4
    w = 0
    for ch in g:
        if ch in ("\u200d", "\ufe0e", "\ufe0f"):
            continue
        cw = char_width(ch)
        if cw > w:
            w = cw
    return w


def vis_width(s: str) -> int:
    w = 0
    i = 0
    n = len(s)
    while i < n:
        if s[i] == "\x1b" and i + 1 < n and s[i + 1] == "[":
            i += 2
            while i < n and not ("@" <= s[i] <= "~"):
                i += 1
            i += 1
            continue
        w += char_width(s[i])
        i += 1
    return w


def clip_ansi(s: str, max_cols: int) -> str:
    if max_cols <= 1:
        return ""
    out: list[str] = []
    w = 0
    i = 0
    n = len(s)
    had_ansi = False
    while i < n:
        if s[i] == "\x1b" and i + 1 < n and s[i + 1] == "[":
            j = i + 2
            while j < n and not ("@" <= s[j] <= "~"):
                j += 1
            out.append(s[i : j + 1])
            had_ansi = True
            i = j + 1
            continue
        ch = s[i]
        cw = char_width(ch)
        if w + cw > max_cols:
            if w < max_cols:
                out.append("…")
            break
        out.append(ch)
        w += cw
        i += 1
    if had_ansi:
        out.append("\x1b[0m")
    return "".join(out)


def sanitize_plain(s: str) -> str:
    return "".join(c for c in s if ord(c) >= 32 and ord(c) != 127 and not (0x80 <= ord(c) <= 0x9F))


def wrap_ansi_line(line: str, cols: int) -> list[str]:
    line = line.replace("\t", "    ")
    if cols <= 4:
        return [line]
    rows: list[str] = []
    cur: list[str] = []
    w = 0
    i = 0
    n = len(line)
    sgr_stack: list[str] = []
    while i < n:
        if line[i] == "\x1b" and i + 1 < n and line[i + 1] == "[":
            j = i + 2
            while j < n and not ("@" <= line[j] <= "~"):
                j += 1
            seq = line[i : j + 1]
            cur.append(seq)
            if seq.endswith("m"):
                if seq in ("\x1b[0m", "\x1b[m"):
                    sgr_stack.clear()
                elif seq.startswith("\x1b[0;"):
                    sgr_stack = [seq]
                else:
                    sgr_stack.append(seq)
                    if len(sgr_stack) > 16:
                        sgr_stack = sgr_stack[-16:]
            i = j + 1
            continue
        ch = line[i]
        cw = char_width(ch)
        if w + cw > cols and cur:
            if sgr_stack:
                cur.append("\x1b[0m")
            rows.append("".join(cur))
            cur = list(sgr_stack) if sgr_stack else []
            w = 0
        cur.append(ch)
        w += cw
        i += 1
    if sgr_stack:
        cur.append("\x1b[0m")
    rows.append("".join(cur))
    return rows


def write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    total = 0
    n = len(data)
    while total < n:
        try:
            written = os.write(fd, view[total:])
            if written <= 0:
                break
            total += written
        except InterruptedError:
            continue
        except BlockingIOError:
            select.select([], [fd], [], 0.05)


class TtyHost:
    def __init__(self, sess_dir: str, parent_pid: int, hist_file: str):
        self.sess_dir = sess_dir
        self.out_dir = os.path.join(sess_dir, "out")
        self.in_dir = os.path.join(sess_dir, "in")
        self.parent_pid = parent_pid
        self.hist_file = hist_file

        self.in_fd = sys.stdin.fileno()
        self.out_fd = sys.stdout.fileno()
        self.old_termios = None
        self.wake_r, self.wake_w = os.pipe()
        os.set_blocking(self.wake_r, False)
        os.set_blocking(self.wake_w, False)

        self.cols, self.rows = self.query_size()
        self.running = True
        self.resize_pending = False
        self.mode = "main"  # "main" | "detail"
        self.dock_drawn = False

        # Out/In IPC sequence numbers
        self.next_out_seq = 1
        self.next_in_seq = 1

        # Main view state
        self.prompt_plain = "🥕 › "
        self.prompt_ansi = "\x1b[32;1m🥕 › \x1b[0m"
        self.status_text = ""
        self.temp_notice = ""
        self.temp_notice_until = 0.0
        self.completions: list[str] = []
        self.cmd_items: list[dict] = []   # [{"cmd": "/plan", "desc": "..."}]
        self.arg_items: list[dict] = []   # [{"cmd": "S1", "desc": "dev · 已完成", "kind": "step|goal|file"}]
        self.live_hint = ""
        self.ghost_suffix = ""

        # View tracking for safe quick-choice / direct-answer (separated received vs displayed!)
        self.received_view = 0
        self.received_quick_keys: dict[str, str] = {}
        self.displayed_view = 0
        self.view_displayed_at = time.monotonic()
        self.displayed_quick_keys: dict[str, str] = {}
        self.draft_view_first = -1
        self.draft_shown_ms = 0
        self.eof_sent = False
        self.eof_deadline = 0.0

        # Editor state (grapheme clusters)
        self.clusters: list[str] = []
        self.cursor = 0
        self.view_start = 0
        self.history: list[str] = self.load_history()
        self.hist_idx = -1
        self.saved_draft = ""
        self.comp_active = False
        self.comp_matches: list[str] = []
        self.comp_idx = 0
        self.comp_orig_clusters: list[str] = []
        self.comp_orig_cursor = 0
        self.comp_tok_start = 0
        self.comp_tok_end = 0
        self.last_ctrl_c = 0.0

        # Input parsing buffer & bracketed paste
        self.inbuf = bytearray()
        self.utf8_dec = codecs.getincrementaldecoder("utf-8")("replace")
        self.paste_mode = False
        self.paste_buf: list[str] = []

        # Detail view state (shared inside same process!)
        self.detail_title = ""
        self.detail_key = ""
        self.detail_follow = False
        self.detail_pinned_bottom = False
        self.detail_src: list[str] = []
        self.detail_wrapped: list[str] = []
        self.detail_row_src_idx: list[int] = []
        self.detail_last_cols = 0
        self.detail_top = 0
        self.detail_start_bottom = False
        self.detail_inited = False
        self.pending_pgup_until = 0.0
        self.screen_log: list[str] = []
        self.pending_appends: list[str] = []

        # Render cache for diff-only updates
        self.last_status_rendered = ""

    def query_size(self) -> tuple[int, int]:
        try:
            sz = os.get_terminal_size(self.out_fd)
            return max(20, sz.columns), max(4, sz.lines)
        except OSError:
            sz = shutil.get_terminal_size((80, 24))
            return max(20, sz.columns), max(4, sz.lines)

    def load_history(self) -> list[str]:
        items: list[str] = []
        if not self.hist_file or not os.path.exists(self.hist_file):
            return items
        try:
            with open(self.hist_file, "r", encoding="utf-8", errors="replace") as f:
                for raw in f:
                    line = raw.rstrip("\r\n")
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                        if isinstance(obj, str) and obj:
                            items.append(obj)
                    except Exception:
                        items.append(line)
        except OSError:
            pass
        return items[-500:]

    def save_history_item(self, text: str) -> None:
        if not text:
            return
        if self.history and self.history[-1] == text:
            return
        self.history.append(text)
        if len(self.history) > 500:
            self.history = self.history[-500:]
        if not self.hist_file:
            return
        try:
            os.makedirs(os.path.dirname(self.hist_file), exist_ok=True)
            with open(self.hist_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(text, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def flush_seq(self, s: str) -> None:
        if not s:
            return
        write_all(self.out_fd, (SYNC_ON + s + SYNC_OFF).encode("utf-8", "replace"))

    def effective_status(self) -> str:
        now = time.monotonic()
        if self.temp_notice and now < self.temp_notice_until:
            return self.temp_notice
        self.temp_notice = ""
        if self.live_hint:
            return self.live_hint
        return self.status_text

    def compute_live_suggestions(self) -> tuple[str, list[dict], int, int]:
        """Return (ghost_suffix, matched_items, tok_start, tok_end) for current cursor token."""
        if self.mode != "main" or not self.clusters:
            return "", [], 0, 0
        text = "".join(self.clusters)
        # Only compute live hints when cursor is at the end of input (or in active completion)
        if self.cursor != len(self.clusters):
            return "", [], self.cursor, self.cursor
        # Split into first token and current token
        start = self.cursor
        while start > 0 and self.clusters[start - 1] not in (" ", "\t", "\n"):
            start -= 1
        prefix = "".join(self.clusters[start : self.cursor])
        before_tok = "".join(self.clusters[:start]).strip()

        # Case 1: First token starting with / or !
        if not before_tok and (prefix.startswith("/") or prefix.startswith("!")):
            matches = [it for it in self.cmd_items if it["cmd"].startswith(prefix)]
            if not matches:
                return "", [], start, self.cursor
            top = matches[0]["cmd"]
            ghost = top[len(prefix) :] if len(top) > len(prefix) else ""
            return ghost, matches, start, self.cursor

        # Case 2: Argument completion after a known command (strictly scoped by command & arg position!)
        if before_tok:
            tokens = before_tok.split()
            first_cmd = tokens[0]
            step_cmds = ("/res", "res", "/detail", "detail", "/log", "log", "/ok", "ok", "/no", "no",
                         "/allow", "allow", "/deny", "deny", "/retry", "retry", "/stop", "stop",
                         "/hold", "hold", "/resume", "resume", "/override", "/verify", "/say", "say")
            goal_cmds = ("/go", "go", "/cancel", "cancel")
            if prefix.startswith("@"):
                pool = [it for it in self.arg_items if it.get("kind") == "file" and it["cmd"].lower().startswith(prefix.lower())]
                if pool:
                    top = pool[0]["cmd"]
                    ghost = top[len(prefix) :] if len(top) > len(prefix) else ""
                    return ghost, pool, start, self.cursor
                return "", [], start, self.cursor
            if len(tokens) == 2 and first_cmd in ("/allow", "allow"):
                if "goal".startswith(prefix.lower()):
                    ghost = "goal"[len(prefix) :] if len("goal") > len(prefix) else ""
                    return ghost, [{"cmd": "goal", "desc": "扩展到整个目标", "kind": "opt", "live": True}], start, self.cursor
                return "", [], start, self.cursor
            if len(tokens) == 1 and first_cmd in ("/plan", "plan"):
                if "all".startswith(prefix.lower()):
                    ghost = "all"[len(prefix) :] if prefix and len("all") > len(prefix) else ""
                    return ghost, [{"cmd": "all", "desc": "查看含历史目标的完整计划", "kind": "opt", "live": bool(prefix)}], start, self.cursor
                return "", [], start, self.cursor
            if len(tokens) == 1 and (first_cmd in step_cmds or first_cmd in goal_cmds):
                want_kind = "step" if first_cmd in step_cmds else "goal"
                pool: list[dict] = []
                for it in self.arg_items:
                    if it.get("kind") != want_kind:
                        continue
                    cmds = it.get("cmds")
                    if isinstance(cmds, list) and first_cmd not in cmds:
                        continue
                    if not prefix and not it.get("live", False):
                        continue
                    if it["cmd"].lower().startswith(prefix.lower()):
                        pool.append(it)
                if pool:
                    top_item = pool[0]
                    top = top_item["cmd"]
                    # 仅对未结束（live=True）候选提供灰字预选；已完成任务绝不自动预选。
                    ghost = top[len(prefix) :] if top_item.get("live", False) and len(top) > len(prefix) else ""
                    return ghost, pool, start, self.cursor
                return "", [], start, self.cursor
        return "", [], start, self.cursor

    def refresh_live_hints(self) -> None:
        if self.comp_active:
            return
        ghost, matches, _, _ = self.compute_live_suggestions()
        self.ghost_suffix = ghost
        if matches:
            parts: list[str] = []
            for idx, it in enumerate(matches[:5]):
                mark = "▸ " if idx == 0 else ""
                desc = it.get("desc", "")
                parts.append(f"{mark}{it['cmd']}" + (f" {desc}" if desc else ""))
            more = f" +{len(matches) - 5}" if len(matches) > 5 else ""
            self.live_hint = "  ".join(parts) + more + "  [Tab/→ 补全]"
        else:
            self.live_hint = ""

    def render_viewport(self) -> tuple[str, str, str]:
        p_plain = self.prompt_plain
        p_ansi = self.prompt_ansi
        p_w = vis_width(p_plain)
        if p_w > self.cols - 12:
            p_plain = "🥕 › "
            p_ansi = "\x1b[32;1m🥕 › \x1b[0m"
            p_w = vis_width(p_plain)
        avail = max(6, self.cols - p_w - 2)

        n = len(self.clusters)
        if self.cursor < 0:
            self.cursor = 0
        elif self.cursor > n:
            self.cursor = n
        if self.view_start > self.cursor:
            self.view_start = self.cursor

        # O(cols) left-boundary calculation: walk leftwards from cursor at most `avail` columns.
        span = 0
        idx = self.cursor
        while idx > self.view_start:
            idx -= 1
            cw = cluster_width(self.clusters[idx])
            left_ind_w = 1 if idx > 0 else 0
            if span + cw + left_ind_w > avail - 1:
                self.view_start = idx + 1
                break
            span += cw

        # Reclaim left viewport on backspace or terminal widen (O(cols)).
        if self.view_start > 0:
            right_span = 0
            r_idx = self.cursor
            while r_idx < n and right_span < avail:
                right_span += cluster_width(self.clusters[r_idx])
                r_idx += 1
            if span + right_span < avail - 2:
                target_left = avail - 2
            else:
                target_left = max(span, min(avail // 3, 16))
            while self.view_start > 0:
                prev_cw = cluster_width(self.clusters[self.view_start - 1])
                left_ind_w = 1 if (self.view_start - 1) > 0 else 0
                if span + prev_cw + left_ind_w <= min(avail - 1, target_left):
                    self.view_start -= 1
                    span += prev_cw
                else:
                    break

        left_ind = "‹" if self.view_start > 0 else ""
        used = 1 if left_ind else 0
        before_parts: list[str] = [left_ind] if left_ind else []
        after_parts: list[str] = []

        def disp_of(g: str) -> str:
            if g == "\n":
                return "↵"
            if g == "\t":
                return "    "
            return g

        idx = self.view_start
        while idx < self.cursor and idx < n:
            g = self.clusters[idx]
            cw = cluster_width(g)
            if used + cw > avail:
                break
            before_parts.append(disp_of(g))
            used += cw
            idx += 1

        idx = self.cursor
        truncated_right = False
        while idx < n:
            g = self.clusters[idx]
            cw = cluster_width(g)
            if used + cw > avail - 1:
                truncated_right = True
                break
            after_parts.append(disp_of(g))
            used += cw
            idx += 1
        if truncated_right:
            after_parts.append("›")
        elif self.cursor == n and self.ghost_suffix:
            rem = avail - used - 1
            if rem > 0:
                g_txt = clip_ansi(self.ghost_suffix, rem)
                if g_txt:
                    after_parts.append("\x1b[90m" + g_txt + "\x1b[0m")

        return p_ansi, "".join(before_parts), "".join(after_parts)

    def seq_input_row(self) -> str:
        p, a, b = self.render_viewport()
        return "\r\x1b[?7l" + p + a + "\x1b7" + b + "\x1b[K\x1b8\x1b[?7h"

    def seq_status_row(self) -> str:
        bar = clip_ansi(self.effective_status(), max(10, self.cols - 1))
        self.last_status_rendered = bar
        return "\x1b7\x1b[1B\r\x1b[?7l\x1b[90m" + bar + "\x1b[0m\x1b[K\x1b8\x1b[?7h"

    def seq_dock(self) -> str:
        bar = clip_ansi(self.effective_status(), max(10, self.cols - 1))
        self.last_status_rendered = bar
        return "\x1b[?7l\r\x1b[K\r\n\x1b[90m" + bar + "\x1b[0m\x1b[K\x1b[1A" + self.seq_input_row()

    def draw_dock_full(self) -> None:
        self.dock_drawn = True
        self.flush_seq(self.seq_dock())

    def draw_input_only(self) -> None:
        if not self.dock_drawn:
            self.draw_dock_full()
            return
        self.flush_seq(self.seq_input_row())

    def draw_status_if_dirty(self) -> None:
        if self.mode != "main" or not self.dock_drawn:
            return
        bar = clip_ansi(self.effective_status(), max(10, self.cols - 1))
        if bar == self.last_status_rendered:
            return
        self.flush_seq(self.seq_status_row())

    def append_scrollback(self, text: str) -> None:
        if not text:
            return
        if not text.endswith("\n"):
            text += "\n"
        self.screen_log.extend(text.replace("\r\n", "\n").replace("\r", "\n").splitlines())
        if len(self.screen_log) > 4000:
            self.screen_log = self.screen_log[-4000:]
        if self.mode == "detail":
            self.pending_appends.append(text)
            return
        body = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
        prefix = "\r\x1b[J" if self.dock_drawn else ""
        self.dock_drawn = True
        self.flush_seq(prefix + body + self.seq_dock())

    # ---- Detail Mode (Alternate Screen) ----

    def detail_rebuild(self) -> None:
        wrap_cols = max(16, self.cols - 1)
        if self.detail_last_cols == wrap_cols and self.detail_wrapped:
            return
        anchor_src = -1
        if self.detail_inited and self.detail_row_src_idx:
            anchor_src = self.detail_row_src_idx[min(self.detail_top, len(self.detail_row_src_idx) - 1)]
        self.detail_last_cols = wrap_cols
        out: list[str] = []
        src_map: list[int] = []
        for si, ln in enumerate(self.detail_src):
            wrapped = wrap_ansi_line(ln, wrap_cols)
            out.extend(wrapped)
            src_map.extend([si] * len(wrapped))
        if not out:
            out = ["（无内容）"]
            src_map = [0]
        self.detail_wrapped = out
        self.detail_row_src_idx = src_map
        if anchor_src >= 0:
            new_top = len(src_map) - 1
            for wi, si in enumerate(src_map):
                if si >= anchor_src:
                    new_top = wi
                    break
            self.detail_top = new_top

    def draw_detail(self) -> None:
        self.detail_rebuild()
        body_h = max(1, self.rows - 2)
        max_top = max(0, len(self.detail_wrapped) - body_h)
        if not self.detail_inited:
            self.detail_inited = True
            self.detail_top = max_top if self.detail_start_bottom else 0
            self.detail_pinned_bottom = bool(self.detail_start_bottom or self.detail_follow)
        if self.detail_top > max_top:
            self.detail_top = max_top
        if self.detail_top < 0:
            self.detail_top = 0

        buf = ["\x1b[H\x1b[?25l\x1b[?7l"]
        follow_badge = ""
        if self.detail_follow:
            follow_badge = " · ● 实时跟随" if self.detail_pinned_bottom else " · ‖ 暂停跟随"
        hdr = clip_ansi(" 🥕 详情 · " + self.detail_title + follow_badge + " ", self.cols)
        hw = vis_width(hdr)
        buf.append("\x1b[46;30;1m" + hdr + (" " * max(0, self.cols - hw)) + "\x1b[0m\x1b[K\r\n")
        for r in range(body_h):
            idx = self.detail_top + r
            line = self.detail_wrapped[idx] if idx < len(self.detail_wrapped) else ""
            buf.append(line + "\x1b[0m\x1b[K\r\n")
        end_idx = min(len(self.detail_wrapped), self.detail_top + body_h)
        if self.detail_follow:
            if self.cols < 68:
                ft = "●实时跟随" if self.detail_pinned_bottom else "‖暂停(按G恢复)"
                ftr_txt = f" {ft} · Esc/Ctrl+O返回 [{self.detail_top + 1}-{end_idx}/{len(self.detail_wrapped)}] "
            else:
                ft = "● 实时跟随中（上翻暂停）" if self.detail_pinned_bottom else "‖ 已暂停跟随（按 G 恢复实时跟随）"
                ftr_txt = f" {ft} · ↑/↓翻页 · Esc/Ctrl+O返回  [{self.detail_top + 1}-{end_idx}/{len(self.detail_wrapped)}行] "
        elif max_top == 0:
            ftr_txt = f" 已全部显示（共 {len(self.detail_wrapped)} 行）· Esc/Ctrl+O/q 返回原位置 "
        elif self.cols < 68:
            ftr_txt = f" ↑↓/滚轮翻页 · Esc/Ctrl+O返回  [{self.detail_top + 1}-{end_idx}/{len(self.detail_wrapped)}] "
        else:
            ftr_txt = (
                f" ↑/↓ PgUp/PgDn/滚轮 翻页 · Home/End g/G 首尾 · Esc/Ctrl+O/q 返回原位置"
                f"   [{self.detail_top + 1}-{end_idx}/{len(self.detail_wrapped)}行] "
            )
        ftr = clip_ansi(ftr_txt, self.cols)
        fw = vis_width(ftr)
        buf.append("\x1b[7m" + ftr + (" " * max(0, self.cols - fw)) + "\x1b[0m\x1b[K\x1b[?7h")
        self.flush_seq("".join(buf))

    def scroll_detail_to(self, new_top: int) -> None:
        self.detail_rebuild()
        body_h = max(1, self.rows - 2)
        max_top = max(0, len(self.detail_wrapped) - body_h)
        self.detail_top = max(0, min(max_top, new_top))
        self.detail_pinned_bottom = (self.detail_top >= max_top)
        self.draw_detail()

    def enter_detail(self, title: str, content: str, start_bottom: bool, key: str = "", follow: bool = False) -> None:
        self.pending_pgup_until = 0.0
        clean_key = sanitize_plain(key)
        # If user pressed PgUp multiple times before the first frame arrived, don't snap back to bottom!
        if self.mode == "detail" and clean_key and clean_key == self.detail_key and clean_key == "history:":
            body_h = max(1, self.rows - 2)
            self.scroll_detail_to(self.detail_top - body_h)
            return
        self.detail_title = sanitize_plain(title)
        self.detail_key = clean_key
        self.detail_follow = bool(follow)
        self.detail_pinned_bottom = bool(start_bottom or follow)
        self.detail_src = content.replace("\r\n", "\n").replace("\r", "\n").splitlines() or ["（无内容）"]
        self.detail_wrapped = []
        self.detail_row_src_idx = []
        self.detail_last_cols = 0
        self.detail_top = 0
        self.detail_start_bottom = bool(start_bottom or follow)
        self.detail_inited = False
        if self.mode != "detail":
            self.mode = "detail"
            write_all(self.out_fd, b"\x1b[?1049h\x1b[?1000h\x1b[?1006h\x1b[?25l")
        self.draw_detail()

    def update_detail(self, title: str, content: str, key: str, follow: bool) -> None:
        if self.mode != "detail":
            return
        clean_key = sanitize_plain(key)
        if clean_key and self.detail_key and clean_key != self.detail_key:
            return
        body_h = max(1, self.rows - 2)
        old_max_top = max(0, len(self.detail_wrapped) - body_h)
        old_ratio = (self.detail_top / old_max_top) if old_max_top > 0 else 0.0
        was_pinned = self.detail_pinned_bottom
        self.detail_title = sanitize_plain(title)
        self.detail_follow = bool(follow)
        self.detail_src = content.replace("\r\n", "\n").replace("\r", "\n").splitlines() or ["（无内容）"]
        self.detail_row_src_idx = []
        self.detail_last_cols = 0
        self.detail_rebuild()
        max_top = max(0, len(self.detail_wrapped) - body_h)
        if was_pinned:
            self.detail_top = max_top
        else:
            self.detail_top = max(0, min(max_top, int(round(old_ratio * max_top))))
        self.detail_pinned_bottom = (self.detail_top >= max_top)
        self.draw_detail()

    def activate_displayed_view(self) -> None:
        if self.mode != "main":
            return
        if self.displayed_view != self.received_view:
            self.displayed_view = self.received_view
            self.view_displayed_at = time.monotonic()
        self.displayed_quick_keys = dict(self.received_quick_keys)

    def exit_detail(self) -> None:
        if self.mode != "detail":
            return
        self.mode = "main"
        self.detail_key = ""
        self.detail_follow = False
        self.detail_pinned_bottom = False
        self.pending_pgup_until = 0.0
        write_all(self.out_fd, b"\x1b[?1006l\x1b[?1000l\x1b[?1049l\x1b[?25h")
        if self.pending_appends:
            joined = "".join(self.pending_appends)
            self.pending_appends.clear()
            self.append_scrollback(joined)
        else:
            self.draw_dock_full()
        # Only start view timer & arm instant quick keys AFTER pending cards are actually visible on main screen!
        self.view_displayed_at = time.monotonic()
        self.displayed_view = self.received_view
        self.displayed_quick_keys = dict(self.received_quick_keys)
        self.emit_input_msg({"kind": "detail_close"})

    # ---- IPC ----

    def emit_input_msg(self, payload: dict) -> bool:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if len(raw) > 245760:
            self.temp_notice = "输入内容过大（超过 240 KB），请精简或分段发送"
            self.temp_notice_until = time.monotonic() + 5.0
            self.draw_status_if_dirty()
            return False
        seq = self.next_in_seq
        final_path = os.path.join(self.in_dir, f"{seq}.json")
        tmp_path = final_path + ".tmp"
        try:
            with open(tmp_path, "wb") as f:
                f.write(raw)
            os.replace(tmp_path, final_path)
            self.next_in_seq += 1
            return True
        except OSError:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass
            self.temp_notice = "发送输入失败，请重试"
            self.temp_notice_until = time.monotonic() + 4.0
            self.draw_status_if_dirty()
            return False

    def poll_out_frames(self) -> None:
        while True:
            path = os.path.join(self.out_dir, f"{self.next_out_seq}.json")
            if not os.path.exists(path):
                break
            try:
                with open(path, "r", encoding="utf-8") as f:
                    frame = json.load(f)
            except Exception:
                # JX may still be finishing writeTextNew; retry next tick
                break
            try:
                os.remove(path)
            except OSError:
                pass
            self.next_out_seq += 1
            self.apply_frame(frame)

    def apply_frame(self, frame: dict) -> None:
        if frame.get("quit"):
            self.running = False
            return
        if "view" in frame:
            self.received_view = int(frame["view"])
        if "quickKeys" in frame and isinstance(frame["quickKeys"], dict):
            cleaned_qk: dict[str, str] = {}
            for k, v in frame["quickKeys"].items():
                ks = str(k)
                if ks in ("1", "2", "3", "4"):
                    cleaned_qk[ks] = sanitize_plain(str(v))
            self.received_quick_keys = cleaned_qk
        meta_changed = False
        if "completions" in frame and isinstance(frame["completions"], list):
            self.completions = [sanitize_plain(str(x)) for x in frame["completions"] if sanitize_plain(str(x))]
            meta_changed = True
        if "commands" in frame and isinstance(frame["commands"], list):
            self.cmd_items = [
                {"cmd": sanitize_plain(str(x["cmd"])), "desc": sanitize_plain(str(x.get("desc", "")))}
                for x in frame["commands"]
                if isinstance(x, dict) and "cmd" in x and sanitize_plain(str(x["cmd"]))
            ]
            meta_changed = True
        if "argItems" in frame and isinstance(frame["argItems"], list):
            parsed_args: list[dict] = []
            for x in frame["argItems"]:
                if not isinstance(x, dict) or "cmd" not in x:
                    continue
                c_txt = sanitize_plain(str(x["cmd"]))
                if not c_txt:
                    continue
                raw_cmds = x.get("cmds")
                cmds_list = [sanitize_plain(str(c)) for c in raw_cmds] if isinstance(raw_cmds, list) else []
                parsed_args.append({
                    "cmd": c_txt,
                    "desc": sanitize_plain(str(x.get("desc", ""))),
                    "kind": sanitize_plain(str(x.get("kind", ""))),
                    "cmds": cmds_list,
                    "live": bool(x.get("live", False)),
                })
            self.arg_items = parsed_args
            meta_changed = True
        if meta_changed:
            # 任务状态变化时立即失效旧的 Tab 补全列表和灰字预选，避免补出刚刚完成的编号。
            self.cancel_completion(restore=False)
            self.refresh_live_hints()
        prompt_changed = False
        if "promptPlain" in frame and "promptAnsi" in frame:
            pp = sanitize_plain(str(frame["promptPlain"]))
            pa = str(frame["promptAnsi"])
            if pp != self.prompt_plain or pa != self.prompt_ansi:
                self.prompt_plain = pp
                self.prompt_ansi = pa
                prompt_changed = True
        if "status" in frame:
            self.status_text = sanitize_plain(str(frame["status"]))
        append_txt = str(frame.get("append", ""))
        if append_txt:
            self.append_scrollback(append_txt)
        elif self.mode == "main":
            if prompt_changed or meta_changed:
                self.draw_input_only()
            self.draw_status_if_dirty()
        if self.mode == "main":
            self.activate_displayed_view()
        detail = frame.get("detail")
        if isinstance(detail, dict) and detail.get("content") is not None:
            content_str = str(detail.get("content", ""))
            if bool(detail.get("fallbackScreen", False)) and self.screen_log:
                content_str = "\n".join(self.screen_log)
            if bool(detail.get("update", False)):
                self.update_detail(
                    str(detail.get("title", self.detail_title or "详情")),
                    content_str,
                    str(detail.get("key", "")),
                    bool(detail.get("follow", False)),
                )
            else:
                self.enter_detail(
                    str(detail.get("title", "详情")),
                    content_str,
                    bool(detail.get("startBottom", False)),
                    str(detail.get("key", "")),
                    bool(detail.get("follow", False)),
                )

    # ---- Editor Operations ----

    def note_draft_started(self) -> None:
        if self.draft_view_first < 0:
            self.draft_view_first = self.displayed_view
            self.draft_shown_ms = int((time.monotonic() - self.view_displayed_at) * 1000)

    def reset_draft(self) -> None:
        self.clusters = []
        self.cursor = 0
        self.view_start = 0
        self.hist_idx = -1
        self.saved_draft = ""
        self.draft_view_first = -1
        self.draft_shown_ms = 0
        self.live_hint = ""
        self.ghost_suffix = ""
        self.cancel_completion(restore=False)

    def cancel_completion(self, restore: bool) -> None:
        if not self.comp_active:
            return
        if restore:
            self.clusters = list(self.comp_orig_clusters)
            self.cursor = self.comp_orig_cursor
        self.comp_active = False
        self.comp_matches = []
        self.temp_notice = ""

    def sync_editor(self) -> None:
        self.refresh_live_hints()
        self.draw_input_only()
        self.draw_status_if_dirty()

    def insert_text(self, s: str) -> None:
        if not s:
            return
        self.cancel_completion(restore=False)
        self.hist_idx = -1
        was_empty = len(self.clusters) == 0
        if was_empty:
            self.note_draft_started()
        # Merge split combining/ZWJ clusters across read() chunk boundaries at cursor.
        if self.cursor > 0 and (is_cluster_ext(s[0]) or self.clusters[self.cursor - 1].endswith("\u200d")):
            merged = split_clusters(self.clusters[self.cursor - 1] + s)
            self.clusters[self.cursor - 1 : self.cursor] = merged
            self.cursor += len(merged) - 1
        else:
            new_clusters = split_clusters(s)
            self.clusters[self.cursor : self.cursor] = new_clusters
            self.cursor += len(new_clusters)
        self.sync_editor()

    def handle_tab(self, reverse: bool = False) -> None:
        if self.comp_active and self.comp_matches:
            if self.comp_idx < 0:
                self.comp_idx = len(self.comp_matches) - 1 if reverse else 0
            else:
                self.comp_idx = (self.comp_idx + (-1 if reverse else 1)) % len(self.comp_matches)
            choice = self.comp_matches[self.comp_idx]
            rep = split_clusters(choice)
            self.clusters[self.comp_tok_start : self.comp_tok_end] = rep
            self.comp_tok_end = self.comp_tok_start + len(rep)
            self.cursor = self.comp_tok_end
            self.ghost_suffix = ""
            self.temp_notice = f"Tab 补全 [{self.comp_idx + 1}/{len(self.comp_matches)}]: " + "  ".join(self.comp_matches[:8])
            self.temp_notice_until = time.monotonic() + 8.0
            self.draw_input_only()
            self.draw_status_if_dirty()
            return

        # Prioritize structured live suggestions (slash commands & Step/Goal args)
        _, live_matches, lstart, lend = self.compute_live_suggestions()
        if live_matches:
            matches = [it["cmd"] for it in live_matches]
            start = lstart
            prefix = "".join(self.clusters[start : self.cursor])
        else:
            start = self.cursor
            while start > 0 and self.clusters[start - 1] not in (" ", "\t", "\n"):
                start -= 1
            before_tok = "".join(self.clusters[:start]).strip()
            if before_tok:
                first_cmd = before_tok.split()[0]
                arg_cmds = ("/res", "res", "/detail", "detail", "/log", "log", "/ok", "ok", "/no", "no",
                            "/allow", "allow", "/deny", "deny", "/retry", "retry", "/stop", "stop",
                            "/hold", "hold", "/resume", "resume", "/override", "/verify", "/say", "say",
                            "/go", "go", "/cancel", "cancel")
                if first_cmd in arg_cmds:
                    # 已进入命令参数位且无可用未结束候选，直接返回，不再回退全局词表带出历史编号。
                    return
            prefix = "".join(self.clusters[start : self.cursor])
            matches = [w for w in self.completions if w.lower().startswith(prefix.lower())]
        if not matches:
            return
        if len(matches) == 1:
            rep = split_clusters(matches[0] + " ")
            if not self.clusters:
                self.note_draft_started()
            self.clusters[start : self.cursor] = rep
            self.cursor = start + len(rep)
            self.sync_editor()
            return

        # Multiple matches: insert LCP if longer, then enter Tab cycle mode
        self.comp_orig_clusters = list(self.clusters)
        self.comp_orig_cursor = self.cursor
        lcp = matches[0]
        for m in matches[1:]:
            while not m.startswith(lcp):
                lcp = lcp[:-1]
        if len(lcp) > len(prefix):
            rep = split_clusters(lcp)
            self.clusters[start : self.cursor] = rep
            self.cursor = start + len(rep)
        self.comp_active = True
        self.comp_matches = matches
        self.comp_idx = -1
        self.comp_tok_start = start
        self.comp_tok_end = self.cursor
        self.ghost_suffix = ""
        self.temp_notice = f"候选 ({len(matches)}): " + "  ".join(matches[:8]) + "（再按 Tab 循环 / Esc 取消）"
        self.temp_notice_until = time.monotonic() + 8.0
        self.draw_input_only()
        self.draw_status_if_dirty()

    def handle_history(self, delta: int) -> None:
        if not self.history:
            return
        self.cancel_completion(restore=False)
        if delta < 0:  # Up
            if self.hist_idx == -1:
                self.saved_draft = "".join(self.clusters)
                self.hist_idx = len(self.history) - 1
            elif self.hist_idx > 0:
                self.hist_idx -= 1
            else:
                return
            text = self.history[self.hist_idx]
        else:  # Down
            if self.hist_idx == -1:
                return
            if self.hist_idx < len(self.history) - 1:
                self.hist_idx += 1
                text = self.history[self.hist_idx]
            else:
                self.hist_idx = -1
                text = self.saved_draft
        self.clusters = split_clusters(text)
        self.cursor = len(self.clusters)
        self.view_start = 0
        if self.clusters:
            self.note_draft_started()
        else:
            self.draft_view_first = -1
        self.sync_editor()

    def submit_line(self) -> None:
        self.cancel_completion(restore=False)
        text = "".join(self.clusters)
        if not text.strip():
            self.reset_draft()
            self.draw_input_only()
            return
        vf = self.draft_view_first if self.draft_view_first >= 0 else self.displayed_view
        sm = self.draft_shown_ms if self.draft_view_first >= 0 else int((time.monotonic() - self.view_displayed_at) * 1000)
        if not self.emit_input_msg({"kind": "line", "line": text, "viewFirst": vf, "shownMs": sm}):
            return
        self.save_history_item(text)
        shown_text = text.replace("\n", " ↵ ")
        self.reset_draft()
        # Immediately echo user's submitted line cleanly into scrollback!
        self.append_scrollback(f"\x1b[32;1m🥕 › \x1b[0m{shown_text}\n")

    # ---- Key Parsing (Shared across Main & Detail modes!) ----

    def consume_keys(self) -> None:
        while self.inbuf and self.running:
            if self.paste_mode:
                end_idx = self.inbuf.find(b"\x1b[201~")
                if end_idx >= 0:
                    chunk = bytes(self.inbuf[:end_idx])
                    del self.inbuf[: end_idx + 6]
                    decoded = self.utf8_dec.decode(chunk, final=False)
                    self.paste_buf.append(decoded)
                    pasted = "".join(self.paste_buf).replace("\r\n", "\n").replace("\r", "\n")
                    pasted = "".join(
                        c for c in pasted
                        if c == "\n" or c == "\t" or (ord(c) >= 32 and ord(c) != 127 and not (0x80 <= ord(c) <= 0x9F))
                    )
                    self.paste_buf.clear()
                    self.paste_mode = False
                    if self.mode == "main":
                        self.insert_text(pasted)
                    continue
                # Keep trailing bytes in case ESC[201~ splits across read()
                safe_len = max(0, len(self.inbuf) - 6)
                if safe_len == 0:
                    break
                chunk = bytes(self.inbuf[:safe_len])
                del self.inbuf[:safe_len]
                self.paste_buf.append(self.utf8_dec.decode(chunk, final=False))
                continue

            b0 = self.inbuf[0]
            if b0 == 0x1B:
                if len(self.inbuf) == 1:
                    # Wait briefly (50ms) to distinguish standalone Esc from split SSH/tunnel escape sequences
                    r, _, _ = select.select([self.in_fd], [], [], 0.05)
                    if r:
                        more = os.read(self.in_fd, 64)
                        if more:
                            self.inbuf.extend(more)
                    if len(self.inbuf) == 1:
                        del self.inbuf[0]
                        self.on_key("ESC")
                        continue
                b1 = self.inbuf[1]
                if b1 == ord("["):
                    # Linux console F1..F5: ESC [ [ A..E
                    if len(self.inbuf) >= 3 and self.inbuf[2] == ord("["):
                        if len(self.inbuf) < 4:
                            r, _, _ = select.select([self.in_fd], [], [], 0.08)
                            if r:
                                more = os.read(self.in_fd, 64)
                                if more:
                                    self.inbuf.extend(more)
                        if len(self.inbuf) >= 4:
                            del self.inbuf[:4]
                        else:
                            del self.inbuf[:3]
                        continue
                    # Legacy X10 mouse report: ESC [ M <btn> <x> <y> (6 bytes total)
                    if len(self.inbuf) >= 3 and self.inbuf[2] == ord("M"):
                        if len(self.inbuf) < 6:
                            r, _, _ = select.select([self.in_fd], [], [], 0.08)
                            if r:
                                more = os.read(self.in_fd, 64)
                                if more:
                                    self.inbuf.extend(more)
                        if len(self.inbuf) >= 6:
                            btn = self.inbuf[3]
                            del self.inbuf[:6]
                            if btn == 96:
                                self.on_key("WHEEL_UP")
                            elif btn == 97:
                                self.on_key("WHEEL_DOWN")
                        else:
                            del self.inbuf[:3]
                        continue
                    # CSI sequence (including SGR mouse reports up to 32 bytes): final byte in 0x40..0x7e
                    end = -1
                    for j in range(2, min(len(self.inbuf), 32)):
                        if 0x40 <= self.inbuf[j] <= 0x7E:
                            end = j
                            break
                    if end < 0:
                        if len(self.inbuf) >= 32:
                            del self.inbuf[0]
                            continue
                        r, _, _ = select.select([self.in_fd], [], [], 0.08)
                        if r:
                            more = os.read(self.in_fd, 64)
                            if more:
                                self.inbuf.extend(more)
                                continue
                        del self.inbuf[0]
                        self.on_key("ESC")
                        continue
                    seq = bytes(self.inbuf[1 : end + 1])
                    del self.inbuf[: end + 1]
                    if seq == b"[200~":
                        self.paste_mode = True
                        self.paste_buf.clear()
                        continue
                    self.on_csi(seq)
                    continue
                if b1 == ord("O"):
                    if len(self.inbuf) < 3:
                        r, _, _ = select.select([self.in_fd], [], [], 0.08)
                        if r:
                            more = os.read(self.in_fd, 64)
                            if more:
                                self.inbuf.extend(more)
                                continue
                        del self.inbuf[0]
                        self.on_key("ESC")
                        continue
                    # Some terminals emit ESC O 5 ~ / ESC O 6 ~ (4 bytes)
                    if self.inbuf[2] in (ord("5"), ord("6")):
                        if len(self.inbuf) < 4:
                            r, _, _ = select.select([self.in_fd], [], [], 0.08)
                            if r:
                                more = os.read(self.in_fd, 64)
                                if more:
                                    self.inbuf.extend(more)
                        if len(self.inbuf) >= 4 and self.inbuf[3] == ord("~"):
                            seq = bytes(self.inbuf[1:4])
                            del self.inbuf[:4]
                            self.on_ss3(seq)
                            continue
                    seq = bytes(self.inbuf[1:3])
                    del self.inbuf[:3]
                    self.on_ss3(seq)
                    continue
                # Standalone Esc followed by ordinary char (e.g. Esc + 'a' after exiting detail)
                del self.inbuf[0]
                self.on_key("ESC")
                continue

            if b0 < 0x20 or b0 == 0x7F:
                del self.inbuf[0]
                self.on_ctrl(b0)
                continue

            # Regular UTF-8 bytes
            # Consume up to next control/ESC byte
            k = 0
            while k < len(self.inbuf) and self.inbuf[k] >= 0x20 and self.inbuf[k] != 0x7F:
                k += 1
            raw = bytes(self.inbuf[:k])
            del self.inbuf[:k]
            text = self.utf8_dec.decode(raw, final=False)
            if text:
                self.on_text(text)

    def on_csi(self, seq: bytes) -> None:
        # SGR mouse tracking: ESC [ < btn ; x ; y M (press) / m (release)
        if seq.startswith(b"[<") and len(seq) >= 4 and seq[-1:] in (b"M", b"m"):
            if seq[-1:] == b"M":
                parts = seq[2:-1].split(b";")
                if parts and parts[0].isdigit():
                    btn = int(parts[0])
                    if btn & 64:
                        if (btn & 3) == 0:
                            self.on_key("WHEEL_UP")
                        elif (btn & 3) == 1:
                            self.on_key("WHEEL_DOWN")
            return
        mapping = {
            b"[A": "UP",
            b"[B": "DOWN",
            b"[C": "RIGHT",
            b"[D": "LEFT",
            b"[a": "UP",
            b"[b": "DOWN",
            b"[1;2A": "UP",
            b"[1;2B": "DOWN",
            b"[1;3A": "UP",
            b"[1;3B": "DOWN",
            b"[1;5A": "UP",
            b"[1;5B": "DOWN",
            b"[H": "HOME",
            b"[1~": "HOME",
            b"[7~": "HOME",
            b"[1;2H": "HOME",
            b"[1;5H": "HOME",
            b"[F": "END",
            b"[4~": "END",
            b"[8~": "END",
            b"[1;2F": "END",
            b"[1;5F": "END",
            b"[3~": "DELETE",
            b"[5~": "PGUP",
            b"[5;2~": "PGUP",
            b"[5;3~": "PGUP",
            b"[5;5~": "PGUP",
            b"[5^": "PGUP",
            b"[5$": "PGUP",
            b"[6~": "PGDN",
            b"[6;2~": "PGDN",
            b"[6;3~": "PGDN",
            b"[6;5~": "PGDN",
            b"[6^": "PGDN",
            b"[6$": "PGDN",
            b"[Z": "SHIFT_TAB",
            b"[1;5C": "WORD_RIGHT",
            b"[1;5D": "WORD_LEFT",
        }
        key = mapping.get(seq)
        if key:
            self.on_key(key)

    def on_ss3(self, seq: bytes) -> None:
        mapping = {
            b"OA": "UP",
            b"OB": "DOWN",
            b"OC": "RIGHT",
            b"OD": "LEFT",
            b"OH": "HOME",
            b"OF": "END",
            b"O5~": "PGUP",
            b"O6~": "PGDN",
        }
        key = mapping.get(seq)
        if key:
            self.on_key(key)

    def on_ctrl(self, b: int) -> None:
        if b in (0x0D, 0x0A):
            self.on_key("ENTER")
        elif b in (0x7F, 0x08):
            self.on_key("BKSP")
        elif b == 0x09:
            self.on_key("TAB")
        elif b == 0x02:
            self.on_key("CTRL_B")
        elif b == 0x03:
            self.on_key("CTRL_C")
        elif b == 0x04:
            self.on_key("CTRL_D")
        elif b == 0x01:
            self.on_key("HOME")
        elif b == 0x05:
            self.on_key("END")
        elif b == 0x06:
            self.on_key("CTRL_F")
        elif b == 0x0E:
            self.on_key("CTRL_N")
        elif b == 0x0F:
            self.on_key("CTRL_O")
        elif b == 0x10:
            self.on_key("CTRL_P")
        elif b == 0x15:
            self.on_key("CTRL_U")
        elif b == 0x0B:
            self.on_key("CTRL_K")
        elif b == 0x17:
            self.on_key("CTRL_W")
        elif b == 0x19:
            self.on_key("CTRL_Y")

    def on_text(self, text: str) -> None:
        if self.mode == "detail":
            for i, ch in enumerate(text):
                if ch in ("q", "Q"):
                    self.exit_detail()
                    rest = text[i + 1 :]
                    if rest:
                        self.insert_text(rest)
                    return
                body_h = max(1, self.rows - 2)
                if ch == "j":
                    self.scroll_detail_to(self.detail_top + 1)
                elif ch == "k":
                    self.scroll_detail_to(self.detail_top - 1)
                elif ch == " ":
                    self.scroll_detail_to(self.detail_top + body_h)
                elif ch in ("b", "w"):
                    self.scroll_detail_to(self.detail_top - body_h)
                elif ch == "d":
                    self.scroll_detail_to(self.detail_top + max(1, body_h // 2))
                elif ch == "u":
                    self.scroll_detail_to(self.detail_top - max(1, body_h // 2))
                elif ch == "g":
                    self.scroll_detail_to(0)
                elif ch == "G":
                    self.scroll_detail_to(len(self.detail_wrapped))
            return
        # 非主循环安全选择卡片激活时：空输入框直接按单个数字键（1~4）即时选中，无需回车！
        if (
            not self.clusters
            and not self.paste_mode
            and len(text) == 1
            and text in self.displayed_quick_keys
        ):
            elapsed_ms = int((time.monotonic() - self.view_displayed_at) * 1000)
            if elapsed_ms >= 150:
                label = self.displayed_quick_keys[text]
                vf = self.displayed_view
                if self.emit_input_msg({"kind": "line", "line": text, "viewFirst": vf, "shownMs": elapsed_ms, "instant": True}):
                    self.displayed_quick_keys = {}
                    self.append_scrollback(f"\x1b[32;1m🥕 › \x1b[0m\x1b[36;1m[{text}]\x1b[0m {label}\n")
                    return
        self.insert_text(text)

    def on_key(self, key: str) -> None:
        if self.mode == "detail":
            body_h = max(1, self.rows - 2)
            if key in ("ESC", "CTRL_C", "CTRL_O"):
                self.exit_detail()
            elif key == "WHEEL_UP":
                self.scroll_detail_to(self.detail_top - 3)
            elif key == "WHEEL_DOWN":
                self.scroll_detail_to(self.detail_top + 3)
            elif key in ("UP", "CTRL_P", "CTRL_Y"):
                self.scroll_detail_to(self.detail_top - 1)
            elif key in ("DOWN", "ENTER", "CTRL_N"):
                self.scroll_detail_to(self.detail_top + 1)
            elif key in ("PGUP", "CTRL_B", "BKSP"):
                self.scroll_detail_to(self.detail_top - body_h)
            elif key in ("PGDN", "CTRL_F"):
                self.scroll_detail_to(self.detail_top + body_h)
            elif key == "CTRL_U":
                self.scroll_detail_to(self.detail_top - max(1, body_h // 2))
            elif key == "CTRL_D":
                self.scroll_detail_to(self.detail_top + max(1, body_h // 2))
            elif key == "HOME":
                self.scroll_detail_to(0)
            elif key == "END":
                self.scroll_detail_to(len(self.detail_wrapped))
            return

        # Main mode key handling
        if key == "ESC":
            if self.comp_active:
                self.cancel_completion(restore=True)
                self.sync_editor()
            return
        if key == "ENTER":
            self.submit_line()
            return
        if key == "TAB":
            self.handle_tab(reverse=False)
            return
        if key == "SHIFT_TAB":
            self.handle_tab(reverse=True)
            return
        if key in ("UP", "CTRL_P"):
            self.handle_history(-1)
            return
        if key in ("DOWN", "CTRL_N"):
            self.handle_history(1)
            return
        if key == "PGUP":
            now = time.monotonic()
            if now >= self.pending_pgup_until:
                self.pending_pgup_until = now + 1.5
                self.temp_notice = "正在打开会话历史…"
                self.temp_notice_until = now + 1.5
                self.draw_status_if_dirty()
                self.emit_input_msg({"kind": "pgup"})
            return
        if key == "CTRL_O":
            self.emit_input_msg({"kind": "expand"})
            return
        if key in ("PGDN", "WHEEL_UP", "WHEEL_DOWN", "CTRL_B", "CTRL_F", "CTRL_Y"):
            return
        if key == "LEFT":
            self.cancel_completion(restore=False)
            if self.cursor > 0:
                self.cursor -= 1
                self.sync_editor()
            return
        if key == "RIGHT":
            self.cancel_completion(restore=False)
            if self.cursor < len(self.clusters):
                self.cursor += 1
                self.sync_editor()
            elif self.ghost_suffix:
                # Re-validate ghost suffix against current buffer before accepting!
                self.refresh_live_hints()
                if self.ghost_suffix:
                    self.insert_text(self.ghost_suffix)
            return
        if key == "WORD_LEFT":
            self.cancel_completion(restore=False)
            while self.cursor > 0 and self.clusters[self.cursor - 1] == " ":
                self.cursor -= 1
            while self.cursor > 0 and self.clusters[self.cursor - 1] != " ":
                self.cursor -= 1
            self.sync_editor()
            return
        if key == "WORD_RIGHT":
            self.cancel_completion(restore=False)
            n = len(self.clusters)
            while self.cursor < n and self.clusters[self.cursor] != " ":
                self.cursor += 1
            while self.cursor < n and self.clusters[self.cursor] == " ":
                self.cursor += 1
            self.sync_editor()
            return
        if key == "HOME":
            self.cancel_completion(restore=False)
            if self.cursor != 0:
                self.cursor = 0
                self.view_start = 0
                self.sync_editor()
            return
        if key == "END":
            self.cancel_completion(restore=False)
            if self.cursor != len(self.clusters):
                self.cursor = len(self.clusters)
                self.sync_editor()
            return
        if key == "BKSP":
            self.cancel_completion(restore=False)
            if self.cursor > 0:
                del self.clusters[self.cursor - 1]
                self.cursor -= 1
                self.hist_idx = -1
                if not self.clusters:
                    self.draft_view_first = -1
                self.sync_editor()
            return
        if key == "DELETE":
            self.cancel_completion(restore=False)
            if self.cursor < len(self.clusters):
                del self.clusters[self.cursor]
                self.hist_idx = -1
                if not self.clusters:
                    self.draft_view_first = -1
                self.sync_editor()
            return
        if key == "CTRL_U":
            self.cancel_completion(restore=False)
            if self.cursor > 0:
                del self.clusters[: self.cursor]
                self.cursor = 0
                self.view_start = 0
                self.hist_idx = -1
                if not self.clusters:
                    self.draft_view_first = -1
                self.sync_editor()
            return
        if key == "CTRL_K":
            self.cancel_completion(restore=False)
            if self.cursor < len(self.clusters):
                del self.clusters[self.cursor :]
                self.hist_idx = -1
                if not self.clusters:
                    self.draft_view_first = -1
                self.sync_editor()
            return
        if key == "CTRL_W":
            self.cancel_completion(restore=False)
            if self.cursor > 0:
                end = self.cursor
                while self.cursor > 0 and self.clusters[self.cursor - 1] == " ":
                    self.cursor -= 1
                while self.cursor > 0 and self.clusters[self.cursor - 1] != " ":
                    self.cursor -= 1
                del self.clusters[self.cursor : end]
                self.hist_idx = -1
                if not self.clusters:
                    self.draft_view_first = -1
                self.sync_editor()
            return
        if key == "CTRL_C":
            self.cancel_completion(restore=False)
            if self.clusters:
                self.reset_draft()
                self.sync_editor()
                return
            now = time.monotonic()
            if now - self.last_ctrl_c < 2.0:
                self.begin_eof_drain()
            else:
                self.last_ctrl_c = now
                self.temp_notice = "再按一次 Ctrl+C 退出（或输入 q）"
                self.temp_notice_until = now + 2.0
                self.draw_status_if_dirty()
            return
        if key == "CTRL_D":
            if not self.clusters:
                self.begin_eof_drain()
            elif self.cursor < len(self.clusters):
                del self.clusters[self.cursor]
                self.hist_idx = -1
                if not self.clusters:
                    self.draft_view_first = -1
                self.sync_editor()

    def begin_eof_drain(self) -> None:
        if not self.eof_sent:
            self.eof_sent = True
            self.eof_deadline = time.monotonic() + 1.5
            self.emit_input_msg({"kind": "eof"})

    def write_cols_file(self) -> None:
        try:
            tmp = os.path.join(self.sess_dir, "cols.tmp")
            dst = os.path.join(self.sess_dir, "cols")
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(str(self.cols))
            os.replace(tmp, dst)
        except OSError:
            pass

    def handle_resize(self) -> None:
        self.resize_pending = False
        new_cols, new_rows = self.query_size()
        if new_cols == self.cols and new_rows == self.rows:
            return
        self.cols, self.rows = new_cols, new_rows
        self.write_cols_file()
        if self.mode == "detail":
            self.draw_detail()
            # 通知 JX 按新终端宽度重排详情页（例如 Markdown 表格在桌面与手机卡片模式间自动切换）。
            self.emit_input_msg({"kind": "detail_resize"})
        elif self.dock_drawn:
            self.flush_seq("\r\x1b[J" + self.seq_dock())

    def parent_alive(self) -> bool:
        try:
            os.kill(self.parent_pid, 0)
            return True
        except OSError:
            return False

    def is_foreground(self) -> bool:
        try:
            return os.tcgetpgrp(self.in_fd) == os.getpgrp()
        except OSError:
            return True

    def run(self) -> None:
        os.makedirs(self.out_dir, exist_ok=True)
        os.makedirs(self.in_dir, exist_ok=True)

        def on_winch(sig, frame):
            self.resize_pending = True
            try:
                os.write(self.wake_w, b"w")
            except OSError:
                pass

        def on_term(sig, frame):
            self.running = False
            try:
                os.write(self.wake_w, b"q")
            except OSError:
                pass

        signal.signal(signal.SIGWINCH, on_winch)
        signal.signal(signal.SIGTERM, on_term)
        signal.signal(signal.SIGHUP, on_term)
        signal.signal(signal.SIGTTOU, signal.SIG_IGN)

        self.old_termios = termios.tcgetattr(self.in_fd)
        raw = termios.tcgetattr(self.in_fd)
        raw[0] &= ~(termios.IXON | termios.IXOFF | termios.ICRNL | termios.INLCR | termios.IGNCR | termios.ISTRIP)
        raw[1] &= ~termios.OPOST
        raw[3] &= ~(termios.ICANON | termios.ECHO | termios.ECHONL | termios.ISIG | termios.IEXTEN)
        raw[6][termios.VMIN] = 1
        raw[6][termios.VTIME] = 0

        try:
            termios.tcsetattr(self.in_fd, termios.TCSANOW, raw)
            write_all(self.out_fd, b"\x1b[?2004h")
            self.write_cols_file()
            # Signal readiness to JX
            with open(os.path.join(self.sess_dir, "ready"), "w") as f:
                f.write(str(os.getpid()))

            last_parent_check = time.monotonic()
            last_size_check = last_parent_check
            while self.running:
                self.poll_out_frames()
                if not self.running:
                    break
                if self.eof_sent and time.monotonic() >= self.eof_deadline:
                    break
                if self.resize_pending:
                    self.handle_resize()
                if self.temp_notice and time.monotonic() >= self.temp_notice_until:
                    self.draw_status_if_dirty()

                watch_fds = [self.wake_r] if self.eof_sent else [self.in_fd, self.wake_r]
                r, _, _ = select.select(watch_fds, [], [], 0.03)
                if self.wake_r in r:
                    try:
                        os.read(self.wake_r, 64)
                    except OSError:
                        pass
                if not self.eof_sent and self.in_fd in r:
                    try:
                        data = os.read(self.in_fd, 4096)
                    except OSError:
                        break
                    if not data:
                        self.begin_eof_drain()
                        continue
                    self.inbuf.extend(data)
                    self.consume_keys()

                now = time.monotonic()
                if now - last_size_check >= 0.25:
                    last_size_check = now
                    if self.query_size() != (self.cols, self.rows):
                        self.handle_resize()
                if now - last_parent_check >= 0.5:
                    last_parent_check = now
                    if not self.parent_alive():
                        break
        finally:
            try:
                if self.mode == "detail":
                    write_all(self.out_fd, b"\x1b[?1006l\x1b[?1000l\x1b[?1049l")
                    self.mode = "main"
                    if self.pending_appends:
                        body = "".join(self.pending_appends).replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
                        self.pending_appends.clear()
                        prefix = "\r\x1b[J" if self.dock_drawn else ""
                        write_all(self.out_fd, (prefix + body).encode("utf-8", "replace"))
                    elif self.dock_drawn:
                        write_all(self.out_fd, b"\r\x1b[J")
                elif self.dock_drawn:
                    write_all(self.out_fd, b"\r\x1b[J")
                write_all(self.out_fd, b"\x1b[?1006l\x1b[?1000l\x1b[?2004l\x1b[?7h\x1b[?25h")
            except OSError:
                pass
            if self.old_termios is not None and self.is_foreground():
                try:
                    termios.tcsetattr(self.in_fd, termios.TCSANOW, self.old_termios)
                except OSError:
                    pass
            try:
                os.close(self.wake_r)
                os.close(self.wake_w)
            except OSError:
                pass
            if not self.parent_alive():
                shutil.rmtree(self.sess_dir, ignore_errors=True)


if __name__ == "__main__":
    if len(sys.argv) < 4:
        sys.exit(2)
    TtyHost(sys.argv[1], int(sys.argv[2]), sys.argv[3]).run()
