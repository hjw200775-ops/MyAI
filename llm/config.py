import os
import sys
from pathlib import Path
from dataclasses import dataclass, field
import math

DEEPSEEK_VISION_MODEL = "deepseek-v4-flash-vision-exp"

try:
    from dotenv import load_dotenv
except ImportError:  # 基础导入/离线测试不强制要求第三方依赖。
    load_dotenv = None

def _load_environment() -> None:
    # Explicit project path avoids discovering unrelated parent .env files.
    if load_dotenv is not None and os.getenv("MYAI_LOAD_DOTENV", "1") != "0":
        root = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
                else Path(__file__).resolve().parents[1])
        load_dotenv(root / ".env")


# Preserve startup configuration loading; tests explicitly disable it.
_load_environment()


def text_configuration_issue(config) -> str:
    """Local preflight only; never echo credentials or contact a provider."""
    if config.provider != "deepseek":
        return ""
    key = (config.api_key or "").strip()
    if not key or key.lower() in {
        "your_deepseek_api_key_here", "your_api_key_here", "your_key_here",
    }:
        return (
            "DeepSeek 配置未完成：DEEPSEEK_API_KEY 未设置或仍为模板占位值。\n"
            "请将 MyAI 项目根目录的 .env.example 复制为 .env，填写自己的密钥后重启。"
            "确认文件名是 .env，而不是 .env.txt；.env.example 仅是模板。\n"
            "也可通过系统环境变量提供 DEEPSEEK_API_KEY，无需创建 .env。"
            "若只使用本地模型，可在设置中切换为 Ollama。"
        )
    return ""


def _positive_float(raw: str | None, default: float) -> float:
    try:
        value = float(raw) if raw is not None else default
    except (TypeError, ValueError):
        return default
    return value if math.isfinite(value) and value > 0 else default


def _bounded_int(raw: str | None, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(raw) if raw is not None else default
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def _boolean(raw: str | None, default: bool) -> bool:
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    return default


def _ollama_sampling(model):
    # The 2B companion profile needs grounded short turns. Its model-file
    # presence penalty otherwise pushes continuations away from named objects.
    small = model.rsplit('/', 1)[-1].lower() == 'qwen3.5:2b'
    result = {}
    for name, default, low, high in (('temperature', .65 if small else None, 0., 2.),
                                   ('presence_penalty', 0. if small else None, -2., 2.)):
        raw = os.getenv('OLLAMA_'+name.upper())
        try:
            value = float(raw) if raw is not None else default
            if value is not None and (not math.isfinite(value) or not low <= value <= high):
                value = default
        except (TypeError, ValueError):
            value = default
        result[name] = value
    return result


@dataclass(frozen=True)
class LLMConfig:
    provider: str = "deepseek"
    api_key: str | None = field(default=None, repr=False)
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-flash"
    timeout: float = 30.0
    keep_alive: str = "10m"
    num_ctx: int = 4096
    think: bool = False
    temperature: float | None = None
    presence_penalty: float | None = None

    @classmethod
    def from_env(cls) -> "LLMConfig":
        _load_environment()
        # TEXT_PROVIDER is the V1.4 public setting. Keep the old name as a
        # fallback so an existing V1.3 .env continues to select DeepSeek.
        provider = os.getenv("TEXT_PROVIDER")
        if provider is None:
            provider = os.getenv("MYAI_LLM_PROVIDER", "deepseek")
        provider = provider.strip().lower()
        if provider not in {"deepseek", "ollama"}:
            provider = "deepseek"
        if provider == "ollama":
            return cls(
                provider=provider,
                api_key=None,
                base_url=os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").strip(),
                model=os.getenv("OLLAMA_MODEL", "qwen3.5:2b").strip(),
                timeout=_positive_float(
                    os.getenv("OLLAMA_TIMEOUT", os.getenv("MYAI_LLM_TIMEOUT")), 60.0
                ),
                keep_alive=os.getenv("OLLAMA_KEEP_ALIVE", "10m").strip() or "10m",
                num_ctx=_bounded_int(os.getenv("OLLAMA_NUM_CTX"), 4096, 512, 32768),
                think=_boolean(os.getenv("OLLAMA_THINK"), False),
                **_ollama_sampling(os.getenv("OLLAMA_MODEL", "qwen3.5:2b").strip()),
            )
        return cls(
            provider=provider,
            api_key=os.getenv("DEEPSEEK_API_KEY"),
            base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").strip(),
            model=os.getenv("DEEPSEEK_MODEL", "deepseek-flash").strip(),
            timeout=_positive_float(os.getenv("MYAI_LLM_TIMEOUT"), 30.0),
        )

    @classmethod
    def from_settings(cls, settings) -> "LLMConfig":
        """Combine non-secret user choices with secrets/runtime tuning from env."""
        _load_environment()
        if settings.text_provider == "ollama":
            return cls(
                provider="ollama",
                api_key=None,
                base_url=settings.ollama_base_url,
                model=settings.ollama_model,
                timeout=_positive_float(
                    os.getenv("OLLAMA_TIMEOUT", os.getenv("MYAI_LLM_TIMEOUT")), 60.0
                ),
                keep_alive=os.getenv("OLLAMA_KEEP_ALIVE", "10m").strip() or "10m",
                num_ctx=_bounded_int(os.getenv("OLLAMA_NUM_CTX"), 4096, 512, 32768),
                think=_boolean(os.getenv("OLLAMA_THINK"), False),
                **_ollama_sampling(settings.ollama_model),
            )
        return cls(
            provider="deepseek",
            api_key=os.getenv("DEEPSEEK_API_KEY"),
            base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").strip(),
            model=os.getenv("DEEPSEEK_MODEL", "deepseek-flash").strip(),
            timeout=_positive_float(os.getenv("MYAI_LLM_TIMEOUT"), 30.0),
        )


@dataclass(frozen=True)
class VisionConfig:
    provider: str = "deepseek"
    api_key: str | None = field(default=None, repr=False)
    base_url: str = "https://api.deepseek.com"
    model: str = DEEPSEEK_VISION_MODEL
    timeout: float = 120.0

    @classmethod
    def from_env(cls) -> "VisionConfig":
        _load_environment()
        provider = os.getenv("MYAI_VISION_PROVIDER", "deepseek").strip().lower()
        is_openai = provider == "openai"
        api_key = os.getenv("OPENAI_API_KEY" if is_openai else "DEEPSEEK_API_KEY")
        raw_model = os.getenv("OPENAI_VISION_MODEL" if is_openai else "DEEPSEEK_VISION_MODEL")
        if is_openai:
            model = (raw_model or "gpt-5.4-mini").strip()
        else:
            # DeepSeek currently exposes one Chat Completions vision model.  A
            # typo here (or accidentally pasting the API key into this field)
            # otherwise reaches the server as a misleading HTTP 400.  Keep the
            # secret untouched in the environment, but never use it as a model.
            candidate = (raw_model or DEEPSEEK_VISION_MODEL).strip()
            model = candidate if candidate == DEEPSEEK_VISION_MODEL else DEEPSEEK_VISION_MODEL
        return cls(
            provider=provider,
            api_key=api_key,
            base_url=os.getenv("OPENAI_BASE_URL" if is_openai else "DEEPSEEK_BASE_URL",
                               "https://api.openai.com/v1" if is_openai else "https://api.deepseek.com").strip(),
            model=model,
            timeout=_positive_float(os.getenv("MYAI_VISION_TIMEOUT"), 120.0),
        )
