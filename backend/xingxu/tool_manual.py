"""Authenticated, permission-filtered views of the CLI's single manual source."""
import json
from functools import lru_cache

from galaxy_cli import __version__
from galaxy_cli.manual import detail, index, llms_txt
from galaxy_cli.registry import load_registry, ToolError
from galaxy_cli.tool_categories import category_label
from .auth import AuthFailure


@lru_cache(maxsize=1)
def registry():
    return load_registry()


NAVIGATION = ('【Galaxy CLI 说明书】\n'
    'galaxy-cli help --format json 只返回简短目录；galaxy-cli help 工具名 --format json '
    '读取该工具完整说明书（参数、输出、示例、完成条件）。函数调用用 '
    '{"args":["help","工具名"]}。按需读取并按说明调用，不猜命令或反复读取整份目录。'
    '只统计符合条件的客户人数时先读 youzan.customer-segment，组合条件用 estimate，'
    '成功得到人数就结束；不先导出订单，不自行增加时间窗口、类别或购买数据对比。'
    '缺少影响结果的范围先询问；默认不生成 Excel，用户明确要求时再生成。'
    '工具返回明确error或调用被拒时，立即停止该任务的业务尝试，不重复调用、不换参数盲试或改走其他业务工具。'
    '说明真实错误码、原因、已完成与未完成部分，并询问用户是否把这次问题发送给chiaki。'
    '仅用户明确同意后用message.send反馈，不能自行发送；没有相应权限或Skill禁止发送时如实说明。'
    'processing/exporting/verification_required等正常待处理状态不是明确失败，按原job_id续接。')


class ToolManual:
    @staticmethod
    def check(user):
        if not {'tools:galaxy_cli', 'galaxy:help'} <= set(user.get('permissions', [])):
            raise AuthFailure('permission_denied', '当前账号没有 Galaxy CLI 说明书读取权限。', 403)

    def messages(self, user):
        if not {'tools:galaxy_cli', 'galaxy:help'} <= set(user.get('permissions', [])):
            return []
        return [{'role': 'system', 'content': NAVIGATION}]

    def rows(self, user, *, skill_readonly=False):
        from .tools import help_visible
        from .skill_policy import visible
        self.check(user)
        return [row for row in index(registry()) if help_visible(row['tool'], user['permissions'])
                and (not skill_readonly or visible(row['tool']))]

    def catalog(self, user):
        rows = self.rows(user)
        return {'version': __version__, 'tools': [dict(row,
            category_label=category_label(row['category'] or 'general'),
            manual_url='/api/v1/galaxy-cli/manual/' + row['tool']) for row in rows],
            'llms_txt': llms_txt(rows), 'mode': 'manual', 'editable': False}

    def get(self, user, name, *, skill_readonly=False):
        from .tools import help_visible, feishu_permissions
        from .skill_policy import visible, allowed
        self.check(user)
        if not help_visible(name, user['permissions']) or skill_readonly and not visible(name):
            raise AuthFailure('not_found', '工具不存在或当前账号无权查看。', 404)
        def action_allowed(action):
            canonical = [*name.split('.', 1), '--input', json.dumps({'action': action})]
            return feishu_permissions(name, canonical).issubset(user['permissions']) and (
                not skill_readonly or allowed(name, canonical))
        try:
            return detail(registry(), name, action_allowed=action_allowed)
        except ToolError:
            raise AuthFailure('not_found', '工具不存在或当前账号无权查看。', 404) from None
