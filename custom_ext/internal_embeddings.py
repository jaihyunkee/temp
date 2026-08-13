"""Embeddings adapter for the watsonx-style bge-m3 deployment.

Two hops: POST /icp4d-api/v1/authorize to trade username + api_key for a
bearer token, then POST to the deployment's ai_service endpoint.

The request payload shape depends on how the deployment was authored, so it is
configurable (INTERNAL_EMB_PAYLOAD_STYLE). The response is walked generically
for the first list of floats, which keeps this working whether the vector comes
back under `predictions[].values`, `results[].embedding`, `data[].embedding`
or something else entirely.

The query embedding MUST come from the same model that populated pgvector -
bge-m3, 1024 dims - or similarity search returns noise.
"""

import logging
import threading
import time
from typing import Any, Optional

import requests
from decouple import config

from kotaemon.base import Document, DocumentWithEmbedding, Param
from kotaemon.embeddings.base import BaseEmbeddings

logger = logging.getLogger(__name__)

PAYLOAD_STYLES = {
    "input_data": lambda texts: {"input_data": [{"values": texts}]},
    "inputs": lambda texts: {"inputs": texts},
    "input": lambda texts: {"input": texts},
    "messages": lambda texts: {
        "messages": [{"role": "user", "content": t} for t in texts]
    },
}


def find_vectors(obj: Any) -> list[list[float]]:
    """Walk an arbitrary response and collect every list-of-floats found."""
    found: list[list[float]] = []

    def walk(node):
        if isinstance(node, list):
            if node and all(isinstance(x, (int, float)) for x in node):
                found.append([float(x) for x in node])
                return
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            for value in node.values():
                walk(value)

    walk(obj)
    return found


class InternalBgeM3Embeddings(BaseEmbeddings):
    """bge-m3 served behind a watsonx deployment."""

    auth_url: str = Param(help="Token endpoint", default="")
    username: str = Param(help="Service account", default="")
    api_key: str = Param(help="Service account key", default="")
    endpoint_url: str = Param(help="Deployment ai_service URL", default="")
    payload_style: str = Param(
        help=f"One of {list(PAYLOAD_STYLES)}", default="input_data"
    )
    batch_size: int = Param(help="Texts per request", default=16)
    token_ttl: int = Param(help="Seconds to cache the bearer token", default=3000)
    verify_ssl: bool = Param(help="TLS verification (internal certs)", default=False)
    timeout: int = Param(help="Request timeout in seconds", default=180)

    _token: Optional[str] = None
    _token_at: float = 0.0
    _lock = threading.Lock()

    def _get_token(self) -> str:
        """Fetch and cache the bearer token; refresh once it goes stale."""
        with self._lock:
            fresh = self._token and (time.time() - self._token_at) < self.token_ttl
            if fresh:
                return self._token  # type: ignore[return-value]

            resp = requests.post(
                self.auth_url,
                json={"username": self.username, "api_key": self.api_key},
                verify=self.verify_ssl,
                timeout=self.timeout,
            )
            resp.raise_for_status()
            body = resp.json()

            token = body.get("token") or body.get("access_token")
            if not token:
                raise ValueError(f"No token in authorize response: {list(body)}")

            self._token = token
            self._token_at = time.time()
            return token

    def _embed_batch(self, texts: list[str]) -> list[list[float]]:
        builder = PAYLOAD_STYLES.get(self.payload_style)
        if builder is None:
            raise ValueError(
                f"Unknown payload style {self.payload_style!r}, "
                f"expected one of {list(PAYLOAD_STYLES)}"
            )

        resp = requests.post(
            self.endpoint_url,
            headers={
                "Authorization": f"Bearer {self._get_token()}",
                "Content-Type": "application/json",
            },
            json=builder(texts),
            verify=self.verify_ssl,
            timeout=self.timeout,
        )
        if resp.status_code == 401:  # token expired early - retry once
            self._token = None
            resp = requests.post(
                self.endpoint_url,
                headers={
                    "Authorization": f"Bearer {self._get_token()}",
                    "Content-Type": "application/json",
                },
                json=builder(texts),
                verify=self.verify_ssl,
                timeout=self.timeout,
            )
        resp.raise_for_status()

        vectors = find_vectors(resp.json())
        if not vectors:
            raise ValueError(f"No embedding found in response: {resp.text[:500]}")
        if len(vectors) != len(texts):
            logger.warning(
                "Expected %d vectors, found %d - check payload_style",
                len(texts),
                len(vectors),
            )
        return vectors

    def run(
        self, text: str | list[str] | Document | list[Document], *args, **kwargs
    ) -> list[DocumentWithEmbedding]:
        docs = self.prepare_input(text)
        texts = [d.text for d in docs]

        vectors: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            vectors.extend(self._embed_batch(texts[i : i + self.batch_size]))

        return [
            DocumentWithEmbedding(text=t, embedding=v) for t, v in zip(texts, vectors)
        ]

    def invoke(self, text, *args, **kwargs) -> list[DocumentWithEmbedding]:
        return self.run(text, *args, **kwargs)

    async def ainvoke(self, text, *args, **kwargs) -> list[DocumentWithEmbedding]:
        return self.run(text, *args, **kwargs)


def default_internal_embeddings_spec() -> dict:
    """Spec dict for flowsettings KH_EMBEDDINGS."""
    return {
        "__type__": "custom_ext.internal_embeddings.InternalBgeM3Embeddings",
        "auth_url": config("INTERNAL_EMB_AUTH_URL", default=""),
        "username": config("INTERNAL_EMB_USERNAME", default=""),
        "api_key": config("INTERNAL_EMB_API_KEY", default=""),
        "endpoint_url": config("INTERNAL_EMB_URL", default=""),
        "payload_style": config("INTERNAL_EMB_PAYLOAD_STYLE", default="input_data"),
        "verify_ssl": config("INTERNAL_VERIFY_SSL", default=False, cast=bool),
    }
