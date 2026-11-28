#!/usr/bin/env python3
"""build_pdf_print.py — 按《宗镜录》项目的打印方式打包《瑜伽师地论》打印版 PDF。

流程：output/ 下导读/原文/注释 → 合并（含注释双向链接）→ pandoc 生成独立 HTML
（嵌入 pdf-print.css 打印样式 + 整页封面）→ Chrome headless 打印 PDF → 植入章节书签。

用法：
    python3 build_pdf_print.py                       # 全书打印版 PDF
    python3 build_pdf_print.py 1 10                  # 只打 1-10 卷
    python3 build_pdf_print.py -o 瑜伽师地论.打印版.pdf
    python3 build_pdf_print.py -c cover.jpg          # 自定义封面（不存在则跳过）
"""

from __future__ import annotations
import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import unquote

from build_epub import build_combined_md, collect_files

PRINT_CSS = Path('pdf-print.css')
DEFAULT_OUT = '瑜伽师地论(3.0导读注释版)打印版.pdf'
CHROME_CANDIDATES = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
]


def find_chrome() -> str | None:
    for p in CHROME_CANDIDATES:
        if Path(p).exists():
            return p
    return shutil.which('google-chrome') or shutil.which('chrome') or shutil.which('chromium')


def build_html(combined: Path, html_path: Path, tmp_dir: Path, cover: Path | None) -> int:
    """pandoc → 独立 HTML（嵌入打印 CSS），并注入整页封面。"""
    cmd = ['pandoc', str(combined), '-o', str(html_path),
           '-s', '--toc', '--toc-depth=1',
           '-f', 'markdown', '-t', 'html5']
    if PRINT_CSS.exists():
        cmd.extend(['--css', str(PRINT_CSS.resolve()), '--embed-resources'])
    print('运行:', ' '.join(cmd))
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print('pandoc(html) 错误:', result.stderr[-2000:], file=sys.stderr)
        return 1
    if result.stderr:
        print('pandoc(html) 警告:', result.stderr[-800:], file=sys.stderr)
    if cover and cover.exists():
        html = html_path.read_text(encoding='utf-8')
        inject = f'<div class="cover-page"><img src="{cover.resolve().as_uri()}"></div>\n'
        html = re.sub(r'(<body[^>]*>)', r'\1\n' + inject, html, count=1)
        html_path.write_text(html, encoding='utf-8')
    return 0


def print_pdf(html_path: Path, out_pdf: Path) -> int:
    chrome = find_chrome()
    if not chrome:
        print('未找到 Chrome/Chromium，无法打印 PDF', file=sys.stderr)
        return 1
    cmd = [chrome, '--headless', '--disable-gpu', '--no-first-run',
           '--disable-extensions',
           f'--print-to-pdf={out_pdf}', '--no-pdf-header-footer',
           html_path.as_uri()]
    print('运行:', cmd[0], '(headless 打印)')
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
    if result.returncode != 0 or not out_pdf.exists():
        print('Chrome 打印错误:', (result.stderr or '')[-2000:], file=sys.stderr)
        return 1
    return 0


def add_pdf_outline(pdf_path: Path) -> int:
    """按命名目标（pandoc 章节标题锚点）给 PDF 添加书签大纲。"""
    from pypdf import PdfReader, PdfWriter
    reader = PdfReader(str(pdf_path))
    page_ids = {p.indirect_reference.idnum: i for i, p in enumerate(reader.pages)}
    entries = []
    for name, dest in reader.named_destinations.items():
        if name.startswith('/'):
            name = name[1:]
        title = unquote(name)
        if re.match(r'^v\d+[tn]\d+$', title):
            continue  # 注释锚点
        if not title:
            continue
        page = dest.page
        pid = getattr(page, 'indirect_reference', None)
        pid = pid.idnum if pid else getattr(page, 'idnum', None)
        pg = page_ids.get(pid)
        if pg is None:
            continue
        entries.append((pg, title))
    entries.sort()
    if not entries:
        return 0
    writer = PdfWriter(clone_from=str(pdf_path))
    added = set()
    for pg, title in entries:
        disp = title.replace('-', ' ')
        if disp in added:
            continue
        added.add(disp)
        writer.add_outline_item(disp, pg)
    tmp_out = pdf_path.with_suffix('.tmp.pdf')
    with tmp_out.open('wb') as f:
        writer.write(f)
    tmp_out.replace(pdf_path)
    print(f'✓ 已植入书签 {len(added)} 条')
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description='打包《瑜伽师地论》打印版 PDF')
    ap.add_argument('start', type=int, nargs='?', default=1, help='起始卷号（默认1）')
    ap.add_argument('end', type=int, nargs='?', default=100, help='结束卷号（默认100）')
    ap.add_argument('-o', '--output', default=DEFAULT_OUT)
    ap.add_argument('-c', '--cover', default='cover.jpg')
    args = ap.parse_args()

    if not shutil.which('pandoc'):
        print('错误：未找到 pandoc（macOS: brew install pandoc）', file=sys.stderr)
        return 1

    files = collect_files(args.start, args.end)
    if not files:
        print(f'错误：output/ 下未找到卷 {args.start}-{args.end} 的文件', file=sys.stderr)
        return 1

    cover = Path(args.cover)
    if not cover.exists():
        print(f'提示：封面 {cover} 不存在，不使用封面')
        cover = None
    else:
        print(f'使用封面: {cover}')

    print(f'收集到 {len(files)} 个文件（序 + 卷 {args.start}-{args.end}）')
    out_pdf = Path(args.output).resolve()
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        combined = build_combined_md(files, tmp_dir)
        print(f'合并文件: {combined.stat().st_size // 1024} KB')
        html_path = tmp_dir / 'combined_print.html'
        if build_html(combined, html_path, tmp_dir, cover) != 0:
            return 1
        if print_pdf(html_path, out_pdf) != 0:
            return 1
        try:
            add_pdf_outline(out_pdf)
        except Exception as e:
            print(f'书签植入失败（不影响 PDF 本体）: {e}', file=sys.stderr)
    print(f'✓ 已生成: {out_pdf} ({out_pdf.stat().st_size / 1048576:.1f} MB)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
