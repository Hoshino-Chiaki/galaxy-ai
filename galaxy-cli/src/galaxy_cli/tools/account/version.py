"""Version data is projected from the existing release feed by the gateway."""
from ...registry import ToolError

INPUT = {'type':'object','properties':{},'additionalProperties':False}
OUTPUT = {'type':'object'}
DESCRIPTION = (
    '查看 Galaxy AI 已发布桌面版本、版本说明和当前 Galaxy CLI 版本；galaxy-cli account version --input {}，无业务参数。'
    'desktop_release 与客户端检查更新使用同一份发布清单，包含 version、notes、published_at、filename、size、sha256、download_path；'
    'galaxy_cli_version 是工具程序版本，不是桌面版本。checked_at 为读取时的 Unix 秒。'
    '每次直接读取现有发布信息，不另行维护说明、不查询业务平台。已发布版本不等于当前设备实际安装版本，也不代表后端所有代码改动；'
    '没有发布的新功能不会被编造成版本说明。仅用于查看，不自动更新或安装软件。')


def register(registry):
    @registry.tool(name='account.version',category='account',description=DESCRIPTION,input_schema=INPUT,output_schema=OUTPUT)
    def invoke(arguments):
        raise ToolError('server_context_required','请通过 Galaxy AI 服务端读取已发布版本。')
