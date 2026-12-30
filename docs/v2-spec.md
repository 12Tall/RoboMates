# RoboMates v2 核心架构与接口契约（冻结版）

本文由主控、Claude Opus、Codex 联合设计，作为 v2 重写的唯一模块接口契约。所有 `src/v2/*.jx` 严格遵守自上而下单向依赖，且须通过 `jx check <file> --strict`。

## JX 0.16.0 编码约束（必守）
- 函数参数与返回可省略类型或标注 `string` / `i32` / `bool` / `string[]`；**禁止匿名函数表达式** `fn() {}`。
- 空数组必须显式标注类型：`const xs: string[] = []`；动态字典用 `JSON.parse("{}")` 并用 `JSON.has(obj, key)` 判断键存在。
- 二元组返回（如 `const text, err = readText(...)`）在访问 `text` 前必须先在独立 `if err != null { ... }` 或 `if err == null { ... }` 中校验 `err`。
- `std.fs` 常用：`makeDir`, `readDir`, `readText`, `writeTextNew`；`std.os`：`runProcess`, `processId`, `getEnv`, `currentDir`；`std.time`：`unixMillis`, `monotonicNanos`；`std.string`：`split`, `replaceAll`；`std.unicode`：`utf8Length`；`std.ascii`：`fromCode`；`std.io`：`writeStdout`, `writeStderr`。

---

## 1. 数据模型（`db` 快照结构）

v2 数据目录位于 `<home>/v2/`（由 `src/workspace.jx` 解析 `<root>` 后加 `/v2`）：
- `<v2root>/events/<seq>.json`：递增事件日志（`seq` 从 1 开始，原子 `writeTextNew` 抢号）。
- `<v2root>/attempts/<attemptId>/`：每次外部执行目录（`spec.json`, `prompt.txt`, `out.txt`, `err.txt`, `exit`, `lock`）。
- `<v2root>/engine.lock`：单引擎进程互斥锁（`flock -n`）。
- `<v2root>/tmp/`：临时文件（如 `GIT_INDEX_FILE`），绝不写入用户工作树。

`db` 对象结构（由 `model.emptyDb(v2root, cwd, title)` 初始化）：
```json
{
  "root": "<v2root>",
  "cwd": "<workspace cwd>",
  "title": "<workspace title>",
  "seq": 1,
  "held": null,
  "config": {
    "timeout": 300,
    "context": 49152,
    "parallel": 2,
    "env": "",
    "verify": "",
    "release": "",
    "rotate": 0,
    "autoStart": "on",
    "fallback": ""
  },
  "bindings": {
    "intake": { "provider": "offline", "model": "" },
    "plan": { "provider": "offline", "model": "" },
    "design": { "provider": "offline", "model": "" },
    "dev": { "provider": "offline", "model": "" },
    "test": { "provider": "offline", "model": "" },
    "review": { "provider": "offline", "model": "" },
    "release": { "provider": "offline", "model": "" },
    "architect": { "provider": "offline", "model": "" },
    "automation": { "provider": "offline", "model": "" },
    "security": { "provider": "offline", "model": "" },
    "knowledge": { "provider": "offline", "model": "" }
  },
  "messages": [],
  "goals": {},
  "goalIds": [],
  "steps": {},
  "stepIds": [],
  "attempts": {},
  "attemptIds": [],
  "constraints": [],
  "patterns": {},
  "lastRotateDone": 0
}
```
注：`messages` 和 `constraints` 均存 `JSON.stringify(...)` 后的 `string[]`（JX 类型安全）。

### 实体字段
- **Message**：`{ id: "M<seq>", role: "user"|"assistant"|"system", text, at, attemptId: "", processed: false }`
- **Goal**：`{ id: "G<seq>", title, brief, refs: string[], state: "proposed"|"active"|"done"|"cancelled", stepIds: string[], createdAt }`
- **Step**（仅 5 种状态：`queued` | `running` | `needs_user` | `done` | `cancelled`）：
  `{ id: "S<n>", goalId, role, text, needs: string[], rev: 1, state, held: null, ask: null, grants: string[], evidence: null, lastAttemptId: "", lastResult: "", redoCount: 0, version: "<seq>" }`
- **Ask**（挂载在 `step.ask`）：
  `{ kind: "question"|"permission"|"accept"|"failure"|"review_fail", text, request: null, attemptId }`
  - `request`（权限请求时）：`{ kind: "shell"|"write"|"network"|"release", scope, why }`
- **Evidence**（挂载在 `step.evidence`）：
  `{ level: "verified"|"user"|"override", treeBefore, treeAfter, exit, command, artifact, verdict, inputRevs: {}, note, at }`
- **Attempt**：
  `{ id: "A<seq>", kind: "turn"|"step"|"verify"|"release", stepId: "", msgIds: string[], rev: 0, nonce, provider, model, role, dir, state: "running"|"done"|"failed"|"aborted", exit: -1, outFile, errFile, treeBefore: "", treeAfter: "", startedAt, endedAt: "" }`
- **Constraint**：
  `{ id: "C<seq>", rule, scope: "all"|<goalId>|<stepId>, status: "confirmed"|"retired", quote, reason }`

---

## 2. 事件列表（`model.check(db, e)` 与 `model.apply(db, e)`）

所有事件带 `{ seq, at, kind, ... }`：
1. `config`：`{ kind: "config", key, value }`
2. `bind`：`{ kind: "bind", role, provider, model, doneCount? }`
3. `message`：`{ kind: "message", role: "user"|"assistant"|"system", text, attemptId?: "", processedMsgIds?: string[] }`
4. `goal.propose`：`{ kind: "goal.propose", title, brief, refs: string[], steps: [{ role, text, needs: i32[] }], autoStart: bool }`
   - `steps[i].needs` 为 0-based 步骤索引数组，落地后转为 `S<id>` 引用。
   - 若 `autoStart == true` 且不含 `release` 角色，Goal 直接 `active`，否则 `proposed`。
5. `goal.start`：`{ kind: "goal.start", goalId }`（`proposed -> active`）
6. `goal.cancel`：`{ kind: "goal.cancel", goalId, reason }`（取消 Goal 及所有未完成 Step）
7. `attempt.start`：`{ kind: "attempt.start", kindTag: "turn"|"step"|"verify"|"release", stepId, msgIds: string[], nonce, provider, model, role, dir, outFile, errFile, treeBefore }`
   - 若 `stepId != ""`：要求 `policy.canStart(db, stepId).ok == true`，置 `step.state = "running"`, `step.lastAttemptId = attemptId`, `step.ask = null`。
8. `attempt.end`：`{ kind: "attempt.end", attemptId, exit, timedOut: bool, treeAfter, outcome: "done"|"question"|"permission"|"blocked"|"review_fail"|"accept"|"failed", verdict, summary, askText, permRequest, inputRevs, note, msgText }`
   - 仅当 `attempt.state == "running"` 时生效（防止重复收尾）。
   - 若 `attempt.kind == "turn"`：标记 `attempt.msgIds` 对应的用户消息 `processed = true`；若 `msgText != ""`，追加一条 assistant `Message`。
   - 若 `attempt.kind == "step"|"verify"|"release"`：
     - `outcome == "done"` -> `step.state = "done"`, 写入 `evidence`（`level: "verified"`），更新 `step.lastResult`。
     - `outcome == "question"|"permission"|"blocked"|"review_fail"|"accept"|"failed"` -> `step.state = "needs_user"`, 写入 `step.ask`，并按规则记入 `db.patterns`（失败/阻塞时）。
9. `step.accept`：`{ kind: "step.accept", stepId, note, override: bool }`
   - `override == false`：严禁放行 `ask.kind == "review_fail"` 或 `ask.kind == "permission"`！仅用于 `accept` / `manual` 验收，`evidence.level = "user"`。
   - `override == true`：要求 `note != ""`，用于显式例外放行，`evidence.level = "override"`。
10. `step.redo`：`{ kind: "step.redo", stepId, reason, auto: bool }`
    - `step.rev += 1`, `step.state = "queued"`, `step.ask = null`, `step.evidence = null`, `step.redoCount += (auto ? 1 : 0)`。
11. `ask.resolve`：`{ kind: "ask.resolve", stepId, action: "answer"|"allow"|"deny"|"retry", text, grant?: string, scope?: "step"|"goal" }`
    - `answer`：禁止用于 `ask.kind == "permission"`！追加回答到 `step.text` 或 dialog 备注，置 `step.state = "queued"`, `step.ask = null`。
    - `allow`：仅用于 `ask.kind == "permission"`，追加 `grant` JSON 到 `step.grants`（若 `scope == "goal"` 则加入该 Goal 下同角色步骤），置 `step.state = "queued"`, `step.ask = null`。
    - `deny`：清除 `ask.kind == "permission"` 为 `ask.kind = "failure"`（保留 `needs_user`，不级联破坏下游，由用户决定重试或取消）。
    - `retry`：清 `ask`，置 `step.state = "queued"`。
12. `hold` / `resume`：`{ kind: "hold", target: "all"|<stepId>, note }` / `{ kind: "resume", target: "all"|<stepId> }`（不改变 `step.state` 与 `step.version`）。
13. `constrain` / `retire`：`{ kind: "constrain", rule, scope, quote }` / `{ kind: "retire", cid, reason }`。

---

## 3. 模块导出契约

### A. Stage 1（Opus 负责：`log.jx`, `model.jx`, `policy.jx`, `protocol.jx`）
- **`src/v2/log.jx`**:
  - `export fn load(v2root: string, cwd: string, title: string)` -> 返回重放后的 `db`
  - `export fn refresh(db)` -> 增量重放新事件
  - `export fn append(v2root: string, cwd: string, title: string, e)` -> 原子刷新 + `model.check` + `writeTextNew` 抢号写入 + 返回 `{ db, event }`
- **`src/v2/model.jx`**:
  - `export fn emptyDb(v2root: string, cwd: string, title: string)`
  - `export fn check(db, e)` -> 纯校验，**不修改 `db`**，违规 `throw` 清晰中文错误
  - `export fn apply(db, e)` -> 确定性修改 `db`
  - `export fn effectiveBinding(db, role: string)` -> 返回 `{ provider, model }`（`intake` 离线时自动兜底 `plan`）
- **`src/v2/policy.jx`**:
  - `export fn isFresh(db, stepId: string): bool` -> 判断 `done` 步骤是否仍有效（所有 `needs` 步骤的当前 `rev` 与 `evidence.inputRevs` 一致，且 `treeAfter` 与前置 `treeAfter` 一致）
  - `export fn isHeld(db, stepId: string): bool`
  - `export fn canStart(db, stepId: string)` -> 返回 `{ ok: bool, reason: string }`（含 Goal 必须 `active`、非 `held`、所有 `needs` 均为 `done` 且 `isFresh`、同工作区写角色互斥、并行上限、非 offline/非 release 自动启动等）
  - `export fn nextActions(db)` -> 返回 `string[]`（JSON 数组）：
    - `{ kind: "turn", msgIds: string[] }`（当有未处理 user `Message` 且当前无运行中 `turn` attempt 且 `effectiveBinding(db, "intake").provider != "offline"`）
    - `{ kind: "redo", stepId, targetId, reason }`（当 `review`/`test` 因 `review_fail` 停在 `needs_user` 且其前置非 `test`/`review` 祖先 `redoCount < 2`）
    - `{ kind: "redo_stale", stepId, reason }`（当 `test`/`review` 为 `done` 但 `!isFresh(db, stepId)` 且其 `needs` 已全部 `done && isFresh`）
    - `{ kind: "verify", stepId }`（当 `step.role == "test"` 且 `step.state == "queued"` 且 `canStart` 且 `db.config.verify != ""`）
    - `{ kind: "step", stepId }`（当 `step.state == "queued"` 且 `canStart(db, stepId).ok`）
  - `export fn openAsks(db)` -> 返回需要用户处理的 `Step` 列表（`stepIds: string[]`）
  - `export fn activeConstraints(db, goalId: string, stepId: string): string[]`
- **`src/v2/protocol.jx`**:
  - `export fn makeNonce(seq: i32, nanos: i64): string` -> 8 位十六进制/字母数字随机标记
  - `export fn parseTail(raw: string, nonce: string)` -> 仅检查最后一个非空行是否以 `"RBM-" + nonce + " "` 开头并严格 `JSON.parse`；返回 `{ found: bool, valid: bool, data, body: string, error: string }`（`body` 为去掉尾行后的完整正文，绝不截断！）

### B. Stage 2（Codex 负责：`adapters.jx`, `evidence.jx`, `worker.jx`, `engine.jx`）
- **`src/v2/adapters.jx`**:
  - `export fn capabilities(provider: string)` -> `{ granularity: "exact"|"coarse"|"none", canWrite: bool, canRead: bool }`
  - `export fn buildArgs(provider: string, model: string, role: string, grants: string[], promptFile: string)` -> `{ argv: string[], stdinFile: string, actualScope: string }`
    - **硬规则**：
      - `pi` 只读角色必须传 `--tools read,grep,find,ls`（绝不省略 `--tools`，否则默认含 `write`/`bash`！）。
      - `claude` 只读角色 `--tools "Read,Glob,Grep"`，写角色 `--tools "Read,Edit,Write,Glob,Grep,Bash" --permission-mode acceptEdits`，单项命令授权时用 `--allowedTools`（不顺带放开写权限）。
      - `codex` 只读 `--sandbox read-only`，写角色 `--sandbox workspace-write`，`network` 授权仅追加 `-c sandbox_workspace_write.network_access=true`（**绝不因 network 授权把只读角色升级为 workspace-write**）。
      - `agy` 只读 `--mode plan --sandbox --print`，写角色 `--sandbox --print`。
      - 任何 `provider` 传参优先从 `promptFile` 通过 stdin 或安全位置参数传入（兼容现有离线测试替身）。
- **`src/v2/evidence.jx`**:
  - `export fn snapshotTree(cwd: string, tmpDir: string): string` -> 若 `cwd` 是 git 仓库，使用 `GIT_INDEX_FILE=<tmpDir>/idx-<pid>` 执行 `git add -A && git write-tree` 返回 tree SHA（不改用户暂存区，完成后删除临时 index）；非 git 目录返回 `""`。
  - `export fn changedFilesCount(cwd: string, treeBefore: string, treeAfter: string): i32` -> 通过 `git diff-tree --no-commit-id --name-only -r` 统计变更文件数。
  - `export fn judgeStep(db, step, attempt, parsedTail, exitCode: i32, outBody: string, treeAfter: string)` -> 返回 `{ outcome, verdict, summary, askText, permRequest, note }`：
    - 严格按角色判定：`dev` 要求 `status=="done"` 且（非 git 则 `outcome="accept"`，git 仓库须 `treeAfter != treeBefore` 否则 `outcome="accept"` 提醒无代码变更）；`test`（若走模型而非 `verify`）不自动 `done` 而是 `accept`；`review` 要求 `verdict=="pass"` 才 `done`，`verdict=="fail"` 为 `review_fail`；缺失/非法尾行返回 `accept`/`failed`；`question`/`permission`/`blocked` 原样转 `needs_user`。
- **`src/v2/worker.jx`**:
  - `export fn spawnAttempt(v2root: string, attemptDir: string, cwd: string, argv: string[], stdinFile: string, envNames: string, timeoutSec: i32)` -> 用 `setsid` + `flock -n <attemptDir>/lock` + `timeout --kill-after=10s` 启动后台进程，stdout -> `out.txt`，stderr -> `err.txt`，退出码先写 `exit.tmp` 再 `mv` 到 `exit`。
  - `export fn isAlive(attemptDir: string): bool` -> 用 `flock -n <attemptDir>/lock true` 探测（退出非 0 表示仍存活，不依赖 PID！）。
  - `export fn readExit(attemptDir: string)` -> 返回 `{ finished: bool, code: i32 }`。
  - `export fn stopAttempt(attemptDir: string)` -> 尝试终止进程组（读取 `pgid` 发 `TERM`）。
- **`src/v2/engine.jx`**:
  - `export fn stepOnce(v2root: string, cwd: string, title: string)` -> 单次非阻塞 tick（适合 UI 循环和单元测试）：`recover` + 收尾已退出 `Attempt` + 调用 `policy.nextActions` 启动就绪项（包括 `turn`、`step`、`verify`、`redo`、`redo_stale`），返回产生的摘要通知列表 `string[]`！
  - `export fn pump(v2root: string, cwd: string, title: string, untilIdle: bool)` -> 持有 `<v2root>/engine.lock` 运行循环（`rbm go` 用 `untilIdle=true` 直到无在途/可执行项退出）。
  - 注：`engine.jx` 调用 `prompts.buildTurnPrompt` 与 `prompts.buildStepPrompt` 构造提示词。

### C. Stage 3（主控负责：`prompts.jx`, `command.jx`, `render.jx`, `ui.jx`, `migrate.jx`, `main.jx`）
- **`src/v2/prompts.jx`**:
  - `export fn buildTurnPrompt(db, msgIds: string[], nonce: string): string` -> 多轮对话历史（保留完整原文，超预算时保留最近轮次）+ 活跃 Goal/Step 摘要 + `RBM-<nonce>` 动作协议（支持 `propose` / `start_goal` / `answer`；纯聊天不输出尾行）。
  - `export fn buildStepPrompt(db, stepId: string, nonce: string): string` -> Goal `brief` + `refs` 引用的用户原话 + 已确认 `constraints`（不截断，超预算报错）+ 前置 `needs` 步骤的完整成果（按预算逐级压缩远端祖先）+ `RBM-<nonce>` 交回协议。
- **`src/v2/command.jx`**:
  - `export fn executeInput(v2root: string, cwd: string, title: string, rawLine: string)` -> 返回 `{ quit: bool, lines: string[] }`。所有命令（`/go`, `/ok`, `/no`, `/allow`, `/deny`, `/override`, `/retry`, `/cancel`, `/hold`, `/resume`, `/res`, `/status`, `/setup`, `/use`, `/swap`, `/must`, `/constraints`, `/verify`, `/migrate`, `/help`, `#S3 <回答>`, 普通文本 -> 追加 user `Message`）统一走此入口！
- **`src/v2/render.jx`**:
  - `export fn renderStatus(db, colored: bool): string`
  - `export fn renderEventNotice(db, ev, colored: bool): string`
  - `export fn renderResult(db, stepId: string): string`（完整输出，绝不截断！）
- **`src/v2/ui.jx`**:
  - `export fn runLoop(v2root: string, cwd: string, title: string): i32` -> **只追加输出、不清屏、不毁滚屏**；后台事件到达时实时追加打印；支持 TTY 与管道模式。
- **`src/v2/migrate.jx`**:
  - `export fn migrateV1(home: string, v2root: string, cwd: string, title: string): string` -> 读取旧 `.robomet/*.json` 重放，把配置、角色绑定、已确认约束和未完成任务导入 v2（旧文件只读不动）。


---

## 4. v2.1 增量契约：主动确认卡片、执行结果反馈与遗漏补全（冻结版）

### Codex 侧新增导出（`policy.jx`, `model.jx`, `adapters.jx`, `evidence.jx`, `engine.jx`, `prompts.jx`）
1. `policy.stepStamp(db, stepId: string): string`
   - 包含 `step.version`、各前置步骤当前 `rev`、及（若 `step.role == "release"`）当前 `db.config.release`，用于防旧卡片误确认。
2. `policy.reworkTarget(db, step): string`（导出已有函数）
3. `policy.openAsks(db): string[]`
   - 过滤正等待上游自动返工的旧 `review_fail`；将已满足前置且待授权的 `queued` `release` 步骤纳入待确认队列。
4. `model.jx`
   - `attempt.end` 支持可选字段 `changes: { total: i32, files: string[] }`，保存到 `attempt.changes`（旧事件缺省时为 `null`）。
   - `step.accept` / `step.redo` / `ask.resolve` 支持可选字段 `expect: string`，非空时校验 `expect == stepStamp(db, stepId)`，不一致则拒绝。
   - 排队中 `release` 的 `allow` 要求 Goal 为 `active` 且 `needsReady(db, step.id)` 为真。
5. `adapters.grantEffect(provider: string, role: string, kind: string, scope: string): string`
   - 诚实描述实际放开范围（如 `claude` shell 精确命令 vs `codex`/`pi` 整工作区 vs 无效范围提示）。
6. `evidence.changedFiles(cwd: string, treeBefore: string, treeAfter: string, limit: i32)` -> `{ total: i32, files: string[] }`
   - 使用 `git -c core.quotepath=false diff-tree --no-commit-id --name-only -r`，`total = -1` 表示非 git 或无法统计（不抛异常阻断收尾）。
7. `engine.jx` & `prompts.jx`
   - `attempt.end` 写入 `changes`（包括超时/失败/待验收）。
   - 安全加固：`start_goal` 必须校验 `quoted(db, attempt.msgIds, field(data, "quote"))`（`prompts.jx` 同步补充 `quote`）；`retry` 禁止对 `release` 步骤生效。
   - 遗漏补全：
     - `!fallback`：非 `release` 步骤首次执行失败/空输出且 `db.config.fallback != ""` 时，自动用备用端执行一次重试。
     - `!rotate`：当 `db.config.rotate > 0` 且无在途 attempt/自动返工且累计完成步数达到 `rotate` 整数倍且 `!= db.lastRotateDone` 时，自动互换在线异构的 `dev ↔ review` 绑定。

### Opus 侧新增导出（`notice.jx`, `render.jx`, `command.jx`, `ui.jx`, `main.jx`）
1. `src/v2/notice.jx`（纯只读推导，不写事件）：
   - `export fn cards(db): string[]`：JSON 数组 `{ key, kind, id, stamp, title, body, choices: [{ label, line }], hint }`。模型正文剥离 ESC 控制字符防伪造；权限批准、发布授权、例外放行**绝不**提供数字快捷键。
   - `export fn stepReport(db, ev): string`：单步结果反馈（诚实核验措辞 + 变更文件列表 + `plan/design/architect/security/knowledge` 最多 24 行正文）。
   - `export fn goalDoneKey(db, goalId: string): string`（未完成返回 `""`，返工再完成时 key 变化）。
   - `export fn goalReport(db, goalId: string): string`：Goal 完成汇总（例外放行/未核验提醒置顶、每步一行、涉及文件合集、最终成果摘要、规则化下一步建议）。
2. `src/v2/command.jx`：
   - `export fn executeSeen(v2root: string, cwd: string, title: string, rawLine: string, seen)`（`seen` 为 `{ S1: stamp }`，`executeInput` 保持原签名调用 `executeSeen(..., JSON.parse("{}"))`）。
   - 补全 `/patterns`（展示 `db.patterns` 反复错误）与 `/pending`（展示当前所有待确认卡片）。
3. `src/v2/render.jx` & `src/v2/ui.jx` & `src/main.jx`：
   - 渲染确认卡片（`┌ ... │ ... └ ...`）、单步汇报与 Goal 完成汇报；`flushNewEvents` 读取失败时不跳号；数字键（`1`/`2`）仅在 TTY + 单张卡片 + 经过至少 1 次空闲轮询 + 无更新的总管回复时生效。
