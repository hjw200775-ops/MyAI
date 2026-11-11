"""Presentation only: does not grant permission or change delivery gates."""
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class ProactiveStatus:
    code: str
    text: str
    paused: bool = True


TEXT = {
    'model_empty_response': '模型返回空正文，本次未发送；这不表示模型选择沉默',
    'model_refused': '模型拒绝了本次输出，本次未发送',
    'model_response_incomplete': '模型响应不完整或格式无法识别，本次未发送',
    'empty_expression': '这次只有动作描述，没有可交流的正文，未发送；稍后重新组织',
    'repeated_expression': '这次表达重复了已经说过的内容，未发送；稍后重新组织',
    'malformed_expression': '这次表达含有格式残留，未发送；稍后重新组织',
    'ungrounded_expression': '这次表达没有对应新的生活进展，未发送；稍后重新组织',
    'abstract_expression': '这次表达偏抽象，未发送；稍后重新组织',
    'selected_no_expression': '已选中分享内容，但模型没有生成正文，稍后重新组织',
    'invited_no_expression': '模型没有完成这次受邀表达，正在等待重新生成',
    'invalid_output': '主动正文格式或内容不合要求，本次未发送',
    'review_invalid_output': '独立审核返回格式不合要求，本次未发送',
    'review_uncertain': '独立审核未能确认内容，本次未发送',
    'review_unavailable': '独立审核请求失败，本次未发送',
    'policy_denied': '独立审核未批准这条内容，本次未发送',
    'provider_unavailable': '主动消息模型请求失败，本次未发送',
    'generation_failed': '主动消息生成失败，本次未发送',
    'generation_timeout': '主动消息请求超时，本次已取消，迟到结果不会发送',
    'silent': '模型本次选择沉默，没有发送消息',
    'background_disabled': '按你的后台设置暂缓主动交流；回到 MyAI 窗口后继续评估',
    'burst_fuse': '短时间主动消息过多，暂缓发送；现有聊天记录保留',
    'night_mode': '夜间降低闲聊频率，有明确动机时仍可留下消息',
    'motivation_wait': '继续想想；有合适的话题再来找你',
    'away': '等你回到电脑旁再交流',
    'autonomy_state_invalid': '交流状态或时间待核对，主动发送已暂停',
    'cooldown': '发送间隔冷却中，暂不发送主动消息',
    'restart_cooldown': '重启恢复冷却中，暂不发送主动消息',
    'cross_day_observation': '跨日或恢复观察期内，暂不发送主动消息',
    'resume_observation': '应用恢复后的观察期内，暂不发送主动消息',
    'reconciliation_cooldown': '对账后的恢复冷却中，暂不发送主动消息',
    'midnight_guard': '日期切换保护中，稍后重新检查',
    'daily_limit': '今日主动发送安全上限已触发',
    'unanswered': '未回复保护：暂不发送新的主动消息',
    'topic_boundary': '话题边界生效：当前主动话题不获允许',
    'topic_feedback': '已收到不同意见，暂不主动重复这个观点',
    'low_attention': '当前话题注意力不足，本次保持安静',
    'attention_invalid': '话题注意力时间或策略状态待核对，主动交流已暂停',
    'low_social_drive': '当前交流倾向较低，本次保持安静',
    'low_motivation': '有关注的话题，但当前主动动机不足',
    'social_state_invalid': '交流倾向的时间或策略状态待核对，主动交流已暂停',
    'user_disabled': '你已关闭主动交流',
    'disabled': '主动交流已关闭',
    'notice': '等待首次主动交流说明确认',
    'cleanup': '旧请求失效清理中，暂不发送主动消息',
    'busy': '按你的忙碌设置暂停主动交流',
    'mute': '按你的静音设置暂停主动交流',
    'clock_rollback': '系统时间早于已确认时间，主动交流已暂停',
    'clock_discontinuity': '系统时间变化待核对，主动交流已暂停',
    'clock_recovery_review_required': '系统时间恢复待核对，主动交流已暂停',
    'clock_still_before_high_water': '系统时间仍早于已确认时间，继续暂停',
    'unknown_commit': '发送结果待对账，所有主动发送已暂停',
    'reconciliation_required': '发送账本待对账，所有主动发送已暂停',
    'integrity_or_boundary_review_required': '发送账本完整性待检查，所有主动发送已暂停',
    'commit_boundary_review_required': '提交时间边界待复核，所有主动发送已暂停',
    'invalid_time_or_ledger': '时间或发送账本无效，主动交流已暂停',
    'presence_storage_failed': '边界或控制未能保存，主动交流保持暂停',
    'database_busy': '数据库暂不可用，主动交流已暂停；请稍后重试',
    'unexpected_error': '主动交流内部处理失败，已暂停；请稍后重试',
    'control_changed': '主动控制已变化，等待重新评估',
    'stale_request': '旧请求已失效，等待重新评估',
    'quiet_hours': '处于静默时段，暂不发送主动消息',
    'draft': '等待你完成当前输入',
    'reply_in_progress': '正在回复你的消息，暂缓主动交流',
    'window_hidden': '窗口状态尚不可用，等待窗口恢复后继续评估',
    'preview': '自主交流仅预览：不会发送消息',
    'provider_fault': '模型配置或认证需检查，保存模型设置后再试',
    'waiting_local_model': '等待本地模型恢复',
    'policy_blocked': '当前候选未通过发送许可检查',
}

# Ordinary waiting is an enabled policy evaluating its next opportunity.
# These presentation flags never grant permission or bypass runtime checks.
WAITING_CODES = frozenset({
    'model_empty_response','model_refused','model_response_incomplete',
    'empty_expression','repeated_expression','malformed_expression','ungrounded_expression','selected_no_expression','abstract_expression',
    'invited_no_expression',
    'invalid_output','review_invalid_output','review_uncertain','review_unavailable',
    'policy_denied','provider_unavailable','generation_failed','generation_timeout','silent',
    'cooldown','restart_cooldown','cross_day_observation','resume_observation',
    'reconciliation_cooldown','midnight_guard','unanswered','low_attention',
    'low_social_drive','low_motivation','motivation_wait','night_mode','away',
    'draft','reply_in_progress','window_hidden','control_changed','stale_request',
})


def pause_status(code, until=None):
    code = code if code in TEXT else 'policy_blocked'
    text = TEXT[code]
    if code in ('busy','mute'):
        if until is not None and 0 < until < 253402300799:
            text += '，至 ' + datetime.fromtimestamp(until).astimezone().isoformat(timespec='minutes')
        else:
            text += '，等待明确截止时间或由你解除'
    return ProactiveStatus(code,text,code not in WAITING_CODES)


def delivery_status(reason):
    aliases = {
        'reconciliation_required':'reconciliation_required',
        'boundary_review_required':'commit_boundary_review_required',
        'requires_reconciliation':'reconciliation_required',
        'source_or_context_changed':'stale_request',
        'stale_final_review':'stale_request', 'disabled_stale_or_empty':'stale_request',
        'monotonic_expiry':'stale_request', 'inactive_action':'stale_request',
        'action_changed':'stale_request','action_target_changed':'stale_request',
        'deleted_conversation':'stale_request','another_instance':'policy_blocked',
        'receipt_missing':'reconciliation_required',
    }
    return pause_status(aliases.get(reason,reason))


def switch_label(enabled, *, available=True, notice=True, blocked=False, paused=False, preview=False):
    if not enabled:
        return '主动陪伴 · 已关闭'
    if not available or not notice or blocked or (paused and not preview):
        return '主动陪伴 · 已暂停'
    return '主动陪伴 · 仅预览' if preview else '主动陪伴 · 已开启'
