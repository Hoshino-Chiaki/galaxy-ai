"""Password reset is a separate permission, not a general employee edit."""
from jsonschema import Draft202012Validator
from ...registry import ToolError
from .employee_move import UUID, PERSON

INPUT={'type':'object','additionalProperties':False,'properties':{
    'action':{'enum':['options','reset']},'q':{'type':'string','maxLength':80},
    'page':{'type':'integer','minimum':1},'page_size':{'type':'integer','minimum':1,'maximum':100},
    'employee_id':UUID,'new_password':{'type':'string','minLength':8,'maxLength':256}},
    'oneOf':[{'required':['action'],'properties':{'action':{'const':'options'}},
              'not':{'anyOf':[{'required':['employee_id']},{'required':['new_password']}]}},
             {'required':['employee_id','new_password'],'properties':{'action':{'const':'reset'}},
              'not':{'anyOf':[{'required':['q']},{'required':['page']},{'required':['page_size']}]}}]}
OUTPUT={'type':'object','required':['action']}
DESCRIPTION=(
    '为同一公司内的员工重置 Galaxy AI 登录密码；galaxy-cli erp employee-password --input JSON，'
    '必须具有独立权限 users:password:update，默认仅管理员拥有，普通员工和只有人员管理权限的账号不能调用。'
    '先用 {"action":"options","q":"姓名或登录账号"} 查询真实员工ID，可选page（默认1）、page_size（默认20，最多100）；不根据姓名猜ID。'
    '重置传 {"employee_id":"实际员工ID","new_password":"用户明确要求设置的新密码"}，action省略或reset。'
    '新密码8—256个字符，不能全空白或包含控制字符；不得擅自为用户选择密码，不在回复中复述新密码。'
    '只能修改当前工作空间已关联Galaxy登录账号的员工，不修改有赞、聚水潭、飞书等渠道密码，不改变员工其他资料、权限或角色。'
    '不能重置本人密码（本人请在个人中心验证旧密码后修改），非管理员不能重置管理员；也不能重置实际权限超出操作者范围的账号。'
    '成功返回 action=reset、changed=true、employee_id、account、sessions_revoked=true，旧登录会话立即失效。'
    '服务端保存Argon2密码哈希，审计仅记录修改了密码，不返回或记录新密码、密码哈希及登录令牌。'
    '若响应为结果未确认，不盲目重复重置；向用户说明无法确认。')


def normalize(value):
    if not isinstance(value,dict) or not Draft202012Validator(INPUT).is_valid(value):
        raise ToolError('invalid_input','查询员工用 action=options；重置需 employee_id 和8—256位 new_password。')
    result={**value,'action':value.get('action','reset')}
    if result['action']=='options':
        result.setdefault('page',1);result.setdefault('page_size',20)
    else:
        password=result['new_password']
        if not password.strip() or any(ord(c)<32 or ord(c)==127 for c in password):
            raise ToolError('invalid_input','新密码不能全空白或包含控制字符。')
    return result


def register(registry):
    @registry.tool(name='erp.employee-password',category='erp',description=DESCRIPTION,input_schema=INPUT,output_schema=OUTPUT)
    def invoke(arguments):
        normalize(arguments)
        raise ToolError('server_context_required','请通过已登录的 Galaxy AI 调用员工密码工具。')
