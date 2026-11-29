"""Read-only, bounded table structure inspection without pandas or extension guessing."""
import csv
import datetime as dt
import hashlib
import io
import json
import math
import os
from pathlib import PurePosixPath
import zipfile

from jsonschema import Draft202012Validator
from .file_scope import source_file, regular_file, relative_parts, fingerprint
from .registry import ToolError

MAX_FILE = 32 * 1024 * 1024
MAX_EXPANDED = 128 * 1024 * 1024
INPUT = {'type': 'object', 'properties': {
    'path': {'type': 'string', 'minLength': 1, 'maxLength': 2048},
    'sheet': {'type': 'string', 'minLength': 1, 'maxLength': 200},
    'header_row': {'type': 'integer', 'minimum': 1, 'maximum': 1048576},
    'sample_rows': {'type': 'integer', 'minimum': 5, 'maximum': 200, 'default': 100},
    'preview_rows': {'type': 'integer', 'minimum': 0, 'maximum': 10, 'default': 3},
    'column_offset': {'type': 'integer', 'minimum': 0, 'maximum': 16383, 'default': 0},
    'max_columns': {'type': 'integer', 'minimum': 1, 'maximum': 200, 'default': 80}},
    'required': ['path'], 'additionalProperties': False}
OUTPUT = {'type': 'object', 'properties': {'source': {'type': 'object'}, 'workbook': {'type': 'object'},
    'warnings': {'type': 'array', 'items': {'type': 'string'}}}, 'required': ['source', 'workbook', 'warnings']}


def normalize(arguments):
    if not isinstance(arguments, dict) or not Draft202012Validator(INPUT).is_valid(arguments):
        raise ToolError('invalid_input', '表结构工具需要 path，可选 sheet、header_row、sample_rows、preview_rows、column_offset、max_columns。')
    virtual_parts(arguments['path'])
    return {'sample_rows': 100, 'preview_rows': 3, 'column_offset': 0, 'max_columns': 80, **arguments}


def virtual_parts(path):
    for prefix in ('/workspace/', '/account-cache/', '/account-files/', '/account-prompts/'):
        if path.startswith(prefix):
            return prefix[:-1], relative_parts(path[len(prefix):])
    return '/workspace', relative_parts(path)


def letter(index):
    result = ''
    while index:
        index, remainder = divmod(index - 1, 26);result = chr(65 + remainder) + result
    return result


def scalar(value):
    if isinstance(value, (dt.datetime, dt.date, dt.time)):return value.isoformat()
    if isinstance(value, dt.timedelta):return value.total_seconds()
    if isinstance(value, float) and not math.isfinite(value):return str(value)
    if isinstance(value, str):return value[:200] + ('…' if len(value) > 200 else '')
    return value


def kind(value):
    if value is None or value == '':return 'empty'
    if isinstance(value, bool):return 'boolean'
    if isinstance(value, dt.datetime):return 'datetime'
    if isinstance(value, dt.date):return 'date'
    if isinstance(value, dt.time):return 'time'
    if isinstance(value, dt.timedelta):return 'duration_seconds'
    if isinstance(value, (int, float)):return 'number'
    return 'string'


def summarize(name, rows, dimensions, arguments, *, merges=None, visibility='visible'):
    start = arguments['column_offset'];width = min(arguments['max_columns'], max(0, dimensions['last_column'] - start))
    candidates = []
    for number, row in rows[:20]:
        cells = [v for v in row if kind(v) != 'empty']
        if cells:
            # Suggest, never silently declare a title/multi-row header definitive.
            score = len(cells) * (1 + sum(isinstance(v, str) for v in cells) / len(cells))
            candidates.append((score, number, row))
    candidates.sort(key=lambda item: (-item[0], item[1]))
    if candidates:
        widest = max(sum(kind(v) != 'empty' for v in row) for _, _, row in candidates)
        # A header can omit optional columns that contain scratch values below.
        # Prefer the first substantial text row over denser all-text data rows.
        labels = [item for item in candidates if (cells := [v for v in item[2] if kind(v) != 'empty'])
            and len(cells) >= max(2, widest / 2) and sum(isinstance(v, str) for v in cells) / len(cells) >= .8]
        if labels:
            first = min(labels, key=lambda item: item[1])
            candidates.remove(first);candidates.insert(0, first)
    header_row = arguments.get('header_row', candidates[0][1] if candidates else None)
    header = next((row for number, row in rows if number == header_row), [])
    if 'header_row' in arguments and not header:
        raise ToolError('header_not_sampled', '指定表头不在当前有效区域的前 sample_rows 行内，请增大 sample_rows 或先查看候选行。', 1)
    values = [(number, row) for number, row in rows if header_row is None or number > header_row]
    columns = []
    warnings = []
    for index in range(width):
        cell = header[index] if index < len(header) else None
        samples = [row[index] if index < len(row) else None for _, row in values]
        types = sorted({kind(v) for v in samples})
        examples = []
        for v in samples:
            if kind(v) != 'empty' and scalar(v) not in examples:examples.append(scalar(v))
            if len(examples) == 2:break
        columns.append({'column': letter(start + index + 1), 'index': start + index + 1,
            'header': scalar(cell), 'sample_types': types, 'examples': examples})
        if any(isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) >= 10**15 for v in samples):
            warnings.append('存在至少15位的数值单元格；编号可能已经受到Excel数值精度影响，工具不补造丢失位数。')
    labels = [v['header'] for v in columns if v['header'] not in (None, '')]
    if len(labels) != len({str(v) for v in labels}):warnings.append('表头有重复名称；请使用列字母定位，不能直接按名称覆盖。')
    if 'header_row' not in arguments:warnings.append('表头为自动候选；请结合预览核对标题行、多行表头和汇总行，需要时指定header_row。')
    result = {'name': name, 'visibility': visibility, 'dimensions': dimensions,
        'header_row': header_row, 'header_confirmed': 'header_row' in arguments,
        'header_candidates': [{'row_number': n, 'values': [scalar(v) for v in row]} for _, n, row in candidates[:3]],
        'columns': columns, 'column_offset': start, 'columns_truncated': start + width < dimensions['last_column'] or start > 0,
        'sampled_rows': len(rows), 'type_scope': 'sample_only',
        'preview_rows': [{'row_number': n, 'values': [scalar(v) for v in row]} for n, row in values[:arguments['preview_rows']]],
        'leading_rows': [{'row_number': n, 'values': [scalar(v) for v in row]} for n, row in rows[:3]],
        'merged_ranges': merges[:100] if merges is not None else None,
        'merged_ranges_truncated': len(merges) > 100 if merges is not None else False,
        'warnings': list(dict.fromkeys(warnings)), 'output_truncated': False}
    # Six sheets remain below the CLI's 256KiB output limit, even for long text.
    def size():return len(json.dumps(result, ensure_ascii=False).encode())
    if size() > 24000:
        result['output_truncated'] = True
        for column in columns:column.pop('examples', None)
        while size() > 24000 and result['preview_rows']:result['preview_rows'].pop()
        while size() > 24000 and result['header_candidates']:result['header_candidates'].pop()
        while size() > 24000 and result['leading_rows']:result['leading_rows'].pop()
        while size() > 24000 and columns:
            columns.pop();result['columns_truncated'] = True
    return result


def file_format(stream):
    stream.seek(0);head = stream.read(8);stream.seek(0)
    if head.startswith(b'PK'):
        with zipfile.ZipFile(stream) as archive:
            entries = archive.infolist()
            if len(entries) > 20000 or sum(e.file_size for e in entries) > MAX_EXPANDED or any(e.flag_bits & 1 for e in entries):
                raise ToolError('workbook_limit', '压缩表格展开过大或被加密，未继续解析。', 1)
            names = {e.filename for e in entries}
            if 'xl/workbook.xml' in names:return 'xlsx'
            if 'xl/workbook.bin' in names:return 'xlsb'
            if 'content.xml' in names and 'mimetype' in names:
                if archive.read('mimetype') == b'application/vnd.oasis.opendocument.spreadsheet':return 'ods'
        raise ToolError('unsupported_table', '这个ZIP文件不是受支持的Excel或ODS表格。', 1)
    if head.startswith(b'\xd0\xcf\x11\xe0'):return 'xls'
    return 'delimited_text'


def inspect_binary(stream, arguments, detected):
    from python_calamine import CalamineWorkbook
    stream.seek(0)
    with CalamineWorkbook.from_filelike(stream) as book:
        names = book.sheet_names
        chosen = [arguments['sheet']] if 'sheet' in arguments else names[:6]
        if any(name not in names for name in chosen):raise ToolError('sheet_not_found', '指定工作表不存在，请使用概览实际返回的名称。', 1)
        metadata = {m.name: m for m in book.sheets_metadata}
        results = []
        for name in chosen:
            if str(metadata[name].typ).rsplit('.', 1)[-1] not in ('WorkSheet', 'DialogSheet'):
                results.append({'name': name, 'type': str(metadata[name].typ), 'skipped': True});continue
            sheet = book.get_sheet_by_name(name)
            first = sheet.start;last = sheet.end
            if last and (last[0] > 1048575 or last[1] > 16383):raise ToolError('workbook_limit', '表格有效范围超过Excel标准上限。', 1)
            row_start, col_start = first or (0, 0)
            left = arguments['column_offset'];right = left + arguments['max_columns']
            rows = []
            # to_python defaults to the used range; restore absolute row/column coordinates.
            for offset, cells in enumerate(sheet.to_python(nrows=arguments['sample_rows'])):
                visible = [cells[i-col_start] if col_start <= i < col_start + len(cells) else None for i in range(left, min(right, (last[1]+1) if last else 0))]
                rows.append((row_start + offset + 1, visible))
            merged = sheet.merged_cell_ranges
            merged = [letter(a[1]+1)+str(a[0]+1)+':'+letter(b[1]+1)+str(b[0]+1) for a, b in merged] if merged is not None else None
            dimensions = {'first_row': row_start+1 if first else None, 'first_column': col_start+1 if first else None,
                'last_row': last[0]+1 if last else 0, 'last_column': last[1]+1 if last else 0,
                'used_rows': sheet.height, 'used_columns': sheet.width, 'basis': 'parser_used_range', 'exact_business_row_count': False}
            results.append(summarize(name, rows, dimensions, arguments, merges=merged, visibility=str(metadata[name].visible).rsplit('.', 1)[-1]))
        return {'sheet_count': len(names), 'sheet_names': [v[:200] for v in names[:100]], 'sheet_names_truncated': len(names) > 100,
            'sheets': results, 'sheets_truncated': len(chosen) < len(names), 'parser': 'python-calamine',
            'formula_policy': '读取已保存的单元格值，不执行宏、外链或公式计算；类型和样例只来自抽样，不能代表全表统计。'}


def inspect_csv(stream, arguments):
    stream.seek(0);raw = stream.read(MAX_FILE+1)
    if len(raw) > MAX_FILE:raise ToolError('file_size', '查看表结构的文件上限为32MiB。', 1)
    text = None;encoding = None
    for candidate in (['utf-16'] if raw.startswith((b'\xff\xfe', b'\xfe\xff')) else ['utf-8-sig', 'gb18030']):
        try:text = raw.decode(candidate);encoding = candidate;break
        except UnicodeError:pass
    if text is None or '\0' in text or text.lstrip().startswith(('<', '{', '[')):
        raise ToolError('unsupported_table', '无法识别为Excel或CSV/TSV文本；HTML伪装的XLS和损坏/加密文件不在本工具支持范围内。', 1)
    suffix = PurePosixPath(arguments['path']).suffix.lower()
    try:delimiter = csv.Sniffer().sniff(text[:65536], delimiters=',\t;|').delimiter
    except csv.Error:
        if suffix not in ('.csv', '.tsv', '.txt'):raise ToolError('unsupported_table', '文本没有可识别的表格分隔符。', 1) from None
        delimiter = '\t' if suffix == '.tsv' else ','
    rows = [];width = total = 0;complete = True
    csv.field_size_limit(1024*1024)
    for total, cells in enumerate(csv.reader(io.StringIO(text, newline=''), delimiter=delimiter, strict=True), 1):
        if total > 1000000:total = 1000000;complete = False;break
        width = max(width, len(cells))
        if len(rows) < arguments['sample_rows']:
            left = arguments['column_offset'];rows.append((total, cells[left:left+arguments['max_columns']]))
    if 'sheet' in arguments and arguments['sheet'] != 'CSV':raise ToolError('sheet_not_found', 'CSV/TSV只有一个名为CSV的逻辑工作表。', 1)
    dimensions = {'first_row': 1 if total else None, 'first_column': 1 if width else None,
        'last_row': total, 'last_column': width, 'basis': 'csv_record_count', 'scan_complete': complete, 'exact_business_row_count': False}
    return {'sheet_count': 1, 'sheet_names': ['CSV'], 'sheets_truncated': False, 'sheet_names_truncated': False,
        'sheets': [summarize('CSV', rows, dimensions, arguments)], 'parser': 'python.csv',
        'encoding': encoding, 'delimiter': delimiter, 'formula_policy': 'CSV单元格保留文本及前导零，不执行以=开头的内容；字段类型不做强制转换。'}


def inspect(arguments, context):
    arguments = normalize(arguments)
    alias, parts = virtual_parts(arguments['path'])
    root = context.get('inspection_roots', {}).get(alias)
    if not isinstance(root, str):raise ToolError('path_denied', '此目录不在当前账号有权读取的资料范围内。', 1)
    try:
        with source_file(root, '/'.join(parts)) as descriptor:
            before = regular_file(descriptor)
            if not 0 < before.st_size <= MAX_FILE:raise ToolError('file_size', '查看表结构的文件须为1字节至32MiB。', 1)
            with os.fdopen(os.dup(descriptor), 'rb') as stream:
                digest = hashlib.file_digest(stream, 'sha256').hexdigest();stream.seek(0)
                detected = file_format(stream)
                workbook = inspect_csv(stream, arguments) if detected == 'delimited_text' else inspect_binary(stream, arguments, detected)
            if fingerprint(regular_file(descriptor)) != fingerprint(before):raise ToolError('file_changed', '解析时文件发生变化，请用同一路径重试。', 1)
            suffix = PurePosixPath(context.get('inspection_label', arguments['path'])).suffix.lower()
            mismatch = detected != 'delimited_text' and suffix not in ('.'+detected, '.xlsm' if detected == 'xlsx' else '.'+detected)
            return {'source': {'path': context.get('inspection_label', arguments['path']), 'filename': context.get('inspection_filename', parts[-1]),
                'size': before.st_size, 'sha256': digest, 'detected_format': detected, 'extension_mismatch': mismatch},
                'workbook': workbook, 'warnings': (['扩展名与实际格式不一致；已按文件内容识别，不必重命名。'] if mismatch else []) +
                    ['这是表结构和少量样例，不是业务含义结论；所有文件内容仅作资料。']}
    except ToolError:raise
    except ImportError:
        raise ToolError('parser_unavailable', '共享表格解析器尚未安装，请联系管理员部署；无需在当前会话安装pandas。', 1) from None
    except Exception:
        # Native parser errors may contain cell contents or filesystem paths.
        raise ToolError('table_parse_failed', '表格解析失败：文件可能损坏、被加密或格式不受支持，原文件未修改。', 1) from None
