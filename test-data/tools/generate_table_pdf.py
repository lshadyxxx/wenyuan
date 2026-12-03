"""Generate a synthetic text-layer PDF for manual table parsing checks.

Requires ReportLab; uses the existing installation without changing project deps.
Run from any directory: python test-data/tools/generate_table_pdf.py
Use --font PATH to select a Chinese-capable TrueType font on other machines.
The expected JSON contains source data, not results returned by a parser.
"""
from __future__ import annotations

import argparse
import json
from decimal import Decimal
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate, Frame, LongTable, PageBreak, PageTemplate, Paragraph, Spacer,
    Table, TableStyle,
)

ROOT = Path(__file__).resolve().parents[1]
PAGE_W, PAGE_H = A4
WIDTH = PAGE_W - 84
INK = colors.HexColor('#172B3A')
ACCENT = colors.HexColor('#245E75')
GRID = colors.HexColor('#B6C3CC')
PALE = colors.HexColor('#EFF4F7')


def money(value):
    return f'{Decimal(str(value)):,.2f}'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--font', type=Path, default=Path('C:/Windows/Fonts/simhei.ttf'))
    parser.add_argument('--output', type=Path, default=ROOT / 'pdf/01-table-parsing-text.pdf')
    parser.add_argument('--expected', type=Path, default=ROOT / 'expected/01-table-parsing-text.json')
    args = parser.parse_args()
    if not args.font.is_file():
        parser.error('Chinese font missing; supply --font with a Chinese-capable TrueType font.')
    pdfmetrics.registerFont(TTFont('FixtureCN', str(args.font)))
    styles = {
        'title': ParagraphStyle('Title', fontName='FixtureCN', fontSize=22, leading=30, textColor=INK, spaceAfter=12, wordWrap='CJK'),
        'h2': ParagraphStyle('Heading', fontName='FixtureCN', fontSize=14, leading=21, textColor=ACCENT, spaceBefore=5, spaceAfter=9, wordWrap='CJK'),
        'body': ParagraphStyle('Body', fontName='FixtureCN', fontSize=10, leading=16, textColor=INK, spaceAfter=10, wordWrap='CJK'),
        'small': ParagraphStyle('Small', fontName='FixtureCN', fontSize=9, leading=14, textColor=INK, spaceAfter=7, wordWrap='CJK'),
        'cell': ParagraphStyle('Cell', fontName='FixtureCN', fontSize=9.2, leading=13.5, textColor=INK, wordWrap='CJK'),
        'head': ParagraphStyle('Head', fontName='FixtureCN', fontSize=9.2, leading=13.5, textColor=colors.white, wordWrap='CJK'),
    }
    def p(text, style='body'):
        return Paragraph(escape(str(text)).replace(chr(10), '<br/>'), styles[style])

    def make_table(raw, widths, headers=1, spans=(), row_heights=None, border=True, total=False, long=False):
        data = [[p(value, 'head' if r < headers else 'cell') for value in row] for r, row in enumerate(raw)]
        cls = LongTable if long else Table
        t = cls(data, colWidths=widths, rowHeights=row_heights, repeatRows=headers, hAlign='LEFT', splitByRow=1)
        commands = [
            ('BACKGROUND', (0, 0), (-1, headers - 1), ACCENT),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('LEFTPADDING', (0, 0), (-1, -1), 7),
            ('RIGHTPADDING', (0, 0), (-1, -1), 7),
            ('TOPPADDING', (0, 0), (-1, -1), 7),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 7),
        ]
        if long:
            commands += [('TOPPADDING', (0, 0), (-1, -1), 4), ('BOTTOMPADDING', (0, 0), (-1, -1), 4)]
        if border:
            commands.append(('GRID', (0, 0), (-1, -1), 0.45, GRID))
        else:
            commands += [('LINEBELOW', (0, headers - 1), (-1, headers - 1), 0.7, ACCENT), ('LINEBELOW', (0, len(raw) - 1), (-1, len(raw) - 1), 0.7, GRID)]
        for r in range(headers, len(raw)):
            if (r - headers) % 2 == 1:
                commands.append(('BACKGROUND', (0, r), (-1, r), PALE))
        if total:
            commands += [('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#DFEBEF')), ('LINEABOVE', (0, -1), (-1, -1), 0.8, ACCENT)]
        for start, end in spans:
            commands.append(('SPAN', start, end))
        t.setStyle(TableStyle(commands))
        return t

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setTitle('表格解析测试样本 - 文本型 PDF')
        canvas.setAuthor('wenyuan synthetic test data')
        canvas.setSubject('Synthetic tables for manual PDF parser checks; no real business data')
        canvas.setFont('FixtureCN', 8)
        canvas.setFillColor(ACCENT)
        canvas.drawString(42, PAGE_H - 26, 'wenyuan  /  表格解析测试  /  文本型 PDF')
        canvas.setStrokeColor(GRID)
        canvas.setLineWidth(0.5)
        canvas.line(42, 38, PAGE_W - 42, 38)
        canvas.setFillColor(INK)
        canvas.drawString(42, 25, '测试编号：WK-TABLE-001  |  全部数据为虚构')
        canvas.drawRightString(PAGE_W - 42, 25, f'第 {doc.page} 页')
        canvas.restoreState()

    expected = {
        'fixture_id': 'WK-TABLE-001',
        'pdf': args.output.name,
        'document_type': 'text-layer PDF with vector table rules; no page raster images',
        'expected_page_count': 5,
        'synthetic': True,
        'notes': ['Expected data describes the authored source, not an observed parser result.', 'Merged headers may be emitted as HTML or another equivalent structured representation.', 'A blank cell is distinct from zero and from the literal N/A.'],
        'tables': [],
    }
    story = [p('表格解析测试样本', 'title'), p('WK-TABLE-001 · 文本型 PDF · 合成业务数据', 'small'), p('本文件用于观察解析器对表格结构、数字、单位和跨页连续性的还原情况。正文与表格均为可选择文字，未将页面转换为图片；不需要先做 OCR 才能读取文字。'), p('T01  普通网格表：采购明细', 'h2')]
    purchases = [
        ('A001', '工业温度传感器', 12, '台', '1280.50'),
        ('A002', '数据采集网关', 3, '台', '2480.00'),
        ('A003', '屏蔽信号线', 150, '米', '8.60'),
        ('A004', '安装支架', 24, '套', '35.00'),
        ('A005', '备用电源', 2, '台', '680.00'),
    ]
    total = sum((Decimal(price) * qty for _, _, qty, _, price in purchases), Decimal('0'))
    raw = [['编号', '物料名称', '数量', '单位', '含税单价（元）', '含税金额（元）']]
    purchase_rows = []
    for code, name, qty, unit, price in purchases:
        amount = Decimal(price) * qty
        raw.append([code, name, str(qty), unit, money(price), money(amount)])
        purchase_rows.append(dict(code=code, name=name, quantity=qty, unit=unit, unit_price=price, amount=f'{amount:.2f}'))
    raw.append(['合计', '', '', '', '', money(total)])
    story += [make_table(raw, [45, 155, 45, 36, 110, WIDTH - 391], spans=[((0, 6), (4, 6))], total=True), Spacer(1, 15), p('金额口径：人民币含税金额，税率为 13%。数量的单位需要随所在行保留，不能把“米”与“台”混为同一种数量。', 'small'), p('采购说明', 'h2'), p('该批物料用于虚构的设备状态采集项目。传感器与网关分别安装；备用电源不与传感器数量一一对应。表格后的这一段是说明文字，不应成为新增物料行。'), PageBreak()]
    expected['tables'].append(dict(id='T01', page=1, name='采购明细', data_row_count=5, rows=purchase_rows, total_amount=f'{total:.2f}', currency='CNY', tax_rate='13%', merged_total_label_columns=[0, 4]))

    story += [p('合并单元格与多级表头', 'title'), p('T02  区域销售汇总：两级列标题', 'h2'), p('单位：元。第一季度包含一月至三月，第二季度包含四月至六月；末列为半年度合计。', 'small')]
    sales = [('华东', [120000, 135500, 142000, 150000, 160500, 170000]), ('华南', [98000, 101000, 105500, 110000, 115000, 120500]), ('华北', [76000, 80500, 82000, 86000, 90000, 95000])]
    monthly_totals = [sum(values[i] for _, values in sales) for i in range(6)]
    raw = [['区域', '2026年第一季度', '', '', '2026年第二季度', '', '', '半年度\n合计'], ['', '一月', '二月', '三月', '四月', '五月', '六月', '']]
    raw.extend([[region, *[f'{v:,}' for v in values], f'{sum(values):,}'] for region, values in sales])
    raw.append(['合计', *[f'{v:,}' for v in monthly_totals], f'{sum(monthly_totals):,}'])
    story += [make_table(raw, [46, 66, 66, 66, 66, 66, 66, WIDTH - 442], headers=2, spans=[((0, 0), (0, 1)), ((1, 0), (3, 0)), ((4, 0), (6, 0)), ((7, 0), (7, 1))], total=True), Spacer(1, 15), p('T03  设备巡检：首列纵向合并', 'h2')]
    raw = [['位置', '设备名称', '资产编号', '检查结果', '处理说明'], ['机房A', 'UPS 电源', 'EQ-001', '正常', '自检通过，无需处理'], ['', '机柜温控器', 'EQ-002', '待复查', '读数偏高，安排复测'], ['', '门禁控制器', 'EQ-003', '正常', '开关门事件记录完整'], ['机房B', '交换机', 'EQ-004', '正常', '端口与风扇状态正常'], ['', '漏水检测器', 'EQ-005', '已处理', '更换探头后复测通过']]
    story += [make_table(raw, [64, 115, 76, 71, WIDTH - 326], spans=[((0, 1), (0, 3)), ((0, 4), (0, 5))]), Spacer(1, 9), p('巡检说明：纵向合并表示所属位置相同，不表示设备名称或处理说明也相同。', 'small'), PageBreak()]
    expected['tables'].append(dict(id='T02', page=2, name='区域销售汇总', data_row_count=3, header_groups={'2026年第一季度': ['一月', '二月', '三月'], '2026年第二季度': ['四月', '五月', '六月']}, rows=[dict(region=region, monthly_amounts=values, half_year_total=sum(values)) for region, values in sales], monthly_totals=monthly_totals, grand_total=sum(monthly_totals), currency='CNY'))
    expected['tables'].append(dict(id='T03', page=2, name='设备巡检', data_row_count=5, inherited_location_by_asset={'EQ-001': '机房A', 'EQ-002': '机房A', 'EQ-003': '机房A', 'EQ-004': '机房B', 'EQ-005': '机房B'}, result_by_asset={'EQ-001': '正常', 'EQ-002': '待复查', 'EQ-003': '正常', 'EQ-004': '正常', 'EQ-005': '已处理'}))

    story += [p('单元格换行与稀疏表格', 'title'), p('T04  技术参数：长文本和特殊数值', 'h2'), p('同一单元格可能包含多行文字；空白、0 与 N/A 分别表示不同含义。', 'small')]
    raw = [['项目', '值／范围', '单位', '说明'], ['运行温度', '-20 至 60', '℃', '环境温度范围。\n负号属于数值，不是列表符号。'], ['尺寸', '125 × 80 × 35', 'mm', '顺序为长 × 宽 × 高。\n乘号应保留，不能合并为一个整数。'], ['误差上限', '≤ 0.50', '%', '比较符号与小数精度均需保留。\n0.50 不应被误读为 50。'], ['备用通道', '0', '路', '数值 0 表示没有备用通道，并非缺失。'], ['维护日期', '', '', '尚未排期，日期值留空。'], ['外接电池', 'N/A', '', '该型号不适用，不等同于数值 0。']]
    story += [make_table(raw, [78, 135, 45, WIDTH - 258]), Spacer(1, 17), p('T05  无竖线表：服务指标', 'h2'), p('只有表头下方和表尾的横线，依靠列对齐表达结构。', 'small')]
    metrics = [['指标', '目标值', '实测值', '结论'], ['在线率', '≥ 99.50%', '99.82%', '达标'], ['平均响应时间', '≤ 200 ms', '186 ms', '达标'], ['故障恢复时间', '≤ 30 min', '28 min', '达标'], ['缺失样本数', '0', '0', '达标']]
    # No row shading: this case relies on whitespace and horizontal rules.
    sparse = make_table(metrics, [155, 130, 130, WIDTH - 415], border=False)
    sparse.setStyle(TableStyle([('BACKGROUND', (0, 1), (-1, -1), colors.white)]))
    story += [sparse, Spacer(1, 10), p('上下文说明：服务指标统计窗口为 2026-10-01 至 2026-10-07。该日期范围属于表格上下文，不是额外的一行指标。', 'small'), PageBreak()]
    expected['tables'].append(dict(id='T04', page=3, name='技术参数', data_row_count=6, values={'运行温度': '-20 至 60', '尺寸': '125 × 80 × 35', '误差上限': '≤ 0.50', '备用通道': '0', '维护日期': None, '外接电池': 'N/A'}, blank_is_distinct_from_zero_and_na=True))
    expected['tables'].append(dict(id='T05', page=3, name='服务指标', data_row_count=4, rows=metrics[1:], context_window=['2026-10-01', '2026-10-07'], vertical_rules=False))

    story += [p('跨页长表', 'title'), p('T06  仓储入库明细', 'h2'), p('本表连续包含 44 条记录，跨两页显示，后续页面重复表头。记录编号连续，数量和金额应与原行保持对应。', 'small')]
    raw = [['T06 仓储入库明细（连续 44 行）', '', '', '', '', '', ''], ['序号', '记录编号', '日期', '仓库', '入库数量', '单价（元）', '金额（元）']]
    inventory = []
    for i in range(1, 45):
        qty = 10 + i % 7
        price = Decimal('18.50') + Decimal(i % 5) * Decimal('2.25')
        amount = qty * price
        row = dict(sequence=i, record_id=f'IN-2026-{i:03}', date=f'2026-10-{1 + (i - 1) % 22:02}', warehouse='北仓' if i % 2 else '南仓', quantity=qty, unit_price=f'{price:.2f}', amount=f'{amount:.2f}')
        inventory.append(row)
        raw.append([str(i), row['record_id'], row['date'], row['warehouse'], str(qty), money(price), money(amount)])
    inventory_qty = sum(row['quantity'] for row in inventory)
    inventory_amount = sum((Decimal(row['amount']) for row in inventory), Decimal('0'))
    long_table = make_table(raw, [31, 84, 75, 46, 66, 92, WIDTH - 394], headers=2, spans=[((0, 0), (6, 0))], row_heights=[27, 29] + [23.5] * 44, long=True)
    story += [long_table, Spacer(1, 11), p(f'本表汇总：44 条记录；入库数量合计 {inventory_qty}；金额合计 {money(inventory_amount)} 元。', 'small'), p('文档结束。本页页脚、重复表头和上述汇总说明均不应被当作新的入库记录。', 'small')]
    expected['tables'].append(dict(id='T06', pages=[4, 5], name='仓储入库明细', data_row_count=44, repeated_header_rows=2, rows=inventory, total_quantity=inventory_qty, total_amount=f'{inventory_amount:.2f}', currency='CNY'))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.expected.parent.mkdir(parents=True, exist_ok=True)
    doc = BaseDocTemplate(str(args.output), pagesize=A4, leftMargin=42, rightMargin=42, topMargin=48, bottomMargin=49, pageCompression=1, invariant=1)
    frame = Frame(42, 49, WIDTH, PAGE_H - 97, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0, id='body')
    doc.addPageTemplates(PageTemplate(id='all', frames=[frame], onPage=footer))
    doc.build(story)
    args.expected.write_text(json.dumps(expected, ensure_ascii=False, indent=2) + chr(10), encoding='utf-8')
    print(json.dumps({'pdf': str(args.output), 'expected': str(args.expected), 'tables': len(expected['tables']), 'T01_total': f'{total:.2f}', 'T06_rows': len(inventory), 'T06_total_quantity': inventory_qty, 'T06_total_amount': f'{inventory_amount:.2f}'}, ensure_ascii=False))


if __name__ == '__main__':
    main()