# 反激（Flyback / 隔离 AC-DC）审查卡

> 前置：输入范围、Po/η、fSW、BVdss、VRRM、Lp/匝比/Llk/Ae/Np｜脚本：`{{PY}} {{script:dcdc_calc.py}} flyback --ac-min 85 --ac-max 265 --vout 12 --iout 2 --fsw-khz 65`

## 1. 必算项（缺一项就不能下结论）
| 量 | 公式/命令 | 判定阈值 | 出处 |
|---|---|---|---|
| 匝比/Dmax/η | `n = Dmax·Vdc(min)/((1−Dmax)(Vo+VF))`；`VOR = n(Vo+VF)`；`D = VOR/(VOR+Vdc(min))`；`Pin = Po/η`；`Iavg_on = Pin/(Vdc(min)·D)` | Dmax ≤0.45~0.5；n 取整回算 VOR；η 0.7~0.75/0.8~0.85；VOR 60~90V(onsemi)/80~110V(MPS) | AN-4150 STEP-1/3、EQ 6；AN069 §4A |
| 纹波比/Lp/Ipk | `KRF = ΔI/(2·Iavg_on)`；`RIP% = ΔI/Iavg_on`；`KP = ΔI/Ipk`；`KP = 2KRF/(1+KRF)`；`RIP% = 2KRF`；CCM `Lp = Vdc(min)·Dmax/(ΔI·fSW)`、DCM `Lp = (Vdc(min)·Dmax)²/(2·Pin·fSW)`；`Ipk = Iavg_on+ΔI/2`；`Irms,pri = √(D(Iavg_on²+ΔI²/12))`；`Is_pk = n·Ipk` | KRF 0.5=RIP% 100%=KP 0.667；KRF 0.5~0.7≠RIP% 60~90%；Lp −15% 复核 Ipk；DCM：`Ipk = 2Pin/(Vdc(min)·Dmax)` | AN-4150 STEP-4/5/6、EQ 11；AN069 §D |
| MOSFET Vds/Vsn | MPS：`Vspike = 60V`→`BVdss ≥ (Vdc(max)+VOR+60)/0.9`；onsemi：`Vsn2 = [VOR+√(VOR²+2·Rsn·Llk·fs·Ids2pk²)]/2`、`Vds,max = Vdc(max)+Vsn2`；Ridley：`Vsn = 1.5×VOR`（`vx = ½·vf`、`Psn = 3×PL`）、MPS 1.5~2×、onsemi 2~2.5× | 稳态 **≤0.80**·BVdss；**开关周期内的振铃属重复瞬态，与稳态同判**（ECSS §5.4.2），只有一次性事件（插拔/单次浪涌）才可 ≤0.90 | AN069 EQ(8) §G；AN-4150 STEP-11 EQ(29~31)+图 15；AN-4147 §4；Ridley Step 2 p.5；ECSS §5.4.2 |
| 变压器饱和/Np/Llk | `Isat > ILIM(min)` 且 `≥1.2×Ipk(满载)`；`B_ILIM = Lp·ILIM/(Np·Ae)`；`Np,min = Lp[H]·ILIM[A]·1e4/(Bmax[T]·Ae[cm²])`；Llk 实测：RCD 用开关频率点、余绕组短路、一次侧测；RC 用振铃点 | 按 ILIM 校核 Bsat；Bmax 0.30~0.35/0.30~0.40/0.30T(AN-4150/AN069/Dixon)；ILIM ±12%；禁 `Lp×1%`，缺书 `≥5%·Lp` 标 E4 | AN-4150 STEP-6 EQ(14)+Fig 11、EQ 14；AN069 §F-1；Ridley p.3 |
| 整流管 Vr/IF | `Vr = Vo + Vdc(max)/n`（精确 `Vo + Vdc(max)(Vo+VF)/VOR`）；`Is_pk = n·Ipk` | VRRM ≥1.3×Vr，更严 `Vr ≤0.70×VRRM`；`IF(avg) ≥1.5×Irms,sec` 且 ≤50% | AN-4150 EQ 23、STEP-9 EQ 24；ROHM BM2P0XX §1-2-8 |
| RCD 的 R/C | `Rsn = Vsn²/Psn`、`Psn = ½·Lk·Ipk²·fsw·Vsn/(Vsn−VOR)`；`Csn = Vsn/(ΔVsn·Rsn·fsw)` | R ≥2×Psn、105°C 降额；C 只判一周期内电压恒定（ΔVsn 5~10% 不判对错）；低 ESR 陶瓷/薄膜、**耐压 ≥Vsn/0.60**（`13-derating` 口径，不是 1.5×），禁电解/钽；待机含 `Vsn²/Rsn` | AN-4147 §2；AN-4150 EQ(27)(28)；Ridley Step 3 p.5/p.4；`13-derating` |
| 钳位二极管 | `VR > BVdss`（650V MOS→≥650V，实取 1000V/1A）；`IF_pk ≥ Ipk`；1A 超快恢复；`trr ≤ 1/4 振铃周期`（fr=12MHz→≤20ns） | 原判据 `VR ≥1.5×Vsn` 低 4 倍 | AN-4150 STEP-11 p.12 ">BVdss"+"1A"；Ridley Step 5 p.6 |
| 母线/输出电容 | `Cin = (2~3)µF/W`(85~264Vac)/`1µF/W`(180~265Vac) 为典型值；`C = 2Po·t_hu/(η(V1²−V2²))`；`Co ≥ Io·Dmax/(ΔVo·fSW)`；`ESR ≤ ΔVo/Is_pk`；`Icap,rms = √(Irms,sec²−Io²)` | 母线取大、≥1.41×Vac(max) 核 +10%（265Vac→450V）；输出两项都过、≤0.60×、陶瓷取工作值、缺曲线 −80% | AN-4150 STEP-2/10 EQ 25/26；ST TN0024 §5；SLUP432 p.13 |
| TL431/光耦 | `I_KA ≥ 1mA`、`2.5V ≤ V_KA ≤ 36V`；`R_bias < V_OP/1mA = 1kΩ`、`R_D < (Vo1−V_OP−2.5V)/I_FB`（Vo1=5V→<1.5kΩ）；`0.5mA ≤ I_F ≤ 10mA` | CTR 取分档下限；衰减 50% 判失效（20,000h）→留 ≥50%；`VF −1.05mV/°C` | AN-4150 STEP-13 EQ(42)(43)；TL431 DS；PC817 DS；AN-3001 Fig 5/6 |
| RC 缓冲 | `Z = 2π·fr·Llk`→`R = Z`；`C = 1/(2π·fr·R)`；`Psn = C·V²·fs`，V = Vdc+VOR 无 ½；二次 `Lsec = Llk,pri/n²` | `fr ≥ 100×fsw`；每只二次管独立 RC | Ridley Design Step 2~5 p.3~7 |
| RHPZ/环路 | `f_RHPZ = (1−D)²·Vo/(2π·Lm·D·Iout·(Ns/Np)²)`，最恶劣最低线+满载；`fc ≈ fsw/10` | TI `fc ≤ f_RHPZ/5`、onsemi `/3`；DCM 无 RHPZ；后级 LC 10~20%·fsw 且 fc <1/3；PM >45°（后级 LC >90°） | SLUP261 Eq(6)；AN-4150 STEP-13 EQ(37) p.12~13 |
| 过载延时/多路 | `t_delay = (V_SD−2.5V)·C_B/I_delay`，10~50ms；`C_B` 10~50nF；`C_a` 10~50µF 串 `R_a` 5~20Ω | 多路加 R_a；最恶劣辅路轻载+主路满载；主路漏感最小、辅路不要最小；准稳压 ±6~8%；主路限流不保护辅路 | AN-4150 STEP-13 EQ(41) p.13；SLUP261 §IV.D~E |
| X 电容泄放 | `Rx·Cx ≤ 0.78s`（含 Cx ±20%、R ±5%） | 超 0.78s 即不合格 | AN069 §3 + Table 1 p.4~5 |

**算例**（85~265Vac/12V 2A/DCM/65kHz/η0.85/650V MOS）：`Pin = 28.2W`；`Vdc = 85/375V`；`n = 5.45`→`VOR = 69.2V`；`D@min = 0.449`→取 0.40；`Ipk = 1.66A`；`Lp = 315µH`→330µH
`Vsn = 104V`；`Vds,peak = 375+104+35 = 514V = 79.1% of 650` ✔；`Psn = 1.77W`→`Rsn = 6.1kΩ`（取 6.2kΩ/≥2W）；`Csn = 22.6nF`→22nF
`Vr = 80.8V`→`VRRM ≥105V` 选 150V；`IF ≥5.4A`（见 `flyback-design.md` §7.1）

## 2. 图上逐项核对
| 检查动作（原理图上看得见） | 判据 | 出处 | 判级 |
|---|---|---|---|
| 数地符号 | 两个不同网络名（PGND/SGND） | — | 🔴 混成一个 GND |
| 找 RCD 网络 | R、C、快恢复管齐全（<1.5W 可省） | PI DG-101 注 | 🔴 缺失 |
| 量 RCD 的 R/C 反算 | `Vsn = Rsn·Psn` 自洽；R ≥2×Psn 核 Rθ；C ≥Vsn/0.60 | AN-4147 §2；`13-derating` | 🔴 |
| 找 TL431 补偿与 K—GND 电容 | R+C 在副边 REF—K（可加 C_P）；K—GND 避开 0.01~2.2µF，取 <1nF/>22µF/串 R | ANP113a Eq.34~37；SLVA482A | 🟡 原边加 RC；🔴 挂 100nF |
| 找 R_LED/R_B 与光耦分档 | `R_B ≤ V_F,min/I_KA(min)`（≈560Ω）；R_LED 用 CTR_min 复算；须 A/B 档 | ANP113a Eq.21/24；PC817 DS | 🔴 R_LED 偏大 20~30% |
| 找启动电阻与 V_DD/Aux | `R_start ≥ (V_BUS,min−V_DD,on)/I_startup(max)`；`C ≥ I_DD,op·t_boot/(V_DD,on−UVLO_off)`；0603 75V/0805 150V/1206 200V，375V ≥2 颗（推荐 3）或 HV 启动脚；`N_a/N_S` 按 UVLO 反算 | flyback-control §2.1；UC3842 DS；OB2263 DS；AN-8033 | 🔴 单颗 1206 跨 375V |
| 看 R_CS 与 RC 滤波 | `R_CS = V_TH_OC(min)/I_pk(max)`；有 LEB 不加 RC，`τ ≤5%·T_S` | OB2263 DS（LEB 300ns）；UC3842 DS | 🔴 用 typ 阈值 |
| 找 Y 电容只数与跨接 | Class II 跨一次-二次；Y2 两只串联、Y1 可单只；须 Class Y 认证（IEC 60384-14）；漏电流 ≤0.25mA；对地 ≤2.2nF | PI AN-15 Table 1；ANP015；IEC 62368-1 | 🔴 单只 Y2 跨隔离带 |
| 找 X 电容泄放电阻 | `R < t/(−ln(60/253)·C_tot)`，功率 ≥2× | ANP015 §09 | 🟡 |
| 找输出 OVP 独立性 | 独立 OVP，1.15~1.25×V_OUT | flyback-control §3.2 | 🟡 只有 TL431 |
| 看同步整流接法与死区 | `Vds ≥ Vr/0.7`、`Id ≥ 2Io`，核 trr | 工程判据 | 🟡 |
| 爬电/间隙 | 一次-二次 ≥6.4mm、间隙 ≥1.5mm；无 PCB 不判 | IEC 62368；flyback-control §4.4 | 无 PCB → 不判 |

## 3. 高频误判（别把对的判成错）
| 现象 | 为什么不是错 | 什么时候才是错 |
|---|---|---|
| 钳位管选 200V 超快恢复 | 200V 看着比 Vsn=104V 高一倍，像"留了余量" | 真判据 **`VR > BVdss`**：Vdc(max)=375V 会反偏击穿 → 🔴 **炸管**（最高频的致命误判） |
| 只用 RCD 不做 RC 缓冲 | 很多量产电源只有 RCD 也能过 | 二次侧每只整流管都没 RC → 钳位结束后的振铃打在二次管上，肖特基最先死；或 `fr < 100×fsw` 使 RC 耗散比 RCD 还大 |
| 看到 RCD 电阻 1/4W 判"够用" | 小功率反激 Psn 常 <0.3W | 60W 级 `Psn≈5.6W` → 需 ≥11W；判据永远是 `2×Psn`，不看封装 |
| 用 DCM 公式核 CCM 设计 | 同一台电源在不同母线电压下必然跨模式（低压 CCM、高压 DCM 是常规折中） | 用 `Ipk=2Pin/(Vdc·D)` 算 CCM 工作点（峰值低估 1.5~2 倍），或不判模式就套公式 |
| 图上没有外部检流电阻 | TNY/OB2263/DK1203 用内部限流 + LEB，本来就没有 R_CS | 控制器类（UC3842/CR6842）缺 R_CS；或 `Ipk 满载 >0.8×阈值` |
| 变压器只写"EE22 变压器"判"参数缺失=不合格" | E3 止于参数，缺的是待确认项不是缺陷 | 用占位 Lp 算出的 Bmax 超 0.30T 还写成 🔴（E4 不得作 🔴 唯一依据） |
| TL431 K—GND 挂 100nF "滤光耦噪声" | 直觉上像标准去耦 | 值落在 **0.01~2.2µF 禁区** → 必振荡（真错） |
| 次级二极管按 Vo 选 40V 肖特基 | 低压输出用 40V 肖特基很常见 | 忘掉反射电压 `Vdc(max)/n`，导致 `VRRM < 1.3×Vr` |
| 混用 KRF / RIP% / KP | 三个都是纹波比，只是分母不同，各有明文出处 | 拿 AN-4150 的 KRF 0.5~0.7 当 RIP% 代入（ΔI 算成 2 倍）；换算只有 `KP=2KRF/(1+KRF)` |
| 直接套 AN-4150 的 `Vsn=2~2.5×VOR` 判 Vds 超限 | 那是 onsemi 的降损耗口径 | 把 **1.5×（Ridley/MPS 明文推荐）** 说成"违反规范"；或只写 1.5× 却宣称符合 AN-4150 |

## 4. 缺料时怎么说话（E3/E4 证据等级话术）
| 缺什么 | 结论怎么写 | 禁止怎么写 |
|---|---|---|
| 规格书未提供 | "变压器规格书未提供：**漏感按 Lp×5% 占位**（E4，禁用 1%——Ridley 已点名该经验值谬误、实测可差一个数量级）；Lp/匝比按图上标注假定，全部电流值随该假定浮动" | "漏感按 Lp×1% 估"；"建议核对变压器参数" |
| 无 Vds 尖峰实测 | "Vspike 按 **60V** 占位（MPS AN069 口径，E4）：`Vds=375+104+60=539V` = 650V 的 **82.9%，已超 0.80 稳态判据**；需实测 Vds 波形或换 700V 器件"（用 onsemi 口径则改报 `Vdc+Vsn2`） | 用 5~10V 当尖峰；"Vds 不超限" 或 "会炸管" |
| 无 Ae / 磁芯材质 | "磁芯仅给 EE22，Ae 按 37mm² 占位（E4），Bmax=0.29T 接近 0.30T 上限，需规格书或实测确认" | "磁芯会饱和" |
| 无光耦 CTR 分档 | "光耦未标档，CTR 按 0.35~0.96 两端校核（E3），相位裕度需两端各算一次；环路结论待样机实测" | "环路稳定" |
| 无 PCB / 变压器图纸 | "爬电距离、电气间隙、变压器挡墙在原理图上量不到，需按 IEC 62368 核对 PCB 与变压器图纸（安规项不在此下结论）" | "符合安规" |
| 无环路实测（无 Bode） | "相位裕度未实测，仅按 `fc ≤ min(fsw/5, f_RHPZ/3)`（TI /5、onsemi /3）、`f_RHPZ` 实算值、TL431 `R_bias<1kΩ` 判直流条件（E4）；PM 需 >45°（带后级 LC >90°），待样机实测" | "环路没问题" |

> 锚点见 `10-ti-worked-examples.md`；控制器逐脚表见 `references/flyback-controllers.md` §4；失效库、被删理由、算例与量级对照见 `references/flyback-design.md` 附录。
