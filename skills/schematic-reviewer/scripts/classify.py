#!/usr/bin/env python3
'''原理图模块类型识别 —— 判定电路由哪些模块组成，据此只加载相关判据卡片

用途（省 token）：审查 agent 不必把全部判据卡片读一遍，先跑本脚本拿到
modules + cards，再按 cards 去加载 references；无关卡片直接跳过。

输入（三种，都走纯文本）：
    BOM 卡片 / CSV / TSV   复用 parse_schematic_export.parse_text
    .tel 网表              复用 parse_tel_netlist.parse_text（$PACKAGES 型号 + $NETS 网络名）
    纯文本型号清单          一行一个，可用 + , / 空白 分隔，可带位号与网络名

用法:
    python classify.py bom.csv                     # 人类可读摘要
    python classify.py netlist.tel --json          # 结构化
    python classify.py netlist.tel --cards-only    # 只输出要加载的卡片列表
    python classify.py - --text "STM32F103 + TPS5430 + OB2263"

证据原则：每条 evidence 必须是输入里真实出现过的型号 / 网络名 / 位号，不编造。
判定原则：宁可多给候选（低 confidence）也不要漏判；无型号时 confidence 封顶 0.70。
'''

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Tuple

if not sys.stdout.isatty() and hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')

_SCRIPT_DIR = Path(__file__).resolve().parent
_ROOT_DIR = _SCRIPT_DIR.parent
for _path in (str(_ROOT_DIR), str(_SCRIPT_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

try:                                                  # python -m unittest / 包内 import
    from scripts.parse_schematic_export import has_tel_netlist_sections
    from scripts.parse_schematic_export import parse_text as parse_component_text
    from scripts.parse_tel_netlist import parse_text as parse_netlist_text
except ImportError:                                   # python scripts/classify.py 直接运行
    from parse_schematic_export import has_tel_netlist_sections
    from parse_schematic_export import parse_text as parse_component_text
    from parse_tel_netlist import parse_text as parse_netlist_text


class InputError(Exception):
    pass


# ---------------------------------------------------------------- 卡片目录
# 卡名与 token 估算集中在这里，SKILL.md 与测试共用同一份常量。
# token 按「行数 × 2」估算，写死常数，不随环境变化。
CARD_CATALOG = {
    # tokens 口径：卡片 md 实际字符数 / 2（2026-11 实测），改卡后须同步。
    '00-core': {
        'title': '核心：证据分级、输出格式、流程要点',
        'tokens': 1704,
        'path': 'cards/00-core.md',
    },
    '01-dcdc': {
        'title': 'DCDC buck/boost 功率级与实算',
        'tokens': 2812,
        'path': 'cards/01-dcdc.md',
    },
    '02-flyback': {
        'title': '反激功率级、环路、控制器、安规',
        'tokens': 3644,
        'path': 'cards/02-flyback.md',
    },
    '03-ldo-power': {
        'title': 'LDO、线性稳压、电源树',
        'tokens': 2978,
        'path': 'cards/03-ldo-power.md',
    },
    '04-mcu-clock': {
        'title': 'MCU 最小系统、时钟、复位、BOOT',
        'tokens': 1962,
        'path': 'cards/04-mcu-clock.md',
    },
    '05-interface': {
        'title': 'I2C/SPI/UART/CAN/RS-485/USB/电平转换',
        'tokens': 2362,
        'path': 'cards/05-interface.md',
    },
    '06-protection-esd': {
        'title': 'ESD/TVS、保护链、上电时序、隔离',
        'tokens': 1936,
        'path': 'cards/06-protection-esd.md',
    },
    '07-analog-sensor': {
        'title': 'ADC 前端、运放、基准、传感器',
        'tokens': 1824,
        'path': 'cards/07-analog-sensor.md',
    },
    '08-power-path': {
        'title': '电源路径、载流、连接器、电池',
        'tokens': 1529,
        'path': 'cards/08-power-path.md',
    },
    '09-bom-sourcing': {
        'title': 'BOM 选型与立创库存核实',
        'tokens': 1315,
        'path': 'cards/09-bom-sourcing.md',
    },
    '11-review-process': {
        'title': '评审体系、输出与问题记录格式（永远加载）',
        'tokens': 1204,
        'path': 'cards/11-review-process.md',
    },
    '12-dft-dfm': {
        'title': '可测/可制造/可认证：TP、DFM、安规输入、载流口径',
        'tokens': 2086,
        'path': 'cards/12-dft-dfm.md',
    },
    '13-derating': {
        'title': '降额唯一口径（NASA/ECSS，三档）',
        'tokens': 1701,
        'path': 'cards/13-derating.md',
    },
    '10-ti-worked-examples': {
        'title': 'TI/onsemi 手册算例对账基准',
        'tokens': 6310,
        'path': 'cards/10-ti-worked-examples.md',
    },
}

CARD_ORDER = tuple(CARD_CATALOG)

# token 口径：文件行数 × 2，常数在 CARD_CATALOG 里写死，不随环境变化。
TOTAL_CARD_TOKENS = sum(entry['tokens'] for entry in CARD_CATALOG.values())


# ---------------------------------------------------------------- 判定规则
# models          : 强证据（型号前缀，忽略大小写，按 token 边界匹配）
# support_models  : 辅助型号，只加分不单独定性（如光耦 PC817 / TL431）
# nets            : 有区分度的网络名
# weak_nets       : 泛用网络名，只加分
# designators     : 有区分度的位号前缀（如 L1 / T1 / Y1 / TVS1）
# keywords        : 原始文本里的关键字（如 32.768）
# min_weak_evidence: 无型号时至少要有几条弱证据才给候选
MODULE_RULES = (
    {
        'type': 'dcdc_buck',
        'cards': ('01-dcdc',),
        'models': (
            r'TPS5[4-9]\d', r'TPS62\d', r'TPS629\d*', r'TPS56\d{3}',
            r'LM25\d{2}', r'LM5166', r'LM267\d',
            r'MP2\d{3}', r'MP1\d{3}', r'MP233\d', r'MP23\d{2}',
            r'RT8\d{2}', r'SY8\d{2}', r'AP6\d{3}', r'XL7\d{3}',
            r'AOZ1\d{3}', r'LMR\d{4}', r'LT86\d{2}',
        ),
        'support_models': (),
        'nets': (r'SW(?:\d+|_[A-Z0-9_]+)?', r'LX\d*', r'PH\d*', r'BST\d*', r'BOOT\d*'),
        'weak_nets': (r'VIN[A-Z0-9_]*', r'VOUT[A-Z0-9_]*', r'FB\d*', r'COMP'),
        'designators': (r'^L\d+$',),
        'keywords': (),
        'min_weak_evidence': 2,
    },
    {
        'type': 'dcdc_boost',
        'cards': ('01-dcdc',),
        'models': (
            r'TPS61\d{3}', r'MT360\d', r'MT3608', r'XL60\d{2}',
            r'SY72\d{2}', r'FP629\d', r'SDB628',
        ),
        'support_models': (),
        'nets': (r'SW(?:\d+|_[A-Z0-9_]+)?', r'LX\d*', r'BST\d*', r'BOOT\d*'),
        'weak_nets': (r'VIN[A-Z0-9_]*', r'VOUT[A-Z0-9_]*', r'FB\d*'),
        'designators': (r'^L\d+$',),
        'keywords': (),
        'min_weak_evidence': 2,
    },
    {
        'type': 'ldo',
        'cards': ('03-ldo-power',),
        'models': (
            r'AMS1117', r'LM1117', r'LP298\d', r'TLV7\d{2}', r'MIC5\d{3}',
            r'RT9013', r'XC62\d{2}', r'SPX3819', r'AZ1117', r'LM317',
            r'SGM2019', r'ME621\d', r'HT7\d{2}', r'TLV703',
        ),
        'support_models': (),
        'nets': (r'VOUT_?3V3', r'VOUT_?1V8', r'VOUT_?5V'),
        'weak_nets': (r'VIN[A-Z0-9_]*', r'VOUT[A-Z0-9_]*'),
        'designators': (),
        'keywords': (),
        'min_weak_evidence': 2,
    },
    {
        'type': 'flyback',
        'cards': ('02-flyback',),
        'models': (
            r'OB22\d{2}', r'UC384[2-5]', r'CR68\d{2}', r'TNY\d{3}',
            r'TOP2\d{2}', r'LNK\d{3}', r'SG68\d{2}', r'PR62\d{2}',
            r'NCP12\d{2}', r'LD75\d{2}', r'DK1\d{2}', r'VIPER\d{2}',
        ),
        'support_models': (
            r'PC817', r'EL817', r'LTV817', r'TL431', r'AZ431', r'817C',
        ),
        'nets': (r'VOR', r'DRAIN\d*', r'PRIMARY'),
        'weak_nets': (r'CS\d*', r'COMP', r'(?:PRI|SEC|P|S)_?GND', r'PGND', r'AUX\d*'),
        'designators': (r'^T\d+$', r'^TR\d+$'),
        'keywords': (),
        'min_weak_evidence': 2,
    },
    {
        'type': 'mcu',
        'cards': ('04-mcu-clock',),
        'models': (
            r'STM32[A-Z0-9]*', r'STM8[A-Z0-9]*', r'GD32[A-Z0-9]*',
            r'AT32[A-Z0-9]*', r'ESP32[A-Z0-9-]*', r'ESP8266',
            r'RP2040', r'ATMEGA\d*', r'ATTINY\d*', r'PIC1[0-9][A-Z0-9]*',
            r'NRF5\d', r'CH32[A-Z0-9]*', r'HC32[A-Z0-9]*',
            r'MM32[A-Z0-9]*', r'APM32[A-Z0-9]*', r'MSP430[A-Z0-9]*',
            r'CC26\d\d',
        ),
        'support_models': (),
        'nets': (r'NRST', r'BOOT0', r'XTAL_?IN', r'SWDIO', r'SWCLK'),
        'weak_nets': (r'VDD[A-Z0-9_]*', r'VSS', r'BOOT1', r'SWO'),
        'designators': (),
        'keywords': (),
        'min_weak_evidence': 2,
    },
    {
        'type': 'interface_i2c',
        'cards': ('05-interface',),
        'models': (),
        'support_models': (),
        'nets': (r'SDA\d*', r'SCL\d*', r'I2C[A-Z0-9_]*'),
        'weak_nets': (),
        'designators': (),
        'keywords': (),
        'min_weak_evidence': 1,
    },
    {
        'type': 'interface_can',
        'cards': ('05-interface',),
        'models': (
            r'TJA10\d{2}', r'SN65HVD\d*', r'MCP25[0-9]{2}', r'TCA\d{3}',
            r'TCAN\d{3}', r'ISO10\d{3}', r'SIT10\d{2}',
        ),
        'support_models': (),
        'nets': (r'CANH\d*', r'CANL\d*', r'CAN_?(?:TX|RX|H|L)\d*'),
        'weak_nets': (),
        'designators': (),
        'keywords': (),
        'min_weak_evidence': 1,
    },
    {
        'type': 'interface_rs485',
        'cards': ('05-interface',),
        'models': (
            r'MAX48[0-9]{0,2}', r'SP3485', r'SP485', r'THVD\d+', r'ISL315\d',
            r'SN75176', r'ADM2483', r'MAX13487', r'SP307\d', r'MAX13\d{3}',
        ),
        'support_models': (),
        'nets': (r'DE', r'RE_?N?'),
        'weak_nets': (r'A', r'B', r'RS485[A-Z0-9_]*'),
        'designators': (),
        'keywords': (),
        'min_weak_evidence': 2,
    },
    {
        'type': 'interface_usb',
        'cards': ('05-interface',),
        'models': (
            r'CH340[A-Z0-9]*', r'CH334', r'CH343', r'CH9102', r'CP210\d',
            r'FT232[A-Z]*', r'FT230', r'TUSB\d+', r'GL852',
        ),
        'support_models': (),
        'nets': (r'D\+', r'D-', r'DP', r'DM', r'USB_?D[+-]'),
        'weak_nets': (r'VBUS', r'USB_?ID', r'ID'),
        'designators': (),
        'keywords': (),
        'min_weak_evidence': 1,
    },
    {
        'type': 'clock',
        'cards': ('04-mcu-clock',),
        'models': (),
        'support_models': (),
        'nets': (r'XTAL[_A-Z0-9]*', r'OSC[_A-Z0-9]*', r'XI', r'XO', r'CLK[_A-Z0-9]*'),
        'weak_nets': (),
        'designators': (r'^Y\d+$', r'^X\d+$'),
        'keywords': ((r'32\.768', '32.768kHz'),),
        'min_weak_evidence': 1,
    },
    {
        'type': 'protection_esd',
        'cards': ('06-protection-esd',),
        'models': (
            r'PESD[A-Z0-9]*', r'SRV05', r'USBLC6', r'ESD\d[A-Z0-9]*',
            r'SP05\d', r'TPD2E\d*', r'SM712', r'RCLAMP\d*',
            r'SMAJ\d+', r'SMBJ\d+', r'SMCJ\d+', r'PRTR5V0U2X',
        ),
        'support_models': (),
        'nets': (),
        'weak_nets': (),
        'designators': (r'^TVS\d+$', r'^ESD\d+$'),
        # 语义关键字：口述/图片输入里没有 TVS 型号，只能靠这些词认出"对外"
        'keywords': (
            (r'对外', '对外'),
            (r'连接器|接插件|端子|排针|排母', '连接器'),
            (r'USB|TYPE-?C|HDMI|RJ45|网口|以太网口', '对外接口'),
            (r'按键|按钮|拨码|轻触开关', '外部按键'),
            (r'线缆|排线|引线|航空插头', '线缆入口'),
            (r'ESD|静电|浪涌|雷击', 'ESD'),
        ),
        'min_weak_evidence': 1,
    },
    {
        'type': 'power_path',
        'cards': ('08-power-path',),
        'models': (
            r'PPTC', r'MSMF\d*', r'MF-?MSMF', r'SMD1812[A-Z0-9-]*',
            r'JK60', r'LVR\d*', r'0ZC[A-Z]*',
        ),
        'support_models': (),
        'nets': (r'VBAT[A-Z0-9_]*', r'VIN_?PROT', r'V_BAT'),
        'weak_nets': (),
        'designators': (r'^F\d+$', r'^BAT\d+$'),
        'keywords': (),
        'min_weak_evidence': 1,
    },
    {
        'type': 'motor_relay',
        'cards': ('07-analog-sensor', '08-power-path'),
        'models': (
            r'ULN200[34]', r'ULN2803', r'L293[A-Z]?', r'L298',
            r'DRV8\d{3}', r'A4988', r'TB6612', r'L9110', r'BTS7960',
        ),
        'support_models': (),
        'nets': (r'MOTOR[_A-Z0-9]*', r'COIL\d*'),
        'weak_nets': (r'PHASE_?[AB]',),
        'designators': (r'^REL\d+$', r'^K\d+$'),
        'keywords': (),
        'min_weak_evidence': 2,
    },
    {
        'type': 'analog_sensor',
        'cards': ('07-analog-sensor',),
        'models': (
            r'ADS1\d{3}', r'ADS8\d{2}', r'INA2\d{2}', r'OPA\d{3}',
            r'MCP6\d{3}', r'LM358', r'LM324', r'HX711', r'MAX3\d{3}',
            r'DS18B20', r'LM35',
        ),
        'support_models': (),
        'nets': (r'ADC_?IN\d*', r'AIN\d*', r'ADC\d*'),
        'weak_nets': (r'VREF[A-Z0-9_]*',),
        'designators': (),
        'keywords': (),
        'min_weak_evidence': 2,
    },
    {
        'type': 'charger',
        'cards': ('08-power-path', '03-ldo-power'),
        'models': (
            r'TP405\d', r'TP5100', r'BQ2\d{3}', r'IP2312', r'IP5\d{3}',
            r'CN3\d{3}', r'MCP738\d{2}', r'LTC4054',
        ),
        'support_models': (),
        'nets': (r'CHRG', r'STAT', r'CHARGING'),
        'weak_nets': (r'VBAT[A-Z0-9_]*',),
        'designators': (),
        'keywords': (),
        'min_weak_evidence': 2,
    },
)

MODULE_TYPES = tuple(rule['type'] for rule in MODULE_RULES)
_MIN_CONFIDENCE = 0.30        # 低于此值不出候选
_MAX_WEAK_CONFIDENCE = 0.70   # 无型号时的置信度上限
_MAX_EVIDENCE = 6
# 卡片装载门控：弱证据模块的卡片进 candidate_cards，不自动吃 token
# 安全类模块：只要有证据就强制加载（漏检代价远大于 token）
FORCE_LOAD_TYPES = frozenset({'protection_esd'})

CARD_LOAD_MIN = 0.50          # 有型号证据时，置信度达到此值才自动读卡
CARD_LOAD_MIN_STRONG = 0.80   # 仅弱证据时，要更高置信度才自动读卡
WEAK_ONLY_CARD_LIMIT = 2      # 全板无型号时，只自动读置信度最高的前 N 张

# 位号前缀（用于纯文本输入里把 token 认成位号）
DESIGNATOR_RE = re.compile(
    r'^(?:U|Q|R|C|L|D|Y|X|F|J|P|K|T|TR|TVS|ESD|REL|BAT|LED|SW|CN|S|FB|TP)\d{1,3}[A-Z]?$',
    re.IGNORECASE,
)
MODEL_RE = re.compile(r'^[A-Za-z][A-Za-z0-9._\-/+]*$')
SUPPLIER_CODE_RE = re.compile(r'^C\d{5,}$', re.IGNORECASE)
# D+/D- 本身含分隔符，必须优先整体匹配，否则会被拆成 D 和空串
TOKEN_RE = re.compile(
    r'(?<![A-Za-z0-9])(?:D\+|D-)(?![A-Za-z0-9])'
    r'|[^\s,;，、+＋/|\\()\[\]{}`\'"=~:：]+'
)
BULLET_RE = re.compile(r'^\s*(?:[-*•·]|\d+[.)、])\s*')


def _prefix_match(pattern):
    '''型号是前缀匹配：左边要求非字母数字（避免 XLM2596 命中 LM25），右边放开。

    型号后面常带封装/后缀（TPS5430DDA、STM32F103C8T6），不能要求整串命中。
    '''
    return re.compile(r'(?:^|[^A-Z0-9])' + pattern, re.IGNORECASE)


def _full_match(pattern):
    '''网络名是整串匹配：SW 不能命中 SWCLK，D+ 不能命中 D+_PULL。'''
    return re.compile(r'^(?:' + pattern + r')$', re.IGNORECASE)


for _rule in MODULE_RULES:
    _rule['_models'] = tuple(_prefix_match(item) for item in _rule['models'])
    _rule['_support'] = tuple(_prefix_match(item) for item in _rule['support_models'])
    _rule['_nets'] = tuple(_full_match(item) for item in _rule['nets'])
    _rule['_weak_nets'] = tuple(_full_match(item) for item in _rule['weak_nets'])
    _rule['_designators'] = tuple(re.compile(item, re.IGNORECASE) for item in _rule['designators'])
    _rule['_keywords'] = tuple(
        (re.compile(item[0], re.IGNORECASE), item[1]) for item in _rule['keywords']
    )

_ALL_NET_PATTERNS = tuple(
    pattern
    for rule in MODULE_RULES
    for pattern in rule['_nets'] + rule['_weak_nets']
)


# ---------------------------------------------------------------- 事实抽取
@dataclass
class Facts:
    kind: str                                     # bom / tel / text
    models: List[Tuple[str, str]] = field(default_factory=list)   # (型号, 位号)
    nets: List[str] = field(default_factory=list)
    designators: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


def matches_known_model(token):
    '''token 是否命中任意模块的型号前缀。

    L298N / L293D / L9110 这类型号长得像位号（L + 数字），必须先按型号认，
    否则会在纯文本输入里被当成「L298N 位号」而漏判电机驱动。
    '''
    upper = (token or '').strip().upper()
    if not upper:
        return False
    for variant in _model_variants(upper):
        for rule in MODULE_RULES:
            for pattern in rule['_models'] + rule['_support']:
                if pattern.search(variant):
                    return True
    return False


def looks_like_model(token):
    '''型号判定：字母开头、含至少一个数字、不是位号、不是数值单位。'''
    token = (token or '').strip()
    if len(token) < 4 or not MODEL_RE.match(token):
        return False
    if not re.search(r'\d', token):
        return False
    if SUPPLIER_CODE_RE.match(token):             # 立创编号 C14663 不是型号
        return False
    if token.upper() in ('RGB', 'TTL', 'CMOS', 'RS485', 'RS232', 'GPIO', 'I2C0'):
        return False
    # 命中已知型号优先（L298N 不是位号 L298 加后缀）
    if matches_known_model(token):
        return True
    if DESIGNATOR_RE.match(token):
        return False
    return True


def matches_known_net(token):
    upper = (token or '').upper()
    return any(pattern.search(upper) for pattern in _ALL_NET_PATTERNS)


def _model_and_value(part_number, value):
    '''BOM 导出常把型号放在 Value 列、把立创编号放型号列；两列都要看。'''
    candidates = []
    for text in (part_number, value):
        text = (text or '').strip()
        if text and not SUPPLIER_CODE_RE.match(text):
            candidates.append(text)
    if not candidates:
        for text in (part_number, value):
            if (text or '').strip():
                candidates.append(text.strip())
    return candidates


def _facts_from_netlist(text):
    netlist = parse_netlist_text(text)
    facts = Facts(kind='tel', warnings=list(netlist.warnings))
    for package in netlist.packages:
        designator = package.designators[0] if package.designators else ''
        for model in _model_and_value(package.part_number, package.value):
            facts.models.append((model, designator))
        facts.designators.extend(package.designators)
    facts.nets = [net.name for net in netlist.nets]
    return facts


def _facts_from_records(records, warnings):
    facts = Facts(kind='bom', warnings=list(warnings))
    for record in records:
        designator = record.designators[0] if record.designators else ''
        for model in _model_and_value(record.part_number, record.value):
            facts.models.append((model, designator))
        facts.designators.extend(record.designators)
    return facts


def _facts_from_text(text):
    facts = Facts(kind='text')
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#') or line.startswith('//'):
            continue
        line = BULLET_RE.sub('', line)
        line_designators: List[str] = []
        line_models: List[str] = []
        expect_net = False
        for token in TOKEN_RE.findall(line):
            if not token:
                continue
            if expect_net:
                facts.nets.append(token)
                expect_net = False
                continue
            if token.lower() in ('net', '网络'):
                expect_net = True
                continue
            # 已知型号优先于位号：L298N / L293D 不是「位号 L298 + 后缀 N」
            if matches_known_model(token) or looks_like_model(token):
                line_models.append(token)
                continue
            if DESIGNATOR_RE.match(token):
                line_designators.append(token.upper())
                continue
            if matches_known_net(token):
                facts.nets.append(token)
                continue
        facts.designators.extend(line_designators)
        for model in line_models:
            facts.models.append((model, line_designators[0] if line_designators else ''))
    if not facts.models and not facts.nets and not facts.designators:
        facts.warnings.append('未从文本中识别出任何型号、网络名或位号')
    return facts


def extract_facts(text):
    '''把三种输入统一成 Facts。空输入抛 InputError。'''
    if text is None or not text.strip():
        raise InputError('输入为空；请提供 BOM 卡片、CSV/TSV、.tel 网表或 --text 型号清单')
    if has_tel_netlist_sections(text):
        return _facts_from_netlist(text)
    records, warnings = parse_component_text(text)
    if records:
        return _facts_from_records(records, warnings)
    return _facts_from_text(text)


# ---------------------------------------------------------------- 判定
def _model_variants(model):
    '''「TPS629xx」「MP2xxx」这类通配写法：尾部 x 补 0 再匹配。'''
    upper = model.upper()
    variants = [upper]
    stripped = re.sub(r'X+$', '', upper)
    if stripped and stripped != upper:
        variants.append(stripped + '0' * (len(upper) - len(stripped)))
    return variants


def _collect_hits(rule, facts, raw_text):
    hits = {
        'models': [],
        'support_models': [],
        'nets': [],
        'weak_nets': [],
        'designators': [],
        'keywords': [],
    }
    seen_models = set()

    for model, designator in facts.models:
        if not model:
            continue
        for variant in _model_variants(model):
            if any(pattern.search(variant) for pattern in rule['_models']):
                key = model.upper()
                if key not in seen_models:
                    seen_models.add(key)
                    hits['models'].append((model, designator))
                break
        else:
            for variant in _model_variants(model):
                if any(pattern.search(variant) for pattern in rule['_support']):
                    key = 'S:' + model.upper()
                    if key not in seen_models:
                        seen_models.add(key)
                        hits['support_models'].append((model, designator))
                    break

    seen_nets = set()
    for net in facts.nets:
        upper = net.upper()
        if upper in seen_nets:
            continue
        if any(pattern.search(upper) for pattern in rule['_nets']):
            seen_nets.add(upper)
            hits['nets'].append(net)
        elif any(pattern.search(upper) for pattern in rule['_weak_nets']):
            seen_nets.add(upper)
            hits['weak_nets'].append(net)

    seen_designators = set()
    for designator in facts.designators:
        if designator in seen_designators:
            continue
        if any(pattern.match(designator) for pattern in rule['_designators']):
            seen_designators.add(designator)
            hits['designators'].append(designator)

    for pattern, label in rule['_keywords']:
        if pattern.search(raw_text):
            hits['keywords'].append(label)

    return hits


def _score(rule, hits):
    model_count = len(hits['models'])
    net_count = len(hits['nets'])
    weak_net_count = len(hits['weak_nets'])
    support_count = len(hits['support_models'])
    designator_count = len(hits['designators'])
    keyword_count = len(hits['keywords'])

    if model_count:
        confidence = 0.85
        confidence += 0.02 * min(model_count - 1, 3)
        confidence += 0.04 * min(net_count, 2)
        confidence += 0.02 * min(weak_net_count, 2)
        confidence += 0.03 * min(support_count, 2)
        confidence += 0.03 * min(len(hits['keywords']), 1)
        if designator_count:
            confidence += 0.03
        return min(confidence, 0.99)

    confidence = 0.30 if net_count else 0.22
    confidence += 0.08 * min(net_count, 3)
    confidence += 0.03 * min(weak_net_count, 3)
    confidence += 0.06 * min(support_count, 2)
    if designator_count:
        confidence += 0.10
    if keyword_count:
        confidence += 0.08
    return min(confidence, _MAX_WEAK_CONFIDENCE)


def _evidence_of(hits):
    evidence: List[str] = []
    seen = set()

    def add(text):
        if text and text not in seen and len(evidence) < _MAX_EVIDENCE:
            seen.add(text)
            evidence.append(text)

    for model, designator in hits['models']:
        add('%s %s' % (designator, model) if designator else model)
    for model, designator in hits['support_models']:
        add('%s %s' % (designator, model) if designator else model)
    for net in hits['nets']:
        add('net %s' % net)
    for net in hits['weak_nets']:
        add('net %s' % net)
    for label in hits['keywords']:
        add(label)
    for designator in hits['designators']:
        add('位号 %s' % designator)
    return evidence


def _priority(confidence):
    if confidence >= 0.80:
        return 'high'
    if confidence >= 0.60:
        return 'medium'
    return 'low'


def classify_facts(facts, raw_text=''):
    '''纯函数：Facts → 结构化结果。'''
    modules = []
    for rule in MODULE_RULES:
        hits = _collect_hits(rule, facts, raw_text)
        # 位号只算一类信号：一串 L1/L2/L3 说明不了三件事，不能把阈值凑够
        relevant = (
            len(hits['support_models']) + len(hits['nets'])
            + len(hits['weak_nets']) + (1 if hits['designators'] else 0)
            + len(hits['keywords'])
        )
        # 有强证据（型号）直接定性；只有弱证据时才要求攒够条数，避免单个泛用网络名乱入
        if not hits['models'] and relevant < rule['min_weak_evidence']:
            continue
        confidence = round(_score(rule, hits), 2)
        if confidence < _MIN_CONFIDENCE:
            continue
        modules.append({
            'type': rule['type'],
            'confidence': confidence,
            'evidence': _evidence_of(hits),
            'cards': list(rule['cards']),
            'priority': _priority(confidence),
            'model_evidence': bool(hits['models']),
        })

    type_order = {name: index for index, name in enumerate(MODULE_TYPES)}
    modules.sort(key=lambda item: (-item['confidence'], type_order[item['type']]))

    # 卡片装载门控：只有「型号级证据」或「置信度足够」的模块才值得花 token 读卡；
    # 弱证据模块仍列在 modules 里供人判断，但其卡片进 candidate_cards，由主 agent 按需追加。
    #
    # 例外：整块板一个型号都没识别出来时（纯网络名/位号输入），不能把所有模块都降级——
    # 那样等于什么都不读。此时保留置信度最高的前 2 个模块的卡片。
    has_model_module = any(m['model_evidence'] for m in modules)
    # 00-core 定证据与判级口径，11-review-process 装输出格式与问题记录格式：
    # 两者与电路类型无关，任何一次审查都要用，恒进 needed。
    # 12-dft-dfm 是按需卡（有连接器/对外接口/安规要求才读），永不自动进 needed。
    # 13-derating 是横切卡：所有器件的降额只认它，配 00-core 一起默认加载；
    # 它不进任何模块的 cards 列表，避免按模块重复计入 token。
    needed = {'00-core', '13-derating'}
    # 11-review-process 只在用户要求正式评审记录时按 SKILL.md §3 手动加载，不自动吃 token
    candidates = set()
    if not has_model_module:
        for module in modules[:WEAK_ONLY_CARD_LIMIT]:
            needed.update(module['cards'])
        for module in modules[WEAK_ONLY_CARD_LIMIT:]:
            candidates.update(module['cards'])
    else:
        for module in modules:
            if module['type'] in FORCE_LOAD_TYPES:
                needed.update(module['cards'])
            elif module['model_evidence'] and module['confidence'] >= CARD_LOAD_MIN:
                needed.update(module['cards'])
            elif module['confidence'] >= CARD_LOAD_MIN_STRONG:
                needed.update(module['cards'])
            else:
                candidates.update(module['cards'])
    candidates.difference_update(needed)
    if facts.kind in ('bom', 'table'):
        needed.add('09-bom-sourcing')
    # 09/10/12 是通用或按需卡：09 由输入类型决定、10 只在核对公式时读、12 只在有
    # 连接器/对外接口/安规要求时读；三者都不进默认 needed，靠 SKILL.md 指示按需追加。
    needed.discard('10-ti-worked-examples')
    needed.discard('12-dft-dfm')

    cards = [card for card in CARD_ORDER if card in needed]
    candidate_list = [card for card in CARD_ORDER if card in candidates]
    skipped = [card for card in CARD_ORDER if card not in needed and card not in candidates]
    return {
        'modules': modules,
        'cards': cards,
        'candidate_cards': candidate_list,
        'estimated_tokens': sum(CARD_CATALOG[card]['tokens'] for card in cards),
        'skipped_cards': skipped,
    }


def classify_text(text):
    '''纯函数：原始文本 → 结构化 dict。空输入抛 InputError。'''
    facts = extract_facts(text)
    return classify_facts(facts, text)


# ---------------------------------------------------------------- 输出
def read_source(path):
    if path == '-':
        return sys.stdin.read(), '<stdin>'
    source = Path(path)
    try:
        return source.read_text(encoding='utf-8-sig'), str(source)
    except OSError as error:
        raise InputError('读取失败: %s' % error) from error


def print_human(payload, source, kind):
    kind_label = {'bom': 'BOM 元件表', 'tel': '.tel 网表', 'text': '文本清单'}.get(kind, kind)
    print('输入: %s（%s）' % (source, kind_label))
    print('')

    modules = payload['modules']
    if not modules:
        print('识别到的模块: 0 项（未识别出模块类型，只加载核心卡片）')
    else:
        print('识别到的模块: %s 项' % len(modules))
        for index, module in enumerate(modules, start=1):
            print(
                '  %d. %-16s %.2f  %-6s  卡片 %s'
                % (
                    index,
                    module['type'],
                    module['confidence'],
                    module['priority'],
                    ', '.join(module['cards']),
                )
            )
            print('     证据: %s' % ' | '.join(module['evidence']))
    print('')
    print(
        '需要加载 %s 张卡片，约 %s tokens'
        % (len(payload['cards']), payload['estimated_tokens'])
    )
    for card in payload['cards']:
        print('  %-18s %5s  %s' % (card, CARD_CATALOG[card]['tokens'], CARD_CATALOG[card]['title']))
    if payload.get('candidate_cards'):
        extra = sum(CARD_CATALOG[card]['tokens'] for card in payload['candidate_cards'])
        print('')
        print('候选（证据偏弱，未自动加载；确认是这类电路再追加读取，+%s tokens）:' % extra)
        print('  ' + ', '.join(payload['candidate_cards']))
    if payload['skipped_cards']:
        print('')
        print('跳过 %s 张: %s' % (len(payload['skipped_cards']), ', '.join(payload['skipped_cards'])))


def print_json(payload):
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _detect_kind(text):
    if has_tel_netlist_sections(text):
        return 'tel'
    records, _ = parse_component_text(text)
    return 'bom' if records else 'text'


def main():
    parser = argparse.ArgumentParser(
        description='识别电路由哪些模块类型组成，输出需要加载的判据卡片',
    )
    parser.add_argument('source', nargs='?', help='输入文件；使用 - 从标准输入读取')
    parser.add_argument('--text', help='直接给型号清单/描述，例如 "STM32F103 + TPS5430"')
    parser.add_argument('--json', action='store_true', help='输出结构化 JSON')
    parser.add_argument('--cards-only', action='store_true', help='只输出要加载的卡片列表')
    args = parser.parse_args()

    try:
        if args.text is not None:
            if args.source not in (None, '-'):
                raise InputError('--text 与输入文件不能同时给出')
            raw = args.text
            source = '<text>'
            kind = 'text'
            facts = extract_facts(raw)
            payload = classify_facts(facts, raw)
            warnings = facts.warnings
        else:
            if not args.source:
                raise InputError('请给出输入文件，或用 --text 给型号清单')
            text, source = read_source(args.source)
            kind = _detect_kind(text)
            facts = extract_facts(text)
            payload = classify_facts(facts, text)
            warnings = facts.warnings
    except InputError as exc:
        sys.stderr.write('输入错误: %s\n' % exc)
        return 2

    if not payload['modules']:
        sys.stderr.write('提示: 未识别出模块类型，只输出核心卡片 %s\n' % ', '.join(payload['cards']))
    for warning in warnings:
        sys.stderr.write('%s\n' % warning)

    if args.cards_only:
        for card in payload['cards']:
            print(card)
    elif args.json:
        print_json(payload)
    else:
        print_human(payload, source, kind)
    return 0


if __name__ == '__main__':
    sys.exit(main())
