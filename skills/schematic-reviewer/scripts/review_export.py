#!/usr/bin/env python3
"""One-shot preflight for EDA/BOM component-list exports.

The command parses the export, deduplicates part numbers, queries LCSC/JLC in
parallel, and reports only records that need attention.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

try:
    from .lcsc_lookup import (
        DEFAULT_CACHE_PATH,
        DEFAULT_CACHE_TTL,
        brand,
        component_code,
        first_price,
        lookup_target,
        package,
    )
    from .parse_schematic_export import (
        ComponentRecord,
        parse_text,
        read_source,
    )
except ImportError:
    from lcsc_lookup import (
        DEFAULT_CACHE_PATH,
        DEFAULT_CACHE_TTL,
        brand,
        component_code,
        first_price,
        lookup_target,
        package,
    )
    from parse_schematic_export import (
        ComponentRecord,
        parse_text,
        read_source,
    )


PACKAGE_TOKEN_RE = re.compile(
    r"(?:"
    r"0201|0402|0603|0805|1206|1210|1812|2010|2512|"
    r"SOT-?\d+(?:-\d+)?|SOD-?\d+(?:-\d+)?|"
    r"LQFP-?\d+|QFN-?\d+|DFN-?\d+|SOIC-?\d+|"
    r"SSOP-?\d+|TSSOP-?\d+|DIP-?\d+|TO-?\d+(?:-\d+)?"
    r")"
)


@dataclass(frozen=True)
class FieldSpec:
    key: str
    label: str
    input_labels: Tuple[str, ...]
    api_labels: Tuple[str, ...]
    critical_kinds: Tuple[str, ...] = ()
    # 该字段是否能从导出表的 Value/参数值 列直接推断（如 `100nF 50V`）。
    # 温度系数、饱和电流、DCR、ESR 这类只写在规格书里的字段为 False：
    # 缺它们不是“导出写错了”，只是导出本来就装不下，措辞要区分。
    value_inferrable: bool = True


FIELD_SPECS = (
    FieldSpec(
        "capacitance",
        "容值",
        ("容值", "电容"),
        ("capacitance",),
        ("capacitor",),
    ),
    FieldSpec(
        "resistance",
        "阻值",
        ("阻值", "电阻"),
        ("resistance", "resistance value"),
        ("resistor",),
    ),
    FieldSpec(
        "inductance",
        "电感量",
        ("电感量", "电感"),
        ("inductance",),
        ("inductor",),
    ),
    FieldSpec(
        "tolerance",
        "精度",
        ("精度", "误差", "容差"),
        ("tolerance",),
        ("resistor", "crystal"),
    ),
    FieldSpec(
        "voltage",
        "额定电压",
        ("额定电压", "耐压", "工作电压"),
        (
            "voltage rating",
            "rated voltage",
            "working voltage",
            "withstanding voltage",
            "reverse voltage",
            "breakdown voltage",
            "vrrm",
        ),
        ("capacitor", "diode", "tvs"),
    ),
    FieldSpec(
        "temperature_coefficient",
        "温度系数",
        ("材质(温度系数)", "材质（温度系数）", "温度系数"),
        ("temperature coefficient", "dielectric"),
        ("capacitor",),
        value_inferrable=False,
    ),
    FieldSpec(
        "power",
        "额定功率",
        ("额定功率", "功率"),
        ("power rating", "rated power", "power dissipation"),
        ("resistor",),
    ),
    FieldSpec(
        "current",
        "额定电流",
        ("额定电流", "电流"),
        (
            "current rating",
            "rated current",
            "continuous drain current",
            "forward current",
            "output current",
        ),
        ("diode", "mos"),
    ),
    FieldSpec(
        "saturation_current",
        "饱和电流",
        ("饱和电流",),
        ("saturation current",),
        ("inductor",),
        value_inferrable=False,
    ),
    FieldSpec(
        "dcr",
        "DCR",
        ("DCR",),
        ("dc resistance", "dcr"),
        ("inductor",),
        value_inferrable=False,
    ),
    FieldSpec(
        "esr",
        "ESR",
        ("ESR",),
        ("equivalent series resistance", "esr"),
        value_inferrable=False,
    ),
    FieldSpec(
        "vds",
        "VDS",
        ("VDS",),
        ("drain source voltage", "vds"),
        ("mos",),
    ),
    FieldSpec(
        "vgs",
        "VGS",
        ("VGS",),
        ("gate source voltage", "vgs"),
        ("mos",),
    ),
    FieldSpec(
        "rds_on",
        "RDS(on)",
        ("RDS(on)", "RDS（on）"),
        ("drain source resistance", "rds(on)", "rds on"),
        ("mos",),
    ),
    FieldSpec(
        "frequency",
        "频率",
        ("频率",),
        ("frequency",),
        ("crystal",),
    ),
    FieldSpec(
        "load_capacitance",
        "负载电容",
        ("负载电容",),
        ("load capacitance",),
        ("crystal",),
    ),
)

FIELD_BY_INPUT_LABEL = {
    re.sub(r"[\s_\-()\[\]/（）]+", "", label).lower(): spec
    for spec in FIELD_SPECS
    for label in spec.input_labels
}

REFERENCE_KIND = {
    "C": "capacitor",
    "R": "resistor",
    "L": "inductor",
    "FB": "inductor",
    "D": "diode",
    "TV": "tvs",
    "Z": "tvs",
    "Q": "mos",
    "M": "mos",
    "U": "ic",
    "IC": "ic",
    "Y": "crystal",
    "X": "crystal",
    "XTAL": "crystal",
}

UNIT_FACTORS = {
    "v": ("voltage", 1.0),
    "mv": ("voltage", 1e-3),
    "a": ("current", 1.0),
    "ma": ("current", 1e-3),
    "ua": ("current", 1e-6),
    "f": ("capacitance", 1.0),
    "mf": ("capacitance", 1e-3),
    "uf": ("capacitance", 1e-6),
    "nf": ("capacitance", 1e-9),
    "pf": ("capacitance", 1e-12),
    "h": ("inductance", 1.0),
    "mh": ("inductance", 1e-3),
    "uh": ("inductance", 1e-6),
    "nh": ("inductance", 1e-9),
    "w": ("power", 1.0),
    "mw": ("power", 1e-3),
    "ohm": ("resistance", 1.0),
    "kohm": ("resistance", 1e3),
    "milliohm": ("resistance", 1e-3),
    "megaohm": ("resistance", 1e6),
    "hz": ("frequency", 1.0),
    "khz": ("frequency", 1e3),
    "mhz": ("frequency", 1e6),
    "ghz": ("frequency", 1e9),
}


@dataclass
class ReviewIssue:
    code: str
    message: str
    severity: str = "warning"

    def as_dict(self) -> Dict[str, str]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
        }


@dataclass
class ModelReview:
    mpn: str
    designators: List[str]
    kind: str
    item: Optional[Dict[str, object]]
    exact: bool
    issues: List[ReviewIssue] = field(default_factory=list)
    # --no-network 离线自检：只列导出侧能核实的参数，不做接口比对
    local_parameters: Dict[str, str] = field(default_factory=dict)
    network_skipped: bool = False

    @property
    def status(self) -> str:
        if not self.issues:
            return "pass"
        if any(issue.severity == "error" for issue in self.issues):
            return "error"
        return "review"

    def as_dict(self) -> Dict[str, object]:
        item = self.item or {}
        return {
            "mpn": self.mpn,
            "designators": list(self.designators),
            "kind": self.kind,
            "status": self.status,
            "exact_match": self.exact,
            "component_code": component_code(item) if item else None,
            "brand": brand(item) if item else None,
            "package": package(item) if item else None,
            "stock": int(item.get("stockCount") or 0) if item else None,
            "unit_price": first_price(item) if item else None,
            "issues": [issue.as_dict() for issue in self.issues],
            "local_parameters": dict(self.local_parameters),
            "network_skipped": self.network_skipped,
        }


def normalize_label(value: str) -> str:
    return re.sub(r"[\s_\-()\[\]/（）]+", "", str(value)).lower()


def normalize_mpn(value: str) -> str:
    return re.sub(r"\s+", "", str(value)).upper()


def add_issue(issues: List[ReviewIssue], issue: ReviewIssue) -> None:
    key = (issue.severity, issue.code, issue.message)
    if all(
        (existing.severity, existing.code, existing.message) != key
        for existing in issues
    ):
        issues.append(issue)


def reference_prefix(designator: str) -> str:
    match = re.match(r"([A-Za-z]+)", designator.strip())
    return match.group(1).upper() if match else ""


def canonical_package(value: str) -> str:
    text = str(value or "").strip().upper()
    text = re.sub(r"[\s_]+", "", text)
    text = re.sub(r"\((?:METRIC|公制).*?\)", "", text)
    text = re.sub(r"\[(?:METRIC|公制).*?\]", "", text)
    if re.fullmatch(r"C\d{4}", text):
        text = text[1:]
    match = PACKAGE_TOKEN_RE.search(text)
    if match:
        return match.group(0)
    return re.sub(r"[^A-Z0-9]+", "", text)


def packages_compatible(expected: str, actual: str) -> bool:
    expected_token = canonical_package(expected)
    actual_token = canonical_package(actual)
    if not expected_token or not actual_token:
        return True
    return expected_token == actual_token


def classify_kind(records: Sequence[ComponentRecord]) -> str:
    prefixes = []
    for record in records:
        for designator in record.designators:
            prefix = reference_prefix(designator)
            if prefix and prefix not in prefixes:
                prefixes.append(prefix)

    if len(prefixes) == 1:
        return REFERENCE_KIND.get(prefixes[0], "unknown")

    footprints = [canonical_package(record.footprint) for record in records]
    if footprints and all(re.fullmatch(r"\d{4}", item or "") for item in footprints):
        return "capacitor"
    return "unknown"


def normalize_value(value: str) -> str:
    text = str(value).strip().strip("'\"")
    text = (
        text.replace("MΩ", "megaohm")
        .replace("mΩ", "milliohm")
        .replace("MOhm", "megaohm")
        .replace("mOhm", "milliohm")
    )
    text = text.lower()
    text = (
        text.replace("μ", "u")
        .replace("µ", "u")
        .replace("Ω", "ohm")
        .replace("ω", "ohm")
        .replace("±", "+/-")
        .replace("＋/－", "+/-")
        .replace("＋", "+")
        .replace("－", "-")
    )
    text = text.replace("volts", "v").replace("volt", "v").replace("vdc", "v")
    return re.sub(r"\s+", "", text)


def canonical_quantity(value: str) -> Optional[Tuple[str, float]]:
    text = normalize_value(value)
    match = re.fullmatch(
        r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)([a-z]+)",
        text,
    )
    if not match:
        # 电阻简写：10k / 4k7 / 4R7 / 100R / R100 / 1M（无单位时按欧姆惯例判读；
        # 只有 k/M 两个后缀足够无歧义，毫欧的 m 后缀一律不猜）
        shorthand = _shorthand_resistance(text)
        if shorthand is not None:
            return "resistance", shorthand
        return None
    unit = match.group(2)
    unit_info = UNIT_FACTORS.get(unit)
    if not unit_info:
        # 如 `10kΩ` 归一化成 `10kohm` 能命中上表；`10k` 这类走简写分支
        shorthand = _shorthand_resistance(text)
        if shorthand is not None:
            return "resistance", shorthand
        return None
    dimension, factor = unit_info
    return dimension, float(match.group(1)) * factor


def values_equivalent(expected: str, actual: str) -> bool:
    left = normalize_value(expected)
    right = normalize_value(actual)
    if left == right:
        return True

    if {left, right} <= {"np0", "c0g"}:
        return True

    percent_left = left.startswith("+/-") and left.endswith("%")
    percent_right = right.startswith("+/-") and right.endswith("%")
    if percent_left or percent_right:
        if left.replace("+/-", "") == right.replace("+/-", ""):
            return True

    expected_quantity = canonical_quantity(left)
    actual_quantity = canonical_quantity(right)
    if expected_quantity and actual_quantity:
        if expected_quantity[0] != actual_quantity[0]:
            return False
        difference = abs(expected_quantity[1] - actual_quantity[1])
        scale = max(abs(expected_quantity[1]), abs(actual_quantity[1]), 1.0)
        return difference / scale < 1e-9

    return False


def find_field_spec(label: str) -> Optional[FieldSpec]:
    return FIELD_BY_INPUT_LABEL.get(normalize_label(label))


# -------------------------------------------------------- Value/参数值 列解析
#
# 导出表的「参数值 / Value / Comment」列经常本身就是可核验量（`100nF 50V`、
# `10uH`、`10k 1%`、`22uF 25V`），只读 attributes 会把它们当成“导出缺少容值”，
# 这是批量误报的根因。下面把 Value 文本切成「数值+单位」与「±x%」，
# 映射到 FIELD_SPECS 的字段后再走同一套比对逻辑。

# 单位 -> (量纲, 换算系数)；全部小写，长单位优先匹配
QUANTITY_UNITS = {
    "pf": ("capacitance", 1e-12),
    "nf": ("capacitance", 1e-9),
    "uf": ("capacitance", 1e-6),
    "mf": ("capacitance", 1e-3),
    "nh": ("inductance", 1e-9),
    "uh": ("inductance", 1e-6),
    "mh": ("inductance", 1e-3),
    "milliohm": ("resistance", 1e-3),
    "kohm": ("resistance", 1e3),
    "megaohm": ("resistance", 1e6),
    "ohm": ("resistance", 1.0),
    "khz": ("frequency", 1e3),
    "mhz": ("frequency", 1e6),
    "ghz": ("frequency", 1e9),
    "hz": ("frequency", 1.0),
    "ma": ("current", 1e-3),
    "ua": ("current", 1e-6),
    "mv": ("voltage", 1e-3),
    "kw": ("power", 1e3),
    "mw": ("power", 1e-3),
    "v": ("voltage", 1.0),
    "a": ("current", 1.0),
    "w": ("power", 1.0),
    "f": ("capacitance", 1.0),
    "h": ("inductance", 1.0),
}

DIMENSION_FIELD = {
    "capacitance": "capacitance",
    "resistance": "resistance",
    "inductance": "inductance",
    "voltage": "voltage",
    "current": "current",
    "power": "power",
    "frequency": "frequency",
}

# 展示用单位阶梯：输出串要能被 normalize_value / canonical_quantity 反解回来
QUANTITY_LADDER = {
    "capacitance": ((1e-12, "pF"), (1e-9, "nF"), (1e-6, "uF"), (1e-3, "mF"), (1.0, "F")),
    "inductance": ((1e-9, "nH"), (1e-6, "uH"), (1e-3, "mH"), (1.0, "H")),
    "resistance": ((1e-3, "mΩ"), (1.0, "Ω"), (1e3, "kΩ"), (1e6, "MΩ")),
    "voltage": ((1e-3, "mV"), (1.0, "V")),
    "current": ((1e-6, "uA"), (1e-3, "mA"), (1.0, "A")),
    "power": ((1e-3, "mW"), (1.0, "W")),
    "frequency": ((1.0, "Hz"), (1e3, "kHz"), (1e6, "MHz"), (1e9, "GHz")),
}

_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_UNIT_ALT = "|".join(
    sorted((re.escape(unit) for unit in QUANTITY_UNITS), key=len, reverse=True)
)
_QUANTITY_RE = re.compile(r"(" + _NUMBER + r")(" + _UNIT_ALT + r")")
_RANGE_RE = re.compile(r"^" + _NUMBER + r"[-~]" + _NUMBER)
_PERCENT_RE = re.compile(r"^(?:\+/-|\+-)?(" + _NUMBER + r")[%\uff05]$")

# 简写：只在位号类别对得上时才解析，避免把 `104` 当成电容的 pF 码用在电阻上
_SHORTHAND_R_DECIMAL = re.compile(r"^(\d+)[rR](\d+)$")     # 4R7 -> 4.7 Ω
_SHORTHAND_R_SUFFIX = re.compile(r"^(\d+)[rR]$")           # 100R / 0R -> 100 / 0 Ω
_SHORTHAND_R_PREFIX = re.compile(r"^[rR](\d+)$")           # R100 -> 0.100 Ω
_SHORTHAND_KILO = re.compile(r"^(\d+(?:\.\d+)?)([kKmM])$")  # 10k / 1M / 10m
_SHORTHAND_KILO_DECIMAL = re.compile(r"^(\d+)[kK](\d+)$")   # 4k7 -> 4.7 kΩ
_CAP_PF_CODE = re.compile(r"^(\d)(\d)(\d)$")               # 104 -> 100nF
_CAP_NANO_DECIMAL = re.compile(r"^(\d+)n(\d+)$")           # 2n2 -> 2.2 nF
_CAP_PICO_DECIMAL = re.compile(r"^(\d+)p(\d+)$")           # 4p7 -> 4.7 pF


def trim_number(value: float) -> str:
    text = "%.6g" % value
    return text


def format_quantity(dimension: str, value: float) -> str:
    """把量纲值格式化成可反解的短串，如 1e-7 F -> ``100nF``、1e4 Ω -> ``10kΩ``。"""
    ladder = QUANTITY_LADDER[dimension]
    base_unit = ladder[[scale for scale, _ in ladder].index(1.0)][1]
    if value == 0:
        # 0Ω 这类直接给基准单位，别掉到最小档写成 0mΩ
        return "0" + base_unit
    magnitude = abs(value)
    chosen = ladder[0]
    for scale, unit in ladder:                 # 从大到小挑「商 ≥ 1」的第一档
        if scale and magnitude >= scale * (1 - 1e-12):
            chosen = (scale, unit)
    scale, unit = chosen
    return trim_number(value / scale) + unit


# 各类器件允许从 Value 列推断的量纲：推断错的代价比不推断大得多
INFER_DIMENSIONS = {
    "capacitor": ("capacitance", "voltage", "resistance", "tolerance"),
    "resistor": ("resistance", "power", "tolerance"),
    "inductor": ("inductance", "current", "resistance", "tolerance"),
    "crystal": ("frequency", "capacitance", "tolerance"),
    "diode": ("voltage", "current", "power"),
    "tvs": ("voltage", "current", "power"),
    "mos": ("voltage", "current", "power"),
}

# 同一种量纲在不同器件上落到不同字段（晶振的 pF 是负载电容，不是电容量）
DIMENSION_FIELD_BY_KIND = {
    "crystal": {"capacitance": "load_capacitance"},
}


def scan_quantities(value: str, kind: str = "unknown") -> List[Tuple[str, str]]:
    """从 Value/参数值 文本里解析出 ``(字段键, 归一化值串)``。

    能识别 ``100nF 50V``、``10uH``、``22uF 25V``、``10k 1%``、``4R7``、
    ``100R``、``0R``、``1M``、``2n2``、``104`` 等写法。
    电压/电流区间（``5.5-36V``）不当作额定值，避免拿 36V 去和接口比对。
    """
    if not value:
        return []
    allowed = INFER_DIMENSIONS.get(kind, ())
    if not allowed:
        return []

    raw = str(value).strip().strip("'\"")
    raw = (
        raw.replace("MΩ", "megaohm")
        .replace("mΩ", "milliohm")
        .replace("MOhm", "megaohm")
        .replace("mOhm", "milliohm")
        .replace("μ", "u")
        .replace("µ", "u")
        .replace("Ω", "ohm")
        .replace("ω", "ohm")
        .replace("±", "+/-")
        .replace("＋", "+")
        .replace("－", "-")
    )

    found: List[Tuple[str, str]] = []

    # 精度先整串抓走（`1%`、`±5%`、`+/-1%`），避免被空格/斜杠切碎
    for percent in re.findall(r"(?:\+/-|\+-|±)?\s*(" + _NUMBER + r")\s*[%\uff05]", raw):
        if "tolerance" in allowed:
            found.append(("tolerance", "±" + trim_number(float(percent)) + "%"))
    without_percent = re.sub(r"(?:\+/-|\+-)?\s*" + _NUMBER + r"\s*[%\uff05]", " ", raw)

    for chunk in re.split(r"[\s,;，；/]+", without_percent):
        chunk = chunk.strip()
        if not chunk:
            continue
        lowered = chunk.lower()
        if _RANGE_RE.match(lowered):
            continue

        quantity = _QUANTITY_RE.fullmatch(lowered)
        if quantity:
            dimension, factor = QUANTITY_UNITS[quantity.group(2)]
            if dimension not in allowed:
                continue
            field = DIMENSION_FIELD_BY_KIND.get(kind, {}).get(
                dimension, DIMENSION_FIELD[dimension])
            found.append((
                field,
                format_quantity(dimension, float(quantity.group(1)) * factor),
            ))
            continue

        if kind == "resistor" and "resistance" in allowed:
            resistance = _shorthand_resistance(chunk)
            if resistance is not None:
                found.append(("resistance", format_quantity("resistance", resistance)))
                continue

        if kind == "capacitor" and "capacitance" in allowed:
            capacitance = _shorthand_capacitance(lowered)
            if capacitance is not None:
                found.append(("capacitance", format_quantity("capacitance", capacitance)))
                continue

    return found


def _shorthand_resistance(chunk: str) -> Optional[float]:
    """电阻简写：4R7 / 100R / 0R / R100 / 10k / 4k7 / 1M / 10m。"""
    match = _SHORTHAND_R_DECIMAL.match(chunk)
    if match:
        return float("%s.%s" % (match.group(1), match.group(2)))
    match = _SHORTHAND_R_SUFFIX.match(chunk)
    if match:
        return float(match.group(1))
    match = _SHORTHAND_R_PREFIX.match(chunk)
    if match:
        return float("0." + match.group(1))
    match = _SHORTHAND_KILO_DECIMAL.match(chunk)
    if match:
        return float("%s.%s" % (match.group(1), match.group(2))) * 1e3
    match = _SHORTHAND_KILO.match(chunk)
    if match:
        suffix = match.group(2)
        factor = {"k": 1e3, "K": 1e3, "M": 1e6, "m": 1e-3}[suffix]
        return float(match.group(1)) * factor
    return None


def _shorthand_capacitance(chunk: str) -> Optional[float]:
    """电容简写：104/103 三位 pF 码、2n2、4p7。"""
    match = _CAP_PF_CODE.match(chunk)
    if match:
        return float(match.group(1) + match.group(2)) * 10 ** int(match.group(3)) * 1e-12
    match = _CAP_NANO_DECIMAL.match(chunk)
    if match:
        return float("%s.%s" % (match.group(1), match.group(2))) * 1e-9
    match = _CAP_PICO_DECIMAL.match(chunk)
    if match:
        return float("%s.%s" % (match.group(1), match.group(2))) * 1e-12
    return None


def find_api_attribute(
    item: Dict[str, object],
    spec: FieldSpec,
) -> Optional[Tuple[str, str]]:
    aliases = [normalize_label(alias) for alias in spec.api_labels]
    candidates = []
    for attribute in item.get("attributes") or []:
        name = str(attribute.get("attribute_name_en") or "")
        value = str(attribute.get("attribute_value_name") or "")
        actual = normalize_label(name)
        if not actual or not value or value == "-":
            continue
        for alias in aliases:
            if actual == alias:
                score = 1000 + len(alias)
            elif alias in actual:
                score = len(alias)
            else:
                continue
            candidates.append((score, name, value))
    if not candidates:
        return None
    _, name, value = max(candidates, key=lambda row: row[0])
    return name, value


def describe_contains(item: Dict[str, object], value: str) -> bool:
    expected = normalize_value(value)
    describe = normalize_value(str(item.get("describe") or ""))
    return bool(expected and expected in describe)


MISSING_PARAMETER_TEMPLATE = "导出未提供%s，需按型号核实"
MISSING_UNVERIFIABLE_TEMPLATE = "导出未提供%s（导出表通常不含该字段），需按型号核实"


def normalize_attribute_value(spec: FieldSpec, value: str, kind: str) -> str:
    """把 attributes 里的简写（`104`、`4R7`、`10k`）归一成可反解的标准串。"""
    if spec.key in ("capacitance", "resistance", "inductance", "tolerance"):
        for field, normalized in scan_quantities(value, kind):
            if field == spec.key:
                return normalized
    return value


def export_parameter_values(
    records: Sequence[ComponentRecord],
    kind: str,
) -> Dict[str, List[str]]:
    """汇总导出里的可核验参数：attributes 优先，Value/参数值 列补充。"""
    exported: Dict[str, List[str]] = {}
    inferred: Dict[str, List[str]] = {}

    for record in records:
        for label, value in record.attributes:
            spec = find_field_spec(label)
            if spec is None:
                continue
            exported.setdefault(spec.key, []).append(
                normalize_attribute_value(spec, value, kind)
            )
        for key, value in scan_quantities(record.value, kind):
            if key in exported:
                # attributes 已经给出该字段，Value 只作为交叉校验的补充
                if not any(values_equivalent(value, existing)
                           for existing in exported[key]):
                    inferred.setdefault(key, []).append(value)
                continue
            inferred.setdefault(key, []).append(value)

    for key, values in inferred.items():
        exported.setdefault(key, []).extend(values)
    return exported


def check_parameters(
    records: Sequence[ComponentRecord],
    item: Dict[str, object],
    kind: str,
) -> List[ReviewIssue]:
    issues: List[ReviewIssue] = []
    exported_values = export_parameter_values(records, kind)

    for spec in FIELD_SPECS:
        values = exported_values.get(spec.key, [])
        if not values:
            if kind in spec.critical_kinds:
                template = (
                    MISSING_PARAMETER_TEMPLATE
                    if spec.value_inferrable
                    else MISSING_UNVERIFIABLE_TEMPLATE
                )
                add_issue(
                    issues,
                    ReviewIssue(
                        "missing_export_parameter",
                        template % spec.label,
                    ),
                )
            continue

        distinct_values = []
        for value in values:
            if not any(
                values_equivalent(value, existing)
                for existing in distinct_values
            ):
                distinct_values.append(value)
        if len(distinct_values) > 1:
            add_issue(
                issues,
                ReviewIssue(
                    "parameter_conflict",
                    "同一型号的%s不一致: %s"
                    % (spec.label, ", ".join(values)),
                    "error",
                ),
            )

        expected = values[0]
        actual = find_api_attribute(item, spec)
        if actual is None:
            if describe_contains(item, expected):
                continue
            add_issue(
                issues,
                ReviewIssue(
                    "unverified_parameter",
                    "%s无法核实: 导出=%s" % (spec.label, expected),
                ),
            )
            continue

        actual_name, actual_value = actual
        if not values_equivalent(expected, actual_value):
            add_issue(
                issues,
                ReviewIssue(
                    "parameter_mismatch",
                    "%s冲突: 导出=%s，接口%s=%s"
                    % (spec.label, expected, actual_name, actual_value),
                    "error",
                ),
            )
    return issues


def local_parameter_snapshot(
    records: Sequence[ComponentRecord],
    kind: str,
) -> Dict[str, str]:
    """离线自检：只回显导出里能核实到的参数，供 --no-network 使用。"""
    exported = export_parameter_values(records, kind)
    snapshot: Dict[str, str] = {}
    for spec in FIELD_SPECS:
        values = exported.get(spec.key, [])
        if values:
            snapshot[spec.key] = values[0]
    return snapshot


def check_local_parameters(
    records: Sequence[ComponentRecord],
    kind: str,
) -> List[ReviewIssue]:
    """--no-network 下的本地参数自检：只报导出内部矛盾与确实缺的关键字段。"""
    issues: List[ReviewIssue] = []
    exported = export_parameter_values(records, kind)

    for spec in FIELD_SPECS:
        values = exported.get(spec.key, [])
        if not values:
            if kind in spec.critical_kinds:
                template = (
                    MISSING_PARAMETER_TEMPLATE
                    if spec.value_inferrable
                    else MISSING_UNVERIFIABLE_TEMPLATE
                )
                add_issue(
                    issues,
                    ReviewIssue(
                        "missing_export_parameter",
                        template % spec.label,
                    ),
                )
            continue

        distinct_values: List[str] = []
        for value in values:
            if not any(
                values_equivalent(value, existing)
                for existing in distinct_values
            ):
                distinct_values.append(value)
        if len(distinct_values) > 1:
            add_issue(
                issues,
                ReviewIssue(
                    "parameter_conflict",
                    "同一型号的%s不一致: %s"
                    % (spec.label, ", ".join(values)),
                    "error",
                ),
            )

    # 位号/封装/型号这类结构性字段在离线时也要检查
    for record in records:
        if not record.part_number.strip():
            add_issue(
                issues,
                ReviewIssue("missing_mpn", "导出记录缺少型号", "error"),
            )
        if not record.designators:
            add_issue(
                issues,
                ReviewIssue("missing_designator", "导出记录缺少位号", "error"),
            )
    return issues


def build_model_reviews(
    records: Sequence[ComponentRecord],
    limit: int,
    jobs: int,
    cache_path: str,
    cache_ttl: int,
    use_cache: bool,
    lookup_fn: Optional[Callable[..., Dict[str, object]]] = None,
    offline: bool = False,
) -> List[ModelReview]:
    groups: Dict[str, Dict[str, object]] = {}
    order: List[str] = []

    for record in records:
        mpn = record.part_number.strip()
        if not mpn:
            continue
        key = normalize_mpn(mpn)
        if key not in groups:
            groups[key] = {"mpn": mpn, "records": [], "designators": []}
            order.append(key)
        group = groups[key]
        group["records"].append(record)
        for designator in record.designators:
            if designator not in group["designators"]:
                group["designators"].append(designator)

    if not order:
        return []

    if offline:
        reviews: List[ModelReview] = []
        for key in order:
            group = groups[key]
            group_records = group["records"]
            kind = classify_kind(group_records)
            reviews.append(ModelReview(
                mpn=str(group["mpn"]),
                designators=list(group["designators"]),
                kind=kind,
                item=None,
                exact=False,
                issues=check_local_parameters(group_records, kind),
                local_parameters=local_parameter_snapshot(group_records, kind),
                network_skipped=True,
            ))
        return reviews

    unique_mpns = [str(groups[key]["mpn"]) for key in order]
    if lookup_fn is None:
        lookup_fn = lookup_target
    worker_count = max(1, min(jobs, len(unique_mpns)))
    with concurrent.futures.ThreadPoolExecutor(max_workers=worker_count) as pool:
        lookup_results = list(pool.map(
            lambda mpn: lookup_fn(
                mpn,
                limit=limit,
                cache_path=cache_path,
                cache_ttl=cache_ttl,
                use_cache=use_cache,
            ),
            unique_mpns,
        ))
    lookup_by_key = {
        normalize_mpn(str(result.get("mpn") or mpn)): result
        for mpn, result in zip(unique_mpns, lookup_results)
    }

    reviews: List[ModelReview] = []
    for key in order:
        group = groups[key]
        group_records = group["records"]
        result = lookup_by_key[key]
        item = result.get("item") if isinstance(result.get("item"), dict) else None
        exact = bool(result.get("exact"))
        issues: List[ReviewIssue] = []
        kind = classify_kind(group_records)

        error = result.get("error")
        if error:
            add_issue(
                issues,
                ReviewIssue("lookup_error", "接口查询失败: %s" % error, "error"),
            )
        elif not exact:
            add_issue(
                issues,
                ReviewIssue(
                    "no_exact_match",
                    "接口没有精确匹配型号，需要人工确认",
                    "error",
                ),
            )

        if item is not None and exact and not error:
            stock = int(item.get("stockCount") or 0)
            if stock <= 0:
                add_issue(
                    issues,
                    ReviewIssue("out_of_stock", "无现货，需要替代型号", "error"),
                )

            actual_package = package(item)
            for expected_package in {
                record.footprint for record in group_records if record.footprint
            }:
                if not packages_compatible(expected_package, actual_package):
                    add_issue(
                        issues,
                        ReviewIssue(
                            "package_mismatch",
                            "封装冲突: 导出=%s，接口=%s"
                            % (expected_package, actual_package),
                            "error",
                        ),
                    )

            for issue in check_parameters(group_records, item, kind):
                add_issue(issues, issue)

        reviews.append(ModelReview(
            mpn=str(group["mpn"]),
            designators=list(group["designators"]),
            kind=kind,
            item=item,
            exact=exact,
            issues=issues,
        ))

    return reviews


def run_review(
    source_name: str,
    text: str,
    limit: int,
    jobs: int,
    cache_path: str,
    cache_ttl: int,
    use_cache: bool,
    lookup_fn: Optional[Callable[..., Dict[str, object]]] = None,
    offline: bool = False,
) -> Dict[str, object]:
    records, parse_warnings = parse_text(text)
    reviews = build_model_reviews(
        records,
        limit=limit,
        jobs=jobs,
        cache_path=cache_path,
        cache_ttl=cache_ttl,
        use_cache=use_cache,
        lookup_fn=lookup_fn,
        offline=offline,
    )
    issue_count = len(parse_warnings) + sum(
        len(review.issues) for review in reviews
    )
    return {
        "source": source_name,
        "record_count": len(records),
        "model_count": len(reviews),
        "issue_count": issue_count,
        "parse_warnings": list(parse_warnings),
        "network_skipped": bool(offline),
        "models": [review.as_dict() for review in reviews],
    }


def print_human(payload: Dict[str, object], verbose: bool) -> None:
    print(
        "预检: %s 条记录 -> %s 个型号，发现 %s 个问题"
        % (
            payload["record_count"],
            payload["model_count"],
            payload["issue_count"],
        )
    )
    if payload.get("network_skipped"):
        print("模式: --no-network 本地参数自检（未联网，未做立创库存/封装/参数比对）")

    parse_warnings = payload.get("parse_warnings") or []
    if parse_warnings:
        print("")
        print("[解析]")
        for warning in parse_warnings:
            print("- %s" % warning)

    models = payload.get("models") or []
    problem_models = [review for review in models if review["issues"]]
    for review in problem_models:
        refs = " ".join(review["designators"])
        suffix = " (%s)" % refs if refs else ""
        print("")
        print("[%s] %s%s" % (review["kind"], review["mpn"], suffix))
        local = review.get("local_parameters") or {}
        if local:
            print("  导出解析到: %s" % ", ".join(
                "%s=%s" % (key, value) for key, value in local.items()
            ))
        for issue in review["issues"]:
            print("- %s" % issue["message"])

    if verbose:
        passed = [review for review in models if not review["issues"]]
        if passed:
            print("")
            print("[通过]")
            for review in passed:
                refs = " ".join(review["designators"])
                detail = " ".join(
                    item
                    for item in (
                        review.get("component_code"),
                        review.get("package"),
                        "库存=%s" % review.get("stock")
                        if review.get("stock") is not None
                        else None,
                    )
                    if item
                )
                print(
                    "- %s%s%s"
                    % (
                        review["mpn"],
                        " (%s)" % refs if refs else "",
                        "  %s" % detail if detail else "",
                    )
                )

    if not parse_warnings and not problem_models:
        print("未发现可自动识别的问题。")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="一次完成 EDA/BOM 导出解析、去重、立创批量核验与问题筛选",
    )
    parser.add_argument("source", help="导出文件；使用 - 从标准输入读取")
    parser.add_argument("--jobs", type=int, default=6, help="并发查询数，默认 6")
    parser.add_argument("--limit", type=int, default=20, help="每个型号候选条数")
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="忽略本地缓存并重新请求接口",
    )
    parser.add_argument(
        "--cache-ttl",
        type=int,
        default=DEFAULT_CACHE_TTL,
        help="缓存有效期（秒），默认 86400",
    )
    parser.add_argument(
        "--cache-file",
        default=str(DEFAULT_CACHE_PATH),
        help="缓存文件路径",
    )
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="同时输出通过项",
    )
    parser.add_argument(
        "--no-network",
        action="store_true",
        help="只做本地参数自检，不联网（离线环境与测试用）",
    )
    args = parser.parse_args()

    try:
        text, source_name = read_source(args.source)
    except OSError as error:
        print("读取失败: %s" % error, file=sys.stderr)
        return 1

    payload = run_review(
        source_name,
        text,
        limit=args.limit,
        jobs=args.jobs,
        cache_path=args.cache_file,
        cache_ttl=args.cache_ttl,
        use_cache=not args.no_cache,
        offline=args.no_network,
    )
    if args.as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print_human(payload, verbose=args.verbose)
    return 0 if payload["issue_count"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
