from threading import RLock
from weakref import finalize

def _close_client(client):
    try:
        client.close()
    except Exception:
        pass

from typing import TYPE_CHECKING, Any, Mapping, Sequence
from .base import LLMProvider, Message, VisionNotSupportedError
from .config import LLMConfig, text_configuration_issue
from .diagnostics import ProviderCallError, empty_response_error

if TYPE_CHECKING:
    from openai import OpenAI


class DeepSeekProvider(LLMProvider):
    def __init__(self, config: LLMConfig):
        self.config = config
        self._client_lock = RLock()
        self._client: "OpenAI | None" = None

    def _get_client(self) -> "OpenAI":
        issue = text_configuration_issue(self.config)
        if issue:
            raise ProviderCallError(issue, configuration=True)
        with self._client_lock:
            if self._client is None:
                try:
                    from openai import OpenAI
                except ImportError as exc:
                    raise RuntimeError("缺少 openai 依赖，请先安装 requirements.txt。") from exc
                self._client = OpenAI(api_key=self.config.api_key, base_url=self.config.base_url)
                finalize(self, _close_client, self._client)
        return self._client

    def chat(self, messages: Sequence[Message], *, response_format: Mapping[str, Any] | None = None,
             timeout: float | None = None) -> str:
        if any(isinstance(message.get("content"), list) for message in messages):
            raise VisionNotSupportedError(
                "当前 DeepSeek 文本 Provider 未配置图片能力，请设置独立的 Vision Provider。"
            )
        request: dict[str, Any] = {
            "model": self.config.model,
            "messages": list(messages),
            "timeout": timeout or self.config.timeout,
        }
        request["extra_body"] = {
    "thinking": {
        "type": "disabled"
            }
        }
        if response_format is not None:
            request["response_format"] = dict(response_format)
            if response_format.get('type') == 'json_object':
                # JSON mode is a transport constraint, not a substitute for an
                # explicit output instruction. Some review callers have only
                # field names, so the API rejects their otherwise valid request.
                instruction='本次使用 JSON 输出模式。只输出有效 JSON 对象，字段与取值遵守本次任务要求，不输出 Markdown 或空白占位。'
                copied=[dict(m) for m in messages]
                if copied and copied[0].get('role')=='system':
                    copied[0]['content'] += '\n'+instruction
                else:
                    copied.insert(0,{'role':'system','content':instruction})
                request['messages']=copied
        response = self._get_client().chat.completions.create(**request)
        try:
            choice = response.choices[0]
            message = choice.message
            content = message.content
        except (AttributeError, IndexError, TypeError):
            raise ProviderCallError("DeepSeek 返回了无法识别的响应，请稍后重试。", code='invalid_response') from None
        if not isinstance(content, str) or not content.strip():
            raise empty_response_error('DeepSeek',finish_reason=getattr(choice,'finish_reason',None),
                thinking=getattr(message,'reasoning_content',None),refusal=getattr(message,'refusal',None))
        return content.strip()
