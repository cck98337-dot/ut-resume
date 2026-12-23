#!/usr/bin/env python3
"""对比 DOCX 与 PDF 的文字内容，以及逐字符的字体族和字重。依赖 pdftohtml (poppler)。

用法:
  check-deliverables.py 可编辑稿.docx 简历.pdf [--json] [--alias 名称=规范名 ...]
  check-deliverables.py --inspect-docx 稿.docx [--json] [--alias 名称=规范名 ...]

退出码: 0 一致（或 --inspect-docx 成功）；1 存在内容差异或确定的字体/字重差异；
        2 运行失败；3 无差异，但有字符的字体无法识别，需人工确认。

能力与限制:
  - DOCX 字体按 直接格式 > 字符样式(含默认字符样式) > 段落样式(含默认段落样式与 basedOn)
    > docDefaults > 主题字体(含 script="Hans") 解析；
    中日韩字符取 eastAsia 字体，拉丁字符取 ascii/hAnsi 字体（缺失时互相回退）。
  - 字体名统一为 (字体族, 字重)；字重识别 thin/light/regular/medium/semibold/bold/heavy/black
    及 细体/常规体/中黑体/中粗体/粗体 等中文名；加粗标记在苹方上视为 semibold，其余字体视为 bold。
  - 字体别名内置于 ALIASES，可用 --alias 追加。
  - 跳过 mc:Fallback 与修订删除 w:del；不读取页眉/页脚（若 DOCX 含非空页眉页脚会发出提醒）。
  - 忽略空白与 •·| 分隔符；不检查字号、颜色、图片、分页，也不检查 Pages 的字体替代。
  - 不支持 .pages；请先从 Pages 导出 DOCX 或人工对照。
"""
import collections
import difflib
import json
import re
import subprocess
import sys
import unicodedata
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
MC = '{http://schemas.openxmlformats.org/markup-compatibility/2006}'
A = '{http://schemas.openxmlformats.org/drawingml/2006/main}'

# 规范化名称（小写、去空格和连字符）→ 规范字体族
ALIASES = {
    'pingfangsc': 'pingfangsc', 'pingfang': 'pingfangsc', '苹方简': 'pingfangsc', '苹方': 'pingfangsc',
    'simsong': 'simsong', '简宋': 'simsong',
    'songtisc': 'songtisc', '宋体简': 'songtisc', 'stsong': 'stsong', '华文宋体': 'stsong',
    'simsun': 'simsun', '宋体': 'simsun',
    'heitisc': 'heitisc', '黑体简': 'heitisc', 'stheiti': 'stheiti', '华文黑体': 'stheiti',
    'simhei': 'simhei', '黑体': 'simhei',
    'microsoftyahei': 'microsoftyahei', '微软雅黑': 'microsoftyahei',
    'kaitisc': 'kaitisc', '楷体简': 'kaitisc', 'kaiti': 'kaiti', '楷体': 'kaiti',
    'sourcehansanssc': 'sourcehansanssc', '思源黑体': 'sourcehansanssc', 'notosanssc': 'sourcehansanssc',
    'sourcehanserifsc': 'sourcehanserifsc', '思源宋体': 'sourcehanserifsc', 'notoserifsc': 'sourcehanserifsc',
    'dengxian': 'dengxian', '等线': 'dengxian',
    'hiraginosansgb': 'hiraginosansgb', '冬青黑体简体中文': 'hiraginosansgb', '冬青黑体简': 'hiraginosansgb',
    'fangsong': 'fangsong', '仿宋': 'fangsong',
    'stfangsong': 'stfangsong', '华文仿宋': 'stfangsong',
    'stkaiti': 'stkaiti', '华文楷体': 'stkaiti',
    'yuantisc': 'yuantisc', '圆体简': 'yuantisc',
    'stxihei': 'stxihei', '华文细黑': 'stxihei',
    'stzhongsong': 'stzhongsong', '华文中宋': 'stzhongsong',
}
WEIGHT_NAMES = {
    'ultralight': 'ultralight', 'extralight': 'ultralight', 'thin': 'thin', 'light': 'light',
    'regular': 'regular', 'normal': 'regular', 'book': 'regular', 'medium': 'medium',
    'semibold': 'semibold', 'demibold': 'semibold', 'extrabold': 'extrabold', 'bold': 'bold',
    'heavy': 'heavy', 'black': 'black',
    '极细体': 'ultralight', '纤细体': 'thin', '细体': 'light', '常规体': 'regular',
    '中黑体': 'medium', '中粗体': 'semibold', '粗体': 'bold',
}
_WEIGHT_RE = re.compile('(?:' + '|'.join(sorted(map(re.escape, WEIGHT_NAMES), key=len, reverse=True)) + ')(?:italic|oblique)?$')
_CJK_RE = re.compile('[\u2e80-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uffef\U00020000-\U0003ffff]')


def _clean_font_token(name):
    return re.sub(r'[\s_\-,]+', '', name.casefold())


def font_key(name, bold=False, aliases=None):
    """把字体名解析为 (字体族, 字重)；名称为空时返回 None。"""
    if not name:
        return None
    alias_map = ALIASES if aliases is None else aliases
    name = _clean_font_token(re.sub(r'^[A-Z]{6}\+', '', name))
    had_mt = bool(re.search(r'(?<=[a-z])mt$', name))
    name = re.sub(r'(?<=[a-z])(?:psmt|mt)$', '', name)  # ArialMT / TimesNewRomanPSMT 等 PostScript 后缀
    weight = 'regular'
    match = _WEIGHT_RE.search(name)
    if match and match.start() > 0:
        weight = WEIGHT_NAMES[re.sub('(italic|oblique)$', '', match.group(0))]
        name = name[:match.start()]
    name = re.sub(r'(italic|oblique)$', '', name)
    if had_mt:
        name = re.sub(r'(?<=[a-z])ps$', '', name)  # TimesNewRomanPS-BoldMT → timesnewroman
    family = alias_map.get(name, name)
    if bold and weight == 'regular':
        weight = 'semibold' if family == 'pingfangsc' else 'bold'
    return family, weight


def compact(text, font):
    return [(c, font) for c in unicodedata.normalize('NFKC', text) if not c.isspace() and c not in '•·|']


# ---------- DOCX ----------

def _props(rpr):
    """从 rPr 元素提取字体和加粗设置，未设置的键不出现。"""
    result = {}
    if rpr is None:
        return result
    fonts = rpr.find(W + 'rFonts')
    if fonts is not None:
        for key, attr in (('ascii', 'ascii'), ('hAnsi', 'hAnsi'), ('eastAsia', 'eastAsia')):
            if fonts.get(W + attr):
                result[key] = fonts.get(W + attr)
            theme = fonts.get(W + attr + 'Theme')
            if theme:
                result[key + '_theme'] = theme
    b = rpr.find(W + 'b')
    if b is not None:
        result['bold'] = b.get(W + 'val', '1') not in ('0', 'false', 'off')
    return result


class Styles:
    def __init__(self, zipf):
        self.defaults, self.styles, self.theme = {}, {}, {}
        self.default_para_style = None
        self.default_run_style = None
        if 'word/styles.xml' in zipf.namelist():
            root = ET.fromstring(zipf.read('word/styles.xml'))
            dd = root.find(W + 'docDefaults/' + W + 'rPrDefault/' + W + 'rPr')
            self.defaults = _props(dd)
            for style in root.iter(W + 'style'):
                sid = style.get(W + 'styleId')
                based = style.find(W + 'basedOn')
                self.styles[sid] = (based.get(W + 'val') if based is not None else None,
                                    _props(style.find(W + 'rPr')))
                is_default = style.get(W + 'default') in ('1', 'true', 'on')
                if is_default and sid:
                    stype = style.get(W + 'type')
                    if stype == 'paragraph' and self.default_para_style is None:
                        self.default_para_style = sid
                    elif stype == 'character' and self.default_run_style is None:
                        self.default_run_style = sid
        for name in zipf.namelist():
            if name.startswith('word/theme/') and name.endswith('.xml'):
                root = ET.fromstring(zipf.read(name))
                for kind in ('major', 'minor'):
                    node = root.find('.//' + A + kind + 'Font')
                    if node is None:
                        continue
                    latin, ea = node.find(A + 'latin'), node.find(A + 'ea')
                    self.theme[kind + 'Ascii'] = latin.get('typeface') if latin is not None and latin.get('typeface') else None
                    ea_face = ea.get('typeface') if ea is not None and ea.get('typeface') else None
                    if not ea_face:
                        for script in ('Hans', 'Hant'):
                            for fnode in node.findall(A + 'font'):
                                if fnode.get('script') == script and fnode.get('typeface'):
                                    ea_face = fnode.get('typeface')
                                    break
                            if ea_face:
                                break
                    self.theme[kind + 'EastAsia'] = ea_face
                break

    def chain(self, style_id):
        props, seen = [], set()
        while style_id and style_id not in seen and style_id in self.styles:
            seen.add(style_id)
            based, rpr = self.styles[style_id]
            props.append(rpr)
            style_id = based
        return list(reversed(props))  # 先基类后派生

    def resolve_theme(self, props):
        for key in ('ascii', 'hAnsi', 'eastAsia'):
            theme = props.get(key + '_theme')
            if theme and key not in props:
                kind = 'major' if theme.startswith('major') else 'minor'
                value = self.theme.get(kind + ('EastAsia' if 'EastAsia' in theme or 'eastAsia' in theme else 'Ascii'))
                if value:
                    props[key] = value
        return props

    def effective(self, para_style, run_style, direct):
        merged = dict(self.defaults)
        for layer in self.chain(para_style) + self.chain(run_style) + [direct]:
            # 直接设置的字体名覆盖主题字体
            for key in ('ascii', 'hAnsi', 'eastAsia'):
                if key in layer:
                    merged.pop(key + '_theme', None)      # 直接字体名覆盖较低层的主题字体
                elif key + '_theme' in layer:
                    merged.pop(key, None)                 # 较高层的主题字体覆盖较低层的字体名
            merged.update(layer)
        return self.resolve_theme(merged)


def _walk(node, skip_fallback=True):
    """递归遍历，跳过 mc:Fallback（避免文本框重复）和 w:del（跳过修订删除文本）。"""
    for child in node:
        if skip_fallback and child.tag == MC + 'Fallback':
            continue
        if child.tag == W + 'del':
            continue
        yield child
        yield from _walk(child, skip_fallback)


def _docx_header_footer_parts(zipf):
    """返回包含非空正文文字的页眉/页脚部件路径列表。"""
    parts = []
    for name in sorted(zipf.namelist()):
        if not (re.match(r'^word/(?:header|footer)\d*\.xml$', name)):
            continue
        root = ET.fromstring(zipf.read(name))
        has_text = any(
            (t.text or '').strip()
            for node in _walk(root)
            if node.tag == W + 'r'
            for t in node
            if t.tag == W + 't'
        )
        if has_text:
            parts.append(name)
    return parts


def _run_fonts(styles, parent, run, aliases=None):
    para = parent.get(run)
    while para is not None and para.tag != W + 'p':
        para = parent.get(para)
    ppr = para.find(W + 'pPr') if para is not None else None
    pstyle = ppr.find(W + 'pStyle') if ppr is not None else None
    pstyle_id = pstyle.get(W + 'val') if pstyle is not None else styles.default_para_style
    # 段落标记的 rPr 不参与 run 样式，只使用 pStyle 链
    rpr = run.find(W + 'rPr')
    rstyle = rpr.find(W + 'rStyle') if rpr is not None else None
    rstyle_id = rstyle.get(W + 'val') if rstyle is not None else styles.default_run_style
    eff = styles.effective(pstyle_id, rstyle_id, _props(rpr))
    bold = eff.get('bold', False)
    ea_font = font_key(eff.get('eastAsia') or eff.get('ascii') or eff.get('hAnsi'), bold, aliases=aliases)
    latin_font = font_key(eff.get('ascii') or eff.get('hAnsi') or eff.get('eastAsia'), bold, aliases=aliases)
    return pstyle_id, ea_font, latin_font


def docx_chars(path, aliases=None):
    result = []
    with ZipFile(path) as z:
        styles = Styles(z)
        root = ET.fromstring(z.read('word/document.xml'))
    parent = {c: p for p in root.iter() for c in p}
    for run in (n for n in _walk(root) if n.tag == W + 'r'):
        _, ea_font, latin_font = _run_fonts(styles, parent, run, aliases=aliases)
        # 仅遍历 run 直接子元素 w:t，避免嵌套绘图/文本框内的文本被重复计入
        for node in run:
            if node.tag != W + 't':
                continue
            for c, _ in compact(node.text or '', None):
                result.append((c, ea_font if _CJK_RE.match(c) else latin_font))
    return result


def inspect_docx(path, aliases=None):
    """按段落返回 DOCX 的有效字体/字重分布，便于改稿前确认原稿样式。"""
    paragraphs = []
    font_counts = collections.Counter()
    with ZipFile(path) as z:
        styles = Styles(z)
        root = ET.fromstring(z.read('word/document.xml'))
        hf_parts = _docx_header_footer_parts(z)
    parent = {c: p for p in root.iter() for c in p}
    for para in (n for n in _walk(root) if n.tag == W + 'p'):
        ppr = para.find(W + 'pPr')
        pstyle = ppr.find(W + 'pStyle') if ppr is not None else None
        pstyle_id = pstyle.get(W + 'val') if pstyle is not None else styles.default_para_style
        text_parts = []
        para_fonts = collections.Counter()
        # 只遍历属于当前段落（而非嵌套文本框内其他段落）的 run
        for node in _walk(para):
            if node.tag != W + 'r':
                continue
            owner = parent.get(node)
            while owner is not None and owner.tag != W + 'p':
                owner = parent.get(owner)
            if owner is not para:
                continue
            _, ea_font, latin_font = _run_fonts(styles, parent, node, aliases=aliases)
            for t in node:
                if t.tag != W + 't' or not t.text:
                    continue
                text_parts.append(t.text)
                for c, _ in compact(t.text, None):
                    f = ea_font if _CJK_RE.match(c) else latin_font
                    label = f'{f[0]}/{f[1]}' if f else 'unknown'
                    para_fonts[label] += 1
                    font_counts[label] += 1
        text = ''.join(text_parts).strip()
        if text:
            paragraphs.append({
                'style': pstyle_id,
                'text': text[:80] + ('…' if len(text) > 80 else ''),
                'fonts': dict(para_fonts.most_common()),
            })
    return {
        'paragraphs': paragraphs,
        'font_summary': dict(font_counts.most_common()),
        'header_footer_parts': hf_parts,
    }


# ---------- PDF ----------

def pdf_chars(path, aliases=None):
    try:
        data = subprocess.run(['pdftohtml', '-xml', '-stdout', '-hidden', '-i', path],
                              check=True, capture_output=True).stdout
    except FileNotFoundError:
        raise RuntimeError('未找到 pdftohtml，请先安装 poppler（brew install poppler）')
    return parse_pdftohtml_xml(data, aliases=aliases)


def parse_pdftohtml_xml(data, aliases=None):
    root = ET.fromstring(data)
    specs, result = {}, []
    for page in root.findall('page'):
        for spec in page.findall('fontspec'):
            specs[spec.get('id')] = font_key(spec.get('family'), aliases=aliases)
        lines = page.findall('text')
        for index, line in enumerate(lines):
            text = ''.join(line.itertext())
            # 仅去掉小写英文单词的换行连字符，保留正常连字符
            if (index + 1 < len(lines) and re.search(r'[a-z]-$', text)
                    and re.match(r'^[a-z]', ''.join(lines[index + 1].itertext()))):
                text = text[:-1]
            result.extend(compact(text, specs.get(line.get('font'))))
    return result


def compare(doc, pdf):
    a, b = ''.join(c for c, _ in doc), ''.join(c for c, _ in pdf)
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    differences, fonts, unknown, samples = [], collections.Counter(), 0, collections.defaultdict(str)
    for op, a0, a1, b0, b1 in matcher.get_opcodes():
        if op != 'equal':
            differences.append(f'DOCX {a[a0:a1]!r} / PDF {b[b0:b1]!r}')
            continue
        for offset in range(a1 - a0):
            df, pf = doc[a0 + offset][1], pdf[b0 + offset][1]
            if df is None or pf is None:
                unknown += 1
            elif df != pf:
                fonts[(df, pf)] += 1
                if len(samples[(df, pf)]) < 12:
                    samples[(df, pf)] += a[a0 + offset]
    return differences, fonts, unknown, samples


def main(argv):
    args, aliases, as_json, inspect_path, i = [], dict(ALIASES), False, None, 1
    while i < len(argv):
        if argv[i] == '--json':
            as_json = True
        elif argv[i] == '--inspect-docx':
            if i + 1 >= len(argv):
                print('参数错误: --inspect-docx 需要提供 DOCX 路径', file=sys.stderr)
                return 2
            inspect_path = argv[i + 1]
            i += 1
        elif argv[i] == '--alias':
            if i + 1 >= len(argv) or '=' not in argv[i + 1]:
                print('参数错误: --alias 格式应为 名称=规范名', file=sys.stderr)
                return 2
            name, canon = argv[i + 1].split('=', 1)
            clean_name = _clean_font_token(name)
            clean_canon = _clean_font_token(canon)
            if not clean_name or not clean_canon:
                print('参数错误: --alias 的名称与规范名均不可为空', file=sys.stderr)
                return 2
            aliases[clean_name] = aliases.get(clean_canon, clean_canon)
            i += 1
        else:
            args.append(argv[i])
        i += 1
    if inspect_path is not None:
        if args:
            print('用法: check-deliverables.py --inspect-docx 稿.docx [--json] [--alias 名称=规范名]', file=sys.stderr)
            return 2
        try:
            info = inspect_docx(inspect_path, aliases=aliases)
        except (OSError, KeyError, ValueError, RuntimeError, ET.ParseError, BadZipFile) as exc:
            print(f'检查失败: {exc}', file=sys.stderr)
            return 2
        if as_json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
            return 0
        print('字体分布（字符数）:')
        for fname, count in info['font_summary'].items():
            print(f'  {fname}: {count}')
        if info['header_footer_parts']:
            print('检测到非空页眉/页脚（正文对比不包含这些区域）:', ', '.join(info['header_footer_parts']))
        print('段落样式预览:')
        for idx, para in enumerate(info['paragraphs'], 1):
            fonts_desc = ', '.join(f'{k}({v})' for k, v in para['fonts'].items())
            print(f'  [{idx}] style={para["style"] or "-"} | {fonts_desc} | {para["text"]}')
        return 0
    if len(args) != 2:
        print('用法: check-deliverables.py 可编辑稿.docx 简历.pdf [--json] [--alias 名称=规范名]', file=sys.stderr)
        print('      check-deliverables.py --inspect-docx 稿.docx [--json] [--alias 名称=规范名]', file=sys.stderr)
        return 2
    try:
        with ZipFile(args[0]) as z:
            hf_parts = _docx_header_footer_parts(z)
        differences, fonts, unknown, samples = compare(
            docx_chars(args[0], aliases=aliases),
            pdf_chars(args[1], aliases=aliases),
        )
    except (OSError, KeyError, ValueError, RuntimeError, ET.ParseError, BadZipFile, subprocess.CalledProcessError) as exc:
        print(f'检查失败: {exc}', file=sys.stderr)
        return 2
    code = 1 if differences or fonts else (3 if unknown else 0)
    if as_json:
        print(json.dumps({
            'content_differences': differences,
            'font_mismatches': [{'docx': list(k[0]), 'pdf': list(k[1]), 'chars': v, 'sample': samples[k]}
                                for k, v in fonts.items()],
            'unknown_font_chars': unknown,
            'header_footer_parts': hf_parts,
            'exit_code': code}, ensure_ascii=False, indent=2))
        return code
    print('内容差异:', len(differences))
    for diff in differences[:20]:
        print(' ', diff)
    print('字体/字重差异（字符数）:', sum(fonts.values()))
    for (df, pf), count in fonts.items():
        print(f'  DOCX {df[0]}/{df[1]} → PDF {pf[0]}/{pf[1]}: {count}（示例: {samples[(df, pf)]}）')
    print('字体未能识别或继承，须人工确认的字符数:', unknown)
    if hf_parts:
        print('提醒: DOCX 含非空页眉/页脚（未纳入正文比对，若 PDF 包含页眉页脚可能导致差异，须人工核对）:', ', '.join(hf_parts))
    print('检查忽略空白和项目符号、竖线等分隔符；不验证字号、颜色、图片、分页、页眉页脚和 Pages 替代字体。')
    return code


if __name__ == '__main__':
    sys.exit(main(sys.argv))
