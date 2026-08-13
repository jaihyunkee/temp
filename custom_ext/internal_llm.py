"""ChatLLM adapter for the internal OpenAI-Responses-style gateway.

The gateway is not chat-completions compatible: it takes a flat `input` field
on POST /api/v1/responses and answers with the Responses API shape
(`output[].content[].text` plus the `output_text` shortcut).

Streaming emits standard Responses SSE events. Only three matter:
    response.output_text.delta - a text fragment
    response.usage             - token counts (input/output/total)
    response.completed         - end of stream

The gateway does not return logprobs, so `LLMInterface.logprobs` stays empty
and the "Answer confidence" score in the info panel is never rendered.
"""

import json
import logging
from typing import Iterator

import requests
from decouple import config

from kotaemon.base import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    LLMInterface,
    Param,
    SystemMessage,
)
from kotaemon.llms.chats.base import ChatLLM

logger = logging.getLogger(__name__)

ROLE_PREFIX = {SystemMessage: "System", AIMessage: "Assistant", HumanMessage: "User"}


def _as_messages(messages: str | BaseMessage | list[BaseMessage]) -> list[BaseMessage]:
    if isinstance(messages, str):
        return [HumanMessage(content=messages)]
    if isinstance(messages, BaseMessage):
        return [messages]
    return list(messages)


def _role_of(message: BaseMessage) -> str:
    if isinstance(message, SystemMessage):
        return "system"
    if isinstance(message, AIMessage):
        return "assistant"
    return "user"


class InternalResponsesChatLLM(ChatLLM):
    """Talks to the internal gateway that mimics the OpenAI Responses API."""

    endpoint_url: str = Param(help="Full URL of the /responses endpoint", required=True)
    api_key: str = Param(help="Bearer token", default="")
    model: str = Param(help="Gateway-side model name", default="")
    openai_model: str = Param(help="Upstream model name", default="")
    input_mode: str = Param(
        help="'text' flattens the conversation into one string, "
        "'messages' sends the role array as-is",
        default="text",
    )
    verify_ssl: bool = Param(help="TLS verification (internal certs)", default=False)
    timeout: int = Param(help="Request timeout in seconds", default=180)

    def _headers(self) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _payload(self, messages, stream: bool) -> dict:
        input_: list[BaseMessage] = _as_messages(messages)

        if self.input_mode == "messages":
            body_input = [
                {"role": _role_of(m), "content": m.text} for m in input_ if m.text
            ]
        else:
            # The gateway example passes a plain string, so keep roles readable
            # inline rather than dropping the system prompt entirely.
            parts = []
            for m in input_:
                if not m.text:
                    continue
                prefix = ROLE_PREFIX.get(type(m), "User")
                parts.append(f"{prefix}: {m.text}" if len(input_) > 1 else m.text)
            body_input = "\n\n".join(parts)

        payload = {"input": body_input, "stream": "true" if stream else "false"}
        if self.model:
            payload["model"] = self.model
        if self.openai_model:
            payload["openai_model"] = self.openai_model
        return payload

    @staticmethod
    def _extract_text(response: dict) -> str:
        """Pull the answer out, preferring the shortcut field."""
        text = response.get("output_text")
        if isinstance(text, str) and text:
            return text

        chunks = []
        for item in response.get("output", []) or []:
            for part in item.get("content", []) or []:
                if part.get("text"):
                    chunks.append(part["text"])
        return "".join(chunks)

    @staticmethod
    def _usage(response: dict) -> dict:
        """Map Responses-style token counts onto LLMInterface field names."""
        usage = response.get("usage") or {}
        return {
            "prompt_tokens": usage.get("input_tokens", usage.get("prompt_tokens", -1)),
            "completion_tokens": usage.get(
                "output_tokens", usage.get("completion_tokens", -1)
            ),
            "total_tokens": usage.get("total_tokens", -1),
        }

    def run(self, messages, **kwargs) -> LLMInterface:
        resp = requests.post(
            self.endpoint_url,
            headers=self._headers(),
            json=self._payload(messages, stream=False),
            verify=self.verify_ssl,
            timeout=self.timeout,
        )
        resp.raise_for_status()
        body = resp.json()

        content = self._extract_text(body)
        if not content:
            logger.warning("No text found in gateway response: %s", str(body)[:500])

        return LLMInterface(content=content, candidates=[content], **self._usage(body))

    def stream(self, messages, **kwargs) -> Iterator[LLMInterface]:
        resp = requests.post(
            self.endpoint_url,
            headers=self._headers(),
            json=self._payload(messages, stream=True),
            verify=self.verify_ssl,
            timeout=self.timeout,
            stream=True,
        )
        resp.raise_for_status()

        usage: dict = {}
        for line in resp.iter_lines(decode_unicode=True):
            if not line:
                continue
            if line.startswith("event:"):
                continue  # the type is repeated inside the data payload
            if not line.startswith("data:"):
                continue

            data = line[len("data:") :].strip()
            if not data or data == "[DONE]":
                break

            try:
                event = json.loads(data)
            except json.JSONDecodeError:
                logger.debug("Skipping non-JSON SSE line: %s", data[:200])
                continue

            etype = event.get("type", "")
            if etype.endswith("output_text.delta"):
                delta = event.get("delta") or ""
                if delta:
                    yield LLMInterface(content=delta)
            elif etype.endswith("usage"):
                usage = self._usage(event if "usage" in event else {"usage": event})
            elif etype.endswith("response.completed") or etype == "response.completed":
                break

        if usage:
            # trailing empty message so callers can pick up token counts
            yield LLMInterface(content="", **usage)

    def invoke(self, messages, **kwargs) -> LLMInterface:
        return self.run(messages, **kwargs)

    async def ainvoke(self, messages, **kwargs) -> LLMInterface:
        return self.invoke(messages, **kwargs)


def default_internal_llm_spec() -> dict:
    """Spec dict for flowsettings KH_LLMS."""
    return {
        "__type__": "custom_ext.internal_llm.InternalResponsesChatLLM",
        "endpoint_url": config("INTERNAL_LLM_URL", default=""),
        "api_key": config("INTERNAL_LLM_API_KEY", default=""),
        "model": config("INTERNAL_LLM_MODEL", default=""),
        "openai_model": config("INTERNAL_LLM_OPENAI_MODEL", default=""),
        "input_mode": config("INTERNAL_LLM_INPUT_MODE", default="text"),
        "verify_ssl": config("INTERNAL_VERIFY_SSL", default=False, cast=bool),
    }
