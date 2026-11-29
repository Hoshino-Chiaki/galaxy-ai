"""Exercise supervisor cleanup with real child processes, without a live model."""
import asyncio
import importlib.util
import json
from pathlib import Path
import socket
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch


spec = importlib.util.spec_from_file_location('dsh_worker_under_test',
    Path(__file__).resolve().parents[2] / 'dsh-runtime/worker.py')
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)


class Writer:
    def __init__(self):
        self.values = []

    def write(self, raw):
        self.values.append(json.loads(raw))

    async def drain(self):
        pass


class WorkerCleanupTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.body = {'owner': 'a' * 64, 'conversation': str(uuid.uuid4()),
                     'run_id': str(uuid.uuid4()), 'token': 'b' * 64, 'input': {}}
        self.reader = asyncio.StreamReader()
        self.writer = Writer()
        self.processes = []
        self.patches = [patch.object(worker, 'JOBS', self.root / 'jobs'),
                        patch.object(worker, 'BROKERS', self.root / 'brokers'),
                        patch.object(worker, 'scope_root', return_value=self.root / 'storage')]
        for item in self.patches:
            item.start()
        worker.JOBS.mkdir()
        broker = worker.BROKERS / self.body['run_id']
        broker.mkdir(parents=True)
        self.socket = socket.socket(socket.AF_UNIX)
        self.socket.bind(str(broker / 'broker.sock'))

    async def asyncTearDown(self):
        for process in self.processes:
            if process.returncode is None:
                process.kill()
            await process.communicate()
        self.socket.close()
        for item in reversed(self.patches):
            item.stop()
        self.folder.cleanup()

    def spawn(self, script, *, limit=1024 * 1024):
        original = asyncio.create_subprocess_exec

        async def start(*_args, **kwargs):
            kwargs['limit'] = limit
            process = await original(sys.executable, '-u', '-c', script, **kwargs)
            self.processes.append(process)
            return process
        return patch.object(worker.asyncio, 'create_subprocess_exec', side_effect=start)

    async def wait_until(self, predicate):
        async with asyncio.timeout(3):
            while not predicate():
                await asyncio.sleep(.005)

    async def test_disconnect_reaps_child_removes_stage_and_allows_next_job(self):
        with self.spawn('import sys,time;sys.stdin.read();time.sleep(60)'):
            task = asyncio.create_task(worker.run_job(self.body, self.reader, self.writer))
            await self.wait_until(lambda: bool(self.processes))
            self.reader.feed_eof()
            await asyncio.wait_for(task, 3)
        self.assertIsNotNone(self.processes[0].returncode)
        self.assertFalse(worker.active)
        self.assertFalse((worker.JOBS / self.body['run_id']).exists())
        self.assertEqual([v['type'] for v in self.writer.values], ['ready'])
        self.reader = asyncio.StreamReader()
        with self.spawn('import sys;sys.stdin.read();print(\'{"type":"result","content":"next job"}\')'):
            await asyncio.wait_for(worker.run_job(self.body, self.reader, self.writer), 3)
        self.assertEqual(self.writer.values[-1]['content'], 'next job')
        self.assertFalse(worker.active)

    async def test_output_backpressure_does_not_hang_reaping(self):
        # Force a paused pipe transport and a collector error. wait() without
        # draining used to retain active forever even though SIGKILL was sent.
        with self.spawn('import sys,time;sys.stdin.read();sys.stdout.write("x"*1048576);sys.stdout.flush();time.sleep(60)', limit=4096):
            with self.assertRaises(ValueError):
                await asyncio.wait_for(worker.run_job(self.body, self.reader, self.writer), 3)
        self.assertIsNotNone(self.processes[0].returncode)
        self.assertFalse(worker.active)
        self.assertFalse((worker.JOBS / self.body['run_id']).exists())

    async def test_scope_failure_does_not_leave_worker_busy(self):
        with patch.object(worker, 'scope_root', side_effect=ValueError('scope unavailable')):
            with self.assertRaises(ValueError):
                await worker.run_job(self.body, self.reader, self.writer)
        self.assertFalse(worker.active)

    async def test_account_capacity_comes_from_server_settings(self):
        # A 130MiB account used to fail at the hardcoded 128MiB boundary.
        script='import sys;sys.stdin.read();print(\'{"type":"result","content":"done"}\')'
        with patch.object(worker,'tree_size',return_value=130*1024*1024), self.spawn(script):
            await worker.run_job(self.body,self.reader,self.writer)
        self.assertEqual(self.writer.values[-1]['type'],'result')
        self.assertTrue((self.root/'storage'/self.body['conversation']/self.body['run_id']/'complete').exists())

    async def test_explicit_account_capacity_failure_has_stage_and_bytes(self):
        self.body['storage_limits']={'dsh_account_storage_mb':1}
        script='import sys;sys.stdin.read();print(\'{"type":"result","content":"done"}\')'
        with patch.object(worker,'tree_size',return_value=2*1024*1024), self.spawn(script):
            await worker.run_job(self.body,self.reader,self.writer)
        error=self.writer.values[-1]
        self.assertEqual(error['code'],'dsh_storage_limit')
        self.assertEqual(error['stage'],'checkpoint')
        self.assertEqual(error['detail'],'account_storage_limit')
        self.assertEqual(error['limit_bytes'],1024*1024)
        self.assertEqual(error['actual_bytes'],2*1024*1024)
        self.assertFalse(worker.active)
        self.assertFalse((self.root/'storage'/self.body['conversation']/self.body['run_id']).exists())

    async def test_workspace_file_limit_is_configured_and_old_checkpoint_survives(self):
        previous=str(uuid.uuid4());old=self.root/'storage'/self.body['conversation']/previous
        (old/'workspace').mkdir(parents=True);(old/'complete').write_text('1')
        (old/'workspace'/'large.bin').write_bytes(b'x'*(2*1024*1024))
        self.body.update(previous=previous,storage_limits={'dsh_workspace_mb':1})
        await worker.run_job(self.body,self.reader,self.writer)
        error=self.writer.values[-1]
        self.assertEqual(error['stage'],'prepare')
        self.assertEqual(error['detail'],'checkpoint_file_too_large')
        self.assertEqual(error['limit_bytes'],1024*1024)
        self.assertTrue((old/'complete').exists())
        self.assertFalse(worker.active)

    async def test_budget_notifies_and_allows_report_to_finish_and_checkpoint(self):
        script='import sys,time;sys.stdin.read();time.sleep(.15);print(\'{"type":"result","content":"已完成部分取数，剩余未完成"}\')'
        with patch.object(worker,'execution_seconds',return_value=.02), self.spawn(script):
            await asyncio.wait_for(worker.run_job(self.body,self.reader,self.writer),3)
        types=[v['type'] for v in self.writer.values]
        self.assertEqual(types,['ready','budget_reached','result'])
        self.assertEqual(self.writer.values[-1]['content'],'已完成部分取数，剩余未完成')
        self.assertTrue((self.root/'storage'/self.body['conversation']/self.body['run_id']/'complete').exists())
        self.assertFalse(worker.active)

    async def test_unresponsive_agent_is_reaped_after_reporting_window(self):
        with patch.object(worker,'execution_seconds',return_value=.02), \
                patch.object(worker,'REPORT_GRACE_SECONDS',.03), \
                self.spawn('import sys,time;sys.stdin.read();time.sleep(60)'):
            await asyncio.wait_for(worker.run_job(self.body,self.reader,self.writer),3)
        self.assertEqual([v['type'] for v in self.writer.values],['ready','budget_reached','error'])
        self.assertEqual(self.writer.values[-1]['code'],'dsh_worker_timeout')
        self.assertIsNotNone(self.processes[0].returncode)
        self.assertFalse(worker.active)


class StorageLimitTests(unittest.TestCase):
    def test_execution_budget_is_configurable_in_minutes(self):
        self.assertEqual(worker.execution_seconds({}),900)
        self.assertEqual(worker.execution_seconds({'execution_minutes':45}),2700)
        for value in (0,-1,True,1.5,'30'):
            with self.subTest(value=value),self.assertRaises(ValueError):
                worker.execution_seconds({'execution_minutes':value})

    def test_copy_accepts_file_over_old_32mib_cap_with_larger_setting(self):
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/'source';source.mkdir()
            with (source/'large.bin').open('wb') as stream:stream.truncate(33*1024*1024)
            target=Path(folder)/'target'
            worker.copy_regular(source,target,40*1024*1024)
            self.assertEqual((target/'large.bin').stat().st_size,33*1024*1024)

    def test_storage_limits_only_accept_positive_integers(self):
        self.assertEqual(worker.storage_limits({})['dsh_account_storage_mb'],512*1024*1024)
        for value in (0,-1,False,'512',1.5):
            with self.subTest(value=value),self.assertRaises(ValueError):
                worker.storage_limits({'storage_limits':{'dsh_account_storage_mb':value}})
