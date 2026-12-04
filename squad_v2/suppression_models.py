"""Thunder model identities, selection guide, and runtime status presentation."""

import math

CLASSIC_MODEL = 's00'
DEFAULT_MODEL = 'round9_e5'
SUPPRESSION_CAPTURE_SHAPES = ((1080, 1920, 3), (1440, 2560, 3))
MODEL_THRESHOLDS = {
    CLASSIC_MODEL: 0.85,
    'round9_e5': 0.8793767146411676,
    'round11_e5': 0.7140057879359021,
}
GROUND_DUST_WARNING = '自己射击地面产生的扬尘可能被误报为压制。'
MODEL_CHOICES = (
    {
        'value': CLASSIC_MODEL,
        'label': '雷霆 1.0',
        'short_label': '雷霆 1.0',
        'p': '70.3%',
        'n': '98.6%',
        'recommended': True,
        'warnings': (
            '【高风险】RPG 等具有大圆形黑色边框的瞄具，在已测试的相应场景中几乎 100% 触发误报。',
            '【强烈不推荐】启用 ASR 反馈曲线时选择雷霆 1.0。此模型容易漏掉微弱压制，持续压制期间也容易发生识别中断。',
        ),
        'guide': (
            ('常规游戏场景可优先尝试雷霆 1.0。', False),
            ('优势：稳定、日常误报较少。在大多数已测试的常规游戏场景中，雷霆 1.0 的误报非常少。除少数特定场景外，整体识别表现较为稳定。', False),
            ('已知问题', False),
            ('• RPG 等具有大圆形黑色边框的瞄具，在已测试的相应场景中几乎 100% 触发误报。', True),
            ('• 容易漏掉微弱压制。\n• 持续受到压制时，容易出现识别中断，导致反馈断断续续。', False),
            ('强烈不推荐启用 ASR 反馈曲线的玩家选择此模型。', True),
            ('由于持续识别容易中断，可能导致反馈提前结束，或在重新识别到压制时反复触发初始冲击。', False),
            ('适合更看重常规游戏场景下低误报表现，且不经常使用上述特殊瞄具的玩家。', False),
        ),
    },
    {
        'value': 'round9_e5',
        'label': '雷霆 2.0 · 平衡增强',
        'short_label': '平衡增强',
        'p': '87.4%',
        'n': '98.8%',
        'recommended': False,
        'warnings': (
            GROUND_DUST_WARNING,
            '【已知风险】历史测试中出现过最长连续 6.6 秒的错误报警。',
        ),
        'guide': (
            ('已知问题', False),
            (GROUND_DUST_WARNING, True),
            ('• 历史正常画面中出现过连续 6.6 秒的错误报警。', True),
            ('• 在部分极微弱压制场景中可能完全漏检。', False),
            ('在已复核的 RPG/光瞄确认正常片段中，未出现对应误报。具体高风险画面类型待补充。', False),
            ('适合希望在压制检出能力与误报控制之间取得平衡的玩家。', False),
        ),
    },
    {
        'value': 'round11_e5',
        'label': '雷霆 2.0 · 高灵敏',
        'short_label': '高灵敏',
        'p': '90.4%',
        'n': '98.4%',
        'recommended': False,
        'warnings': (
            GROUND_DUST_WARNING,
            '【已知风险】部分黑框瞄具及导弹尾焰干扰场景已经确认会出现误报。',
            '【已知风险】历史测试中出现过最长连续 8.8 秒的错误报警。',
        ),
        'guide': (
            ('更注重真实压制检出，但并非没有误报。', False),
            ('已知问题', False),
            (GROUND_DUST_WARNING, True),
            ('• 历史正常画面中出现过连续 8.8 秒的错误报警。', True),
            ('• 已确认在部分黑框瞄具、尾焰干扰画面中出现误报。', True),
            ('• 部分真实压制事件仍可能完全漏检。', False),
            ('在已复核的 RPG/光瞄确认正常片段中，未出现对应误报。具体高频触发条件待补充。', False),
            ('适合更看重压制检出能力，并且能够接受较高误报风险的玩家。', False),
        ),
    },
)
MODELS_BY_ID = {model['value']: model for model in MODEL_CHOICES}
GUIDE_INTRO = (
    '压制检出率（P）越高越好。它表示真实压制采样画面中被正确识别的比例。'
    'P = 90% 表示每 100 个真实压制采样画面中约有 90 个检出、10 个漏检。\n\n'
    '正常画面识别率（N）越高越好。它表示正常采样画面中被正确判断为正常的比例。'
    'N = 99% 表示每 100 个正常采样画面中约有 99 个判断正确、1 个错误报警。\n\n'
    '三款模型使用同一批最终留出测试，共 239 个真实压制采样点和 1,261 个正常采样点。'
    '这些比例按采样画面统计，不能用来衡量完整压制事件的识别成功率。'
)
GUIDE_NOTE = (
    '以上百分比代表该测试集的表现，不保证在所有武器、地图和游戏场景中达到相同水平。'
    '已知问题根据历史测试及人工复核整理，不能覆盖全部误报和漏检。'
    'RPG 等特殊瞄具的高误报描述仅适用于已测试的对应画面条件。'
)


def model_label(model_id, show_prefix=True):
    return MODELS_BY_ID[model_id]['label' if show_prefix else 'short_label']


def model_choices(show_prefix=True):
    return [
        dict(model, label=model_label(model['value'], show_prefix),
             warnings=list(model['warnings']),
             guide=[dict(text=paragraph, warning=warning) for paragraph, warning in model['guide']])
        for model in MODEL_CHOICES
    ]


def model_guide():
    sections = []
    for model in MODEL_CHOICES:
        label = model['label'] + ('｜经典模式' if model['value'] == CLASSIC_MODEL else '')
        paragraphs = [f"## {label}", f"压制检出率（P）{model['p']} · 正常画面识别率（N）{model['n']}"]
        paragraphs.extend(('**警告** ' if warning else '') + paragraph.replace('• ', '- ')
                          for paragraph, warning in model['guide'])
        sections.append('\n\n'.join(paragraphs))
    return '\n\n'.join(('# 雷霆压制识别（BETA）｜模型选择指南', GUIDE_INTRO, *sections, GUIDE_NOTE)) + '\n'


def suppression_allowed(cfg):
    return cfg['operation_mode'] != 'vehicle'


def suppression_output_enabled(cfg):
    return suppression_allowed(cfg) and cfg['suppression_feedback_enabled']


def status_for_ui(cfg, observation, feedback, *, desired, running, show_prefix=True):
    model_id = cfg['suppression_model']
    if observation.get('model', model_id) != model_id:
        observation = {}

    state = observation.get('state')
    age = observation.get('frame_age_ms')
    fresh = isinstance(age, (int, float)) and 0 <= age <= 1000
    detail = ''
    allowed = suppression_allowed(cfg)
    if not allowed:
        state, caption = 'unavailable', '载具模式停用压制识别'
    elif not cfg['suppression_enabled']:
        state, caption = 'disabled', '识别关闭'
    elif state == 'error':
        caption = '识别异常'
        detail = observation.get('reason', '')
    elif not observation.get('model_ready'):
        state, caption = 'loading', '正在加载模型'
    elif not desired:
        state, caption = 'ready', '模型就绪 · 等待开始'
    elif not running or not fresh or state not in ('present', 'absent', 'uncertain'):
        state, caption = 'waiting', '等待有效画面'
        detail = observation.get('reason', '') if observation.get('state') not in ('present', 'absent', 'uncertain') else ''
    else:
        caption = {'present': '识别到压制', 'absent': '未识别到压制', 'uncertain': '压制状态不确定'}[state]

    score = observation.get('score') if state in ('present', 'absent', 'uncertain') else None
    if not isinstance(score, (int, float)) or not math.isfinite(score):
        score = None
    output_active = allowed and running and feedback.get('active') and feedback.get('event') in (
        'suppression', 'bleeding_suppression',
    )
    feedback_label = ('压制反馈输出中' if output_active else
                      '压制反馈已启用' if suppression_output_enabled(cfg) else
                      '仅观察' if allowed else '')
    ready = bool(observation.get('model_ready')) and state not in ('disabled', 'unavailable', 'error')
    return dict(model=model_id, label=model_label(model_id, show_prefix), model_ready=ready, state=state,
                caption=caption, detail=detail,
                feedback=feedback_label, score=score, threshold=MODEL_THRESHOLDS[model_id])


def open_observer(model_id, adapter_index=-1):
    from .config import resources

    if model_id == CLASSIC_MODEL:
        from .suppression import SuppressionObserver
        return SuppressionObserver(resources() / 'model/suppression_thunder3', adapter_index)
    if model_id not in MODELS_BY_ID:
        raise ValueError('雷霆模型无效')

    from .suppression_e5 import EnhancedObserver
    return EnhancedObserver(
        resources() / 'model/suppression_thunder2' / f'{model_id}_directml.json',
        adapter_index,
        MODEL_THRESHOLDS[model_id],
    )
