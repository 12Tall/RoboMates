# RoboMates (`rbm`)

[中文](README.md) | [English](README.en.md)

**群英荟萃 · 萝卜开会** (*Gathering of Heroes — A Meeting of Radishes*) — a local multi-agent collaboration workspace built with [12Tall/JX](https://github.com/12Tall/JX). Organize the AI coding CLIs already on your machine (`claude`, `codex`, `agy`, `pi`) into a coordinated local engineering team that plans, codes, tests, cross-reviews, and asks for your approval at the moments that matter.

<img src="assets/carrot.png" width="124" alt="Royal Carrot — orange carrot wearing an official hat and holding a scroll">

**Royal Carrot (`intake`)** acts as your workspace lead: understanding requests, reading project context, and breaking down goals. Specialist members — **Dev**, **Test**, **Review**, **Plan**, **Design**, **Security**, and **Release** — work in handoff loops with Git-snapshot evidence, automatic rework on test/review failures, and single-keypress user confirmations.

[Demo Board](workspace.html) · [Roles & Workspaces](docs/workspaces.md) · [v2 Spec](docs/v2-spec.md) · [Planning & Acceptance](docs/plan.md) · [Verification Notes](docs/verification.md)

---

## Key Features

- **Heterogeneous Multi-Model Team & Auto-Fallback**: Probes actually runnable local AI CLIs (2s health probe + automatic `--help` flag discovery), assigns complementary models per role (e.g., Claude Opus for planning/review, Codex for implementation, Agy for design/release), and supports automatic cross-provider fallback (`!fallback auto`) and periodic role rotation (`!rotate`).
- **Zero-Flicker Interactive Terminal**: Powered by a persistent single-owner Python 3 TTY host (`src/v2/tty_host.py`) with live `/` command hints, inline ghost completions, Tab completion, `PgUp` chat history, alternate-screen detail views (`/plan`, `/history`, `/res`, live-following `/log`, `Esc` to return), and responsive Markdown tables that dynamically switch between desktop aligned tables and mobile narrow cards on window resize.
- **Low-Friction, High-Safety Human-in-the-Loop**:
  - Instant **single-keypress (`1`–`4`, no Enter)** choices on safe confirmation cards and multi-card queues (`[1/N]`), plus mid-flight redirection (`/no <feedback>`) while a step is running.
  - Default `auto` workspace permission mode (`!perm auto|strict`) lifts read-only `.git` and toolchain mounts so coding, tests, and local commits run smoothly.
  - **Hard Security Guardrails**: Permission prompts, `release` authorization, and destructive `/cancel` actions are NEVER bound to single-keypress shortcuts and NEVER bypass `seen`-state verification.
- **Automatic Environment & Local Toolchain Discovery**: Automatically surveys project stack, Git status, test commands, and local specialized CLI tools (`git`, `gh`, `rg`, `fd`, `jq`, `cargo`, `pytest`, etc.) at startup and shares them with all agents; progressively learns from user operations (`/tools` to inspect/rescan); asks via numbered options before installing missing tools, and can fall back to self-built `.robomet/tools/*.jx` scripts using the bundled `jx` engine (`$RBM_JX`).
- **Evidence-Based Delivery & Safe Self-Hosting**: Captures Git tree snapshots before and after write steps, extracts diffs for downstream reviewers, auto-reworks failed checks, and ships a full self-hosting gate (`scripts/verify.sh`) plus lock-protected, isolated-smoke-tested, rollback-safe atomic installer (`scripts/install-self.sh`).

---

## Quick Start

### Prerequisites
- Linux (verified on Linux x86-64)
- [12Tall/JX](https://github.com/12Tall/JX) 0.16.0 (bundled inside the standalone `rbm` binary at build time)
- Python 3 (for the persistent TTY host; gracefully degrades to plain text if unavailable)
- One or more logged-in local AI CLIs (`claude`, `codex`, `agy`, `pi`; offline mode also works without any CLI)

### Build & Install `rbm`

```bash
# Point to your jx binary if not already on PATH
export JX="${JX:-$(command -v jx)}"

# Option 1: Verify, build, smoke-test, and atomically install to ~/.local/bin/rbm (backs up previous version)
sh scripts/install-self.sh

# Option 2: Build standalone single-file CLI with bundled jx
sh scripts/build-cli.sh dist/rbm
```

### Launch in Any Project

```bash
rbm
```

On first launch, `rbm` automatically:
1. Detects working local AI CLIs and sets up recommended role bindings (customizable anytime via `/bind`, `/use`, `/swap`);
2. Surveys your project stack, Git repo, and local CLI toolchain (`/tools` to view or rescan);
3. Drops you into a direct chat with Royal Carrot — casual questions stay pure chat without creating noisy plans, while concrete tasks are broken down and executed automatically.

---

## Everyday Commands

| Command | Description |
| --- | --- |
| Type directly | Chat with Royal Carrot, request features, or refine work |
| Press `1`–`4` (no Enter) | Pick numbered choices on active confirmation or question cards |
| `plan` / `plan all` | Open full plan & status detail view (`Esc` to return) |
| `history` / `PgUp` | Browse full conversation history (`Esc` to return) |
| `res [S#]` / `log [S#]` | View full step output or live-following execution logs (`Esc` to return) |
| `tools` / `/tools scan` | View or rescan project stack, local CLI tools, and `.robomet/tools/*.jx` scripts |
| `/go` · `/ok` · `/no <note>` | Start proposed goal / accept step / request rework (even mid-flight while running) |
| `/retry` · `/stop` · `/cancel` | Retry / stop running step or thinking turn / cancel goal |
| `/allow` · `/deny` | Explicitly approve or reject permission and release requests |
| `/verify <cmd>` · `!release <cmd>` | Configure automated verification command / human-gated release command |
| `/must [G#\|S#] <rule>` · `/constraints` | Propose a rule and inspect its source, wording, scope and status. The default scope is the workspace. |
| `/draft C# <wording>` · `/confirm C#` | Write or revise a draft, then confirm the latest card |
| `/retire C# [reason]` | Discard a draft or deactivate a rule |
| `!perm auto\|strict` · `!fallback auto` | Switch permission mode / enable automatic cross-provider fallback |
| `/setup` · `/bind` · `/swap` · `/use` | Auto-bind, rebind a role, swap two roles, or unify providers |
| `q` / `Ctrl+D` | Exit cleanly |

For example, `/must G3 Keep the old API` asks Royal Carrot to draft a rule for G3. You can also ask to save a rule in chat. Both paths require explicit confirmation. Use `/pending` to review the original text, scope and draft. If offline or revising the wording, enter `/draft C12 Preserve all public API endpoints` with the ID on your card. Type `/confirm C12` and press Enter in the interactive terminal to apply that version to future steps in G3. Legacy `rbm tui` requires a manual draft before confirmation. Existing confirmed rules retain their status.

With `/verify` configured, a default test step runs the configured command. For live model testing, ask for a separate test step with `"exec":"model"` and bind the test role. The report distinguishes model claims from command results even after review.

Changes during review require a fresh review. A mismatch with the approved snapshot stops release and invalidates approval. When upstream work changes after release, read the release card. For step S3, type `/no S3 Republish` and approve the new command, or type `/override S3 Keep the previous release` to record an exception.

`rbm migrate` lists unconfirmed rules and rules with no matching step. Use `/must` to resubmit them with the intended scope. Check `/constraints` for rules that earlier migrations may have applied globally. Repeated migration leaves retired rules inactive.

> Legacy v1 subcommands (`init`, `add`, `board`, `step`, `fuse`, `export` MCP server, etc.) remain available via `rbm <subcommand>` or `"$JX" run src/main.jx -- <subcommand>`.

---

## Team Roster

| Role | Persona | Responsibility |
| --- | --- | --- |
| `intake` | Royal Carrot (宫廷胡萝卜) | Workspace lead, intake, and orchestration (read-only) |
| `plan` / `architect` | Royal Green / White Radish | Planning and architecture |
| `design` | Royal Water Radish | UX & interface design |
| `dev` / `automation` | Royal Red / Cherry Radish | Implementation, fixes, and automation scripts |
| `test` | Royal Purple Radish | Automated verification & testing |
| `review` / `security` | Royal Qing / Black Radish | Code review, evidence audit, and security checks |
| `release` | Royal Yellow Radish | Explicitly authorized release & installation |
| `knowledge` | Royal Jade Radish | Documentation & knowledge capture |

Open [workspace.html](workspace.html) locally in a browser to preview the offline team gallery and demo task board (sample data only).

---

## Development, Testing & Self-Hosting

```bash
# Fast self-hosting verification: py_compile + JX strict checks + v2 suites + temp-dir build + 18 real-PTY tests
sh scripts/verify.sh

# Full verification (includes all v1 + v2 offline suites in tests/all.jx + 18 real-PTY tests)
sh scripts/verify.sh --full
```

- All workspace state lives in `.robomet/` (gitignored by default so your repository stays clean).
- For self-hosting, configure `!verify sh scripts/verify.sh` and `!release sh scripts/install-self.sh` so `rbm` can verify, review, and safely upgrade itself under your approval.

---

**🥕 In Tribute to Zhao Lirong (致敬赵丽蓉老师)**

The Chinese subtitle **「群英荟萃 · 萝卜开会」** (*Gathering of Heroes — A Meeting of Radishes*) and the Royal Radish team personas pay tribute to the beloved Chinese performing artist **Zhao Lirong (赵丽蓉老师)** and her timeless sketch *Dagong Qiyu (《打工奇遇》)* — honoring humor, honesty, and grounded craftsmanship in turning complex work into something clear and joyful.
