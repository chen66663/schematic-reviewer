import json
import math
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.trace_width import (  # noqa: E402
    InputError,
    current_for,
    to_mm,
    to_mil,
    via_current,
    via_section_mil2,
    width_for,
)

SCRIPT = ROOT / 'scripts' / 'trace_width.py'


class TraceFormulaTests(unittest.TestCase):
    def test_ipc2221_width_current_round_trip(self):
        # 1oz 外层、ΔT=10℃、3A → 约 54 mil；反过来应还原同一个电流
        width = width_for(3.0, 1.37, 10.0, 'outer')
        self.assertTrue(53.0 < width < 55.0, width)
        self.assertAlmostEqual(3.0, current_for(width, 1.37, 10.0, 'outer'), places=9)

    def test_inner_layer_carries_less_than_outer(self):
        outer = current_for(50.0, 1.37, 10.0, 'outer')
        inner = current_for(50.0, 1.37, 10.0, 'inner')
        self.assertLess(inner, outer)
        self.assertAlmostEqual(outer / 2.0, inner, places=9)

    def test_mil_mm_conversion(self):
        self.assertAlmostEqual(1.0, to_mm(to_mil(1.0)), places=12)
        self.assertAlmostEqual(1.27, to_mm(50.0), places=9)


class ViaTests(unittest.TestCase):
    def test_annular_section_formula(self):
        """A = π·((d/2+t)²−(d/2)²)，d 为孔径、t 为镀铜厚。"""
        drill_mm, plating_um = 0.3, 25.0
        r = to_mil(drill_mm) / 2.0
        t = to_mil(plating_um / 1000.0)
        expected = math.pi * ((r + t) ** 2 - r ** 2)
        self.assertAlmostEqual(expected, via_section_mil2(drill_mm, plating_um), places=12)

    def test_single_via_current_uses_ipc_coefficients(self):
        """过孔沿用外层 k=0.048 与 0.725 指数。"""
        section = via_section_mil2(0.3, 25.0)
        expected = 0.048 * 10.0 ** 0.44 * section ** 0.725
        self.assertAlmostEqual(expected, via_current(0.3, 25.0, 10.0), places=12)
        self.assertAlmostEqual(1.90, via_current(0.3, 25.0, 10.0), places=2)

    def test_bigger_drill_or_thicker_plating_carries_more(self):
        self.assertLess(via_current(0.2, 25.0, 10.0), via_current(0.3, 25.0, 10.0))
        self.assertLess(via_current(0.3, 25.0, 10.0), via_current(0.4, 25.0, 10.0))
        self.assertLess(via_current(0.3, 18.0, 10.0), via_current(0.3, 35.0, 10.0))


class TraceCliTests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT)] + list(args),
            capture_output=True, text=True, encoding='utf-8', errors='replace',
        )

    def test_width_json(self):
        proc = self.run_cli('width', '--current', '3', '--json')
        self.assertEqual(0, proc.returncode, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual('width', data['mode'])
        self.assertTrue(53.0 < data['width_min_mil'] < 55.0)
        # 建议线宽按 1.5x / 2x
        factors = [row['factor'] for row in data['suggestions']]
        self.assertEqual([1.5, 2.0], factors)
        self.assertAlmostEqual(data['width_min_mil'] * 2.0,
                               data['suggestions'][1]['mil'], places=9)

    def test_current_json(self):
        proc = self.run_cli('current', '--width', '50', '--json')
        self.assertEqual(0, proc.returncode, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual('current', data['mode'])
        self.assertAlmostEqual(2.83, data['current_a'], places=2)
        self.assertLess(data['half_width_current_a'], data['current_a'])

    def test_via_json_reports_needed_and_comparison(self):
        proc = self.run_cli('via', '--current', '3', '--drill-mm', '0.3',
                            '--plating-um', '25', '--count', '4', '--json')
        self.assertEqual(0, proc.returncode, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual('via', data['mode'])
        self.assertEqual(2, data['vias_needed'])
        self.assertEqual(4, data['vias_needed_2x'])
        self.assertEqual([0.2, 0.3, 0.4], [row['drill_mm'] for row in data['comparison']])
        self.assertAlmostEqual(data['per_via_a'] * 4, data['total_capacity_a'], places=9)
        self.assertTrue(data['ok'])

    def test_via_insufficient_count_is_flagged(self):
        proc = self.run_cli('via', '--current', '3', '--drill-mm', '0.3',
                            '--count', '1', '--json')
        self.assertEqual(0, proc.returncode, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertFalse(data['ok'])
        self.assertLess(data['margin_ratio'], 1.0)

    def test_via_human_output_mentions_2x_hint_once(self):
        proc = self.run_cli('via', '--current', '3', '--drill-mm', '0.3')
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertIn('过孔载流', proc.stdout)
        # 裕量提示只出现一次，不重复三次
        self.assertEqual(1, proc.stdout.count('IPC-2221 是保守下限'))

    def test_via_rejects_zero_drill(self):
        proc = self.run_cli('via', '--current', '3', '--drill-mm', '0')
        self.assertEqual(2, proc.returncode)
        self.assertIn('输入错误', proc.stderr)

    def test_width_rejects_zero_current(self):
        proc = self.run_cli('width', '--current', '0')
        self.assertEqual(2, proc.returncode)
        self.assertIn('输入错误', proc.stderr)

    def test_table_still_renders(self):
        proc = self.run_cli('table')
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertIn('| 线宽(mil) |', proc.stdout)
        self.assertIn('2oz', proc.stdout)


if __name__ == '__main__':
    unittest.main()
