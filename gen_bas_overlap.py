# -*- coding: utf-8 -*-
"""
gen_bas_overlap.py — 生成 Bad Apple 官方格式的 BAS 弹幕（重叠版）

背景: B 站播放器对每条 BAS 弹幕有启动/解析开销, 若弹幕内容与 progress 间隔
等长(零重叠), 任何延迟都会露出空白 -> 弹幕之间有间隙、音画对不上。
Bad Apple 官方弹幕(220 条)的做法: 每条内容 3s、progress 间隔 ~1s(3 倍重叠),
帧用 `x=-9999%` 隐藏 + `set/then set` 移入 + `duration` 递增 + `zIndex` 控制。
本脚本按同样格式生成: 每条 1s 内容(10 帧@10fps)、progress 间隔 500ms(2 倍重叠)。

用法:
    python gen_bas_overlap.py [--svg-dir video_bas_work/svg]
                              [--out-dir bas_ikun_v2]
                              [--max-kb 500]
                              [--potrace potrace.exe]

前置:
    1) 先用 video_to_bas.py 提取帧并跑 potrace(-u 1 -O 1), 得到 svg 目录
    2) 脚本会自动为高复杂度区段生成 -a 0(无角点)简化版 SVG 以压低体积
    3) 若 -a 0 简化后单条仍超过 --max-kb, 自动丢弃末帧(内容变 0.9s, 重叠仍成立)
"""
import argparse
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from video_to_bas import get_svg_info  # noqa: E402

DEFAULT_SVG = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'video_bas_work', 'svg')
DEFAULT_OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'bas_ikun_v2')
DEFAULT_POTRACE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'potrace.exe')

VB = '0 0 1280 720'
PLACEHOLDER_D = 'M0,0 1280,0 1280,720 0,720 0,0'   # 空帧占位(永不移入屏幕)
FILL = '0xFFFFFF'
FRAME_MS = 100                     # 10fps
N_TOTAL = 119                      # progress 0..59000ms, 间隔 500ms
A0_RANGE = (10, 84)                # 高复杂度帧区间, 需要 -a 0 简化版


def ensure_a0_svg(svg_dir, potrace_bin):
    """为高复杂度帧生成 -a 0 简化版 SVG(若不存在)"""
    a0_dir = svg_dir + '_a0'
    bmp_dir = os.path.join(os.path.dirname(svg_dir), 'bmp')
    if not os.path.isdir(a0_dir):
        os.makedirs(a0_dir)
    made = 0
    for i in range(A0_RANGE[0], A0_RANGE[1] + 1):
        out = os.path.join(a0_dir, '%06d.svg' % i)
        if os.path.exists(out):
            continue
        bmp = os.path.join(bmp_dir, '%06d.bmp' % i)
        if not os.path.exists(bmp):
            continue
        subprocess.run([potrace_bin, '-s', '-u', '1', '-O', '1', '-a', '0',
                        bmp, '-o', out], check=True, capture_output=True)
        made += 1
    if made:
        print('生成 %d 个 -a 0 简化 SVG -> %s' % (made, a0_dir))
    return a0_dir


def get_d(svg_dir, a0_dir, frame_idx):
    """返回帧的 d 数据; 无内容返回 None"""
    if A0_RANGE[0] <= frame_idx <= A0_RANGE[1]:
        p = os.path.join(a0_dir, '%06d.svg' % frame_idx)
        if os.path.exists(p):
            d, vb_w, vb_h = get_svg_info(p)
            if d:
                return d
    p = os.path.join(svg_dir, '%06d.svg' % frame_idx)
    if os.path.exists(p):
        d, vb_w, vb_h = get_svg_info(p)
        if d:
            return d
    return None


def collect_frames(svg_dir, a0_dir, idx):
    """第 idx 条弹幕的 10 帧 (frame_idx, d)"""
    start = idx * 5
    return [(start + k, get_d(svg_dir, a0_dir, start + k)) for k in range(10)]


def render(frames):
    lines = []
    n = len(frames)
    for k, (fidx, d) in enumerate(frames):
        dur = (k + 1) * FRAME_MS
        zi = k * 10000
        lines.append('def path f%d {' % k)
        lines.append('d="%s"' % (d if d else PLACEHOLDER_D).replace('"', '\\"'))
        lines.append('x = -9999%')
        lines.append('fillColor = %s' % FILL)
        lines.append('fillAlpha = 1')
        lines.append('width = 100%')
        lines.append('viewBox="%s"' % VB)
        lines.append('duration = %dms' % dur)
        lines.append('zIndex = %d' % zi)
        lines.append('}')
    for k in range(n):
        t = k * FRAME_MS
        lines.append('set f%d {x = -9999%%} %dms' % (k, t))
        if frames[k][1] is not None:          # 非空帧才移入屏幕
            lines.append('then set f%d {x = 0%%} 0s' % k)
    return '\r\n'.join(lines)


def main():
    ap = argparse.ArgumentParser(description='生成 Bad Apple 格式重叠版 BAS 弹幕')
    ap.add_argument('--svg-dir', default=DEFAULT_SVG)
    ap.add_argument('--out-dir', default=DEFAULT_OUT)
    ap.add_argument('--max-kb', type=int, default=500,
                    help='单条弹幕大小上限 KB(实测 512KB 内安全, 超过会被 B 站拒绝)')
    ap.add_argument('--potrace', default=DEFAULT_POTRACE)
    args = ap.parse_args()

    if not os.path.isdir(args.svg_dir):
        print('找不到 SVG 目录: %s\n请先用 video_to_bas.py 完成 提取帧+potrace 两步。' % args.svg_dir)
        sys.exit(1)
    a0_dir = ensure_a0_svg(args.svg_dir, args.potrace)
    os.makedirs(args.out_dir, exist_ok=True)
    max_bytes = args.max_kb * 1024

    report = []
    for i in range(N_TOTAL):
        frames = collect_frames(args.svg_dir, a0_dir, i)
        while True:                              # 超限则丢末帧(保留实帧>=5)
            text = render(frames)
            real = sum(1 for _, d in frames if d)
            if len(text) <= max_bytes or real <= 5:
                break
            frames = frames[:-1]
        out = os.path.join(args.out_dir, 'ikun_v2_%03d.bas' % i)
        with open(out, 'w', encoding='utf-8', newline='') as f:
            f.write(text)
        report.append((i, len(text), real))

    over = [r for r in report if r[1] > max_bytes]
    print('生成完成: %d 条 -> %s, 超限 %d 条' % (len(report), args.out_dir, len(over)))
    for i, size, real in report:
        print('  %03d progress=%dms 大小=%dKB 实帧=%d %s' % (
            i, i * 500, size // 1024, real, 'OK' if size <= max_bytes else 'OVER!'))


if __name__ == '__main__':
    main()
