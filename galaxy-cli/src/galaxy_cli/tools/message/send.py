from jsonschema import Draft202012Validator
from ...registry import ToolError


def obj(properties, required):
    return {'type':'object','properties':properties,'required':required,'additionalProperties':False}


TEXT={'type':'string','minLength':1,'maxLength':20000}
KEY={'type':'string','minLength':1,'maxLength':100}
SEND=obj({'action':{'const':'send'},'request_key':KEY,'content':TEXT,
    'recipient_account':{'type':'string','minLength':1,'maxLength':160},
    'recipient_user_id':{'type':'string','pattern':r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'}},
    ['action','request_key','content'])
SEND['oneOf']=[{'required':['recipient_account'],'not':{'required':['recipient_user_id']}},
               {'required':['recipient_user_id'],'not':{'required':['recipient_account']}}]
INPUT={'type':'object','oneOf':[
    obj({'action':{'const':'targets'},'query':{'type':'string','maxLength':160},
        'page':{'type':'integer','minimum':1},'page_size':{'type':'integer','minimum':1,'maximum':100}},['action']),
    SEND,
    obj({'action':{'const':'report-missing'},'request_key':KEY,'user_confirmed':{'type':'boolean','const':True},
        'scenario':{'type':'string','minLength':1,'maxLength':3000},
        'missing_capability':{'type':'string','minLength':1,'maxLength':3000},
        'impact':{'type':'string','minLength':1,'maxLength':3000},
        'attempted_tools':{'type':'array','maxItems':20,'uniqueItems':True,
            'items':{'type':'string','minLength':1,'maxLength':160}},
        'error_code':{'type':'string','pattern':r'^[A-Za-z0-9_.:-]{1,80}$'}},
        ['action','request_key','user_confirmed','scenario','missing_capability','impact'])]}
OUTPUT={'type':'object'}
DESCRIPTION=(
    '向指定员工发送Galaxy站内私信，或经用户确认将缺失业务反馈给chiaki；galaxy-cli message send --input JSON。'
    '沿用message:create权限，消息以当前登录账号发送，不能伪造发件人，不发送微信/飞书，不发公告。'
    'action=targets查收件人，可选query（账号或姓名关键词）、page（默认1）、page_size（默认50，最多100）；只返回本公司有效在职账号，不含密码或凭证。'
    'action=send必填recipient_account（精确Galaxy登录账号）或recipient_user_id（targets返回的真实user_id），二选一；必填content（纯文本1至20000字）、request_key。'
    '姓名不等于账号；只知道姓名或存在同名时先查targets，再按用户明确选择发送，不能猜收件人。用户已经明确要求发给某人即有本次发送授权，无需重复确认。'
    'request_key为本次消息唯一标识，AI自行生成并在重试时沿用；相同发送者、相同key只产生一条私信，不换key盲目重发。不同内容或收件人复用key会冲突。'
    'action=report-missing用于功能缺失反馈，收件人由服务器固定为本公司账号chiaki，不能改收件人。'
    '必须先说明真实业务限制并建议反馈，用户明确同意后才调用，user_confirmed必须为true；取消、超时、默认选项不算同意。用户已明确要求反馈时直接执行。'
    'report-missing必填request_key、scenario（用户要完成的业务场景）、missing_capability（实际缺少什么能力）、impact（造成什么影响）；'
    '可选attempted_tools（真实工具名数组）、error_code（实际错误码）。服务器补充反馈账号、会话标识和统一格式。'
    '先查真实工具能力，区分功能缺失、参数错误、未授权、会话失效及临时故障；不要把没有查help、一次失败或未执行说成产品无此能力。'
    '只发送用户同意的业务摘要，不附带客户名单、手机号、密码、Cookie、完整对话或原始日志；不自动创建定时上报。'
    'sent=true表示私信已经保存进接收人的站内私信，不代表对方已读；返回message_id、recipient、request_key及request_reused。'
    '权限不足或chiaki不存在、停用、离职时明确失败，不切换其他员工身份、不擅自改发其他管理员。结果不确定或被中断时沿用原request_key核对/重试。')


def normalize(value):
    if not isinstance(value,dict) or not Draft202012Validator(INPUT).is_valid(value):
        raise ToolError('invalid_input','使用action=targets、send或report-missing；发送需request_key，功能反馈需用户明确同意。')
    for key in ('request_key','recipient_account','content','scenario','missing_capability','impact'):
        multiline=key in ('content','scenario','missing_capability','impact')
        if key in value and (not value[key].strip() or any(ord(c)<32 and (not multiline or c not in '\r\n\t') for c in value[key])):
            raise ToolError('invalid_input','账号、发送标识与消息内容不能仅为空白或包含无效控制字符。')
    if 'query' in value and any(ord(c)<32 for c in value['query']):
        raise ToolError('invalid_input','收件人查询不能包含控制字符。')
    if 'attempted_tools' in value and any(not v.strip() or any(ord(c)<32 for c in v) for v in value['attempted_tools']):
        raise ToolError('invalid_input','attempted_tools只能填写真实工具名称。')
    return dict(value)


def register(registry):
    @registry.tool(name='message.send',category='message',description=DESCRIPTION,input_schema=INPUT,output_schema=OUTPUT)
    def invoke(arguments):
        normalize(arguments)
        raise ToolError('server_context_required','请在Galaxy AI登录会话中调用站内私信工具。')
