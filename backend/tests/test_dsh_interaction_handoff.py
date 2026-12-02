"""Question receipts must survive the shell without running the model early."""
import asyncio
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from xingxu.auth import AuthFailure
from xingxu.chat_runs import ChatRuns
from xingxu.dsh_runtime import DshTurn
from xingxu.tool_context import ExecutionContext
from xingxu.tools import GalaxyDispatcher

BODY={'questions':[{'id':'scope','title':'选择范围','options':[{'id':'one','label':'一店'},{'id':'all','label':'全部'}]}]}
USER={'id':'owner','workspace_id':'company','permissions':['ai:chat','tools:galaxy_cli','galaxy:help']}


class DeferredQuestions(unittest.IsolatedAsyncioTestCase):
    async def test_receipt_polls_real_question_then_only_valid_answer_releases_model(self):
        with tempfile.TemporaryDirectory() as folder:
            runs=ChatRuns();run=runs.begin(USER,uuid.uuid4());run.interactive_questions=True
            dispatcher=GalaxyDispatcher(Path(folder),authorize=lambda _: {'user':USER})
            ai=SimpleNamespace(dispatcher=dispatcher,runs=runs,
                _model_message=AsyncMock(return_value=({'content':'已按选择继续'}, {}, '')))
            turn=DshTurn(ai,ExecutionContext(USER['id'],USER['workspace_id'],tuple(USER['permissions']),'chat','session'),
                {'model':'fixture','base_url':'https://example.com'},run=run,progress={},thinking=False,reasoning_effort=None)
            turn.system_prompt='当前任务';turn.response=AsyncMock()
            model=None
            try:
                receipt=await asyncio.wait_for(turn.cli({'args':['interaction','ask','--input',json.dumps(BODY)]},defer_interaction=True),1)
                self.assertEqual(receipt['status'],'awaiting_input')
                state=runs.status(USER,run.key[-1])
                self.assertEqual(receipt['interaction_id'],state['interaction']['id'])
                self.assertEqual(state['phase'],'waiting')
                with self.assertRaises(AuthFailure) as blocked:
                    await turn.cli({'args':['time','now','--input','{}']},defer_interaction=True)
                self.assertEqual(blocked.exception.code,'answer_required')
                model=asyncio.create_task(turn.model({'messages':[{'role':'user','content':'继续'}]},None))
                await asyncio.sleep(.03);ai._model_message.assert_not_awaited()
                with self.assertRaises(AuthFailure):
                    runs.answer({**USER,'id':'stranger'},run.key[-1],receipt['interaction_id'],[{'question_id':'scope','option_id':'all'}])
                self.assertFalse(model.done())
                runs.answer(USER,run.key[-1],receipt['interaction_id'],[{'question_id':'scope','option_id':'one'}])
                await asyncio.wait_for(model,1)
                self.assertIsNone(turn.pending_interaction);self.assertIsNone(run.interaction)
                self.assertEqual(turn.events[-1]['result']['answers'][0]['answer'],'一店')
                policy=turn.with_system_policy({})['system']
                self.assertIn('一店',policy);self.assertIn('本轮选择框已收到的真实回答',policy)
                self.assertEqual(ai._model_message.await_count,1)
            finally:
                if model and not model.done():model.cancel();await asyncio.gather(model,return_exceptions=True)
                if turn.pending_interaction:
                    turn.pending_interaction.cancel();await asyncio.gather(turn.pending_interaction,return_exceptions=True)
                runs.finish(run)

    async def test_failed_question_is_immediate_and_does_not_leave_a_pending_wait(self):
        ai=SimpleNamespace();run=SimpleNamespace(interactive_questions=True,interaction=None)
        turn=DshTurn(ai,ExecutionContext('u','w',(),'c','s'),{},run=run,progress={},thinking=False,reasoning_effort=None)
        turn._cli=AsyncMock(return_value={'error':{'code':'invalid_input','message':'invalid'}})
        result=await turn.cli({'args':['interaction','ask','--input','{}']},defer_interaction=True)
        self.assertEqual(result['error']['code'],'invalid_input');self.assertIsNone(turn.pending_interaction)

    async def test_cancelling_detached_wait_cleans_question_and_never_supplies_an_answer(self):
        with tempfile.TemporaryDirectory() as folder:
            runs=ChatRuns();run=runs.begin(USER,uuid.uuid4());run.interactive_questions=True
            dispatcher=GalaxyDispatcher(Path(folder),authorize=lambda _: {'user':USER})
            turn=DshTurn(SimpleNamespace(dispatcher=dispatcher,runs=runs),
                ExecutionContext(USER['id'],USER['workspace_id'],tuple(USER['permissions']),'chat','session'),{},
                run=run,progress={},thinking=False,reasoning_effort=None)
            await turn.cli({'args':['interaction','ask','--input',json.dumps(BODY)]},defer_interaction=True)
            pending=turn.pending_interaction;pending.cancel();await asyncio.gather(pending,return_exceptions=True)
            self.assertIsNone(run.interaction);self.assertEqual(turn.interaction_answers,[])
            self.assertEqual(turn.events[-1]['status'],'cancelled')
            runs.finish(run)
