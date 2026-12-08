"""Server-owned Skill restrictions, independent of text in uploaded packages."""
import asyncio
import json

from .tool_context import DispatchDenied

# Exact known operations only. Newly registered tools are denied until reviewed.
LOCAL_AND_READ = {
    'help', 'chat.history', 'time.now', 'account.me', 'account.version', 'skill.use',
    'interaction.ask', 'interaction.verification', 'interaction.verification-submit',
    'task.request-upload', 'task.har', 'excel.inspect', 'excel.transform', 'excel.create',
    'file.column-list', 'file.publish', 'gjp.inventory', 'gjp.inventory-cost', 'gjp.order-cost', 'gjp.order-profit', 'gjp.stock-batch',
    'gjp.organizations', 'gjp.product-info', 'jushuitan.order-search', 'jushuitan.order-batch',
    'youzan.customer-search', 'youzan.customer-get', 'youzan.customer-count',
    'youzan.order-search', 'youzan.order-export', 'youzan.incentive-export', 'youzan.business-report',
    'meituan.today', 'meituan.history',
    'schedule.list', 'douyin.status', 'douyin.shops', 'douyin.orders', 'douyin.products', 'douyin.clues',
}
FEISHU_READ = {'search', 'document-get', 'folder-list', 'file-download', 'authorized-users', 'product-classify'}


def allowed(command, canonical):
    if command in LOCAL_AND_READ: return True
    body = json.loads(canonical[canonical.index('--input') + 1]) if '--input' in canonical else {}
    if command in ('meituan.trade-export', 'meituan.order-export'):
        return body.get('action') in ('options', 'list', 'download')
    if command == 'youzan.customer-segment':
        # export/cleanup create/delete crowds remotely: not a read-only operation.
        return body.get('action') in ('prepare', 'validate', 'estimate')
    if command == 'youzan.custom-report':
        # Full exports create and delete a saved report remotely.
        return body.get('action') in ('catalog', 'prepare', 'validate', 'preview')
    if command.startswith('youzan.'):
        from .youzan.commands import CATALOG_NAMES
        from .youzan.tool_runtime import readonly_youzan
        return command[7:] in CATALOG_NAMES and readonly_youzan(canonical)
    if command.startswith('feishu.'):
        name = command.split('.', 1)[1]
        if name in FEISHU_READ: return True
        from galaxy_cli.feishu_capabilities import DOMAINS, operation
        if name not in DOMAINS: return False
        entry = operation(name, body)
        return entry is None or entry.get('risk') == 'read'
    return False


def visible(command):
    if command in LOCAL_AND_READ or command in ('youzan.customer-segment', 'youzan.custom-report', 'meituan.trade-export', 'meituan.order-export'): return True
    if command.startswith('feishu.'):
        from galaxy_cli.feishu_capabilities import DOMAINS
        name = command.split('.', 1)[1]
        return name in FEISHU_READ or any(e.get('risk') == 'read' for e in DOMAINS.get(name, {}).get('commands', {}).values())
    return command in {'youzan.material-list', 'youzan.product-get', 'youzan.product-options',
                       'youzan.product-search', 'youzan.material-category', 'youzan.product-group', 'youzan.product-update'}


class SkillPolicy:
    def __init__(self, service, user, conversation):
        self.service, self.user, self.conversation = service, user, conversation
        self.lock = asyncio.Lock()
        self.active = bool(service.active(user, conversation))

    def check(self, command, canonical):
        # Re-read durable state so an interrupted turn cannot reset the guard.
        self.active = self.active or bool(self.service.active(self.user, self.conversation))
        if self.active and not allowed(command, canonical):
            raise DispatchDenied('skill_readonly', '当前对话已使用Skill，只允许读取业务数据和处理本人结果文件，不能写入业务系统或发送消息。')

    def network(self):
        self.active = self.active or bool(self.service.active(self.user, self.conversation))
        if self.active:
            from .auth import AuthFailure
            raise AuthFailure('skill_network_denied', 'Skill只读模式不允许直接联网；请通过Galaxy只读工具读取业务数据。', 403)

# Fixed read-only Douyin commands remain available under read-only task skills.
from galaxy_cli.douyin import PERMISSIONS as DOUYIN_READ_COMMANDS
LOCAL_AND_READ.update(DOUYIN_READ_COMMANDS)
