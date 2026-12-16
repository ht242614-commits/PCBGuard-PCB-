# 规则与证据格式

每个 JSON 文件写一条规则。`kind` 选检查器，`basis` 写要求来源及适用范围。下表列出其余必填项。读取 UTF-8，数字字段使用数字，电压单位为 V。

| kind | 规则字段 | 证据 | 判断方法 |
|---|---|---|---|
| device | ref、device_name | 单板工程 | 按 Designator 找到器件，精确比较 DeviceName.name |
| pins | ref、pins | .enet、JSON 网表或单板工程 | 核对指定针号对应的网络名 |
| vias | net、max_vias | 单板工程 | 比较指定网络当前有效 VIA 数量和非负整数上限 |
| voltage | point、when、min_v、max_v、next_check | 含 readings 数组的 JSON | 每条记录独立核验，工况全部成立后判断电压是否在闭区间内 |

## 把一句话变成规则

“这版板子 OUT 最多走一个过孔。”生成一份规则，保留原话和范围。

```json
{
  "kind": "vias",
  "basis": "本次试验要求 OUT 最多走一个过孔。",
  "net": "OUT",
  "max_vias": 1
}
```

若用户说“晶振附近尽量少打孔”，还缺少适用网络、区域、上限和手册依据。当前脚本可计全网过孔。区域距离、直角和铺铜需单独实现几何核验。

## 证据边界

- 支持包含一份 .epru 的 .epro2 压缩工程和独立的 .epru、.epcb2。PCB 焊盘依据 PAD_NET 记录关联位号和针号。同号焊盘网络冲突时标记待核实。网络归属需配合布线连通性和实物检查。
- 文件夹工程从 `profile.pcbs` 读取唯一 PCB，按标题找到旁边的 `pcb/<标题>.epcb2`，再核对文档 UUID。多板工程请选具体 .epcb2。图元按类型、ID 和最新 ticket 合并，空正文表示删除。坐标为文件原始值。
- `device` 检查工程选用的器件名。替代料需独立确认规格。单个电阻的读数可以支持选型，无法唯一确定原厂料号，也无法按此推断整板功能。
- `pins` 示例为 `{"kind":"pins","basis":"按本版焊盘编号","ref":"J1","pins":{"1":"OUT","2":"GND","3":"VA"}}`。网表需含 `components`、`props.Designator` 和 `pinInfoMap` 下的 `number`、`net`。只检查列出的针号，区分大小写。核对两板配接还需确认接触面、线缆方向和对端定义。
- `voltage` 要求每条读数提供 `stage`、`source`、`point` 和 `voltage_v`。将所有工况字段平铺在同一条读数中。规则中 `when` 的字符串需完全匹配，数字用 `min`、`max` 表示含边界，用 `gt`、`lt` 表示严格大于、小于。每项工况同时成立才使用 `min_v` 与 `max_v`。
- 脚本返回的 `status` 为“通过”“不符”或“待核实”。退出码 0 表示完成检查，判定取自每条结果的 `status`。输入格式错误时退出码为 2。

## 工况例子

DRV8428 的 nSLEEP 低时内部稳压器关闭。DVDD 是输出测点。先确认实际芯片型号和板卡引脚，在同一稳定唤醒状态核对芯片端 nSLEEP、VM、DVDD 和负载。电源设置为 12 V 时，应单独记录芯片端 VM 实测值。

在示例规则要求的工况下，DVDD 无外部负载，6 V < VM < 33 V，nSLEEP 高电平且已稳定唤醒，DVDD 预期为 4.75–5.25 V。若越界，先复核参考地、输入与控制信号，再查电容和焊接。若达标但电机仍无响应，下一步检查使能与 STEP 脉冲。参见 [TI DRV8428 数据手册 §6.5、§7.3、§7.4](https://www.ti.com/lit/ds/symlink/drv8428.pdf)。
