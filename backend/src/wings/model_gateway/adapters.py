"""LLMProviderAdapter Protocol (Core Seam #1), DoubaoArkAdapter, GeminiNativeAdapter, and Fake."""

from __future__ import annotations

import asyncio
import inspect
import time
from collections import deque
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

import httpx
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI

from wings.model_gateway.config import DEFAULT_ARK_BASE_URL, ProviderEndpointConfig
from wings.model_gateway.errors import ProviderCallError, ProviderTimeoutError
from wings.model_gateway.types import (
    GatewayMessage,
    ProviderInvocation,
    ProviderName,
    ProviderResponse,
    TimeoutPolicy,
    TokenUsage,
    ToolCall,
    ToolDefinition,
)
from wings.shared import ConfigurationError


class LLMProviderAdapter(Protocol):
    """Core Test Seam #1: single outermost boundary between ModelGateway and LLM providers."""

    @property
    def provider_name(self) -> ProviderName: ...

    async def invoke(self, invocation: ProviderInvocation) -> ProviderResponse: ...


class _SupportsAsyncStream(Protocol):
    """Minimal protocol satisfied by LangChain chat models and test stand-ins."""

    def bind_tools(self, tools: list[Any], **kwargs: Any) -> Any: ...

    def astream(self, input: list[BaseMessage], /) -> AsyncIterator[AIMessageChunk]: ...


ClientFactory = Callable[[ProviderInvocation, ProviderEndpointConfig], _SupportsAsyncStream]


def _scrub_secret(text: str, endpoint: ProviderEndpointConfig) -> str:
    if endpoint.api_key is None:
        return text
    raw = endpoint.api_key.get_secret_value()
    if raw and raw in text:
        return text.replace(raw, "***REDACTED***")
    return text


def _build_httpx_timeout(policy: TimeoutPolicy) -> httpx.Timeout:
    return httpx.Timeout(
        connect=policy.connect_seconds,
        read=policy.first_token_seconds,
        write=policy.first_token_seconds,
        pool=policy.connect_seconds,
    )


def _to_langchain_messages(
    messages: Sequence[GatewayMessage],
    *,
    preserve_thought_signature: bool,
) -> list[BaseMessage]:
    converted: list[BaseMessage] = []
    for msg in messages:
        if msg.role == "system":
            converted.append(SystemMessage(content=msg.content))
        elif msg.role == "user":
            converted.append(HumanMessage(content=msg.content))
        elif msg.role == "tool":
            converted.append(
                ToolMessage(
                    content=msg.content,
                    tool_call_id=msg.tool_call_id or "tool_call",
                    name=msg.name,
                )
            )
        else:
            additional_kwargs: dict[str, Any] = {}
            if preserve_thought_signature:
                sig = msg.provider_metadata.get("thought_signature")
                if isinstance(sig, str) and sig:
                    additional_kwargs["thought_signature"] = sig
            if msg.reasoning_content is not None and not preserve_thought_signature:
                additional_kwargs["reasoning_content"] = msg.reasoning_content

            lc_tool_calls: list[dict[str, Any]] = [
                {"id": tc.id, "name": tc.name, "args": dict(tc.arguments)} for tc in msg.tool_calls
            ]
            converted.append(
                AIMessage(
                    content=msg.content,
                    tool_calls=lc_tool_calls,
                    additional_kwargs=additional_kwargs,
                )
            )
    return converted


def _to_openai_tool_schemas(tools: Sequence[ToolDefinition]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": dict(tool.parameters_schema),
            },
        }
        for tool in tools
    ]


def _extract_text_and_thinking(
    chunk_content: Any,
) -> tuple[str, str | None, str | None]:
    """Extract (text_delta, thinking_delta, thought_signature) from LangChain chunk content."""
    if isinstance(chunk_content, str):
        return chunk_content, None, None
    if not isinstance(chunk_content, list):
        return "", None, None

    text_parts: list[str] = []
    thinking_parts: list[str] = []
    signature: str | None = None

    for block_raw in cast(list[Any], chunk_content):
        if isinstance(block_raw, str):
            text_parts.append(block_raw)
            continue
        if not isinstance(block_raw, dict):
            continue
        block = cast(dict[str, Any], block_raw)
        block_type = block.get("type")
        if block_type == "text" and isinstance(block.get("text"), str):
            text_parts.append(block["text"])
        elif block_type in ("thinking", "reasoning"):
            thinking_val = block.get("thinking") or block.get("reasoning") or block.get("text")
            if isinstance(thinking_val, str) and thinking_val:
                thinking_parts.append(thinking_val)
            sig_val = block.get("signature") or block.get("thought_signature")
            if isinstance(sig_val, str) and sig_val:
                signature = sig_val
        elif isinstance(block.get("thought_signature"), str) and block["thought_signature"]:
            signature = block["thought_signature"]

    return (
        "".join(text_parts),
        "".join(thinking_parts) if thinking_parts else None,
        signature,
    )


def _extract_usage_from_chunk(merged: AIMessageChunk) -> TokenUsage:
    usage_meta = getattr(merged, "usage_metadata", None)
    if not isinstance(usage_meta, dict):
        return TokenUsage()
    usage_map = cast(dict[str, Any], usage_meta)
    input_tokens = int(usage_map.get("input_tokens") or 0)
    output_tokens = int(usage_map.get("output_tokens") or 0)

    input_details = usage_map.get("input_token_details")
    cached_input = 0
    if isinstance(input_details, dict):
        details_map = cast(dict[str, Any], input_details)
        cached_input = int(details_map.get("cache_read") or details_map.get("cached_tokens") or 0)

    output_details = usage_map.get("output_token_details")
    reasoning_tokens = 0
    if isinstance(output_details, dict):
        out_map = cast(dict[str, Any], output_details)
        reasoning_tokens = int(out_map.get("reasoning") or 0)

    return TokenUsage(
        input_tokens=max(input_tokens, 0),
        cached_input_tokens=max(cached_input, 0),
        output_tokens=max(output_tokens, 0),
        reasoning_tokens=max(reasoning_tokens, 0),
    )


def _extract_tool_calls(merged: AIMessageChunk) -> list[ToolCall]:
    raw_calls = getattr(merged, "tool_calls", None)
    if not isinstance(raw_calls, list):
        return []
    parsed: list[ToolCall] = []
    for idx, item_raw in enumerate(cast(list[Any], raw_calls)):
        if not isinstance(item_raw, dict):
            continue
        item = cast(dict[str, Any], item_raw)
        name = item.get("name")
        if not isinstance(name, str) or not name:
            continue
        call_id = item.get("id")
        resolved_id = call_id if isinstance(call_id, str) and call_id else f"call_{idx}"
        raw_args = item.get("args")
        args_dict = dict(cast(dict[str, Any], raw_args)) if isinstance(raw_args, dict) else {}
        parsed.append(ToolCall(id=resolved_id, name=name, arguments=args_dict))
    return parsed


async def _stream_with_segmented_timeouts(
    *,
    model: _SupportsAsyncStream,
    messages: list[BaseMessage],
    invocation: ProviderInvocation,
    endpoint: ProviderEndpointConfig,
) -> ProviderResponse:
    """Consume a LangChain chat model stream with connect / first-token / total timeouts."""
    policy = invocation.timeout_policy
    started = time.monotonic()
    first_token_at: float | None = None

    text_parts: list[str] = []
    reasoning_parts: list[str] = []
    thought_signature: str | None = None
    merged_chunk: AIMessageChunk | None = None

    async def _consume() -> None:
        nonlocal first_token_at, thought_signature, merged_chunk
        stream = model.astream(messages)
        iterator = stream.__aiter__()

        # Enforce first-token hard timeout (default 10s) on the very first chunk
        try:
            first_chunk = await asyncio.wait_for(
                iterator.__anext__(),
                timeout=policy.first_token_seconds,
            )
        except StopAsyncIteration:
            return
        except TimeoutError as exc:
            raise ProviderTimeoutError(
                f"First-token timeout ({policy.first_token_seconds}s) exceeded on "
                f"{invocation.provider.value}/{invocation.model_id}",
                provider=invocation.provider.value,
                model_id=invocation.model_id,
                timeout_stage="first_token",
            ) from exc

        first_token_at = time.monotonic()

        async def _process_chunk(chunk: AIMessageChunk) -> None:
            nonlocal thought_signature, merged_chunk
            merged_chunk = chunk if merged_chunk is None else merged_chunk + chunk
            text_delta, thinking_delta, block_sig = _extract_text_and_thinking(chunk.content)
            if text_delta:
                text_parts.append(text_delta)
                if invocation.on_text_delta is not None:
                    maybe_awaitable = invocation.on_text_delta(text_delta)
                    if inspect.isawaitable(maybe_awaitable):
                        await maybe_awaitable
            if thinking_delta:
                reasoning_parts.append(thinking_delta)
                if invocation.on_reasoning_delta is not None:
                    maybe_reasoning = invocation.on_reasoning_delta(thinking_delta)
                    if inspect.isawaitable(maybe_reasoning):
                        await maybe_reasoning
            if block_sig:
                thought_signature = block_sig

            add_kwargs = cast(dict[str, Any], chunk.additional_kwargs)
            ark_reasoning = add_kwargs.get("reasoning_content")
            if isinstance(ark_reasoning, str) and ark_reasoning:
                reasoning_parts.append(ark_reasoning)
                if invocation.on_reasoning_delta is not None:
                    maybe_ark_reasoning = invocation.on_reasoning_delta(ark_reasoning)
                    if inspect.isawaitable(maybe_ark_reasoning):
                        await maybe_ark_reasoning
            kw_sig = add_kwargs.get("thought_signature")
            if isinstance(kw_sig, str) and kw_sig:
                thought_signature = kw_sig

            resp_meta = cast(dict[str, Any], chunk.response_metadata)
            meta_sig = resp_meta.get("thought_signature")
            if isinstance(meta_sig, str) and meta_sig:
                thought_signature = meta_sig

        await _process_chunk(first_chunk)

        async for chunk in iterator:
            await _process_chunk(chunk)

    try:
        await asyncio.wait_for(_consume(), timeout=policy.total_seconds)
    except ProviderTimeoutError:
        raise
    except TimeoutError as exc:
        raise ProviderTimeoutError(
            f"Total request timeout ({policy.total_seconds}s) exceeded on "
            f"{invocation.provider.value}/{invocation.model_id}",
            provider=invocation.provider.value,
            model_id=invocation.model_id,
            timeout_stage="total",
        ) from exc
    except httpx.ConnectTimeout as exc:
        raise ProviderTimeoutError(
            _scrub_secret(
                f"Connect timeout ({policy.connect_seconds}s) on "
                f"{invocation.provider.value}/{invocation.model_id}: {exc}",
                endpoint,
            ),
            provider=invocation.provider.value,
            model_id=invocation.model_id,
            timeout_stage="connect",
        ) from exc
    except httpx.ReadTimeout as exc:
        raise ProviderTimeoutError(
            _scrub_secret(
                f"Read/first-token timeout on "
                f"{invocation.provider.value}/{invocation.model_id}: {exc}",
                endpoint,
            ),
            provider=invocation.provider.value,
            model_id=invocation.model_id,
            timeout_stage="first_token",
        ) from exc
    except ProviderCallError:
        raise
    except Exception as exc:
        status_code_raw = getattr(exc, "status_code", None)
        status_code = int(status_code_raw) if isinstance(status_code_raw, int) else None
        safe_msg = _scrub_secret(str(exc), endpoint)
        raise ProviderCallError(
            f"Provider {invocation.provider.value}/{invocation.model_id} failed: {safe_msg}",
            provider=invocation.provider.value,
            model_id=invocation.model_id,
            status_code=status_code,
            retryable=True,
        ) from exc

    finished = time.monotonic()
    latency_ms = max(int((finished - started) * 1000), 0)
    ttft_ms = (
        max(int((first_token_at - started) * 1000), 0) if first_token_at is not None else latency_ms
    )

    usage = _extract_usage_from_chunk(merged_chunk) if merged_chunk is not None else TokenUsage()
    tool_calls = _extract_tool_calls(merged_chunk) if merged_chunk is not None else []
    provider_metadata: dict[str, Any] = {}
    if thought_signature is not None:
        provider_metadata["thought_signature"] = thought_signature

    return ProviderResponse(
        provider=invocation.provider,
        model_id=invocation.model_id,
        content="".join(text_parts),
        tool_calls=tool_calls,
        reasoning_content="".join(reasoning_parts) if reasoning_parts else None,
        thought_signature=thought_signature,
        provider_metadata=provider_metadata,
        usage=usage,
        ttft_ms=ttft_ms,
        latency_ms=latency_ms,
    )


class DoubaoArkAdapter:
    """Volcengine Ark (Doubao) adapter with reasoning_content & stream_usage=True."""

    def __init__(
        self,
        *,
        endpoint_config: ProviderEndpointConfig,
        client_factory: ClientFactory | None = None,
    ) -> None:
        if endpoint_config.provider != ProviderName.DOUBAO_ARK:
            raise ConfigurationError(
                "DoubaoArkAdapter requires provider=doubao_ark, "
                f"got {endpoint_config.provider.value}"
            )
        self._endpoint = endpoint_config
        self._client_factory = client_factory

    @property
    def provider_name(self) -> ProviderName:
        return ProviderName.DOUBAO_ARK

    @property
    def endpoint_config(self) -> ProviderEndpointConfig:
        return self._endpoint

    def __repr__(self) -> str:
        return (
            f"DoubaoArkAdapter(base_url={self._endpoint.base_url!r}, "
            f"proxy_configured={self._endpoint.proxy_url is not None}, "
            f"has_api_key={self._endpoint.has_api_key})"
        )

    @staticmethod
    def build_client_kwargs(
        invocation: ProviderInvocation,
        endpoint: ProviderEndpointConfig,
        *,
        http_async_client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        """Build kwargs for ChatOpenAI targeting Volcengine Ark (never exposes raw secret str)."""
        if endpoint.api_key is None or not endpoint.has_api_key:
            raise ConfigurationError("ARK_API_KEY must be configured for DoubaoArkAdapter")

        extra_body: dict[str, Any] = {}
        if invocation.thinking_enabled is True:
            extra_body["thinking"] = {"type": "enabled"}
        elif invocation.thinking_enabled is False:
            extra_body["thinking"] = {"type": "disabled"}

        model_kwargs: dict[str, Any] = {}
        if (
            invocation.structured_mode == "strict_schema"
            and invocation.response_json_schema is not None
        ):
            model_kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": invocation.response_schema_name or "StructuredOutput",
                    "schema": invocation.response_json_schema,
                    "strict": True,
                },
            }
        elif invocation.structured_mode == "json_object":
            model_kwargs["response_format"] = {"type": "json_object"}

        kwargs: dict[str, Any] = {
            "model_name": invocation.model_id,
            "openai_api_key": endpoint.api_key,
            "openai_api_base": endpoint.base_url or DEFAULT_ARK_BASE_URL,
            "stream_usage": True,
            "max_retries": 0,
            "request_timeout": invocation.timeout_policy.total_seconds,
            "stream_chunk_timeout": invocation.timeout_policy.first_token_seconds,
        }
        if invocation.temperature is not None:
            kwargs["temperature"] = invocation.temperature
        if invocation.max_tokens is not None:
            kwargs["max_tokens"] = invocation.max_tokens
        if extra_body:
            kwargs["extra_body"] = extra_body
        if model_kwargs:
            kwargs["model_kwargs"] = model_kwargs
        if http_async_client is not None:
            kwargs["http_async_client"] = http_async_client
        return kwargs

    async def invoke(self, invocation: ProviderInvocation) -> ProviderResponse:
        http_client: httpx.AsyncClient | None = None
        try:
            if self._client_factory is not None:
                model = self._client_factory(invocation, self._endpoint)
            else:
                http_client = httpx.AsyncClient(
                    proxy=self._endpoint.proxy_url,
                    timeout=_build_httpx_timeout(invocation.timeout_policy),
                )
                kwargs = self.build_client_kwargs(
                    invocation,
                    self._endpoint,
                    http_async_client=http_client,
                )
                model = cast(_SupportsAsyncStream, ChatOpenAI(**kwargs))

            if invocation.tools:
                tool_schemas = _to_openai_tool_schemas(invocation.tools)
                bind_kwargs: dict[str, Any] = {}
                if invocation.structured_mode == "tool_calling" and invocation.response_schema_name:
                    bind_kwargs["tool_choice"] = f"extract_{invocation.response_schema_name}"
                model = cast(_SupportsAsyncStream, model.bind_tools(tool_schemas, **bind_kwargs))

            lc_messages = _to_langchain_messages(
                invocation.messages,
                preserve_thought_signature=False,
            )
            return await _stream_with_segmented_timeouts(
                model=model,
                messages=lc_messages,
                invocation=invocation,
                endpoint=self._endpoint,
            )
        finally:
            if http_client is not None:
                await http_client.aclose()


class GeminiNativeAdapter:
    """Google Gemini native protocol adapter preserving encrypted thought_signature."""

    def __init__(
        self,
        *,
        endpoint_config: ProviderEndpointConfig,
        client_factory: ClientFactory | None = None,
    ) -> None:
        if endpoint_config.provider != ProviderName.GOOGLE_GEMINI:
            raise ConfigurationError(
                "GeminiNativeAdapter requires provider=google_gemini, "
                f"got {endpoint_config.provider.value}"
            )
        self._endpoint = endpoint_config
        self._client_factory = client_factory

    @property
    def provider_name(self) -> ProviderName:
        return ProviderName.GOOGLE_GEMINI

    @property
    def endpoint_config(self) -> ProviderEndpointConfig:
        return self._endpoint

    def __repr__(self) -> str:
        return (
            f"GeminiNativeAdapter(base_url={self._endpoint.base_url!r}, "
            f"proxy_configured={self._endpoint.proxy_url is not None}, "
            f"has_api_key={self._endpoint.has_api_key})"
        )

    @staticmethod
    def build_client_kwargs(
        invocation: ProviderInvocation,
        endpoint: ProviderEndpointConfig,
    ) -> dict[str, Any]:
        """Build ChatGoogleGenerativeAI kwargs with independent base_url, proxy, and timeouts."""
        if endpoint.api_key is None or not endpoint.has_api_key:
            raise ConfigurationError("GEMINI_API_KEY must be configured for GeminiNativeAdapter")

        client_args: dict[str, Any] = {
            "timeout": _build_httpx_timeout(invocation.timeout_policy),
        }
        if endpoint.proxy_url:
            client_args["proxy"] = endpoint.proxy_url

        kwargs: dict[str, Any] = {
            "model": invocation.model_id,
            "google_api_key": endpoint.api_key,
            "max_retries": 0,
            "timeout": invocation.timeout_policy.total_seconds,
            "client_args": client_args,
        }
        if endpoint.base_url:
            kwargs["base_url"] = endpoint.base_url
        if invocation.temperature is not None:
            kwargs["temperature"] = invocation.temperature
        if invocation.max_tokens is not None:
            kwargs["max_output_tokens"] = invocation.max_tokens
        if invocation.thinking_enabled is True:
            kwargs["include_thoughts"] = True

        if (
            invocation.structured_mode == "strict_schema"
            and invocation.response_json_schema is not None
        ):
            kwargs["response_mime_type"] = "application/json"
            kwargs["response_schema"] = invocation.response_json_schema
        elif invocation.structured_mode == "json_object":
            kwargs["response_mime_type"] = "application/json"

        return kwargs

    async def invoke(self, invocation: ProviderInvocation) -> ProviderResponse:
        if self._client_factory is not None:
            model = self._client_factory(invocation, self._endpoint)
        else:
            kwargs = self.build_client_kwargs(invocation, self._endpoint)
            model = cast(_SupportsAsyncStream, ChatGoogleGenerativeAI(**kwargs))

        if invocation.tools:
            tool_schemas = _to_openai_tool_schemas(invocation.tools)
            model = cast(_SupportsAsyncStream, model.bind_tools(tool_schemas))

        lc_messages = _to_langchain_messages(
            invocation.messages,
            preserve_thought_signature=True,
        )
        return await _stream_with_segmented_timeouts(
            model=model,
            messages=lc_messages,
            invocation=invocation,
            endpoint=self._endpoint,
        )


def _empty_tool_call_list() -> list[ToolCall]:
    return []


def _empty_metadata_dict() -> dict[str, Any]:
    return {}


@dataclass(frozen=True)
class ScriptedResponse:
    """Deterministic canned response item for FakeLLMProviderAdapter."""

    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=_empty_tool_call_list)
    reasoning_content: str | None = None
    thought_signature: str | None = None
    provider_metadata: dict[str, Any] = field(default_factory=_empty_metadata_dict)
    usage: TokenUsage = field(default_factory=TokenUsage)
    ttft_ms: int = 10
    latency_ms: int = 25
    simulated_delay_seconds: float = 0.0
    structured_payload: dict[str, Any] | None = None


@dataclass(frozen=True)
class ScriptedError:
    """Deterministic canned error item for FakeLLMProviderAdapter."""

    error: Exception
    simulated_delay_seconds: float = 0.0


ScriptedOutcome = ScriptedResponse | ScriptedError
FakeHandler = Callable[[ProviderInvocation], ScriptedOutcome]


class FakeLLMProviderAdapter:
    """Programmable deterministic fake LLM provider for L1 / unit / E2E tests (zero cost)."""

    def __init__(
        self,
        *,
        provider_name: ProviderName = ProviderName.FAKE,
        script: Sequence[ScriptedOutcome] = (),
        handler: FakeHandler | None = None,
        default_response: ScriptedResponse | None = None,
    ) -> None:
        self._provider_name = provider_name
        self._queue: deque[ScriptedOutcome] = deque(script)
        self._handler = handler
        self._default_response = default_response
        self.recorded_invocations: list[ProviderInvocation] = []

    @property
    def provider_name(self) -> ProviderName:
        return self._provider_name

    def enqueue(self, *items: ScriptedOutcome) -> None:
        """Append additional scripted outcomes to the FIFO queue."""
        self._queue.extend(items)

    async def invoke(self, invocation: ProviderInvocation) -> ProviderResponse:
        self.recorded_invocations.append(
            invocation.model_copy(
                deep=False,
                update={
                    "messages": [m.model_copy(deep=True) for m in invocation.messages],
                    "tools": [t.model_copy(deep=True) for t in invocation.tools],
                    "metadata": dict(invocation.metadata),
                    "on_text_delta": None,
                    "on_reasoning_delta": None,
                },
            )
        )

        outcome: ScriptedOutcome
        if self._queue:
            outcome = self._queue.popleft()
        elif self._handler is not None:
            outcome = self._handler(invocation)
        elif self._default_response is not None:
            outcome = self._default_response
        else:
            raise ProviderCallError(
                f"FakeLLMProviderAdapter({self._provider_name.value}) has no scripted outcome",
                provider=self._provider_name.value,
                model_id=invocation.model_id,
                retryable=False,
            )

        if outcome.simulated_delay_seconds > 0:
            await asyncio.sleep(outcome.simulated_delay_seconds)

        if isinstance(outcome, ScriptedError):
            raise outcome.error

        if outcome.reasoning_content and invocation.on_reasoning_delta is not None:
            maybe_reasoning = invocation.on_reasoning_delta(outcome.reasoning_content)
            if inspect.isawaitable(maybe_reasoning):
                await maybe_reasoning

        if outcome.content and not outcome.tool_calls and invocation.on_text_delta is not None:
            step = 18
            for idx in range(0, len(outcome.content), step):
                part = outcome.content[idx : idx + step]
                maybe_awaitable = invocation.on_text_delta(part)
                if inspect.isawaitable(maybe_awaitable):
                    await maybe_awaitable

        meta = dict(outcome.provider_metadata)
        if outcome.thought_signature is not None and "thought_signature" not in meta:
            meta["thought_signature"] = outcome.thought_signature

        return ProviderResponse(
            provider=self._provider_name,
            model_id=invocation.model_id,
            content=outcome.content,
            tool_calls=list(outcome.tool_calls),
            reasoning_content=outcome.reasoning_content,
            thought_signature=outcome.thought_signature,
            provider_metadata=meta,
            usage=outcome.usage,
            ttft_ms=outcome.ttft_ms,
            latency_ms=outcome.latency_ms,
            structured_payload=outcome.structured_payload,
        )
