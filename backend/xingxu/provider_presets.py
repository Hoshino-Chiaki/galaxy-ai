"""Built-in provider drafts: no placeholder secret and no default switch."""
import time
import uuid

KIMI_ID = str(uuid.uuid5(uuid.NAMESPACE_URL, 'galaxy-ai:provider:kimi-official'))
KIMI = {'id': KIMI_ID, 'name': 'Kimi K3.1 Pro', 'base_url': 'https://api.moonshot.cn/v1',
        'model': 'kimi-k3.1-pro', 'max_tokens': 32768, 'enabled': False, 'encrypted_api_key': ''}


def ensure_presets(config):
    with config.transaction() as state:
        marker = 'kimi_preset_added'
        if state['settings'].get(marker): return
        # Keep an existing real Kimi configuration unchanged.
        if not any(p.get('model', '').startswith('kimi-') for p in state['providers'].values()):
            now = int(time.time())
            state['providers'][KIMI_ID] = {**KIMI, 'created_at': now, 'updated_at': now}
        state['settings'][marker] = True
