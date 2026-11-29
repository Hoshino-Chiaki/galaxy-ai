"""Legacy category prompts stay disabled even if old files still exist."""
import json
import pytest
from xingxu.tool_prompts import ToolPrompts
from xingxu.auth import AuthFailure


def test_legacy_records_are_not_read_or_injected(tmp_path):
    (tmp_path / 'tool-prompts.json').write_text(json.dumps({'unexpected': 'invalid legacy data'}))
    prompts = ToolPrompts(tmp_path)
    user = {'workspace_id': 'a', 'permissions': ['tools:galaxy_cli', 'galaxy:help', 'task:har:read']}
    assert prompts.messages(user, {'task.har': 'task:har:read'}) == []
    assert prompts.settings(user)['categories'] == []
    assert 'invalid legacy data' in (tmp_path / 'tool-prompts.json').read_text()


def test_old_editor_cannot_reactivate_prompts(tmp_path):
    prompts = ToolPrompts(tmp_path)
    with pytest.raises(AuthFailure) as error:
        prompts.save({'workspace_id': 'a'}, 'task', 'do not inject')
    assert error.value.status == 410
    assert not (tmp_path / 'tool-prompts.json').exists()
