"""Compatibility response for the removed category-prompt editor.

Legacy database records are not loaded or injected. Instructions now belong to
individual tools and their generated manual, not workspace category overrides.
"""
from .auth import AuthFailure


class ToolPrompts:
    def __init__(self, directory):
        pass

    def settings(self, user):
        return {'categories': [], 'mode': 'manual', 'editable': False,
                'manual_url': '/api/v1/galaxy-cli/manual'}

    def save(self, user, category, prompt):
        raise AuthFailure('tool_prompts_removed', '工具分类提示词已移除，请查看 Galaxy CLI 说明书。', 410)

    def messages(self, user, permissions):
        return []
