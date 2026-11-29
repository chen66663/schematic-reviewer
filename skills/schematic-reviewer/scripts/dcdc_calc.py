'''DCDC 开关电源功率级计算：电感、输入电容、输出电容、反馈分压、反激变压器

公式来源（均为公开厂商应用笔记与降额标准，审查时以芯片数据手册最终裁决）：
    TI SLVA477C  Basic Calculation of a Buck Converter's Power Stage
    TI SLVA372D  Basic Calculation of a Boost Converter's Power Stage
    TI SLTA055   Input and Output Capacitor Selection
    TI SLUP432   陶瓷直流偏压降额（p.13）
    TI SLVA559 / onsemi AND 系列  Flyback 功率级（匝比、Lp、RCD 钳位、器件应力）
    降额：NASA EEE-INST-002 T4 / ECSS-Q-ST-30-11C T6-36（references/cards/13-derating.md）

口径（改口径先改这里与 references/cards/ 对应卡，否则脚本会把手算"纠正"回旧数）：
    占空比 D     ΔIL/L 校核用 **VIN(max)**（该点 D 最小、纹波最大）；**输入电容用 VIN(min)**
                 （D(1−D) 在 D=0.5 处最大，Buck 的 D 在 VIN(min) 最大；用 VIN(max) 会低估
                 20~35%：9~24V→5V/3A/500kHz 例为 18.9µF，用 VIN(max) 只得 14.2µF）；
                 Boost 用 VIN(min)；输出电容的 ΔIL 同样按 VIN(max)
    电容耐压     施加电压（DC+峰值纹波）**≤0.60×额定**（≥1.67×），工业级缺省；
                 消费级 `--grade consumer` 退回 1.5×（折合 0.667）。NASA T4 / ECSS T6-36
    陶瓷偏压     缺偏压曲线时有效容值按标称的 **20%** 计（即掉 80%，SLUP432 p.13）；
                 `--derating` 可改，缺省 0.80
    LDO 结温     Tj ≤ **min(0.8·Tj(max), 110°C)** 双读取低；过线即 FAIL（不再是 WARN），
                 超过 Tj(max) 另标注"超 Tj(max)"
    自证         任意 --json 输出都带 "basis" 对象，记录本次实际用的取点与降额系数

用法:
    python dcdc_calc.py buck  --vin-min 9 --vin-max 24 --vout 5 --iout 3 --fsw-khz 500 --ripple 0.3 --ilim 4.5
    python dcdc_calc.py buck  ... --l 10            # 给了实际感值就反算真实纹波
    python dcdc_calc.py boost --vin-min 3.3 --vin-max 4.2 --vout 12 --iout 1 --fsw-khz 600
    python dcdc_calc.py flyback --ac-min 85 --ac-max 265 --vout 12 --iout 2 --fsw-khz 65
    python dcdc_calc.py flyback --vin-min 120 --vin-max 375 --vout 12 --iout 2 --fsw-khz 65 --n 7.8 --lp 4000 --lk 30
    python dcdc_calc.py cin   --vin-min 9 --vin-max 24 --vout 5 --iout 3 --fsw-khz 500 --ripple-pp 75
    python dcdc_calc.py cin   --vin 24 --vout 5 --iout 3 --fsw-khz 500   # 旧单点接口，会提示改用 --vin-min
    python dcdc_calc.py cout  --vin 24 --vout 5 --iout 3 --fsw-khz 500 --dvout 0.05
    python dcdc_calc.py divider --vout 5 --vfb 0.8 --ifb-ua 0.1
    python dcdc_calc.py all   --vin-min 9 --vin-max 24 --vout 5 --iout 3 --fsw-khz 500
    python dcdc_calc.py ldo   --vin 12 --vout 3.3 --iout 0.5 --ta 40 --rth-ja 60
    python dcdc_calc.py iout-max --vin-max 24 --vout 5 --l 10 --fsw-khz 500 --ilim 4.5
    python dcdc_calc.py crystal --cl 12 --c0 3 --esr 40 --freq-mhz 8 --gm-ma-v 2
    python dcdc_calc.py i2c   --vdd 3.3 --tr-ns 300 --cb-pf 200 --vol 0.4 --iol-ma 3
    python dcdc_calc.py esr-window --vin 24 --vout 5 --iout 3 --fsw-khz 500 \\
                                  --dvout 0.05 --esr 0.01 --l 10
    任意子命令加 --json 输出结构化结果。
'''

import argparse
import json
import math
import sys

if not sys.stdout.isatty() and hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')


class InputError(Exception):
    pass


def trim(value, digits=3):
    text = ('%.' + str(digits) + 'f') % value
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    return text or '0'


def fmt(value, digits=3):
    return trim(value, digits)


# ---------------------------------------------------------------- 纯计算函数

def buck_design(vin_min, vin_max, vout, iout, fsw_hz, ripple=0.3, eta=0.9,
                inductor_h=None, ilim=None):
    """Buck 功率级。返回 dict，单位：V/A/H/Hz。"""
    if not (vin_max > vout > 0):
        raise InputError('buck 要求 VIN(max) > VOUT > 0（实际 VINmax=%s, VOUT=%s）' % (vin_max, vout))
    if vin_min <= vout:
        raise InputError('buck 要求 VIN(min) > VOUT（实际 VINmin=%s, VOUT=%s），否则无法降压' % (vin_min, vout))
    if iout <= 0 or fsw_hz <= 0:
        raise InputError('IOUT 与 fSW 必须为正数')
    if not (0.05 <= ripple <= 1.0):
        raise InputError('纹波比应在 0.05~1.0 之间（常用 0.2~0.4）')

    d = vout / (vin_max * eta)                       # TI SLVA477C Eq.1（η 修正，用 VINmax）
    if d >= 1:
        raise InputError('占空比 %.3f ≥ 1，检查 VIN/VOUT/效率' % d)

    # Eq.5 的 VIN 用典型值（几何中值近似），这样在 VINmax 下校核出的纹波才是独立检验
    vin_typ = math.sqrt(vin_min * vin_max)
    d_il_target = ripple * iout                      # Eq.6 纹波估计
    l_calc = vout * (vin_typ - vout) / (d_il_target * fsw_hz * vin_typ)   # Eq.5

    l_used = inductor_h if inductor_h else l_calc
    d_il = (vin_max - vout) * d / (l_used * fsw_hz)  # Eq.2，在 VINmax 下校核
    il_pk = iout + d_il / 2.0                        # Eq.4
    il_valley = iout - d_il / 2.0
    il_rms = math.sqrt(iout ** 2 + d_il ** 2 / 12.0)  # CCM 近似

    result = {
        'topology': 'buck',
        'vin_typ': vin_typ,
        'duty': d,
        'ripple_ratio': d_il / iout,
        'd_il': d_il,
        'l_calc_h': l_calc,
        'l_used_h': l_used,
        'l_from_datasheet': inductor_h is not None,
        'il_pk': il_pk,
        'il_valley': il_valley,
        'il_rms': il_rms,
        'isat_min_1p2': il_pk * 1.2,
        'ccm': il_valley > 0,
        'eta': eta,
    }
    if ilim is not None:
        result['ilim'] = ilim
        result['iout_max_ic'] = ilim - d_il / 2.0     # Eq.3
        result['isat_min_ilim'] = ilim
    return result


def boost_design(vin_min, vin_max, vout, iout, fsw_hz, ripple=0.3, eta=0.9,
                 inductor_h=None, ilim=None):
    """Boost 功率级。TI SLVA372D。"""
    if not (vout > vin_max > 0):
        raise InputError('boost 要求 VOUT > VIN(max) > 0（实际 VOUT=%s, VINmax=%s）' % (vout, vin_max))
    if iout <= 0 or fsw_hz <= 0:
        raise InputError('IOUT 与 fSW 必须为正数')
    if not (0.05 <= ripple <= 1.0):
        raise InputError('纹波比应在 0.05~1.0 之间')

    d = 1.0 - vin_min * eta / vout                    # Eq.1，用 VIN(min)
    if not (0 < d < 1):
        raise InputError('boost 占空比 %.3f 越界，检查 VIN/VOUT/效率' % d)

    vin_typ = math.sqrt(vin_min * vin_max)
    iin = iout / (1.0 - d)                            # 电感平均电流
    d_il_target = ripple * iin                        # 按输入侧电流折算（SLVA372D Eq.6）
    # Eq.5: L = VIN*(VOUT-VIN)/(ΔIL*fSW*VOUT)，VIN 用典型值
    l_calc = vin_typ * (vout - vin_typ) / (d_il_target * fsw_hz * vout)
    l_used = inductor_h if inductor_h else l_calc
    d_il = vin_min * d / (fsw_hz * l_used)            # Eq.2，在 VINmin 下校核

    isw_max = iout / (1.0 - d) + d_il / 2.0           # Eq.4
    il_rms = math.sqrt(iin ** 2 + d_il ** 2 / 12.0)
    rhpz = vin_min ** 2 * eta / (2 * math.pi * l_used * vout * iout)   # 右半平面零点

    result = {
        'topology': 'boost',
        'vin_typ': vin_typ,
        'duty': d,
        'i_in_avg': iin,
        'ripple_ratio': d_il / iin,
        'd_il': d_il,
        'l_calc_h': l_calc,
        'l_used_h': l_used,
        'l_from_datasheet': inductor_h is not None,
        'il_pk': isw_max,
        'il_rms': il_rms,
        'isat_min_1p2': isw_max * 1.2,
        'diode_if': iout,
        'rhpz_hz': rhpz,
        'bw_max_hz': rhpz / 5.0,
        'ccm': (iin - d_il / 2.0) > 0,
        'eta': eta,
    }
    if ilim is not None:
        result['ilim'] = ilim
        result['iout_max_ic'] = (ilim - d_il / 2.0) * (1.0 - d)
        result['isat_min_ilim'] = ilim
    return result


def flyback_design(vin_min, vin_max, vout, iout, fsw_hz, eta=0.85, dmax=0.45,
                   k=0.6, vf=0.6, turns_ratio=None, lp_h=None,
                   lk_h=None, lk_percent=5.0, clamp_ratio=1.5,
                   dvin_ratio=0.15, holdup_s=None, line_hz=50.0,
                   dvout=None, vds_margin=1.25, vrr_margin=1.3):
    """反激（Flyback）功率级。单位：V/A/H/Hz。

    约定：
        N           初级/次级匝比
        VOR         反射电压 = N*(Vout+Vf)，折算到初级的输出电压
        占空比      D = VOR/(VIN+VOR)，由伏秒平衡 Vin*D = VOR*(1-D) 得到
        K           初级电流纹波比 ΔI/Ipri_avg。口径说明：TI SLVA559 的 RIP% = ΔI/Iavg
                    （推荐 60%~90%），Fairchild/onsemi AN-4150 的 KRF = ΔI/(2·Iavg)，
                    因此 KRF = K/2。K=2 即临界连续（BCM），K>2 为 DCM。
        母线电压    vin_min/vin_max 指整流滤波后的直流母线，不是交流有效值

    全部公式来自 TI SLVA559 类反激设计流程与 onsemi 反激应用笔记，
    审查时以具体控制器数据手册的 Dmax/Lp 推荐值为准。
    """
    if vin_max <= vin_min or vin_min <= 0:
        raise InputError('反激要求 VIN(max) > VIN(min) > 0（实际 %s / %s）' % (vin_min, vin_max))
    if vout <= 0 or iout <= 0 or fsw_hz <= 0:
        raise InputError('VOUT / IOUT / fSW 必须为正数')
    if not (0.05 <= dmax <= 0.75):
        raise InputError('Dmax 应在 0.05~0.75（常用 0.4~0.5）；实际 %s' % dmax)
    if not (0.05 <= k <= 2.0):
        raise InputError('纹波比 K 应在 0.05~2.0；K=2 表示临界连续（BCM）')

    # ---- 匝比与占空比 -------------------------------------------------
    # 伏秒平衡：VIN*D = N*(Vout+Vf)*(1-D)  →  Vin_min 处取 Dmax 解出 N
    n_calc = vin_min * dmax / ((1.0 - dmax) * (vout + vf))
    n = turns_ratio if turns_ratio else n_calc
    if n <= 0:
        raise InputError('匝比必须为正数')

    vor = n * (vout + vf)                     # 反射电压（折算到初级）
    d_min_vbus = vor / (vin_min + vor)        # VINmin 处 = 最大占空比
    d_max_vbus = vor / (vin_max + vor)        # VINmax 处 = 最小占空比

    # ---- 初级电流 -----------------------------------------------------
    pout = vout * iout
    pin = pout / eta
    iin = pin / vin_min                       # 母线平均电流（VINmin 最恶劣）
    ipri_avg = iin / d_min_vbus               # 导通期间初级平均电流

    d_i_target = k * ipri_avg                 # 初级峰峰纹波（按 K 选定的目标值）

    # ---- 初级电感 -----------------------------------------------------
    lp_calc = vin_min * d_min_vbus / (d_i_target * fsw_hz)
    lp = lp_h if lp_h else lp_calc
    if lp <= 0:
        raise InputError('初级电感必须为正数')

    # 用电感**实际值**重新校核纹波与峰值（图上给了实际 Lp 时以实际值为准）
    d_i = vin_min * d_min_vbus / (lp * fsw_hz)
    k_actual = d_i / ipri_avg
    ipri_pk = ipri_avg + d_i / 2.0
    ipri_valley = ipri_avg - d_i / 2.0
    ipri_rms = math.sqrt(d_min_vbus) * math.sqrt(ipri_avg ** 2 + d_i ** 2 / 12.0)

    # ---- 漏感与 RCD 钳位 ----------------------------------------------
    lk = lk_h if lk_h else lp * lk_percent / 100.0
    vclamp = clamp_ratio * vor                # 钳位电压目标值
    if vclamp <= vor:
        raise InputError('钳位电压必须大于反射电压 VOR=%s V' % fmt(vor))
    # RCD 钳位损耗：漏感能量大部分泄放掉，按钳位电压修正
    p_clamp = 0.5 * lk * ipri_pk ** 2 * fsw_hz * vclamp / (vclamp - vor)
    r_clamp = 2.0 * vclamp * (vclamp - vor) / (lk * ipri_pk ** 2 * fsw_hz)
    # 钳位电容按允许纹波 10% 取
    c_clamp = 1.0 / (0.1 * r_clamp * fsw_hz)

    # ---- 器件应力 -----------------------------------------------------
    vds_peak = vin_max + vclamp
    vds_rating = vds_peak * vds_margin

    isec_pk = n * ipri_pk
    isec_rms = n * ipri_rms
    vr_diode = vout + vin_max / n
    vr_rating = vr_diode * vrr_margin

    # ---- 输出电容 -----------------------------------------------------
    dv = dvout if dvout is not None else vout * 0.01
    c_out = iout * d_min_vbus / (fsw_hz * dv)   # 导通期间由 Cout 供电
    i_sec_ripple = isec_pk - iout
    cout_rms = math.sqrt(max(isec_rms ** 2 - iout ** 2, 0.0))

    # ---- 母线电容 -----------------------------------------------------
    cbus_ripple = pin / (vin_min * 2.0 * line_hz * (dvin_ratio * vin_min))
    result = {
        'topology': 'flyback',
        'turns_ratio': n,
        'turns_ratio_calc': n_calc,
        'reflected_voltage': vor,
        'duty_max': d_min_vbus,
        'duty_min': d_max_vbus,
        'pin': pin,
        'iin_avg': iin,
        'ipri_avg': ipri_avg,
        'd_ipri': d_i,
        'ripple_ratio': k_actual,
        'ipri_pk': ipri_pk,
        'ipri_valley': ipri_valley,
        'ipri_rms': ipri_rms,
        'lp_calc_h': lp_calc,
        'lp_used_h': lp,
        'lp_from_datasheet': lp_h is not None,
        'ccm': ipri_valley > 0,
        'lk_h': lk,
        'lk_from_datasheet': lk_h is not None,
        'lk_percent': lk_percent,
        'vclamp': vclamp,
        'vclamp_note': '相对 VIN(max) 的钳位增量 Vsn；绝对钳位点 = VIN(max)+Vsn',
        'r_clamp_ohm': r_clamp,
        'c_clamp_f': c_clamp,
        'p_clamp': p_clamp,
        'p_clamp_rated': p_clamp * 2.0,
        'vds_peak': vds_peak,
        'vds_rating_min': vds_rating,
        'vds_margin': vds_margin,
        'isec_pk': isec_pk,
        'isec_rms': isec_rms,
        'vr_diode': vr_diode,
        'vr_rating_min': vr_rating,
        'if_diode_avg': iout,
        'cout_min_f': c_out,
        'cout_rms': cout_rms,
        'esr_max_ohm': dv / isec_pk,          # ESR 附加纹波不得超过 dv
        'dvout_target': dv,
        'cbus_ripple_f': cbus_ripple,
        'cbus_rule_f': pout * 2.5e-6,         # 2~3 µF/W 规则法，取 2.5
        'dvin_ratio': dvin_ratio,
        'line_hz': line_hz,
        'eta': eta,
    }
    cbus_rule = pout * 2.5e-6          # 2~3 µF/W 规则法，取中间值 2.5
    choices = [cbus_ripple, cbus_rule]
    if holdup_s:
        vbus_min_keep = vin_min * 0.75       # 保持时间内允许跌到 75% 母线
        c_hold = 2.0 * pout * holdup_s / (eta * (vin_min ** 2 - vbus_min_keep ** 2))
        result['holdup_s'] = holdup_s
        result['vbus_keep'] = vbus_min_keep
        result['cbus_holdup_f'] = c_hold
        choices.append(c_hold)
    result['cbus_min_f'] = max(choices)
    return result


def make_basis(**kw):
    """口径自证对象：只收录本次真正影响数值的取点与降额系数（--json 用）。"""
    order = ('duty_at', 'vin_used', 'buck_duty_at', 'buck_vin_used',
             'cap_voltage_derating', 'grade', 'ceramic_bias_derating',
             'tj_limit', 'tj_max')
    return dict((key, kw[key]) for key in order if key in kw)


# 电容额定电压降额：施加电压（DC+峰值纹波）占额定的上限。
#   13-derating：陶瓷 CKR/CDR ≤0.60（即 ≥1.67×），NASA T4 / ECSS T6-36 取严。
#   工业级缺省 0.60；消费级退回旧口径 1.5×（=1/1.5=0.667，标准消费级上限 0.70）。
CAP_VOLTAGE_DERATING = {'industrial': 0.60, 'consumer': 1.0 / 1.5}
CAP_GRADE_DEFAULT = 'industrial'

# 陶瓷直流偏压降额缺省：缺偏压曲线时有效容值按标称的 20% 计（即掉 80%，SLUP432 p.13）。
CERAMIC_BIAS_DERATING_DEFAULT = 0.80

# 常用陶瓷电容耐压档位（选型建议用，不参与判定）
CAP_VOLTAGE_CLASSES = (6.3, 10.0, 16.0, 25.0, 35.0, 50.0, 63.0, 100.0,
                       160.0, 200.0, 250.0, 450.0, 630.0)


def next_cap_voltage(v_required):
    """给出 ≥ 要求值的最近常用耐压档位；超最大档时返回原值。"""
    for step in CAP_VOLTAGE_CLASSES:
        if step >= v_required - 1e-9:
            return step
    return v_required


def cin_design(vin, vout, iout, fsw_hz, ripple_pp_mv=75.0, duty=None, eta=0.9,
               vin_min=None, vin_max=None, grade=CAP_GRADE_DEFAULT,
               bias_derating=CERAMIC_BIAS_DERATING_DEFAULT):
    """输入陶瓷电容。TI SLTA055 §1.1 Eq(1)；D 取 **VIN(min)**（01-dcdc §1）。

    原文 Eq(1) 排版为 CMIN = IOUT·dc·(1−dc)·1000 / (fSW[kHz]·VP(max))，其算例（10A/0.3/333kHz/
    75mVpp → 84µF）只有在 VP(max) 取 **V** 时成立；这里把 VP(max) 换成 mV，系数相应改成 1e6，
    两种写法结果完全相同：84.08 µF。

    D 的取点（本脚本口径变更的核心，改回 VIN(max) 会低估 20~35%）：
        D = VOUT/(VIN(min)·η)。D(1−D) 在 D=0.5 处最大，而 Buck 的 D 在 VIN(min) 最大。
        给了 vin_min 就按它算 D（推荐）；只给 vin 则该单点就是取点（旧接口，输出会给告警）。
        vin_max 只用于两件事：①耐压按最高施加电压核算；②若输入范围跨 D=0.5
        （VIN = VOUT/(0.5·η) 处 D(1−D)=0.25 最大），给出该点（更严）的参考容值——
        判据本身仍按卡片取 VIN(min)，跨点从严须卡片先改口径。

    参数：
        vin           单一输入电压（旧接口：既是取点也是施加电压）
        vin_min       最小输入电压 → 输入电容的 D 取这一点
        vin_max       最大输入电压 → 耐压核算用最高施加电压 + 是否跨 D=0.5
        grade         'industrial'（缺省，≤0.60×额定）/ 'consumer'（退回 1.5×）
        bias_derating 陶瓷直流偏压降额，缺省 0.80（掉 80% ⇒ 标称需 ÷0.20）
    """
    if vout <= 0 or iout <= 0 or fsw_hz <= 0:
        raise InputError('VOUT/IOUT/fSW 必须为正数')
    if ripple_pp_mv <= 0:
        raise InputError('VPmax 必须为正数')
    if grade not in CAP_VOLTAGE_DERATING:
        raise InputError('grade 只能是 %s（实际 %r）'
                         % ('/'.join(sorted(CAP_VOLTAGE_DERATING)), grade))
    if not (0.0 <= bias_derating < 1.0):
        raise InputError('陶瓷偏压降额应在 0~1 之间（0.80 = 有效容值只剩 20%%）')

    # ---- D 的取点：VIN(min) 优先（卡片口径），其次单点 VIN，最后显式 --duty
    if duty is not None:
        point = vin if vin is not None else vin_min
        duty_at = 'explicit'
    elif vin_min is not None:
        point = vin_min
        duty_at = 'vin_min'
    elif vin is not None:
        point = vin
        duty_at = 'vin'
    else:
        raise InputError('cin 需要 vin 或 vin_min 之一')
    if point is None or point <= 0:
        raise InputError('VIN 必须为正数')

    d = duty if duty is not None else vout / (point * eta)
    if not (0 < d < 1):
        raise InputError('占空比 %.3f 越界' % d)

    fsw_khz = fsw_hz / 1000.0

    def _c_uf(dd):
        return iout * dd * (1 - dd) * 1e6 / (fsw_khz * ripple_pp_mv)

    c_uf = _c_uf(d)
    i_rms = iout * math.sqrt(d * (1 - d))

    # ---- 耐压：施加电压取范围内最高点（DC；纹波峰值另算一条更严的参考）
    applied = [v for v in (vin, vin_min, vin_max) if v is not None]
    v_applied = max(applied)
    frac = CAP_VOLTAGE_DERATING[grade]
    vrating_min = v_applied / frac
    v_ripple_peak = v_applied + ripple_pp_mv / 1000.0 / 2.0

    # ---- 范围跨 D=0.5 时，D(1−D) 的最坏点不在 VIN(min)，另给一条更严的参考
    worst = None
    if vin_min is not None and vin_max is not None and vin_max >= vin_min:
        v_at_d05 = vout / (0.5 * eta)
        if vin_min < v_at_d05 < vin_max:
            worst = {
                'vin_at_d05': v_at_d05,
                'duty': 0.5,
                'cin_min_uf': _c_uf(0.5),
                'note': '范围跨 D=0.5（VIN=%s V 处 D(1−D)=0.25 最大）：该点需 %s µF，'
                        '仅作参考；判据仍按卡片取 VIN(min)'
                        % (fmt(v_at_d05), fmt(_c_uf(0.5))),
            }

    notes = []
    if duty_at == 'vin':
        notes.append('只给了单点 VIN=%s V：输入电容的 D 必须取 VIN(min)，'
                     '请用 --vin-min 重算，否则会低估 20~35%%' % fmt(point))

    return {
        'topology': 'cin',
        'duty': d,
        'duty_at': duty_at,
        'vin_used': point,
        'cin_min_uf': c_uf,
        'cin_rms': i_rms,
        'vpp_mv': ripple_pp_mv,
        'vrating_applied': v_applied,
        'vrating_min': vrating_min,
        'vrating_min_with_ripple': v_ripple_peak / frac,
        'vrating_class': next_cap_voltage(vrating_min),
        'vrating_recommended': max(v_applied * 2.0, vrating_min),
        'grade': grade,
        'cap_voltage_derating': frac,
        'ceramic_bias_derating': bias_derating,
        # 陶瓷直流偏压降额：有效容值只按标称的 (1−derating) 计，反推需要的标称值
        'cin_nominal_uf_at_bias_derate': c_uf / (1.0 - bias_derating),
        'worst_point': worst,
        'notes': notes,
        'basis': make_basis(duty_at=duty_at, vin_used=point,
                            cap_voltage_derating=frac, grade=grade,
                            ceramic_bias_derating=bias_derating),
        'note': '容值按工作电压下有效值判定；X5R/X7R 直流偏压缺曲线时占位 −80%',
    }



def cout_design(vin, vout, iout, fsw_hz, ripple_ratio=0.3, dvout=None,
                esr_ohm=None, dio=None, vos=None, eta=0.9, l_h=None):
    """输出电容。TI SLVA477C Eq.12/13/14 + SLTA055。

    口径：ΔIL 在 **VIN(max)** 处最大，所以本函数传进来的 vin 应当是 VIN(max)；
    纹波式与过冲式两式取大（01-dcdc §1）。
    """
    if vin <= 0 or vout <= 0 or iout <= 0 or fsw_hz <= 0:
        raise InputError('VIN/VOUT/IOUT/fSW 必须为正数')
    d = vout / (vin * eta)
    if not (0 < d < 1):
        raise InputError('占空比 %.3f 越界' % d)

    d_il = ripple_ratio * iout
    dv = dvout if dvout is not None else vout * 0.01   # 默认 1% VOUT

    c_min_f = d_il / (8.0 * fsw_hz * dv)               # Eq.12
    result = {
        'topology': 'cout',
        'duty': d,
        'd_il': d_il,
        'dvout_target': dv,
        'cout_min_uf': c_min_f * 1e6,
        'cout_rms': d_il / math.sqrt(12.0),
        'basis': make_basis(duty_at='vin_max', vin_used=vin,
                            ceramic_bias_derating=CERAMIC_BIAS_DERATING_DEFAULT),
    }
    if esr_ohm is not None:
        result['esr_ohm'] = esr_ohm
        result['dv_esr'] = esr_ohm * d_il               # Eq.13
        result['dv_total'] = dv + esr_ohm * d_il
    if dio is not None and vos is not None:
        if l_h is None:
            # 没有电感时用纹波反推 L
            l_h = (vin - vout) * d / (d_il * fsw_hz)
            result['l_derived_h'] = l_h
        c_os = dio ** 2 * l_h / (2.0 * vout * vos)      # Eq.14
        result['dio'] = dio
        result['vos'] = vos
        result['cout_os_uf'] = c_os * 1e6
        result['cout_recommended_uf'] = max(c_min_f, c_os) * 1e6
    return result


def divider_design(vout, vfb, ifb_a, r2_ohm=None):
    """反馈分压。TI SLVA477C Eq.9~11：IR1/2 >= 100 x IFB。"""
    if vout <= 0 or vfb <= 0:
        raise InputError('VOUT 与 VFB 必须为正数')
    if vout <= vfb:
        raise InputError('VOUT(%.3f) 必须大于 VFB(%.3f)' % (vout, vfb))
    i_div_min = 100.0 * ifb_a
    i_div = i_div_min if r2_ohm is None else vfb / r2_ohm
    if i_div <= 0:
        raise InputError('分压电流必须为正')

    r2 = vfb / i_div
    r1 = r2 * (vout / vfb - 1.0)
    return {
        'i_div_min': i_div_min,
        'i_div': i_div,
        'r2_ohm': r2,
        'r1_ohm': r1,
        'vout_actual': vfb * (1 + r1 / r2),
        'p_div': vout ** 2 / (r1 + r2),
        'warn': '分压电流低于 100xIFB 时会引入 >1% 误差' if i_div < i_div_min else None,
    }


# ---------------------------------------------------------------- 外围电路与热（LDO / 晶振 / I2C / ESR）

# LDO 结温判据（13-derating 工业级）：Tj ≤ min(0.8·Tj(max), 110°C)，**两个上限取低**。
#   只看 0.8·Tj(max) 时 150°C 器件会给出 120°C，比 110°C 硬顶松 10°C，故必须双读。
#   超过判据线即 FAIL（不再有 WARN 档）；超过 Tj(max) 另标注"超 Tj(max)"。
LDO_TJ_MAX_DEFAULT = 125.0
LDO_TJ_FRACTION = 0.8
LDO_TJ_ABS_MAX = 110.0

# PCB 铜箔散热的两点经验拟合（SOT-223 / DPAK 类封装的实测区间）：
#   裸封装 θja ≈ 100 ℃/W；双面各 1 in²（6.45 cm²）2oz 铜 ≈ 50 ℃/W
# 两点之间线性内插，只用来估算“大概要多大的铜箔”，
# 最终仍以数据手册的 θja–铜箔面积曲线为准。
COPPER_FIT = ((0.0, 100.0), (6.45, 50.0))
COPPER_THETA_MIN = 15.0        # 面积再大也压不下去，只能换封装/加散热片/降额

# I2C 模式上限（NXP UM10204）：速率 kHz、上升时间 ns、总线电容 pF
I2C_MODES = {
    'std': (100.0, 1000.0, 400.0),
    'fast': (400.0, 300.0, 400.0),
    'fm+': (1000.0, 120.0, 550.0),
}

E24_SERIES = (
    1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0,
    3.3, 3.6, 3.9, 4.3, 4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.2, 9.1,
)

# 浮点比较容差：ns/pF 级来回换算（如 300ns → 3e-7s → 300.00000000000006ns）
_REL_EPS = 1e-9


def exceeds(value, limit):
    """value 是否真的超过 limit（带相对容差，避免单位换算的浮点毛刺误判）。"""
    return value > limit * (1.0 + _REL_EPS) + abs(limit) * _REL_EPS


def theta_ja_for_area(area_cm2):
    """按铜箔面积估算 θja（℃/W），仅用于“需要多大铜箔”的量级估算。"""
    if area_cm2 <= COPPER_FIT[0][0]:
        return COPPER_FIT[0][1]
    (a0, t0), (a1, t1) = COPPER_FIT
    slope = (t1 - t0) / (a1 - a0)
    return max(t0 + slope * (area_cm2 - a0), COPPER_THETA_MIN)


def area_for_theta(theta):
    """反解达到 θja 需要的铜箔面积（cm²，双面合计）；达不到时返回 None。"""
    (a0, t0), (a1, t1) = COPPER_FIT
    if theta >= t0 - 1e-9:
        return 0.0
    if theta < COPPER_THETA_MIN:
        return None
    return a0 + (theta - t0) * (a1 - a0) / (t1 - t0)


def _limit_copper_note(limit, rth_limit, area_limit):
    """判据线 limit = min(0.8·Tjmax, 110°C) 一侧所需铜箔的说明（与 Tj(max) 硬上限分开）。"""
    if rth_limit <= 0:
        return ('Ta 本身已超过判据线 limit=%s ℃，加铜箔无解，必须先降 Ta（风道/密封）'
                '或降 VIN/IOUT' % fmt(limit))
    if area_limit is None:
        return ('按判据线 limit=%s ℃ 需 Rθja≤%s ℃/W，铺满散热铜皮也压不到'
                '（下限约 %s ℃/W），必须换更大封装、加散热片或降 VIN/IOUT'
                % (fmt(limit), fmt(rth_limit), fmt(COPPER_THETA_MIN)))
    if area_limit <= 0.0:
        return ('按判据线 limit=%s ℃ 也只需裸封装（允许 %s ℃/W）'
                % (fmt(limit), fmt(rth_limit, 2)))
    return ('按判据线 limit=%s ℃ 需 Rθja≤%s ℃/W → 约 %s cm² 散热铜箔（双面合计），'
            '比 Tj(max) 口径更严' % (fmt(limit), fmt(rth_limit), fmt(area_limit, 2)))


def e24_between(low_ohm, high_ohm, limit=8):
    """区间 [low, high] 内可选的 E24 电阻值（Ω）。"""
    if low_ohm > high_ohm:
        return []
    values = []
    for decade in range(-1, 8):
        scale = 10.0 ** decade
        for entry in E24_SERIES:
            value = entry * scale
            if value < low_ohm:
                continue
            if value > high_ohm:
                break
            values.append(value)
            if len(values) >= limit:
                return values
    return values


def ldo_design(vin, vout, iout, ta, rth_ja, rth_jc=None, tc=None, power=None,
               tj_max=LDO_TJ_MAX_DEFAULT, tj_abs_max=LDO_TJ_ABS_MAX):
    """LDO 线性稳压器：功耗、结温、所需热阻/铜箔、效率。

    公式：P = (Vin − Vout)·Iout；Tj = Ta + P·Rθja；η = Vout/Vin。
    判据（13-derating 工业级，01/03 卡同口径）：
        limit = min(0.8·Tj(max), 110°C)       ← 两个上限取低
        Tj ≤ limit                 → OK
        limit < Tj ≤ Tj(max)       → FAIL（110°C 硬顶，越线就是越线，不再是 WARN）
        Tj > Tj(max)               → FAIL，并标注"超 Tj(max)"
    单位：V/A/℃/℃·W⁻¹。
    """
    if vin <= 0 or iout <= 0:
        raise InputError('VIN 与 IOUT 必须为正数')
    if not (vin > vout > 0):
        raise InputError(
            'LDO 要求 VIN > VOUT > 0（实际 VIN=%s V, VOUT=%s V）'
            % (fmt(vin), fmt(vout)))
    if rth_ja <= 0:
        raise InputError('Rθja 必须为正数（℃/W）')
    if not (0 < ta < 200):
        raise InputError('环境温度 Ta 应在 0~200 ℃（实际 %s）' % fmt(ta))
    if tj_max <= 0:
        raise InputError('Tj(max) 必须为正数')
    if tj_abs_max <= 0:
        raise InputError('Tj 绝对上限（110°C 档）必须为正数')

    p_diss = (vin - vout) * iout if power is None else float(power)
    if p_diss < 0:
        raise InputError('耗散功率不能为负；VIN>VOUT 时 P=(VIN−VOUT)·IOUT 必为正')

    tj = ta + p_diss * rth_ja
    limit_frac = LDO_TJ_FRACTION * tj_max          # 0.8·Tj(max)
    limit = min(limit_frac, tj_abs_max)            # 双读取低，本次判据线
    limit_binding = '0.8·Tj(max)' if limit_frac <= tj_abs_max else '110°C 硬顶'
    margin = tj_max - tj
    margin_limit = limit - tj
    # 浮点毛刺归零（Tj 恰好落在判据线上时 110.00000000000001−110 = −1.4e−14 → 打印 "-0"）
    if abs(margin) < 1e-9:
        margin = 0.0
    if abs(margin_limit) < 1e-9:
        margin_limit = 0.0
    efficiency = vout * iout / (vin * iout)

    if p_diss > 0:
        rth_allow = (tj_max - ta) / p_diss        # 满足 Tj(max) 硬上限的最大 θja
        rth_warn = (limit_frac - ta) / p_diss     # 旧 WARN 线（0.8·Tjmax），保留供历史比对
        rth_limit = (limit - ta) / p_diss         # 满足判据线 limit 的最大 θja
    else:
        rth_allow = float('inf')
        rth_warn = float('inf')
        rth_limit = float('inf')

    over_tj_max = exceeds(tj, tj_max)
    if over_tj_max or exceeds(tj, limit):
        verdict = 'FAIL'
    else:
        verdict = 'OK'

    result = {
        'topology': 'ldo',
        'vin': vin,
        'vout': vout,
        'iout': iout,
        'ta': ta,
        'rth_ja': rth_ja,
        'tj_max': tj_max,
        'tj_limit': limit,
        'tj_limit_from_frac': limit_frac,
        'tj_limit_abs': tj_abs_max,
        'tj_limit_binding': limit_binding,
        'warn_tj': limit_frac,                    # 兼容旧键：0.8·Tj(max) 线
        'p_diss': p_diss,
        'tj': tj,
        'margin': margin,
        'margin_to_limit': margin_limit,
        'margin_ratio': margin / tj_max,
        'efficiency': efficiency,
        'over_tj_max': over_tj_max,
        'verdict': verdict,
        'rth_ja_max': rth_allow,
        'rth_ja_warn': rth_warn,
        'rth_ja_limit': rth_limit,
        'p_max_at_ta': (tj_max - ta) / rth_ja,
        'p_max_at_ta_limit': (limit - ta) / rth_ja,
        'theta_min_copper': COPPER_THETA_MIN,
        'basis': make_basis(vin_used=vin, tj_limit=limit, tj_max=tj_max),
    }
    if over_tj_max:
        result.setdefault('notes', []).append(
            '超 Tj(max)：Tj=%s ℃ > Tj(max)=%s ℃，已越过器件绝对结温上限'
            % (fmt(tj), fmt(tj_max)))

    # 需要多大的铜箔：θja 靠 PCB 铜箔散热，按经验拟合反推面积
    if rth_allow == float('inf'):
        result['copper_area_cm2'] = 0.0
        result['copper_notes'] = ['耗散为 0，无需额外铜箔']
    else:
        area = area_for_theta(rth_allow)
        result['copper_area_cm2'] = area
        notes = []
        if area is None:
            notes.append(
                '即使铺满散热铜皮也压不到 θja≤%s ℃/W（下限约 %s ℃/W），'
                '必须换更大封装、加散热片或降低 VIN/IOUT'
                % (fmt(rth_allow), fmt(COPPER_THETA_MIN)))
        elif area <= 0.0:
            notes.append(
                '裸封装 θja 已满足（允许 %s ℃/W），无需额外散热铜箔'
                % fmt(rth_allow, 2))
        else:
            notes.append(
                '按 SOT-223/DPAK 类两点拟合，需约 %s cm² 散热铜箔（双面合计），'
                '以数据手册 θja–铜箔面积曲线为准' % fmt(area, 2))
        result['copper_notes'] = notes

    # 判据线（min(0.8·Tjmax, 110°C)）这一侧还差多少铜箔：与 Tj(max) 硬上限分开说
    if rth_limit == float('inf'):
        result['copper_area_cm2_for_limit'] = 0.0
    else:
        area_limit = area_for_theta(rth_limit) if rth_limit > 0 else None
        result['copper_area_cm2_for_limit'] = area_limit
        result['copper_notes'].append(_limit_copper_note(limit, rth_limit, area_limit))

    # 有 θjc + 壳温时，给出壳温路径的独立核算
    if rth_jc is not None and tc is not None:
        if rth_jc <= 0:
            raise InputError('Rθjc 必须为正数')
        tj_case = tc + p_diss * rth_jc
        result['rth_jc'] = rth_jc
        result['tc'] = tc
        result['tj_case'] = tj_case
        governing = max(tj, tj_case)
        result['tj_gov'] = governing
        result['margin_to_limit'] = limit - governing
        if exceeds(governing, tj_max):
            result['verdict'] = 'FAIL'
            result['over_tj_max'] = True
            result.setdefault('notes', []).append(
                '超 Tj(max)：壳温路径 Tj=%s ℃ > Tj(max)=%s ℃' % (fmt(governing), fmt(tj_max)))
        elif exceeds(governing, limit) and result['verdict'] == 'OK':
            result['verdict'] = 'FAIL'
        if abs(tj - tj_case) > 20.0:
            result.setdefault('notes', []).append(
                '环境路径 Tj=%s ℃ 与壳温路径 Tj=%s ℃ 相差 >20℃，'
                '检查 θja/θjc 取值与实测壳温' % (fmt(tj), fmt(tj_case)))
    else:
        result['tj_gov'] = tj

    return result


def buck_iout_max(vin_max, vout, inductor_h, fsw_hz, ilim, eta=0.9,
                  iout_nominal=None):
    """Buck 在 VIN(max) 处、该电感下能持续输出的实际最大电流。

    口径（与 buck 子命令一致）：
        D      = Vout / (Vin_max · η)
        ΔIL    = (Vin_max − Vout)·D / (L·fsw)
        Iout_max = ILIM − ΔIL/2
    """
    if not (vin_max > vout > 0):
        raise InputError(
            '要求 VIN(max) > VOUT > 0（实际 VINmax=%s, VOUT=%s）'
            % (fmt(vin_max), fmt(vout)))
    if inductor_h <= 0 or fsw_hz <= 0:
        raise InputError('电感量与 fSW 必须为正数')
    if ilim <= 0:
        raise InputError('ILIM 必须为正数')
    if iout_nominal is not None and iout_nominal <= 0:
        raise InputError('标称输出电流必须为正数')

    d = vout / (vin_max * eta)
    if d >= 1:
        raise InputError('占空比 %.3f ≥ 1，检查 VINmax/VOUT/效率' % d)

    d_il = (vin_max - vout) * d / (inductor_h * fsw_hz)
    iout_max = ilim - d_il / 2.0

    verdict = 'OK'
    notes = []
    if iout_max <= 0:
        verdict = 'FAIL'
        notes.append('ILIM≤ΔIL/2，VIN(max) 下无法带载，需减小电感或换更高 ILIM 的芯片')
    elif iout_nominal is not None and iout_max < iout_nominal:
        verdict = 'FAIL'
        notes.append(
            '实际只能输出 %s A，低于标称 %s A，需减小电感/提高 fSW/换更高 ILIM'
            % (fmt(iout_max), fmt(iout_nominal)))

    result = {
        'topology': 'buck_iout_max',
        'vin_max': vin_max,
        'vout': vout,
        'eta': eta,
        'duty': d,
        'l_used_h': inductor_h,
        'fsw_hz': fsw_hz,
        'ilim': ilim,
        'd_il': d_il,
        'iout_max': iout_max,
        'delta_vs_ilim': ilim - iout_max,
        'verdict': verdict,
        'notes': notes,
    }
    if iout_nominal is not None:
        result['iout_nominal'] = iout_nominal
        result['delta_vs_nominal'] = iout_nominal - iout_max
        result['iout_max_ratio'] = iout_max / iout_nominal
    return result


def crystal_design(cl_pf, c0_pf, esr_ohm, freq_hz, cs_pf=5.0, gm_ma_v=None,
                   irms_ma=None, dl_max_uw=None):
    """晶振外围：负载电容、gmcrit（负阻判据）、驱动电平。

    公式（公开应用笔记的通行口径）：
        C1 = C2 = 2·(CL − Cs)
        gmcrit = 4·ESR·(2πF)²·(C0+CL)²
        要求 gm ≥ 5·gmcrit（振荡裕量 5 倍）
        DL = I_rms²·ESR
    单位：pF / Ω / Hz；gm 用 mA/V（=mS）。
    """
    if freq_hz <= 0 or cl_pf <= 0 or esr_ohm <= 0:
        raise InputError('频率、负载电容 CL、ESR 必须为正数')
    if c0_pf < 0:
        raise InputError('C0 不能为负')
    if cs_pf < 0:
        raise InputError('PCB 杂散电容 Cs 不能为负')
    if cl_pf <= cs_pf:
        raise InputError(
            'CL(%s pF) 必须大于 PCB 杂散电容 Cs(%s pF)，否则 C1=C2=2(CL−Cs) 无解'
            % (fmt(cl_pf), fmt(cs_pf)))
    if gm_ma_v is not None and gm_ma_v <= 0:
        raise InputError('gm 必须为正数')
    if irms_ma is not None and irms_ma <= 0:
        raise InputError('晶振电流 Irms 必须为正数')

    c1_pf = 2.0 * (cl_pf - cs_pf)
    omega = 2.0 * math.pi * freq_hz
    cap_sum_f = (c0_pf + cl_pf) * 1e-12
    gmcrit = 4.0 * esr_ohm * omega ** 2 * cap_sum_f ** 2      # 西门子
    gm_required = 5.0 * gmcrit

    result = {
        'topology': 'crystal',
        'freq_hz': freq_hz,
        'cl_pf': cl_pf,
        'c0_pf': c0_pf,
        'cs_pf': cs_pf,
        'esr_ohm': esr_ohm,
        'c1_pf': c1_pf,
        'c2_pf': c1_pf,
        'gmcrit_ma_v': gmcrit * 1e3,
        'gm_required_ma_v': gm_required * 1e3,
        'gm_margin_factor': 5.0,
        'verdict': 'UNKNOWN',
        'notes': [],
    }

    if gm_ma_v is not None:
        gm = gm_ma_v * 1e-3
        ratio = gm / gmcrit
        result['gm_actual_ma_v'] = gm_ma_v
        result['gm_ratio'] = ratio
        result['verdict'] = 'OK' if ratio >= 5.0 else 'FAIL'
        if ratio < 5.0:
            result['notes'].append(
                'gm/gmcrit=%s < 5，起振裕量不足，需选更低 ESR 的晶振或更大 gm 的芯片'
                % fmt(ratio, 2))
    else:
        result['notes'].append('未给 gm：振荡器 gm 须 ≥ %s mA/V 才能满足 5 倍裕量'
                              % fmt(gm_required * 1e3))

    if irms_ma is not None:
        i_rms = irms_ma * 1e-3
        dl_w = i_rms ** 2 * esr_ohm
        result['irms_ma'] = irms_ma
        result['drive_level_w'] = dl_w
        result['drive_level_uw'] = dl_w * 1e6
        if dl_max_uw is not None:
            if dl_max_uw <= 0:
                raise InputError('晶振允许驱动电平必须为正数（µW）')
            dl_max_w = dl_max_uw * 1e-6
            result['drive_level_max_uw'] = dl_max_uw
            if dl_w > dl_max_w:
                result['verdict'] = 'FAIL'
                result['notes'].append(
                    '驱动电平 %s µW 超过晶振额定 %s µW'
                    % (fmt(dl_w * 1e6), fmt(dl_max_uw)))
            elif dl_w > 0.8 * dl_max_w and result['verdict'] == 'OK':
                result['verdict'] = 'WARN'
            elif result['verdict'] == 'UNKNOWN':
                # 没给 gm 所以负阻没核，但驱动电平这一项是过的
                result['verdict'] = 'OK'
    else:
        result['notes'].append('未给 Irms：驱动电平 DL=I_rms²·ESR 无法核算')

    return result


def i2c_design(vdd, tr_s, cb_f, vol, iol_a, mode='fast'):
    """I2C 上拉电阻取值窗口与模式合规性（NXP UM10204）。

        Rp(max) = tr / (0.8473·Cb)      tr 秒、Cb 法拉
        Rp(min) = (VDD − VOL) / IOL
    另按模式校验 tr 与 Cb 是否超过上限（超限直接 FAIL）。
    """
    if vdd <= 0:
        raise InputError('VDD 必须为正数')
    if not (vdd > vol >= 0):
        raise InputError('要求 VDD > VOL ≥ 0（实际 VDD=%s, VOL=%s）'
                         % (fmt(vdd), fmt(vol)))
    if tr_s <= 0:
        raise InputError('上升时间 tr 必须为正数')
    if cb_f <= 0:
        raise InputError('总线电容 Cb 必须为正数')
    if iol_a <= 0:
        raise InputError('IOL 必须为正数')
    if mode not in I2C_MODES:
        raise InputError('mode 只支持 %s' % ', '.join(sorted(I2C_MODES)))

    speed_khz, tr_max_ns, cb_max_pf = I2C_MODES[mode]
    rp_max = tr_s / (0.8473 * cb_f)
    rp_min = (vdd - vol) / iol_a
    tr_ns = tr_s * 1e9
    cb_pf = cb_f * 1e12

    notes = []
    verdict = 'OK'
    if exceeds(tr_ns, tr_max_ns):
        verdict = 'FAIL'
        notes.append('%s 模式 tr 上限 %s ns，实际 %s ns，需减小上拉或总线电容'
                     % (mode, fmt(tr_max_ns), fmt(tr_ns)))
    if exceeds(cb_pf, cb_max_pf):
        verdict = 'FAIL'
        notes.append('%s 模式总线电容上限 %s pF，实际 %s pF，需减小 Cb 或降低速率'
                     % (mode, fmt(cb_max_pf), fmt(cb_pf)))
    if exceeds(rp_min, rp_max):
        verdict = 'FAIL'
        notes.append(
            '下界 %s Ω > 上界 %s Ω，窗口为空：需减小 Cb、加大 IOL 或缩短 tr'
            % (fmt(rp_min), fmt(rp_max)))

    if rp_min <= rp_max:
        lo, hi = rp_min, rp_max
        geometric = math.sqrt(rp_min * rp_max)
        choices = e24_between(lo, hi)
        recommended = None
        if choices:
            recommended = min(choices, key=lambda value: abs(math.log(value / geometric)))
        else:
            notes.append('区间内没有 E24 标称值，只能选最接近的档位并复核')
        if hi / lo < 2.0:
            if verdict == 'OK':
                verdict = 'WARN'
            notes.append('取值窗口只有 %.2f 倍，上拉要贴近中点并复核最坏总线电容' % (hi / lo))
    else:
        lo, hi = rp_max, rp_min
        geometric = None
        choices = []
        recommended = None

    if exceeds(tr_ns, 0.8 * tr_max_ns) and not exceeds(tr_ns, tr_max_ns) and verdict == 'OK':
        verdict = 'WARN'
        notes.append('tr=%s ns 已到 %s 模式上限的 80%% 以上，总线电容一端偏差就会超限'
                     % (fmt(tr_ns), mode))

    return {
        'topology': 'i2c',
        'mode': mode,
        'speed_max_khz': speed_khz,
        'tr_max_ns': tr_max_ns,
        'cb_max_pf': cb_max_pf,
        'vdd': vdd,
        'vol': vol,
        'iol_ma': iol_a * 1e3,
        'tr_ns': tr_ns,
        'cb_pf': cb_pf,
        'rp_max_ohm': rp_max,
        'rp_min_ohm': rp_min,
        'rp_range_lo_ohm': lo,
        'rp_range_hi_ohm': hi,
        'rp_geometric_ohm': geometric,
        'rp_e24_options_ohm': choices,
        'rp_recommended_ohm': recommended,
        'verdict': verdict,
        'notes': notes,
    }


def esr_window(vin, vout, iout, fsw_hz, dvout, esr_ohm, inductor_h=None,
               ripple_ratio=0.3, cout_f=None, eta=0.9):
    """已知输出电容组合时，用实际 ESR 核算输出纹波是否满足。

        ΔIL      = (Vin−Vout)·D/(L·fsw)，D=Vout/(Vin·η)；没给 L 时退化为 ripple_ratio·Iout
        ΔV_esr   = ESR·ΔIL
        ΔV_cap   = ΔIL/(8·fsw·Cout)（给了 Cout 才计）
        ΔV_total = ΔV_esr + ΔV_cap
    判据：ΔV_total > ΔVout → FAIL；仅 ESR 分量 > 50% 预算 → WARN。
    """
    if vin <= 0 or vout <= 0 or iout <= 0 or fsw_hz <= 0:
        raise InputError('VIN/VOUT/IOUT/fSW 必须为正数')
    if not (vin > vout > 0):
        raise InputError('buck 口径要求 VIN > VOUT > 0（实际 VIN=%s, VOUT=%s）'
                         % (fmt(vin), fmt(vout)))
    if dvout <= 0:
        raise InputError('允许输出纹波 ΔVout 必须为正数')
    if esr_ohm < 0:
        raise InputError('ESR 不能为负')
    if inductor_h is not None and inductor_h <= 0:
        raise InputError('电感量必须为正数')
    if cout_f is not None and cout_f <= 0:
        raise InputError('输出电容必须为正数')
    if not (0.05 <= ripple_ratio <= 1.0):
        raise InputError('纹波比应在 0.05~1.0 之间（常用 0.2~0.4）')

    d = vout / (vin * eta)
    if not (0 < d < 1):
        raise InputError('占空比 %.3f 越界，检查 VIN/VOUT/效率' % d)

    if inductor_h is not None:
        d_il = (vin - vout) * d / (inductor_h * fsw_hz)
        source = 'l'
    else:
        d_il = ripple_ratio * iout
        source = 'ripple_ratio'

    dv_esr = esr_ohm * d_il
    dv_total = dv_esr
    result = {
        'topology': 'esr_window',
        'duty': d,
        'd_il': d_il,
        'd_il_source': source,
        'dvout_target': dvout,
        'esr_ohm': esr_ohm,
        'dv_esr': dv_esr,
        'dv_total': dv_total,
        'esr_max_ohm': dvout / d_il if d_il > 0 else float('inf'),
        'verdict': 'OK',
        'notes': [],
    }
    if cout_f is not None:
        dv_cap = d_il / (8.0 * fsw_hz * cout_f)
        result['cout_f'] = cout_f
        result['dv_cap'] = dv_cap
        result['dv_total'] = dv_esr + dv_cap

    margin = dvout - result['dv_total']
    result['margin'] = margin
    if result['dv_total'] > dvout:
        result['verdict'] = 'FAIL'
        result['notes'].append(
            '总纹波 %s V 超过目标 %s V，需降低 ESR 或加大 Cout'
            % (fmt(result['dv_total'], 4), fmt(dvout, 4)))
    elif dv_esr > 0.5 * dvout:
        result['verdict'] = 'WARN'
        result['notes'].append('ESR 分量已占预算 50% 以上，容值裕量会被吃掉')
    if cout_f is None:
        result['notes'].append('未给 Cout：只核对了 ESR 分量，容性分量需另行核算')
    if inductor_h is None:
        result['notes'].append('未给电感：ΔIL 用纹波比 %s 估算' % fmt(ripple_ratio))
    return result


# ---------------------------------------------------------------- 输出

def _print_buck(r):
    print('【Buck 功率级】')
    print('  占空比 D = %s  (VINmax 处)' % fmt(r['duty'], 4))
    print('  推荐电感 L = %s µH  (按 VINtyp=%s V 反算)' % (
        fmt(r['l_calc_h'] * 1e6), fmt(r['vin_typ'])))
    if r['l_from_datasheet']:
        print('  图上实际 %s µH，以下按实际值计算' % fmt(r['l_used_h'] * 1e6))
    print('  纹波电流 ΔIL = %s A  (在 VINmax 下校核，纹波比 %s)' % (
        fmt(r['d_il']), fmt(r['ripple_ratio'])))
    print('  电感峰值 IL,pk = %s A，谷值 %s A，RMS %s A' % (
        fmt(r['il_pk']), fmt(r['il_valley']), fmt(r['il_rms'])))
    print('  饱和电流要求：Isat ≥ %s A（IL,pk×1.2）' % fmt(r['isat_min_1p2']))
    if 'ilim' in r:
        print('  芯片限流 ILIM = %s A → 该芯片可输出 %s A；Isat 建议 > %s A' % (
            fmt(r['ilim']), fmt(r['iout_max_ic']), fmt(r['ilim'])))
    print('  DCM 判定：%s' % ('CCM（谷值>0）' if r['ccm'] else '⚠️ 轻载进入 DCM，纹波公式需修正'))


def _print_boost(r):
    print('【Boost 功率级】')
    print('  占空比 D = %s  (VINmin 处)' % fmt(r['duty'], 4))
    print('  电感平均电流 IIN = %s A，纹波 ΔIL = %s A（比 %s）' % (
        fmt(r['i_in_avg']), fmt(r['d_il']), fmt(r['ripple_ratio'])))
    print('  推荐电感 L = %s µH  (按 VINtyp=%s V 反算)' % (
        fmt(r['l_calc_h'] * 1e6), fmt(r['vin_typ'])))
    if r['l_from_datasheet']:
        print('  图上实际 %s µH，以下按实际值计算' % fmt(r['l_used_h'] * 1e6))
    print('  开关/电感峰值 ISW(max) = %s A，RMS %s A' % (fmt(r['il_pk']), fmt(r['il_rms'])))
    print('  饱和电流要求：Isat ≥ %s A' % fmt(r['isat_min_1p2']))
    print('  输出二极管平均电流 = %s A' % fmt(r['diode_if']))
    print('  RHPZ = %s Hz → 环路带宽上限 %s Hz' % (fmt(r['rhpz_hz'], 0), fmt(r['bw_max_hz'], 0)))
    if 'ilim' in r:
        print('  芯片限流 ILIM = %s A → 可输出 %s A；Isat 建议 > %s A' % (
            fmt(r['ilim']), fmt(r['iout_max_ic']), fmt(r['ilim'])))


def _print_flyback(r):
    print('【Flyback 功率级】')
    print('  匝比 N = %s : 1  （伏秒平衡反算 %s）%s' % (
        fmt(r['turns_ratio'], 4), fmt(r['turns_ratio_calc'], 4),
        '' if r['turns_ratio'] == r['turns_ratio_calc'] else ' ← 图上实际值'))
    print('  反射电压 VOR = %s V，占空比 D = %s（VINmin）~ %s（VINmax）' % (
        fmt(r['reflected_voltage']), fmt(r['duty_max'], 4), fmt(r['duty_min'], 4)))
    print('  输入功率 %s W，母线平均电流 %s A，初级平均电流 %s A' % (
        fmt(r['pin']), fmt(r['iin_avg']), fmt(r['ipri_avg'])))
    print('  初级电感 Lp = %s µH  （推荐值）' % fmt(r['lp_calc_h'] * 1e6))
    if r['lp_from_datasheet']:
        print('  图上实际 %s µH，以下按实际值计算' % fmt(r['lp_used_h'] * 1e6))
    print('  初级纹波 ΔI = %s A（比 %s），峰值 %s A，谷值 %s A，RMS %s A' % (
        fmt(r['d_ipri']), fmt(r['ripple_ratio']), fmt(r['ipri_pk']),
        fmt(r['ipri_valley']), fmt(r['ipri_rms'])))
    print('  工作模式：%s' % ('CCM（谷值>0）' if r['ccm'] else 'DCM / BCM（谷值≤0）'))
    if not r['ccm']:
        print('  ⚠️ DCM 下 Ipri_avg=Iin/D 不再成立，上列初级电流与 Lp 只作量级参考，需按 DCM 公式重算')
    print('  变压器饱和电流要求：Isat ≥ %s A（Ipri,pk×1.2）' % fmt(r['ipri_pk'] * 1.2))
    print('')
    print('  【器件应力】')
    print('  MOSFET Vds 峰值 = %s V（VINmax + Vsn）→ 额定 ≥ %s V（含 %.2f 倍余量）' % (
        fmt(r['vds_peak']), fmt(r['vds_rating_min']), r['vds_margin']))
    print('  副边整流管 Vr = %s V，If(pk) = %s A，If(avg) = %s A，RMS %s A → 额定 ≥ %s V' % (
        fmt(r['vr_diode']), fmt(r['isec_pk']), fmt(r['if_diode_avg']),
        fmt(r['isec_rms']), fmt(r['vr_rating_min'])))
    print('')
    print('  【RCD 钳位】')
    print('  漏感 Lk = %s µH（%s）' % (
        fmt(r['lk_h'] * 1e6),
        '取规格书实测值' if r['lk_from_datasheet'] else '按 Lp×%s%% 估算' % fmt(r['lk_percent'])))
    print('  钳位增量 Vsn = %s V（相对 VINmax）；绝对钳位点 = VINmax+Vsn = %s V' % (
        fmt(r['vclamp'], 4), fmt(r['vds_peak'], 4)))
    print('  R = %s kΩ（额定 ≥ %s W），C = %s nF，R 上损耗 %s W' % (
        fmt(r['r_clamp_ohm'] / 1e3), fmt(r['p_clamp_rated'], 2),
        fmt(r['c_clamp_f'] * 1e9), fmt(r['p_clamp'])))
    print('  ⚠️ 漏感必须取变压器规格书的实测值；缺省按 Lp×%s%% 只是占位估算（E4）' % fmt(r['lk_percent']))
    if r['lk_percent'] < 2.0:
        print('  🔴 错误：漏感占位取了 Lp×%s%%——Ridley p.3 已点名 1%% 规则「very flawed、可差一个数量级」，'
              '本技能要求缺规格书时占位 ≥5%%·Lp（见 cards/02-flyback.md §1 与 SKILL.md 硬约束 #9）' % fmt(r['lk_percent']))
    print('')
    print('  【电容】')
    print('  输出电容 Cout ≥ %s µF（允许纹波 %s V），RMS 纹波电流 %s A，ESR ≤ %s mΩ' % (
        fmt(r['cout_min_f'] * 1e6), fmt(r['dvout_target']), fmt(r['cout_rms']),
        fmt(r['esr_max_ohm'] * 1e3)))
    print('  母线电容 ≥ %s µF（纹波法 %s / 规则法 %s%s）' % (
        fmt(r['cbus_min_f'] * 1e6), fmt(r['cbus_ripple_f'] * 1e6),
        fmt(r['cbus_rule_f'] * 1e6),
        ' / 保持时间 %s' % fmt(r['cbus_holdup_f'] * 1e6) if 'cbus_holdup_f' in r else ''))
    if 'cbus_holdup_f' in r:
        print('  保持时间 %s ms，允许母线跌到 %s V' % (
            fmt(r['holdup_s'] * 1e3), fmt(r['vbus_keep'])))


def _print_cin(r):
    hint = {
        'vin_min': 'D 取 VIN(min)：D(1−D) 在 0.5 处最大，用 VIN(max) 会低估 20~35%',
        'vin': '⚠️ 单点 VIN 既是取点也是施加电压，见下方告警',
        'explicit': 'D 由 --duty 手工指定',
    }.get(r['duty_at'], r['duty_at'])
    print('【输入电容】')
    print('  D used = %s  (at VIN=%s V)   ← %s' % (
        fmt(r['duty'], 4), fmt(r['vin_used']), hint))
    print('  陶瓷最小容值（有效值）= %s µF  （允许纹波 %s mVpp）' % (
        fmt(r['cin_min_uf']), fmt(r['vpp_mv'])))
    worst = r.get('worst_point')
    if worst:
        print('  参考（非判据）：范围跨 D=0.5，VIN=%s V 处 D(1−D)=0.25 → 该点需 %s µF；'
              '本判据仍按卡片取 VIN(min)' % (
                  fmt(worst['vin_at_d05']), fmt(worst['cin_min_uf'])))
    print('  输入电容 RMS 电流 = %s A  → 电容额定纹波电流必须 ≥ 此值' % fmt(r['cin_rms']))
    print('  耐压：施加 %s V ÷ %s = 额定 ≥ %s V（%s）' % (
        fmt(r['vrating_applied']), fmt(r['cap_voltage_derating'], 3),
        fmt(r['vrating_min']),
        '工业级 ≤0.60×额定 = ≥1.67×，NASA EEE-INST-002 T4 / ECSS-Q-ST-30-11C T6-36'
        if r['grade'] == 'industrial' else '消费级退回 1.5×（折合 ≤0.667×额定）'))
    print('        选型档位 ≥ %s V；含纹波峰值 %s mV 则 ≥ %s V' % (
        fmt(r['vrating_class']), fmt(r['vpp_mv']), fmt(r['vrating_min_with_ripple'])))
    print('  陶瓷直流偏压降额：缺曲线按掉 %s%% 计（有效容值只剩标称 %s%%，SLUP432 p.13 '
          '可高达 80%%）→ 需选标称 ≥ %s µF' % (
              fmt(r['ceramic_bias_derating'] * 100.0, 0),
              fmt((1.0 - r['ceramic_bias_derating']) * 100.0, 0),
              fmt(r['cin_nominal_uf_at_bias_derate'])))
    for note in r.get('notes', []):
        print('  ⚠️ %s' % note)


def _print_cout(r):
    print('【输出电容】')
    print('  纹波电流 ΔIL = %s A，目标输出纹波 %s V' % (fmt(r['d_il']), fmt(r['dvout_target'])))
    print('  容性纹波约束 Cout ≥ %s µF' % fmt(r['cout_min_uf']))
    if 'dv_esr' in r:
        print('  ESR = %s Ω → 附加纹波 %s V，总纹波 %s V' % (
            fmt(r['esr_ohm'], 4), fmt(r['dv_esr'], 4), fmt(r['dv_total'], 4)))
    if 'cout_os_uf' in r:
        print('  负载跳变 %s A / 允许过冲 %s V → Cout ≥ %s µF' % (
            fmt(r['dio']), fmt(r['vos']), fmt(r['cout_os_uf'])))
        print('  取两者较大：Cout ≥ %s µF' % fmt(r['cout_recommended_uf']))
    print('  输出电容 RMS 电流 = %s A' % fmt(r['cout_rms']))


def _print_divider(r):
    print('【反馈分压】')
    print('  分压电流下限（100×IFB）= %s µA，实际取 %s µA' % (
        fmt(r['i_div_min'] * 1e6), fmt(r['i_div'] * 1e6)))
    print('  R2 = %s kΩ，R1 = %s kΩ' % (fmt(r['r2_ohm'] / 1e3), fmt(r['r1_ohm'] / 1e3)))
    print('  实际 VOUT = %s V，分压功耗 %s mW' % (fmt(r['vout_actual'], 4), fmt(r['p_div'] * 1e3, 4)))
    if r.get('warn'):
        print('  ⚠️ %s' % r['warn'])


def _print_ldo(r):
    print('【LDO 线性稳压器】')
    print('  VIN=%s V → VOUT=%s V @ %s A' % (
        fmt(r['vin']), fmt(r['vout']), fmt(r['iout'])))
    print('  耗散功率 P = (VIN−VOUT)·IOUT = %s W' % fmt(r['p_diss'], 4))
    print('  Tj = Ta + P·Rθja = %s + %s·%s = %s ℃' % (
        fmt(r['ta']), fmt(r['p_diss'], 4), fmt(r['rth_ja']), fmt(r['tj'])))
    print('  limit = min(0.8·Tj(max), 110°C) = min(%s, %s) = %s ℃  ← 判据线（双读取低，'
          '本次由 %s 生效）' % (
              fmt(r['tj_limit_from_frac']), fmt(r['tj_limit_abs']),
              fmt(r['tj_limit']), r['tj_limit_binding']))
    print('  Tj(max) = %s ℃ 硬上限；到判据线余量 = %s ℃，到 Tj(max) 余量 = %s ℃（占 Tjmax %s%%）' % (
        fmt(r['tj_max']), fmt(r['margin_to_limit']), fmt(r['margin']),
        fmt(r['margin_ratio'] * 100.0, 1)))
    print('  效率 η = VOUT·IOUT/(VIN·IOUT) = %s%%（其余 %s W 全部变成热）' % (
        fmt(r['efficiency'] * 100.0, 1), fmt(r['p_diss'], 4)))
    print('  Ta 下允许的最大 Rθja = %s ℃/W（守判据线 limit）/ %s ℃/W（守 Tj(max) 硬上限）' % (
        fmt(r['rth_ja_limit'], 2) if r['rth_ja_limit'] != float('inf') else '不限',
        fmt(r['rth_ja_max'], 2) if r['rth_ja_max'] != float('inf') else '不限'))
    area = r['copper_area_cm2']
    for note in r['copper_notes']:
        print('  %s' % note)
    if 'tj_case' in r:
        print('  壳温路径核算：Tc=%s ℃ + P·Rθjc(%s) = Tj %s ℃' % (
            fmt(r['tc']), fmt(r['rth_jc']), fmt(r['tj_case'])))
    for note in r.get('notes', []):
        print('  ⚠️ %s' % note)
    print('  判定: %s' % r['verdict'])


def _print_iout_max(r):
    print('【Buck 实际输出能力（VIN(max) 处）】')
    print('  VIN(max)=%s V → VOUT=%s V，L=%s µH，fSW=%s kHz，ILIM=%s A' % (
        fmt(r['vin_max']), fmt(r['vout']), fmt(r['l_used_h'] * 1e6),
        fmt(r['fsw_hz'] / 1e3), fmt(r['ilim'])))
    print('  占空比 D = VOUT/(VINmax·η) = %s' % fmt(r['duty'], 4))
    print('  纹波 ΔIL = (VINmax−VOUT)·D/(L·fSW) = %s A' % fmt(r['d_il']))
    print('  实际可持续输出 IOUT(max) = ILIM − ΔIL/2 = %s A' % fmt(r['iout_max']))
    print('  相对 ILIM 的损失 = %s A' % fmt(r['delta_vs_ilim']))
    if 'iout_nominal' in r:
        print('  标称 %s A vs 实际 %s A：差额 %s A（实际为标称的 %s%%）' % (
            fmt(r['iout_nominal']), fmt(r['iout_max']),
            fmt(r['iout_max'] - r['iout_nominal']), fmt(r['iout_max_ratio'] * 100.0, 1)))
    for note in r['notes']:
        print('  ⚠️ %s' % note)
    print('  判定: %s' % r['verdict'])


def _print_crystal(r):
    print('【晶振外围】')
    print('  F=%s MHz，CL=%s pF，C0=%s pF，ESR=%s Ω，Cs=%s pF' % (
        fmt(r['freq_hz'] / 1e6), fmt(r['cl_pf']), fmt(r['c0_pf']),
        fmt(r['esr_ohm']), fmt(r['cs_pf'])))
    print('  负载电容 C1 = C2 = 2·(CL−Cs) = %s pF（选最近标称值，NPO/COG）'
          % fmt(r['c1_pf'], 2))
    print('  gmcrit = 4·ESR·(2πF)²·(C0+CL)² = %s mA/V' % fmt(r['gmcrit_ma_v'], 3))
    print('  要求 gm ≥ 5·gmcrit = %s mA/V' % fmt(r['gm_required_ma_v'], 3))
    if 'gm_ratio' in r:
        print('  实际 gm=%s mA/V → gm/gmcrit = %s（判据 ≥5）' % (
            fmt(r['gm_actual_ma_v'], 3), fmt(r['gm_ratio'], 2)))
    if 'drive_level_uw' in r:
        print('  驱动电平 DL = Irms²·ESR = %s µW（Irms=%s mA）' % (
            fmt(r['drive_level_uw']), fmt(r['irms_ma'])))
    for note in r['notes']:
        print('  ⚠️ %s' % note)
    print('  判定: %s' % r['verdict'])


def _print_i2c(r):
    print('【I2C 上拉电阻】')
    print('  模式 %s（≤%s kHz），tr≤%s ns，Cb≤%s pF' % (
        r['mode'], fmt(r['speed_max_khz']), fmt(r['tr_max_ns']), fmt(r['cb_max_pf'])))
    print('  实际 VDD=%s V，VOL=%s V，IOL=%s mA，tr=%s ns，Cb=%s pF' % (
        fmt(r['vdd']), fmt(r['vol']), fmt(r['iol_ma']),
        fmt(r['tr_ns']), fmt(r['cb_pf'])))
    print('  Rp(max) = tr/(0.8473·Cb) = %s Ω' % fmt(r['rp_max_ohm']))
    print('  Rp(min) = (VDD−VOL)/IOL = %s Ω' % fmt(r['rp_min_ohm']))
    if r['rp_min_ohm'] <= r['rp_max_ohm']:
        print('  可取区间 = %s Ω ~ %s Ω（几何中点 %s Ω）' % (
            fmt(r['rp_range_lo_ohm']), fmt(r['rp_range_hi_ohm']),
            fmt(r['rp_geometric_ohm'])))
        if r['rp_e24_options_ohm']:
            print('  区间内 E24 标称值: %s' % ', '.join(
                fmt(value) for value in r['rp_e24_options_ohm']))
            if r['rp_recommended_ohm']:
                print('  推荐 Rp = %s Ω（最接近几何中点）' % fmt(r['rp_recommended_ohm']))
    for note in r['notes']:
        print('  ⚠️ %s' % note)
    print('  判定: %s' % r['verdict'])


def _print_esr_window(r):
    print('【输出纹波 ESR 核算】')
    print('  占空比 D = %s，ΔIL = %s A（来源：%s）' % (
        fmt(r['duty'], 4), fmt(r['d_il']),
        '实际电感' if r['d_il_source'] == 'l' else '纹波比估算'))
    print('  目标纹波 ΔVout = %s V，实际 ESR = %s Ω' % (
        fmt(r['dvout_target'], 4), fmt(r['esr_ohm'], 4)))
    print('  ESR 分量 ΔV_esr = ESR·ΔIL = %s V' % fmt(r['dv_esr'], 4))
    if 'dv_cap' in r:
        print('  容性分量 ΔV_cap = ΔIL/(8·fSW·Cout) = %s V' % fmt(r['dv_cap'], 4))
    print('  合计纹波 = %s V，余量 = %s V' % (fmt(r['dv_total'], 4), fmt(r['margin'], 4)))
    print('  ESR 必须 ≤ %s mΩ 才能只靠 ESR 就满足目标' % fmt(r['esr_max_ohm'] * 1e3))
    for note in r['notes']:
        print('  ⚠️ %s' % note)
    print('  判定: %s' % r['verdict'])


def main():
    parser = argparse.ArgumentParser(
        description='DCDC 功率级计算（公式来源 TI SLVA477C / SLVA372D / SLTA055）',
    )
    sub = parser.add_subparsers(dest='command')

    def add_common(p, need_vin_range=True):
        if need_vin_range:
            p.add_argument('--vin-min', type=float, required=True, help='最小输入电压 V')
            p.add_argument('--vin-max', type=float, required=True, help='最大输入电压 V')
        p.add_argument('--vout', type=float, required=True, help='输出电压 V')
        p.add_argument('--iout', type=float, required=True, help='最大输出电流 A')
        p.add_argument('--fsw-khz', type=float, required=True, help='开关频率 kHz')
        p.add_argument('--json', action='store_true', help='输出 JSON')

    p_buck = sub.add_parser('buck', help='Buck 功率级：电感 + 峰值电流')
    add_common(p_buck)
    p_buck.add_argument('--ripple', type=float, default=0.3, help='纹波比 ΔIL/IOUT，默认 0.3')
    p_buck.add_argument('--eta', type=float, default=0.9, help='效率，默认 0.9')
    p_buck.add_argument('--l', type=float, default=None, help='实际电感 µH（给定时反算纹波）')
    p_buck.add_argument('--ilim', type=float, default=None, help='芯片最小限流 A')

    p_boost = sub.add_parser('boost', help='Boost 功率级')
    add_common(p_boost)
    p_boost.add_argument('--ripple', type=float, default=0.3)
    p_boost.add_argument('--eta', type=float, default=0.9)
    p_boost.add_argument('--l', type=float, default=None, help='实际电感 µH')
    p_boost.add_argument('--ilim', type=float, default=None)

    p_fly = sub.add_parser('flyback', help='反激功率级：匝比/Lp/器件应力/RCD 钳位')
    p_fly.add_argument('--vin-min', type=float, default=None, help='最小直流母线电压 V')
    p_fly.add_argument('--vin-max', type=float, default=None, help='最大直流母线电压 V')
    p_fly.add_argument('--ac-min', type=float, default=None, help='最小交流输入有效值 Vrms（自动 ×√2）')
    p_fly.add_argument('--ac-max', type=float, default=None, help='最大交流输入有效值 Vrms（自动 ×√2）')
    p_fly.add_argument('--vout', type=float, required=True)
    p_fly.add_argument('--iout', type=float, required=True)
    p_fly.add_argument('--fsw-khz', type=float, required=True)
    p_fly.add_argument('--eta', type=float, default=0.85, help='效率，默认 0.85')
    p_fly.add_argument('--dmax', type=float, default=0.45, help='VINmin 处最大占空比，默认 0.45')
    p_fly.add_argument('--k', type=float, default=0.6,
                       help='初级电流纹波比 K=ΔI/Ipri,avg，默认 0.6（TI 口径 RIP%%=60~90%%，'
                            'Fairchild 口径 KRF=K/2）；2.0 = 临界连续 BCM')
    p_fly.add_argument('--vf', type=float, default=0.6, help='副边整流管正向压降 V，默认 0.6')
    p_fly.add_argument('--n', type=float, default=None, help='实际匝比 Np/Ns（给定时反算占空比）')
    p_fly.add_argument('--lp', type=float, default=None, help='实际初级电感 µH')
    p_fly.add_argument('--lk', type=float, default=None, help='实际漏感 µH（取变压器规格书值）')
    p_fly.add_argument('--lk-percent', type=float, default=5.0,
                       help='未给漏感时按 Lp 的百分比估算，默认 5.0。'
                            '严禁用 1%%：Ridley《Flyback Snubber Design》p.3 点名该经验值谬误，'
                            '实测可差一个数量级（AN-4150 好设计实例为 1.79%%，通用输入常 3~8%%）')
    p_fly.add_argument('--clamp-ratio', type=float, default=1.5,
                       help='Vsn/VOR，默认 1.5（最省 Vds 应力）；1.5~2.5，越大钳位损耗越小但 Vds 越高')
    p_fly.add_argument('--dvin-ratio', type=float, default=0.15, help='母线允许纹波占 VINmin 的比例，默认 0.15')
    p_fly.add_argument('--holdup-ms', type=float, default=None, help='要求保持时间 ms（可选）')
    p_fly.add_argument('--line-hz', type=float, default=50.0, help='交流输入频率 Hz，默认 50')
    p_fly.add_argument('--dvout', type=float, default=None, help='允许输出纹波 V，默认 1%% VOUT')
    p_fly.add_argument('--json', action='store_true', help='输出 JSON')

    p_cin = sub.add_parser('cin', help='输入电容（D 取 VIN(min)）')
    p_cin.add_argument('--vin', type=float, default=None,
                       help='单一输入电压 V（旧接口：既是 D 取点也是施加电压；'
                            '建议改用 --vin-min/--vin-max）')
    p_cin.add_argument('--vin-min', type=float, default=None,
                       help='最小输入电压 V → 输入电容的 D 取这一点（推荐）')
    p_cin.add_argument('--vin-max', type=float, default=None,
                       help='最大输入电压 V → 耐压核算取这一点，并判断是否跨 D=0.5')
    p_cin.add_argument('--vout', type=float, required=True)
    p_cin.add_argument('--iout', type=float, required=True)
    p_cin.add_argument('--fsw-khz', type=float, required=True)
    p_cin.add_argument('--ripple-pp', type=float, default=75.0, help='允许输入纹波 mVpp，默认 75')
    p_cin.add_argument('--duty', type=float, default=None, help='直接指定占空比')
    p_cin.add_argument('--eta', type=float, default=0.9)
    p_cin.add_argument('--grade', choices=tuple(sorted(CAP_VOLTAGE_DERATING)),
                       default=CAP_GRADE_DEFAULT,
                       help='降额等级：industrial 缺省（≤0.60×额定）/ consumer（退回 1.5×）')
    p_cin.add_argument('--derating', type=float, default=CERAMIC_BIAS_DERATING_DEFAULT,
                       help='陶瓷直流偏压降额，默认 0.80（有效容值按标称 20%% 计，SLUP432 p.13）')
    p_cin.add_argument('--json', action='store_true', help='输出 JSON')

    p_cout = sub.add_parser('cout', help='输出电容')
    p_cout.add_argument('--vin', type=float, required=True)
    p_cout.add_argument('--vout', type=float, required=True)
    p_cout.add_argument('--iout', type=float, required=True)
    p_cout.add_argument('--fsw-khz', type=float, required=True)
    p_cout.add_argument('--ripple-ratio', type=float, default=0.3)
    p_cout.add_argument('--dvout', type=float, default=None, help='目标输出纹波 V，默认 1%% VOUT')
    p_cout.add_argument('--esr', type=float, default=None, help='输出电容 ESR Ω')
    p_cout.add_argument('--dio', type=float, default=None, help='负载跳变幅度 A')
    p_cout.add_argument('--vos', type=float, default=None, help='允许过冲 V')
    p_cout.add_argument('--eta', type=float, default=0.9)
    p_cout.add_argument('--l', type=float, default=None, help='实际电感 µH')
    p_cout.add_argument('--json', action='store_true', help='输出 JSON')

    p_div = sub.add_parser('divider', help='反馈分压电阻')
    p_div.add_argument('--vout', type=float, required=True)
    p_div.add_argument('--vfb', type=float, required=True)
    p_div.add_argument('--ifb-ua', type=float, default=0.1, help='反馈偏置电流 µA，默认 0.1')
    p_div.add_argument('--r2', type=float, default=None, help='指定 R2（kΩ）')
    p_div.add_argument('--json', action='store_true', help='输出 JSON')

    p_all = sub.add_parser('all', help='一次输出 Buck 全套（电感+输入/输出电容+分压）')
    add_common(p_all)
    p_all.add_argument('--ripple', type=float, default=0.3)
    p_all.add_argument('--eta', type=float, default=0.9)
    p_all.add_argument('--l', type=float, default=None, help='实际电感 µH')
    p_all.add_argument('--ilim', type=float, default=None)
    p_all.add_argument('--vfb', type=float, default=None, help='反馈基准电压 V')
    p_all.add_argument('--ifb-ua', type=float, default=0.1)
    p_all.add_argument('--grade', choices=tuple(sorted(CAP_VOLTAGE_DERATING)),
                       default=CAP_GRADE_DEFAULT,
                       help='输入电容耐压降额等级：industrial 缺省（≤0.60×额定）/ consumer（1.5×）')
    p_all.add_argument('--derating', type=float, default=CERAMIC_BIAS_DERATING_DEFAULT,
                       help='输入电容陶瓷偏压降额，默认 0.80（有效容值按标称 20%% 计）')

    p_ldo = sub.add_parser('ldo', help='LDO：功耗/结温/所需热阻与铜箔/效率')
    p_ldo.add_argument('--vin', type=float, required=True, help='输入电压 V')
    p_ldo.add_argument('--vout', type=float, required=True, help='输出电压 V')
    p_ldo.add_argument('--iout', type=float, required=True, help='输出电流 A')
    p_ldo.add_argument('--ta', type=float, default=25.0,
                       help='环境温度 ℃，默认 25（密闭壳体按实测环境温度填）')
    p_ldo.add_argument('--rth-ja', type=float, required=True,
                       help='结到环境热阻 Rθja ℃/W（取数据手册对应铜箔面积的值）')
    p_ldo.add_argument('--rth-jc', type=float, default=None,
                       help='结到壳热阻 Rθjc ℃/W（可选，配合 --tc 做独立核算）')
    p_ldo.add_argument('--tc', type=float, default=None, help='实测/估算壳温 ℃（可选）')
    p_ldo.add_argument('--power', type=float, default=None,
                       help='直接给定耗散功率 W（默认按 (VIN−VOUT)·IOUT）')
    p_ldo.add_argument('--tj-max', type=float, default=LDO_TJ_MAX_DEFAULT,
                       help='结温上限 ℃，默认 125（部分器件 150）')
    p_ldo.add_argument('--tj-abs-max', type=float, default=LDO_TJ_ABS_MAX,
                       help='判据线的绝对硬顶 ℃，默认 110（与 0.8·Tj(max) 取低；'
                            '13-derating 工业级）')
    p_ldo.add_argument('--json', action='store_true', help='输出 JSON')

    p_iom = sub.add_parser('iout-max', help='Buck 实际输出能力反算（ILIM−ΔIL/2 @VINmax）')
    p_iom.add_argument('--vin-max', type=float, required=True, help='最大输入电压 V')
    p_iom.add_argument('--vout', type=float, required=True, help='输出电压 V')
    p_iom.add_argument('--l', type=float, required=True, help='实际电感 µH')
    p_iom.add_argument('--fsw-khz', type=float, required=True, help='开关频率 kHz')
    p_iom.add_argument('--ilim', type=float, required=True, help='芯片最小限流 A')
    p_iom.add_argument('--iout-nominal', type=float, default=None,
                       help='标称输出电流 A（可选，用于标称 vs 实际对比）')
    p_iom.add_argument('--eta', type=float, default=0.9, help='效率，默认 0.9')
    p_iom.add_argument('--json', action='store_true', help='输出 JSON')

    p_xtal = sub.add_parser('crystal', help='晶振：负载电容/gmcrit/驱动电平')
    p_xtal.add_argument('--cl', type=float, required=True, help='晶振负载电容 CL pF')
    p_xtal.add_argument('--c0', type=float, default=3.0, help='晶振静电容 C0 pF，默认 3')
    p_xtal.add_argument('--esr', type=float, required=True, help='晶振 ESR Ω（取手册最大值）')
    p_xtal.add_argument('--freq-mhz', type=float, required=True, help='标称频率 MHz')
    p_xtal.add_argument('--cs', type=float, default=5.0,
                       help='PCB 杂散电容 pF，默认 5（C1=C2=2(CL−Cs)）')
    p_xtal.add_argument('--gm-ma-v', type=float, default=None,
                       help='芯片振荡器跨导 gm mA/V（给定才判 gm/gmcrit≥5）')
    p_xtal.add_argument('--irms-ma', type=float, default=None,
                       help='晶振激励电流 Irms mA（给定才核算驱动电平）')
    p_xtal.add_argument('--dl-max-uw', type=float, default=None,
                       help='晶振允许驱动电平 µW（给定才判是否超限）')
    p_xtal.add_argument('--json', action='store_true', help='输出 JSON')

    p_i2c = sub.add_parser('i2c', help='I2C 上拉电阻窗口与模式合规性')
    p_i2c.add_argument('--vdd', type=float, required=True, help='上拉电源电压 V')
    p_i2c.add_argument('--tr-ns', type=float, required=True, help='实测/允许上升时间 ns')
    p_i2c.add_argument('--cb-pf', type=float, required=True, help='总线总电容 pF')
    p_i2c.add_argument('--vol', type=float, required=True, help='器件 VOL（灌电流时低电平）V')
    p_i2c.add_argument('--iol-ma', type=float, required=True, help='VOL=VOL 时的灌电流 mA')
    p_i2c.add_argument('--mode', choices=tuple(sorted(I2C_MODES)), default='fast',
                       help='标准/快速/快速+ 模式，默认 fast')
    p_i2c.add_argument('--json', action='store_true', help='输出 JSON')

    p_esr = sub.add_parser('esr-window', help='已知电容组合时用实际 ESR 核算输出纹波')
    p_esr.add_argument('--vin', type=float, required=True, help='输入电压 V')
    p_esr.add_argument('--vout', type=float, required=True, help='输出电压 V')
    p_esr.add_argument('--iout', type=float, required=True, help='输出电流 A')
    p_esr.add_argument('--fsw-khz', type=float, required=True, help='开关频率 kHz')
    p_esr.add_argument('--dvout', type=float, required=True, help='允许输出纹波 V')
    p_esr.add_argument('--esr', type=float, required=True, help='输出电容组合的实际 ESR Ω')
    p_esr.add_argument('--l', type=float, default=None, help='实际电感 µH（给定时精算 ΔIL）')
    p_esr.add_argument('--cout', type=float, default=None, help='输出电容容值 µF（可选）')
    p_esr.add_argument('--ripple-ratio', type=float, default=0.3,
                       help='未给电感时的纹波比，默认 0.3')
    p_esr.add_argument('--eta', type=float, default=0.9, help='效率，默认 0.9')
    p_esr.add_argument('--json', action='store_true', help='输出 JSON')

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        return 0

    try:
        if args.command == 'buck':
            r = buck_design(args.vin_min, args.vin_max, args.vout, args.iout,
                            args.fsw_khz * 1e3, args.ripple, args.eta,
                            args.l * 1e-6 if args.l else None, args.ilim)
            if args.json:
                print(json.dumps(r, ensure_ascii=False, indent=2))
            else:
                _print_buck(r)
            return 0

        if args.command == 'boost':
            r = boost_design(args.vin_min, args.vin_max, args.vout, args.iout,
                             args.fsw_khz * 1e3, args.ripple, args.eta,
                             args.l * 1e-6 if args.l else None, args.ilim)
            if args.json:
                print(json.dumps(r, ensure_ascii=False, indent=2))
            else:
                _print_boost(r)
            return 0

        if args.command == 'flyback':
            if args.ac_min and args.ac_max:
                vin_min, vin_max = args.ac_min * math.sqrt(2), args.ac_max * math.sqrt(2)
            elif args.vin_min and args.vin_max:
                vin_min, vin_max = args.vin_min, args.vin_max
            else:
                raise InputError('flyback 需要 --vin-min/--vin-max（直流母线）或 --ac-min/--ac-max（交流有效值）')
            r = flyback_design(
                vin_min, vin_max, args.vout, args.iout, args.fsw_khz * 1e3,
                eta=args.eta, dmax=args.dmax, k=args.k, vf=args.vf,
                turns_ratio=args.n,
                lp_h=args.lp * 1e-6 if args.lp else None,
                lk_h=args.lk * 1e-6 if args.lk else None,
                lk_percent=args.lk_percent, clamp_ratio=args.clamp_ratio,
                dvin_ratio=args.dvin_ratio,
                holdup_s=args.holdup_ms / 1e3 if args.holdup_ms else None,
                line_hz=args.line_hz, dvout=args.dvout)
            if args.json:
                print(json.dumps(r, ensure_ascii=False, indent=2))
            else:
                _print_flyback(r)
            return 0

        if args.command == 'cin':
            r = cin_design(args.vin, args.vout, args.iout, args.fsw_khz * 1e3,
                           args.ripple_pp, args.duty, args.eta,
                           vin_min=args.vin_min, vin_max=args.vin_max,
                           grade=args.grade, bias_derating=args.derating)
            if args.json:
                print(json.dumps(r, ensure_ascii=False, indent=2))
            else:
                _print_cin(r)
            return 0

        if args.command == 'cout':
            r = cout_design(args.vin, args.vout, args.iout, args.fsw_khz * 1e3,
                            args.ripple_ratio, args.dvout, args.esr, args.dio,
                            args.vos, args.eta, args.l * 1e-6 if args.l else None)
            if args.json:
                print(json.dumps(r, ensure_ascii=False, indent=2))
            else:
                _print_cout(r)
            return 0

        if args.command == 'divider':
            r = divider_design(args.vout, args.vfb, args.ifb_ua * 1e-6,
                               args.r2 * 1e3 if args.r2 else None)
            if args.json:
                print(json.dumps(r, ensure_ascii=False, indent=2))
            else:
                _print_divider(r)
            return 0

        if args.command == 'all':
            fsw = args.fsw_khz * 1e3
            l_h = args.l * 1e-6 if args.l else None
            buck = buck_design(args.vin_min, args.vin_max, args.vout, args.iout,
                               fsw, args.ripple, args.eta, l_h, args.ilim)
            l_use = buck['l_used_h']
            # 输入电容的 D 取 VIN(min)（不是 VIN(max)）；VIN(max) 只用于耐压与跨点判断
            cin = cin_design(None, args.vout, args.iout, fsw,
                             eta=args.eta, vin_min=args.vin_min,
                             vin_max=args.vin_max, grade=args.grade,
                             bias_derating=args.derating)
            cout = cout_design(args.vin_max, args.vout, args.iout, fsw,
                               args.ripple, eta=args.eta, l_h=l_use)
            div = divider_design(args.vout, args.vfb, args.ifb_ua * 1e-6) if args.vfb else None
            if args.json:
                basis = dict(cin['basis'])
                basis['buck_duty_at'] = 'vin_max'
                basis['buck_vin_used'] = args.vin_max
                print(json.dumps({'buck': buck, 'cin': cin, 'cout': cout,
                                  'divider': div, 'basis': make_basis(**basis)},
                                 ensure_ascii=False, indent=2))
            else:
                _print_buck(buck)
                print('')
                _print_cin(cin)
                print('')
                _print_cout(cout)
                if div:
                    print('')
                    _print_divider(div)
            return 0

        if args.command == 'ldo':
            r = ldo_design(args.vin, args.vout, args.iout, args.ta, args.rth_ja,
                           rth_jc=args.rth_jc, tc=args.tc, power=args.power,
                           tj_max=args.tj_max, tj_abs_max=args.tj_abs_max)
            if args.json:
                print(json.dumps(r, ensure_ascii=False, indent=2))
            else:
                _print_ldo(r)
            return 0

        if args.command == 'iout-max':
            r = buck_iout_max(args.vin_max, args.vout, args.l * 1e-6,
                              args.fsw_khz * 1e3, args.ilim, args.eta,
                              iout_nominal=args.iout_nominal)
            if args.json:
                print(json.dumps(r, ensure_ascii=False, indent=2))
            else:
                _print_iout_max(r)
            return 0

        if args.command == 'crystal':
            r = crystal_design(args.cl, args.c0, args.esr, args.freq_mhz * 1e6,
                               cs_pf=args.cs, gm_ma_v=args.gm_ma_v,
                               irms_ma=args.irms_ma, dl_max_uw=args.dl_max_uw)
            if args.json:
                print(json.dumps(r, ensure_ascii=False, indent=2))
            else:
                _print_crystal(r)
            return 0

        if args.command == 'i2c':
            r = i2c_design(args.vdd, args.tr_ns * 1e-9, args.cb_pf * 1e-12,
                           args.vol, args.iol_ma * 1e-3, mode=args.mode)
            if args.json:
                print(json.dumps(r, ensure_ascii=False, indent=2))
            else:
                _print_i2c(r)
            return 0

        if args.command == 'esr-window':
            r = esr_window(args.vin, args.vout, args.iout, args.fsw_khz * 1e3,
                           args.dvout, args.esr,
                           inductor_h=args.l * 1e-6 if args.l else None,
                           ripple_ratio=args.ripple_ratio,
                           cout_f=args.cout * 1e-6 if args.cout else None,
                           eta=args.eta)
            if args.json:
                print(json.dumps(r, ensure_ascii=False, indent=2))
            else:
                _print_esr_window(r)
            return 0

    except InputError as exc:
        sys.stderr.write('输入错误: %s\n' % exc)
        return 2

    parser.print_help()
    return 0


if __name__ == '__main__':
    sys.exit(main())
