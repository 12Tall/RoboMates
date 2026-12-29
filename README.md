# RoboMates

**群英荟萃 · 萝卜开会** 是用 JX 实现的本地多智能体工作区。你可以边执行任务边补充需求，每个工作区分别保存主线、待办、团队和技能。

<img src="assets/carrot.png" width="124" alt="宫廷胡萝卜，戴官帽、抱着卷轴的橙色胡萝卜">

**宫廷胡萝卜**负责收件、提问和分派建议。主线任务执行时，可以在另一个终端继续输入。每个角色领取自己的任务，收件和模型分析都不会切换主线。

[示例工作区](workspace.html) · [角色与工作区](docs/workspaces.md) · [任务与验收](docs/plan.md) · [可行性](docs/feasibility.md) · [团队复审](docs/team-review.md) · [验证记录](docs/verification.md)

用浏览器打开根目录的 [workspace.html](workspace.html) 即可离线查看图鉴和任务。页面内含样式和头像，约 6.9 MiB。若文件预览只显示源码或空白，请完整下载后打开，也可解压 [RoboMates-court.zip](RoboMates-court.zip) 查看。四种模型执行端已通过离线替身测试，真实服务联调仍待完成。

## 先在本地试一次

项目源码、生成器和测试均使用 [12Tall/JX](https://github.com/12Tall/JX)。已验证 Linux x86-64 和 JX 0.16.0。在项目根目录使用 Bash 运行。若 JX 未加入 PATH，请先把环境变量 `JX` 设为可执行文件的绝对路径。

```bash
JX="${JX:-$(command -v jx)}"
"$JX" --version
umask 077
"$JX" run src/main.jx -- init
"$JX" run src/main.jx -- add '开发离线搜索功能' search
"$JX" run src/main.jx -- focus 1
"$JX" run src/main.jx -- add '紧急，增加搜索测试' search
"$JX" run src/main.jx -- list
```

空目录首次运行会得到主线 #1 和待答 #3。#2 记录了指定主线的操作。所有写入共用一个编号序列，实际使用时按返回值选任务。要隔离另一个团队，在命令前加 `--home DIR`。

```bash
"$JX" run src/main.jx -- answer 3 '保留独立测试任务，在开发完成后进行'
"$JX" run src/main.jx -- priority 3 P1
"$JX" run src/main.jx -- show 3
"$JX" run src/main.jx -- approve 1 dev
"$JX" run src/main.jx -- run 1
```

内置十位常设成员，另可按需邀请宫廷人参。工作角色默认只生成离线任务单。这里的 `run 1` 演示领取与交回，尚未编写搜索功能。自然语言回答会原样保存，排期、依赖与验收由用户决定。

## 两个团队并行工作

```bash
"$JX" run src/main.jx -- workspace create garden 御花园
"$JX" run src/main.jx -- workspace create study 御书房
"$JX" run src/main.jx -- --workspace garden add '检查启动性能'
"$JX" run src/main.jx -- --workspace garden focus 1
"$JX" run src/main.jx -- --workspace garden expert perf 性能诊断
"$JX" run src/main.jx -- --workspace garden approve 1 perf
"$JX" run src/main.jx -- --workspace garden board garden.html
"$JX" run src/main.jx -- --workspace study list
```

生成时从项目根目录运行命令，生成后可单独移动 `garden.html`。点击总管横幅或成员卡片展开分工、植物原型和执行端，再次点击收起。切换到任务看板可查看待办，待答复的问题默认展开。每个快照只包含所选工作区，更新时请指定新的文件名。示例 `workspace.html` 使用演示数据。

## 持续收件和澄清

| 操作 | 行为 |
| --- | --- |
| `add TEXT [TOPIC]` | 先记原话并给出本地建议。传 `-` 可从标准输入读取多行内容 |
| `list`、`show ID` | 查看主线、按 P0 至 P3 排序的任务、问题和版本。P0 最急 |
| `ask ID 问题`、`answer ID 回答` | 一次澄清一项。启用 watch 后会重新分析，仍有疑问可继续追问 |
| `merge 来源ID 目标ID` | 合并未批准的建议，保留原话。禁止移走当前主线或更改执行中任务 |
| `priority ID P1` | 手动指定并锁定优先级。模型建议无法覆盖 |
| `after ID 前置编号` | 为未批准的任务登记依赖。可多次追加，拒绝循环，所有前置任务验收后才能执行 |
| `expert 编号 专长 [执行端] [模型]` | 邀请宫廷人参，首次批准即限定任务，不接受第二个任务 |
| `bind 角色 执行端 [模型]` | 在当前工作区设置角色模型。已批准或执行中不可更换 |
| `approve ID [角色]`、`run ID` | 明确分派，再领取执行。相同主题或角色不能同时执行两项 |
| `done ID 验收证据` | 核对任务成果后标记完成。进程成功只到 reported，没有返回内容时为 unverified，不能验收 |
| `cancel ID 原因` | 取消录错或不再需要的任务。有下游依赖时先用 `unafter ID 前置编号` 解除。可用 reopen 恢复 |
| `waive ID 原因` | 问题暂无答案但允许继续时，记录例外。回答“没想好”“待定”等会保留原问题 |
| `config [设置 值]`、`doctor` | 查看或修改工作区设置，检查执行端、目录、环境变量和待处理任务 |
| `rework 审核ID [前置ID]` | 审核不通过时退回前置任务，附上审核意见和上一版成果。双方重新批准并执行后再审。有多个前置时须指定编号 |
| `override 审核ID 原因` | 核对后例外放行未通过的审核，原因会随任务单告知下游 |
| `reopen ID 版本 原因` | 确认外部进程已退出、核对副作用后重新打开。旧进程结果会被拒绝 |
| `rethink ID` | 失败或中断后，为未批准任务重新申请分析。不会重跑工作任务 |

离线规则识别相同原话、相同非空主题、部分变更提示和关键词。复杂语义冲突依赖强模型与用户复核。输入中的“取消”“发布”等字样不会执行管理操作。

### 连接无头 CLI

可选 pi、agy、claude、codex。先用 `preview` 检查将交给模型的参数。以下以 Claude Code 的 opus 为例。其他 CLI 可在名称后指定已配置的模型，省略时用其默认模型。

```bash
"$JX" run src/main.jx -- preview 3 claude opus
"$JX" run src/main.jx -- watch claude opus </dev/null > "$(mktemp .robomet/replies.XXXXXXXX)"
```

启动 watch 会向所选服务提交待分析任务、问答、主线编号、其他在途任务原话和可用角色。只在允许传输这些数据的项目中使用。每次模型调用可能产生费用。请先确认 CLI 已登录，避免输入密钥和机密内容。

watch 是独立的 JX 收集进程。它每秒检查新事件，每个需要分析的版本调用一次无头 CLI。建议和问题显示在标准错误。另开终端执行 add、answer 或 list。Ctrl+C 结束收集。只处理当前队列时把 watch 换成 collect。

JX 子进程继承标准流。请为每个收集器使用独占的普通输出文件，程序从中读取新追加的 JSON。达到 16 MiB 前请换新文件重启。分析失败不自动重试。核对原因后用 rethink。已有待答问题须先答复。

单次调用可用 `advise ID PROVIDER [MODEL]`。用 `prompt ID` 取得相同需求说明。通过 `suggest ID [FILE]` 接收严格 JSON，省略文件时读取标准输入。以下只示范格式。请从当前 prompt 原样复制 id 和 version，保留工作区前缀和主线事件号。

```json
{"id":"3","version":"3","summary":"增加搜索测试","agent":"test","priority":"P1","question":"需要兼容旧版吗？","target":""}
```

`agent 名称 执行端 职责 [模型]` 登记新角色，例如 `agent planner2 claude 规划复核 opus`。随后用 `approve ID planner2` 和 `run ID` 执行。回复全文保存在数据目录的 `runs/ID-版本.txt`，事件记录摘录、执行端、模型、退出码和耗时。下游任务执行时会带上全部直接和间接前置任务的验收结论与成果，预算不足时保留首尾并标明省略。

四种适配器使用参数数组，经一段固定的 sh 脚本启动，任务内容不会被 shell 展开。运行时依赖 Linux 的 sh、timeout、tr、sed、test 和 sleep，默认只传 HOME、PATH 和语言环境。模型任务默认限 300 秒。Ctrl+C 会同时停止模型进程，任务保留 running，核对后用 reopen。CLI 启动参数以受限分析为目标，工具自身的权限和插件配置仍需核查。本版不自动提交或部署。

### 工作区设置

每个工作区分别设置，修改记录保存为事件。例如 `config timeout 600`。

| 设置 | 默认值 | 说明 |
| --- | --- | --- |
| `timeout` | 300 | 单次模型调用的秒数，1 至 3600 |
| `context` | 49152 | 提示词字节上限，4096 至 57344。中文按每字 3 字节估算。其他任务只发送摘录，超长的本题会在执行前被拒绝，原文不受影响 |
| `parallel` | 0 | 同时执行的任务数，0 表示不限 |
| `env` | 空 | 允许传给执行端的环境变量名，如 `HTTPS_PROXY,HTTP_PROXY`。只存名称，用 `none` 清空 |
| `view` | tasks | 看板默认视图，可用 team 或 tasks |

看板可追加选项 `board FILE.html [team|tasks] [light] [share]`。light 不含头像，约 20 KB。share 只含各状态的数量和导出时间，不含原话、名称、模型和路径。

### 审核拦截

review 和 test 角色由模型执行时，回复末尾须写 `VERDICT: PASS` 或 `VERDICT: FAIL`。不通过或无法识别结论时，不能用 done 验收，依赖该审核或被审成果的下游也不能执行。离线任务单没有结论，不参与拦截。没有安排审核任务时不会拦截，发布前请自行用 after 加上审核。

```bash
"$JX" run src/main.jx -- rework 6
"$JX" run src/main.jx -- approve 5 dev
"$JX" run src/main.jx -- run 5
```

## 把重复工作变成代码

内置 trim、compact、unique、todo、bullet、title、quote，均为文本到文本的纯函数。下面两个会话分别整理两批原话。第一次只记录步骤，第二次自动生成 JX 函数和技能，并用样例验证结果。

```bash
"$JX" run src/main.jx -- step first unique $'搜索\n搜索\n导出'
"$JX" run src/main.jx -- step first todo
"$JX" run src/main.jx -- step second unique $'校对\n校对\n测试'
"$JX" run src/main.jx -- step second todo
"$JX" run src/main.jx -- tools
"$JX" run src/main.jx -- call auto-unique-todo $'甲\n甲\n乙'
```

每条新流程使用新会话名。步骤结果保存在团队目录的 steps 下。生成物位于 skills 下，包含 main.jx、SKILL.md 和 chain。函数源码不包含收件原话。重复的整条流程和相邻两步都会参与识别，展开后最多 10 步。

```bash
"$JX" run src/main.jx -- fuse report unique,todo,quote
"$JX" run src/main.jx -- agent clerk skill 整理 report
"$JX" run src/main.jx -- export report .robomet/report.jx
```

使用 `approve ID clerk` 后执行任务，会直接处理原话和合并附件。可用 `call unique,todo TEXT` 执行临时流程。本版生成器只允许组合内建纯函数，不接受任意模型源码、外部程序或有副作用的工具。

### 作为 MCP 工具使用

在客户端设置命令为 JX 可执行文件的绝对路径，参数为下列数组。请替换导出路径。每个导出文件是独立工具快照，不会自动修改客户端配置。

```json
["run","/path/to/RoboMates/.robomet/report.jx","--coroutines","serve"]
```

服务按 [MCP stdio](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports) 收发换行分隔的 JSON。支持 initialize、ping、tools/list 和 tools/call。参数为 `{"text":"要整理的文字"}`。请用管道连接，协程无法从普通文件直接等待输入。

## 开发与验证

在同一个终端里使用前面设置的 JX 路径。JX 须为绝对路径。测试在临时目录运行，不调用在线模型。

```bash
"$JX" run tests/all.jx -- "$JX"
```

要修改图鉴，请同步检查 `src/roles.jx`、`src/board.jx` 和 `assets/`。根目录的 `workspace.html` 只使用演示数据。不要把私人工作区快照、模型回复或计划库放入仓库。

## 数据和恢复

- 改名为 RoboMates 后继续使用 `.robomet/`，已有团队无需迁移。开发计划库在 `.pm/`。两者均已加入项目忽略文件。请只在可信的本机目录下运行。
- 每条事件独占一个新文件。并发写入发生冲突就重新读取状态，不在等待模型时加锁。重启保留 running，核对后用 reopen。不要手动删除或编辑编号文件。
- 当前从头重放事件，适合本地小团队。尚无压缩、跨机器协调或断电持久性保证。命令参数总长受 JX 约 64 KiB 上限约束，过长的模型上下文会失败。
- 本地记录和输出文件包含原文。命令参数也可能被本机进程查看。请限制目录权限。已有数据需要保留时，停止写入后备份整个团队目录。
