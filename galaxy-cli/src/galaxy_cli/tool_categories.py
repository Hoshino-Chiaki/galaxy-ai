"""Display groups only; category prompt injection has been removed."""
CATEGORY_LABELS = {
    'skill': 'Skills', 'account': '我的账号', 'clawbot': 'ClawBot 微信',
    'schedule': '任务调度', 'task': '任务系统', 'erp': 'ERP', 'interaction': '交互',
    'jushuitan': '聚水潭', 'message': '站内私信', 'youzan': '有赞', 'gjp': '管家婆',
    'feishu': '飞书', 'excel': 'Excel', 'file': '文件', 'time': '时间', 'general': '通用',
}


def category_label(category):
    return CATEGORY_LABELS.get(category, category)
