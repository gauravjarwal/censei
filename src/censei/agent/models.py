"""Builds the language model from whichever provider keys are set."""

import httpx2
from pydantic_ai.models import Model
from pydantic_ai.models.anthropic import AnthropicModel, AnthropicModelSettings
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.profiles import ModelProfile
from pydantic_ai.profiles.openai import OpenAIJsonSchemaTransformer
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.openai_compatible import OpenAICompatibleProvider
from pydantic_ai.settings import ModelSettings

from censei.config import Settings

MAX_OUTPUT_TOKENS = 8_000
REQUEST_TIMEOUT_SECONDS = 60.0
# The SDK would try a silent Claude three times. At 60 seconds each, that is all the time a question
# gets, so the backup would never be asked. The slowest calls in the evals took about 13 seconds.
CLAUDE_TIMEOUT_SECONDS = 30.0
CLAUDE_RETRIES = 1
LONGEST_WAIT_SECONDS = 5.0


class NoProviderKeyError(RuntimeError):
    """No provider key is set, so no question can be answered."""


# By default the framework rewrites the start of a Haiku conversation when an answer is sent back
# for repair. Claude then sometimes rejects the request, because its earlier reasoning no longer
# matches the conversation. This setting appends instead. See docs/DECISIONS.md, entry 16.
APPEND_ONLY = ModelProfile(supports_inline_system_prompts=True, needs_sealed_system_blocks=False)


async def no_long_waits(response: httpx2.Response) -> None:
    """The providers' SDKs wait as long as a rate limit tells them to, even minutes, and more than
    once. Past a few seconds, the backup or a clear error is better."""
    asked = response.headers.get("retry-after", "0")
    if not asked.isdigit() or int(asked) > LONGEST_WAIT_SECONDS:  # it can also be a date
        response.headers["x-should-retry"] = "false"


def http(transport: httpx2.AsyncBaseTransport | None = None) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(
        transport=transport,
        timeout=REQUEST_TIMEOUT_SECONDS,
        event_hooks={"response": [no_long_waits]},
    )


def claude(name: str, api_key: str, http_client: httpx2.AsyncClient | None = None) -> Model:
    provider = AnthropicProvider(api_key=api_key, http_client=http_client or http())
    provider.client.max_retries = CLAUDE_RETRIES
    return AnthropicModel(
        name,
        provider=provider,
        profile=APPEND_ONLY,
        settings=AnthropicModelSettings(
            max_tokens=MAX_OUTPUT_TOKENS,
            timeout=CLAUDE_TIMEOUT_SECONDS,
            anthropic_effort="medium",
            # Readable summaries of the model's reasoning, for the trace viewer.
            anthropic_thinking_display="summarized",
            # The instructions and tools repeat on every call; the conversation only grows.
            anthropic_cache_instructions=True,
            anthropic_cache=True,
        ),
    )


# Qwen on NVIDIA needs the stricter way of writing tool inputs. Only the free models see this.
STRICT_TOOLS = ModelProfile(json_schema_transformer=OpenAIJsonSchemaTransformer)


def nvidia(name: str, api_key: str, http_client: httpx2.AsyncClient | None = None) -> Model:
    return OpenAIChatModel(
        name,
        provider=OpenAICompatibleProvider(
            "nvidia",
            base_url="https://integrate.api.nvidia.com/v1",
            api_key=api_key,
            http_client=http_client or http(),
        ),
        profile=STRICT_TOOLS if name.startswith("qwen/") else None,
        settings=ModelSettings(max_tokens=MAX_OUTPUT_TOKENS, timeout=REQUEST_TIMEOUT_SECONDS),
    )


def build_model(settings: Settings) -> Model:
    """The preferred provider first, the others as backups if it fails."""
    models: list[Model] = []
    if settings.anthropic_api_key:
        models.append(claude(settings.claude_model, settings.anthropic_api_key.get_secret_value()))
    if settings.nvidia_api_key:
        key = settings.nvidia_api_key.get_secret_value()
        free = [settings.nvidia_model, settings.nvidia_backup_model]
        models += [nvidia(name, key) for name in free if name]
    if not models:
        raise NoProviderKeyError("Set ANTHROPIC_API_KEY or NVIDIA_API_KEY.")
    return models[0] if len(models) == 1 else FallbackModel(models[0], *models[1:])
