"""Deterministic citation and numeric membership verification for Skill answers."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re

REFERENCE = re.compile(r'\[([KEC][1-9][0-9]*)\]')
NUMBER = re.compile(r'(?<![A-Za-z0-9])[-−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:[.]\d+)?(?:\s*%)?')
IDENTITY = re.compile(r'\b(?:[A-Z]+-[0-9]+|S[0-9]{3,})\b')
DATE = re.compile(r'\d{4}[-/]\d{1,2}[-/]\d{1,2}(?:T[0-9:+.-]+)?|\d{4}年\d{1,2}月\d{1,2}日')
PROFIT_LABELS = {
    '采购成本': 'purchase_cost_site', '头程运费': 'freight_site', '平台佣金': 'referral',
    '配送费': 'fulfillment_fee', '广告预留': 'advertising', '退货预留': 'returns',
    '总成本': 'total_cost', '毛利率': 'margin_pct', '利润': 'profit', '毛利': 'profit',
    '保本价': 'breakeven_price', '目标售价': 'target_price', '目标价': 'target_price',
}
QUOTE_LABELS = {'总价': 'total', '总额': 'total', '单价': 'unit_price',
    '交期': 'lead_time_days', '剩余天数': 'valid_days_left'}
COMPARISON_LABELS = {'总差价': 'total_difference', '差价': 'total_difference',
    '差额': 'total_difference', '节省比例': 'savings_pct'}
REORDER_LABELS = {'计算建议量': 'computed_quantity', '终审数量': 'decision_quantity',
    '采购金额': 'purchase_amount', '在库周转': 'stock_turnover_days',
    '补货时效': 'replenish_lead_days', '数量差异': 'quantity_variance_pct'}
REORDER_BATCH_LABEL = re.compile(
    r'(合同行批次号?|本次批次号?|批次应为|新批次号?|批次号?)\s*(?:为|是|等于)?\s*[：:=|]?\s*('
    + NUMBER.pattern + r')')
HISTORICAL_BATCH = re.compile(r'(?:(?:已有|既有|历史|现有|原有|既往|最大|最近|已交)\s*(?:合同)?|合同)\s*$')
# A number followed by another number in a list enumerates existing batches.
BATCH_LIST = re.compile(r'\s*[、,，]\s*\d')
REORDER_VERDICTS = {'建议通过': 'approve', '建议驳回': 'reject', '需人工判断': 'manual_review'}
REORDER_VERDICT_LABEL = re.compile(r'(不\s*)?(' + '|'.join(REORDER_VERDICTS) + r')')


def decimal_value(text):
    return Decimal(text.replace(',', '').replace('−', '-').rstrip('%').strip())


def bound_amount_issue(actual, expected, field):
    if expected is None or decimal_value(actual).quantize(Decimal('.01'), rounding=ROUND_HALF_UP) != Decimal(str(expected)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP):
        return {'code': 'bound_amount_mismatch', 'value': field, 'expected': str(expected)}
    return None


def financial_issues(answer, steps):
    issues = []
    profit_steps = [step for step in steps.values() if step.get('tool') == 'calc.profit']
    quote_steps = [step for step in steps.values() if step.get('tool') == 'calc.quote_compare']
    table_fields = []
    table_currency = None
    for line in answer.splitlines():
        clean = REFERENCE.sub('', line).replace('**', '').replace('`', '')
        cited = set(REFERENCE.findall(line))
        calculated = {key for key in cited if key.startswith('C')}
        profits = [step for step in profit_steps if not calculated or step['id'] in calculated]
        quotes = [step for step in quote_steps if not calculated or step['id'] in calculated]
        if clean.strip().startswith('|'):
            cells = [cell.strip() for cell in clean.strip().strip('|').split('|')]
            fields = [next((field for label, field in {**COMPARISON_LABELS, **QUOTE_LABELS}.items() if label in cell), None) for cell in cells]
            if any(fields) and not any(NUMBER.search(cell) for cell in cells):
                table_fields = fields
                table_currency = next(iter(re.findall(r'\b(?:USD|CNY|JPY)\b', clean)), None)
            suppliers = re.findall(r'\bS[0-9]{3,}\b', clean)
            if len(suppliers) == 1 and quotes and table_fields:
                rows = [row for step in quotes for row in step['result'].get('outputs', {}).get('ranked', [])
                    if row['supplier_id'] == suppliers[0]]
                for cell, field in zip(cells, table_fields):
                    match = NUMBER.search(cell) if field in QUOTE_LABELS.values() else None
                    if match and not any(bound_amount_issue(match[0], row[field], field) is None for row in rows):
                        issues.append({'code': 'supplier_amount_mismatch', 'value': suppliers[0] + '.' + field})
                currencies = re.findall(r'\b(?:USD|CNY|JPY)\b', clean) or ([table_currency] if table_currency else [])
                if any(currency not in {row['currency'] for row in rows} for currency in currencies):
                    issues.append({'code': 'supplier_currency_mismatch', 'value': suppliers[0]})
            if len(suppliers) == 2 and quotes and table_fields:
                rows = [row for step in quotes for row in step['result'].get('outputs', {}).get('comparisons', [])
                    if row['supplier_id'] == suppliers[0] and row['compared_to'] == suppliers[1]]
                for cell, field in zip(cells, table_fields):
                    match = NUMBER.search(cell) if field in ('total_difference', 'savings_pct') else None
                    if match:
                        amount = match[0]
                        if re.search(r'[-−]\s*(?:USD|CNY|JPY)', cell):
                            amount = '-' + amount.lstrip('-−')
                        if not any(bound_amount_issue(amount, row[field], field) is None for row in rows):
                            issues.append({'code': 'comparison_amount_mismatch', 'value': field})
                currencies = re.findall(r'\b(?:USD|CNY|JPY)\b', clean) or ([table_currency] if table_currency else [])
                if any(currency not in {row['currency'] for row in rows} for currency in currencies):
                    issues.append({'code': 'comparison_currency_mismatch', 'value': suppliers[0]})
        else:
            table_fields = []
            table_currency = None
        # Each field name binds only the immediately following numeric statement.
        for step in profits:
            outputs = step['result'].get('outputs', {})
            for label, field in PROFIT_LABELS.items():
                pattern = re.escape(label) + r'\s*(?:为|是|约为|约|达到|等于)?\s*[：:=]?\s*(' + NUMBER.pattern + r')'
                for match in re.finditer(pattern, clean):
                    prefix = clean[max(0, match.start()-6):match.start()]
                    if field == 'margin_pct' and re.search(r'目标|要求|最低', prefix):
                        continue
                    if field == 'purchase_cost_site' and cited and not calculated:
                        records = [record for key in cited if key in steps and steps[key].get('kind') == 'mcp'
                            for record in steps[key].get('result', {}).get('records', []) if 'purchase_cost' in record]
                        identities = IDENTITY.findall(clean)
                        records = [record for record in records if not identities or record.get('sku') in identities
                            or record.get('record_id') in identities]
                        currencies = re.findall(r'\b(?:USD|CNY|JPY)\b', clean)
                        if not any(bound_amount_issue(match[1], record['purchase_cost'], 'purchase_cost') is None
                                and all(currency == record.get('currency') for currency in currencies) for record in records):
                            issues.append({'code': 'procurement_amount_mismatch', 'value': label})
                        continue
                    issue = bound_amount_issue(match[1], outputs.get(field), field)
                    if issue:
                        issues.append(issue)
                    tail = clean[match.end():match.end()+12]
                    currency = re.match(r'\s*(USD|CNY|JPY|美元|人民币|日元|元)', tail)
                    if currency and field != 'margin_pct':
                        actual = {'美元': 'USD', '人民币': 'CNY', '元': 'CNY', '日元': 'JPY'}.get(currency[1], currency[1])
                        if actual != step['result']['inputs']['site_currency']:
                            issues.append({'code': 'bound_currency_mismatch', 'value': field})
        for clause in re.split(r'[。！？；;\n]', clean):
            suppliers = re.findall(r'\bS[0-9]{3,}\b', clause)
            if not suppliers or not quotes:
                continue
            comparisons = [row for step in quotes for row in step['result'].get('outputs', {}).get('comparisons', [])]
            differences = list(re.finditer(r'(?:总价差|差价|差额|总价高|总价低|贵|便宜|节省比例|节省)\s*(?:为|了|约)?\s*(' + NUMBER.pattern + r')', clause))
            if differences:
                candidates = [row for row in comparisons if len(suppliers) == 2
                    and row['supplier_id'] == suppliers[0] and row['compared_to'] == suppliers[1]]
                def matches_difference(row, difference):
                    amount = decimal_value(difference[1])
                    value = row['savings_pct'] if '%' in difference[1] else row['total_difference']
                    if value is None:
                        return False
                    expected = Decimal(value)
                    if '%' not in difference[1] and re.search(r'总价低|便宜|节省', difference[0]):
                        expected = -expected
                    return amount.quantize(Decimal('.01')) == expected.quantize(Decimal('.01'))
                for difference in differences:
                    if not any(matches_difference(row, difference) for row in candidates):
                        issues.append({'code': 'comparison_amount_mismatch', 'value': difference[1]})
                if any(currency not in {row['currency'] for row in candidates}
                        for currency in re.findall(r'\b(?:USD|CNY|JPY)\b', clause)):
                    issues.append({'code': 'comparison_currency_mismatch', 'value': suppliers[0]})
                continue
            if len(suppliers) != 1:
                continue
            rows = [row for step in quotes for row in step['result'].get('outputs', {}).get('ranked', [])
                if row['supplier_id'] == suppliers[0]]
            for label, field in QUOTE_LABELS.items():
                for match in re.finditer(re.escape(label) + r'\s*(?:为|是|约)?\s*[：:=]?\s*(' + NUMBER.pattern + r')', clause):
                    if not any(bound_amount_issue(match[1], row[field], field) is None for row in rows):
                        issues.append({'code': 'supplier_amount_mismatch', 'value': suppliers[0] + '.' + field})
            currencies = re.findall(r'\b(?:USD|CNY|JPY)\b|美元|人民币|日元', clause)
            expected_currencies = {row['currency'] for row in rows}
            for currency in currencies:
                actual = {'美元': 'USD', '人民币': 'CNY', '日元': 'JPY'}.get(currency, currency)
                if expected_currencies and actual not in expected_currencies:
                    issues.append({'code': 'supplier_currency_mismatch', 'value': suppliers[0]})
    return issues


def reorder_issues(answer, steps):
    calculations = {step['id']: step['result'].get('outputs', {}) for step in steps.values()
        if step.get('tool') == 'calc.reorder_review' and step['result'].get('outputs')}
    issues = []
    latest = next(reversed(calculations.values()), None)
    for line in answer.splitlines():
        cited = [calculations[key] for key in REFERENCE.findall(line) if key in calculations]
        outputs = cited[-1] if cited else latest
        clean = REFERENCE.sub('', line).replace('**', '').replace('`', '')
        actual_verdict = outputs.get('verdict') if outputs else None
        mentions = REORDER_VERDICT_LABEL.findall(clean)
        affirmative = {label for negation, label in mentions if not negation}
        negated = {label for negation, label in mentions if negation}
        for label, verdict in REORDER_VERDICTS.items():
            if outputs is None:
                if label in affirmative:
                    issues.append({'code': 'calculation_missing', 'value': label})
            elif ((actual_verdict != verdict and label in affirmative)
                    or (actual_verdict == 'manual_review' and label in negated
                        and (verdict == 'manual_review' or '需人工判断' not in affirmative))):
                issues.append({'code': 'verdict_mismatch', 'value': label, 'expected': actual_verdict})
        for label, field in REORDER_LABELS.items():
            pattern = (re.escape(label) + r'(?:天数|件数|比例)?\s*(?:为|是|约为|约|等于)?\s*[：:=|]?\s*'
                r'(?:[A-Z]{3}\s*|[¥￥$]\s*)?(' + NUMBER.pattern + r')')
            for match in re.finditer(pattern, clean):
                if outputs is None:
                    issues.append({'code': 'calculation_missing', 'value': field})
                    continue
                source = outputs.get('contract_line', {}) if field == 'purchase_amount' else outputs
                expected = source.get(field)
                issue = bound_amount_issue(match[1], expected, field)
                if issue:
                    issues.append(issue)
        cites_calculation = any(ref.startswith('C') for ref in REFERENCE.findall(line))
        for match in REORDER_BATCH_LABEL.finditer(clean):
            if match[1] in ('批次', '批次号') and HISTORICAL_BATCH.search(clean[:match.start()]):
                continue
            if BATCH_LIST.match(clean, match.end()):
                continue
            # A bare "批次" names the new contract line only beside a calculation reference;
            # elsewhere it describes batches already reported by the contract tool.
            if match[1] == '批次' and not cites_calculation:
                continue
            if outputs is None:
                issues.append({'code': 'calculation_missing', 'value': 'batch_no'})
                continue
            expected = outputs.get('contract_line', {}).get('batch_no')
            if expected is None or '%' in match[2] or decimal_value(match[2]) != Decimal(expected):
                issues.append({'code': 'bound_amount_mismatch', 'value': 'batch_no', 'expected': str(expected)})
    return issues


def numeric_values(value):
    values = set()
    if isinstance(value, dict):
        for key, child in value.items():
            if key in ('sku', 'supplier_id', 'record_id', 'as_of', 'valid_until', 'expires_on', 'formula_version'):
                continue
            values.update(numeric_values(child))
    elif isinstance(value, list):
        for child in value:
            values.update(numeric_values(child))
    elif isinstance(value, (int, float, str)) and not isinstance(value, bool):
        text = IDENTITY.sub('', DATE.sub('', str(value)))
        for match in NUMBER.finditer(text):
            try:
                number = Decimal(match.group().strip().replace(',', '').replace('−', '-').rstrip('%').strip())
                if number.is_finite():
                    values.add(number)
                    if '%' in match.group():
                        values.add(number / 100)
            except InvalidOperation:
                pass
    return values


def verify_answer(answer, trace, references):
    steps = {step['id']: step for step in trace['steps']
        if step['status'] == 'ran' and step.get('kind') in ('mcp', 'calc') and not step.get('truncated')}
    knowledge = {f"K{reference['ref_no']}": reference for reference in references}
    issues = []
    issues.extend(financial_issues(answer, steps))
    if ((trace.get('skill') or {}).get('name') == 'reorder-final-review'
            or any(step.get('tool') == 'calc.reorder_review' for step in trace['steps'])):
        issues.extend(reorder_issues(answer, steps))
    profit = next((step['result'] for step in reversed(list(steps.values()))
        if step.get('tool') == 'calc.profit'), None)
    if profit:
        labels = {'采购成本': 'purchase_cost_site', '头程运费': 'freight_site',
            '平台佣金': 'referral', '配送费': 'fulfillment_fee', '广告预留': 'advertising',
            '退货预留': 'returns', '总成本': 'total_cost', '利润': 'profit', '毛利率': 'margin_pct'}
        site_currency = profit['inputs']['site_currency']
        table_currency = None
        for line in answer.splitlines():
            if not line.strip().startswith('|'):
                continue
            cells = [cell.strip().replace('**', '') for cell in line.strip().strip('|').split('|')]
            if len(cells) < 2:
                continue
            if cells[0] in ('项目', '成本项目'):
                table_currency = next((currency for currency in ('USD','CNY','JPY') if currency in line), None)
            field = next((key for key in profit['outputs'] if any(
                re.search(r'(?<![a-z_])' + re.escape(key) + r'(?![a-z_])', cell) for cell in cells[:2])), None)
            field = field or labels.get(cells[0])
            if field is None or field not in profit['outputs'] or profit['outputs'][field] is None:
                continue
            amount_index = next((index for index, cell in enumerate(cells[1:], 1) if NUMBER.search(cell)), None)
            if amount_index is None:
                continue
            match = NUMBER.search(cells[amount_index])
            actual = Decimal(match[0].replace(',', '').replace('−', '-').rstrip('%').strip())
            expected = Decimal(profit['outputs'][field])
            if actual.quantize(Decimal('.01')) != expected.quantize(Decimal('.01')):
                issues.append({'code': 'component_amount_mismatch', 'value': field, 'expected': str(expected)})
            currencies = [cells[amount_index]]
            if len(cells) > amount_index + 1 and cells[amount_index+1].strip() in ('USD','CNY','JPY','%','kg'):
                currencies.append(cells[amount_index+1])
            currency = next((currency for currency in ('USD','CNY','JPY') if any(currency in cell for cell in currencies)), table_currency)
            if field != 'freight' and field != 'margin_pct' and currency and currency != site_currency:
                issues.append({'code': 'component_currency_mismatch', 'value': field, 'expected': site_currency})
    for key in REFERENCE.findall(answer):
        if key not in steps and key not in knowledge:
            issues.append({'code': 'unknown_reference', 'value': key})
    for token in re.findall(r'\[[BKEC](?![A-Za-z_])[^\]\r\n]*\]', answer):
        if not re.fullmatch(r'\[[KEC][1-9][0-9]*\]', token):
            issues.append({'code': 'invalid_reference_syntax', 'value': token})
    for match in re.finditer(r'[“「"]([^”」"]+)[”」"]\s*\[(K[1-9][0-9]*)\]', answer):
        reference = knowledge.get(match[2])
        if reference and match[1] not in reference['actual_text']:
            issues.append({'code': 'quote_not_in_source', 'value': match[2]})
    values = numeric_values(trace.get('inputs', {}))
    for step in steps.values():
        values.update(numeric_values(step.get('result', {})))
    for reference in references:
        values.update(numeric_values(reference.get('actual_text', '')))
    quantized = {number.quantize(Decimal('.01'), rounding=ROUND_HALF_UP) for number in values}
    ratios = {number.quantize(Decimal('.0001'), rounding=ROUND_HALF_UP) for number in values}
    scrubbed = REFERENCE.sub('', answer)
    scrubbed = DATE.sub('', scrubbed)
    scrubbed = re.sub(r'(?<!\d)\d{1,2}:\d{2}(?::\d{2})?|[+−-]\d{2}:\d{2}', '', scrubbed)
    identities = IDENTITY.findall(scrubbed)
    erp_text = str([step.get('result', {}) for step in steps.values() if step.get('kind') == 'mcp'])
    for identity in identities:
        if identity not in erp_text:
            issues.append({'code': 'unknown_record', 'value': identity})
    scrubbed = IDENTITY.sub('', scrubbed)
    for match in NUMBER.finditer(scrubbed):
        text = match.group().strip()
        following = scrubbed[match.end():match.end()+6]
        preceding = scrubbed[max(0,match.start()-5):match.start()]
        required = '.' in text or '%' in text or len(text.replace(',', '').lstrip('-−')) >= 3 or bool(
            re.match(r'\s*(USD|CNY|kg|cm|天|件|美元|元)', following, re.I) or re.search(r'[$¥￥]|USD|CNY', preceding))
        if not required:
            continue
        number = Decimal(text.replace(',', '').replace('−','-').rstrip('%').strip())
        valid = number.quantize(Decimal('.01'), rounding=ROUND_HALF_UP) in quantized
        if '%' in text:
            valid = valid or (number/100).quantize(Decimal('.0001'), rounding=ROUND_HALF_UP) in ratios
        if not valid:
            issues.append({'code': 'unmatched_number', 'value': text})
    return issues


def remove_unverified_sentences(answer, trace, references):
    # A Markdown line is atomic so removing text cannot split emphasis or detach
    # trailing citations from the claim they originally supported.
    lines = answer.splitlines(keepends=True)
    retained = []
    removed = 0
    table_header = []
    for line in lines:
        if line.lstrip().startswith('|'):
            if len(table_header) < 2:
                table_header.append(line)
                candidate = line
            else:
                candidate = ''.join(table_header) + line
        else:
            table_header = []
            candidate = line
        content = REFERENCE.sub('', line).strip(' \t\r\n*_`#-。！？.,，；;')
        if (not content and line.strip()) or verify_answer(candidate, trace, references):
            removed += 1
            continue
        retained.append(line)
    cleaned = []
    index = 0
    while index < len(retained):
        if retained[index].lstrip().startswith('|'):
            end = index + 1
            while end < len(retained) and retained[end].lstrip().startswith('|'):
                end += 1
            table = retained[index:end]
            if len(table) > 2:
                cleaned.extend(table)
            index = end
        else:
            cleaned.append(retained[index])
            index += 1
    # Remove headings with no retained body before the next heading.
    def heading(line):
        return bool(re.match(r'^\s*#{1,6}\s|^\s*\*\*[^*]+\*\*\s*$', line))
    for index in range(len(cleaned) - 1, -1, -1):
        if not heading(cleaned[index]):
            continue
        following = next((line for line in cleaned[index + 1:] if line.strip()), None)
        if following is None or heading(following):
            cleaned.pop(index)
    number = 0
    for index, line in enumerate(cleaned):
        if re.match(r'^\s*[0-9]+[.]\s', line):
            number += 1
            cleaned[index] = re.sub(r'^(\s*)[0-9]+([.]\s)', lambda match: match[1] + str(number) + match[2], line)
        elif line.strip():
            number = 0
    return ''.join(cleaned).rstrip() + chr(10) + '部分内容未通过来源与数字核对，已省略，请核对来源后补充。', removed
