# RoboMates · 宫廷班底与工作区

[示例工作区](../workspace.html)用“御花园”演示角色图鉴和任务看板。初始页由总管领衔。点击任一形象可查看道具、性格、分工和执行端。浏览静态页面不会调用模型或改变任务状态。

## 形象设计

同一套金边官服，用根形、配色和手中物件区分工作。胡萝卜沿用初版形象。宫廷人参是受邀客卿。两者都是团队中的独立形象，未归为萝卜品种。

| 成员与角色键 | 取材 | 识别线索与职责 |
| --- | --- | --- |
| 宫廷胡萝卜 · intake | 橙色胡萝卜 | 玉扣、朱印卷轴。汇总原话，协调分派，持续追问 |
| 宫廷绿萝卜 · plan | [天津沙窝萝卜](https://qingdaonews.com/content/2013-02/20/content_9613853.htm) | 亮绿梨形、成排竹简。拆解目标、依赖与验收条件 |
| 宫廷心里美 · design | [心里美萝卜](https://www.rareseeds.com/products/radish-chinese-red-meat) | 绿边红心、花冠、调色盘。统筹工业设计、交互与视觉 |
| 宫廷红萝卜 · dev | [大红袍萝卜](https://www.ahs.ac.cn/EN/Y2026/V53/I5/1301) | 圆红根、飞扬红巾、闪电电脑。做事性急，交付可检查的代码 |
| 宫廷青萝卜 · review、test | [潍县青萝卜](https://qingdaonews.com/content/2013-02/20/content_9613853.htm) | 青白长根、深蓝袍、放大镜。审核校对与测试各有任务，共用忙碌状态 |
| 宫廷白萝卜 · release | [Minowase 白萝卜](https://www.rareseeds.com/collections/radish-seeds/products/radish-japanese-minowase-daikon) | 长白根、封签包裹与拂尘。核对候选版本，提出发布及清理清单 |
| 宫廷紫萝卜 · architect | [Purple Plum](https://www.rareseeds.com/radish-purple-plum) | 圆紫根、楼阁与分规。划定系统边界与接口 |
| 宫廷黄萝卜 · automation | [Golden Helios](https://www.holmesseed.com/golden-helios/) | 金黄圆根、护目镜与齿轮。找出重复工作，用代码复用 |
| 宫廷黑萝卜 · security | [Round Black Spanish](https://www.rareseeds.com/radish-round-black-spanish) | 炭黑圆根、玄盔与锁盾。检查权限和信息边界 |
| 宫廷樱桃萝卜 · knowledge | [Cherry Belle](https://www.oscseeds.com/wp-content/uploads/2024/12/2025_OSC_Retail-Catalogue.pdf#page=21) | 樱桃红小圆根、眼镜与线装书。记录决定和可复用经验 |
| 宫廷人参 · expert | 人参 | 分叉参须、红果与出诊箱。按专长受邀，一次委派绑定一个任务 |

植物资料提供根形与颜色参考。官服、职业、道具和台词属于角色创作。设计中让绿萝卜和青萝卜分别用竹简和放大镜，避免只靠颜色辨认。

## 工作区边界

| 位置 | 内容 |
| --- | --- |
| 默认目录 HOME | 默认是 .robomet，可用 --home DIR 改变。原来的事件仍在此处读取 |
| └─ workspaces/ID | 一个命名工作区，编号只含 1 至 48 个小写英文字母、数字、下划线或短横线 |
| 　 ├─ workspace.json | 编号和显示名称 |
| 　 ├─ 数字.json | 独立的任务、主线、角色、绑定、专家、依赖与问答事件 |
| 　 ├─ work/ | 该工作区的无头 CLI 启动目录 |
| 　 ├─ skills/ | 该区的自动封装、已登记技能和调用记录 |
| 　 └─ steps/ | 该区的分步调用结果 |

选区只影响本次命令。两个终端可以同时使用不同编号，均从任务 #1 开始。数据目录和子进程工作目录分开，操作系统账户、登录凭据及文件访问权限仍由外部运行环境控制。只在可信本地目录运行。

## 使用约定

- 列出工作区用 `workspace list`，查看当前工作区用 `--workspace garden workspace show`。指定不存在的工作区会报错，省略选区时使用默认目录。
- `--workspace garden expert perf 性能诊断` 邀请专家。使用 `approve 1 perf` 绑定任务 #1。绑定记录保留用于追溯，其他任务需另邀专家。每次执行独立启动，完成即退出。
- `after 4 1` 让 #4 等待 #1 通过 done 验收。可继续用 `after 4 2` 添加另一项依赖。已有依赖关系的任务不能作为合并来源。
- 调整执行端用 `bind plan claude opus`。默认离线。模型档位是建议，角色性格只影响工作描述。外部执行端的访问权限由其实际配置决定。
- 对外部建议使用 prompt 返回的完整 version 字符串。命名工作区会带编号，指定主线后还会带主线事件号。切换主线后旧建议会被拒绝。
- `board garden.html` 生成只读快照。请在项目根运行，使用新文件名。样式和头像在导出时写入页面，生成后只需复制 HTML 文件。快照含所选区的原话，分享前检查内容。
- 角色可以形成分工建议。当前仍需逐项批准、运行和验收。发布清理、任意模型源码执行、自动跨区共享均未启用。
