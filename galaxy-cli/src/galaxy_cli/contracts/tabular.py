"""Field definitions for metadata accompanying native exports."""

COLUMNS = {'type': 'array', 'items': {'type': 'string'},
           'description': '实际表头，按文件中的列顺序。'}
ROWS = {'type': 'integer', 'minimum': 0, 'description': '数据行数，不含表头。'}
SHEET = {'type': 'object', 'properties': {
    'name': {'type': 'string'}, 'columns': COLUMNS, 'rows': ROWS,
}}
TABLE_FIELDS = {
    'file_type': {'type': 'string', 'description': '按文件内容识别的格式。'},
    'filename': {'type': 'string'},
    'sandbox_path': {'type': 'string', 'description': '当前账号可读的文件路径。'},
    'metadata_path': {'type': 'string'},
    'encoding': {'type': 'string', 'description': '读取文本格式时使用的字符编码。'},
    'rows': ROWS,
    'columns': COLUMNS,
    'sheets': {'type': 'array', 'items': SHEET},
}
TABLE_FILE = {'type': 'object', 'properties': {
    **TABLE_FIELDS,
    'parts': {'type': 'array', 'items': {'type': 'object', 'properties': {
        **TABLE_FIELDS, 'name': {'type': 'string', 'description': '分卷在 ZIP 中的路径。'},
    }}},
}}
ERROR = {'type': 'object', 'properties': {
    'code': {'type': 'string'}, 'message': {'type': 'string'},
}}
