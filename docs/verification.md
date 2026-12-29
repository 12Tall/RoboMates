# RoboMates · 首版离线验收记录

2026-12-29 在 Linux x86-64 使用本机 12Tall/JX 0.16.0。独立测试与复核上下文分别提供测试和问题清单，主会话复跑并核对输出。

| 范围 | 实测结果 |
| --- | --- |
| 严格检查 | 主入口、CLI 测试、离线替身和导出后的 MCP 服务都通过 jx check --strict |
| CLI 命令 | tests/cli.jx 共 79 条命令按预期成功或拒绝。验证状态恢复、授权、合并、优先级、技能执行和错误路径 |
| 并发收件 | 8 路并发写入 100 条不同原话。将 list 内容排序后与输入逐条比较，无差异 |
| 并发领取 | 对同一已批准任务并发提交 16 次 run，1 次领取、15 次拒绝 |
| 主线隔离 | 2 秒慢任务运行期间，另一条输入已完成收件、提问、回答和建议更新。主线编号与 running 未变，旧建议被拒绝 |
| 后台收件 | watch 实测读到新收件和新答复，产生两轮不同建议。模型失败替身返回 7，任务进入 failed，按版本 reopen 成功 |
| 模型接口 | 用 JX 替身逐一验证 pi、agy、claude、codex 四种参数及两轮问答。只验证了接口流程 |
| 技能 | 两次独立分步调用生成 auto-unique-todo，回放与原始流程一致。合并两条输入后，技能输出包含两条 |
| MCP | 管道连续发送初始化、通知、工具列表和调用。中文与表情去重正确。未知工具返回 -32602，坏 JSON 返回 -32700，随后 ping 成功 |

## 重现

在项目根目录执行。测试每次创建独立的临时目录，不调用在线模型。

```bash
JX="${JX:-$(command -v jx)}"
"$JX" check src/main.jx --strict
"$JX" check tests/cli.jx --strict
"$JX" check tests/provider.jx --strict
"$JX" run tests/cli.jx -- "$JX"
```

测试四种无头执行端时，将 PATH 仅指向编译出的本地替身。每轮使用单独的收件目录和回复文件。

```bash
D=$(mktemp -d)
"$JX" build tests/provider.jx -o "$D/provider"
for provider in pi agy claude codex; do
    ln -s provider "$D/$provider"
    dir="$D/data-$provider"
    PATH="$D" "$JX" run src/main.jx -- --home "$dir" add '增加导入功能'
    PATH="$D" "$JX" run src/main.jx -- --home "$dir" collect "$provider" </dev/null > "$dir/first.log"
    PATH="$D" "$JX" run src/main.jx -- --home "$dir" answer 1 '只支持新版'
    PATH="$D" "$JX" run src/main.jx -- --home "$dir" collect "$provider" </dev/null > "$dir/second.log"
    PATH="$D" "$JX" run src/main.jx -- --home "$dir" show 1
done
```

## 核验边界

独立核验发现的合并附件遗漏、待答问题被覆盖、日志缺口复用三项已修复并加入回归。事件缺口测试模拟仅剩第二条记录的情况。末尾整段丢失仍需通过备份核对。

真实 Opus 和 agy 均未返回可用评审，见[调用记录](feasibility.md)。pi 与 Codex 未发起在线调用。仍需核对真实账号、模型选择、输出格式、语义冲突识别和模型建议质量。现场未启动任何长期后台进程。

## 工作区与宫廷团队复核

使用上述 JX 编译器，附加执行 `"$JX" check tests/workspace.jx --strict` 和 `"$JX" run tests/workspace.jx -- "$JX"`。本次复跑原 79 条并新增 97 条，共 176 条离线命令按预期通过。

| 核对范围 | 结果 |
| --- | --- |
| 工作区 | 两区任务均从 #1 开始，主线、同名步骤与技能互不干扰，非法编号及跨区建议被拒绝 |
| 角色 | 核对八条新路由、专家单任务绑定、批准及执行中无法更换模型、普通角色复用 |
| 依赖 | 多前置未验收时禁止执行，重复、直接和间接循环均拒绝 |
| 澄清 | 合并保留未答业务问题。切换主线后拒绝旧建议，接受新版本 |
| 附加复核 | 使用 JX 离线替身在命名工作区走完两轮问答。相对和绝对路径可回放，青萝卜同时收到测试和审核时只运行一项 |
| 看板 | 示例由 JX 生成。11 个详情入口逐一对应，11 个头像位置与透明分隔带核对通过。任务原话中的 HTML 标签已转义 |
| 未完成 | 沙箱内 Chromium 和 Firefox 均未能启动，未在浏览器实测弹窗、窄屏和实际排版。真实模型仍未联调 |

## RoboMates 更名复核

主入口严格检查和 176 条离线命令均通过。重新生成示例看板并对照原文件，仅标题和品牌名发生变化。图鉴压缩包完整性检查通过，包内示例与根目录版本一致。

新导出的 MCP 服务初始化返回 RoboMates，工具列表使用新名称，trim 中文调用结果正确。原工作区目录和已有独立导出文件保持不变。

## 单文件看板复核

旧版 HTML 和完整解压包的路径正确。将旧 HTML 单独复制到空目录后，浏览器无法从相对路径找到样式表及三张图片。新版在生成时读入布局和头像样式，单独打开即可使用。图鉴包只需包含示例和工作区手册。

- 严格检查主入口及四个测试文件。复跑 79 条 CLI、97 条工作区命令和新增的看板专项测试，均通过。
- 独立目录和解压目录中的页面均通过 HTML 结构与 CSS 语法检查。内嵌的三张 PNG 解码后分别与原图逐字节相同。11 个角色入口、5 条演示任务及视图控件逐一核对。
- 角色详情改用原生展开控件，待答复的问题默认展开。主线和工作区标题允许换行。页面无需脚本和外部资源。
- Opus 设计请求约 186 秒后以退出码 1 结束，无输出。此次样式由本地实现。Chromium 在沙箱内启动失败，仍需用浏览器检查键盘操作、320、375、768 和 1440 像素宽度下的换行、头像边缘和展开后的布局。

在项目根目录运行专项测试。它还会核实缺少素材时无残缺文件、拒绝覆盖、文本转义和工作区隔离。

```bash
"$JX" check tests/board.jx --strict
"$JX" run tests/board.jx --check-safety -- "$JX"
```

JX 0.16.0 的 `readText` 读取 UTF-8 文本。为避免每次导出调用外部工具，仓库内预存了图片的 Base64 样式表。替换 PNG 后，用以下命令在临时目录核对编码结果。确认原图变更后，用新生成的文件更新 `assets/portraits.css`，再导出示例和图鉴包。

```bash
D=$(mktemp -d)
for sprite in carrot court experts; do
    printf '.portrait.%s{background-image:url(data:image/png;base64,' "$sprite"
    base64 -w0 "assets/$sprite.png"
    printf ')}\n'
done > "$D/portraits.css"
cmp "$D/portraits.css" assets/portraits.css
```

## 执行、设置与诊断复核

2026-12-29 依据 [agy 复审](../agy.md)和本地审查完善后复跑。`"$JX" run tests/all.jx -- "$JX"` 依次执行严格检查和四组测试，全部通过。其中新增的 tests/ops.jx 含 133 条命令。

| 范围 | 结果 |
| --- | --- |
| claude 参数 | 修复前省略模型名会把提示词当成 `--tools` 的值。现以 `--` 隔开，用真实 CLI 在无登录信息的目录中确认已能识别提示词，未调用模型 |
| 中断 | 在伪终端按 Ctrl+C，修复前模型进程继续运行，修复后没有残留。此项为手工验证，未纳入自动测试 |
| 环境变量 | 只有登记的名称会传入。执行期间检查进程列表，命令行中没有变量的值 |
| 长输入 | 两条各 36,000 字的在途任务不影响第三条分析。超限任务在领取前被拒绝，状态仍为 approved |
| 旧数据 | 格式 2 的事件按原规则重放，新限制只作用于格式 3 |
| 看板 | 无头 Chromium 渲染 1280、800 和 375 像素宽度，任务、图鉴和分享页排版正常。键盘操作未检查 |

真实模型的回复质量、登录和计费仍未联调。新版写入的格式 3 事件不能由旧版程序读取。
