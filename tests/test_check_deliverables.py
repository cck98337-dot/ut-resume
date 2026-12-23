import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('cd', ROOT / 'scripts' / 'check-deliverables.py')
cd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cd)

NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
      'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"')

STYLES = f'''<w:styles {NS}>
<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Helvetica" w:eastAsia="PingFang SC"/></w:rPr></w:rPrDefault></w:docDefaults>
<w:style w:styleId="Base"><w:rPr><w:rFonts w:eastAsia="SimSong"/></w:rPr></w:style>
<w:style w:styleId="Heading"><w:basedOn w:val="Base"/><w:rPr><w:b/></w:rPr></w:style>
</w:styles>'''

DOCUMENT = f'''<w:document {NS}><w:body>
<w:p><w:pPr><w:pStyle w:val="Heading"/></w:pPr><w:r><w:t>标题ABC</w:t></w:r></w:p>
<w:p><w:r><w:rPr><w:rFonts w:ascii="Arial" w:eastAsia="苹方-简 中粗体"/></w:rPr><w:t>正文x</w:t></w:r></w:p>
<mc:AlternateContent><mc:Choice><w:p><w:r><w:t>框</w:t></w:r></w:p></mc:Choice>
<mc:Fallback><w:p><w:r><w:t>框</w:t></w:r></w:p></mc:Fallback></mc:AlternateContent>
</w:body></w:document>'''


def make_docx(path):
    with ZipFile(path, 'w') as z:
        z.writestr('word/document.xml', DOCUMENT)
        z.writestr('word/styles.xml', STYLES)


class FontKeyTests(unittest.TestCase):
    def test_variants(self):
        self.assertEqual(cd.font_key('ABCDEF+PingFangSC-Semibold'), ('pingfangsc', 'semibold'))
        self.assertEqual(cd.font_key('PingFang SC'), ('pingfangsc', 'regular'))
        self.assertEqual(cd.font_key('PingFang SC', bold=True), ('pingfangsc', 'semibold'))
        self.assertEqual(cd.font_key('苹方-简 中粗体'), ('pingfangsc', 'semibold'))
        self.assertEqual(cd.font_key('苹方-简 中黑体'), ('pingfangsc', 'medium'))
        self.assertEqual(cd.font_key('Arial', bold=True), ('arial', 'bold'))
        self.assertEqual(cd.font_key('Arial-BoldMT'), ('arial', 'bold'))
        self.assertEqual(cd.font_key('ArialMT'), ('arial', 'regular'))
        self.assertEqual(cd.font_key('TimesNewRomanPSMT'), ('timesnewroman', 'regular'))
        self.assertEqual(cd.font_key('TimesNewRomanPS-BoldMT'), ('timesnewroman', 'bold'))
        self.assertEqual(cd.font_key('TimesNewRomanPS-ItalicMT'), ('timesnewroman', 'regular'))
        self.assertEqual(cd.font_key('CourierNewPS-BoldMT'), ('couriernew', 'bold'))
        self.assertEqual(cd.font_key('MySmallCaps'), ('mysmallcaps', 'regular'))
        self.assertEqual(cd.font_key('简宋'), ('simsong', 'regular'))
        self.assertEqual(cd.font_key('等线'), ('dengxian', 'regular'))
        self.assertEqual(cd.font_key('冬青黑体简体中文'), ('hiraginosansgb', 'regular'))
        self.assertIsNone(cd.font_key(None))


class DocxTests(unittest.TestCase):
    def test_style_inheritance_and_fallback_dedup(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 't.docx'
            make_docx(path)
            chars = cd.docx_chars(str(path))
        by_char = {c: f for c, f in chars}
        # 标题: 样式链 Heading(bold) → Base(eastAsia=SimSong)；拉丁字母取 docDefaults 的 Helvetica
        self.assertEqual(by_char['标'], ('simsong', 'bold'))
        self.assertEqual(by_char['A'], ('helvetica', 'bold'))
        # 正文: 直接格式
        self.assertEqual(by_char['正'], ('pingfangsc', 'semibold'))
        self.assertEqual(by_char['x'], ('arial', 'regular'))
        # mc:Fallback 内的重复文本被跳过
        self.assertEqual(''.join(c for c, _ in chars).count('框'), 1)

    def test_default_style_theme_hans_nested_textbox_and_del(self):
        a_ns = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
        styles_xml = f'''<w:styles {NS}>
        <w:style w:type="paragraph" w:default="1" w:styleId="Normal">
          <w:rPr><w:rFonts w:asciiTheme="minorHAnsi" w:eastAsiaTheme="minorEastAsia"/></w:rPr>
        </w:style>
        </w:styles>'''
        theme_xml = f'''<a:theme {a_ns}><a:themeElements><a:fontScheme>
        <a:minorFont>
          <a:latin typeface="Calibri"/>
          <a:ea typeface=""/>
          <a:font script="Hans" typeface="等线"/>
        </a:minorFont>
        </a:fontScheme></a:themeElements></a:theme>'''
        doc_xml = f'''<w:document {NS}><w:body>
        <w:p>
          <w:r><w:t>默认A</w:t></w:r>
          <w:del><w:r><w:t>删</w:t></w:r></w:del>
          <w:r><w:drawing><mc:AlternateContent>
            <mc:Choice><w:txbxContent><w:p><w:r><w:t>内</w:t></w:r></w:p></w:txbxContent></mc:Choice>
            <mc:Fallback><w:txbxContent><w:p><w:r><w:t>内</w:t></w:r></w:p></w:txbxContent></mc:Fallback>
          </mc:AlternateContent></w:drawing></w:r>
        </w:p>
        </w:body></w:document>'''
        header_xml = f'<w:hdr {NS}><w:p><w:r><w:t>页眉姓名</w:t></w:r></w:p></w:hdr>'
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'edge.docx'
            with ZipFile(path, 'w') as z:
                z.writestr('word/document.xml', doc_xml)
                z.writestr('word/styles.xml', styles_xml)
                z.writestr('word/theme/theme1.xml', theme_xml)
                z.writestr('word/header1.xml', header_xml)
            chars = cd.docx_chars(str(path))
            info = cd.inspect_docx(str(path))
        text = ''.join(c for c, _ in chars)
        by_char = {c: f for c, f in chars}
        # 默认段落样式 + theme script="Hans" 生效
        self.assertEqual(by_char['默'], ('dengxian', 'regular'))
        self.assertEqual(by_char['A'], ('calibri', 'regular'))
        # 修订删除被跳过，嵌套文本框只计 1 次且不泄露 Fallback
        self.assertNotIn('删', text)
        self.assertEqual(text.count('内'), 1)
        # 非空页眉被检出
        self.assertEqual(info['header_footer_parts'], ['word/header1.xml'])


class PdfAndCliTests(unittest.TestCase):
    def test_parse_pdftohtml_xml_hyphenation_and_fonts(self):
        xml = b'''<?xml version="1.0" encoding="UTF-8"?>
        <pdf2xml>
          <page number="1">
            <fontspec id="0" size="12" family="ABCDEF+TimesNewRomanPS-BoldMT"/>
            <text font="0">devel-</text>
            <text font="0">opment</text>
            <text font="0">2021-</text>
            <text font="0">2024</text>
          </page>
        </pdf2xml>'''
        chars = cd.parse_pdftohtml_xml(xml)
        self.assertEqual(''.join(c for c, _ in chars), 'development2021-2024')
        self.assertTrue(all(f == ('timesnewroman', 'bold') for _, f in chars))

    def test_cli_inspect_docx_and_alias_normalization(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 't.docx'
            make_docx(path)
            run = subprocess.run(
                [sys.executable, str(ROOT / 'scripts' / 'check-deliverables.py'),
                 '--inspect-docx', str(path), '--json', '--alias', 'SimSong=PingFang SC'],
                capture_output=True, text=True,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            payload = json.loads(run.stdout)
            # SimSong 映射到 PingFang SC（规范化为 pingfangsc），加粗按苹方规则视为 semibold（标题 2 字 + 正文 2 字 = 4）
            self.assertEqual(payload['font_summary']['pingfangsc/semibold'], 4)
            self.assertNotIn('simsong/bold', payload['font_summary'])

    def test_cli_bad_alias_rejected(self):
        run = subprocess.run(
            [sys.executable, str(ROOT / 'scripts' / 'check-deliverables.py'), '--alias', 'invalid'],
            capture_output=True, text=True,
        )
        self.assertEqual(run.returncode, 2)


class CompareTests(unittest.TestCase):
    def test_match(self):
        f = ('pingfangsc', 'regular')
        d, fonts, unk, _ = cd.compare([('甲', f), ('乙', f)], [('甲', f), ('乙', f)])
        self.assertEqual((d, sum(fonts.values()), unk), ([], 0, 0))

    def test_content_and_font_differences(self):
        f1, f2 = ('pingfangsc', 'regular'), ('simsong', 'regular')
        d, fonts, unk, samples = cd.compare([('甲', f1), ('乙', f1)], [('甲', f2), ('丙', f1)])
        self.assertEqual(len(d), 1)
        self.assertEqual(fonts[(f1, f2)], 1)

    def test_unknown(self):
        f = ('pingfangsc', 'regular')
        d, fonts, unk, _ = cd.compare([('甲', None)], [('甲', f)])
        self.assertEqual(unk, 1)


if __name__ == '__main__':
    unittest.main()
