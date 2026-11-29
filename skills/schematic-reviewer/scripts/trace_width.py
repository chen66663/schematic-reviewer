'''IPC-2221 走线/过孔载流量计算：由电流反推线宽，或由线宽反推载流

公式 I = k * dT^0.44 * A^0.725
    k   外层 0.048，内层 0.024
    dT  允许温升 ℃
    A   铜截面积 mil^2

    走线  A = 线宽(mil) * 铜厚(mil)
    过孔  A = π * ((d/2 + t)^2 - (d/2)^2)，d 为孔径、t 为镀铜厚（单位换算成 mil）
          过孔载流沿用外层系数 k=0.048（IPC-2221 没有专门的过孔曲线，
          这是业内通行的“等效外层走线”口径，属偏乐观的近似，实际按孔内
          电镀均匀性与散热条件再降额）

用法:
    python trace_width.py width   --current 3 --copper 1 --layer outer --dt 10
    python trace_width.py current --width 50 --copper 1 --layer outer --dt 10
    python trace_width.py via     --current 3 --drill-mm 0.3 --plating-um 25 --count 4
    python trace_width.py table
    任意子命令加 --json 输出结构化结果。

注意: IPC-2221 的曲线是保守下限，不是“刚好够用”的推荐值；
      大电流路径请按 1.5~2 倍裕量取线宽与孔数，并按整板散热条件复核温升。
'''

import argparse
import json
import math
import sys

if not sys.stdout.isatty() and hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

MIL_PER_MM = 1.0 / 0.0254
COPPER_THICKNESS_MIL = {
    '0.5': 0.685,
    '1': 1.37,
    '2': 2.74,
    '3': 4.11,
}
K_OUTER = 0.048
K_INNER = 0.024

# 过孔载流一律按外层系数当量（IPC-2221 无过孔曲线）
VIA_K = K_OUTER
VIA_DRILL_COMPARE_MM = (0.2, 0.3, 0.4)

MARGIN_NOTE = '注: IPC-2221 是保守下限，实际设计按 1.5~2 倍裕量；温升按整板散热条件复核'


class InputError(Exception):
    pass


def layer_k(layer):
    return K_OUTER if layer == 'outer' else K_INNER


def current_for(width_mil, thickness_mil, dt, layer):
    section = width_mil * thickness_mil
    return layer_k(layer) * dt ** 0.44 * section ** 0.725


def width_for(current, thickness_mil, dt, layer):
    section = (current / (layer_k(layer) * dt ** 0.44)) ** (1.0 / 0.725)
    return section / thickness_mil


def to_mm(mil):
    return mil * 0.0254


def to_mil(mm):
    return mm * MIL_PER_MM


def via_section_mil2(drill_mm, plating_um):
    """镀通孔铜环截面积（mil^2）：A = π·((d/2+t)² − (d/2)²)。"""
    radius_mil = to_mil(drill_mm) / 2.0
    plating_mil = to_mil(plating_um / 1000.0)
    outer = radius_mil + plating_mil
    return math.pi * (outer ** 2 - radius_mil ** 2)


def via_current(drill_mm, plating_um, dt):
    """单孔载流 A（用 IPC-2221 同系数替换截面积）。"""
    return VIA_K * dt ** 0.44 * via_section_mil2(drill_mm, plating_um) ** 0.725


def trim(value):
    text = '%.2f' % value
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    return text


def num(value, digits=2):
    text = ('%.' + str(digits) + 'f') % value
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    return text or '0'


def describe(copper, layer, dt):
    layer_text = '外层' if layer == 'outer' else '内层'
    return '%soz 铜厚, %s, ΔT<=%s℃' % (copper, layer_text, trim(dt))


def validate_positive(**values):
    for name, value in values.items():
        if value is None or value <= 0:
            raise InputError('%s 必须为正数' % name)


def report_width(args):
    validate_positive(电流=args.current, 温升=args.dt)
    thickness = COPPER_THICKNESS_MIL[args.copper]
    minimum = width_for(args.current, thickness, args.dt, args.layer)
    suggestions = [
        {'factor': factor, 'mil': minimum * factor, 'mm': to_mm(minimum * factor)}
        for factor in (1.5, 2.0)
    ]

    if args.json:
        print(json.dumps({
            'mode': 'width',
            'current_a': args.current,
            'copper_oz': args.copper,
            'copper_mil': thickness,
            'layer': args.layer,
            'dt_c': args.dt,
            'width_min_mil': minimum,
            'width_min_mm': to_mm(minimum),
            'suggestions': suggestions,
            'note': MARGIN_NOTE,
        }, ensure_ascii=False, indent=2))
        return 0

    print('电流 %s A, %s' % (trim(args.current), describe(args.copper, args.layer, args.dt)))
    print('  最小线宽: %.1f mil (%.2f mm)' % (minimum, to_mm(minimum)))
    for row in suggestions:
        print('  建议线宽(%sx): %.1f mil (%.2f mm)' % (
            trim(row['factor']), row['mil'], row['mm']))
    print('  %s' % MARGIN_NOTE)
    return 0


def report_current(args):
    validate_positive(线宽=args.width, 温升=args.dt)
    thickness = COPPER_THICKNESS_MIL[args.copper]
    current = current_for(args.width, thickness, args.dt, args.layer)
    half = args.width / 2
    half_current = current_for(half, thickness, args.dt, args.layer)

    if args.json:
        print(json.dumps({
            'mode': 'current',
            'width_mil': args.width,
            'width_mm': to_mm(args.width),
            'copper_oz': args.copper,
            'copper_mil': thickness,
            'layer': args.layer,
            'dt_c': args.dt,
            'current_a': current,
            'half_width_mil': half,
            'half_width_current_a': half_current,
            'note': MARGIN_NOTE,
        }, ensure_ascii=False, indent=2))
        return 0

    print('线宽 %s mil (%.2f mm), %s' % (
        trim(args.width), to_mm(args.width), describe(args.copper, args.layer, args.dt)
    ))
    print('  载流能力: %.2f A' % current)
    print('  线宽减半(%s mil)时约 %.2f A' % (trim(half), half_current))
    print('  %s' % MARGIN_NOTE)
    return 0


def report_via(args):
    validate_positive(电流=args.current, 孔径=args.drill_mm, 镀铜厚=args.plating_um)
    if args.count is not None and args.count < 0:
        raise InputError('孔数不能为负')

    per_via = via_current(args.drill_mm, args.plating_um, args.dt)
    if per_via <= 0:
        raise InputError('孔径与镀铜厚算出的截面积为零，检查输入')
    needed = int(math.ceil(args.current / per_via - 1e-9))
    needed_with_margin = int(math.ceil(2.0 * args.current / per_via - 1e-9))

    comparison = []
    for drill in VIA_DRILL_COMPARE_MM:
        single = via_current(drill, args.plating_um, args.dt)
        comparison.append({
            'drill_mm': drill,
            'per_via_a': single,
            'vias_needed': int(math.ceil(args.current / single - 1e-9)),
        })

    result = {
        'mode': 'via',
        'current_a': args.current,
        'drill_mm': args.drill_mm,
        'plating_um': args.plating_um,
        'dt_c': args.dt,
        'section_mil2': via_section_mil2(args.drill_mm, args.plating_um),
        'per_via_a': per_via,
        'vias_needed': needed,
        'vias_needed_2x': needed_with_margin,
        'count': args.count,
        'comparison': comparison,
        'note': MARGIN_NOTE,
    }
    if args.count:
        total = per_via * args.count
        result['total_capacity_a'] = total
        result['margin_ratio'] = total / args.current
        result['ok'] = total >= args.current

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get('ok', True) else 0

    print('过孔载流: 孔径 %s mm, 镀铜 %s µm, ΔT<=%s℃' % (
        trim(args.drill_mm), trim(args.plating_um), trim(args.dt)))
    print('  单孔铜环截面积 = π·((d/2+t)²−(d/2)²) = %s mil²（%.4f mm²）' % (
        num(result['section_mil2'], 1),
        result['section_mil2'] * 0.0254 ** 2))
    print('  单孔载流 ≈ %.2f A  →  %s A 至少需要 %s 个孔' % (
        per_via, trim(args.current), needed))
    if args.count:
        print('  给定 %s 个孔：合计 %.2f A，裕量 %.2f 倍%s' % (
            args.count, result['total_capacity_a'], result['margin_ratio'],
            '' if result['ok'] else '  ⚠️ 不足，需增加孔数'))
    print('  参考（同一镀铜厚、同一 ΔT）:')
    for row in comparison:
        print('    孔径 %s mm → 单孔 %.2f A，%s A 需 %s 孔' % (
            trim(row['drill_mm']), row['per_via_a'], trim(args.current),
            row['vias_needed']))
    print('    过孔尽量塞满焊盘之间，孔数按电流均分并留 2 倍孔数以上')
    print('  %s' % MARGIN_NOTE)
    return 0


def print_table():
    sections = (
        ('1oz 铜厚 · 外层走线', '1', 'outer', (10, 20, 30),
         (5, 8, 10, 15, 20, 25, 30, 40, 50, 60, 75, 100, 125, 150, 200, 250, 300)),
        ('1oz 铜厚 · 内层走线（约为外层的 50%~70%）', '1', 'inner', (10, 20),
         (10, 20, 30, 50, 75, 100, 150, 200)),
        ('2oz 铜厚 · 外层走线（大电流板常用）', '2', 'outer', (10, 20),
         (20, 30, 50, 75, 100, 150, 200)),
    )
    thickness_cache = {}
    for title, copper, layer, temps, widths in sections:
        thickness = thickness_cache.get(copper)
        if thickness is None:
            thickness = COPPER_THICKNESS_MIL[copper]
            thickness_cache[copper] = thickness
        print('')
        print('## %s' % title)
        print('')
        header = ['线宽(mil)', '线宽(mm)'] + ['ΔT=%s℃ 电流(A)' % t for t in temps]
        print('| ' + ' | '.join(header) + ' |')
        print('|' + '|'.join(['---:'] * len(header)) + '|')
        for width in widths:
            cells = ['%s' % width, '%.2f' % to_mm(width)]
            for t in temps:
                cells.append('%.2f' % current_for(width, thickness, t, layer))
            print('| ' + ' | '.join(cells) + ' |')
    print('')
    print('> %s' % MARGIN_NOTE)


def common(parser):
    parser.add_argument('--copper', choices=sorted(COPPER_THICKNESS_MIL), default='1')
    parser.add_argument('--layer', choices=('outer', 'inner'), default='outer')
    parser.add_argument('--dt', type=float, default=10.0, help='允许温升 ℃，默认 10')
    parser.add_argument('--json', action='store_true', help='输出 JSON')


def main():
    parser = argparse.ArgumentParser(
        description='IPC-2221 走线/过孔载流量计算（默认 1oz 外层、ΔT<=10℃）',
    )
    subparsers = parser.add_subparsers(dest='command')

    width_parser = subparsers.add_parser('width', help='由电流反推最小线宽')
    common(width_parser)
    width_parser.add_argument('--current', type=float, required=True, help='电流 A')

    current_parser = subparsers.add_parser('current', help='由线宽反推载流能力')
    common(current_parser)
    current_parser.add_argument('--width', type=float, required=True, help='线宽 mil')

    via_parser = subparsers.add_parser('via', help='过孔载流与所需孔数')
    common(via_parser)
    via_parser.add_argument('--current', type=float, required=True, help='需要通过的电流 A')
    via_parser.add_argument('--drill-mm', type=float, required=True, help='过孔钻孔直径 mm')
    via_parser.add_argument('--plating-um', type=float, default=25.0,
                            help='孔壁镀铜厚度 µm，默认 25（1mil）')
    via_parser.add_argument('--count', type=int, default=None,
                            help='图上实际并联孔数（可选，用于校核）')

    subparsers.add_parser('table', help='输出 IPC-2221 速查表（Markdown）')

    args = parser.parse_args()

    try:
        if args.command == 'table':
            print_table()
            return 0
        if args.command == 'width':
            return report_width(args)
        if args.command == 'current':
            return report_current(args)
        if args.command == 'via':
            return report_via(args)
    except InputError as exc:
        sys.stderr.write('输入错误: %s\n' % exc)
        return 2

    parser.print_help()
    return 0


if __name__ == '__main__':
    sys.exit(main())
