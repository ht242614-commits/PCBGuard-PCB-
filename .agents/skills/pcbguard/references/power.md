# 电源识别、定位与实测分支

入口在仓库根目录 `power_demo.py`，底层为 `scripts/power.py`。Python 3.9+，不需要第三方运行依赖。

## 从输入到结果

原生工程的原理图页、符号和器件库提供型号、引脚、连线和标称值。程序按原理图线段、引脚落点及网络标签提取网络，再用 PCB 的焊盘网络核对测点。未命名网络仅在引脚对照得出唯一双向映射时借用 PCB 网名。型号库只提供经过手册核对的引脚和参数；每块板的位号、网名、上下臂和输出电容由程序重新寻找。必须确认：FB 接一颗上臂和一颗下臂，下臂到芯片地，上臂到电感后输出，SW 经一颗电感连接输出，输出有对地电容。多个候选或缺失时报告歧义，暂不计算。

`Vout = Vref × (1 + Rupper/Rlower)`。串化板 U1 读到 R11=100 kΩ、R12=13.3 kΩ，计算 5.0772 V；迁移板 U5 为 R8=150 kΩ、R9=20 kΩ，计算 5.066 V。没有复制串化板的目标值。器件名称如果本身能解析为阻值且与 Value 冲突，会暂停该路验收；例如串化板 R36。

PCB 提供器件中心位置和焊盘网络。先核对原理图与 PCB 的同一位号、同一针号，再显示定位。地图高亮能唯一定位且已核对网络的目标焊盘。位号可隐藏，底层按左右翻面显示。读取记录格式、封装原点、旋转与翻面的实现参考 [嘉立创格式规范](https://github.com/easyeda/easyeda-client-cli/blob/main/easyeda-format.md)、[官方格式 Skill](https://github.com/easyeda/easyeda-format-skill) 和 [官方查看器](https://github.com/easyeda/easyeda-viewer)。按原工程或实物丝印确认脚号。原始坐标不直接标为 mm。

## 启动和复现

```powershell
python -X utf8 power_demo.py
python -X utf8 power_demo.py --serve
python -X utf8 power_demo.py --session "local/测量记录.json"
python -X utf8 power_demo.py --project "单板工程.epro2" --serve
python -X utf8 power_demo.py --project "工程目录/工程.eprj3" --session "测量记录.json"
python -X utf8 power_demo.py --schematic "原理图.enet" --pcb "单板工程.epro2" --board-id my-board --serve
```

第一条生成报告。第二条启动仅绑定 127.0.0.1 的本机服务，浏览器中打开终端地址；停止服务用 Ctrl+C。不会自动打开浏览器。导入 .epro2 文件或包含 .eprj3 索引、sch 和 pcb 的完整目录。选电源后填写工况和读数，建议会自动更新。测量 JSON 可下载保存，重新打开同一版工程后即可恢复。未启动服务时，HTML 仍可查看电源和地图，但不能执行 Python 动态诊断。

## 阶段与测量格式

Session 含 `schema=1`、`board_id`、`rail_id`、`stages` 和 `active_stage`。每阶段有独立的 `context`、`readings`、`source` 和 `action`。`source` 取 user（用户填写）、historical（历史）或 simulation（模拟），不表示程序已替用户测量。

工况字段：`board_version`、`load`、`ground_verified`、`power_state`（unknown/off/startup/steady）、`hazard`（unknown/clear/active）、`functional`（unknown/pass/fail）。`readings` 的项目对应本次识别出来的 `roles`，例如 output、fb、en、vin7、vin8；每项包含 `point` 和有限数字 `voltage_v`。测点必须属于该电源候选。缺测不填项目，0 表示实测 0 V。

历史场景在页面不可直接修改；可复制为明确标注的模拟阶段。添加修复后阶段会清空旧工况和旧读数，不自动将“换电容前的 VIN”与“换电容后的 FB”混合。用户需自行导出记录保存，页面关闭会丢失尚未导出的内容。

## 诊断顺序与范围

1. 已有过压、芯片端输入越界或当前焦味时优先断电核查。下级输入上限从识别到的供电关系提取，未知下级不能被算作安全。
2. 参数冲突、工程测点不匹配或工况缺失时，先补证据。
3. 稳定工况下先测输出，再测芯片各个输入脚，再核对 EN。每个输入脚独立记录，即使原理图上同网也不替代实物测量。
4. 低输出且 EN 低时先查控制源；EN 位于中间区间时不判定。
5. 输入与 EN 成立但低输出持续时补测 FB。由当前输出与标称分压计算 FB，比较实测是否近似成比例。此项支持确定下一条排查路径，不能单凭静态电压确定唯一坏件。
6. 输出进入 ±5% 筛查窗口后，单独验证功能。窗口是工程排查选择，不是数据手册的保证精度，也不覆盖波形、温升和长期稳定性。

TPS54202 的 EN 1.0/1.5 V 为工具采用的保守分支阈值，不是手册保证的完整边界。TPS62067 的 0.4/1.0 V 对应低/高输入规格。FB 比例核对使用 max(30 mV, 预测值×5%) 的筛查窗口。完整依据见型号库与其中 TI 手册链接。

不支持的部分：任意芯片自动提取手册、LDO/Boost/多地/多路反馈/串并联分压、反馈走远端采样、铜皮实际连通性、波形自动采集、唯一根因自动判定与自动返修。未知型号留在报告中，不输出“全板通过”。
