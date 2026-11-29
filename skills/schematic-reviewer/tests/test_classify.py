import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.classify import (  # noqa: E402
    CARD_CATALOG,
    CARD_ORDER,
    InputError,
    MODULE_TYPES,
    classify_facts,
    classify_text,
    extract_facts,
    looks_like_model,
)

SCRIPT = ROOT / 'scripts' / 'classify.py'


# ---------------------------------------------------------------- 样例输入
# 全部为手工编写的最小片段，不依赖网络，也不依赖仓库里其它样例文件。

PURE_DCDC_TEXT = '''U3 TPS5430DDA
L1 15uH
C3 10uF
net SW
net BST
net VIN_24V
net VOUT_5V
'''

FLYBACK_TEL = '''$PACKAGES
SOT-23-6 ! OB2263 ! {Value}; U5
DIP-4 ! PC817 ! {Value}; U6
SOT-23 ! TL431 ! {Value}; U7
TO-220 ! 7N60 ! {Value}; Q1
EE25 ! TRANSFORMER-12V2A ! {Value}; T1
,
$NETS
DRAIN; T1.1 , Q1.2
VOR; T1.2 , D1.1
CS; Q1.3 , R3.1
COMP; U5.4 , C5.1
PRI_GND; C1.2 , R3.2
SEC_GND; C6.2 , U6.2
,
$END
'''

MCU_BOM_CSV = '''Comment,Designator,Footprint,LCSC Part #
STM32F103C8T6,U1,LQFP-48,C8734
8MHz,Y1,HC-49S,C11111
22pF,"C1,C2",0603,C14663
10k,R1,0603,C98220
TPS5430DDA,U3,SOIC-8,C1234
'''

MIXED_TEXT = 'STM32F103 + TPS5430 + OB2263'

# 恒加载 / 只按需加载的卡（加新卡时只改这两处，不必逐个测试改断言）
ALWAYS_LOADED = ('00-core', '13-derating')
ON_DEMAND_ONLY = ('11-review-process', '12-dft-dfm')
# 卡名与相对顺序的约定：允许中间插入新卡，但相对顺序不得变
REQUIRED_CARD_ORDER = (
    '00-core', '01-dcdc', '02-flyback', '03-ldo-power',
    '04-mcu-clock', '05-interface', '06-protection-esd',
    '07-analog-sensor', '08-power-path', '09-bom-sourcing',
    '11-review-process', '12-dft-dfm', '13-derating', '10-ti-worked-examples',
)


def assert_universal_cards(test, payload):
    """00-core / 13-derating 恒进 needed；11-review-process 与 12-dft-dfm 永不自动加载。

    只看"在不在"，不看前缀顺序：模块卡按 CARD_ORDER 排在 11 前面，
    断言 cards[:N] 会被任何新插入的卡打翻。
    """
    for card in ALWAYS_LOADED:
        test.assertIn(card, payload['cards'])
    for card in ON_DEMAND_ONLY:
        test.assertNotIn(card, payload['cards'])
        test.assertIn(card, payload['skipped_cards'])


class CardCatalogTests(unittest.TestCase):
    def test_catalog_matches_required_card_names(self):
        """卡片名与相对顺序必须与 SKILL.md / 任务书约定一致（允许中间插新卡）。"""
        indexes = []
        for card in REQUIRED_CARD_ORDER:
            self.assertIn(card, CARD_ORDER)
            indexes.append(CARD_ORDER.index(card))
        self.assertEqual(sorted(indexes), indexes, '卡片相对顺序不符：%s' % list(CARD_ORDER))
        self.assertEqual(CARD_ORDER, tuple(CARD_CATALOG))

    def test_always_loaded_cards_are_always_needed(self):
        """00-core / 11-review-process / 13-derating 恒加载；12-dft-dfm 只按需加载。"""
        for text in ('net SDA', MIXED_TEXT, MCU_BOM_CSV, 'U1 TPS5430DDA'):
            payload = classify_text(text)
            assert_universal_cards(self, payload)
            self.assertEqual('00-core', payload['cards'][0], text)

    def test_every_card_has_positive_token_estimate(self):
        for name, entry in CARD_CATALOG.items():
            self.assertGreater(entry['tokens'], 0, name)
            self.assertTrue(entry['title'], name)
            self.assertTrue(entry.get('path') or entry.get('references'), name)

    def test_every_module_type_routes_to_known_cards(self):
        self.assertEqual(
            {
                'dcdc_buck', 'dcdc_boost', 'ldo', 'flyback', 'mcu',
                'interface_i2c', 'interface_can', 'interface_rs485',
                'interface_usb', 'clock', 'protection_esd', 'power_path',
                'motor_relay', 'analog_sensor', 'charger',
            },
            set(MODULE_TYPES),
        )
        for text in (PURE_DCDC_TEXT, FLYBACK_TEL, MCU_BOM_CSV, MIXED_TEXT):
            payload = classify_text(text)
            for module in payload['modules']:
                self.assertTrue(module['cards'])
                for card in module['cards']:
                    self.assertIn(card, CARD_CATALOG)


class SingleTypeTests(unittest.TestCase):
    """每种模块类型至少一条正例。"""

    def assert_routes_to(self, text, module_type, card):
        payload = classify_text(text)
        found = [item for item in payload['modules'] if item['type'] == module_type]
        self.assertTrue(found, '%s 未识别；实际 %s' % (module_type, [m['type'] for m in payload['modules']]))
        self.assertIn(card, payload['cards'])
        return found[0]

    def test_dcdc_buck(self):
        module = self.assert_routes_to(PURE_DCDC_TEXT, 'dcdc_buck', '01-dcdc')
        self.assertGreaterEqual(module['confidence'], 0.80)
        self.assertEqual('high', module['priority'])

    def test_dcdc_boost(self):
        self.assert_routes_to('U1 MT3608\nL1 10uH\nnet SW\nnet BST', 'dcdc_boost', '01-dcdc')

    def test_ldo(self):
        self.assert_routes_to('U4 AMS1117-3.3\nnet VOUT_3V3', 'ldo', '03-ldo-power')

    def test_flyback(self):
        module = self.assert_routes_to(FLYBACK_TEL, 'flyback', '02-flyback')
        self.assertGreaterEqual(module['confidence'], 0.90)
        joined = ' '.join(module['evidence'])
        self.assertIn('OB2263', joined)
        self.assertIn('PC817', joined)

    def test_mcu(self):
        self.assert_routes_to('U1 STM32F103C8T6\nnet NRST\nnet SWDIO', 'mcu', '04-mcu-clock')

    def test_interface_i2c(self):
        self.assert_routes_to('net SDA\nnet SCL', 'interface_i2c', '05-interface')

    def test_interface_can(self):
        self.assert_routes_to('U9 TJA1050\nnet CANH\nnet CANL', 'interface_can', '05-interface')

    def test_interface_rs485(self):
        self.assert_routes_to('U4 MAX485\nnet A\nnet B\nnet DE', 'interface_rs485', '05-interface')

    def test_interface_usb(self):
        # D+ / D- 含分隔符，必须整体成 token
        module = self.assert_routes_to('U2 CH340C\nnet D+\nnet D-\nnet VBUS', 'interface_usb', '05-interface')
        self.assertIn('net D+', module['evidence'])

    def test_clock(self):
        self.assert_routes_to('net XTAL_IN\nnet OSC_OUT\nY1', 'clock', '04-mcu-clock')

    def test_clock_32768_keyword(self):
        payload = classify_text('Y2 32.768kHz crystal\nnet XTAL_IN')
        types = [m['type'] for m in payload['modules']]
        self.assertIn('clock', types)

    def test_protection_esd(self):
        self.assert_routes_to('U8 USBLC6-2SC6\nTVS1', 'protection_esd', '06-protection-esd')

    def test_power_path(self):
        self.assert_routes_to('F1 fuse\nnet VIN_PROT\nnet VBAT', 'power_path', '08-power-path')

    def test_motor_relay(self):
        self.assert_routes_to('U5 ULN2003\nREL1 relay', 'motor_relay', '07-analog-sensor')

    def test_analog_sensor(self):
        self.assert_routes_to('U6 ADS1115\nnet ADC_IN\nnet VREF', 'analog_sensor', '07-analog-sensor')

    def test_charger(self):
        self.assert_routes_to('U7 TP4056\nnet CHRG\nnet VBAT', 'charger', '08-power-path')


class MixedTypeTests(unittest.TestCase):
    """多类型混合板：既不能漏判主要模块，也不能只给一个。"""

    def test_user_prompt_example_three_types(self):
        payload = classify_text(MIXED_TEXT)
        types = [m['type'] for m in payload['modules']]
        self.assertIn('mcu', types)
        self.assertIn('dcdc_buck', types)
        self.assertIn('flyback', types)
        for card in ('00-core', '01-dcdc', '02-flyback', '04-mcu-clock'):
            self.assertIn(card, payload['cards'])

    def test_bom_with_mcu_dcdc_ldo_usb(self):
        payload = classify_text(MCU_BOM_CSV)
        types = [m['type'] for m in payload['modules']]
        for expected in ('mcu', 'dcdc_buck', 'clock'):
            self.assertIn(expected, types)
        self.assertIn('09-bom-sourcing', payload['cards'])

    def test_netlist_flyback_with_interfaces(self):
        text = FLYBACK_TEL.replace(
            'SEC_GND; C6.2 , U6.2',
            'SEC_GND; C6.2 , U6.2\nSDA; U9.1\nSCL; U9.2\nCANH; U10.7\nCANL; U10.6',
        )
        payload = classify_text(text)
        types = [m['type'] for m in payload['modules']]
        for expected in ('flyback', 'interface_i2c', 'interface_can'):
            self.assertIn(expected, types)

    def test_mixed_confidence_ordering(self):
        payload = classify_text(MIXED_TEXT)
        scores = [m['confidence'] for m in payload['modules']]
        self.assertEqual(sorted(scores, reverse=True), scores)
        for module in payload['modules']:
            self.assertGreaterEqual(module['confidence'], 0.0)
            self.assertLessEqual(module['confidence'], 1.0)

    def test_strong_signal_beats_weak_signal(self):
        """有型号的模块置信度必须高于纯网络名猜出来的同类模块。"""
        strong = classify_text('U5 OB2263\nT1 transformer\nnet VOR')['modules']
        weak = classify_text('net DRAIN\nnet VOR\nnet PRIMARY\nnet CS\nnet COMP')['modules']
        strong_flyback = [m for m in strong if m['type'] == 'flyback'][0]
        weak_flyback = [m for m in weak if m['type'] == 'flyback'][0]
        self.assertGreater(strong_flyback['confidence'], weak_flyback['confidence'])
        self.assertLessEqual(weak_flyback['confidence'], 0.70)


class EvidenceTests(unittest.TestCase):
    """证据必须是输入里真实出现过的东西，不许编造。"""

    def assert_evidence_really_appears(self, text):
        payload = classify_text(text)
        haystack = text.upper()
        for module in payload['modules']:
            self.assertTrue(module['evidence'], module['type'])
            for item in module['evidence']:
                for token in item.replace('net ', '').replace('位号 ', '').split():
                    self.assertIn(token.upper(), haystack, '证据 %r 不在输入中' % item)
        return payload

    def test_evidence_only_contains_input_tokens(self):
        for text in (PURE_DCDC_TEXT, FLYBACK_TEL, MCU_BOM_CSV, MIXED_TEXT):
            self.assert_evidence_really_appears(text)

    def test_evidence_includes_designator_with_model(self):
        payload = classify_text(PURE_DCDC_TEXT)
        buck = [m for m in payload['modules'] if m['type'] == 'dcdc_buck'][0]
        self.assertIn('U3 TPS5430DDA', buck['evidence'])
        self.assertIn('net SW', buck['evidence'])

    def test_confidence_band_maps_to_priority(self):
        seen = set()
        for text in (PURE_DCDC_TEXT, FLYBACK_TEL, MIXED_TEXT,
                     'net DRAIN\nnet VOR\nnet PRIMARY\nnet CS\nnet COMP',
                     'net SDA'):
            for module in classify_text(text)['modules']:
                confidence, priority = module['confidence'], module['priority']
                if confidence >= 0.80:
                    self.assertEqual('high', priority)
                elif confidence >= 0.60:
                    self.assertEqual('medium', priority)
                else:
                    self.assertEqual('low', priority)
                seen.add(priority)
        self.assertIn('high', seen)


class RobustnessTests(unittest.TestCase):
    """无法识别 / 空输入 / 脏输入：不许抛异常，必须落到 00-core。"""

    def test_empty_text_raises_input_error(self):
        for empty in ('', '   ', '\n\n', None):
            with self.assertRaises(InputError):
                classify_text(empty)

    def test_garbage_text_yields_core_only(self):
        payload = classify_text('hello world this is not a bom at all')
        self.assertEqual([], payload['modules'])
        self.assertEqual(
            ['00-core', '13-derating'], payload['cards']
        )
        self.assertEqual(
            CARD_CATALOG['00-core']['tokens']
            + CARD_CATALOG['13-derating']['tokens'],
            payload['estimated_tokens'],
        )
        self.assertEqual(
            len(CARD_ORDER) - len(ALWAYS_LOADED),
            len(payload['skipped_cards']) + len(payload['candidate_cards']),
        )

    def test_unknown_models_do_not_crash_or_fabricate(self):
        payload = classify_text('U1 ZZZ9999\nU2 FOO1234\nnet BLAH')
        self.assertEqual([], payload['modules'])
        self.assertEqual(
            ['00-core', '13-derating'], payload['cards']
        )

    def test_cards_and_skipped_always_partition_catalog(self):
        for text in ('net SDA', MIXED_TEXT, 'garbage', MCU_BOM_CSV):
            payload = classify_text(text)
            combined = sorted(payload['cards'] + payload['skipped_cards'] + payload['candidate_cards'])
            self.assertEqual(sorted(CARD_ORDER), combined)
            self.assertIn('00-core', payload['cards'])
            self.assertEqual(
                sum(CARD_CATALOG[name]['tokens'] for name in payload['cards']),
                payload['estimated_tokens'],
            )

    def test_supplier_code_is_not_treated_as_model(self):
        """立创编号 C14663 不是型号，不能拿来判模块。"""
        self.assertFalse(looks_like_model('C14663'))
        self.assertTrue(looks_like_model('TPS5430DDA'))
        payload = classify_text('C14663 C98220 C8734')
        self.assertEqual([], payload['modules'])

    def test_model_wins_over_designator_shape(self):
        """L298N/L293D 长得像「位号 L298 + 后缀」，必须按型号认，否则电机驱动漏判。"""
        for token in ('L298N', 'L293D', 'L9110', 'ULN2003'):
            self.assertTrue(looks_like_model(token), token)
        for text in ('U1 L298N', 'U2 L293D', 'U3 L9110'):
            types = [m['type'] for m in classify_text(text)['modules']]
            self.assertIn('motor_relay', types, text)

    def test_pure_designators_do_not_trigger_modules(self):
        """纯位号列表（L1 L2 L3）凑不出模块，避免把普通元件表当 DCDC。"""
        self.assertEqual([], classify_text('L1 L2 L3')['modules'])
        self.assertEqual([], classify_text('L1')['modules'])
        self.assertEqual([], classify_text('R1 R2 C1 C2')['modules'])

    def test_net_keyword_takes_following_token(self):
        facts = extract_facts('net SW\nnet BST')
        self.assertEqual(['SW', 'BST'], facts.nets)
        self.assertEqual([], facts.models)

    def test_spec_table_models_all_recognized(self):
        """任务书判定表里列出的每个型号都要能命中对应类型，漏一个就是漏判。"""
        spec_models = {
            'dcdc_buck': ['TPS5430', 'TPS54202', 'LM2596', 'LM5166', 'MP2315',
                          'MP1584', 'RT8279', 'SY8205', 'AP63203', 'XL7015', 'AOZ1282'],
            'dcdc_boost': ['TPS61088', 'MT3608', 'XL6009', 'SY7203'],
            'ldo': ['AMS1117', 'LM1117', 'LP2985', 'TLV703', 'MIC5219',
                    'RT9013', 'XC6206', 'SPX3819'],
            'flyback': ['OB2263', 'UC3842', 'CR6842', 'TNY268', 'TOP224',
                        'LNK626', 'OB2269', 'SG6841', 'PR6235'],
            'mcu': ['STM32F103', 'GD32F303', 'AT32F403', 'ESP32', 'ESP8266',
                    'RP2040', 'ATMEGA328', 'PIC16F877', 'NRF52832',
                    'CH32V203', 'HC32F460'],
            'interface_can': ['TJA1050', 'SN65HVD230'],
            'interface_rs485': ['MAX485', 'MAX487', 'SP3485', 'THVD1450', 'ISL3152'],
            'interface_usb': ['CH340C', 'CP2102', 'FT232RL', 'TUSB4041', 'CH334'],
            'protection_esd': ['PESD5V0', 'SRV05', 'USBLC6'],
            'motor_relay': ['ULN2003', 'L293D', 'L298N', 'DRV8871', 'A4988'],
            'analog_sensor': ['ADS1115', 'INA226', 'OPA333', 'MCP6002'],
            'charger': ['TP4056', 'TP5100', 'BQ24075', 'IP2312', 'CN3791'],
        }
        missed = []
        for expected, models in spec_models.items():
            for model in models:
                types = [m['type'] for m in classify_text('U1 ' + model)['modules']]
                if expected not in types:
                    missed.append((expected, model, types))
        self.assertEqual([], missed)

    def test_whitespace_and_crlf_input(self):
        payload = classify_text(PURE_DCDC_TEXT.replace('\n', '\r\n'))
        types = [m['type'] for m in payload['modules']]
        self.assertIn('dcdc_buck', types)

    def test_parse_failures_are_reported_not_raised(self):
        facts = extract_facts('$PACKAGES\n$NETS\n')
        self.assertIn(facts.kind, ('tel', 'text'))
        payload = classify_facts(facts)
        self.assertEqual(
            ['00-core', '13-derating'], payload['cards']
        )


class CliTests(unittest.TestCase):
    def run_cli(self, *args, stdin_text=None):
        return subprocess.run(
            [sys.executable, str(SCRIPT)] + list(args),
            input=stdin_text,
            capture_output=True, text=True, encoding='utf-8', errors='replace',
        )

    def write_temp(self, text, suffix='.txt'):
        directory = tempfile.mkdtemp()
        path = Path(directory) / ('sample' + suffix)
        path.write_text(text, encoding='utf-8')
        return path

    def test_json_output_is_valid_and_complete(self):
        proc = self.run_cli('-', '--json', '--text', MIXED_TEXT)
        self.assertEqual(0, proc.returncode, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(
            {'modules', 'cards', 'candidate_cards', 'estimated_tokens', 'skipped_cards'}, set(payload)
        )
        for module in payload['modules']:
            self.assertEqual(
                {'type', 'confidence', 'evidence', 'cards', 'priority', 'model_evidence'}, set(module)
            )
        self.assertIn('01-dcdc', payload['cards'])

    def test_cards_only_prints_one_card_per_line(self):
        proc = self.run_cli('-', '--cards-only', '--text', MIXED_TEXT)
        self.assertEqual(0, proc.returncode, proc.stderr)
        lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(
            ['00-core', '01-dcdc', '02-flyback', '04-mcu-clock',
             '13-derating'], lines
        )
        for line in lines:
            self.assertIn(line, CARD_CATALOG)

    def test_file_input_json(self):
        path = self.write_temp(FLYBACK_TEL, '.tel')
        proc = self.run_cli(str(path), '--json')
        self.assertEqual(0, proc.returncode, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual('flyback', payload['modules'][0]['type'])
        self.assertIn('02-flyback', payload['cards'])

    def test_bom_csv_via_file(self):
        path = self.write_temp(MCU_BOM_CSV, '.csv')
        proc = self.run_cli(str(path), '--json')
        self.assertEqual(0, proc.returncode, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertIn('mcu', [m['type'] for m in payload['modules']])
        self.assertIn('09-bom-sourcing', payload['cards'])

    def test_stdin_input(self):
        proc = self.run_cli('-', '--cards-only', stdin_text=PURE_DCDC_TEXT)
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertIn('01-dcdc', proc.stdout)

    def test_human_output_mentions_modules_and_tokens(self):
        proc = self.run_cli('-', '--text', MIXED_TEXT)
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertIn('dcdc_buck', proc.stdout)
        self.assertIn('tokens', proc.stdout)
        self.assertIn('00-core', proc.stdout)

    def test_empty_file_exits_2(self):
        path = self.write_temp('', '.txt')
        proc = self.run_cli(str(path))
        self.assertEqual(2, proc.returncode)
        self.assertIn('输入错误', proc.stderr)

    def test_missing_file_exits_2(self):
        proc = self.run_cli('definitely-not-here.csv')
        self.assertEqual(2, proc.returncode)
        self.assertIn('输入错误', proc.stderr)

    def test_no_arguments_exits_2(self):
        proc = self.run_cli()
        self.assertEqual(2, proc.returncode)
        self.assertIn('输入错误', proc.stderr)

    def test_text_and_file_conflict_exits_2(self):
        path = self.write_temp(PURE_DCDC_TEXT, '.txt')
        proc = self.run_cli(str(path), '--text', MIXED_TEXT)
        self.assertEqual(2, proc.returncode)
        self.assertIn('输入错误', proc.stderr)

    def test_unrecognized_input_still_exits_0_with_core_card(self):
        proc = self.run_cli('-', '--cards-only', '--text', 'zzz qqq xxx')
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertEqual(
            ['00-core', '13-derating'], proc.stdout.split()
        )


if __name__ == '__main__':
    unittest.main()
