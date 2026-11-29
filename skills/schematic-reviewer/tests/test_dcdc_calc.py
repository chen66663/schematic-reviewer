import json
import math
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.dcdc_calc import (  # noqa: E402
    InputError,
    area_for_theta,
    buck_design,
    boost_design,
    buck_iout_max,
    cin_design,
    cout_design,
    crystal_design,
    divider_design,
    esr_window,
    flyback_design,
    i2c_design,
    ldo_design,
    theta_ja_for_area,
)

SCRIPT = ROOT / 'scripts' / 'dcdc_calc.py'


class BuckTests(unittest.TestCase):
    def test_ti_slva477_example(self):
        """VIN 9~24V, VOUT 5V, IOUT 3A, 500kHz, r=0.3，核对 TI 公式各步。"""
        r = buck_design(9, 24, 5, 3, 500e3, ripple=0.3, eta=0.9, ilim=4.5)
        self.assertAlmostEqual(0.2315, r['duty'], places=3)
        # L 用 VINtyp=sqrt(9*24)=14.697 反算
        self.assertAlmostEqual(7.331e-6, r['l_calc_h'], places=9)
        # 在 VINmax 校核，纹波比落在 0.4 附近（因为 VINtyp < VINmax）
        self.assertTrue(0.35 < r['ripple_ratio'] < 0.45)
        self.assertAlmostEqual(3.6, r['il_pk'], places=2)
        self.assertAlmostEqual(3.9, r['iout_max_ic'], places=1)

    def test_csdn_24v_to_5v_example(self):
        """CSDN 算例：24V→5V/3A, R=0.3, 500kHz → L≈8.8µH（忽略压降口径）。"""
        r = buck_design(24, 24, 5, 3, 500e3, ripple=0.3, eta=0.9)
        self.assertAlmostEqual(8.796e-6, r['l_calc_h'], places=9)
        self.assertAlmostEqual(3.5, r['il_pk'], places=2)
        self.assertAlmostEqual(1.0, r['d_il'], places=2)

    def test_with_actual_inductor_recalculates_ripple(self):
        r_calc = buck_design(9, 24, 5, 3, 500e3, ripple=0.3)
        r_real = buck_design(9, 24, 5, 3, 500e3, ripple=0.3, inductor_h=10e-6)
        self.assertTrue(r_real['l_from_datasheet'])
        self.assertNotAlmostEqual(r_calc['d_il'], r_real['d_il'], places=3)
        self.assertAlmostEqual(10e-6, r_real['l_used_h'])

    def test_isat_requirements_both_reported(self):
        r = buck_design(9, 24, 5, 3, 500e3, ilim=4.5)
        self.assertAlmostEqual(r['il_pk'] * 1.2, r['isat_min_1p2'])
        self.assertAlmostEqual(4.5, r['isat_min_ilim'])

    def test_rejects_vin_below_vout(self):
        with self.assertRaises(InputError):
            buck_design(3, 3.3, 5, 1, 500e3)

    def test_rejects_bad_ripple(self):
        with self.assertRaises(InputError):
            buck_design(9, 24, 5, 3, 500e3, ripple=2.0)


class BoostTests(unittest.TestCase):
    def test_boost_duty_uses_vin_min(self):
        r = boost_design(3.3, 4.2, 12, 1, 600e3, ripple=0.3, eta=0.9)
        self.assertAlmostEqual(1 - 3.3 * 0.9 / 12, r['duty'], places=4)
        self.assertAlmostEqual(1 / (1 - r['duty']), r['i_in_avg'], places=4)
        self.assertAlmostEqual(1.0, r['diode_if'])
        self.assertGreater(r['rhpz_hz'], 0)
        self.assertAlmostEqual(r['rhpz_hz'] / 5, r['bw_max_hz'])

    def test_boost_isw_max_formula(self):
        r = boost_design(3.3, 4.2, 12, 1, 600e3)
        expected = 1 / (1 - r['duty']) + r['d_il'] / 2
        self.assertAlmostEqual(expected, r['il_pk'], places=6)

    def test_boost_inductor_uses_slva372_eq5(self):
        """TI SLVA372D Eq.5: L = VIN(VOUT-VIN)/(ΔIL*fSW*VOUT)，VIN 取典型值。"""
        r = boost_design(3.3, 4.2, 12, 1, 600e3, ripple=0.3, eta=0.9)
        vin_typ = math.sqrt(3.3 * 4.2)
        d_il_target = 0.3 * r['i_in_avg']
        expected = vin_typ * (12 - vin_typ) / (d_il_target * 600e3 * 12)
        self.assertAlmostEqual(expected, r['l_calc_h'], places=12)

    def test_boost_rejects_vout_below_vin(self):
        with self.assertRaises(InputError):
            boost_design(12, 24, 5, 1, 500e3)


class CapacitorTests(unittest.TestCase):
    def test_ti_slta055_original_example(self):
        """TI 原文：IOUT=10A, dc=0.3, 333kHz, 75mV → 84µF。"""
        r = cin_design(12, 3.3, 10, 333e3, ripple_pp_mv=75, duty=0.3)
        self.assertAlmostEqual(84.0, r['cin_min_uf'], places=0)

    def test_cin_rms_at_half_duty(self):
        r = cin_design(12, 6, 10, 500e3, duty=0.5)
        self.assertAlmostEqual(5.0, r['cin_rms'], places=6)

    def test_cin_duty_uses_vin_min(self):
        """9~24V→5V/3A/500kHz/75mVpp：D 取 VIN(min)=9V → 18.9µF（用 VIN(max) 只得 14.2）。"""
        r = cin_design(None, 5, 3, 500e3, ripple_pp_mv=75, eta=0.9,
                       vin_min=9, vin_max=24)
        self.assertAlmostEqual(0.6173, r['duty'], places=4)
        self.assertAlmostEqual(18.9, r['cin_min_uf'], delta=0.5)
        self.assertEqual('vin_min', r['duty_at'])
        self.assertAlmostEqual(9.0, r['vin_used'], places=6)
        old = cin_design(24, 5, 3, 500e3, ripple_pp_mv=75)   # 旧口径：D 取 VIN(max)
        self.assertAlmostEqual(14.23, old['cin_min_uf'], places=2)
        self.assertGreater(r['cin_min_uf'], old['cin_min_uf'] * 1.2)

    def test_cin_spans_half_duty_reports_worst_point(self):
        """范围跨 D=0.5 时另给该点更严的参考值（VIN=VOUT/(0.5η)=11.1V → 20µF）。"""
        r = cin_design(None, 5, 3, 500e3, ripple_pp_mv=75, vin_min=9, vin_max=24)
        self.assertIsNotNone(r['worst_point'])
        self.assertAlmostEqual(11.111, r['worst_point']['vin_at_d05'], places=3)
        self.assertAlmostEqual(20.0, r['worst_point']['cin_min_uf'], places=6)
        r2 = cin_design(None, 5, 3, 500e3, vin_min=12, vin_max=24)   # 12 > 2·5，不跨点
        self.assertIsNone(r2['worst_point'])

    def test_cin_single_point_warns(self):
        """旧单点 --vin 接口保留，但必须提示改用 --vin-min。"""
        r = cin_design(24, 5, 3, 500e3)
        self.assertEqual('vin', r['duty_at'])
        self.assertTrue(any('--vin-min' in note for note in r['notes']))

    def test_cap_voltage_rating_is_one_over_060(self):
        """12V 施加必须要求 ≥20V（12/0.6），不是 18V（12×1.5）。"""
        r = cin_design(12, 5, 3, 500e3)
        self.assertAlmostEqual(0.60, r['cap_voltage_derating'], places=6)
        self.assertAlmostEqual(20.0, r['vrating_min'], places=6)
        self.assertEqual('industrial', r['grade'])
        r2 = cin_design(None, 5, 3, 500e3, vin_min=9, vin_max=24)   # 耐压按最高输入
        self.assertAlmostEqual(24.0, r2['vrating_applied'], places=6)
        self.assertAlmostEqual(40.0, r2['vrating_min'], places=6)

    def test_consumer_grade_falls_back_to_1p5x(self):
        r = cin_design(12, 5, 3, 500e3, grade='consumer')
        self.assertAlmostEqual(18.0, r['vrating_min'], places=6)

    def test_ceramic_bias_derating_defaults_to_80pct(self):
        """缺偏压曲线按掉 80% 计：有效 18.9µF → 标称需 94.5µF（按 50% 只有 37.8µF）。"""
        r = cin_design(None, 5, 3, 500e3, ripple_pp_mv=75, vin_min=9, vin_max=24)
        self.assertAlmostEqual(0.80, r['ceramic_bias_derating'], places=6)
        self.assertAlmostEqual(r['cin_min_uf'] / 0.2,
                               r['cin_nominal_uf_at_bias_derate'], places=6)
        loose = cin_design(None, 5, 3, 500e3, ripple_pp_mv=75, vin_min=9,
                           vin_max=24, bias_derating=0.50)
        self.assertGreater(r['cin_nominal_uf_at_bias_derate'],
                           loose['cin_nominal_uf_at_bias_derate'])

    def test_cin_basis_object(self):
        r = cin_design(None, 5, 3, 500e3, ripple_pp_mv=75, vin_min=9, vin_max=24)
        basis = r['basis']
        self.assertEqual('vin_min', basis['duty_at'])
        self.assertAlmostEqual(9.0, basis['vin_used'], places=6)
        self.assertAlmostEqual(0.60, basis['cap_voltage_derating'], places=6)
        self.assertAlmostEqual(0.80, basis['ceramic_bias_derating'], places=6)

    def test_cout_basis_object(self):
        r = cout_design(24, 5, 3, 500e3)
        self.assertEqual('cout', r['topology'])
        self.assertEqual('vin_max', r['basis']['duty_at'])
        self.assertAlmostEqual(24.0, r['basis']['vin_used'], places=6)

    def test_cin_rejects_bad_grade_and_derating(self):
        with self.assertRaises(InputError):
            cin_design(12, 5, 3, 500e3, grade='space')
        with self.assertRaises(InputError):
            cin_design(12, 5, 3, 500e3, bias_derating=1.0)
        with self.assertRaises(InputError):
            cin_design(None, 5, 3, 500e3)          # 既无 vin 也无 vin_min

    def test_cout_capacitive_and_overshoot_constraints(self):
        r = cout_design(24, 5, 3, 500e3, ripple_ratio=0.3, dvout=0.05,
                        dio=1.5, vos=0.15, l_h=10e-6)
        self.assertAlmostEqual(0.9 / (8 * 500e3 * 0.05) * 1e6, r['cout_min_uf'], places=4)
        self.assertGreater(r['cout_os_uf'], r['cout_min_uf'])
        self.assertAlmostEqual(r['cout_os_uf'], r['cout_recommended_uf'])

    def test_cout_esr_adds_ripple(self):
        r = cout_design(24, 5, 3, 500e3, ripple_ratio=0.3, dvout=0.05, esr_ohm=0.01)
        self.assertAlmostEqual(0.01 * 0.9, r['dv_esr'], places=6)
        self.assertAlmostEqual(0.059, r['dv_total'], places=6)

    def test_cout_defaults_to_one_percent_vout(self):
        r = cout_design(24, 5, 3, 500e3, ripple_ratio=0.3)
        self.assertAlmostEqual(0.05, r['dvout_target'], places=6)


class DividerTests(unittest.TestCase):
    def test_divider_matches_ti_formula(self):
        r = divider_design(5.0, 0.8, 0.1e-6)
        self.assertAlmostEqual(10e-6, r['i_div'], places=12)
        self.assertAlmostEqual(80e3, r['r2_ohm'], places=0)
        self.assertAlmostEqual(420e3, r['r1_ohm'], places=0)
        self.assertAlmostEqual(5.0, r['vout_actual'], places=6)

    def test_divider_with_explicit_r2(self):
        r = divider_design(3.3, 0.6, 0.05e-6, r2_ohm=100e3)
        self.assertAlmostEqual(100e3, r['r2_ohm'])
        self.assertAlmostEqual(3.3, r['vout_actual'], places=6)

    def test_divider_rejects_vout_below_vfb(self):
        with self.assertRaises(InputError):
            divider_design(0.5, 0.8, 0.1e-6)


class FlybackTests(unittest.TestCase):
    """反激功率级：AC85~265V / 12V 2A / 65kHz / Dmax 0.45 / eta 0.85 / Vf 0.6。"""

    def base(self, **kw):
        return flyback_design(85 * 2 ** 0.5, 265 * 2 ** 0.5, 12, 2, 65e3, **kw)

    def test_turns_ratio_and_reflected_voltage(self):
        r = self.base()
        # N = Vin_min*Dmax / ((1-Dmax)*(Vout+Vf))
        expect_n = (85 * 2 ** 0.5) * 0.45 / (0.55 * 12.6)
        self.assertAlmostEqual(expect_n, r['turns_ratio'], places=6)
        self.assertAlmostEqual(expect_n * 12.6, r['reflected_voltage'], places=6)

    def test_duty_hits_dmax_at_vin_min(self):
        r = self.base()
        self.assertAlmostEqual(0.45, r['duty_max'], places=6)
        self.assertLess(r['duty_min'], r['duty_max'])
        # 伏秒平衡 Vin*D = VOR*(1-D)
        vin_min = 85 * 2 ** 0.5
        self.assertAlmostEqual(vin_min * r['duty_max'],
                               r['reflected_voltage'] * (1 - r['duty_max']), places=4)

    def test_primary_inductance_matches_definition(self):
        r = self.base()
        lp = 85 * 2 ** 0.5 * r['duty_max'] / (r['d_ipri'] * 65e3)
        self.assertAlmostEqual(lp, r['lp_calc_h'], places=9)

    def test_peak_and_valley_consistent(self):
        r = self.base()
        self.assertAlmostEqual(r['ipri_avg'] + r['d_ipri'] / 2, r['ipri_pk'], places=9)
        self.assertAlmostEqual(r['ipri_avg'] - r['d_ipri'] / 2, r['ipri_valley'], places=9)
        self.assertTrue(r['ccm'])

    def test_k2_is_boundary_conduction(self):
        r = self.base(k=2.0)
        self.assertAlmostEqual(0.0, r['ipri_valley'], places=6)
        self.assertFalse(r['ccm'])

    def test_device_stress_formulas(self):
        r = self.base()
        self.assertAlmostEqual(265 * 2 ** 0.5 + r['vclamp'], r['vds_peak'], places=6)
        # 判据来源：onsemi AN-4147 稳态 ≤0.80·BVdss → 额定额定 ≥ 1.25×Vds,peak
        self.assertAlmostEqual(1.25, r['vds_margin'])
        self.assertAlmostEqual(r['vds_peak'] * 1.25, r['vds_rating_min'], places=6)
        # 判据来源：AN-4150 EQ23 VRRM ≥ 1.3×Vr
        self.assertAlmostEqual(r['vr_diode'] * 1.3, r['vr_rating_min'], places=6)
        self.assertAlmostEqual(12 + (265 * 2 ** 0.5) / r['turns_ratio'],
                               r['vr_diode'], places=6)
        self.assertAlmostEqual(r['turns_ratio'] * r['ipri_pk'], r['isec_pk'], places=9)

    def test_clamp_power_rating_has_2x_margin(self):
        r = self.base(lk_h=30e-6)
        self.assertAlmostEqual(r['p_clamp'] * 2.0, r['p_clamp_rated'], places=9)

    def test_output_esr_and_bus_rules(self):
        r = self.base()
        self.assertAlmostEqual(r['dvout_target'] / r['isec_pk'], r['esr_max_ohm'], places=9)
        self.assertAlmostEqual(12 * 2 * 2.5e-6, r['cbus_rule_f'], places=12)
        self.assertGreaterEqual(r['cbus_min_f'], r['cbus_rule_f'])

    def test_given_turns_ratio_changes_duty(self):
        r = self.base(turns_ratio=10.0)
        self.assertAlmostEqual(10.0, r['turns_ratio'])
        self.assertNotAlmostEqual(0.45, r['duty_max'], places=3)
        expected = 10 * 12.6 / (85 * 2 ** 0.5 + 10 * 12.6)
        self.assertAlmostEqual(expected, r['duty_max'], places=6)

    def test_given_inductor_recalculates_ripple(self):
        r_calc = self.base()
        r_small = self.base(lp_h=1e-3)      # 比推荐值 3.99mH 小 → 纹波变大
        r_big = self.base(lp_h=10e-3)       # 更大 → 纹波变小
        self.assertTrue(r_small['lp_from_datasheet'])
        self.assertGreater(r_small['d_ipri'], r_calc['d_ipri'])
        self.assertLess(r_big['d_ipri'], r_calc['d_ipri'])
        self.assertAlmostEqual(1e-3 * r_small['d_ipri'] * 65e3,
                               85 * 2 ** 0.5 * r_small['duty_max'], places=4)
        self.assertFalse(self.base(lp_h=0.3e-3)['ccm'])   # Lp 再减半时谷值变负，进入 DCM

    def test_more_leakage_needs_smaller_clamp_resistor(self):
        low = self.base(lk_h=10e-6)
        high = self.base(lk_h=40e-6)
        self.assertLess(high['r_clamp_ohm'], low['r_clamp_ohm'])
        self.assertGreater(high['p_clamp'], low['p_clamp'])

    def test_holdup_drives_bus_capacitance(self):
        r = self.base(holdup_s=20e-3)
        self.assertGreater(r['cbus_holdup_f'], 0)
        self.assertAlmostEqual(max(r['cbus_ripple_f'], r['cbus_holdup_f']),
                               r['cbus_min_f'], places=12)

    def test_rejects_bad_dmax(self):
        with self.assertRaises(InputError):
            self.base(dmax=0.9)

    def test_rejects_bad_ripple_ratio(self):
        with self.assertRaises(InputError):
            self.base(k=2.5)

    def test_rejects_clamp_below_vor(self):
        with self.assertRaises(InputError):
            self.base(clamp_ratio=0.8)


class LdoTests(unittest.TestCase):
    def test_power_and_junction_temperature(self):
        """P=(Vin−Vout)·Iout，Tj=Ta+P·Rθja，η=Vout/Vin。"""
        r = ldo_design(5.0, 3.3, 0.5, 40.0, 50.0)
        self.assertAlmostEqual((5.0 - 3.3) * 0.5, r['p_diss'], places=9)
        self.assertAlmostEqual(40.0 + r['p_diss'] * 50.0, r['tj'], places=9)
        self.assertAlmostEqual(3.3 * 0.5 / (5.0 * 0.5), r['efficiency'], places=9)
        self.assertAlmostEqual(125.0 - r['tj'], r['margin'], places=9)
        self.assertEqual('OK', r['verdict'])

    def test_fail_between_limit_and_tj_max(self):
        """Tj 落在 min(0.8·Tjmax,110) ~ Tjmax 之间必须 FAIL（旧逻辑会给 WARN）。"""
        # 选参数让 Tj = 110 ℃：Ta=25, P=1.7W, Rθja=50；Tjmax=125 → limit=min(100,110)=100
        r = ldo_design(5.0, 3.3, 1.0, 25.0, 50.0)
        self.assertAlmostEqual(25.0 + 1.7 * 50.0, r['tj'], places=6)
        self.assertGreater(r['tj'], 0.8 * 125.0)
        self.assertLess(r['tj'], 125.0)
        self.assertEqual('FAIL', r['verdict'])
        self.assertFalse(r['over_tj_max'])          # 没超 Tj(max)，只是越过判据线

    def test_fail_when_over_tj_max_and_copper_area_given(self):
        r = ldo_design(12.0, 3.3, 0.5, 40.0, 60.0)
        self.assertGreater(r['tj'], 125.0)
        self.assertEqual('FAIL', r['verdict'])
        # θja 上限反解：(Tjmax−Ta)/P
        self.assertAlmostEqual((125.0 - 40.0) / r['p_diss'], r['rth_ja_max'], places=9)
        self.assertGreater(r['copper_area_cm2'], 0)

    def test_custom_tj_max_changes_threshold(self):
        """Tj=110：125℃ 器件 limit=min(100,110)=100 → FAIL；150℃ 器件 limit=min(120,110)=110 → OK。"""
        r125 = ldo_design(5.0, 3.3, 1.0, 25.0, 50.0)
        r150 = ldo_design(5.0, 3.3, 1.0, 25.0, 50.0, tj_max=150.0)
        self.assertAlmostEqual(100.0, r125['tj_limit'], places=6)
        self.assertAlmostEqual(110.0, r150['tj_limit'], places=6)
        self.assertEqual('FAIL', r125['verdict'])
        self.assertEqual('OK', r150['verdict'])          # 110 <= limit 110（边界取等号）

    def test_tj_at_112_fails_on_150c_part(self):
        """150℃ 器件：0.8·Tjmax=120 会被 110℃ 硬顶压到 110，Tj=112 → FAIL（旧逻辑 WARN）。"""
        # Ta=27, P=(5−3.3)·1.0=1.7W, Rθja=50 → Tj=27+85=112
        r = ldo_design(5.0, 3.3, 1.0, 27.0, 50.0, tj_max=150.0)
        self.assertAlmostEqual(112.0, r['tj'], places=6)
        self.assertAlmostEqual(120.0, r['tj_limit_from_frac'], places=6)
        self.assertAlmostEqual(110.0, r['tj_limit'], places=6)   # 双读取低
        self.assertAlmostEqual(110.0, r['tj_limit_abs'], places=6)
        self.assertEqual('FAIL', r['verdict'])
        self.assertFalse(r['over_tj_max'])               # 未超 Tj(max)=150

    def test_limit_is_the_lower_of_two_ceilings(self):
        """125℃ 器件由 0.8·Tjmax=100 生效；150℃ 器件由 110℃ 硬顶生效。"""
        r125 = ldo_design(5.0, 3.3, 0.5, 40.0, 50.0)
        r150 = ldo_design(5.0, 3.3, 0.5, 40.0, 50.0, tj_max=150.0)
        self.assertEqual('0.8·Tj(max)', r125['tj_limit_binding'])
        self.assertEqual('110°C 硬顶', r150['tj_limit_binding'])
        self.assertAlmostEqual(82.5, r125['tj'], places=6)
        self.assertEqual('OK', r125['verdict'])
        self.assertAlmostEqual(100.0 - 82.5, r125['margin_to_limit'], places=6)

    def test_over_tj_max_is_flagged(self):
        """超过 Tj(max) 时除 FAIL 外还要标出来。"""
        r = ldo_design(12.0, 3.3, 0.5, 40.0, 60.0)
        self.assertTrue(r['over_tj_max'])
        self.assertEqual('FAIL', r['verdict'])
        self.assertTrue(any('超 Tj(max)' in note for note in r['notes']))

    def test_case_temperature_path_is_independent(self):
        r = ldo_design(5.0, 3.3, 0.5, 25.0, 50.0, rth_jc=5.0, tc=70.0)
        self.assertAlmostEqual(70.0 + r['p_diss'] * 5.0, r['tj_case'], places=9)
        self.assertAlmostEqual(max(r['tj'], r['tj_case']), r['tj_gov'], places=9)

    def test_rejects_vin_below_vout(self):
        with self.assertRaises(InputError):
            ldo_design(3.3, 5.0, 0.5, 25.0, 50.0)

    def test_rejects_non_positive_rth(self):
        with self.assertRaises(InputError):
            ldo_design(5.0, 3.3, 0.5, 25.0, 0.0)

    def test_copper_fit_round_trips(self):
        for area in (0.0, 2.0, 6.45):
            self.assertAlmostEqual(
                area, area_for_theta(theta_ja_for_area(area)), places=9)
        self.assertIsNone(area_for_theta(5.0))     # 低于拟合下限


class BuckIoutMaxTests(unittest.TestCase):
    def test_matches_buck_design_formula(self):
        """ΔIL=(Vinmax−Vout)·D/(L·fsw)，D=Vout/(Vinmax·η)，Ioutmax=ILIM−ΔIL/2。"""
        r = buck_iout_max(24.0, 5.0, 10e-6, 500e3, 4.5)
        d = 5.0 / (24.0 * 0.9)
        self.assertAlmostEqual(d, r['duty'], places=9)
        d_il = (24.0 - 5.0) * d / (10e-6 * 500e3)
        self.assertAlmostEqual(d_il, r['d_il'], places=9)
        self.assertAlmostEqual(4.5 - d_il / 2, r['iout_max'], places=9)
        self.assertAlmostEqual(d_il / 2, r['delta_vs_ilim'], places=9)
        self.assertEqual('OK', r['verdict'])

    def test_smaller_inductor_reduces_output_capability(self):
        small = buck_iout_max(24.0, 5.0, 4.7e-6, 500e3, 4.5)
        big = buck_iout_max(24.0, 5.0, 22e-6, 500e3, 4.5)
        self.assertLess(small['iout_max'], big['iout_max'])

    def test_flags_shortfall_against_nominal(self):
        r = buck_iout_max(24.0, 5.0, 4.7e-6, 500e3, 4.5, iout_nominal=4.5)
        self.assertEqual('FAIL', r['verdict'])
        self.assertAlmostEqual(4.5 - r['iout_max'], r['delta_vs_nominal'], places=9)
        self.assertTrue(r['notes'])

    def test_rejects_ilim_below_half_ripple(self):
        r = buck_iout_max(24.0, 5.0, 1e-6, 100e3, 0.05)
        self.assertLessEqual(r['iout_max'], 0)
        self.assertEqual('FAIL', r['verdict'])

    def test_rejects_vin_below_vout(self):
        with self.assertRaises(InputError):
            buck_iout_max(3.3, 5.0, 10e-6, 500e3, 4.5)


class CrystalTests(unittest.TestCase):
    def test_load_caps_and_gmcrit(self):
        """C1=C2=2(CL−Cs)；gmcrit=4·ESR·(2πF)²·(C0+CL)²。"""
        r = crystal_design(12.0, 3.0, 40.0, 8e6, cs_pf=5.0, gm_ma_v=2.0)
        self.assertAlmostEqual(2 * (12.0 - 5.0), r['c1_pf'], places=9)
        self.assertAlmostEqual(r['c1_pf'], r['c2_pf'], places=12)
        omega = 2 * math.pi * 8e6
        gmcrit = 4 * 40.0 * omega ** 2 * ((3.0 + 12.0) * 1e-12) ** 2
        self.assertAlmostEqual(gmcrit * 1e3, r['gmcrit_ma_v'], places=12)
        self.assertAlmostEqual(5 * gmcrit * 1e3, r['gm_required_ma_v'], places=12)
        self.assertAlmostEqual(2e-3 / gmcrit, r['gm_ratio'], places=6)
        self.assertEqual('OK', r['verdict'])

    def test_fails_when_gm_margin_below_five(self):
        r = crystal_design(12.0, 3.0, 40.0, 8e6, gm_ma_v=0.2)
        self.assertLess(r['gm_ratio'], 5.0)
        self.assertEqual('FAIL', r['verdict'])

    def test_drive_level_and_limit(self):
        r = crystal_design(12.0, 3.0, 40.0, 8e6, irms_ma=1.0, dl_max_uw=100.0)
        self.assertAlmostEqual(1e-3 ** 2 * 40.0, r['drive_level_w'], places=15)
        self.assertAlmostEqual(40.0, r['drive_level_uw'], places=9)
        self.assertEqual('OK', r['verdict'])
        over = crystal_design(12.0, 3.0, 40.0, 8e6, irms_ma=2.0, dl_max_uw=100.0)
        self.assertEqual('FAIL', over['verdict'])   # 4mA²·40Ω = 160µW

    def test_rejects_cl_below_stray_capacitance(self):
        with self.assertRaises(InputError):
            crystal_design(5.0, 3.0, 40.0, 8e6, cs_pf=5.0)

    def test_rejects_non_positive_esr(self):
        with self.assertRaises(InputError):
            crystal_design(12.0, 3.0, 0.0, 8e6)


class I2cTests(unittest.TestCase):
    def _args(self, **kw):
        base = dict(vdd=3.3, tr_s=300e-9, cb_f=200e-12, vol=0.4, iol_a=3e-3)
        base.update(kw)
        return base

    def test_pullup_window_formulas(self):
        """Rp(max)=tr/(0.8473·Cb)；Rp(min)=(VDD−VOL)/IOL。"""
        r = i2c_design(**self._args())
        self.assertAlmostEqual(300e-9 / (0.8473 * 200e-12), r['rp_max_ohm'], places=6)
        self.assertAlmostEqual((3.3 - 0.4) / 3e-3, r['rp_min_ohm'], places=9)
        self.assertLess(r['rp_min_ohm'], r['rp_max_ohm'])
        self.assertTrue(r['rp_e24_options_ohm'])
        self.assertGreaterEqual(r['rp_recommended_ohm'], r['rp_min_ohm'])
        self.assertLessEqual(r['rp_recommended_ohm'], r['rp_max_ohm'])

    def test_exact_limit_rise_time_is_not_a_failure(self):
        """tr 恰好等于模式上限时不应因浮点毛刺误判 FAIL。"""
        r = i2c_design(**self._args())
        self.assertEqual(300.0, r['tr_ns'])
        self.assertNotEqual('FAIL', r['verdict'])

    def test_fails_when_rise_time_exceeds_mode(self):
        r = i2c_design(**self._args(tr_s=500e-9))
        self.assertEqual('FAIL', r['verdict'])
        self.assertTrue(any('tr 上限' in note for note in r['notes']))

    def test_fails_when_bus_capacitance_exceeds_mode(self):
        r = i2c_design(**self._args(cb_f=600e-12))
        self.assertEqual('FAIL', r['verdict'])
        self.assertTrue(any('总线电容上限' in note for note in r['notes']))

    def test_fails_when_window_is_empty(self):
        # tr 短、Cb 大、IOL 小 → 下界 > 上界
        r = i2c_design(vdd=3.3, tr_s=120e-9, cb_f=200e-12, vol=0.4,
                       iol_a=3e-3, mode='fm+')
        self.assertGreater(r['rp_min_ohm'], r['rp_max_ohm'])
        self.assertEqual('FAIL', r['verdict'])

    def test_rejects_vdd_not_above_vol(self):
        with self.assertRaises(InputError):
            i2c_design(vdd=0.4, tr_s=300e-9, cb_f=200e-12, vol=0.4, iol_a=3e-3)

    def test_rejects_unknown_mode(self):
        with self.assertRaises(InputError):
            i2c_design(**self._args(mode='ultra'))


class EsrWindowTests(unittest.TestCase):
    def test_esr_ripple_with_actual_inductor(self):
        r = esr_window(24.0, 5.0, 3.0, 500e3, 0.05, 0.01, inductor_h=10e-6)
        d = 5.0 / (24.0 * 0.9)
        d_il = (24.0 - 5.0) * d / (10e-6 * 500e3)
        self.assertAlmostEqual(d_il, r['d_il'], places=9)
        self.assertAlmostEqual(0.01 * d_il, r['dv_esr'], places=12)
        self.assertEqual('l', r['d_il_source'])
        self.assertEqual('OK', r['verdict'])

    def test_falls_back_to_ripple_ratio_without_inductor(self):
        r = esr_window(24.0, 5.0, 3.0, 500e3, 0.05, 0.01, ripple_ratio=0.3)
        self.assertAlmostEqual(0.9, r['d_il'], places=9)
        self.assertEqual('ripple_ratio', r['d_il_source'])

    def test_fails_when_esr_ripple_exceeds_target(self):
        r = esr_window(24.0, 5.0, 3.0, 500e3, 0.005, 0.05, inductor_h=10e-6)
        self.assertGreater(r['dv_total'], r['dvout_target'])
        self.assertEqual('FAIL', r['verdict'])

    def test_includes_capacitive_component(self):
        r = esr_window(24.0, 5.0, 3.0, 500e3, 0.05, 0.01,
                       inductor_h=10e-6, cout_f=44e-6)
        self.assertAlmostEqual(r['d_il'] / (8 * 500e3 * 44e-6), r['dv_cap'], places=12)
        self.assertAlmostEqual(r['dv_esr'] + r['dv_cap'], r['dv_total'], places=12)

    def test_rejects_zero_target_ripple(self):
        with self.assertRaises(InputError):
            esr_window(24.0, 5.0, 3.0, 500e3, 0.0, 0.01)


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT)] + list(args),
            capture_output=True, text=True, encoding='utf-8', errors='replace',
        )

    def test_json_output_is_valid(self):
        proc = self.run_cli('buck', '--vin-min', '9', '--vin-max', '24',
                            '--vout', '5', '--iout', '3', '--fsw-khz', '500', '--json')
        self.assertEqual(0, proc.returncode, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual('buck', data['topology'])
        self.assertIn('l_calc_h', data)

    def test_invalid_input_exits_2(self):
        proc = self.run_cli('buck', '--vin-min', '3', '--vin-max', '3.3',
                            '--vout', '5', '--iout', '1', '--fsw-khz', '500')
        self.assertEqual(2, proc.returncode)
        self.assertIn('输入错误', proc.stderr)

    def test_flyback_cli_accepts_ac_rms(self):
        proc = self.run_cli('flyback', '--ac-min', '85', '--ac-max', '265',
                            '--vout', '12', '--iout', '2', '--fsw-khz', '65', '--json')
        self.assertEqual(0, proc.returncode, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual('flyback', data['topology'])
        self.assertAlmostEqual(0.45, data['duty_max'], places=6)
        self.assertIn('r_clamp_ohm', data)

    def test_flyback_cli_requires_voltage_pair(self):
        proc = self.run_cli('flyback', '--vout', '12', '--iout', '2', '--fsw-khz', '65')
        self.assertEqual(2, proc.returncode)
        self.assertIn('输入错误', proc.stderr)

    def test_all_subcommand_runs(self):
        proc = self.run_cli('all', '--vin-min', '9', '--vin-max', '24',
                            '--vout', '5', '--iout', '3', '--fsw-khz', '500',
                            '--vfb', '0.8')
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertIn('Buck 功率级', proc.stdout)
        self.assertIn('输入电容', proc.stdout)
        self.assertIn('输出电容', proc.stdout)
        self.assertIn('反馈分压', proc.stdout)

    def test_all_cli_cin_uses_vin_min(self):
        """all 子命令里的输入电容同样必须按 VIN(min) 算 D，并给口径。"""
        proc = self.run_cli('all', '--vin-min', '9', '--vin-max', '24',
                            '--vout', '5', '--iout', '3', '--fsw-khz', '500', '--json')
        self.assertEqual(0, proc.returncode, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertAlmostEqual(18.9, data['cin']['cin_min_uf'], delta=0.5)
        self.assertAlmostEqual(0.2315, data['buck']['duty'], places=3)   # Buck 仍用 VIN(max)
        basis = data['basis']
        self.assertEqual('vin_min', basis['duty_at'])
        self.assertAlmostEqual(9.0, basis['vin_used'], places=6)
        self.assertEqual('vin_max', basis['buck_duty_at'])
        self.assertAlmostEqual(24.0, basis['buck_vin_used'], places=6)
        self.assertAlmostEqual(0.60, basis['cap_voltage_derating'], places=6)
        self.assertAlmostEqual(0.80, basis['ceramic_bias_derating'], places=6)

    def test_cin_cli_json_and_duty_point(self):
        proc = self.run_cli('cin', '--vin-min', '9', '--vin-max', '24', '--vout', '5',
                            '--iout', '3', '--fsw-khz', '500', '--ripple-pp', '75', '--json')
        self.assertEqual(0, proc.returncode, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertAlmostEqual(18.9, data['cin_min_uf'], delta=0.5)
        self.assertAlmostEqual(40.0, data['vrating_min'], places=6)   # 24/0.6
        self.assertEqual('vin_min', data['basis']['duty_at'])
        self.assertAlmostEqual(9.0, data['basis']['vin_used'], places=6)
        self.assertAlmostEqual(0.60, data['basis']['cap_voltage_derating'], places=6)
        self.assertAlmostEqual(0.80, data['basis']['ceramic_bias_derating'], places=6)

    def test_cin_cli_text_prints_duty_point(self):
        proc = self.run_cli('cin', '--vin-min', '9', '--vin-max', '24', '--vout', '5',
                            '--iout', '3', '--fsw-khz', '500')
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertIn('D used = 0.6173', proc.stdout)
        self.assertIn('(at VIN=9 V)', proc.stdout)

    def test_cin_cli_invalid_input_exits_2(self):
        proc = self.run_cli('cin', '--vout', '5', '--iout', '3', '--fsw-khz', '500')
        self.assertEqual(2, proc.returncode)
        self.assertIn('输入错误', proc.stderr)

    def test_cout_cli_has_basis(self):
        proc = self.run_cli('cout', '--vin', '24', '--vout', '5', '--iout', '3',
                            '--fsw-khz', '500', '--json')
        self.assertEqual(0, proc.returncode, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual('vin_max', data['basis']['duty_at'])
        self.assertAlmostEqual(24.0, data['basis']['vin_used'], places=6)

    def test_ldo_cli_text_prints_limit(self):
        proc = self.run_cli('ldo', '--vin', '5', '--vout', '3.3', '--iout', '1.0',
                            '--ta', '27', '--rth-ja', '50', '--tj-max', '150')
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertIn('limit = min(0.8·Tj(max), 110°C) = min(120, 110) = 110', proc.stdout)
        self.assertIn('FAIL', proc.stdout)

    def test_ldo_cli_basis_limit(self):
        proc = self.run_cli('ldo', '--vin', '5', '--vout', '3.3', '--iout', '1.0',
                            '--ta', '27', '--rth-ja', '50', '--tj-max', '150', '--json')
        self.assertEqual(0, proc.returncode, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertAlmostEqual(112.0, data['tj'], places=6)
        self.assertAlmostEqual(110.0, data['basis']['tj_limit'], places=6)
        self.assertAlmostEqual(150.0, data['basis']['tj_max'], places=6)
        self.assertEqual('FAIL', data['verdict'])

    def test_ldo_cli_json(self):
        proc = self.run_cli('ldo', '--vin', '5', '--vout', '3.3', '--iout', '0.5',
                            '--ta', '40', '--rth-ja', '50', '--json')
        self.assertEqual(0, proc.returncode, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual('ldo', data['topology'])
        self.assertAlmostEqual(0.85, data['p_diss'], places=6)
        self.assertAlmostEqual(82.5, data['tj'], places=6)
        self.assertEqual('OK', data['verdict'])

    def test_ldo_cli_invalid_input_exits_2(self):
        proc = self.run_cli('ldo', '--vin', '3.3', '--vout', '5', '--iout', '0.1',
                            '--ta', '25', '--rth-ja', '50')
        self.assertEqual(2, proc.returncode)
        self.assertIn('输入错误', proc.stderr)

    def test_iout_max_cli_json(self):
        proc = self.run_cli('iout-max', '--vin-max', '24', '--vout', '5',
                            '--l', '10', '--fsw-khz', '500', '--ilim', '4.5',
                            '--iout-nominal', '3', '--json')
        self.assertEqual(0, proc.returncode, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertAlmostEqual(4.5 - data['d_il'] / 2, data['iout_max'], places=9)
        self.assertIn('delta_vs_nominal', data)

    def test_iout_max_cli_invalid_input_exits_2(self):
        proc = self.run_cli('iout-max', '--vin-max', '3.3', '--vout', '5',
                            '--l', '10', '--fsw-khz', '500', '--ilim', '4.5')
        self.assertEqual(2, proc.returncode)
        self.assertIn('输入错误', proc.stderr)

    def test_crystal_cli_json(self):
        proc = self.run_cli('crystal', '--cl', '12', '--c0', '3', '--esr', '40',
                            '--freq-mhz', '8', '--gm-ma-v', '2', '--json')
        self.assertEqual(0, proc.returncode, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertAlmostEqual(14.0, data['c1_pf'], places=9)
        self.assertEqual('OK', data['verdict'])

    def test_crystal_cli_invalid_input_exits_2(self):
        proc = self.run_cli('crystal', '--cl', '4', '--c0', '3', '--esr', '40',
                            '--freq-mhz', '8', '--cs', '5')
        self.assertEqual(2, proc.returncode)
        self.assertIn('输入错误', proc.stderr)

    def test_i2c_cli_json(self):
        proc = self.run_cli('i2c', '--vdd', '3.3', '--tr-ns', '300',
                            '--cb-pf', '200', '--vol', '0.4', '--iol-ma', '3',
                            '--json')
        self.assertEqual(0, proc.returncode, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual('fast', data['mode'])
        self.assertAlmostEqual(300e-9 / (0.8473 * 200e-12), data['rp_max_ohm'], places=6)

    def test_i2c_cli_invalid_input_exits_2(self):
        proc = self.run_cli('i2c', '--vdd', '3.3', '--tr-ns', '300',
                            '--cb-pf', '0', '--vol', '0.4', '--iol-ma', '3')
        self.assertEqual(2, proc.returncode)
        self.assertIn('输入错误', proc.stderr)

    def test_esr_window_cli_json(self):
        proc = self.run_cli('esr-window', '--vin', '24', '--vout', '5',
                            '--iout', '3', '--fsw-khz', '500', '--dvout', '0.05',
                            '--esr', '0.01', '--l', '10', '--json')
        self.assertEqual(0, proc.returncode, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual('esr_window', data['topology'])
        self.assertIn('dv_esr', data)

    def test_esr_window_cli_invalid_input_exits_2(self):
        proc = self.run_cli('esr-window', '--vin', '5', '--vout', '24',
                            '--iout', '3', '--fsw-khz', '500', '--dvout', '0.05',
                            '--esr', '0.01')
        self.assertEqual(2, proc.returncode)
        self.assertIn('输入错误', proc.stderr)


if __name__ == '__main__':
    unittest.main()
