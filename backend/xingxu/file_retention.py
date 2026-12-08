"""Expire account tool caches and hosted copies without touching uploads."""
import asyncio
import fcntl
import logging
import os
import stat
import time
from pathlib import Path

from galaxy_cli.file_scope import child_directory, regular_file, root_directory
from galaxy_cli.registry import ToolError

from .account_storage import Accounts, enabled, read_json

LOG = logging.getLogger(__name__)


def expire_cache(directory, cutoff):
    deleted = 0
    for name in os.listdir(directory):
        if name.endswith('.lock'):
            continue
        try:
            info = os.stat(name, dir_fd=directory, follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                with child_directory(directory, [name]) as child:
                    deleted += expire_cache(child, cutoff)
            elif stat.S_ISREG(info.st_mode) and info.st_mtime <= cutoff:
                os.unlink(name, dir_fd=directory)
                deleted += 1
        except FileNotFoundError:
            continue
    return deleted


def prune_cache(path, cutoff):
    if not path.is_dir() or path.is_symlink():
        return 0
    with root_directory(path) as root:
        lock = os.open('.write.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
                       0o600, dir_fd=root)
        try:
            regular_file(lock)
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 0
            return expire_cache(root, cutoff)
        finally:
            os.close(lock)


class FileRetention:
    def __init__(self, storage):
        self.storage = storage
        self.files = storage.files

    def account_directories(self):
        root = self.files.directory / 'accounts'
        if not root.is_dir() or root.is_symlink():
            return
        registry = read_json(root / '.owners.json', {})
        for value in registry.values():
            name = value['directory']
            if not self.files._valid_name(name):
                continue
            path = root / name
            if path.is_dir() and not path.is_symlink():
                yield ({'id': value['user_id'], 'workspace_id': value['workspace_id'],
                        'username': value['username']}, path)

    def sweep(self):
        now = time.time()
        settings = self.storage.settings()
        cache_cutoff = now - settings['cache_retention_days'] * 86400
        published_cutoff = now - settings['published_retention_days'] * 86400
        counts = {'cache': 0, 'published': 0}
        if enabled(self.files.directory):
            accounts = self.account_directories()
        else:
            accounts = ((user, None) for user in Accounts(self.files.directory).users().values())
        for user, directory in accounts:
            try:
                cache = directory / 'cache' if directory is not None else self.files.cache(user)
                counts['cache'] += prune_cache(cache, cache_cutoff)
                if directory is None or (directory / 'files' / 'published').exists():
                    counts['published'] += self.storage.remove_published(user, 'personal', cutoff=published_cutoff)
            except (OSError, ToolError, RuntimeError) as error:
                LOG.warning('account_file_retention_failed type=%s', type(error).__name__)
        # Shared files are regular files directly in the hosting root. Personal
        # generated filenames and hidden service directories are reserved.
        counts['published'] += self.storage.remove_published(
            {'id': '', 'workspace_id': ''}, 'shared', cutoff=published_cutoff)
        return counts

    async def housekeeping(self):
        while True:
            try:
                await asyncio.to_thread(self.sweep)
            except Exception as error:
                LOG.warning('file_retention_failed type=%s', type(error).__name__)
            await asyncio.sleep(60)
