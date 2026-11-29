"""Read exactly the release manifest used by the desktop update API."""
import time
from fastapi import HTTPException
from galaxy_cli import __version__
from .tool_context import DispatchDenied
from .updates import release_manifest


def summary():
    try:desktop=release_manifest()
    except HTTPException:
        raise DispatchDenied('version_unavailable','尚无可用的桌面发布信息，不能推断已发布版本。') from None
    return {'galaxy_cli_version':__version__,'desktop_release':desktop,'checked_at':time.time()}
