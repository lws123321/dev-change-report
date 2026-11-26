#!/usr/bin/env python3
"""Cross-platform OA report builder (Python 3.9+). Same input JSON as Windows entry."""
from __future__ import annotations

import argparse
import base64
import hashlib
import html
import io
import json
import os
import re
import shutil
import sys
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit

# Keep the installed skill and the business repository free of generated Python caches.
sys.dont_write_bytecode = True
from xls_template import FIELDS, write_xls

HERE = Path(__file__).resolve().parent


def require_text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{field} 需要非空文本')
    return value


def as_array(value, field, required=False):
    if not isinstance(value, list) or (required and not value):
        raise ValueError(f'{field} 需要{"非空" if required else ""}数组')
    return value


def as_object(value, field):
    if not isinstance(value, dict):
        raise ValueError(f'{field} 需要对象')
    return value


def optional_array(obj, field):
    return as_array(obj.get(field, []), field)


def confirm_rows(rows):
    as_array(rows, 'files')
    if len(rows) > 65534:
        raise ValueError('超过 XLS 行数上限，请分批')
    seen = set()
    for i, row in enumerate(rows, 1):
        as_object(row, f'files[{i}]')
        for field in ('category', 'path', 'subtype', 'remark'):
            require_text(row.get(field), field)
        for field in FIELDS:
            value = row.get(field)
            if value is None:
                row[field] = ''
                continue
            if (not isinstance(value, str) or len(value.encode('utf-16-le')) // 2 > 4000
                    or value.strip() != value or re.search(r'[\x00-\x1f]', value)):
                raise ValueError(f'明细字段 {field} 含非法值或超过便携版 4000 UTF-16 单元限制：第 {i} 条')
        if len(row['remark'].encode('utf-16-le')) // 2 > 40:
            raise ValueError(f'备注超过40字：{row["path"]}')
        path = row['path'].replace('\\', '/')
        if (path.startswith('/') or re.match(r'^[A-Za-z]:', path)
                or any(part in ('', '.', '..') for part in path.split('/'))):
            raise ValueError(f'需要规范的相对文件路径：{path}')
        row['path'] = path
        if path in seen:
            raise ValueError(f'文件路径重复：{path}')
        seen.add(path)
    return rows


def local_asset(name, root):
    name = require_text(name, 'file')
    win = PureWindowsPath(name)
    if Path(name).is_absolute() or win.drive or win.root:
        raise ValueError(f'需要相对路径：{name}')
    path = (root / name.replace('\\', '/')).resolve(strict=True)
    if path == root or root not in path.parents:
        raise ValueError(f'路径超出读取目录：{name}')
    if not path.is_file():
        raise ValueError(f'素材不是文件：{name}')
    return path


def pillow():
    try:
        from PIL import Image, ImageDraw, ImageFont
        return Image, ImageDraw, ImageFont
    except ImportError as exc:
        raise RuntimeError('缺少 Pillow。按 SKILL.md 的跨平台安装步骤，在专用虚拟环境安装 requirements.txt；不要临时生成替代脚本。') from exc


def font_path():
    override = os.environ.get('DCR_FONT')
    if override:
        p = Path(override).expanduser()
        if p.is_file(): return p
        raise ValueError(f'DCR_FONT 指定的字体不存在：{p}')
    candidates = [
        # macOS (Intel / Apple Silicon), including alternative font locations.
        '/System/Library/Fonts/PingFang.ttc',
        '/System/Library/Fonts/Supplemental/PingFang.ttc',
        '/System/Library/Fonts/Hiragino Sans GB.ttc',
        '/System/Library/Fonts/Supplemental/Hiragino Sans GB.ttc',
        '/System/Library/Fonts/Supplemental/Songti.ttc',
        '/System/Library/Fonts/Supplemental/STHeiti Medium.ttc',
        '/System/Library/Fonts/STHeiti Medium.ttc',
        '/Library/Fonts/Arial Unicode.ttf',
        '/System/Library/Fonts/Supplemental/Arial Unicode.ttf',
        # Linux / Windows portable fallback.
        '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
        '/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf',
        '/usr/share/fonts/truetype/wqy/wqy-microhei.ttc',
        str(Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts/msyh.ttc'),
        str(Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts/simsun.ttc'),
        str(Path.home() / 'Library/Fonts/NotoSansCJKsc-Regular.otf'),
        str(Path.home() / '.local/share/fonts/NotoSansCJKsc-Regular.otf'),
    ]
    for p in map(Path, candidates):
        if p.is_file(): return p
    raise RuntimeError('未找到可用中文字体。安装中文字体或设置 DCR_FONT 为支持中文的字体文件路径；不要生成乱码图片。')


def code_image(caption, lines):
    Image, ImageDraw, ImageFont = pillow()
    path = font_path()
    font = ImageFont.truetype(str(path), 18)
    heading = ImageFont.truetype(str(path), 18)
    width, pad, line_h = 1050, 16, 28
    def wrap(text, face):
        # Pixel-based wrapping handles CJK, indentation and long unbroken code.
        result = []
        for raw in text.expandtabs(4).split('\n'):
            if not raw:
                result.append(''); continue
            while raw:
                lo, hi = 1, len(raw)
                while lo < hi:
                    mid = (lo + hi + 1)//2
                    if face.getlength(raw[:mid]) <= width-2*pad: lo = mid
                    else: hi = mid-1
                result.append(raw[:lo]); raw = raw[lo:]
                if len(result)>420: raise ValueError('片段过长，请选择更短的核心片段后重试')
        return result
    captions = wrap(caption, heading)
    body = []
    for line in lines:
        body.extend(wrap(line, font))
        if len(body)>420: raise ValueError('片段过长，请选择更短的核心片段后重试')
    height = pad*2 + len(captions)*line_h + 14 + len(body)*line_h
    if height > 12000: raise ValueError('片段过长，请选择更短的核心片段后重试')
    image = Image.new('RGB', (width, height), '#f5f5f5')
    draw = ImageDraw.Draw(image)
    y = pad
    for line in captions:
        draw.text((pad,y),line,font=heading,fill='#344b50'); y+=line_h
    draw.line((pad,y+2,width-pad,y+2),fill='#d2dce1',width=1); y+=14
    for line in body:
        draw.text((pad,y),line,font=font,fill='#243541'); y+=line_h
    with io.BytesIO() as buffer:
        image.save(buffer,format='PNG'); return buffer.getvalue()


def esc(value):
    return html.escape('' if value is None else str(value), quote=True)


def data_uri(mime, data):
    return f'data:{mime};base64,' + base64.b64encode(data).decode('ascii')


def image_figure(caption, uri, width=900):
    return (f'<p style="margin:9px 0 4px;color:#456679;font-size:13px;"><strong>{esc(caption)}</strong></p>\n'
            f'<p style="margin:0 0 10px;"><img src="{esc(uri)}" alt="{esc(caption)}" width="{min(900,width)}" style="max-width:100%;height:auto;border:1px solid #d2dce1;" /></p>')


def text_figure(caption, lines):
    text = '\n'.join(lines)
    return (f'<p style="margin:9px 0 4px;color:#456679;font-size:13px;"><strong>{esc(caption)}</strong></p>\n'
            f'<pre style="margin:4px 0;padding:10px;white-space:pre-wrap;background:#f3f6f7;">{esc(text)}</pre>')


def write_html(model, root, output, code_text=False):
    title = require_text(model.get('title'),'title')
    parts = ["<div style=\"color:#243541;font-family:'Microsoft YaHei','PingFang SC',Arial,sans-serif;font-size:14px;line-height:1.75;\">",
             f'<h2 style="color:#193f58;font-size:21px;margin:0 0 10px;padding-bottom:6px;border-bottom:2px solid #28758b;">{esc(title)}</h2>']
    if model.get('summary'):
        parts.append(f'<p style="margin:6px 0 14px;white-space:pre-wrap;">{esc(require_text(model["summary"],"summary"))}</p>')
    meta=optional_array(model,'metadata')
    if meta:
        parts.append('<table cellpadding="6" cellspacing="0" style="border-collapse:collapse;margin-bottom:14px;"><tbody>')
        for row in meta:
            as_object(row,'metadata')
            label=esc(require_text(row.get('label'),'metadata.label')); value=esc(require_text(row.get('value'),'metadata.value'))
            parts.append(f'<tr><th align="left" style="background:#eaf2f5;border:1px solid #b8cbd3;padding:5px 10px;">{label}</th><td style="border:1px solid #b8cbd3;padding:5px 10px;">{value}</td></tr>')
        parts.append('</tbody></table>')
    images=0
    for section in as_array(model.get('sections'),'sections',True):
        as_object(section,'sections[]')
        heading=esc(require_text(section.get('heading'),'heading'))
        parts.append(f'<h3 style="font-size:17px;color:#214c61;margin:18px 0 8px;padding:4px 9px;border-left:4px solid #28758b;background:#edf5f7;">{heading}</h3>')
        for p in as_array(section.get('paragraphs'),'paragraphs',True):
            parts.append(f'<p style="margin:5px 0 9px;white-space:pre-wrap;">{esc(require_text(p,"paragraphs"))}</p>')
        if section.get('table') is not None:
            table=as_object(section['table'],'table'); cols=as_array(table.get('headers'),'table.headers',True)
            parts.append('<table cellpadding="6" cellspacing="0" style="border-collapse:collapse;margin:9px 0;width:100%;"><thead><tr>')
            for col in cols: parts.append(f'<th align="left" style="color:#244c5a;background:#e8f1f4;border:1px solid #bbccd3;padding:6px 9px;">{esc(require_text(col,"table.headers"))}</th>')
            parts.append('</tr></thead><tbody>')
            for row in as_array(table.get('rows'),'table.rows',True):
                if not isinstance(row,list) or len(row)!=len(cols): raise ValueError('表格数据行与表头列数不符')
                parts.append('<tr>'+''.join(f'<td style="border:1px solid #bbccd3;padding:6px 9px;vertical-align:top;">{esc(v)}</td>' for v in row)+'</tr>')
            parts.append('</tbody></table>')
        for snippet in optional_array(section,'snippets'):
            as_object(snippet,'snippets[]'); path=local_asset(snippet.get('file'),root)
            source=path.read_text(encoding='utf-8-sig').splitlines()
            first,last=snippet.get('start'),snippet.get('end')
            if type(first) is not int or type(last) is not int or not (1<=first<=last<=len(source)):
                raise ValueError(f'代码行号须为有效整数且不能越界：{path}')
            lines=[f'{n:4}  '+source[n-1].replace('\t','    ') for n in range(first,last+1)]
            label=f'{snippet["file"]}  第 {first} 至 {last} 行'
            caption=f'{snippet["caption"]}（{label}）' if snippet.get('caption') else label
            if code_text: parts.append(text_figure(caption,lines))
            else: parts.append(image_figure(caption,data_uri('image/png',code_image(label,lines)))); images+=1
        for pic in optional_array(section,'images'):
            as_object(pic,'images[]'); caption=require_text(pic.get('caption'),'图注')
            if pic.get('oaUrl'):
                url=require_text(pic['oaUrl'],'oaUrl'); parsed=urlsplit(url)
                if parsed.scheme not in ('http','https') or not parsed.netloc or any(c.isspace() for c in url):
                    raise ValueError('OA 图片地址须为有效 HTTP(S) 地址')
                parts.append(image_figure(caption,url))
            else:
                path=local_asset(pic.get('file'),root); data=path.read_bytes()
                Image,_,_=pillow()
                with Image.open(io.BytesIO(data)) as image:
                    mime={'PNG':'image/png','JPEG':'image/jpeg'}.get(image.format); width=image.width; image.verify()
                if not mime: raise ValueError('实际截图须为 PNG 或 JPEG')
                parts.append(image_figure(caption,data_uri(mime,data),width))
            images+=1
        for excerpt in optional_array(section,'excerpts'):
            as_object(excerpt,'excerpts[]'); caption=require_text(excerpt.get('caption'),'excerpts.caption')
            lines=as_array(excerpt.get('lines'),'excerpts.lines',True)
            if not all(isinstance(line,str) for line in lines): raise ValueError('excerpts.lines 必须为文本数组')
            if code_text: parts.append(text_figure(caption,lines))
            else: parts.append(image_figure(caption,data_uri('image/png',code_image(caption,lines)))); images+=1
        if section.get('result'):
            parts.append(f'<p style="margin:9px 0 12px;padding:6px 10px;background:#edf6f0;border-left:3px solid #739783;"><strong>改后效果　</strong>{esc(require_text(section["result"],"result"))}</p>')
    if not code_text and images==0:
        raise ValueError('正文缺少图片。补入真实代码行、现有截图、最终提示词或已确认的规则摘录后重新生成。')
    parts.append('</div>')
    output.write_text('\n'.join(parts)+'\n',encoding='utf-8')
    return images


@contextmanager
def directory_lock(directory):
    # Advisory OS lock, released even after process termination; no lock files in repository.
    key=hashlib.sha256(os.path.normcase(str(directory)).encode('utf-8')).hexdigest()
    lock_root=Path(tempfile.gettempdir()) / 'dev-change-report-locks'
    lock_root.mkdir(exist_ok=True,mode=0o700)
    with (lock_root / (key+'.lock')).open('a+b') as handle:
        handle.seek(0)
        if not handle.read(1): handle.write(b'\0'); handle.flush()
        handle.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError('同一目录中另一份报告正在生成') from exc
        try: yield
        finally:
            if os.name=='nt':
                handle.seek(0); msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)
            else: fcntl.flock(handle.fileno(),fcntl.LOCK_UN)


def publish(stage,directory,names):
    backups={}; published=[]
    for name in names:
        target=directory/name
        if target.is_symlink(): raise ValueError(f'不覆盖符号链接：{target}')
        if target.exists():
            if not target.is_file(): raise ValueError(f'成品路径不是普通文件：{target}')
            backup=stage/('old-'+name); shutil.copy2(target,backup); backups[name]=backup
    try:
        for name in names:
            os.replace(stage/name,directory/name); published.append(name)
    except OSError:
        for name in reversed(published):
            target=directory/name
            if name in backups: os.replace(backups[name],target)
            else: target.unlink()
        raise


def main():
    parser=argparse.ArgumentParser(description='生成 OA 开发描述 report.html 和 BIFF8 report.xls')
    parser.add_argument('--input-file','-InputFile',required=True,type=Path)
    parser.add_argument('--repo','-Repo',type=Path,default=Path('.'))
    parser.add_argument('--out-dir','-OutDir',type=Path)
    parser.add_argument('--only','-Only',choices=('both','html','xls'),type=str.lower,default='both')
    parser.add_argument('--code-text','-CodeText',action='store_true')
    parser.add_argument('--template','-Template',type=Path,default=HERE/'导入模板_明细表.xls')
    args=parser.parse_args()
    root=args.repo.expanduser().resolve(strict=True)
    if not root.is_dir(): raise ValueError('--repo 必须为目录')
    input_path=args.input_file.expanduser().resolve(strict=True)
    model=as_object(json.loads(input_path.read_text(encoding='utf-8-sig')),'输入 JSON')
    directory=(args.out_dir or Path('change-report')/(datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8])).expanduser().resolve()
    print(f'[dev-change-report/portable-v4] {Path(__file__).resolve()}',flush=True)
    print(f'本轮输出目录：{directory}',flush=True)
    names=['report.xls','report.html'] if args.only=='both' else ['report.'+args.only]
    if input_path in [(directory/n).resolve() for n in names]: raise ValueError('成品路径与输入文件相同')
    rows=[]; template=None
    if args.only!='html':
        template=args.template.expanduser().resolve(strict=True)
        if template==(directory/'report.xls').resolve(): raise ValueError('输出路径与模板相同')
        rows=confirm_rows(model.get('files'))
    directory.mkdir(parents=True,exist_ok=True)
    with directory_lock(directory):
        stage=Path(tempfile.mkdtemp(prefix='.oa-',dir=directory))
        preserve_stage=False
        try:
            count=0
            if 'report.html' in names: count=write_html(model,root,stage/'report.html',args.code_text)
            if 'report.xls' in names: write_xls(template,stage/'report.xls',rows)
            try: publish(stage,directory,names)
            except OSError:
                # If rollback itself failed, retain backups; never delete the only recovery copy.
                preserve_stage=True
                print(f'发布或回滚失败，临时文件及备份保留在：{stage}',file=sys.stderr)
                raise
        finally:
            if not preserve_stage: shutil.rmtree(stage)
    if 'report.html' in names: print(f'已生成 OA 正文源码，包含 {count} 张图。')
    for name in names: print(directory/name)
    if 'report.xls' in names: print(f'已回读 {len(rows)} 条文件明细。')


if __name__=='__main__':
    try: main()
    except Exception as exc:
        print(f'[dev-change-report] 生成失败：{exc}',file=sys.stderr)
        sys.exit(1)
