# RoboMates v2 核心架构与接口契约

本文说明 `src/v2/` 的数据、命令和执行规则。打包后的 `rbm` 默认进入 v2，源码入口为 `jx run src/main.jx -- v2`。新版回归使用离线替身和真实终端，真实模型端到端联调尚未完成。

## JX 0.16.0 编码约束（必守）
- 函数参数与返回可省略类型或标注 `string` / `i32` / `bool` / `string[]`；**禁止匿名函数表达式** `fn() {}`。
- 空数组必须显式标注类型：`const xs: string[] = []`；动态字典用 `JSON.parse("{}")` 并用 `JSON.has(obj, key)` 判断键存在。
- 二元组返回（如 `const text, err = readText(...)`）在访问 `text` 前必须先在独立 `if err != null { ... }` 中校验 `err`。数组不用 `.join()`，字符串不用 Unicode 转义字面量。
- `std.fs` 常用：`makeDir`, `readDir`, `readText`, `writeTextNew`；`std.os`：`runProcess`, `processId`, `getEnv`, `currentDir`；`std.time`：`unixMillis`, `monotonicNanos`；`std.string`：`split`, `replaceAll`；`std.unicode`：`utf8Length`；`std.ascii`：`fromCode`；`std.io`：`writeStdout`, `writeStderr`。

---

## 1. 数据模型（`db` 快照结构）

v2 数据目录位于 `<home>/v2/`（由 `src/workspace.jx` 解析 `<root>` 后加 `/v2`）：
- `<v2root>/events/<seq>.json`：递增事件日志（`seq` 从 1 开始，原子 `writeTextNew` 抢号）。
- `<v2root>/attempts/A<seq>-<nonce>/`：每次外部执行目录（`spec.json`, `prompt.txt`, `out.txt`, `err.txt`, `exit`, `lock`）。
- `<v2root>/engine.lock`：单引擎进程互斥锁（`flock -n`）。
- `<v2root>/tmp/`：保存临时 Git 索引和执行端能力探测缓存，快照不修改用户暂存区。

`db` 对象结构（由 `model.emptyDb(v2root, cwd, title)` 初始化）：
```json
{
  "root": "<v2root>",
  "cwd": "<workspace cwd>",
  "title": "<workspace title>",
  "seq": 1,
  "held": null,
  "bindSeen": false,
  "config": {
    "timeout": 0,
    "context": 49152,
    "parallel": 2,
    "env": "",
    "verify": "",
    "release": "",
    "rotate": 0,
    "autoStart": "on",
    "fallback": "",
    "perm": "auto"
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
  "turnRetries": {},
  "lastRotateDone": 0
}
```
注：`messages` 和 `constraints` 均存 `JSON.stringify(...)` 后的 `string[]`（JX 类型安全）。

### 默认设置与命令入口

- `timeout` 的单位是秒，取值为 0 至 86400。默认值 0 表示普通步骤、核验和发布命令不限时，总管对话（`turn`）每轮仍限 300 秒。设置正数后，所有新启动的执行都用该值。可输入 `!timeout` 查看，`!timeout 0` 恢复默认。迁移时旧版默认的 300 秒不会覆盖新版默认值。
- `perm` 默认为 `auto`，可用 `!perm strict` 切换。交互界面只在从未写入过 `bind` 事件时自动推荐并绑定执行端，显式选择 `offline` 后不会被冷启动覆盖。
- `rbm go "需求"` 按 `/task` 创建开发、审核步骤，已配置 `verify` 时在中间加入测试。`rbm go G编号` 对应 `/go G编号`。不带参数的 `rbm go` 只推进就绪工作。独立命令 `ok`、`no`、`say` 必须指定步骤，处理后和 `go` 一样推进引擎。若已有引擎在运行，则交给它继续。
- `res`、`swap`、`setup`、`use`、`status`、`ls` 与上述命令共享新版事件。只有旧版记录时，`status` 和 `ls` 兼容显示旧任务。进入新版界面或运行 `go`、`swap`、`use`、`setup`（不含 `--check`）会先迁移。显式的 `rbm v1` 子命令只操作旧数据。

### 实体字段
- **Message**：`{ id: "M<seq>", role: "user"|"assistant"|"system", text, at, attemptId: "", processed: false }`
- **Goal**：`{ id: "G<seq>", title, brief, refs: string[], after: "", state: "proposed"|"active"|"done"|"cancelled", stepIds: string[], createdAt, startedAt }`
- **Step**（仅 5 种状态：`queued` | `running` | `needs_user` | `done` | `cancelled`）：
  `{ id: "S<n>", goalId, role, text, needs: string[], rev: 1, state, held: null, ask: null, grants: string[], evidence: null, lastAttemptId: "", lastResult: "", redoCount: 0, autoFallback: false, stick: null, version: "<seq>" }`
- **Ask**（挂载在 `step.ask`）：
  `{ kind: "question"|"permission"|"accept"|"failure"|"review_fail", text, options?: string[], request: null, attemptId }`
  - `request`（权限请求时）：`{ kind: "shell"|"write"|"network"|"release", scope, why }`
- **Evidence**（挂载在 `step.evidence`）：
  `{ level: "verified"|"reported"|"user"|"override", treeBefore, treeAfter, exit, command, artifact, verdict, inputRevs: {}, note, at }`
- **Attempt**：
  `{ id: "A<seq>", kind: "turn"|"step"|"verify"|"release", stepId: "", msgIds: string[], rev: 0, nonce, provider, model, role, dir, state: "running"|"done"|"failed"|"aborted", exit: -1, outFile, errFile, treeBefore: "", treeAfter: "", changes: null, outcome: "", summary: "", askText: "", note: "", redoReason: "", command: "", startedAt, endedAt: "", stopRequested: false, stopped: false, inputRevs: {} }`
- **Constraint**：
  `{ id: "C<seq>", rule, scope: "all"|<goalId>|<stepId>, status: "confirmed"|"retired", quote, reason }`

---

## 2. 事件列表（`model.check(db, e)` 与 `model.apply(db, e)`）

所有事件带 `{ seq, at, kind, ... }`：
1. `config`：`{ kind: "config", key, value }`
2. `bind`：`{ kind: "bind", role, provider, model, doneCount? }`
3. `message`：`{ kind: "message", role: "user"|"assistant"|"system", text, attemptId?: "", processedMsgIds?: string[] }`
4. `goal.propose`：`{ kind: "goal.propose", title, brief, refs: string[], steps: [{ role, text, needs: i32[] }], after?: string, autoStart: bool, startRelease?: bool }`
   - `steps[i].needs` 为 0-based 步骤索引数组，落地后转为 `S<id>` 引用。
   - 当 `autoStart` 为真且不含发布步骤，或开启自动启动并设置 `startRelease=true`，目标进入 `active`。其他情况进入 `proposed`。启动含发布步骤的目标可以推进前置工作，执行发布命令仍需用户单独授权。
5. `goal.start`：`{ kind: "goal.start", goalId }`（启动提案，或清除已启动目标的 `after` 等待）
6. `goal.cancel`：`{ kind: "goal.cancel", goalId, reason }`（取消 Goal 及所有未完成 Step）
7. `attempt.start`：`{ kind: "attempt.start", kindTag: "turn"|"step"|"verify"|"release", stepId, msgIds: string[], nonce, provider, model, role, dir, outFile, errFile, treeBefore, command? }`
   - 若 `stepId != ""`：要求 `policy.canStart(db, stepId).ok == true`，置 `step.state = "running"`, `step.lastAttemptId = attemptId`, `step.ask = null`。
   - `attempt.stop`：`{ kind: "attempt.stop", attemptId, redoReason?: string }`，先记录停止意图，再通知进程组。运行中用 `/no` 纠偏时同时记录返工原因。
8. `attempt.end`：`{ kind: "attempt.end", attemptId, exit, timedOut: bool, treeAfter, outcome: "done"|"question"|"permission"|"blocked"|"review_fail"|"accept"|"failed", verdict, summary, askText, permRequest, inputRevs, note, msgText, level?, options?, changes?, stopped?, keepMsgs? }`
   - 仅当 `attempt.state == "running"` 时生效（防止重复收尾）。
   - 若 `attempt.kind == "turn"`：默认标记相应用户消息 `processed = true`，若设置 `keepMsgs` 则保留待处理状态并增加 `turnRetries`；若 `msgText != ""`，追加一条 assistant `Message`。
   - 若 `attempt.kind == "step"|"verify"|"release"`：
     - `outcome == "done"` -> `step.state = "done"`, 写入 `evidence`（默认 `verified`，待下游复核时为 `reported`），更新 `step.lastResult`。
     - `outcome == "question"|"permission"|"blocked"|"review_fail"|"accept"|"failed"` -> `step.state = "needs_user"`, 写入 `step.ask`，并按规则记入 `db.patterns`（失败/阻塞时）。
9. `step.accept`：`{ kind: "step.accept", stepId, note, override: bool }`
   - `override == false`：严禁放行 `ask.kind == "review_fail"` 或 `ask.kind == "permission"`！仅用于待验收成果或符合条件的离线、手工发布步骤，不能跳过已配置的自动核验，`evidence.level = "user"`。
   - `override == true`：必须写明原因并检查前置步骤，不能代替权限批准，`evidence.level = "override"`。
10. `step.redo`：`{ kind: "step.redo", stepId, reason, auto: bool }`
    - `step.rev += 1`, `step.state = "queued"`, `step.ask = null`, `step.evidence = null`, `step.redoCount += (auto ? 1 : 0)`。
11. `ask.resolve`：`{ kind: "ask.resolve", stepId, action: "answer"|"allow"|"deny"|"retry", text, grant?: string, scope?: "step"|"goal" }`
    - `answer`：禁止用于 `ask.kind == "permission"`！追加回答到 `step.text` 或 dialog 备注，置 `step.state = "queued"`, `step.ask = null`。
    - `allow`：用于权限请求，或前置就绪的排队发布步骤，追加 `grant` JSON 到 `step.grants`（若 `scope == "goal"` 则加入该 Goal 下同角色步骤），置 `step.state = "queued"`, `step.ask = null`。
    - `deny`：清除 `ask.kind == "permission"` 为 `ask.kind = "failure"`（保留 `needs_user`，不级联破坏下游，由用户决定重试或取消）。
    - `retry`：清 `ask`，置 `step.state = "queued"`。
12. `hold` / `resume`：`{ kind: "hold", target: "all"|<stepId>, note }` / `{ kind: "resume", target: "all"|<stepId> }`（不改变 `step.state` 与 `step.version`）。
13. `constrain` / `retire`：`{ kind: "constrain", rule, scope, quote }` / `{ kind: "retire", cid, reason }`。

---

## 3. 模块导出契约

### A. 事件、状态和交回协议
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
  - `export fn isFresh(db, stepId: string): bool` -> 判断 `done` 步骤是否仍有效（递归检查前置版本和证据，自动测试或审核还按 `treeMatches` 检查代码树，允许核验本身产生的变化）
  - `export fn isHeld(db, stepId: string): bool`
  - `export fn canStart(db, stepId: string)` -> 返回 `{ ok: bool, reason: string }`（含 Goal 必须 `active`、非 `held`、所有 `needs` 均为 `done` 且 `isFresh`、同工作区写角色互斥、并行上限、执行端可用或配置了核验命令、发布授权仍有效等）
  - `export fn nextActions(db)` -> 返回 `string[]`（JSON 数组）：
    - `{ kind: "turn", msgIds: string[] }`（当未全局暂停、有未处理 user `Message` 且当前无运行中 `turn` attempt 且 `effectiveBinding(db, "intake").provider != "offline"`）
    - `{ kind: "redo", stepId, targetId, reason }`（当 `review`/`test` 因 `review_fail` 停在 `needs_user` 且其前置非 `test`/`review` 祖先 `redoCount < 2`）
    - `{ kind: "redo_stale", stepId, reason }`（失效的已完成步骤在前置就绪且符合自动返工规则时重新排队）
    - `{ kind: "verify", stepId }`（当 `step.role == "test"` 且 `step.state == "queued"` 且 `canStart` 且 `db.config.verify != ""`）
    - `{ kind: "step", stepId }`（当 `step.state == "queued"` 且 `canStart(db, stepId).ok`）
  - `export fn openAsks(db)` -> 返回需要用户处理的 `Step` 列表（`stepIds: string[]`）
  - `export fn activeConstraints(db, goalId: string, stepId: string): string[]`
- **`src/v2/protocol.jx`**:
  - `export fn makeNonce(seq: i32, nanos: i64): string` -> 根据事件序号和单调时钟生成 8 位小写字母数字标记
  - `export fn parseTail(raw: string, nonce: string)` -> 检查最后一个非空行的 `"RBM-" + nonce + " "` 标记，也兼容末尾代码围栏内的交回行。解析 JSON 对象后由 `validateTurnSchema` 或 `validateStepSchema` 校验字段；返回 `{ found: bool, valid: bool, data, body: string, error: string }`（`body` 为去掉尾行后的完整正文，绝不截断！）

### B. 执行端、证据与调度
- **`src/v2/adapters.jx`**:
  - `export fn capabilities(provider: string)` -> `{ granularity: "exact"|"coarse"|"none", canWrite: bool, canRead: bool }`
  - `export fn buildArgs(provider: string, model: string, role: string, grants: string[], promptFile: string)` -> `{ argv: string[], stdinFile: string, actualScope: string }`
  - 引擎调用 `buildArgsAuto`，结合权限模式、已有授权和本机 CLI 的能力探测结果构造参数。`spec.json` 记录 `argv`、`actualScope` 和实际超时秒数。
    - 默认 `auto` 对开发、自动化和测试角色启用写入，根据执行端能力可能开放完整访问。部分其他角色也可用 shell。`intake` 和 `release` 不启用该模式。
    - `strict` 下开发与自动化默认可写。执行端支持相应选项时，未额外授权的只读角色使用 pi 的 `--tools read,grep,find,ls`、Claude 的 `Read,Glob,Grep`、Codex 的 `read-only` 或 agy 的计划模式和沙箱。单独的联网授权不会将 Codex 只读角色升级为写角色。
    - 提示可作为独立参数或通过文件输入，具体取决于执行端、长度和内容。能力探测不验证登录状态。
- **`src/v2/evidence.jx`**:
  - `export fn snapshotTree(cwd: string, tmpDir: string): string` -> 若 `cwd` 是 git 仓库，使用 `GIT_INDEX_FILE=<tmpDir>/idx-<pid>-<nanos>` 执行 `git add -A && git write-tree` 返回 tree SHA（不改用户暂存区，完成后删除临时 index）；非 git 目录返回 `""`。
  - `export fn changedFilesCount(cwd: string, treeBefore: string, treeAfter: string): i32` -> 通过 `git diff-tree --no-commit-id --name-only -r` 统计变更文件数。
  - `export fn judgeStep(db, step, attempt, parsedTail, exitCode: i32, outBody: string, treeAfter: string)` -> 返回 `{ outcome, verdict, summary, askText, permRequest, note, options }`：
    - 严格按角色判定：`dev` / `automation` 要求 `status=="done"` 且（非 git 则 `outcome="accept"`，git 仓库须 `treeAfter != treeBefore` 否则 `outcome="accept"` 提醒无代码变更）；`test`（若走模型而非 `verify`）不自动 `done` 而是 `accept`；`review` 要求 `verdict=="pass"` 才 `done`，`verdict=="fail"` 为 `review_fail`；缺失/非法尾行返回 `accept`/`failed`；`question`/`permission`/`blocked` 转 `needs_user`，其中 `blocked` 映射为 `failure` 卡片。
    - 引擎收尾时会比较同一版重试前的基线。若有下游审核，开发或自动化步骤有改动但缺尾行、正确交回但无法证明改动，或模型测试明确通过时，可按 `reported` 继续，仍需下游复核。
- **`src/v2/worker.jx`**:
  - `export fn spawnAttempt(v2root: string, attemptDir: string, cwd: string, argv: string[], stdinFile: string, envNames: string, timeoutSec: i32)` -> 用 `setsid` 和 `flock` 启动后台进程，仅当 `timeoutSec > 0` 时加 `timeout --kill-after=10s`，stdout -> `out.txt`，stderr -> `err.txt`，退出码先写 `exit.tmp` 再 `mv` 到 `exit`。
  - `export fn isAlive(attemptDir: string): bool` -> 用 `flock -E 42 -n` 探测，仅锁冲突退出码 42 表示仍存活。
  - `export fn readExit(attemptDir: string)` -> 返回 `{ finished: bool, code: i32 }`。
  - `export fn stopAttempt(attemptDir: string)` -> 尝试终止进程组（读取 `pgid` 发 `TERM`）。
- **`src/v2/engine.jx`**:
  - `export fn stepOnce(v2root: string, cwd: string, title: string)` -> 单次非阻塞 tick（适合 UI 循环和单元测试）：`recover` + 收尾已退出 `Attempt` + 调用 `policy.nextActions` 启动就绪项（包括 `turn`、`step`、`verify`、`redo`、`redo_stale`），返回产生的摘要通知列表 `string[]`！
  - `export fn pump(v2root: string, cwd: string, title: string, untilIdle: bool)` -> 持有 `<v2root>/engine.lock` 运行循环（`rbm go` 用 `untilIdle=true` 直到无在途/可执行项退出）。
  - 注：`engine.jx` 调用 `prompts.buildTurnPrompt` 与 `prompts.buildStepPrompt` 构造提示词。

### C. 提示词、交互与迁移
- **`src/v2/prompts.jx`**:
  - `export fn buildTurnPrompt(db, msgIds: string[], nonce: string): string` -> 多轮对话历史（保留完整原文，超预算时保留最近轮次）+ 活跃 Goal/Step 摘要 + `RBM-<nonce>` 动作协议（支持 `propose` / `start_goal` / `answer` / `retry`；纯聊天不输出尾行）。
  - `export fn buildStepPrompt(db, stepId: string, nonce: string): string` -> Goal `brief` + `refs` 引用的用户原话 + 已确认 `constraints`（不截断，超预算报错）+ 前置 `needs` 步骤的完整成果（按预算逐级压缩远端祖先）+ `RBM-<nonce>` 交回协议。
- **`src/v2/command.jx`**:
  - `export fn executeInput(v2root: string, cwd: string, title: string, rawLine: string)` -> 返回 `{ quit, lines, detailKind, detailTitle, detailTarget }`。
  - `executeCli(v2root, cwd, title, op, text)` 将独立命令转为界面指令，调用 `executeSeenStrict`，开启严格展示校验并传入空的展示记录。普通步骤可用明确编号和当前版本处理。独立命令不能批准权限或代替查看发布卡。
- **`src/v2/render.jx`**:
  - `export fn renderStatus(db, colored: bool): string`
  - `export fn renderEventNotice(db, ev, colored: bool): string`
  - `export fn renderResult(db, stepId: string): string`（优先读取最多 16 MiB 的输出文件，读取失败或内容为空时显示步骤记录）
- **`src/v2/ui.jx`**:
  - `export fn runLoop(v2root: string, cwd: string, title: string): i32` -> 交互终端由 `tty_host.py` 统一写屏和处理按键，详情页可滚动和重排，退出后恢复会话。另支持纯文本回退与管道输入。
- **`src/v2/migrate.jx`**:
  - `export fn migrateV1(home: string, v2root: string, cwd: string, title: string): string` -> 读取旧 `.robomet/*.json` 重放，导入兼容配置、内置角色绑定和已确认约束。仅当新版还没有目标时，才按依赖顺序将未完成的内置角色任务导入为待确认提案。旧文件保持只读。


---

## 4. 确认卡片与执行反馈

### 版本校验与执行规则
1. `policy.stepStamp(db, stepId: string): string`
   - 包含步骤版本、前置版本、实际绑定和已有授权。发布步骤还包含发布命令与预期代码树。确认时若版本戳变化，旧卡片失效。
2. `policy.reworkTarget(db, step): string`（导出已有函数）
3. `policy.openAsks(db): string[]`
   - 过滤正等待上游自动返工的旧 `review_fail`；将已满足前置且待授权的 `queued` `release` 步骤纳入待确认队列。
4. `model.jx`
   - `attempt.end` 支持可选字段 `changes: { total: i32, files: string[] }`，保存到 `attempt.changes`（旧事件缺省时为 `null`）。
   - `step.accept` / `step.redo` / `ask.resolve` 支持可选字段 `expect: string`，非空时校验 `expect == stepStamp(db, stepId)`，不一致则拒绝。
   - 排队中 `release` 的 `allow` 要求 Goal 为 `active` 且 `needsReady(db, step.id)` 为真。授权绑定步骤版本、前置版本、命令和代码树，发布启动时消耗一次。
5. `adapters.grantEffect(provider: string, role: string, kind: string, scope: string): string`
   - 诚实描述实际放开范围（如 `claude` shell 精确命令 vs `codex`/`pi` 整工作区 vs 无效范围提示）。
6. `evidence.changedFiles(cwd: string, treeBefore: string, treeAfter: string, limit: i32)` -> `{ total: i32, files: string[] }`
   - 使用 `git -c core.quotepath=false diff-tree --no-commit-id --name-only -r`，`total = -1` 表示非 git 或无法统计（不抛异常阻断收尾）。
7. `engine.jx` & `prompts.jx`
   - `attempt.end` 写入 `changes`（包括超时/失败/待验收）。
   - 安全加固：`start_goal` 必须校验 `quoted(db, attempt.msgIds, field(data, "quote"))`（`prompts.jx` 同步补充 `quote`）；总管不能代用户重试 `release` 步骤。
   - `auto` 模式下，引擎可对符合条件的非发布请求授予同一目标内同角色的权限。自动授予写入仅限开发、自动化和测试角色。发布不自动授权。
   - 换端和轮换规则
     - `!fallback`：同一版模型步骤首次失败、存在兼容备用端且未达到目标尝试上限时，自动换端重试一次。手动中止、核验命令和发布不触发换端。
     - `!rotate`：当 `db.config.rotate > 0` 且无在途 attempt/自动返工且累计完成步数达到 `rotate` 整数倍且 `!= db.lastRotateDone` 时，自动互换在线异构的 `dev ↔ review` 绑定。

### 卡片展示与输入处理
1. `src/v2/notice.jx`（纯只读推导，不写事件）：
   - `export fn cards(db): string[]`：JSON 数组 `{ key, kind, id, stamp, title, body, choices: [{ label, line }], hint }`。模型正文剥离 ESC 控制字符防伪造；权限和发布授权卡不提供数字选项。
   - `export fn stepReport(db, ev): string`：单步结果反馈（诚实核验措辞 + 变更文件列表 + `plan/design/architect/security/knowledge` 最多 24 行正文）。
   - `export fn goalDoneKey(db, goalId: string): string`（未完成返回 `""`，返工再完成时 key 变化）。
   - `export fn goalReport(db, goalId: string): string`：Goal 完成汇总（例外放行/未核验提醒置顶、每步一行、涉及文件合集、最终成果摘要、规则化下一步建议）。
2. `src/v2/command.jx`：
   - `export fn executeSeen(v2root: string, cwd: string, title: string, rawLine: string, seen)`（`seen` 为 `{ S1: stamp }`，`executeInput` 保持原签名调用 `executeSeen(..., JSON.parse("{}"))`）。
   - 补全 `/patterns`（展示 `db.patterns` 反复错误）与 `/pending`（展示当前所有待确认卡片）。
3. `src/v2/render.jx` & `src/v2/ui.jx` & `src/main.jx`：
   - 渲染确认卡片（`┌ ... │ ... └ ...`）、单步汇报与 Goal 完成汇报；`flushNewEvents` 读取失败时不跳号；数字键 `1`–`4` 只作用于当前聚焦的可选卡片，多卡按队列处理。常驻终端要求卡片已显示至少 150 毫秒，并根据输入时的视图快照验证 `seen` 和焦点，有更新的总管回复时禁用快捷选择。权限卡、发布卡和 `/cancel` 绝不绑定免回车数字单键。
