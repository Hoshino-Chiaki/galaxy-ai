"""Single-purpose meeting entry point; all execution uses the verified VC route."""
import re
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator

from ...registry import ToolError

INPUT = {'type':'object','properties':{
    'meeting':{'type':'string','minLength':1,'maxLength':4096},
    'password':{'type':'string','maxLength':256}, 'dry_run':{'type':'boolean'}},
    'required':['meeting'],'additionalProperties':False}
DESCRIPTION = (
    '直接让 Galaxy 飞书机器人加入正在进行的会议，调用 galaxy-cli feishu meeting-join --input JSON。'
    '用户明确要求入会时优先使用此专用工具，无需先查 vc 帮助、搜索会议或尝试其他操作名。'
    '唯一必填 meeting 为九位会议号（可有空格或连字符）、https://vc.feishu.cn/j/九位会议号 链接，或含会议号的完整邀请文字；'
    '例如 {"meeting":"225 576 598"}。可选 password 为主持人提供的会议密码，dry_run=true 只预览。'
    '程序解析唯一会议号并直接提交入会；多个会议号、长数字 meeting_id 或无法解析的短链接会返回错误，不猜测也不访问任意链接。'
    '只分享会议信息并询问内容不等于要求入会；实际入会会在参会列表中显示机器人。'
    '成功返回官方完整 JSON，data.meeting.id 是后续读取事件及离会用的长数字ID；不把请求提交当作确认入会。'
    '遇权限、密码、会议未开始或等候室限制时返回真实错误；勿重复提交或编造成功。'
    '服务器沿用当前 Galaxy 账号的飞书写入/修改权限、绑定身份和应用权限，自动提供凭证，不接受账号或 token 参数。')


def normalize(value):
    if not isinstance(value, dict) or not Draft202012Validator(INPUT).is_valid(value):
        raise ToolError('invalid_input','入会须传 meeting（会议号、标准会议链接或邀请文字），可选 password、dry_run。')
    text=value['meeting'].strip()
    numbers=set()
    if re.fullmatch(r'[0-9]{3}[ \t-]?[0-9]{3}[ \t-]?[0-9]{3}',text):
        numbers.add(re.sub(r'[ \t-]','',text))
    else:
        for url in re.findall(r'https://[^\s<>"\']+',text):
            try:
                parsed=urlsplit(url.rstrip('，。；、)）]》'))
                match=re.fullmatch(r'/j/([0-9]{9})/?',parsed.path)
                if parsed.hostname=='vc.feishu.cn' and not parsed.username and parsed.port in (None,443) and match:
                    numbers.add(match[1])
            except ValueError:pass
        for number in re.findall(r'(?:会议号|会议\s*ID|meeting\s*(?:number|no\.?|id))\s*[:：]?\s*([0-9]{3}[ \t-]?[0-9]{3}[ \t-]?[0-9]{3})(?![0-9])',text,re.I):
            numbers.add(re.sub(r'[ \t-]','',number))
    if len(numbers)!=1:
        raise ToolError('invalid_input','请提供唯一的九位飞书会议号或标准入会链接；不能使用长数字 meeting_id，不自动展开短链接。')
    return {**value,'meeting':numbers.pop()}


def vc_input(value):
    value=normalize(value)
    return {'action':'+meeting-join','options':{'meeting-number':value['meeting'],
            **({'password':value['password']} if 'password' in value else {})},
            **({'dry_run':value['dry_run']} if 'dry_run' in value else {})}


def invoke(value):
    from ...feishu_client import invoke as execute
    return execute('vc',vc_input(value))


def register(registry):
    registry.register(name='feishu.meeting-join',category='feishu',description=DESCRIPTION,
                      input_schema=INPUT,output_schema={'type':'object'},handler=invoke)
