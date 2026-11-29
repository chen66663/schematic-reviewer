# DCDC（Buck / Boost / Buck-Boost）审查卡

> 触发：图上有 SW/LX/BST/COMP/FB 网络，或型号属 TPS54/TPS62/LM25xx/LM5166/MP2xxx/SY8xxx/RT8xxx｜前置证据：该型号的 VIN(min/max)、ILIM(min)、fSW 设定方式、VFB/IFB、推荐 L×C 域；L/C 实值｜配套脚本：`{{PY}} {{script:dcdc_calc.py}} buck|boost|cin|cout|iout-max|esr-window`

## 1. 必算项（缺一项就不能下结论）
| 量 | 公式/命令 | 判定阈值 | 出处 |
|---|---|---|---|
| 占空比 D | `D = VOUT/(VIN(max)·η)`，η 缺省 0.9；Boost `D = 1 − VIN(min)·η/VOUT` | 用 VIN(max) 得最小 D | SLVA477 Eq(1)；SLVA372D |
| **占空比可实现性** | ①`VOUT ≥ VIN(max)·tON(min)·fSW`；②`VOUT ≤ VIN(min)·(1 − tOFF(min)·fSW)`；tON/tOFF min 取 DS **max** 列 | 任一条不过即"不可实现" 🔴 | SLYT293 Eq(1)(2)；SSZTAH4；DS 表 |
| 纹波目标 ΔIL | `ΔIL = (0.2~0.4)·IOUT`；TPS5430 类 `KIND = 0.2~0.3` | >0.4·IOUT 须回查 ILIM 与 Cout | SLVA477 Eq(20)；TPS5430 DS Eq(4) |
| 电感 L（反算 + 校核） | 反算 `L = VOUT(VIN(typ)−VOUT)/(ΔIL·fSW·VIN(typ))`，VIN 用典型值；校核 `ΔIL = (VIN(max)−VOUT)·D/(L·fSW)` 在 VIN(max) | 差 >20% 判不符；VIN(max) 反算 L 再校核＝自证，禁止 | SLVA477 Eq(5) |
| IL,pk / IL,rms / 输出能力 | `IL,pk = IOUT + ΔIL/2`；`IL,rms = √(IOUT² + ΔIL²/12)`；`IOUT,max = ILIM(min) − ΔIL/2` | IOUT,max ≥ 设计 IOUT(max) | SLVA477；DS ILIM **min** 列 |
| 电感 Isat / Irms | `Isat ≥ max(IL,pk×1.2, ILIM(min))`，高温 0.8×；`Irms ≥ IL,rms`（不用 IL,pk/0.7） | 两条同时满足 | TPS54160(A) DS §9.2.2.2；`13-derating`；Coilcraft/Würth |
| 输入电容（陶瓷） | `CMIN[µF] = IOUT·D(1−D)·1000/(fSW[kHz]·VPmax[V])`，等价 `×1e6/VPmax[mV]`。**D 取使 `D(1−D)` 最大的工作点**：若 `D=0.5` 落在输入范围内（`VIN(min) ≤ VOUT/(0.5·η) ≤ VIN(max)`）则取 **0.5**，否则取 **VIN(min)** 处的 D | VPmax 取 75 mVpp；两种写法混用差 1000 倍。**用 VIN(max) 低估 20~35%；用 VIN(min) 在跨 D=0.5 时仍低估约 6%** | SLTA055 §1.1 Eq(1)（Fig.1 峰值在 D=50%） |
| 输出电容（纹波/过冲） | `Cout ≥ ΔIL/(8·fSW·ΔVOUT)` 与 `Cout ≥ ΔIOUT²·L/(2·VOUT·VOS)` | 两式取**大** | SLVA477 Eq(12)、Eq(14) |
| 输出电容（阻抗/上限） | 阻抗下限：<20kHz 应 >4mΩ、20~200kHz >2mΩ；容值上限受启动 OCP 限制 | 低于下限阻尼不足 | SLTA055 §2、§2.5 |
| 电容降额 | **容值**：必须取工作电压下的实测有效值；缺偏压曲线占位 **−80%**（TI SLUP432 p.13 "can be as high as 80% reduction"），有曲线按曲线，多颗并联逐颗降额后再按容值分流。**耐压**按 `13-derating`：施加电压（DC+峰值纹波）**≤0.60×额定**（≥1.67×），介质优先 X7R | 容值用有效值判（不得用标称）；🔴 耐压超 0.60 或有效值不足 | SLUP432 p.13；`13-derating`；SLTA055 §1 |SA T4 / ECSS T6-36 |
| 反馈分压 | `R1 = R2·(VOUT/VFB − 1)`，`IR1 ≥ 100×IFB` | R1/R2 用 1%，温漂 ≤100ppm/°C | SLVA477 Eq(9)~Eq(11) |
| Boost 专有 | `IL,avg = IOUT/(1−D)`；`RHPZ ≈ VIN²η/(2π·L·VOUT·IOUT)`，带宽 ≤RHPZ/5 | Boost 无输出短路保护，须有输入侧限流 | SLVA372D |

**算例**（9~24V→5V/3A，fSW 500kHz，η 0.9，ILIM(min) 4.5A，实装 6.8µH）：
`D = 5/(24×0.9) = 0.2315`；`L = 5×(14.7−5)/(0.9×500k×14.7) = 7.33µH` → 实装 6.8µH
`ΔIL@24V = (24−5)×0.2315/(6.8µ×500k) = 1.29A`（0.43·IOUT，超 0.4）
`IL,pk = 3+0.65 = 3.65A`；`Isat ≥ max(3.65×1.2=4.38, 4.5) = 4.5A`；`Irms ≥ 3.02A`
`D@VIN(min)=0.6173`、`D@VIN(max)=0.2315`；**D=0.5 落在 9~24V 内**（对应 VIN=11.1V）→ 最恶劣点取 D=0.5
`Cin = 3×0.5×0.5×1e6/(500×75) = 20.0µF`；取 VIN(min) 的 D 只得 18.9µF（**低估 5.6%**）、取 VIN(max) 得 14.2µF（低估 29%）
`ICIN,rms = 3×√(0.5×0.5) = 1.50A`（@D=0.5；@VIN(min) 1.46A、@VIN(max) 1.27A）
`Cout = 1.29/(8×500k×0.05) = 6.5µF` 与 `1.5²×6.8µ/(2×5×0.25) = 6.1µF` 取大 → 6.5µF；`IOUT,max = 4.5−0.65 = 3.85A > 3A` ✔

## 2. 图上逐项核对
| 检查动作（原理图上看得见） | 判据 | 出处 | 判级 |
|---|---|---|---|
| **量 VIN 对地电压比手册上限** | 最高稳态/瞬态输入 ≤ **Absolute Maximum**，且 ≤ Recommended VIN(max)；VIN(min) ≥ UVLO 释放点 | DS Abs Max + Recommended Op | 🔴 超绝对最大 |
| 自举电容 | 存在、X7R、**耐压 ≥10V（不是 ≥VIN(max)）**、紧贴 SW-BST；容值按手册（TPS5430 0.01µF，多数 0.1µF） | DS Pin Functions 表 | 🔴 缺失 |
| EN/UVLO 分压核迟滞 | 按手册 EN 阈值 + 迟滞电流反算，含 100nF | DS EN 表 | 🟡 |
| SS 脚电容 | 有 SS 脚必须有 C；`tSS = Css·VREF/Iss` | DS Soft-Start | 🟡 |
| 反馈分压实值与 VOUT | `VFB·(1+R1/R2)` 偏差 ≤1%，分压电流 ≥100×IFB | SLVA477 Eq(9)~Eq(11) | 🔴 偏差 >2% |
| Cff（跨 R1） | `fz = 1/(2π·R1·Cff)` 落在穿越频率附近 | DS Feedforward Capacitor | 🟡 |
| COMP 网络 | 外部补偿芯片必须有 RC | DS Loop Compensation | 🟡 缺失 |
| PGOOD 开漏上拉 | 必须有上拉，且 ≤绝对最大值 | DS PGOOD | 🟡 |
| 每个 VIN/VCC/PVIN 脚旁 0.1µF | **数量与引脚数一致且网络正确** | DS Layout | 🔴 缺失 |
| 电感实值与计算值 | 差 >20% 判不符；Isat/Irms 查 BOM | §1 电感两行 | 🔴 |
| 输出电容介质与有效值 | 介质、耐压、颗数齐全 | SLTA055 §1 | 🟡 |
| 非同步续流二极管 | `VRRM ≥ VIN(max)+余量`（Buck）、≥VOUT（Boost）；IF ≥计算值 | 芯片 DS | 🔴 反向耐压不足 |
| 内部补偿 L×C 推荐域 | 超域即需实测环路 | DS Recommended L/C | 🔴 超域 |
| **内部补偿芯片的 Cout 口径** | 按**交叉频率**定（TPS5430 Eq(8)：`COUT = 1/(3357·L·fCO·VOUT)`，fCO 3~30kHz），不要只用纹波式 | TPS5430 DS §7.2.1.2.4.2 | 🔴 只按纹波式算 |
| RT/频率设定电阻 | 阻值与手册表一致，1% 精度 | DS fSW 表 | 🟡 |
| 电流采样电阻（若有） | `P = IOUT²·Rsense`，压降与限流阈值匹配 | DS Current Limit | 🟡 |
| 散热焊盘（PAD/EP） | 必须接 GND 且打过孔 | DS Thermal Pad | 🟡（结温交 thermal-reviewer） |
| 输入磁珠后再并陶瓷 | 磁珠后无电容 → LC 谐振 | SLTA055 §1 | 🟡 |
| 取样点在 Cout 之后 | 取样点在电感/走线压降前 | 惯例 | 🟡 |
| OVP/UVP 或过压监测 | 阈值 ±10~15% | DS Protection | 🟡 |

## 3. 高频误判（别把对的判成错）
| 现象 | 为什么不是错 | 什么时候才是错 |
|---|---|---|
| 散热焊盘/EP 当成电源脚 | EP 是 thermal pad，只接 GND | EP 悬空、接非 GND、或没过孔 |
| 找不到外部检流电阻 | 集成 MOS 芯片用内部限流 | `ILIM(min) − ΔIL/2 < IOUT(max)`；控制器类缺 Rsense |
| 容值按标称 22µF 判"够用" | 22µF X7R 在 5V 偏压下只剩 10~15µF | 降额后有效值 < §1 计算值 |
| 用 VIN(min) 算 D 得 D 很大 | 最小 D 取 VIN(max)；**VIN(min) 用于 Boost 与输入电容** | 拿 VIN(min) 的 D 判 Dmax 以外的量 |
| 电感 sat 只核 IL,pk×1.2 | 过载/启动会冲到限流点 | 未满足 `Isat ≥ ILIM(min)`，或用 25°C 标称值 |
| 只有 BOM 就断言"自举电容没接" | BOM 看不到网络，E3 止于参数 | 已有网表 `REF.PIN` 仍无该网络 |
| 48V 直进 TPS5430 被判"效率低/纹波大" | 这两个都是次要问题 | 48V > 绝对最大 **40V**（推荐 5.5~36V），**先判 🔴 耐压** |

## 4. 缺料时怎么说话（E3/E4 证据等级话术）
| 缺什么 | 结论怎么写 | 禁止怎么写 |
|---|---|---|
| 手册未获取（`{Datasheet}` 占位符） | "U3 手册未获取，ILIM(min) 按同系列 4.5A 占位（E4），`IOUT,max=3.85A`" | "建议核对芯片限流是否够" |
| 电感无 Isat/Irms | "L1 6.8µH 仅有感值，按 IL,pk=3.65A 要求 `Isat ≥ 4.5A`（E4 占位）" | "电感可能饱和，换大电流的" |
| 输出电容无介质/偏压曲线 | "Cout 4×22µF 标称 88µF，X7R 在 5V 偏压下按 **−80%** 占位折 **17.6µF**（E4）；若厂家曲线显示只降 30% 则为 61.6µF——结论随曲线翻转，待曲线确认" | "容值够用"/"容值不足"；按 −50% 折 |
| 只有 BOM、无网表 | "接法（自举/反馈/COMP）待网表确认；本条只判参数：耐压、电流、容值" | "自举电容未接"/"反馈分压接错" |

> fSW、η、环路未实测只给占位、不判稳定性。推导见 `references/dcdc-design.md` §3/§4/§5/§7；Boost 算例见该文文末「附录：Boost 完整算例」。
