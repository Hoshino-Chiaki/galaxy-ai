"""The sole model-callable execution boundary: a fixed Galaxy CLI executable."""
import asyncio
from contextlib import nullcontext, suppress
import json
import os
import re
import signal
import time
import uuid
from pathlib import Path

from .auth import AuthFailure, COMPANY_ATTENDANCE_READ
from .tool_context import ExecutionContext, DispatchDenied, ToolInterrupted, strict_json
from .youzan.commands import CATALOG_NAMES, CATALOG_ACTIONS, CATALOG_MODULES, catalog_permissions, OPTION_KEYS, normalize_catalog, normalize_customer_command
from .youzan.tool_runtime import catalog_body, readonly_youzan, tool_failed, redact_category, run_scoped, run_single
from .youzan.tool_runtime import is_customer_count_result
from .feishu.tools import PERMISSIONS as FEISHU_PERMISSIONS, arguments as feishu_arguments, permissions as feishu_permissions
from .messaging.tools import arguments as message_arguments, run as message_run
from .messaging.notice_tools import arguments as notice_arguments, run as notice_run
from .meituan.tools import arguments as meituan_arguments
from galaxy_cli.meituan import PERMISSIONS as MEITUAN_PERMISSIONS
from .douyin.tools import arguments as douyin_arguments
from galaxy_cli.douyin import PERMISSIONS as DOUYIN_PERMISSIONS
from .time_tools import arguments as time_arguments
from .collaboration import tools as collaboration_tools
from .chat_history_tools import arguments as chat_history_arguments, run as chat_history_run
from .guanjia.tools import arguments as gjp_arguments, redact as redact_gjp
from .jushuitan.tools import arguments as jushuitan_arguments, redact as redact_jushuitan
from galaxy_cli.jushuitan.orders import OUTPUT as JUSHUITAN_OUTPUT
from galaxy_cli.gjp.schemas import OUTPUT as GJP_OUTPUT
from galaxy_cli.tools.time.now import OUTPUT as TIME_OUTPUT
from galaxy_cli.tools.feishu.authorized_users import OUTPUT as AUTHORIZED_USERS_OUTPUT
from galaxy_cli.feishu_capabilities import DOMAINS as FEISHU_DOMAINS
from .store import JsonRepository
from galaxy_cli.registry import ToolError
from galaxy_cli.tools.excel.create import normalize as normalize_excel, OUTPUT as EXCEL_OUTPUT
from galaxy_cli.tools.youzan.order_export import normalize as normalize_order_export
from galaxy_cli.excel.schema import normalize as normalize_excel_file, INSPECT_OUTPUT, TRANSFORM_OUTPUT
from jsonschema import Draft202012Validator
from galaxy_cli.tools.file.publish import normalize as normalize_file, OUTPUT as FILE_OUTPUT
from galaxy_cli.file_lists import normalize as normalize_column_list, OUTPUT as COLUMN_LIST_OUTPUT
from .files import FileService
from .uploads import UploadService
from .task_tools import arguments as task_arguments
from .erp_tools import arguments as erp_arguments, run as erp_run
from .account_info import arguments as account_arguments
from .clawbot.tools import arguments as clawbot_arguments, run as clawbot_run, permissions as clawbot_permissions
from .schedule.tools import arguments as schedule_arguments, run as schedule_run, PERMISSIONS as SCHEDULE_PERMISSIONS
from galaxy_cli.tools.task.har import OUTPUT as HAR_OUTPUT
from galaxy_cli import __version__ as CLI_VERSION
from .tool_cache import cache_result, cacheable
from .account_storage import enabled as account_storage_enabled

GALAXY_PERMISSION = "tools:galaxy_cli"
COMMAND_PERMISSIONS = {"help": "galaxy:help", "youzan.customer-search": "youzan:customer:read", "youzan.customer-get": "youzan:customer:read", "youzan.business-report": "youzan:report:read", "excel.create": "excel:export", "file.publish": "file:publish"}
COMMAND_PERMISSIONS.update({'youzan.'+name: 'youzan:material:read' if name.startswith('material-') else 'youzan:product:read' for name in CATALOG_NAMES})
COMMAND_PERMISSIONS['youzan.order-search'] = 'youzan:order:read'
COMMAND_PERMISSIONS['youzan.order-export'] = 'youzan:order:read'
COMMAND_PERMISSIONS.update({'interaction.verification':'ai:chat','interaction.verification-submit':'ai:chat'})
COMMAND_PERMISSIONS['youzan.customer-count'] = 'youzan:customer:read'
COMMAND_PERMISSIONS['youzan.customer-segment'] = 'youzan:customer:read'
COMMAND_PERMISSIONS['youzan.custom-report'] = 'youzan:report:read'
COMMAND_PERMISSIONS['interaction.ask'] = 'ai:chat'
COMMAND_PERMISSIONS['time.now'] = 'workspace:read'
COMMAND_PERMISSIONS.update({'erp.' + name: 'users:manage' for name in ('employee-create', 'department-create', 'employee-move')})
COMMAND_PERMISSIONS['erp.employee-password']='users:password:update'
COMMAND_PERMISSIONS.update({'gjp.' + name: 'guanjia:configure' for name in ('inventory', 'organizations', 'product-info')})
COMMAND_PERMISSIONS['gjp.inventory-cost'] = 'guanjia:inventory-cost:read'
COMMAND_PERMISSIONS['gjp.stock-batch'] = 'guanjia:inventory:read'
COMMAND_PERMISSIONS.update({'gjp.order-cost': 'guanjia:order-cost:read', 'gjp.order-profit': 'guanjia:order-cost:read'})
COMMAND_PERMISSIONS.update({'excel.inspect': 'excel:process', 'excel.transform': 'excel:process'})
COMMAND_PERMISSIONS.update({'schedule.'+name:permission for name,permission in SCHEDULE_PERMISSIONS.items()})
COMMAND_PERMISSIONS['account.me'] = 'workspace:read'
COMMAND_PERMISSIONS.update({'account.version':'workspace:read','file.column-list':'excel:process','jushuitan.order-batch':'jushuitan:order:read'})
COMMAND_PERMISSIONS['jushuitan.order-search'] = 'jushuitan:order:read'
COMMAND_PERMISSIONS['clawbot.send'] = 'clawbot:send'
COMMAND_PERMISSIONS['message.send'] = 'message:create'
COMMAND_PERMISSIONS['message.notice'] = 'notice:create'
COMMAND_PERMISSIONS['chat.history'] = 'ai:chat'
COMMAND_PERMISSIONS.update({command: 'collaboration:read' for command in collaboration_tools.PERMISSIONS})
COMMAND_PERMISSIONS.update(MEITUAN_PERMISSIONS)
COMMAND_PERMISSIONS['skill.use'] = 'ai:chat'
COMMAND_PERMISSIONS.update(FEISHU_PERMISSIONS)
COMMAND_PERMISSIONS.update(DOUYIN_PERMISSIONS)
COMMAND_PERMISSIONS.update({'task.request-upload': 'task:upload', 'task.har': 'task:har:read'})


def required_permissions(command, canonical):
    if command in collaboration_tools.PERMISSIONS:
        return collaboration_tools.PERMISSIONS[command]
    if command == 'gjp.stock-batch':
        value = strict_json(canonical[canonical.index('--input')+1])
        return {'guanjia:inventory:read'} | ({'file:read'} if 'source' in value else set())
    if command in ('gjp.order-cost', 'gjp.order-profit'):
        value = strict_json(canonical[canonical.index('--input') + 1])
        return {'guanjia:order-cost:read'} | ({'file:read'} if 'source' in value or command == 'gjp.order-profit' else set())
    if command == 'jushuitan.order-batch':
        value = strict_json(canonical[canonical.index('--input') + 1])
        return {'jushuitan:order:read'} | ({'file:read'} if 'list_path' in value else set())
    if command == 'excel.inspect' and '--input' in canonical and 'path' in strict_json(canonical[canonical.index('--input')+1]):
        return {'excel:process', 'file:read'}
    if command == 'gjp.inventory-cost':
        value = strict_json(canonical[canonical.index('--input') + 1])
        return {'guanjia:inventory-cost:read'} | ({'file:read'} if 'source_path' in value else set())
    if command == 'clawbot.send':return clawbot_permissions(canonical)
    if command.startswith('feishu.'):return feishu_permissions(command,canonical)
    if command.startswith('youzan.') and command[7:] in CATALOG_NAMES:
        return catalog_permissions(command[7:],catalog_body(canonical))
    return {COMMAND_PERMISSIONS[command]}


def help_visible(command, permissions):
    """Use the execution grants; unknown/unregistered commands stay hidden."""
    grants=set(permissions)
    if command not in COMMAND_PERMISSIONS:return False
    if command in collaboration_tools.PERMISSIONS:return collaboration_tools.PERMISSIONS[command] <= grants
    if command.startswith('youzan.') and command[7:] in CATALOG_NAMES:
        name=command[7:]
        return any(catalog_permissions(name,{'action':action,'changes':{}}).issubset(grants)
            for action in CATALOG_ACTIONS.get(name,('query',)))
    if command.startswith('feishu.'):
        name=command.split('.',1)[1]
        if name in FEISHU_DOMAINS:
            return any(feishu_permissions(command,['feishu',name,'--input',json.dumps({'action':action})]).issubset(grants)
                for action in FEISHU_DOMAINS[name]['commands'])
        return feishu_permissions(command,['feishu',name,'--input','{}']).issubset(grants)
    return COMMAND_PERMISSIONS[command] in grants


def command_allowed(command, canonical, permissions):
    if command.startswith('feishu.') and command.split('.',1)[1] in FEISHU_DOMAINS:
        body=strict_json(canonical[canonical.index('--input')+1])
        if body.get('action','help')=='help':return help_visible(command,permissions)
    return required_permissions(command,canonical).issubset(permissions)


GALAXY_TOOL = {"type": "function", "function": {
    "name": "galaxy_cli",
    "description": "以当前账号身份执行 Galaxy CLI。先 help 读简短目录，再 help 工具名读完整说明书，参数、完成条件和失败处理以说明书为准。args 不含程序名。shops 只用于有赞业务工具：current、all 或店铺ID/名称数组；help 不传 shops；写入限明确单店。不能传凭证或覆盖身份。相对日期先读 time.now。实际权限、渠道范围和 Skill 只读限制由服务端校验。",
    "parameters": {"type": "object", "properties": {
        "args": {"type": "array", "items": {"type": "string"}, "description": "CLI 参数数组，例如 [\"help\"] 或 [\"help\", \"help\"]。"},
        "shops": {"description": "有赞查询范围：all、current，或店铺 ID/名称数组。", "oneOf": [
            {"type": "string", "enum": ["all", "current"]},
            {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 160}, "minItems": 1, "uniqueItems": True}]}},
        "required": ["args"], "additionalProperties": False}}}


def scoped_arguments(raw):
    if not isinstance(raw, str) or len(raw.encode()) > 1024 * 1024:
        raise DispatchDenied('invalid_arguments', '工具参数必须是有效 JSON 对象。')
    try:
        value = strict_json(raw)
    except (ValueError, TypeError):
        raise DispatchDenied('invalid_arguments', '工具参数必须是有效 JSON 对象。') from None
    if not isinstance(value, dict):
        raise DispatchDenied('invalid_arguments', '工具参数必须是有效 JSON 对象。')
    if 'shops' in value and value['shops'] is None:
        raise DispatchDenied('invalid_arguments', 'shops 不能为空值。')
    scope = value.pop('shops', None)
    if scope is not None and not (isinstance(scope, str) and scope in ('all', 'current') or isinstance(scope, list)
            and scope and all(isinstance(item, str) and 1 <= len(item) <= 160 and item == item.strip() and not any(ord(c) < 32 for c in item) for item in scope)
            and len(set(scope)) == len(scope)):
        raise DispatchDenied('invalid_arguments', 'shops 只能是 all、current 或不重复的店铺 ID/名称数组。')
    return help_arguments(json.dumps(value, ensure_ascii=False)), scope


def help_arguments(raw):
    """Convert a strictly recognized metadata command into canonical argument tokens."""
    if not isinstance(raw, str) or len(raw.encode()) > 1024 * 1024:
        raise DispatchDenied("invalid_arguments", "工具参数必须是有效的 JSON 对象。")
    try:
        value = strict_json(raw)
    except (ValueError, TypeError):
        raise DispatchDenied("invalid_arguments", "工具参数必须是有效的 JSON 对象。") from None
    if not isinstance(value, dict) or set(value) != {"args"}:
        raise DispatchDenied("invalid_arguments", "galaxy_cli 仅接受 args 参数。")
    args = value["args"]
    if (not isinstance(args, list) or not 1 <= len(args) <= 8
            or any(not isinstance(arg, str) or not arg or len(arg.encode()) > 900000 or "\x00" in arg for arg in args)):
        raise DispatchDenied("invalid_arguments", "args 必须是长度受限的字符串数组。")
    if args[0] in ('excel', 'youzan', 'feishu', 'file', 'time', 'task', 'erp', 'gjp', 'interaction', 'schedule', 'clawbot', 'account', 'message', 'meituan', 'skill', 'chat', 'collaboration') and len(args) >= 2 and args[1] == 'help':
        args = ['help', '--category', args[0], *args[2:]]
    if args[0] == 'interaction.ask':
        args = ['interaction', 'ask', *args[1:]]
    if args[0] in ('youzan.order-export','interaction.verification','interaction.verification-submit'):
        args=[*args[0].split('.',1),*args[1:]]
    if args[:2] in (['youzan','order-export'],['interaction','verification'],['interaction','verification-submit']):
        if len(args) not in (4,6) or args[2]!='--input' or len(args)==6 and args[4:]!=['--format','json']:
            if args[0]=='youzan':
                raise DispatchDenied('invalid_arguments','导出命令为 youzan order-export --input JSON，没有 create/resume 位置子命令；action、start_time、end_time、template 写在 --input JSON 内，shops 放在 galaxy_cli 外层。')
            raise DispatchDenied('invalid_arguments','请使用已注册工具名 --input JSON。')
        try:
            body=strict_json(args[3])
            if args[0]=='youzan':body=normalize_order_export(body)
            else:
                from galaxy_cli.tools.interaction.verification import INPUT as WAIT_INPUT
                from galaxy_cli.tools.interaction.verification_submit import INPUT as SUBMIT_INPUT
                schema=WAIT_INPUT if args[1]=='verification' else SUBMIT_INPUT
                if not Draft202012Validator(schema).is_valid(body):raise ValueError()
                uuid.UUID(body['challenge_id'])
        except ToolError as error:
            raise DispatchDenied('invalid_arguments',error.message) from None
        except (ValueError,TypeError,KeyError):
            raise DispatchDenied('invalid_arguments','导出时间或验证码引用参数无效，不能传验证码原值。') from None
        return [*args[:2],'--input',json.dumps(body,ensure_ascii=False),'--format','json']
    if args[0] == 'interaction':
        if len(args) not in (4, 6) or args[:3] != ['interaction', 'ask', '--input'] or len(args) == 6 and args[4:] != ['--format', 'json']:
            raise DispatchDenied('invalid_arguments', '请使用 interaction ask --input JSON。')
        from galaxy_cli.tools.interaction.ask import normalize
        try:
            body = normalize(strict_json(args[3]))
        except (ValueError, TypeError, ToolError):
            raise DispatchDenied('invalid_arguments', '选择框问题和选项格式无效。') from None
        return ['interaction', 'ask', '--input', json.dumps(body, ensure_ascii=False), '--format', 'json']
    if args[0] in ('skill', 'skill.use'):
        if args[0] == 'skill.use': args = ['skill', 'use', *args[1:]]
        if len(args) not in (4, 6) or args[:3] != ['skill', 'use', '--input'] or len(args) == 6 and args[4:] != ['--format', 'json']:
            raise DispatchDenied('invalid_arguments', '请使用skill use --input JSON。')
        from galaxy_cli.tools.skill.use import normalize as normalize_skill
        try: body = normalize_skill(strict_json(args[3]))
        except (ValueError, ToolError) as error:
            raise DispatchDenied('invalid_arguments', '请传入真实的skill_id。') from None
        return ['skill', 'use', '--input', json.dumps(body), '--format', 'json']
    normalized = collaboration_tools.arguments(args)
    if normalized is not None:
        return normalized
    normalized = chat_history_arguments(args)
    if normalized is not None:
        return normalized
    normalized = account_arguments(args)
    if normalized is not None:
        return normalized
    normalized = clawbot_arguments(args)
    if normalized is not None:
        return normalized
    normalized = notice_arguments(args)
    if normalized is not None:
        return normalized
    normalized = message_arguments(args)
    if normalized is not None:
        return normalized
    normalized = schedule_arguments(args)
    if normalized is not None:
        return normalized
    normalized = erp_arguments(args)
    if normalized is not None:
        return normalized
    normalized = meituan_arguments(args)
    if normalized is not None:
        return normalized
    normalized = douyin_arguments(args)
    if normalized is not None:
        return normalized
    normalized = gjp_arguments(args)
    if normalized is not None:
        return normalized
    normalized = jushuitan_arguments(args)
    if normalized is not None:
        return normalized
    normalized = task_arguments(args)
    if normalized is not None:
        return normalized
    normalized = time_arguments(args)
    if normalized is not None:
        return normalized
    normalized = feishu_arguments(args)
    if normalized is not None:
        return normalized
    normalized = normalize_catalog(args)
    if normalized is not None:
        return normalized
    if args[0] in ('excel.inspect', 'excel.transform') or args[:2] in (['excel', 'inspect'], ['excel', 'transform']):
        if args[0].startswith('excel.'):
            args = ['excel', args[0].split('.')[1], *args[1:]]
        if len(args) not in (4, 6) or args[2] != '--input' or len(args) == 6 and args[4:] != ['--format', 'json']:
            raise DispatchDenied('invalid_arguments', '请使用 excel inspect/transform --input JSON。')
        try:
            body = normalize_excel_file(strict_json(args[3]), args[1])
        except ToolError as error:
            raise DispatchDenied('invalid_arguments', error.message) from None
        return ['excel', args[1], '--input', json.dumps(body, ensure_ascii=False), '--format', 'json']
    if args[0] in ('excel.create', 'excel'):
        if args[0] == 'excel.create':
            args = ['excel', 'create', *args[1:]]
        if args[:2] != ['excel', 'create'] or len(args) not in (4, 6) or args[2] != '--input' or len(args) == 6 and args[4:] != ['--format', 'json']:
            raise DispatchDenied('invalid_arguments', '请使用 excel create --input JSON，可选 --format json。')
        try:
            body = normalize_excel(strict_json(args[3]))
        except ToolError as error:
            raise DispatchDenied('invalid_arguments', error.message) from None
        except (ValueError, TypeError):
            raise DispatchDenied('invalid_arguments', 'Excel 输入必须是有效 JSON。') from None
        return ['excel', 'create', '--input', json.dumps(body, ensure_ascii=False), '--format', 'json']
    if args[0]=='file.column-list' or args[:2]==['file','column-list']:
        if args[0]=='file.column-list':args=['file','column-list',*args[1:]]
        if len(args) not in (4,6) or args[2]!='--input' or len(args)==6 and args[4:]!=['--format','json']:
            raise DispatchDenied('invalid_arguments','请使用 file column-list --input JSON。')
        try:body=normalize_column_list(strict_json(args[3]))
        except ToolError as error:raise DispatchDenied(error.code,error.message) from None
        except (ValueError,TypeError):raise DispatchDenied('invalid_arguments','列提取参数必须是有效 JSON。') from None
        return ['file','column-list','--input',json.dumps(body,ensure_ascii=False),'--format','json']
    if args[0] in ('file.publish', 'file'):
        if args[0] == 'file.publish': args = ['file', 'publish', *args[1:]]
        if args[:2] != ['file', 'publish'] or len(args) not in (4, 6) or args[2] != '--input' or len(args) == 6 and args[4:] != ['--format', 'json']:
            raise DispatchDenied('invalid_arguments', '请使用 file publish --input JSON，可选 --format json。')
        try:
            body = normalize_file(strict_json(args[3]))
        except ToolError as error:
            raise DispatchDenied('path_denied', error.message) from None
        except (ValueError, TypeError):
            raise DispatchDenied('invalid_arguments', '文件托管输入必须是有效 JSON。') from None
        return ['file', 'publish', '--input', json.dumps(body, ensure_ascii=False), '--format', 'json']
    if len(raw.encode()) > 8192 or any(len(arg) > 4096 for arg in args):
        raise DispatchDenied('invalid_arguments', '该命令的参数过长。')
    normalized = normalize_customer_command(args)
    if normalized is not None:
        return normalized
    if args[0] != "help":
        raise DispatchDenied("command_denied", "该 CLI 命令尚未授权，请先调用 help。")
    target, position, used_format, used_input, category = None, 1, False, False, None
    while position < len(args):
        item = args[position]
        if item == "--format" and not used_format and position + 1 < len(args) and args[position + 1] == "json":
            used_format = True
            position += 2
        elif item == "--input" and not used_input and target is None and position + 1 < len(args):
            try:
                body = strict_json(args[position + 1])
            except (ValueError, TypeError):
                raise DispatchDenied("invalid_arguments", "help 的 --input 参数无效。") from None
            if not isinstance(body, dict) or set(body) - {"tool", "category"}:
                raise DispatchDenied("invalid_arguments", "help 只接受可选的 tool 参数。")
            target = body.get("tool")
            if "category" in body and (category is not None or not isinstance(body["category"], str)):
                raise DispatchDenied("invalid_arguments", "分类名称不能重复或为空值。")
            category = body.get("category", category)
            if "tool" in body and not isinstance(target, str):
                raise DispatchDenied("invalid_arguments", "工具名必须是字符串。")
            used_input = True
            position += 2
        elif item == "--category" and category is None and position + 1 < len(args):
            category = args[position + 1]; position += 2
        elif target is None and not used_input and not item.startswith("-"):
            target = item
            position += 1
        else:
            raise DispatchDenied("invalid_arguments", "help 参数未获准，AI 调用仅使用 JSON 输出。")
    if target is not None and (not isinstance(target, str) or not re.fullmatch(r"[a-z][a-z0-9_.-]{0,127}", target)):
        raise DispatchDenied("invalid_arguments", "工具名格式无效。")
    if category is not None and (not isinstance(category, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", category)):
        raise DispatchDenied("invalid_arguments", "分类名称格式无效。")
    canonical = ["help", "--format", "json"]
    filters = {**({"tool": target} if target is not None else {}), **({"category": category} if category is not None else {})}
    if filters:
        canonical += ["--input", json.dumps(filters, ensure_ascii=False)]
    return canonical


class GalaxyDispatcher:
    def __init__(self, directory, authorize=None, category_provider=None):
        self.directory = Path(directory)
        self.authorize = authorize
        self.category_provider = category_provider
        self.feishu_provider = None
        self.gjp_provider = None
        self.schedule_provider = None
        self.clawbot_provider = None
        self.account_provider = None
        self.skills = None
        self.order_export_provider = None
        from .verification import Verifications
        self.verifications = Verifications()
        self.shop_choices = None
        self.shop_resolver = None
        self.operation_guard = None
        self.shop_provider = None
        self.executable = Path(__file__).resolve().parents[2] / "galaxy-cli/.venv/bin/galaxy-cli"
        self.audit = JsonRepository(directory, "tool_audit", ("records",))
        self.timeout = 10
        self.output_limit = 256 * 1024
        self.slots = asyncio.Semaphore(8)
        self.files = FileService(directory)
        self.uploads = UploadService(directory, self.files)
        self.chat_history = None

    def definitions(self, context):
        if context and GALAXY_PERMISSION in context.permissions and COMMAND_PERMISSIONS["help"] in context.permissions:
            return [GALAXY_TOOL]
        return []

    def _principal(self, context):
        if not context or not context.session_token or self.authorize is None:
            raise DispatchDenied("authentication_required", "工具执行需要有效登录。")
        try:
            user = self.authorize(context.session_token)["user"]
        except AuthFailure:
            raise DispatchDenied("session_expired", "登录已失效，工具调用已拒绝。") from None
        if user["id"] != context.user_id or user["workspace_id"] != context.workspace_id:
            raise DispatchDenied("identity_mismatch", "调用身份不一致，工具调用已拒绝。")
        if GALAXY_PERMISSION not in user["permissions"]:
            raise DispatchDenied("permission_denied", "当前账号没有 galaxy_cli 权限。")
        return user

    def _check_command(self, context, command, arguments):
        # 统一调用者鉴权入口：后续权限层须同时约束 Cookie 网页接口和 CLI /
        # OpenAPI，并在具体业务适配器中继续校验数据范围。即使平台服务凭证
        # 属于管理员，也不能扩大当前登录者实际获准的操作和数据权限。
        user = self._principal(context)
        if context.skill_policy is not None:
            context.skill_policy.check(command, arguments)
        if not command_allowed(command, arguments, user['permissions']):
            raise DispatchDenied('permission_denied', '当前账号没有该 CLI 命令权限。')
        return user

    async def _scoped_run(self, context, command, arguments, scope):
        return await run_scoped(self, context, command, arguments, scope)

    async def _run(self, arguments, user, *, credentials=None, file_context=None, catalog_context=None):
        # The model supplies neither executable, environment, working directory nor stdin.
        if not self.executable.is_file():
            raise DispatchDenied("cli_unavailable", "Galaxy CLI 尚未安装。")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", user["id"]):
            raise DispatchDenied("identity_mismatch", "用户标识无效。")
        from .account_storage import enabled as account_files, Accounts
        if account_files(self.directory):
            home = Accounts(self.directory).path(user, 'runtime/cli')
        else:
            base = self.directory / "cli-users"
            base.mkdir(mode=0o700, exist_ok=True)
            home = base / user["id"]
            if base.is_symlink() or home.is_symlink():
                raise DispatchDenied("invalid_storage", "CLI 用户目录不可用。")
            home.mkdir(mode=0o700, exist_ok=True)
            home.chmod(0o700)
        environment = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": str(home),
                       "XDG_CONFIG_HOME": str(home / "config"), "GALAXY_CONFIG_HOME": str(home / "config"),
                       "GALAXY_USER_ID": user["id"], "GALAXY_WORKSPACE_ID": user["workspace_id"],
                       "PYTHONNOUSERSITE": "1", "PYTHONSAFEPATH": "1"}
        frame = {'categories': {arguments[0]: credentials}} if credentials is not None else None
        if arguments[0] == 'feishu':
            frame['workspace_directory'] = str(self.files.workspace(user))
            frame['result_cache'] = account_storage_enabled(self.directory)
        if arguments[:2] in (['youzan', 'customer-segment'], ['youzan', 'custom-report']):
            frame.update(self.files.catalog_context(user, credentials['kdt_id']))
        process_arguments = arguments
        if file_context is not None:
            frame = {**file_context, 'input': strict_json(arguments[3])}
            process_arguments = [*arguments[:2], '--input-stdin']
        if catalog_context is not None:
            frame={'categories':{'youzan':credentials},**catalog_context,
                'input':strict_json(arguments[arguments.index('--input')+1])}
            process_arguments=[*arguments[:arguments.index('--input')],'--input-stdin']
        if frame is not None and 'cache_directory' in frame:
            frame['cache_retention_seconds'] = self.files.retention_seconds('cache')
        spawning = asyncio.create_task(asyncio.create_subprocess_exec(str(self.executable), *process_arguments,
                cwd=str(home), env=environment, stdin=asyncio.subprocess.PIPE if frame is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True))
        try:
            process = await asyncio.shield(spawning)
        except asyncio.CancelledError:
            # Cancellation can land after fork but before asyncio returns the
            # process handle. Retain that handle and reap it before releasing
            # the channel lock; cancelling the spawn coroutine can orphan it.
            try:
                process = await spawning
            except OSError:
                pass
            else:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                await process.communicate()
            raise
        except OSError:
            raise DispatchDenied("cli_unavailable", "Galaxy CLI 无法启动。") from None
        total = 0
        output_limit=self.output_limit
        # Business JSON goes to the account cache after validation/redaction,
        # rather than the model context. Permit bounded pages above the old 256KB.
        name = '.'.join(arguments[:2]) if arguments[0] != 'help' and len(arguments) > 1 else 'help'
        if account_storage_enabled(self.directory) and cacheable(name, arguments):
            output_limit = 64 * 1024 * 1024
        if name == 'youzan.customer-segment':
            # This metadata bundle is intentionally delivered whole to the agent.
            output_limit = 64 * 1024 * 1024
        # A full order scan is bounded by each upstream HTTP timeout, not by a
        # single-page process deadline. Cancellation still kills the process tree.
        all_order_pages = (arguments[:3] == ['youzan', 'order-search', 'query']
            and catalog_context is not None
            and strict_json(arguments[arguments.index('--input')+1]).get('all_pages') is True)

        async def read(stream):
            nonlocal total
            chunks = []
            while chunk := await stream.read(8192):
                total += len(chunk)
                if total > output_limit:
                    raise DispatchDenied("output_limit", "CLI 输出超过限制。")
                chunks.append(chunk)
            return b"".join(chunks)

        async def supply():
            if frame is not None:
                process.stdin.write(json.dumps(frame, ensure_ascii=False).encode())
                await process.stdin.drain()
                process.stdin.close()
        io_tasks = [asyncio.create_task(coroutine) for coroutine in (
            read(process.stdout), read(process.stderr), process.wait(), supply())]
        readers = asyncio.gather(*io_tasks)
        try:
            stdout, _stderr, return_code, _ = await asyncio.wait_for(
                readers,
                timeout=None if all_order_pages or name in ('youzan.customer-segment', 'gjp.order-cost') else 180 if name in ('gjp.inventory-cost', 'gjp.order-profit', 'gjp.stock-batch', 'excel.inspect', 'excel.transform','file.column-list','feishu.product-classify', 'youzan.custom-report') or catalog_context is not None else 40 if file_context is not None else self.timeout if credentials is None else 180 if arguments[0] == 'feishu' else 90 if arguments[0] == 'jushuitan' else 90 if arguments[:2] == ['youzan', 'business-report'] else 60 if arguments[:2] == ["youzan", "customer-get"] else 40)
            try:
                result = (await asyncio.to_thread(strict_json, stdout.decode('utf-8')) if len(stdout) > 256 * 1024
                          else strict_json(stdout.decode('utf-8')))
            except (ValueError, UnicodeError):
                raise DispatchDenied("invalid_cli_output", "CLI 未返回有效 JSON。") from None
            if arguments[0] == 'gjp':
                if return_code == 0 and Draft202012Validator({**GJP_OUTPUT, 'properties': {**GJP_OUTPUT['properties'], 'version': {'type': 'string'}}}).is_valid(result):
                    return redact_gjp(result, credentials)
                if isinstance(result, dict) and isinstance(result.get('error'), dict):
                    error = result['error']
                    if isinstance(error.get('code'), str) and isinstance(error.get('message'), str):
                        return redact_gjp({'error': {'code': error['code'][:80], 'message': error['message'][:800]}}, credentials)
                raise DispatchDenied('invalid_cli_output', '管家婆工具返回结构无效。')
            if arguments[0] == 'jushuitan':
                if return_code == 0 and Draft202012Validator(JUSHUITAN_OUTPUT).is_valid(result):
                    return redact_jushuitan(result, credentials)
                if isinstance(result, dict) and isinstance(result.get('error'), dict):
                    error = result['error']
                    if isinstance(error.get('code'), str) and isinstance(error.get('message'), str):
                        return redact_jushuitan({'error': {'code': error['code'][:80], 'message': error['message'][:800]}}, credentials)
                raise DispatchDenied('invalid_cli_output', '聚水潭工具返回结构无效。')
            if arguments[:2] == ['time', 'now'] and return_code == 0 and Draft202012Validator(TIME_OUTPUT).is_valid(result):
                return result
            if arguments[:2] == ['feishu','authorized-users'] and return_code == 0 and Draft202012Validator(AUTHORIZED_USERS_OUTPUT).is_valid(result):
                return result
            if arguments[0] == 'feishu' and return_code == 0 and isinstance(result, dict) and (result.get('ok') is True or arguments[1] == 'file-download' and set(result) == {'path', 'filename', 'size'}):
                return self._redact_feishu(result, credentials)
            if arguments[0] == 'feishu' and isinstance(result, dict) and 'error' in result:
                return self._redact_feishu(result, credentials)
            if catalog_context is not None and return_code==0 and isinstance(result,dict):
                return redact_category(result,credentials)
            if credentials is not None and return_code == 0 and is_customer_count_result(arguments, result):
                return result
            if credentials is not None and isinstance(result, dict) and "code" in result:
                return redact_category(result, credentials)
            if credentials is not None and arguments[:3] == ['youzan', 'business-report', 'options'] and isinstance(result, dict) and set(result) == OPTION_KEYS:
                return redact_category(result, credentials)
            file_schema = ({'create': EXCEL_OUTPUT, 'inspect': INSPECT_OUTPUT, 'transform': TRANSFORM_OUTPUT}.get(arguments[1], EXCEL_OUTPUT)
                if arguments[0] == 'excel' else COLUMN_LIST_OUTPUT if arguments[:2]==['file','column-list'] else FILE_OUTPUT)
            if file_context is not None and return_code == 0 and Draft202012Validator(file_schema).is_valid(result):
                return result
            if arguments[:2] == ['task', 'har'] and return_code == 0 and Draft202012Validator(HAR_OUTPUT).is_valid(result):
                return result
            if credentials is not None and arguments[:2] == ["youzan", "customer-get"] and isinstance(result, dict) and "customer" in result and set(result) <= {"customer", "relations", "behavior"} and all(isinstance(part, dict) for part in result.values()):
                return redact_category(result, credentials)
            if isinstance(result, dict) and isinstance(result.get("error"), dict):
                error = result["error"]
                if isinstance(error.get("code"), str) and isinstance(error.get("message"), str):
                    failed = {"version": CLI_VERSION, "error": {"code": error["code"][:80], "message": error["message"][:800]}}
                    return redact_category(failed, credentials) if credentials is not None else failed
            if return_code != 0:
                raise DispatchDenied("cli_failed", "CLI 命令执行失败，请检查工具名和参数。")
            compact = isinstance(result, dict) and isinstance(result.get("version"), str) and isinstance(result.get("data"), (dict, list))
            legacy = isinstance(result, dict) and result.get("ok") is True and isinstance(result.get("data"), dict)
            if not compact and not legacy:
                raise DispatchDenied("invalid_cli_output", "CLI 返回结构无效。")
            return redact_category(result, credentials) if credentials is not None else result
        except (BrokenPipeError, ConnectionResetError):
            raise DispatchDenied("cli_failed", "CLI 进程未能读取分类上下文。") from None
        except asyncio.TimeoutError:
            raise DispatchDenied("cli_timeout", "CLI 执行超时。") from None
        finally:
            # Also stop descendants on timeout/output-limit/cancellation.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            readers.cancel()
            for task in io_tasks:
                task.cancel()
            await asyncio.gather(readers, *io_tasks, return_exceptions=True)
            # A cancelled reader can leave stdout/stderr transport backpressure
            # engaged. Drain pipes as well as reaping the process before the
            # channel/session lock is released.
            await process.communicate()

    async def execute(self, context, call, *, interaction=None, inspection_label=None):
        policy = getattr(context, 'skill_policy', None)
        if policy is not None:
            from .skill_policy import allowed
            try:
                args, _ = scoped_arguments(call['function']['arguments'])
                command = 'help' if args[0] == 'help' else '.'.join(args[:2])
                parallel_read = command != 'skill.use' and allowed(command, args)
            except (DispatchDenied, KeyError, ValueError, TypeError, IndexError, ToolError):
                parallel_read = False
            # Only activation and potential mutations need mutual exclusion.
            # Ordinary read queries keep their existing parallel execution.
            if not parallel_read:
                async with policy.lock:
                    return await self._execute_observed(context, call, interaction=interaction, inspection_label=inspection_label)
        return await self._execute_observed(context, call, interaction=interaction, inspection_label=inspection_label)

    async def _execute_observed(self, context, call, *, interaction=None, inspection_label=None):
        execution = getattr(context, 'execution', None)
        if execution is None:
            return await self._execute(context, call, interaction=interaction, inspection_label=inspection_label)
        from .ai import tool_label
        from .executions import CURRENT_TOOL
        identifier = execution.queued(tool_label(call))
        marker = CURRENT_TOOL.set((execution, identifier))
        try:
            result = await self._execute(context, call, interaction=interaction, inspection_label=inspection_label,
                observe=lambda status, event: execution.tool_state(identifier, status, event))
        except ToolInterrupted as error:
            execution.tool_finished(identifier, error.event)
            raise
        except asyncio.CancelledError:
            execution.fail_tool(identifier, 'interrupted', cancelled=True)
            raise
        except Exception as error:
            execution.fail_tool(identifier, getattr(error, 'code', 'tool_execution_failed'))
            raise
        else:
            execution.tool_finished(identifier, result)
            return result
        finally:
            CURRENT_TOOL.reset(marker)

    async def _execute(self, context, call, *, interaction=None, inspection_label=None, observe=None):
        started = time.monotonic()
        canonical = []
        scope = None
        cancelled = False
        event = {"id": str(uuid.uuid4()), "call_id": call["id"], "name": call["function"]["name"],
                 "command": "", "status": "denied", "created_at": int(time.time())}
        # Persist an attempt before any subprocess may start. Audit failure fails closed.
        initial = {key: event[key] for key in ("id", "call_id", "name", "command", "created_at")}
        initial.update({"status": "pending", "duration_ms": 0, "error_code": None,
                        "user_id": context.user_id if context else None,
                        "workspace_id": context.workspace_id if context else None,
                        "conversation_id": context.conversation_id if context else None})
        with self.audit.transaction() as state:
            state["records"][event["id"]] = initial
        try:
            user = self._principal(context)
            if call["type"] != "function" or call["function"]["name"] != "galaxy_cli":
                raise DispatchDenied("tool_denied", "AI 仅允许调用 galaxy_cli。")
            canonical, scope = scoped_arguments(call["function"]["arguments"])
            command = ".".join(canonical[:2]) if canonical[0] in ('youzan', 'feishu', 'excel', 'file', 'time', 'task', 'erp', 'gjp', 'jushuitan', 'interaction', 'schedule', 'clawbot', 'account','message','skill','douyin','meituan','chat','collaboration') else "help"
            event['command'] = 'galaxy-cli ' + command.replace('.', ' ', 1)
            if context.background_run and (command.startswith('schedule.') or command in ('interaction.ask','task.request-upload')):
                raise DispatchDenied('scheduled_input_required','定时任务无人值守，不能等待输入或修改调度；请明确说明缺少的资料。')
            if command in collaboration_tools.PERMISSIONS and (context.entry_point != 'desktop' or context.background_run):
                raise DispatchDenied('desktop_required', '协作工具仅可由当前桌面 AI 对话发起。')
            if command == 'chat.history' and context.entry_point != 'desktop':
                raise DispatchDenied('desktop_required', '聊天记录仅在 Galaxy 客户端的 AI 对话中可用。')
            if scope is not None and not command.startswith('youzan.'):
                raise DispatchDenied('invalid_arguments', 'help 仅查询工具说明，请只传 args，不要传 shops。' if command == 'help' else 'shops 仅用于有赞业务工具。')
            if scope == 'all' and not readonly_youzan(canonical) or isinstance(scope, list) and len(scope) > 1 and not readonly_youzan(canonical):
                raise DispatchDenied('shop_scope_denied', '写入操作不能遍历全部或多家店铺，请明确指定一家店铺。')
            if context.skill_policy is not None:
                context.skill_policy.check(command, canonical)
            if not command_allowed(command,canonical,user['permissions']):
                raise DispatchDenied("permission_denied", "当前账号没有该 CLI 命令权限。")
            event["command"] = "galaxy-cli " + " ".join(canonical[:2]) if command != "help" else "galaxy-cli help" + (
                " " + " ".join(json.loads(canonical[-1]).values()) if "--input" in canonical else "")
            if command == 'youzan.business-report' or command.startswith('youzan.') and command[7:] in CATALOG_ACTIONS:
                event['command'] += ' ' + canonical[2]
            elif command.startswith('feishu.') and canonical[1] in FEISHU_DOMAINS:
                event['command'] += ' ' + strict_json(canonical[canonical.index('--input')+1]).get('action','help')
            if observe is not None:observe('queued', event)
            async with (nullcontext() if command.startswith('interaction.') else self.slots):
                # Recheck after waiting for a slot, including the command-specific grant.
                user = self._principal(context)
                if context.skill_policy is not None:
                    context.skill_policy.check(command, canonical)
                if not command_allowed(command,canonical,user['permissions']):
                    raise DispatchDenied("permission_denied", "当前账号没有该 CLI 命令权限。")
                if observe is not None:observe('running', event)
                if command == "help":
                    result = await self._run(canonical, user)
                    user = self._check_command(context, command, canonical)
                    if isinstance(result.get('data'),list):
                        result = {**result,'data':[row for row in result['data']
                            if isinstance(row,dict) and help_visible(row.get('tool'),user['permissions'])]}
                        if context.entry_point != 'desktop':
                            result['data'] = [row for row in result['data']
                                if row.get('tool') != 'chat.history']
                        if context.skill_policy is not None and context.skill_policy.active:
                            from .skill_policy import visible
                            result['data'] = [row for row in result['data'] if visible(row.get('tool', ''))]
                        filters = strict_json(canonical[canonical.index('--input') + 1]) if '--input' in canonical else {}
                        if filters.get('tool') and result['data']:
                            from .tool_manual import ToolManual, registry
                            if filters['tool'] not in registry().categories():
                                for row in result['data']:
                                    row['description'] = ToolManual().get(user, row['tool'], skill_readonly=bool(
                                        context.skill_policy is not None and context.skill_policy.active))['markdown']
                elif command == 'skill.use':
                    if self.skills is None or context.skill_policy is None:
                        raise DispatchDenied('chat_context_required', '请在实际聊天会话中加载Skill。')
                    try:
                        result = self.skills.activate(user, context.conversation_id, strict_json(canonical[3])['skill_id'])
                        context.skill_policy.active = True
                    except AuthFailure as error:
                        raise DispatchDenied(error.code, error.message) from None
                elif command == 'interaction.ask':
                    if interaction is None:
                        raise DispatchDenied('chat_context_required', '当前客户端不支持选择框，请用文字询问并等待用户下一条回复，不能自行确定范围。')
                    try:
                        result = await interaction(strict_json(canonical[3]))
                    except AuthFailure as error:
                        raise DispatchDenied(error.code, error.message) from None
                    self._check_command(context, command, canonical)
                elif command == 'interaction.verification':
                    if interaction is None or context.background_run or not context.verification_inputs:
                        raise DispatchDenied('chat_context_required','请在支持验证码弹窗的桌面聊天中继续。')
                    body=strict_json(canonical[3])
                    try:
                        entry=self.verifications.get(context,body['challenge_id'])
                        result=await interaction({'kind':'verification','entry':entry})
                        self._check_command(context,command,canonical)
                    except AuthFailure as error:raise DispatchDenied(error.code,error.message) from None
                elif command == 'interaction.verification-submit':
                    body=strict_json(canonical[3])
                    try:
                        result=await self.verifications.submit(context,body['challenge_id'],body['submission_id'],
                            lambda:self._check_command(context,command,canonical))
                    except AuthFailure as error:raise DispatchDenied(error.code,error.message) from None
                elif command == 'youzan.order-export':
                    if self.order_export_provider is None:raise DispatchDenied('tool_unavailable','订单导出服务尚未接入。')
                    if scope=='all' or isinstance(scope,list) and len(scope)!=1:
                        raise DispatchDenied('shop_scope_denied','一次导出只针对明确的一家店铺。')
                    try:
                        check=lambda:self._check_command(context,command,canonical)
                        selection=scope or 'current'
                        async with self.operation_guard(user) if self.operation_guard else nullcontext():
                            shops=await self.shop_resolver(user,selection,prepare=False,force=False,validate=check)
                            if len(shops)!=1 or 'error' in shops[0]:raise AuthFailure('shop_access_required','当前店铺会话不可用。',409)
                            result=await self.order_export_provider.run(user,context,strict_json(canonical[3]),shops[0]['credentials'],
                                check,interactive=interaction is not None and not context.background_run and context.verification_inputs)
                        if result.get('status')=='verification_required':
                            # Open immediately after SMS success, without another model turn.
                            # The shop/session guard above is released during human input.
                            entry=self.verifications.get(context,result['challenge_id'])
                            answer=await interaction({'kind':'verification','entry':entry})
                            check()
                            result={**answer,'job_id':result['job_id'],'template':result['template']}
                    except AuthFailure as error:raise DispatchDenied(error.code,error.message) from None
                elif command == 'account.version':
                    from .version_info import summary as version_summary
                    result=version_summary()
                elif command == 'account.me':
                    if not self.account_provider:raise DispatchDenied('account_unavailable', '账号信息服务尚未启用。')
                    result = self.account_provider.summary(user)
                elif command == 'clawbot.send':
                    result = await clawbot_run(self, context, command, canonical)
                elif command.startswith('schedule.'):
                    result = await schedule_run(self, context, command, canonical)
                elif command in ('erp.employee-create', 'erp.department-create', 'erp.employee-move','erp.employee-password'):
                    result = await erp_run(self, context, command, canonical)
                elif command == 'task.request-upload':
                    try:
                        result = self.uploads.create(user, context.conversation_id, strict_json(canonical[3]))
                        self._check_command(context, command, canonical)
                    except AuthFailure as error:
                        raise DispatchDenied(error.code, error.message) from None
                elif command == 'task.har':
                    try:
                        body = strict_json(canonical[3])
                        receipt = self.uploads.resolve(user, body['file_id'], context.conversation_id)
                        frame = {'workspace_directory': str(self.files.workspace(user)),
                                 'har_file_id': receipt['file_id'], 'har_path': receipt['path']}
                        result = await self._run(canonical, user, file_context=frame)
                        user = self._check_command(context, command, canonical)
                        current = self.uploads.resolve(user, body['file_id'], context.conversation_id)
                        if 'error' not in result and result.get('source', {}).get('sha256') != current['sha256']:
                            raise DispatchDenied('file_changed', '文件内容已变化，请重新上传。')
                        if 'error' not in result:
                            result['source'].update({key: current[key] for key in ('file_id', 'path', 'filename')})
                    except AuthFailure as error:
                        raise DispatchDenied(error.code, error.message) from None
                elif command == 'time.now':
                    result = await self._run(canonical, user)
                    self._check_command(context, command, canonical)
                elif command in collaboration_tools.PERMISSIONS:
                    result = await collaboration_tools.run(self, context, user, command, canonical)
                elif command == 'chat.history':
                    result = await asyncio.to_thread(chat_history_run, self, context, command, canonical)
                    self._check_command(context, command, canonical)
                elif command == 'message.send':
                    result = await message_run(self,context,command,canonical)
                elif command == 'message.notice':
                    result = await notice_run(self,context,command,canonical)
                elif command in ('excel.create', 'excel.inspect', 'excel.transform', 'file.publish','file.column-list'):
                    publication_id = str(uuid.uuid4())
                    relative = strict_json(canonical[3]).get('path')
                    try:
                        workspace = self.files.workspace(user)
                        snapshot = self.files.inspect_source(user, relative) if command == 'file.publish' else None
                        file_context = {'workspace_directory': str(workspace), 'cache_directory': str(self.files.cache(user))}
                        if command=='file.column-list':file_context['cache_identity']={'user_id':user['id'],'workspace_id':user['workspace_id']}
                        if command in ('excel.inspect', 'excel.transform','file.column-list'):
                            if command == 'excel.inspect' and 'path' in strict_json(canonical[3]):
                                file_context.update(self.files.inspection_context(user))
                                if inspection_label is not None:
                                    file_context.update(inspection_label=inspection_label, inspection_filename=Path(inspection_label).name)
                            if self.uploads.storage is not None:
                                file_context['source_limit_bytes'] = self.uploads.storage.settings()['quota_bytes']
                        if command == 'file.publish':
                            file_context.update({'hosting_directory': str(self.files.published_root(user)), 'publication_id': publication_id})
                        result = await self._run(canonical, user, file_context=file_context)
                        user = self._principal(context)
                        if COMMAND_PERMISSIONS[command] not in user['permissions']:
                            raise DispatchDenied('permission_denied', '当前账号没有该文件工具权限。')
                        if 'error' not in result:
                            if command in ('excel.create', 'excel.transform'):
                                result = self.files.generated(result, user)
                            elif command == 'file.publish':
                                result = self.files.accept(result, relative, publication_id, snapshot, user, context.conversation_id)
                    except AuthFailure as error:
                        raise DispatchDenied(error.code, error.message) from None
                    finally:
                        if command == 'file.publish':
                            self.files.cleanup_publication(publication_id, relative, user)
                elif command == 'gjp.inventory-cost':
                    result = await self._gjp_cost_run(context, command, canonical, event)
                elif command in ('gjp.order-cost', 'gjp.order-profit', 'gjp.stock-batch'):
                    result = await self._gjp_order_cost_run(context, command, canonical)
                elif command.startswith('meituan.'):
                    result = await self._meituan_run(context, command, canonical)
                elif command.startswith('douyin.'):
                    result = await self._douyin_run(context, command, canonical)
                elif command.startswith('gjp.'):
                    result = await self._gjp_run(context, command, canonical)
                elif command.startswith('jushuitan.'):
                    result = await self._jushuitan_run(context, command, canonical)
                elif command.startswith('feishu.'):
                    result = await self._feishu_run(context, command, canonical)
                else:
                    if self.category_provider is None:
                        raise DispatchDenied("connection_required", "有赞分类连接尚未配置。")
                    async with self.operation_guard(user) if self.operation_guard else nullcontext():
                        if scope is not None and scope != 'current':
                            result = await self._scoped_run(context, command, canonical, scope)
                        else:
                            result = await self._single_youzan(context, command, canonical)
            if isinstance(result.get('shops'), list) and scope is not None and scope != 'current':
                failed = all('error' in row or tool_failed(command, canonical, row['data']) for row in result['shops'])
            else:
                failed = tool_failed(command, canonical, result)
            if command in ('gjp.inventory-cost', 'gjp.order-cost', 'gjp.order-profit', 'gjp.stock-batch') and isinstance(result.get('data'), dict):
                failed = failed or 'error' in result['data'] or not result['data'].get('summary', {}).get('complete', False)
            result = await cache_result(self, context, command, canonical, scope, result, failed)
            event.update({"status": "error" if failed else "success", "result": result})
        except asyncio.CancelledError:
            cancelled = True
            message = '工具调用已打断。'
            if event.get('command', '').startswith('galaxy-cli feishu ') and 'feishu:write' in required_permissions(command,canonical):
                message = '已停止等待飞书写入，是否已生效需回读核对；打断不会撤销已完成的修改。'
            elif event.get('command', '').startswith('galaxy-cli youzan ') and not readonly_youzan(canonical):
                message = '已停止等待该写入操作，是否已在有赞生效需核对，打断不会撤销已完成的修改。'
            elif event.get('command', '').startswith('galaxy-cli erp '):
                message = '已停止等待 ERP 操作，请到人员管理核对结果；打断不会撤销已完成的修改。'
            elif command == 'message.notice' and strict_json(canonical[3])['action'] == 'publish':
                message = '已停止等待公告发布，是否已保存需核对；重试必须沿用原 request_key，不能换标识重复发布。'
            elif command == 'message.send' and strict_json(canonical[3])['action'] != 'targets':
                message = '已停止等待私信发送，是否已保存需核对；重试必须沿用原request_key，不能换标识重复发送。'
            event.update({'status': 'cancelled', 'result': {'error': {'code': 'interrupted', 'message': message}}})
            if (command == 'message.send' and strict_json(canonical[3])['action'] != 'targets'
                    or command == 'message.notice' and strict_json(canonical[3])['action'] == 'publish'):
                event['result'].update(request_key=strict_json(canonical[3])['request_key'],delivery_status='unconfirmed')
            if event.get('resume_id'):
                event['result'].update(resume_id=event['resume_id'], complete=False)
        except DispatchDenied as error:
            status = "error" if error.code.startswith('cache_') or error.code in {"cli_unavailable", "cli_failed", "cli_timeout", "output_limit", "invalid_cli_output", "message_unavailable", "message_result_unconfirmed"} else "denied"
            event.update({"status": status, "result": {"version": CLI_VERSION, "error": {"code": error.code, "message": error.message}}})
            if event.get('resume_id'):
                event['result'].update(resume_id=event['resume_id'], complete=False)
        event["duration_ms"] = round((time.monotonic() - started) * 1000)
        record = {key: event[key] for key in ("id", "call_id", "name", "command", "status", "created_at", "duration_ms")}
        record.update({"user_id": context.user_id if context else None,
                       "workspace_id": context.workspace_id if context else None,
                       "conversation_id": context.conversation_id if context else None,
                       "error_code": event['result'].get('error', {}).get('code')})
        if scope is not None and scope != 'current' and isinstance(event['result'].get('shops'), list):
            record['shop_ids'] = [row['kdt_id'] for row in event['result']['shops']]
        with self.audit.transaction() as state:
            state['records'][event['id']] = record
        if cancelled:
            raise ToolInterrupted(event)
        return event

    async def _single_youzan(self, context, command, canonical):
        return await run_single(self, context, command, canonical)

    async def _jushuitan_run(self, context, command, canonical):
        provider = getattr(self, 'jushuitan_provider', None)
        if provider is None:
            raise DispatchDenied('jushuitan_login_required', '请先在“我的账号 → 聚水潭”登录。')
        user = self._check_command(context, command, canonical)
        try:
            async with provider.operation_guard(user):
                user = self._check_command(context, command, canonical)
                credentials = provider.credentials(user)
                if command=='jushuitan.order-batch':
                    from .jushuitan.batch import run as batch_run
                    result=await batch_run(self,context,user,strict_json(canonical[3]),credentials,
                        lambda:self._check_command(context,command,canonical))
                else:result = await self._run(canonical, user, credentials=credentials)
                user = self._check_command(context, command, canonical)
                if provider.credentials(user) != credentials:
                    raise DispatchDenied('connection_changed', '聚水潭登录已变化，请重新查询。')
                return result
        except AuthFailure as error:
            raise DispatchDenied(error.code, error.message) from None

    async def _gjp_cost_run(self, context, command, canonical, event):
        provider = getattr(self, 'gjp_cost_provider', None)
        if provider is None:
            raise DispatchDenied('gjp_cost_source_required', '库存均价数据源尚未配置。')
        user = self._check_command(context, command, canonical)
        body = strict_json(canonical[canonical.index('--input') + 1])
        job_id = body.get('resume_id') or uuid.uuid4().hex
        event['resume_id'] = job_id
        try:
            credentials = provider.credentials(user)
            storage = getattr(self.uploads, 'storage', None)
            limit = storage.settings()['quota_bytes'] if storage is not None else 512 * 1024 * 1024
            frame = provider.frame(user, credentials, self.files, job_id, limit)
            result = await self._run(canonical, user, credentials=credentials, file_context=frame)
            user = self._check_command(context, command, canonical)
            if provider.credentials(user)['source_revision'] != credentials['source_revision']:
                raise DispatchDenied('connection_changed', '账套或库存数据源已变化，请重新查询。')
            return result
        except AuthFailure as error:
            raise DispatchDenied(error.code, error.message) from None

    async def _douyin_run(self, context, command, canonical):
        provider = getattr(self, 'douyin_provider', None)
        if provider is None:
            raise DispatchDenied('douyin_connection_required', '抖音来客服务尚未配置。')
        user = self._check_command(context, command, canonical)
        try:
            result = await provider.run(user, command.split('.', 1)[1], strict_json(canonical[3]), self.files)
            self._check_command(context, command, canonical)
            return result
        except (AuthFailure, ToolError) as error:
            raise DispatchDenied(error.code, error.message) from None

    async def _meituan_run(self, context, command, canonical):
        provider = getattr(self, 'meituan_provider', None)
        if provider is None:
            raise DispatchDenied('meituan_login_required', '请先在“我的账号→美团闪购”登录。')
        user = self._check_command(context, command, canonical)
        try:
            return await provider.run(user, command.split('.', 1)[1], strict_json(canonical[3]), self.files,
                                      lambda: self._check_command(context, command, canonical))
        except (AuthFailure, ToolError) as error:
            raise DispatchDenied(error.code, error.message) from None

    async def _gjp_order_cost_run(self, context, command, canonical):
        provider = getattr(self, 'gjp_cost_provider', None)
        if provider is None:
            raise DispatchDenied('gjp_cost_source_required', '本人账套尚未配置成本数据源。')
        user = self._check_command(context, command, canonical)
        try:
            permission = 'guanjia:inventory:read' if command == 'gjp.stock-batch' else 'guanjia:order-cost:read'
            credentials = provider.credentials(user, permission=permission)
            storage = getattr(self.uploads, 'storage', None)
            limit = storage.settings()['quota_bytes'] if storage is not None else 512 * 1024 * 1024
            frame = provider.frame(user, credentials, self.files, uuid.uuid4().hex, limit)
            if command == 'gjp.order-profit':
                # The calculator needs the book binding, never a live SQL login.
                frame['categories']['gjp'] = {k: credentials[k] for k in
                    ('mode', 'database', 'workspace_id', 'source_revision')}
            result = await self._run(canonical, user, credentials=credentials, file_context=frame)
            user = self._check_command(context, command, canonical)
            current = provider.credentials(user, permission=permission)
            if current['source_revision'] != credentials['source_revision']:
                raise DispatchDenied('connection_changed', '账套或成本数据源已变化，请重新查询。')
            return result
        except AuthFailure as error:
            raise DispatchDenied(error.code, error.message) from None

    async def _gjp_run(self, context, command, canonical):
        if self.gjp_provider is None:
            raise DispatchDenied('guanjia_login_required', '请先在“我的账号 → 管家婆”登录。')
        user = self._check_command(context, command, canonical)
        try:
            credentials = self.gjp_provider.credentials(user)
            result = await self._run(canonical, user, credentials=credentials)
            user = self._check_command(context, command, canonical)
            current = self.gjp_provider.credentials(user)
            if any(current.get(k) != credentials.get(k) for k in ('cookie', 'sid', 'domain')):
                raise DispatchDenied('connection_changed', '管家婆登录已变化，请重新查询。')
            return result
        except AuthFailure as error:
            raise DispatchDenied(error.code, error.message) from None

    @staticmethod
    def _redact_feishu(value, credentials):
        if isinstance(value, dict):return {k:GalaxyDispatcher._redact_feishu(v, credentials) for k,v in value.items()}
        if isinstance(value, list):return [GalaxyDispatcher._redact_feishu(v, credentials) for v in value]
        if isinstance(value, str):
            secret = credentials.get('access_token') if credentials else None
            if secret:value = value.replace(secret, '[已隐藏凭证]')
        return value

    async def _feishu_run(self, context, command, canonical):
        if self.feishu_provider is None:raise DispatchDenied('feishu_connection_required', '飞书连接尚未配置。')
        user = self._check_command(context, command, canonical)
        try:
            name=command.split('.',1)[1]
            body=strict_json(canonical[canonical.index('--input')+1])
            from galaxy_cli.feishu_capabilities import DOMAINS, describe
            if name in DOMAINS and body.get('action','help')=='help':
                result=describe(name,body)
                def allowed(action):
                    return feishu_permissions(command,['feishu',name,'--input',json.dumps({'action':action})]).issubset(user['permissions'])
                if body.get('command'):
                    if not allowed(body['command']):
                        raise DispatchDenied('permission_denied','当前账号没有该飞书操作权限。')
                else:
                    result['data']=[row for row in result['data'] if allowed(row['action'])]
                return result
            legacy={'search':('drive','+search'),'document-get':('docs','+fetch'),
                    'folder-list':('drive','files.list'),'file-download':('drive','+download'),
                    'product-classify':('base','+record-list')}
            if name == 'authorized-users':
                domain,action = None,None
                credentials = await self.feishu_provider.directory_credentials(user,body,lambda:self._check_command(context,command,canonical))
            else:
                if name == 'meeting-join':
                    from galaxy_cli.tools.feishu.meeting_join import vc_input
                    body = vc_input(body)
                    domain,action = 'vc','+meeting-join'
                else:domain,action=(name,body['action']) if name in DOMAINS else legacy[name]
                options={'domain':domain,'action':action}
                if domain == 'vc':options['arguments'] = body
                credentials = await self.feishu_provider.credentials(user, lambda:self._check_command(context,command,canonical),**options)
            if domain == 'attendance':
                from galaxy_cli.tools.feishu.attendance import prepare
                try:
                    body = prepare(body, credentials)
                except ToolError as error:
                    raise DispatchDenied(error.code, error.message) from None
                canonical = ['feishu', name, '--input', json.dumps(body, ensure_ascii=False), '--format', 'json']
            if name == 'product-classify':
                frame = {'categories': {'feishu': credentials},
                    'workspace_directory': str(self.files.workspace(user)),
                    'cache_directory': str(self.files.cache(user)), 'result_cache': True,
                    'cache_identity': {'user_id':user['id'], 'workspace_id':user['workspace_id']}}
                if self.uploads.storage is not None:
                    frame['source_limit_bytes'] = self.uploads.storage.settings()['quota_bytes']
                result = await self._run(canonical,user,credentials=credentials,file_context=frame)
            else:
                result = await self._run(canonical,user,credentials=credentials)
            user = self._check_command(context,command,canonical)
            if (domain == 'attendance' and credentials.get('attendance_access') == 'application'
                    and COMPANY_ATTENDANCE_READ not in user['permissions']):
                raise DispatchDenied('permission_denied', '公司考勤读取权限已变化，本次结果未返回。')
            if not self.feishu_provider.unchanged(user,credentials):
                raise DispatchDenied('connection_changed','飞书授权已变化，本次结果未返回，请重试。')
            if domain == 'vc' and credentials.get('identity') == 'application':
                from .feishu.meetings import completed
                completed(self.feishu_provider, user, body, result, credentials)
            if command == 'feishu.file-download' and 'error' not in result:
                result = self.files.generated(result, user)
            return self._redact_feishu(result,credentials)
        except AuthFailure as error:raise DispatchDenied(error.code,error.message) from None
