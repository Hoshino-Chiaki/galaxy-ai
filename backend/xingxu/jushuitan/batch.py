"""Run the fixed bulk reader without a whole-export subprocess deadline."""
import asyncio
import threading
from galaxy_cli.jushuitan.batch import collect
from galaxy_cli.registry import ToolError
from ..auth import AuthFailure
from ..executions import report_tool_progress
from ..tool_context import DispatchDenied


async def run(dispatcher,context,user,body,credentials,check):
    storage=getattr(dispatcher.uploads,'storage',None)
    frame={'workspace_directory':str(dispatcher.files.workspace(user)),
        'cache_directory':str(dispatcher.files.cache(user)),
        'cache_identity':{'user_id':user['id'],'workspace_id':user['workspace_id']},
        'source_limit_bytes':storage.settings()['quota_bytes'] if storage else 512*1024*1024,
        'categories':{'jushuitan':credentials}}
    cancel=threading.Event()
    def validate():
        try:check()
        except DispatchDenied:
            raise ToolError('permission_revoked','登录或读取权限已失效，已停止后续请求。') from None
    task=asyncio.create_task(asyncio.to_thread(collect,body,frame,cancel=cancel,
        progress=report_tool_progress,validate=validate))
    try:return await asyncio.shield(task)
    except asyncio.CancelledError:
        cancel.set()
        # Retain the thread and channel lock until its current HTTP request exits.
        while not task.done():
            try:await asyncio.shield(task)
            except asyncio.CancelledError:continue
            except (ToolError,OSError):break
        if task.done():
            try:task.result()
            except (ToolError,OSError):pass
        raise
    except ToolError as error:raise DispatchDenied(error.code,error.message) from None
