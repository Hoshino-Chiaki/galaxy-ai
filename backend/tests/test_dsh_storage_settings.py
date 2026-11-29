from test_ai import setup
from xingxu.dsh_failures import diagnostic


def test_storage_settings_admin_only_and_round_trip(setup):
    app,client,admin,employee,_=setup
    current=client.get('/api/v1/admin/ai',headers=admin).json()['advanced']
    assert current['dsh_account_storage_mb']==512
    assert current['task_execution_minutes']==15
    changed={**current,'dsh_account_storage_mb':4096,'dsh_workspace_mb':512,'dsh_session_mb':256,'task_execution_minutes':45}
    response=client.put('/api/v1/admin/ai/advanced',headers=admin,json=changed)
    assert response.status_code==200,response.text
    assert app.state.ai.advanced_settings==changed
    assert client.get('/api/v1/admin/ai',headers=admin).json()['advanced']==changed
    assert client.put('/api/v1/admin/ai/advanced',headers=employee,json=changed).status_code==403


def test_invalid_storage_sizes_do_not_replace_settings(setup):
    _,client,admin,_,_=setup
    current=client.get('/api/v1/admin/ai',headers=admin).json()['advanced']
    for value in (0,-1,True,'512',1.5):
        response=client.put('/api/v1/admin/ai/advanced',headers=admin,json={**current,'dsh_account_storage_mb':value})
        assert response.status_code==422
    assert client.get('/api/v1/admin/ai',headers=admin).json()['advanced']==current


def test_execution_time_requires_positive_integer_and_is_saved(setup):
    _,client,admin,employee,_=setup
    current=client.get('/api/v1/admin/ai',headers=admin).json()['advanced']
    for value in (0,-1,False,'30',1.5):
        assert client.put('/api/v1/admin/ai/advanced',headers=admin,
                          json={**current,'task_execution_minutes':value}).status_code==422
    changed={**current,'task_execution_minutes':120}
    assert client.put('/api/v1/admin/ai/advanced',headers=employee,json=changed).status_code==403
    assert client.put('/api/v1/admin/ai/advanced',headers=admin,json=changed).json()==changed
    assert client.get('/api/v1/admin/ai',headers=admin).json()['advanced']['task_execution_minutes']==120


def test_capacity_error_details_are_safe_metadata():
    safe=diagnostic({'stage':'checkpoint','detail':'account_storage_limit','actual_bytes':200,
                     'limit_bytes':100,'path':'/private/secret','raw':'private prompt'})
    assert safe=={'stage':'checkpoint','detail':'account_storage_limit','actual_bytes':200,'limit_bytes':100}
