"""Generate the index and per-tool Markdown from the executable registry.

Descriptions remain alongside their implementation. Schemas, defaults, examples
and Feishu actions are read from registrations, never copied into a second book.
"""
import copy
import json
import re

from . import __version__
from .tool_categories import category_label


def summary(tool):
    return re.split(r'[。\n]', tool.description, maxsplit=1)[0][:160].strip()


def index(registry, name=None, category=None):
    entries = registry.describe(name, category)
    return [{'tool': entry['name'], 'category': entry['category'],
             'description': summary(registry.get(entry['name']))}
            for entry in entries if entry['name'] != 'help' or name == 'help']


def _json(value):
    return '```json\n' + json.dumps(value, ensure_ascii=False, indent=2) + '\n```'


def detail(registry, name, *, action_allowed=None):
    tool = registry.get(name)
    command = tool.describe()['command']
    examples = list(tool.examples)
    instructions = tool.description.strip()
    sections = [f'# {name}', '## 用途与操作说明\n\n' + instructions]
    if tool.category == 'youzan':
        sections.append('## 店铺与身份\n\n'
            '沿用用户已明确的店铺范围；只有一家授权店铺时可直接使用。多家且范围未明确时先 interaction.ask，'
            '不能默认查询全部。galaxy_cli 的 shops 在外层，不放入 --input；CLI 用 --shops。'
            '写操作限明确的一家店铺。每店凭证由服务端按当前用户提供，总部和分店数据不可直接重复相加。')
    if name == 'excel.transform':
        from .excel.prompt import EXCEL_MANUAL
        sections.append('## 文件批量处理示例与核对\n\n' + EXCEL_MANUAL)
    actions = []
    if tool.category == 'feishu':
        from .feishu_capabilities import DOMAINS
        domain = name.split('.', 1)[1]
        if domain in DOMAINS:
            actions = [{'action': action, 'description': entry['description'], 'risk': entry['risk']}
                       for action, entry in DOMAINS[domain]['commands'].items()
                       if action_allowed is None or action_allowed(action)]
            sections.append('## 可用操作\n\n' + '\n'.join(
                f"- `{entry['action']}`（{entry['risk']}）：{entry['description']}" for entry in actions))
            sections.append('操作各自的必填参数不同。确定一个操作后，使用本工具 '
                '`{"action":"help","command":"上列真实操作名"}` 读取其精确输入结构；'
                '不要尝试未列出的操作。工具目录可见不等于拥有该工具的全部写入权限。')
            examples.append(command + " --input '{\"action\":\"help\"}'")
    sections.append('## 输入参数与默认值\n\n'
        '以下为运行时实际校验的 JSON Schema；required 为必填，default 为已声明默认值，'
        'oneOf/anyOf 为可选分支。未声明默认值的业务规则以上方操作说明为准，不能自行猜测。\n\n'
        + _json(tool.input_schema))
    sections.append('## 返回结构\n\n' + _json(tool.result_schema))
    sections.append('## 结果与完成条件\n\n'
        '按本工具说明检查业务状态及完成条件，HTTP 200 或进程退出码为 0 不单独证明业务完成。'
        '错误不是零数据；partial 或未完成结果不能称为全量。'
        '若网关返回 sandbox_path、metadata_path、format，完整业务响应已存入当前账号缓存，'
        '需按 format 读取该文件后检查上方业务结构。coverage=tool_response 仅代表本次响应保存完整，'
        '不代表平台全部分页完成。只读取必要字段和摘要，避免把原始大表送进上下文。'
        '处理官方导出时，先查看回执中的实际 columns 或 headers，再读取对应文件、工作表或分卷里的所需列。'
        '回执只有下载路径时，使用 excel.inspect 的 path 和 preview_rows=0 查看 XLSX、XLS 或 CSV 的实际表头。'
        '达到本次用户要求后结束，不自行新增时间窗口、对比、导出或跨店探测。')
    sections.append('## 调用示例\n\n' + ('\n\n'.join('```sh\n' + example + '\n```' for example in examples)
        if examples else '本工具的业务输入格式见上方操作说明与 Schema；动态 ID、列名和路径必须来自当前真实数据，不能编造。'))
    sections.append('通过模型函数调用时使用 `{"args":["分类","工具名","--input","JSON字符串"]}`，'
        '即命令分词后的数组，不含 galaxy-cli 程序名；help 使用 `{"args":["help","' + name + '"]}`。'
        '单独阅读说明书不会执行业务请求。')
    sections.append('## 失败时如何处理\n\n'
        '参数错误按本页修正，缺授权或会话失效说明具体原因；动态候选未取得时不能猜值。'
        '输入或口径缺失时先询问，不静默放宽条件、不用近似结果代替原问题。'
        '已创建的导出任务按本工具的续接方式处理，不盲目重复创建。'
        '说明书不是授权，执行仍受当前账号权限、渠道范围与已激活 Skill 的只读限制。')
    return {'version': __version__, 'tool': name, 'category': tool.category,
            'category_label': category_label(tool.category or 'general'), 'summary': summary(tool),
            'command': command, 'input_schema': copy.deepcopy(tool.input_schema),
            'output_schema': copy.deepcopy(tool.result_schema), 'examples': examples,
            'actions': actions, 'markdown': '\n\n'.join(sections) + '\n'}


def llms_txt(rows):
    lines = ['# Galaxy CLI', '', '> 当前账号可用工具的简短目录。按需读取单个工具说明，不加载整本说明书。', '',
             '先确定用户范围和成功条件；相对日期先读 time.now。工具参数以对应说明书为准。',
             '只问人数优先客户分群 estimate，返回估算人数后结束，不导出订单自行求交集。', '']
    for category in sorted({row['category'] or 'general' for row in rows}):
        lines.extend(['## ' + category_label(category), ''])
        for row in rows:
            if (row['category'] or 'general') == category:
                lines.append(f"- [{row['tool']}](/api/v1/galaxy-cli/manual/{row['tool']}.md): {row['description']}")
        lines.append('')
    return '\n'.join(lines)
