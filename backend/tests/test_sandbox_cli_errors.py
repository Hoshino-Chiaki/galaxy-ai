import io
import json
import os
from pathlib import Path
import runpy
import socket
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

CLI=Path(__file__).resolve().parents[2]/'dsh-runtime/bin/galaxy-cli'


class CliErrors(unittest.TestCase):
    def invoke(self,error):
        out=io.StringIO()
        with patch.dict(os.environ,{'GALAXY_BRIDGE_URL':'http://127.0.0.1:1234'}), \
             patch.object(sys,'argv',[str(CLI),'time','now','--input','{}']), \
             patch('urllib.request.urlopen',side_effect=error),patch('sys.stdout',out):
            with self.assertRaises(SystemExit) as stopped:runpy.run_path(str(CLI),run_name='__main__')
        self.assertEqual(stopped.exception.code,1)
        return json.loads(out.getvalue())['error']

    def test_pending_choice_http_error_preserves_real_code_and_message(self):
        payload=json.dumps({'error':{'type':'answer_required','message':'等待用户回答'}}).encode()
        error=self.invoke(HTTPError('http://fixture',409,'Conflict',{},io.BytesIO(payload)))
        self.assertEqual(error,{'code':'answer_required','message':'等待用户回答'})

    def test_non_json_http_error_does_not_expose_body(self):
        error=self.invoke(HTTPError('http://fixture',503,'Unavailable',{},io.BytesIO(b'<html>private diagnostic</html>')))
        self.assertEqual(error['code'],'gateway_http_error');self.assertNotIn('private',str(error))

    def test_timeout_is_distinct_from_connection_failure(self):
        self.assertEqual(self.invoke(socket.timeout())['code'],'gateway_timeout')
        self.assertEqual(self.invoke(URLError('refused'))['code'],'gateway_unavailable')
