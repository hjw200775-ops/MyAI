"""Bounded text generation against exactly one captured text provider."""
import json
import re
from difflib import SequenceMatcher


def structured_format(provider, properties):
    # Ollama already supports a native schema in its provider adapter. Constrain
    # small local models at decoding, rather than hoping they infer field types.
    if getattr(getattr(provider,'config',None),'provider',None) == 'ollama':
        return {'type':'object','properties':properties,'required':list(properties),'additionalProperties':False}
    return {'type':'json_object'}


def json_object(raw):
    # Accept one whole fenced JSON object, never extract an object from prose or
    # silently repair malformed fields. All semantic/schema checks still apply.
    if isinstance(raw,str):
        fenced = re.fullmatch(r'\s*```(?:json)?\s*\n(.*?)\n```\s*',raw,re.DOTALL)
        if fenced:
            raw = fenced[1]
    return json.loads(raw)


def normalized(text):
    return re.sub(r'[\W_]+', '', text).lower()


def acceptable(text, recent=()):
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 240:
        return False
    if any(cue in text for cue in (
            '我看到你', '我看见你', '检测到你', '你的屏幕', '你正在玩',
            '为什么不回复', '为什么不理', '你不理我', '必须回复', '你很孤独',
            '催我回消息', '催我回复', '催我说话', '你催我', '你催着我',
            '怎么还没来', '怎么还没回', '我都已经等', '我已经等了', '等你两分钟',
            '连接服务时发生错误', '处理消息失败', '无法连接 Ollama')):
        return False
    clean = normalized(text)
    return bool(clean) and all(SequenceMatcher(None, clean, normalized(old)).ratio() < .85
                               for old in recent)


def invitation_issue(text,kind):
    # A scheduled outbound greeting must not turn the user into the visitor.
    # Advisory generation failure only: the normal bounded fresh retry applies.
    if kind=='reminder' and re.search(r'(?:才|又|突然|终于|现在).{0,8}来找我|等(?:了|着)?你|你(?:怎么|咋).{0,6}(?:来|回)',text):
        return 'invalid_output'
    return ''


def provider_failure_reason(provider, exc):
    """Shared safe classification; no probes, fallback provider or error body."""
    from llm.diagnostics import ProviderCallError
    code=getattr(exc,'code',None)
    if code in ('empty_response','response_truncated','model_refused','thinking_only','invalid_response'):
        return 'model_refused' if code=='model_refused' else 'model_empty_response' if code=='empty_response' else 'model_response_incomplete'
    if getattr(exc,'configuration',False) or getattr(exc,'status_code',None) in (401,403) or type(exc).__name__ in ('LocalValidationError','AuthenticationError','PermissionDeniedError'):
        return 'configuration_required'
    if isinstance(exc,(ProviderCallError,OSError,TimeoutError)) or type(exc).__name__ in ('APIConnectionError','APITimeoutError'):
        local=getattr(getattr(provider,'config',None),'provider',None)=='ollama'
        return 'waiting_local_model' if local else 'provider_unavailable'
    return 'generation_failed'


def generate(provider, messages, cancelled, *, required=False, timeout=60):
    """Return structured outcomes, never user-visible transport error strings."""
    if cancelled.is_set():
        return '', 'cancelled'
    try:
        fields = {'send':{'type':'boolean'},'text':{'type':'string','maxLength':240}}
        if required:
            fields['send']['enum'] = [True]
            fields['text']['minLength'] = 1
        raw = provider.chat(messages, response_format=structured_format(provider,fields),timeout=timeout)
    except Exception as exc:
        # No fallback provider lookup, connection checks or sensitive exception text.
        return '', provider_failure_reason(provider,exc)
    if cancelled.is_set():
        return '', 'cancelled'
    try:
        value = json_object(raw)
        if not isinstance(value, dict) or type(value.get('send')) is not bool:
            return '', 'invalid_output'
        if value['send'] is False:
            return '', 'invited_no_expression' if required else 'silent'
        text = value.get('text')
        return (text.strip(), '') if acceptable(text) else ('', 'invalid_output')
    except (ValueError, TypeError):
        return '', 'invalid_output'


def generate_with_empty_recovery(provider, messages, cancelled, *, required=False):
    """Give an empty transport body one fresh attempt inside the same ticket."""
    result = generate(provider, messages, cancelled, required=required, timeout=50)
    if result[1] != 'model_empty_response':
        return result
    retry = [*messages, {'role':'user','content':
        '刚才没有收到正文。根据同一份上下文重新决定，输出完整的 JSON 对象。'
        '选择发送时 text 必须包含实际正文；允许沉默时用 send=false 表达。'}]
    # Both generation calls and the 15s independent review fit the existing
    # worker budget. Cancellation still suppresses the retry and late commit.
    return generate(provider, retry, cancelled, required=required, timeout=35)
