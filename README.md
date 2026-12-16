# PCBGuard · PCB 智能审查与实物故障诊断助手

#嘉立创EDA AI生态热身赛

## 电源排查工作台（2026-12-16）

已实现一条可交互的流程：读取原理图网络，自动找 Buck 分压与输出电容，用原理图网络核对 PCB 焊盘，再根据用户填写的芯片端输入、EN、输出和 FB 规划下一步。PCBGuard 包含本地排查工作台和供 Codex 调用的 Skill。工作台直接执行工程读取、测点定位和逐步诊断，整个流程可在浏览器内完成。网页使用 Python 规则引擎。当前支持精确型号 TPS54202DDCR、TPS62067DSGT/DSGR，其他型号会列为未支持。

```powershell
python -X utf8 power_demo.py --serve
```

在浏览器中打开终端打印的本机地址（默认 `http://127.0.0.1:8765/`）。安装 Python 3.9+ 即可，无需第三方运行依赖；程序不会自动打开浏览器。也可在本机双击 [启动本地电源排查服务.cmd](启动本地电源排查服务.cmd)，保持命令窗口打开，再手动打开上述地址；停止服务按 Ctrl+C。只生成报告用 `python -X utf8 power_demo.py`。

两个 `.cmd` 是 Windows 批处理入口，负责调用 Python，主体程序在 `.py` 文件中。`生成案例报告.cmd` 只重放案例、输出报告；`启动本地电源排查服务.cmd` 才启动可输入读数的本机网页服务。它们需要 Python，不是免安装的独立 EXE。在 GitHub 网页点击只能查看源码；请先下载整个仓库并解压，在本机运行，不要只下载 `.cmd` 文件。

| 验证工程 | 自动识别结果 | 数据性质 |
|---|---|---|
| 双路串化板 | 6 路 Buck，按 Value 计算约 5.077、1.000、1.800 V | 电源工程摘录和早期真实口述读数；动态修复过程另外使用明确标注的模拟数据 |
| 独立三轴云台板 | U5 TPS54202，R8/R9=150k/20k，设计约 5.066 V | 第三方真实 EDA 工程；原作者未制板，本项目未进行实物测试，诊断读数为模拟 |

在“导入我的工程”中选择一个 .epro2 文件，或选择含 .eprj3 索引及 sch、pcb 子目录的完整工程文件夹。当前支持单 PCB 工程。也可直接载入示例。选好电源后，填写版本、负载和参考地，已有读数填入后会自动更新建议。修复或工况改变时，添加新的测量阶段。误建的阶段可用右上角 × 移除。离开前可用“保存测量记录”下载 JSON，之后导入同一版工程即可恢复记录。JSON 保存工况、读数和测点标识。

有可唯一定位且网络核对通过的目标时，地图会用橙色高亮该焊盘。位号可隐藏，底层按左右翻面显示。公开仓库的摘录缺少部分几何数据，使用完整工程可查看更多板图细节。串化板 R36 在历史网表中存在名称与 Value 冲突，交付版原生工程中缺少可读取的阻值。该路需核对元件属性；推算值不能直接当作实物验收值。输出窗口 ±5% 是排查阈值，电压达标与功能通过分开记录。

[电源流程及输入格式](.agents/skills/pcbguard/references/power.md) · [实际验证记录](docs/电源验证记录.md) · [目标验收表](ACCEPTANCE.md) · [参赛提交清单](docs/参赛提交清单.md)

[演示视频录制步骤与旁白](docs/演示视频录制脚本.md) · [2000字以内的立项目标完成情况简述](docs/立项目标完成情况简述.txt)

### 三个可复现的电源场景

1. **历史过压**：页面载入“串化板 · 历史6.86 V过压”，会提示停止上电，并用已有 FB=0.83 V 分析分压比例。不会补造当时缺少的芯片端 VIN/EN。
2. **按新读数改变下一步**：载入“串化板 · 动态排查七个阶段（模拟）”，逐个点击阶段，可看到补 VIN7 → 补 VIN8 → 补 EN → EN 低先查控制 → 补 FB → 原因待证 → 本阶段电压和功能复验通过。
3. **换板迁移**：载入“云台板 · 换板迁移与反馈异常（模拟）”，用相同分析代码，自动改用 U5、R8、R9、C33 等测点；FB=0.59 V 与输出 3.2 V 不满足标称分压时优先查反馈路径，修复后的静态电压达标仍要求独立验证功能。

命令行也可重放页面导出的记录：

```powershell
python -X utf8 power_demo.py --session "local/测量记录.json"
python -X utf8 power_demo.py --schematic "原理图.enet" --pcb "单板工程.epro2" --board-id my-board --serve
python -X utf8 -m unittest discover -s tests -v
```

新板网表格式与当前示例一致。新板记录重放时保留相同 `--schematic`、`--pcb` 和 `--board-id` 参数。新板须使用已支持型号和简单 Buck 拓扑；串并联分压、远端采样、未知芯片与 LDO 等不会自动判定。更多历史案例与原始日志见下文。

### 开源与来源

本项目软件采用 [MIT](LICENSE)。云台板的工程数据摘录来自 [gridinwork/STM32-3-Axis-Gimbal-Controller-DRV8311-SimpleFOC](https://github.com/gridinwork/STM32-3-Axis-Gimbal-Controller-DRV8311-SimpleFOC)，固定版本为 `652d2176d266cb36df2811fddf26d52babd740b5`，适用 CERN-OHL-P-2.0；[来源、改动与原文件校验值](examples/power/gimbal/provenance.json)、[许可证全文](examples/power/gimbal/LICENSE-CERN-OHL-P-2.0.txt) 一并保留。仅将该工程用作工具迁移验证，不声称完成了原板设计或实物测试。

面向 AI Agent 赛道的项目原型。设计阶段，用户用中文提出要求，Codex 将要求写成规则，调用脚本检查嘉立创工程。打样后，用户提供实测数据，助手核对工作状态和手册范围，给出下一步测量建议。已验证的经验可以用于下一版工程复查。

## 第一次使用

Windows 下安装 Python 3.9 或更高版本后，在本机双击 [生成案例报告.cmd](生成案例报告.cmd)，按终端打印的路径查看生成的报告。这个入口不启动交互服务。也可以在项目根目录执行下面的命令。示例只使用 Python 标准库。

```powershell
python -X utf8 demo.py
```

先打开终端提示的串化板 HTML 报告。点击 U7、C21 等位号可定位器件，点击针脚可追踪同网连接。`reports/首次体验.md` 汇总主案例和其他电路的核验结果。

## 主案例 · 双路串化板为什么只能识别一路

一块双路 GMSL2 板同时经历过电源异常、原理图与 PCB 更新不同步、贴片错料和链路故障。复盘按发生时间保留证据。供电改版与双路恢复分别验证。

| 目标 | 输入证据 | 验收条件 |
|---|---|---|
| 找到早期供电漏接 | 12 月 10 日原理图与 PCB 网表、12 月 12 日交付 PCB | 旧 PCB 的 U7.5、7、8 与 C34.2 未归入 C27.2 所在网络，交付版四个焊盘均已归入 B 路 5 V |
| 解释实测偏差 | 反馈基准、三组分压电阻及历史电压 | 先核对上下臂连接，再算得约 5.08、1.00、1.80 V，与早期 6.86、0.9、1.5 V 对照 |
| 定位错料 | 原理图电容值与返修记录 | 区分 10 nF 误装在 10 µF 位置及反向错料，给出容量比例和对应网络 |
| 判断故障跟随哪端 | 互换前后接线、使能、应答及 J2 单路采样 | 未选通时暂缓判断。单选 J2 的 8 次采样均未锁定，换线对照指向 RF1 侧 |
| 检验双路恢复 | 换件后五轮日志和 IMX678 检测日志 | 5 轮双路均选通、锁定、ID 正确，两个传感器地址检测成功。单轮丢 ID 应降至 4/5 |

直接运行 `python -X utf8 demo.py --excerpt` 使用仓库内 53 个器件的摘录。缺省运行时，若存在 `local/串化板来源.json` 则尝试使用本机完整原理图网表、旧 PCB 网表及交付版 .epro2。输出文件分别为 `reports/串化板案例摘录.html` 和 `reports/串化板实测诊断.html`。完整报告内嵌本地板图数据。板图采用本案例交付版顶视坐标，元件外形为示意。早期实物的返修状态由用户提供。

### 在 Codex 中体验

> 用 $pcbguard 重放串化板案例。先检查 B 路供电漏接是否在交付工程中修正，再解释换线前后为什么从 0x40 变成 0x41，最后用真实日志核验换 C21 后的双路通信。给出还缺证据的判断和可点击的板图。

> 用 $pcbguard 将 examples/serializer 复制到一个本地临时目录，只在副本里把 retest.log 第三轮的 0x41 ID 改为 0x00。用 diagnose.analyze 分析副本，说明能否通过五轮验收，保留原始记录。

### 复查一个工程问题

要检查其他板子，直接把两个输入换成相应的原理图网表和 PCB 工程。无需预先列出容易出错的位号。

```powershell
python -X utf8 .agents/skills/pcbguard/scripts/check.py --splits examples/serializer/schematic.enet examples/serializer/before.enet
python -X utf8 .agents/skills/pcbguard/scripts/check.py --splits examples/serializer/schematic.enet examples/serializer/after.epcb2
```

`compared` 为成功匹配的针脚数，`missing` 列出缺失针脚，`splits` 列出同一原理图网络在 PCB 中被分成多组的情况。摘录版逐次核对 156 个针脚，旧版有 4 组差异，交付版为 0。D1、D3 换过型号，须结合引脚定义确认影响。此项检查范围限于网络拆分，整网改名、不同网络意外合并及物理断线需分别检查。

以下两条命令固定 U7 规则，只更换工程证据。预期分别为 3 个不符和 3 个通过。

```powershell
python -X utf8 .agents/skills/pcbguard/scripts/check.py examples/serializer/u7.json examples/serializer/before.enet
python -X utf8 .agents/skills/pcbguard/scripts/check.py examples/serializer/u7.json examples/serializer/after.epcb2
```

[设计参数和网络分组](examples/serializer/design.json) · [实测及现场记录](examples/serializer/history.json) · [单口采样](examples/serializer/isolated.log) · [五轮复测](examples/serializer/retest.log) · [启动日志](examples/serializer/boot.log)

板图与位号联动参考 Interactive HTML BOM，自动执行多项检查的组织方式参考 KiBot。报告和检查器在本项目中独立实现。[Interactive HTML BOM](https://github.com/openscopeproject/InteractiveHtmlBom) · [KiBot Preflight](https://kibot.readthedocs.io/en/latest/configuration/preflight.html)

## 附加案例 · 一次实测怎样变成文件

霍尔板 R1 拆下测得 **9.11 kΩ**，原工程暂用 **10 kΩ**。复刻方案选定 **9.1 kΩ、±1%** 的 0402WGF9101TCE。测量值和所选标称值相差约 0.11%。这里复查的是设计者选定的具体器件，阻值相近的替代料仍需单独核对。

| 你提供的内容 | 保存到哪里 | 它怎样工作 |
|---|---|---|
| 测了什么、怎样测、改过哪里 | [实测记录表](.agents/skills/pcbguard/references/record.md) | 记录实物状态、来源和复测结果 |
| 希望 AI 每次都按什么顺序做 | [SKILL.md](.agents/skills/pcbguard/SKILL.md) | 用中文告诉 Codex 何时查工程、何时补测、怎样解释结果 |
| 这版板的 R1 应选用哪个器件 | [r1.json](examples/hall/r1.json) | 保存位号、目标器件名和选型依据 |
| 改版前后的工程 | [旧版项目摘录](examples/hall/old/hall.eprj3) 和 [交付版摘录](examples/hall/final.epcb2) | 保留需要复查的实际器件字段 |
| 读取工程和比较结果的办法 | [board.py](.agents/skills/pcbguard/scripts/board.py) 和 [check.py](.agents/skills/pcbguard/scripts/check.py) | 从工程中找 R1，再把器件名和要求比较 |

原板的拆下实测记录支持这次选型。交付版通过代表工程中使用了指定器件。装板后的电气性能还需要实测。

## 在 Codex 中用中文操作

用 Codex 打开整个项目，在新对话中使用 `$pcbguard`。若列表中尚未出现该名称，直接让 Codex 读取 `.agents/skills/pcbguard/SKILL.md` 并按文件执行。下面两段可直接复制。

> 用 $pcbguard 检查 examples/hall/final.epcb2。我要求 OUT 最多一个过孔。把规则保存到 local/out-1.json，运行检查，再把上限改成两个，另存 local/out-2.json 复查。说明两次结论变化的原因。

> 用 $pcbguard 读取 examples/bench/history.json 和 examples/bench/dvdd.json。按住拨杆时两个控制脚都有 3.3 V，能确认驱动芯片醒了吗？请运行检查，告诉我下一步测哪个点、为什么测、读数正常或异常分别往哪里查。

第一段测试自定义要求。第二段测试工况和证据判断。可把自己的测量记录放入 `local/`，保留每次的原话、板号、参考地、测点和动作。该目录和生成的报告默认由 Git 忽略。

## 附加案例验收表

`python -X utf8 demo.py` 会运行下表的全部示例。输入路径均相对 `examples/`。结论由文件实时计算，预期结果用于逐项对照。

| 目标 | 规则 | 输入 | 应看到的结果 |
|---|---|---|---|
| 用实测支持的选型要求检查改版 | hall/r1.json | hall/old/hall.eprj3、hall/final.epcb2 | 旧版 0402WGF1002TCE 不符，交付版 0402WGF9101TCE 通过 |
| 证据不全时提出补测 | bench/dvdd.json | bench/history.json | 待核实，缺少保持状态下的芯片端电压和负载信息 |
| 相同电压在不同工况下的判断及复测 | bench/dvdd.json | bench/replay.json | 模拟休眠 0 V 待核实、稳定唤醒 0 V 不符、同工况复测 5.01 V 通过 |
| 自定义过孔约束 | hall/out.json | hall/final.epcb2 | 读到 OUT 两个过孔，超过演示上限 0，并列出位置 |
| 发现接口要求被套用到另一块板 | gate/interface.json | hall/pcb.json | 人为交叉测试中 J1 的 1、3 脚不符，2 脚通过 |
| 核对原理图与 PCB 的接口定义 | gate/interface.json、hall/interface.json | 各自目录的 schematic.json 和 pcb.json | 两块板各 6 项通过 |

## 单独运行一项检查

```powershell
python -X utf8 .agents/skills/pcbguard/scripts/check.py examples/hall/r1.json examples/hall/old/hall.eprj3
python -X utf8 .agents/skills/pcbguard/scripts/check.py examples/hall/r1.json examples/hall/final.epcb2
python -X utf8 .agents/skills/pcbguard/scripts/check.py examples/bench/dvdd.json examples/bench/history.json
```

把最后一个参数替换成对应类型的真实文件即可复用。过孔、器件名和针脚检查支持单板 `.epro2`、`.epru`、`.eprj3` 和 `.epcb2`。使用 `.eprj3` 时，保留同目录下的 `pcb/` 文件夹。针脚检查也支持嘉立创导出的 .enet 或 JSON 网表。[输入格式与判断边界](.agents/skills/pcbguard/references/rules.md)

## 验证范围与后续工作

- 示例来自脱敏、裁剪后的工程记录，仅供脚本复现。完整原工程适合在本地另行验证。接口交叉测试和过孔上限属于人为设定，实物诊断中模拟读数已标明来源。
- 当前版本只读访问工程文件，输出 Markdown 与串化板专用的交互 HTML。工程中的焊盘网络归属、成板的实际导通和现场功能各有独立证据。完整板图还原、完整 DRC、自动修改 PCB 和仪器采集仍待开发。
- 参赛验证还需记录 AI 宿主、模型厂商及具体版本、完整输入、命令和实际输出。演示时可现场改变过孔要求，再切换 R1 的工程版本，最后展示真实同工况复测与功能确认。视频简介也需包含 `#嘉立创EDA AI生态热身赛`。[赛事页面](https://oshwhub.com/activities/ai-hardware-tool-ecosystem)
