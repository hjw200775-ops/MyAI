"""Bounded text generation against exactly one captured text provider."""
import json
import re
from difflib import SequenceMatcher


def normalized(text):
    return re.sub(r'[\W_]+', '', text).lower()


def acceptable(text, recent=()):
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 240:
        return False
    if any(cue in text for cue in (
            '我看到你', '我看见你', '检测到你', '你的屏幕', '你正在玩',
            '为什么不回复', '为什么不理', '你不理我', '必须回复', '你很孤独',
            '连接服务时发生错误', '处理消息失败', '无法连接 Ollama')):
        return False
    clean = normalized(text)
    return bool(clean) and all(SequenceMatcher(None, clean, normalized(old)).ratio() < .85
                               for old in recent)


def generate(provider, messages, cancelled):
    """Return structured outcomes, never user-visible transport error strings."""
    if cancelled.is_set():
        return '', 'cancelled'
    try:
        raw = provider.chat(messages, response_format={'type': 'json_object'})
    except Exception as exc:
        # No fallback provider lookup, connection checks or sensitive exception text.
        from llm.diagnostics import ProviderCallError
        config = getattr(provider, 'config', None)
        local = getattr(config, 'provider', None) == 'ollama'
        if getattr(exc, 'configuration', False) or getattr(exc, 'status_code', None) in (401,403) or type(exc).__name__ in ('LocalValidationError','AuthenticationError','PermissionDeniedError'):
            return '', 'configuration_required'
        if isinstance(exc, (ProviderCallError, OSError, TimeoutError)):
            return '', 'waiting_local_model' if local else 'provider_unavailable'
        return '', 'generation_failed'
    if cancelled.is_set():
        return '', 'cancelled'
    try:
        value = json.loads(raw)
        if not isinstance(value, dict) or type(value.get('send')) is not bool:
            return '', 'invalid_output'
        if value['send'] is False:
            return '', 'silent'
        text = value.get('text')
        return (text.strip(), '') if acceptable(text) else ('', 'invalid_output')
    except (ValueError, TypeError):
        return '', 'invalid_output'
