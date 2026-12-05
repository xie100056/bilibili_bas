#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
video_to_bas_gui.py
视频 -> BMP -> potrace SVG -> BAS 弹幕代码（let path + 时间线动画 + 分段切割）
符合 B 站官方 BAS 弹幕格式(与 Bad Apple!! 全站 BAS 弹幕同款写法: viewBox + width = 100%)

输出示例(每条路径一个块):
    // 00:00.000~00:00.083
    let p0 = path {
        d = "M0 1800 l0 -1800 ..."
        viewBox = "0 0 640 360"
        width = 100%
        fillColor = 0xFFFFFF
        fillAlpha = 1.0
        borderWidth = 0
        borderColor = 0x000000
        borderAlpha = 0.0
        alpha = 0
    }
    set p0 {} 0ms
    then set p0 {alpha = 0.95} 0ms
    then set p0 {} 40ms
    then set p0 {alpha = 0} 26ms

- width = 100% 让画面自动铺满播放器(任意分辨率), 不再使用固定像素宽 + x/y 定位
- 空白帧(整帧纯白/纯黑)自动跳过, 不再中断转换
- 生成后可用官方 BAS 引擎(node + bas_engine/bas.js)自动验证语法

依赖:
    pip install opencv-python
    需要 potrace 在 PATH 中或与脚本同目录(默认检测 potrace.exe)

运行(GUI):
    python video_to_bas.py

运行(命令行):
    python video_to_bas.py --cli input.mp4 -o output.bas --fps 12 --max-frames 200
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import threading
import queue
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext
from pathlib import Path
import xml.etree.ElementTree as ET

try:
    import cv2
except ImportError:
    root = tk.Tk()
    root.withdraw()
    messagebox.showerror("错误", "需要 opencv-python，请先安装：pip install opencv-python")
    sys.exit(1)

SCRIPT_DIR = Path(__file__).parent


# ---------- 工具函数 ----------

def natural_key(s):
    s = str(s)
    return [int(t) if t.isdigit() else t for t in re.split(r'(\d+)', s)]


def format_timestamp(seconds):
    """将秒数转换为 MM:SS.mmm 格式"""
    total_ms = int(round(seconds * 1000))
    ms = total_ms % 1000
    total_sec = total_ms // 1000
    sec = total_sec % 60
    minute = total_sec // 60
    return f"{minute:02d}:{sec:02d}.{ms:03d}"


def _apply_svg_transform(d, transform):
    """
    把 potrace SVG 的 <g transform="translate(tx,ty) scale(sx,sy)"> 烘焙进 path 坐标:
    potrace 输出路径坐标在"y 向上 + 1/unit 缩放"的空间里, 直接拿 d 会画到 viewBox 外。
    绝对命令(M/L/C)应用 translate+scale, 相对命令(m/l/c)只应用 scale。
    支持 SVG 紧凑语法(l/c 后隐式重复的坐标对)。
    """
    if not transform:
        return d
    m = re.search(
        r'translate\(\s*([-\d.eE]+)\s*,\s*([-\d.eE]+)\s*\)\s*'
        r'scale\(\s*([-\d.eE]+)\s*,\s*([-\d.eE]+)\s*\)', transform)
    if not m:
        return d
    tx, ty, sx, sy = (float(m.group(k)) for k in range(1, 5))
    parts = re.findall(r'[MmLlCcZz]|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?', d)
    out = []
    i, n = 0, len(parts)

    def fmt(v):
        r = round(v, 4)
        return str(int(r)) if abs(r - round(r)) < 1e-6 else ('%g' % r)

    cmd = None
    cnt = 0
    while i < n:
        tok = parts[i]
        if tok in 'MmLlCcZz':
            cmd = tok
            i += 1
            out.append(cmd)
            if cmd in 'Zz':
                cmd = None
                continue
            cnt = {'M': 2, 'L': 2, 'C': 6, 'm': 2, 'l': 2, 'c': 6}[cmd]
        elif cmd is None:
            break
        # 收集当前命令的坐标(含隐式重复)
        vals = []
        while i < n and len(vals) < cnt and re.match(r'^-?\d', parts[i]):
            vals.append(float(parts[i]))
            i += 1
        if len(vals) < cnt:
            break
        if cmd in ('M', 'L', 'C'):
            for k in range(0, cnt, 2):
                out.append(fmt(tx + vals[k] * sx))
                out.append(fmt(ty + vals[k + 1] * sy))
        else:
            for k in range(0, cnt, 2):
                out.append(fmt(vals[k] * sx))
                out.append(fmt(vals[k + 1] * sy))
        if cmd == 'M':
            cmd = 'L'   # M 之后隐式坐标对按绝对 L 处理
        elif cmd == 'm':
            cmd = 'l'   # m 之后隐式坐标对按相对 l 处理
    return ' '.join(out)


def get_svg_info(svg_file):
    """
    提取 SVG 中所有 path 的 d 属性合并, 返回 viewBox 宽高。
    自动烘焙 <g transform> (potrace 的 y 翻转 + 缩放)。
    没有 path 元素时返回 (None, None, None)。
    """
    tree = ET.parse(str(svg_file))
    root = tree.getroot()

    viewbox = root.get('viewBox')
    vb_w, vb_h = None, None
    if viewbox:
        parts = viewbox.split()
        if len(parts) == 4:
            vb_w = float(parts[2])
            vb_h = float(parts[3])

    if vb_w is None or vb_h is None:
        width = root.get('width')
        height = root.get('height')
        if width and height:
            def strip_unit(s):
                return float(re.sub(r'[a-zA-Z%]', '', s) or 0)
            vb_w = strip_unit(width)
            vb_h = strip_unit(height)

    # potrace 的 <g transform="translate(0,H) scale(1/unit,-1/unit)">
    transform = None
    for elem in root.iter():
        t = elem.get('transform')
        if t:
            transform = t
            break

    path_d_list = []
    for elem in root.iter():
        tag = elem.tag.split('}')[-1]
        if tag == 'path':
            d = elem.get('d')
            if d:
                path_d_list.append(_apply_svg_transform(d, transform))

    if not path_d_list:
        return None, None, None   # 空 SVG(整帧无内容)

    combined_d = " ".join(path_d_list)
    return combined_d, vb_w, vb_h


def generate_bas_animation_block(frame_index, path_data, vb_w, vb_h,
                                 start_time_ms, end_time_ms,
                                 width_percent=100,
                                 fill_color='0xFFFFFF', fill_alpha=1.0,
                                 border_color='0x000000', border_alpha=0.0, border_width=0,
                                 hold_ms=66, fade_ms=33, show_alpha=0.95,
                                 playground_compat=False):
    """
    生成符合 B 站官方 BAS 弹幕格式的单一帧代码块:
        - let p{index} = path { ... } 定义路径, 初始 alpha=0
        - set / then set 控制透明度动画
        - width = 100% 铺满播放器(参考 Bad Apple!! 全站 BAS 弹幕)
    playground_compat=True 时额外输出 "duration = 0",
    可绕过 bilibili.github.io/bas 官方 Playground(2020版引擎)的
    "duration: undefined 崩溃" bug, 让代码能在官方 Playground 里播放。
    时间偏移单位为毫秒, 相对于整个弹幕起始点（视频 0 时刻）。
    """
    vb_w_int = int(round(vb_w))
    vb_h_int = int(round(vb_h))
    path_data_escaped = path_data.replace('"', '\\"').replace('\n', ' ').replace('\r', ' ')

    # 时间码注释(便于阅读)
    time_comment = f"// {format_timestamp(start_time_ms/1000)}~{format_timestamp(end_time_ms/1000)}"

    lines = [
        time_comment,
        f"let p{frame_index} = path {{",
        f'    d = "{path_data_escaped}"',
        f'    viewBox = "0 0 {vb_w_int} {vb_h_int}"',
        f"    width = {width_percent}%",
    ]
    if playground_compat:
        lines.append("    duration = 0")
    lines.append(f"    borderWidth = {border_width}")
    lines.append(f"    borderColor = {border_color}")
    lines.append(f"    borderAlpha = {border_alpha}")
    lines.append(f"    fillColor = {fill_color}")
    lines.append(f"    fillAlpha = {fill_alpha}")
    lines.append("    alpha = 0")
    lines.append("}")

    # 动画命令: 显示 -> 保持 -> 淡出 (与 Bad Apple 同款时间线)
    lines.append(f"set p{frame_index} {{}} {start_time_ms}ms")
    lines.append(f"then set p{frame_index} {{alpha = {show_alpha}}} 0ms")
    lines.append(f"then set p{frame_index} {{}} {hold_ms}ms")
    lines.append(f"then set p{frame_index} {{alpha = 0}} {fade_ms}ms")

    return "\n".join(lines)


def detect_invert(video_path, threshold=128, samples=8):
    """
    自动判断反色方向(采样视频帧统计):
    暗部(会被 potrace 追踪)占比 <50% -> 不反色, 追踪暗部主体(亮背景视频, 如 ikun.mp4)
    暗部占比 >=50% -> 反色, 追踪亮部主体(暗背景视频, 如 Bad Apple 原片)
    返回 True=需要反色 False=不需要
    """
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return True
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    ratios = []
    if n > 0:
        for i in range(samples):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(n * (i + 0.5) / samples))
            ok, frame = cap.read()
            if not ok:
                continue
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            _, b = cv2.threshold(gray, threshold, 255, cv2.THRESH_BINARY)
            ratios.append(float((b < threshold).mean()))
    cap.release()
    if not ratios:
        return True
    ratios.sort()
    median = ratios[len(ratios) // 2]
    return median >= 0.5


# ---------- 转换核心函数 ----------

def extract_frames(video_path, output_dir, fps=None, step=None,
                   max_width=1280, max_height=720, threshold=128,
                   invert=True, max_frames=None, progress_cb=None,
                   timestamp_file=None):
    """提取视频帧并保存为反色二值 BMP，同时记录时间戳（秒）"""
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise RuntimeError(f"无法打开视频: {video_path}，请检查路径、格式或安装 FFmpeg")

    video_fps = cap.get(cv2.CAP_PROP_FPS)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if step is None:
        step = max(1, int(round(video_fps / fps))) if fps else 1

    if progress_cb:
        progress_cb(0, f"视频 FPS: {video_fps:.2f}，总帧数: {total_frames}，抽取间隔: {step}")

    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    timestamps = []  # 每个保存帧的时间（秒）

    idx = 0
    saved = 0
    expected_total = min(total_frames // step, max_frames) if max_frames else (total_frames // step + 1)
    if expected_total == 0:
        expected_total = 1

    while True:
        ret, frame = cap.read()
        if not ret:
            break
        if idx % step == 0:
            if max_frames is not None and saved >= max_frames:
                break

            timestamp = idx / video_fps
            timestamps.append(timestamp)

            h, w = frame.shape[:2]
            scale = 1.0
            if max_width and max_height:
                scale = min(max_width / w, max_height / h, 1.0)
            elif max_width:
                scale = min(max_width / w, 1.0)
            elif max_height:
                scale = min(max_height / h, 1.0)
            if scale < 1.0:
                frame = cv2.resize(frame, (max(1, int(w*scale)), max(1, int(h*scale))),
                                   interpolation=cv2.INTER_AREA)
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            _, binary = cv2.threshold(gray, threshold, 255, cv2.THRESH_BINARY)
            if invert:
                binary = cv2.bitwise_not(binary)
            out_file = output_path / f"{saved:06d}.bmp"
            success = cv2.imwrite(str(out_file), binary)
            if not success:
                cap.release()
                raise RuntimeError(f"保存 BMP 失败: {out_file}，请检查磁盘空间和权限")
            saved += 1
            if progress_cb and saved % 10 == 0:
                pct = min(100, int(saved / expected_total * 100))
                progress_cb(pct, f"已提取 {saved} 帧")
        idx += 1

    cap.release()
    if saved == 0:
        raise RuntimeError("未能从视频中提取任何帧，请检查视频是否有效或 step 设置")

    if timestamp_file:
        with open(timestamp_file, 'w', encoding='utf-8') as f:
            for t in timestamps:
                f.write(f"{t:.6f}\n")

    if progress_cb:
        progress_cb(100, f"提取完成，共 {saved} 帧")
    return saved


def run_potrace(bmp_dir, svg_dir, potrace_bin='potrace', optimize=False, progress_cb=None):
    """调用 potrace 批量生成 SVG; optimize=True 时加 -O 1 优化曲线(减小体积)"""
    if shutil.which(potrace_bin) is None and not os.path.exists(potrace_bin):
        raise RuntimeError(f"找不到 potrace，请安装并确保在 PATH 中，或手动指定路径。尝试命令: {potrace_bin}")

    bmp_files = sorted(Path(bmp_dir).glob('*.bmp'), key=natural_key)
    if not bmp_files:
        raise RuntimeError(f"未找到 BMP 文件在目录: {bmp_dir}，请检查上一步是否成功提取帧")

    Path(svg_dir).mkdir(parents=True, exist_ok=True)
    total = len(bmp_files)
    extra = ['-O', '1'] if optimize else []
    for i, bmp in enumerate(bmp_files):
        svg_path = Path(svg_dir) / (bmp.stem + '.svg')
        # -u 1: 坐标按 1 像素量化, 配合 get_svg_info 的 transform 烘焙得到 1:1 坐标
        cmd = [potrace_bin, '-s', '-u', '1'] + extra + [str(bmp), '-o', str(svg_path)]
        subprocess.run(cmd, check=True, capture_output=True)
        if progress_cb and (i+1) % 10 == 0:
            pct = int((i+1) / total * 100)
            progress_cb(pct, f"potrace 转换 {i+1}/{total}")
    if progress_cb:
        progress_cb(100, f"potrace 转换完成，共 {total} 个 SVG")


def svg_to_bas(svg_dir, output_path, width_percent=100,
               fill_color='0xFFFFFF', fill_alpha=1.0,
               border_color='0x000000', border_alpha=0.0, border_width=0,
               timestamp_file=None, segment_duration=1.0,
               playground_compat=False, complete=False,
               progress_cb=None):
    """
    解析 SVG 序列，生成 B 站官方 BAS 弹幕格式的代码（let path + set/then set 时间线）。
    空白 SVG(整帧无内容)自动跳过。
    按 segment_duration 秒分割输出多个文件;
    complete=True 时不分割, 全部帧合成一条完整 BAS(时间线用绝对时间)。
    注意：分段模式下，所有 set 命令的时间偏移均使用视频全局绝对时间戳（从 0 开始），
          以保证各段时间线连续。
    """
    svg_files = sorted(Path(svg_dir).glob('*.svg'), key=natural_key)
    if not svg_files:
        raise RuntimeError(f"未找到 SVG 文件在目录: {svg_dir}")

    # 读取时间戳
    timestamps = []
    if timestamp_file and os.path.exists(timestamp_file):
        with open(timestamp_file, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if line:
                    timestamps.append(float(line))

    if len(timestamps) != len(svg_files):
        # 若时间戳数量不匹配，按帧索引估算（假设 24fps）
        print("警告：时间戳数量与 SVG 数量不一致，将按帧索引估算时间。")
        timestamps = [i / 24.0 for i in range(len(svg_files))]

    # 计算平均帧间隔
    if len(timestamps) >= 2:
        avg_interval = (timestamps[-1] - timestamps[0]) / (len(timestamps) - 1)
    else:
        avg_interval = 1.0 / 24.0

    # 按段分组
    if complete:
        # 完整版: 全部帧合成一条, 时间线用绝对时间(起始=0)
        groups = {0: [(i, timestamps[i], svg_file) for i, svg_file in enumerate(svg_files)]}
    else:
        groups = {}
        for i, svg_file in enumerate(svg_files):
            start = timestamps[i]
            segment_index = int(start // segment_duration) if segment_duration > 0 else 0
            groups.setdefault(segment_index, []).append((i, start, svg_file))

    output_path = Path(output_path)
    base_name = output_path.stem
    output_dir = output_path.parent
    output_dir.mkdir(parents=True, exist_ok=True)

    total_segments = len(groups)
    segment_count = 0
    skipped_empty = 0

    for segment_index in sorted(groups.keys()):
        frames = groups[segment_index]

        blocks = []
        for i, start, svg_file in frames:
            # 计算结束时间（下一帧或当前帧+平均间隔）
            end = timestamps[i+1] if i+1 < len(timestamps) else start + avg_interval
            duration = end - start
            hold_ms = int(duration * 1000 * 0.6)   # 保持显示 60% 时间
            fade_ms = int(duration * 1000 * 0.4)   # 淡出 40% 时间

            # ---------- 关键修改：使用视频绝对时间戳（单位毫秒） ----------
            rel_start_ms = int(start * 1000)      # 视频全局时间
            rel_end_ms = int(end * 1000)

            # 解析 SVG; 空白帧跳过(不占时间线)
            try:
                path_data, vb_w, vb_h = get_svg_info(svg_file)
            except Exception:
                path_data, vb_w, vb_h = None, None, None
            if path_data is None or vb_w is None or vb_h is None:
                skipped_empty += 1
                continue

            block = generate_bas_animation_block(
                frame_index=i,
                path_data=path_data,
                vb_w=vb_w,
                vb_h=vb_h,
                start_time_ms=rel_start_ms,
                end_time_ms=rel_end_ms,
                width_percent=width_percent,
                fill_color=fill_color,
                fill_alpha=fill_alpha,
                border_color=border_color,
                border_alpha=border_alpha,
                border_width=border_width,
                hold_ms=hold_ms,
                fade_ms=fade_ms,
                playground_compat=playground_compat
            )
            blocks.append(block)

        # 生成输出文件
        if total_segments == 1:
            seg_file_path = output_path
        else:
            seg_file_path = output_dir / f"{base_name}_seg{segment_index+1:03d}.bas"

        bas_code = "\n\n".join(blocks)
        with open(seg_file_path, 'w', encoding='utf-8') as f:
            f.write(bas_code)

        segment_count += 1
        if progress_cb:
            pct = int(segment_count / total_segments * 100)
            progress_cb(pct, f"生成段 {segment_count}/{total_segments}")

    if progress_cb:
        progress_cb(100, f"共生成 {total_segments} 个 BAS 文件(跳过空白帧 {skipped_empty} 个)")
    return skipped_empty


# ---------- 官方引擎验证 ----------

def validate_bas_files(bas_files, node_bin='node'):
    """
    用官方 BAS 引擎(bas_engine/bas.js)验证生成的 BAS 代码语法。
    需要 node; 不可用时返回 None。
    返回 (通过数, 失败数, 输出文本)
    """
    engine_dir = SCRIPT_DIR / 'bas_engine'
    if not (engine_dir / 'bas.js').exists() or shutil.which(node_bin) is None:
        return None
    runner = engine_dir / 'validate_bas.js'
    cmd = [node_bin, str(runner), str(engine_dir / 'bas.js')] + [str(p) for p in bas_files]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except Exception as e:
        return None
    out = (proc.stdout or '') + (proc.stderr or '')
    passed = out.count('PASS ')
    failed = out.count('FAIL ')
    return passed, failed, out


# ---------- CLI 模式 ----------

def cli_main(argv=None):
    ap = argparse.ArgumentParser(description='视频转 BAS 弹幕(命令行模式)')
    ap.add_argument('input', help='输入视频文件')
    ap.add_argument('-o', '--output', default='output.bas', help='输出 BAS 文件(默认 output.bas)')
    ap.add_argument('--fps', type=float, default=24.0, help='提取帧率(默认24)')
    ap.add_argument('--step', type=int, default=0, help='抽取步长(0=按fps算)')
    ap.add_argument('--max-width', type=int, default=1280, help='最大宽度(默认1280)')
    ap.add_argument('--max-height', type=int, default=720, help='最大高度(默认720)')
    ap.add_argument('--threshold', type=int, default=128, help='二值化阈值(默认128)')
    ap.add_argument('--invert-mode', choices=['auto', 'yes', 'no'], default='auto',
                    help='反色方向: auto=自动判断(推荐, 默认), yes=强制反色, no=不反色')
    ap.add_argument('--no-invert', action='store_true', help='(等价 --invert-mode no) 不反色')
    ap.add_argument('--simplify', action='store_true', help='potrace 优化曲线(-O 1), 减小体积')
    ap.add_argument('--max-frames', type=int, default=0, help='最多帧数(0=不限)')
    ap.add_argument('--width-percent', type=float, default=100, help='BAS 宽度百分比(默认100)')
    ap.add_argument('--segment-duration', type=float, default=1.0,
                    help='分段秒数(默认1)')
    ap.add_argument('--complete', action='store_true',
                    help='另外生成完整版(整段视频一条 BAS, 绝对时间线, 输出 *_full.bas)')
    ap.add_argument('--playground-compat', action='store_true',
                    help='兼容官方Playground(bilibili.github.io/bas): 每个path加 duration=0')
    ap.add_argument('--potrace', default=None, help='potrace 路径')
    ap.add_argument('--workdir', default=None, help='中间文件目录(默认 video_bas_work)')
    ap.add_argument('--validate', action='store_true', help='生成后用官方 BAS 引擎验证(node)')
    args = ap.parse_args(argv)

    workdir = Path(args.workdir) if args.workdir else (SCRIPT_DIR / 'video_bas_work')
    if workdir.exists():
        shutil.rmtree(workdir, ignore_errors=True)
    workdir.mkdir(parents=True, exist_ok=True)
    bmp_dir = workdir / 'bmp'
    svg_dir = workdir / 'svg'
    timestamp_file = workdir / 'timestamps.txt'

    potrace_bin = args.potrace or str(SCRIPT_DIR / 'potrace.exe')

    def cb(pct, msg):
        print(f'  [{pct:3d}%] {msg}')

    # 反色方向: 自动判断
    invert_mode = args.invert_mode
    if args.no_invert:
        invert_mode = 'no'
    if invert_mode == 'auto':
        invert = detect_invert(args.input, threshold=args.threshold)
        print(f'自动判断反色: {"反色(暗背景, 追踪亮部)" if invert else "不反色(亮背景, 追踪暗部)"}')
    else:
        invert = (invert_mode == 'yes')
        print(f'反色: {"是" if invert else "否"}')

    print('[1/3] 提取视频帧...')
    extract_frames(
        args.input, str(bmp_dir),
        fps=args.fps if args.fps > 0 else None,
        step=args.step if args.step > 0 else None,
        max_width=args.max_width, max_height=args.max_height,
        threshold=args.threshold, invert=invert,
        max_frames=args.max_frames if args.max_frames > 0 else None,
        progress_cb=cb, timestamp_file=str(timestamp_file))

    print('[2/3] potrace 批量生成 SVG...')
    run_potrace(str(bmp_dir), str(svg_dir), potrace_bin=potrace_bin,
                optimize=args.simplify, progress_cb=cb)

    print('[3/3] 生成 BAS 代码(分段 %gs)...' % args.segment_duration)
    skipped = svg_to_bas(
        str(svg_dir), args.output,
        width_percent=args.width_percent,
        timestamp_file=str(timestamp_file),
        segment_duration=args.segment_duration,
        playground_compat=args.playground_compat,
        progress_cb=cb)
    print(f'输出: {args.output} (跳过空白帧 {skipped})')

    if args.complete:
        full_path = Path(args.output).parent / (Path(args.output).stem + '_full.bas')
        print(f'生成完整版: {full_path}')
        svg_to_bas(
            str(svg_dir), str(full_path),
            width_percent=args.width_percent,
            timestamp_file=str(timestamp_file),
            segment_duration=args.segment_duration,
            playground_compat=args.playground_compat,
            complete=True,
            progress_cb=cb)

    if args.validate:
        files = sorted(Path(args.output).parent.glob(Path(args.output).stem + '*'),
                       key=natural_key)
        files = [f for f in files if f.suffix == '.bas']
        print('验证 BAS 语法(官方引擎)...')
        result = validate_bas_files(files)
        if result is None:
            print('跳过验证: 需要 node 或 bas_engine/bas.js')
        else:
            passed, failed, out = result
            for line in out.splitlines():
                if line.startswith('PASS') or line.startswith('FAIL'):
                    print('  ' + line)
            print(f'验证结果: 通过 {passed} 失败 {failed}')
    return 0


# ---------- GUI 类 ----------

class VideoToBasGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("视频转 BAS 弹幕工具 (B站官方格式, width=100%)")
        self.root.geometry("760x720")
        self.root.resizable(True, True)

        self.msg_queue = queue.Queue()
        self.running = False

        self.create_widgets()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after_id = None

    def create_widgets(self):
        # 文件设置
        file_frame = ttk.LabelFrame(self.root, text="文件设置")
        file_frame.pack(fill=tk.X, padx=10, pady=5)

        ttk.Label(file_frame, text="输入视频:").grid(row=0, column=0, sticky=tk.W, padx=5, pady=2)
        self.video_var = tk.StringVar()
        ttk.Entry(file_frame, textvariable=self.video_var, width=50).grid(row=0, column=1, padx=5, pady=2)
        ttk.Button(file_frame, text="浏览...", command=self.browse_video).grid(row=0, column=2, padx=5)

        ttk.Label(file_frame, text="输出 BAS:").grid(row=1, column=0, sticky=tk.W, padx=5, pady=2)
        self.output_var = tk.StringVar(value="output.bas")
        ttk.Entry(file_frame, textvariable=self.output_var, width=50).grid(row=1, column=1, padx=5, pady=2)
        ttk.Button(file_frame, text="浏览...", command=self.browse_output).grid(row=1, column=2, padx=5)

        # 提取参数
        extract_frame = ttk.LabelFrame(self.root, text="提取参数")
        extract_frame.pack(fill=tk.X, padx=10, pady=5)

        ttk.Label(extract_frame, text="提取 FPS:").grid(row=0, column=0, sticky=tk.W, padx=5, pady=2)
        self.fps_var = tk.DoubleVar(value=24.0)
        ttk.Spinbox(extract_frame, from_=1, to=120, textvariable=self.fps_var, width=8).grid(row=0, column=1, padx=5)

        ttk.Label(extract_frame, text="步长(0=用FPS):").grid(row=0, column=2, sticky=tk.W, padx=5, pady=2)
        self.step_var = tk.IntVar(value=0)
        ttk.Spinbox(extract_frame, from_=0, to=1000, textvariable=self.step_var, width=8).grid(row=0, column=3, padx=5)

        ttk.Label(extract_frame, text="最大宽度:").grid(row=1, column=0, sticky=tk.W, padx=5, pady=2)
        self.max_width_var = tk.IntVar(value=1280)
        ttk.Entry(extract_frame, textvariable=self.max_width_var, width=8).grid(row=1, column=1, padx=5)

        ttk.Label(extract_frame, text="最大高度:").grid(row=1, column=2, sticky=tk.W, padx=5, pady=2)
        self.max_height_var = tk.IntVar(value=720)
        ttk.Entry(extract_frame, textvariable=self.max_height_var, width=8).grid(row=1, column=3, padx=5)

        ttk.Label(extract_frame, text="二值化阈值:").grid(row=2, column=0, sticky=tk.W, padx=5, pady=2)
        self.threshold_var = tk.IntVar(value=128)
        ttk.Entry(extract_frame, textvariable=self.threshold_var, width=8).grid(row=2, column=1, padx=5)

        ttk.Label(extract_frame, text="最大帧数(0=不限):").grid(row=2, column=2, sticky=tk.W, padx=5, pady=2)
        self.max_frames_var = tk.IntVar(value=0)
        ttk.Entry(extract_frame, textvariable=self.max_frames_var, width=8).grid(row=2, column=3, padx=5)

        self.invert_var = tk.StringVar(value='auto')
        ttk.Label(extract_frame, text="反色方向:").grid(row=3, column=0, sticky=tk.W, padx=5, pady=2)
        ttk.Radiobutton(extract_frame, text="自动(推荐)", variable=self.invert_var, value='auto').grid(row=3, column=1, sticky=tk.W, padx=2)
        ttk.Radiobutton(extract_frame, text="反色", variable=self.invert_var, value='yes').grid(row=3, column=2, sticky=tk.W, padx=2)
        ttk.Radiobutton(extract_frame, text="不反色", variable=self.invert_var, value='no').grid(row=3, column=3, sticky=tk.W, padx=2)

        # 样式参数
        style_frame = ttk.LabelFrame(self.root, text="弹幕样式参数")
        style_frame.pack(fill=tk.X, padx=10, pady=5)

        ttk.Label(style_frame, text="宽度(%):").grid(row=0, column=0, sticky=tk.W, padx=5, pady=2)
        self.width_var = tk.StringVar(value="100")
        ttk.Entry(style_frame, textvariable=self.width_var, width=8).grid(row=0, column=1, padx=5)
        ttk.Label(style_frame, text="(100=铺满播放器, 推荐)").grid(row=0, column=2, sticky=tk.W, padx=5, pady=2)

        ttk.Label(style_frame, text="填充颜色:").grid(row=1, column=0, sticky=tk.W, padx=5, pady=2)
        self.fill_color_var = tk.StringVar(value="0xFFFFFF")
        ttk.Entry(style_frame, textvariable=self.fill_color_var, width=8).grid(row=1, column=1, padx=5)

        ttk.Label(style_frame, text="填充透明度:").grid(row=1, column=2, sticky=tk.W, padx=5, pady=2)
        self.fill_alpha_var = tk.DoubleVar(value=1.0)
        ttk.Entry(style_frame, textvariable=self.fill_alpha_var, width=8).grid(row=1, column=3, padx=5)

        ttk.Label(style_frame, text="边框颜色:").grid(row=2, column=0, sticky=tk.W, padx=5, pady=2)
        self.border_color_var = tk.StringVar(value="0x000000")
        ttk.Entry(style_frame, textvariable=self.border_color_var, width=8).grid(row=2, column=1, padx=5)

        ttk.Label(style_frame, text="边框宽度:").grid(row=2, column=2, sticky=tk.W, padx=5, pady=2)
        self.border_width_var = tk.IntVar(value=0)
        ttk.Entry(style_frame, textvariable=self.border_width_var, width=8).grid(row=2, column=3, padx=5)

        ttk.Label(style_frame, text="边框透明度:").grid(row=3, column=0, sticky=tk.W, padx=5, pady=2)
        self.border_alpha_var = tk.DoubleVar(value=0.0)
        ttk.Entry(style_frame, textvariable=self.border_alpha_var, width=8).grid(row=3, column=1, padx=5)

        # 分段参数
        segment_frame = ttk.LabelFrame(self.root, text="分段参数")
        segment_frame.pack(fill=tk.X, padx=10, pady=5)

        ttk.Label(segment_frame, text="每段时长(秒):").grid(row=0, column=0, sticky=tk.W, padx=5, pady=2)
        self.segment_duration_var = tk.DoubleVar(value=1.0)
        ttk.Entry(segment_frame, textvariable=self.segment_duration_var, width=8).grid(row=0, column=1, padx=5)

        ttk.Label(segment_frame, text="potrace 路径:").grid(row=1, column=0, sticky=tk.W, padx=5, pady=2)
        local_potrace = SCRIPT_DIR / "potrace.exe"
        default_potrace = str(local_potrace) if local_potrace.exists() else "potrace"
        self.potrace_var = tk.StringVar(value=default_potrace)
        ttk.Entry(segment_frame, textvariable=self.potrace_var, width=40).grid(row=1, column=1, columnspan=3, padx=5, sticky=tk.W)

        self.validate_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(segment_frame, text="生成后用官方 BAS 引擎验证(node)",
                        variable=self.validate_var).grid(row=2, column=0, columnspan=3, sticky=tk.W, padx=5, pady=2)

        self.playground_compat_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(segment_frame, text="兼容官方Playground(加 duration=0)",
                        variable=self.playground_compat_var).grid(row=3, column=0, columnspan=3, sticky=tk.W, padx=5, pady=2)

        self.simplify_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(segment_frame, text="potrace 优化曲线(-O 1, 减小体积)",
                        variable=self.simplify_var).grid(row=4, column=0, columnspan=3, sticky=tk.W, padx=5, pady=2)

        self.complete_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(segment_frame, text="同时生成完整版(整段一条 BAS)",
                        variable=self.complete_var).grid(row=5, column=0, columnspan=3, sticky=tk.W, padx=5, pady=2)

        # 进度
        progress_frame = ttk.LabelFrame(self.root, text="进度")
        progress_frame.pack(fill=tk.X, padx=10, pady=5)

        self.stage_label = ttk.Label(progress_frame, text="就绪")
        self.stage_label.pack(anchor=tk.W, padx=5, pady=2)

        self.progress_bar = ttk.Progressbar(progress_frame, mode='determinate', maximum=100)
        self.progress_bar.pack(fill=tk.X, padx=5, pady=5)

        # 日志
        log_frame = ttk.LabelFrame(self.root, text="日志")
        log_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)
        self.log_text = scrolledtext.ScrolledText(log_frame, height=10, state='disabled')
        self.log_text.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        # 按钮
        button_frame = ttk.Frame(self.root)
        button_frame.pack(fill=tk.X, padx=10, pady=10)
        self.start_button = ttk.Button(button_frame, text="开始转换", command=self.start_conversion)
        self.start_button.pack(side=tk.LEFT, padx=5)
        self.close_button = ttk.Button(button_frame, text="退出", command=self.on_close)
        self.close_button.pack(side=tk.RIGHT, padx=5)

    def browse_video(self):
        path = filedialog.askopenfilename(
            title="选择视频文件",
            filetypes=[("视频文件", "*.mp4 *.avi *.mov *.mkv *.flv"), ("所有文件", "*.*")]
        )
        if path:
            self.video_var.set(path)

    def browse_output(self):
        path = filedialog.asksaveasfilename(
            title="保存 BAS 文件",
            defaultextension=".bas",
            filetypes=[("BAS 文件", "*.bas"), ("所有文件", "*.*")]
        )
        if path:
            self.output_var.set(path)

    def log(self, message):
        self.log_text.config(state='normal')
        self.log_text.insert(tk.END, message + "\n")
        self.log_text.see(tk.END)
        self.log_text.config(state='disabled')

    def update_progress(self, pct, message):
        self.progress_bar['value'] = pct
        self.stage_label.config(text=f"{message} ({pct}%)")
        self.log(message)

    def process_queue(self):
        try:
            while True:
                msg_type, data = self.msg_queue.get_nowait()
                if msg_type == 'progress':
                    pct, message = data
                    self.update_progress(pct, message)
                elif msg_type == 'error':
                    error_msg = data
                    messagebox.showerror("错误", error_msg)
                    self.log(f"错误: {error_msg}")
                    self.running = False
                    self.start_button.config(state='normal')
                elif msg_type == 'done':
                    self.log("转换完成！")
                    messagebox.showinfo("完成", "BAS 文件生成成功！")
                    self.running = False
                    self.start_button.config(state='normal')
                elif msg_type == 'log':
                    self.log(data)
        except queue.Empty:
            pass
        if self.running:
            self.after_id = self.root.after(100, self.process_queue)

    def start_conversion(self):
        if self.running:
            return

        video_path = self.video_var.get().strip()
        if not video_path or not os.path.exists(video_path):
            messagebox.showerror("错误", "请选择有效的视频文件")
            return

        output_path = self.output_var.get().strip()
        if not output_path:
            messagebox.showerror("错误", "请指定输出 BAS 文件")
            return

        width_str = self.width_var.get().strip()
        try:
            width_percent = float(width_str) if width_str else 100.0
        except ValueError:
            messagebox.showerror("错误", "宽度必须是数字(百分比)")
            return

        segment_duration = self.segment_duration_var.get()
        if segment_duration <= 0:
            messagebox.showerror("错误", "每段时长必须大于 0")
            return

        params = {
            'fps': self.fps_var.get() if self.fps_var.get() > 0 else None,
            'step': self.step_var.get() if self.step_var.get() > 0 else None,
            'max_width': self.max_width_var.get(),
            'max_height': self.max_height_var.get(),
            'threshold': self.threshold_var.get(),
            'invert': self.invert_var.get(),
            'max_frames': self.max_frames_var.get() if self.max_frames_var.get() > 0 else None,
            'width_percent': width_percent,
            'fill_color': self.fill_color_var.get().strip(),
            'fill_alpha': self.fill_alpha_var.get(),
            'border_color': self.border_color_var.get().strip(),
            'border_alpha': self.border_alpha_var.get(),
            'border_width': self.border_width_var.get(),
            'potrace_bin': self.potrace_var.get().strip(),
            'segment_duration': segment_duration,
            'validate': self.validate_var.get(),
            'playground_compat': self.playground_compat_var.get(),
            'simplify': self.simplify_var.get() if hasattr(self, 'simplify_var') else False,
            'complete': self.complete_var.get() if hasattr(self, 'complete_var') else False,
        }

        self.running = True
        self.start_button.config(state='disabled')
        self.progress_bar['value'] = 0
        self.stage_label.config(text="准备中...")
        self.log_text.config(state='normal')
        self.log_text.delete('1.0', tk.END)
        self.log_text.config(state='disabled')

        self.worker = threading.Thread(target=self.conversion_worker,
                                       args=(video_path, output_path, params),
                                       daemon=True)
        self.worker.start()
        self.after_id = self.root.after(100, self.process_queue)

    def conversion_worker(self, video_path, output_path, params):
        work_dir = SCRIPT_DIR / "video_bas_work"

        if work_dir.exists():
            shutil.rmtree(work_dir, ignore_errors=True)
        work_dir.mkdir(parents=True, exist_ok=True)

        try:
            def cb(pct, msg):
                self.msg_queue.put(('progress', (pct, msg)))

            self.msg_queue.put(('log', f"工作目录: {work_dir}"))

            bmp_dir = work_dir / 'bmp'
            svg_dir = work_dir / 'svg'
            timestamp_file = work_dir / 'timestamps.txt'

            self.msg_queue.put(('log', "[步骤1] 提取视频帧..."))
            # 反色方向自动判断
            invert_mode = params['invert']
            if invert_mode == 'auto':
                invert = detect_invert(video_path, threshold=params['threshold'])
                self.msg_queue.put(('log',
                    '自动判断反色: %s' % ('反色(暗背景, 追踪亮部)' if invert else '不反色(亮背景, 追踪暗部)')))
            else:
                invert = (invert_mode == 'yes')
            extract_frames(
                video_path, str(bmp_dir),
                fps=params['fps'], step=params['step'],
                max_width=params['max_width'], max_height=params['max_height'],
                threshold=params['threshold'], invert=invert,
                max_frames=params['max_frames'],
                progress_cb=cb,
                timestamp_file=str(timestamp_file)
            )

            self.msg_queue.put(('log', "[步骤2] potrace 批量生成 SVG..."))
            run_potrace(str(bmp_dir), str(svg_dir),
                        potrace_bin=params['potrace_bin'],
                        optimize=params.get('simplify', False),
                        progress_cb=cb)

            self.msg_queue.put(('log', "[步骤3] 生成 B站官方格式 BAS 代码并分段..."))
            skipped = svg_to_bas(
                str(svg_dir), output_path,
                width_percent=params['width_percent'],
                fill_color=params['fill_color'], fill_alpha=params['fill_alpha'],
                border_color=params['border_color'], border_alpha=params['border_alpha'],
                border_width=params['border_width'],
                timestamp_file=str(timestamp_file),
                segment_duration=params['segment_duration'],
                playground_compat=params['playground_compat'],
                progress_cb=cb
            )
            if skipped:
                self.msg_queue.put(('log', f"跳过空白帧 {skipped} 个(整帧无内容)"))

            if params.get('complete'):
                full_path = Path(output_path).parent / (Path(output_path).stem + '_full.bas')
                self.msg_queue.put(('log', f"生成完整版: {full_path}"))
                svg_to_bas(
                    str(svg_dir), str(full_path),
                    width_percent=params['width_percent'],
                    fill_color=params['fill_color'], fill_alpha=params['fill_alpha'],
                    border_color=params['border_color'], border_alpha=params['border_alpha'],
                    border_width=params['border_width'],
                    timestamp_file=str(timestamp_file),
                    segment_duration=params['segment_duration'],
                    playground_compat=params['playground_compat'],
                    complete=True,
                    progress_cb=cb
                )

            if params['validate']:
                self.msg_queue.put(('log', "用官方 BAS 引擎验证语法..."))
                out_dir = Path(output_path).parent
                base = Path(output_path).stem
                files = sorted(out_dir.glob(base + '*.bas'), key=natural_key)
                result = validate_bas_files(files)
                if result is None:
                    self.msg_queue.put(('log', "跳过验证: 需要 node 或 bas_engine/bas.js"))
                else:
                    passed, failed, out = result
                    for line in out.splitlines():
                        if line.startswith('PASS') or line.startswith('FAIL'):
                            self.msg_queue.put(('log', '  ' + line))
                    self.msg_queue.put(('log', f"验证结果: 通过 {passed} 失败 {failed}"))

            self.msg_queue.put(('done', None))
        except Exception as e:
            self.msg_queue.put(('error', str(e)))
        finally:
            self.msg_queue.put(('log', f"中间文件已保留在 {work_dir}"))

    def on_close(self):
        if self.running:
            if not messagebox.askyesno("退出", "转换正在进行中，确定要退出吗？"):
                return
        if self.after_id:
            self.root.after_cancel(self.after_id)
        self.root.destroy()


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == '--cli':
        sys.exit(cli_main(sys.argv[2:]))
    root = tk.Tk()
    app = VideoToBasGUI(root)
    root.mainloop()