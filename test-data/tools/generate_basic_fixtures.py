"""Generate synthetic manual-upload fixtures; never call network APIs.

Run with a Python environment containing Pillow and python-docx.
Existing same-name fixtures are skipped unless --overwrite is supplied.
The separate JS builder creates XLSX/PPTX from the same expected data.
"""
from __future__ import annotations
import argparse
import base64
import csv
import hashlib
import io
import json
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from docx import Document
from docx.shared import Inches, Pt, RGBColor
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

ROOT = Path(__file__).resolve().parents[1]
TITLE = '星河设备维护与采购记录'
INTRO = '星河实验室计划于2026年11月完成设备维护。本记录说明采购清单、验收规则和异常处理，全部业务数据均为虚构。'
ROWS = [
    {'id': 'MAT-001', 'name': '温度传感器', 'quantity': 12, 'unit_price': 85.50, 'amount': 1026.00, 'note': '量程 -20 至 80 °C'},
    {'id': 'MAT-002', 'name': '屏蔽网线', 'quantity': 30, 'unit_price': 18.20, 'amount': 546.00, 'note': '长度 2 m，含税'},
    {'id': 'MAT-003', 'name': '安装支架', 'quantity': 8, 'unit_price': 42.75, 'amount': 342.00, 'note': '尺寸 125 × 80 × 35 mm'},
    {'id': 'MAT-004', 'name': '备用标签', 'quantity': 0, 'unit_price': 2.50, 'amount': 0.00, 'note': ''},
    {'id': 'MAT-005', 'name': '校准服务', 'quantity': 1, 'unit_price': 600.00, 'amount': 600.00, 'note': '到场前确认，备注含逗号,及引号"测试"'},
]
TOTAL = 2514.00
RULES = [
    '验收标准：温度误差 ≤ 0.50 °C，连续运行时间不少于24小时。',
    '异常处理：编号、数量或金额不一致时暂停验收，并登记异常原因。',
    '关键约定：0 表示确认无数量，空白表示未填写，N/A 表示不适用。',
]
QUESTION = '本次采购总额是多少，温度传感器的验收误差上限是多少？'
HEADERS = ['物料编号', '名称', '数量', '单价（元）', '金额（元）', '备注']

def data_rows():
    return [[r['id'], r['name'], r['quantity'], f"{r['unit_price']:.2f}", f"{r['amount']:.2f}", r['note']] for r in ROWS]

def write(path, content, overwrite=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not overwrite:
        print('SKIP', path.relative_to(ROOT)); return
    if isinstance(content, bytes): path.write_bytes(content)
    else: path.write_text(content, encoding='utf-8', newline='\n')
    print('WRITE', path.relative_to(ROOT))

def image_fixture():
    im = Image.new('RGB', (1600, 1050), 'white')
    d = ImageDraw.Draw(im)
    font_path = 'C:/Windows/Fonts/msyh.ttc'
    font = lambda s: ImageFont.truetype(font_path, s)
    ink, accent, muted = '#172B3A', '#245E75', '#546774'
    d.text((70, 45), '设备巡检记录与区域示意', font=font(50), fill=ink)
    for y, text in [(130, '测试编号 WK-IMAGE-001    日期 2026-10-25'), (185, '设备编号 EQ-003    状态：待校准'), (240, '实测温度 23.6 °C    允许误差 ≤ 0.50 °C')]:
        d.text((70, y), text, font=font(31), fill=ink)
    d.text((70, 328), '区域示意图', font=font(35), fill=accent)
    d.rectangle((75, 400, 700, 770), outline=accent, width=5)
    d.text((95, 414), '机房A', font=font(30), fill=ink)
    for x,y,w,h,lab,color in [(160,505,190,180,'机柜1','#B8D5E2'),(410,505,190,180,'机柜2','#D5DEE8')]:
        d.rectangle((x,y,x+w,y+h), fill=color, outline=accent, width=3)
        d.text((x+40,y+65), lab, font=font(28), fill=ink)
    d.ellipse((620, 696, 665, 741), fill='#E5A54C', outline=ink, width=2)
    d.line((643,718,800,718,800,650), fill=ink, width=3)
    d.text((730,590), '温度传感器', font=font(28), fill=ink)
    d.line((695,550,930,550), fill=accent, width=5)
    d.polygon([(930,550),(910,536),(910,564)], fill=accent)
    d.rectangle((965,445,1515,740), outline=accent, width=4)
    d.text((995,470), '控制室', font=font(32), fill=ink)
    d.text((995,535), '网关 GW-01', font=font(30), fill=ink)
    d.text((995,595), '接收机房A数据', font=font(29), fill=ink)
    d.text((70,840), '备注：校准完成后复测，连续运行24小时。', font=font(31), fill=ink)
    d.text((70,925), '合成测试图片  全部数据为虚构', font=font(25), fill=muted)
    return im

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--overwrite', action='store_true')
    args = parser.parse_args()
    w = lambda name, content: write(ROOT / name, content, args.overwrite)
    im = image_fixture()
    for ext,fmt,kwargs in [('png','PNG',{}), ('jpg','JPEG',{'quality':95, 'subsampling':0})]:
        b = io.BytesIO(); im.save(b, format=fmt, **kwargs); w(f'{ext}/01-equipment-inspection.{ext}', b.getvalue())
    table = '\n'.join(' | '.join(map(str,row)) for row in data_rows())
    plain = TITLE + '\n\n测试编号 WK-BASIC-001\n\n' + INTRO + '\n\n采购清单\n' + ' | '.join(HEADERS) + '\n' + table + '\n合计 2514.00 元\n\n验收与异常处理\n' + '\n'.join(RULES) + '\n\n典型问题\n' + QUESTION + '\n'
    w('txt/01-equipment-record.txt', plain)
    md_rows = '\n'.join('| ' + ' | '.join(map(str,row)) + ' |' for row in data_rows())
    md = f'# {TITLE}\n\n测试编号：WK-BASIC-001\n\n{INTRO}\n\n## 采购清单\n\n| ' + ' | '.join(HEADERS) + ' |\n| --- | --- | ---: | ---: | ---: | --- |\n' + md_rows + '\n\n**采购总额：2514.00 元。**\n\n## 验收与异常处理\n\n' + '\n'.join('- '+r for r in RULES) + '\n\n## 巡检图片\n\n![设备巡检记录与区域示意](../png/01-equipment-inspection.png)\n\n## 数据代码示例\n\n```json\n{"device_id": "EQ-003", "temperature_c": 23.6, "requires_calibration": true}\n```\n\n## 典型问题\n\n' + QUESTION + '\n'
    w('md/01-equipment-record.md', md)
    buf = io.StringIO(newline=''); writer = csv.writer(buf); writer.writerow(HEADERS); writer.writerows(data_rows()); w('csv/01-procurement-items.csv', '\ufeff' + buf.getvalue())
    payload = {'test_id':'WK-BASIC-001','synthetic':True,'title':TITLE,'date':'2026-10-25','overview':INTRO,'items':ROWS,'total_amount':TOTAL,'currency':'CNY','rules':RULES,'metadata':{'tags':['设备维护','采购'],'missing_value':None,'not_applicable':'N/A','confirmed_zero':0},'typical_question':QUESTION}
    w('json/01-equipment-record.json', json.dumps(payload, ensure_ascii=False, indent=2)+'\n')
    from html import escape
    html_rows = ''.join('<tr>'+''.join('<td>'+escape(str(c))+'</td>' for c in row)+'</tr>' for row in data_rows())
    b=io.BytesIO(); im.save(b,format='PNG'); uri='data:image/png;base64,'+base64.b64encode(b.getvalue()).decode()
    html = '<!doctype html>\n<html lang="zh-CN"><head><meta charset="utf-8"><title>'+TITLE+'</title><style>body{font:16px/1.7 "Microsoft YaHei",sans-serif;max-width:1000px;margin:36px auto;color:#172b3a}table{border-collapse:collapse;width:100%}th,td{border:1px solid #b6c3cc;padding:10px;text-align:left}th{background:#eff4f7}img{max-width:100%;height:auto}code{white-space:pre-wrap}</style></head><body><main><h1>'+TITLE+'</h1><p>测试编号 WK-BASIC-001</p><p>'+INTRO+'</p><h2>采购清单</h2><table><caption>采购金额 单位元</caption><thead><tr>'+''.join('<th scope="col">'+h+'</th>' for h in HEADERS)+'</tr></thead><tbody>'+html_rows+'</tbody><tfoot><tr><th colspan="4">合计</th><td>2514.00</td><td></td></tr></tfoot></table><h2>验收与异常处理</h2><ul>'+''.join('<li>'+r+'</li>' for r in RULES)+'</ul><h2>巡检图片</h2><figure><img alt="设备巡检记录与区域示意" src="'+uri+'"><figcaption>机房A通过网关GW-01向控制室发送数据。</figcaption></figure><h2>典型问题</h2><p>'+QUESTION+'</p></main></body></html>\n'
    w('html/01-equipment-record.html', html)
    doc_path=ROOT/'docx/01-equipment-record.docx'
    if not doc_path.exists() or args.overwrite:
        doc=Document(); sec=doc.sections[0]; sec.page_width=Inches(8.5); sec.page_height=Inches(11); sec.top_margin=sec.bottom_margin=Inches(.7); sec.left_margin=sec.right_margin=Inches(.7)
        for name in ['Normal','Title','Heading 1','Heading 2']:
            st=doc.styles[name]; st.font.name='Microsoft YaHei'; st.font.size=Pt(11 if name=='Normal' else 22 if name=='Title' else 15); st.font.color.rgb=RGBColor.from_string('172B3A'); st.element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'),'Microsoft YaHei')
        for border in list(doc.styles['Title'].element.findall('.//' + qn('w:pBdr'))):
            border.getparent().remove(border)
        doc.styles['Title'].font.color.rgb = RGBColor(0, 0, 0)
        doc.add_paragraph(TITLE, 'Title'); doc.add_paragraph('测试编号 WK-BASIC-001'); doc.add_paragraph(INTRO); doc.add_heading('采购清单',1)
        tb=doc.add_table(rows=1, cols=6); tb.style='Table Grid'
        for c,t in zip(tb.rows[0].cells,HEADERS): c.text=t
        repeat=OxmlElement('w:tblHeader'); tb.rows[0]._tr.get_or_add_trPr().append(repeat)
        for row in data_rows():
            for c,t in zip(tb.add_row().cells,row): c.text=str(t)
        for row in tb.rows:
            for c in row.cells:
                for p in c.paragraphs:
                    for run in p.runs: run.font.size=Pt(9)
        doc.add_paragraph('采购总额 2514.00 元'); doc.add_heading('验收与异常处理',1)
        for t in RULES: doc.add_paragraph(t)
        doc.add_page_break(); doc.add_heading('设备巡检记录',1); doc.add_paragraph('设备编号 EQ-003，实测温度23.6 °C，当前状态为待校准。')
        doc.add_picture(str(ROOT/'png/01-equipment-inspection.png'),width=Inches(6.6)); doc.add_paragraph('图1 机房A与控制室的设备连接示意'); doc.add_heading('典型问题',1); doc.add_paragraph(QUESTION)
        doc.core_properties.title=TITLE; doc.core_properties.subject='Synthetic manual parsing fixture'; doc.core_properties.author='Wenyuan synthetic fixtures'; doc.save(doc_path); print('WRITE',doc_path.relative_to(ROOT))
    expected = {'schema_version':1,'synthetic':True,'not_parser_output':True,'test_id':'WK-BASIC-001','title':TITLE,'items':ROWS,'expected_item_count':5,'expected_quantity_total':51,'expected_amount_total':TOTAL,'expected_tolerance_c':0.50,'typical_question':QUESTION,'expected_answer':'采购总额2514.00元，温度传感器验收误差上限0.50 °C。','image':{'id':'WK-IMAGE-001','size':[1600,1050],'ocr_keywords':['设备编号 EQ-003','23.6','0.50','GW-01','24小时'],'visual_relationships':['机房A内有两个机柜和一个温度传感器','机房A通过箭头连接控制室','控制室内标注网关GW-01']},'limitations':['Markdown图片使用相对路径，单文件上传是否处理依赖解析器。','HTML图片为内嵌data URI。','本清单是生成源数据，不是系统解析通过证明。']}
    w('expected/01-basic-formats.json',json.dumps(expected,ensure_ascii=False,indent=2)+'\n')
    assert sum(r['amount'] for r in ROWS)==TOTAL
    assert sum(r['quantity'] for r in ROWS)==51

if __name__=='__main__': main()
