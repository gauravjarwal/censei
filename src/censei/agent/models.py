"""Builds the language model from whichever provider keys are set."""

import httpx2
from pydantic_ai.models import Model
from pydantic_ai.models.anthropic import AnthropicModel, AnthropicModelSettings
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.profiles import ModelProfile
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.openai_compatible import OpenAICompatibleProvider
from pydantic_ai.settings import ModelSettings

from censei.config import Settings

MAX_OUTPUT_TOKENS = 8_000
REQUEST_TIMEOUT_SECONDS = 60.0


class NoProviderKeyError(RuntimeError):
    """No provider key is set, so no question can be answered."""


# By default the framework rewrites the start of a Haiku conversation when an answer is sent back
# for repair. Claude then sometimes rejects the request, because its earlier reasoning no longer
# matches the conversation. This setting appends instead. See docs/DECISIONS.md, entry 16.
APPEND_ONLY = ModelProfile(supports_inline_system_prompts=True, needs_sealed_system_blocks=False)


def claude(name: str, api_key: str, http_client: httpx2.AsyncClient | None = None) -> Model:
    return AnthropicModel(
        name,
        provider=AnthropicProvider(api_key=api_key, http_client=http_client),
        profile=APPEND_ONLY,
        settings=AnthropicModelSettings(
            max_tokens=MAX_OUTPUT_TOKENS,
            timeout=REQUEST_TIMEOUT_SECONDS,
            anthropic_effort="medium",
            # Readable summaries of the model's reasoning, for the trace viewer.
            anthropic_thinking_display="summarized",
            # The instructions and tools repeat on every call; the conversation only grows.
            anthropic_cache_instructions=True,
            anthropic_cache=True,
        ),
    )


def nvidia(name: str, api_key: str) -> Model:
    return OpenAIChatModel(
        name,
        provider=OpenAICompatibleProvider(
            "nvidia", base_url="https://integrate.api.nvidia.com/v1", api_key=api_key
        ),
        settings=ModelSettings(max_tokens=MAX_OUTPUT_TOKENS, timeout=REQUEST_TIMEOUT_SECONDS),
    )


def build_model(settings: Settings) -> Model:
    """The preferred provider first, the others as backups if it fails."""
    models: list[Model] = []
    if settings.anthropic_api_key:
        models.append(claude(settings.claude_model, settings.anthropic_api_key.get_secret_value()))
    if settings.nvidia_api_key:
        models.append(nvidia(settings.nvidia_model, settings.nvidia_api_key.get_secret_value()))
    if not models:
        raise NoProviderKeyError("Set ANTHROPIC_API_KEY or NVIDIA_API_KEY.")
    return models[0] if len(models) == 1 else FallbackModel(models[0], *models[1:])
