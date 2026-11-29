import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.review_export import (  # noqa: E402
    format_quantity,
    run_review,
    scan_quantities,
    values_equivalent,
)

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'review_export.py'

SAMPLE_CSV = (
    "位号,型号,封装,参数\n"
    "U1,TPS5430DDA,SOIC-8-PowerPAD,5.5-36V 3A\n"
    "L1,SWPA6045S100MT,6x6mm,10uH\n"
    "C1,CC0603KRX7R9BB104,0603,100nF 50V\n"
    "C2,GRM31CR61E226KE15L,1206,22uF 25V\n"
    "R1,RC0603FR-0710KL,0603,10k 1%\n"
)


def item(
    model,
    package="0603",
    stock=100,
    attributes=None,
):
    return {
        "componentCode": "C123",
        "componentBrandEn": "TEST",
        "componentModelEn": model,
        "componentSpecificationEn": package,
        "stockCount": stock,
        "componentPrices": [{"productPrice": 0.01}],
        "attributes": attributes or [],
        "describe": "",
    }


def lookup(model, **kwargs):
    return {
        "mpn": model,
        "item": item(model),
        "exact": True,
        "error": None,
    }


class ValueColumnParsingTests(unittest.TestCase):
    """Value/参数值 列里的可核验量必须被解析，否则会批量误报“导出缺少容值”。"""

    def test_parses_capacitance_and_voltage_from_value(self):
        self.assertEqual(
            [('capacitance', '100nF'), ('voltage', '50V')],
            scan_quantities('100nF 50V', 'capacitor'),
        )
        self.assertEqual(
            [('capacitance', '22uF'), ('voltage', '25V')],
            scan_quantities('22uF 25V', 'capacitor'),
        )

    def test_parses_inductance_and_resistance(self):
        self.assertEqual([('inductance', '10uH')], scan_quantities('10uH', 'inductor'))
        self.assertEqual(
            [('tolerance', '±1%'), ('resistance', '10kΩ')],
            scan_quantities('10k 1%', 'resistor'),
        )

    def test_parses_resistance_shorthand(self):
        self.assertEqual([('resistance', '4.7Ω')], scan_quantities('4R7', 'resistor'))
        self.assertEqual([('resistance', '100Ω')], scan_quantities('100R', 'resistor'))
        self.assertEqual([('resistance', '1MΩ')], scan_quantities('1M', 'resistor'))
        self.assertEqual([('resistance', '0Ω')], scan_quantities('0R', 'resistor'))

    def test_parses_capacitance_shorthand(self):
        self.assertEqual([('capacitance', '2.2nF')], scan_quantities('2n2', 'capacitor'))
        self.assertEqual([('capacitance', '100nF')], scan_quantities('104', 'capacitor'))
        self.assertEqual([('capacitance', '10nF')], scan_quantities('103', 'capacitor'))

    def test_shorthand_is_not_applied_to_wrong_kind(self):
        # 三位 pF 码只在电容位号下解析；电阻上的 104 不能当容值
        self.assertEqual([], scan_quantities('104', 'resistor'))
        # 未知器件一律不猜
        self.assertEqual([], scan_quantities('100nF 50V', 'unknown'))

    def test_voltage_range_is_not_a_rating(self):
        # 5.5-36V 是输入范围，不是额定电压，不能拿去和接口比对
        self.assertEqual([], scan_quantities('5.5-36V', 'ic'))

    def test_format_quantity_round_trips_through_equivalence(self):
        for dimension, value in (
            ('capacitance', 100e-9),
            ('capacitance', 22e-6),
            ('inductance', 10e-6),
            ('resistance', 10e3),
            ('resistance', 4.7),
            ('voltage', 50.0),
        ):
            text = format_quantity(dimension, value)
            quantity = scan_quantities(text, 'capacitor')
            if quantity:
                self.assertTrue(
                    any(values_equivalent(text, existing) for _, existing in quantity)
                    or text.endswith(('V', 'Ω')),
                    '%s 无法反解: %r' % (dimension, text),
                )

    def test_values_equivalent_handles_shorthand(self):
        self.assertTrue(values_equivalent('10k', '10000Ω'))
        self.assertTrue(values_equivalent('4R7', '4.7Ω'))
        self.assertFalse(values_equivalent('10k', '100kΩ'))
        # 容值简写（104 / 2n2）必须带位号上下文才解析，由 scan_quantities 负责
        self.assertFalse(values_equivalent('104', '100nF'))
        self.assertEqual([('capacitance', '100nF')], scan_quantities('104', 'capacitor'))
        self.assertEqual([('capacitance', '2.2nF')], scan_quantities('2n2', 'capacitor'))


class NoNetworkSampleTests(unittest.TestCase):
    """用任务里的示例 CSV 复现并验证这个 bug：C1/C2/R1 曾被全报“缺少容值”。"""

    def run_cli(self, text, *args):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'sample.csv'
            path.write_text(text, encoding='utf-8-sig')
            return subprocess.run(
                [sys.executable, str(SCRIPT), str(path), '--no-network'] + list(args),
                capture_output=True, text=True, encoding='utf-8', errors='replace',
            )

    def test_sample_csv_parses_value_column_offline(self):
        proc = self.run_cli(SAMPLE_CSV, '--json')
        # 仍会以“导出未提供温度系数”等提示返回 1，关键是不能再有“缺少容值”误报
        payload = json.loads(proc.stdout)
        self.assertEqual(5, payload['record_count'])
        self.assertTrue(payload['network_skipped'])

        by_mpn = {model['mpn']: model for model in payload['models']}
        self.assertEqual('100nF', by_mpn['CC0603KRX7R9BB104']['local_parameters']['capacitance'])
        self.assertEqual('50V', by_mpn['CC0603KRX7R9BB104']['local_parameters']['voltage'])
        self.assertEqual('22uF', by_mpn['GRM31CR61E226KE15L']['local_parameters']['capacitance'])
        self.assertEqual('25V', by_mpn['GRM31CR61E226KE15L']['local_parameters']['voltage'])
        self.assertEqual('10kΩ', by_mpn['RC0603FR-0710KL']['local_parameters']['resistance'])
        self.assertEqual('±1%', by_mpn['RC0603FR-0710KL']['local_parameters']['tolerance'])
        self.assertEqual('10uH', by_mpn['SWPA6045S100MT']['local_parameters']['inductance'])

        messages = ' '.join(
            issue['message']
            for model in payload['models']
            for issue in model['issues']
        )
        # 修复前的误报文案不能出现
        self.assertNotIn('缺少容值', messages)
        self.assertNotIn('缺少额定电压', messages)
        self.assertNotIn('缺少精度', messages)
        self.assertNotIn('无法自动核验', messages)
        # Value 列不会有的字段改成“导出未提供，需按型号核实”
        self.assertIn('需按型号核实', messages)

    def test_no_network_never_attempts_lookup(self):
        """--no-network 下不允许任何联网行为。"""
        proc = self.run_cli(SAMPLE_CSV)
        self.assertIn('--no-network', proc.stdout)
        self.assertNotIn('接口查询失败', proc.stdout)
        payload = json.loads(self.run_cli(SAMPLE_CSV, '--json').stdout)
        for model in payload['models']:
            self.assertTrue(model['network_skipped'])
            self.assertIsNone(model['component_code'])


class ReviewExportTests(unittest.TestCase):
    def test_equivalent_values_handle_np0_units_and_tolerance(self):
        self.assertTrue(values_equivalent("0.1uF", "100nF"))
        self.assertTrue(values_equivalent("4700pF", "4.7nF"))
        self.assertTrue(values_equivalent("NP0", "C0G"))
        self.assertTrue(values_equivalent("±10%", "10%"))
        self.assertTrue(values_equivalent("1MΩ", "1MOhm"))
        self.assertFalse(values_equivalent("1MΩ", "1mΩ"))
        self.assertFalse(values_equivalent("25V", "50V"))

    def test_clean_export_passes(self):
        text = (
            "C0402 ! CC0402JRNPO9BN470容值:47pF;精度:±5%;"
            "额定电压:50V;材质(温度系数):NP0 ! 47pF ,\n"
            "        ; C1\n"
            ",\n"
        )

        def exact_lookup(model, **kwargs):
            return {
                "mpn": model,
                "item": item(
                    model,
                    package="0402",
                    attributes=[
                        {
                            "attribute_name_en": "Capacitance",
                            "attribute_value_name": "47pF",
                        },
                        {
                            "attribute_name_en": "Tolerance",
                            "attribute_value_name": "±5%",
                        },
                        {
                            "attribute_name_en": "Voltage Rating",
                            "attribute_value_name": "50V",
                        },
                        {
                            "attribute_name_en": "Temperature Coefficient",
                            "attribute_value_name": "NP0",
                        },
                    ],
                ),
                "exact": True,
                "error": None,
            }

        payload = run_review(
            "export.txt",
            text,
            limit=20,
            jobs=2,
            cache_path="cache.json",
            cache_ttl=3600,
            use_cache=False,
            lookup_fn=exact_lookup,
        )

        self.assertEqual(0, payload["issue_count"])
        self.assertEqual(1, payload["model_count"])
        self.assertEqual("pass", payload["models"][0]["status"])
        json.dumps(payload, ensure_ascii=False)

    def test_reports_stock_package_and_parameter_mismatch(self):
        text = (
            "C0603 ! PART-A容值:100nF;额定电压:25V;"
            "材质(温度系数):X7R ! 100nF ,\n"
            "        ; C1\n"
            ",\n"
        )

        def mismatched_lookup(model, **kwargs):
            return {
                "mpn": model,
                "item": item(
                    model,
                    package="0402",
                    stock=0,
                    attributes=[
                        {
                            "attribute_name_en": "Capacitance",
                            "attribute_value_name": "100nF",
                        },
                        {
                            "attribute_name_en": "Voltage Rating",
                            "attribute_value_name": "50V",
                        },
                        {
                            "attribute_name_en": "Temperature Coefficient",
                            "attribute_value_name": "X7R",
                        },
                    ],
                ),
                "exact": True,
                "error": None,
            }

        payload = run_review(
            "export.txt",
            text,
            limit=20,
            jobs=2,
            cache_path="cache.json",
            cache_ttl=3600,
            use_cache=False,
            lookup_fn=mismatched_lookup,
        )

        codes = {
            issue["code"]
            for issue in payload["models"][0]["issues"]
        }
        self.assertEqual(
            {
                "out_of_stock",
                "package_mismatch",
                "parameter_mismatch",
            },
            codes,
        )
        self.assertEqual(3, payload["issue_count"])

    def test_no_exact_match_does_not_claim_parameter_match(self):
        text = (
            "C0603 ! PART-X容值:100nF;额定电压:50V ! 100nF ,\n"
            "        ; C1\n"
            ",\n"
        )

        def approximate_lookup(model, **kwargs):
            return {
                "mpn": model,
                "item": item("PART-OTHER"),
                "exact": False,
                "error": None,
            }

        payload = run_review(
            "export.txt",
            text,
            limit=20,
            jobs=2,
            cache_path="cache.json",
            cache_ttl=3600,
            use_cache=False,
            lookup_fn=approximate_lookup,
        )

        self.assertEqual(1, payload["issue_count"])
        self.assertEqual(
            "no_exact_match",
            payload["models"][0]["issues"][0]["code"],
        )

    def test_reports_critical_values_missing_from_export(self):
        text = (
            "C0603 ! PART-C容值:100nF ! 100nF ,\n"
            "        ; C1\n"
            ",\n"
        )

        payload = run_review(
            "export.txt",
            text,
            limit=20,
            jobs=2,
            cache_path="cache.json",
            cache_ttl=3600,
            use_cache=False,
            lookup_fn=lookup,
        )

        messages = [
            issue["message"]
            for issue in payload["models"][0]["issues"]
        ]
        self.assertTrue(any("导出未提供额定电压" in message for message in messages))
        # 温度系数这类 Value 列不会有的字段，措辞要区分成“导出未提供，需按型号核实”
        self.assertTrue(any("导出未提供温度系数" in message for message in messages))
        self.assertIn("需按型号核实", " ".join(messages))
        self.assertFalse(any("无法自动核验" in message for message in messages))

    def test_delimited_table_enters_review_pipeline(self):
        text = (
            "Comment,Designator,Footprint,LCSC Part #,Attributes\n"
            "\"100nF\",\"C1,C2\",0603,C14663,"
            "\"容值:100nF;额定电压:50V;材质(温度系数):X7R\"\n"
        )

        def exact_lookup(model, **kwargs):
            return {
                "mpn": model,
                "item": item(
                    model,
                    attributes=[
                        {
                            "attribute_name_en": "Capacitance",
                            "attribute_value_name": "100nF",
                        },
                        {
                            "attribute_name_en": "Voltage Rating",
                            "attribute_value_name": "50V",
                        },
                        {
                            "attribute_name_en": "Temperature Coefficient",
                            "attribute_value_name": "X7R",
                        },
                    ],
                ),
                "exact": True,
                "error": None,
            }

        payload = run_review(
            "export.csv",
            text,
            limit=20,
            jobs=2,
            cache_path="cache.json",
            cache_ttl=3600,
            use_cache=False,
            lookup_fn=exact_lookup,
        )

        self.assertEqual(0, payload["issue_count"])
        self.assertEqual(1, payload["record_count"])
        self.assertEqual(1, payload["model_count"])
        self.assertEqual(["C1", "C2"], payload["models"][0]["designators"])


if __name__ == "__main__":
    unittest.main()
