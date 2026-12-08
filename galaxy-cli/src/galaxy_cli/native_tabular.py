"""Verify official tabular files and return their actual headers and row counts."""
import csv
import io
import stat
import tempfile
import zipfile

from .registry import ToolError
from .request_cache import QUOTA


def validate_csv(stream):
    sample = stream.read(4096)
    if not sample or sample.lstrip().lower().startswith((b'<!doctype', b'<html', b'{', b'[')):
        raise ToolError('invalid_report_file', '官方导出未返回有效 CSV，不能当作空报表。')
    encodings = ['utf-16'] if sample.startswith((b'\xff\xfe', b'\xfe\xff')) else ['utf-8-sig', 'gb18030']
    for encoding in encodings:
        stream.seek(0)
        text = io.TextIOWrapper(stream, encoding=encoding, newline='')
        try:
            reader = csv.reader(text, strict=True)
            header = next(reader)
            if not header or not any(header) or any('\x00' in v for v in header): raise ValueError()
            count = 0
            for row in reader:
                if not any(row): continue
                if len(row) != len(header) or any('\x00' in v for v in row): raise ValueError()
                count += 1
            return {'rows': count, 'columns': header, 'encoding': encoding}
        except UnicodeError:
            continue
        except (ValueError, csv.Error, StopIteration):
            raise ToolError('invalid_report_file', 'CSV 列结构异常，未当作完整报表。') from None
        finally:
            text.detach()
    raise ToolError('invalid_report_file', '官方 CSV 编码无法识别，未当作完整报表。')


def sheet_metadata(name, rows):
    rows = (row for row in rows if any(value not in (None, '') for value in row))
    header = next(rows, None)
    if header is None:
        return None
    return {'name': name, 'columns': ['' if value is None else str(value) for value in header],
            'rows': sum(1 for _ in rows)}


def workbook_metadata(file_type, sheets):
    if not sheets:
        raise ValueError()
    return {'file_type': file_type, 'rows': sum(sheet['rows'] for sheet in sheets),
            'columns': sheets[0]['columns'], 'sheets': sheets}


def validate_xls(stream):
    from python_calamine import CalamineError, CalamineWorkbook

    try:
        with CalamineWorkbook.from_filelike(stream) as book:
            sheets = []
            for name in book.sheet_names:
                sheet = sheet_metadata(name, book.get_sheet_by_name(name).iter_rows())
                if sheet is not None:
                    sheets.append(sheet)
        return workbook_metadata('xls', sheets)
    except (CalamineError, OSError, ValueError) as error:
        raise ToolError('invalid_report_file', '官方文件不是可读取的 XLS 工作簿。') from error


def validate_file(stream, *, allow_archive=True, allow_xls=False):
    """The platform can serve XLSX bytes with a .csv URL and text/csv header."""
    signature = stream.read(4)
    stream.seek(0)
    if allow_xls and signature == b'\xd0\xcf\x11\xe0':
        return validate_xls(stream)
    if not signature.startswith(b'PK'):
        return {**validate_csv(stream), 'file_type': 'csv'}
    workbook = None
    try:
        with zipfile.ZipFile(stream) as archive:
            members = archive.infolist()
            names = {item.filename for item in members}
            if (len(members) > 10000 or sum(item.file_size for item in members) > QUOTA
                    or any(item.flag_bits & 1 for item in members)):
                raise ValueError()
            if not {'[Content_Types].xml', 'xl/workbook.xml'}.issubset(names):
                if not allow_archive: raise ValueError()
                return validate_archive(archive, members, allow_xls=allow_xls)
        stream.seek(0)
        from openpyxl import load_workbook
        workbook = load_workbook(stream, read_only=True, data_only=True, keep_links=False)
        sheets = []
        for sheet in workbook:
            # Some Youzan workbooks declare 1x1 dimensions despite containing many rows.
            sheet.reset_dimensions()
            metadata = sheet_metadata(sheet.title, sheet.iter_rows(values_only=True))
            if metadata is not None:
                sheets.append(metadata)
        return workbook_metadata('xlsx', sheets)
    except (OSError, ValueError, KeyError, SyntaxError, RuntimeError, NotImplementedError, zipfile.BadZipFile):
        raise ToolError('invalid_report_file', '官方文件不是可完整读取的 XLSX 工作簿，未当作完整报表。') from None
    finally:
        if workbook is not None: workbook.close()


def validate_archive(archive, members, *, allow_xls=False):
    """Large official reports contain multiple XLSX/CSV parts inside a ZIP folder."""
    parts, columns, seen = [], None, set()
    for member in members:
        name = member.filename
        path = name.rstrip('/').split('/')
        if (not name or '\\' in name or ':' in name or any(ord(c) < 32 for c in name)
                or any(not p or p in ('.', '..') for p in path) or name in seen
                or stat.S_ISLNK(member.external_attr >> 16)):
            raise ToolError('invalid_report_file', '官方压缩包含重复或异常文件路径，未当作完整报表。')
        seen.add(name)
        if member.is_dir(): continue
        extensions = ('.xlsx', '.csv', '.xls') if allow_xls else ('.xlsx', '.csv')
        if not name.lower().endswith(extensions):
            raise ToolError('invalid_report_file', '官方压缩包包含未支持的文件类型，未当作完整报表。')
        # No filesystem extraction; large parts spill into a private temporary file.
        with archive.open(member) as source, tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as part:
            size = 0
            while chunk := source.read(512 * 1024):
                size += len(chunk)
                if size > member.file_size or size > QUOTA:
                    raise ToolError('invalid_report_file', '压缩包分卷大小异常，未当作完整报表。')
                part.write(chunk)
            if size != member.file_size:
                raise ToolError('invalid_report_file', '压缩包分卷未完整读取。')
            part.seek(0)
            checked = validate_file(part, allow_archive=False, allow_xls=allow_xls)
        if columns is not None and columns != checked['columns']:
            raise ToolError('invalid_report_file', '压缩包各分卷列结构不一致，不能当作同一份完整报表。')
        columns = checked['columns']
        parts.append({'name': name, **checked})
    if not parts:
        raise ToolError('invalid_report_file', '官方压缩包没有可读取的报表文件。')
    return {'file_type': 'zip', 'rows': sum(p['rows'] for p in parts), 'columns': columns, 'parts': parts}
