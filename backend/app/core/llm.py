from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

import httpx

from app.core.config import Settings

TOKEN_RE = re.compile(r"[a-z0-9_]+|[\u4e00-\u9fff]+", re.IGNORECASE)


def local_hash_embedding(text: str, dim: int = 256) -> list[float]:
    """Deterministic L2-normalized dense embedding using CJK n-grams & word hashing.

    Enables full vector-retrieval execution offline or in CI without external API keys.
    """
    vec = [0.0] * dim
    lowered = text.lower()
    tokens = TOKEN_RE.findall(lowered)

    features: list[str] = []
    for tok in tokens:
        if re.match(r"^[\u4e00-\u9fff]+$", tok):
            # Add character 1-grams and 2-grams for Chinese semantic overlap
            features.extend(list(tok))
            features.extend(tok[i : i + 2] for i in range(len(tok) - 1))
            if len(tok) >= 3:
                features.extend(tok[i : i + 3] for i in range(len(tok) - 2))
        else:
            features.append(tok)
            if "_" in tok:
                features.extend(p for p in tok.split("_") if p)

    if not features:
        return vec

    for feat in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "little") % dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign

    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [round(v / norm, 6) for v in vec]
    return vec


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute dot product over L2-normalized vectors."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    return float(math.fsum(a * b for a, b in zip(vec_a, vec_b, strict=False)))


class EmbeddingProvider:
    """OpenAI-compatible embedding provider with deterministic local hash fallback."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @property
    def uses_remote_api(self) -> bool:
        return bool(self.settings.llm_api_key.strip())

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if not self.uses_remote_api:
            return [local_hash_embedding(t) for t in texts]

        url = f"{self.settings.llm_api_base.rstrip('/')}/embeddings"
        headers = {
            "Authorization": f"Bearer {self.settings.llm_api_key}",
            "Content-Type": "application/json",
        }
        payload = {"model": self.settings.embedding_model, "input": texts}
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()

        ordered = sorted(data["data"], key=lambda item: item["index"])
        vectors: list[list[float]] = []
        for item in ordered:
            raw = [float(x) for x in item["embedding"]]
            norm = math.sqrt(sum(v * v for v in raw))
            vectors.append([v / norm for v in raw] if norm > 0 else raw)
        return vectors


class LLMClient:
    """OpenAI-compatible chat completion client (supports JSON structured output)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @property
    def is_configured(self) -> bool:
        return bool(self.settings.llm_api_key.strip())

    async def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.0,
    ) -> dict[str, Any]:
        if not self.is_configured:
            raise RuntimeError("LLM_API_KEY is not configured.")

        url = f"{self.settings.llm_api_base.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.settings.llm_api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self.settings.llm_model,
            "temperature": temperature,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()

        content = data["choices"][0]["message"]["content"]
        return json.loads(content)

    async def chat_text(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.2,
    ) -> str:
        if not self.is_configured:
            raise RuntimeError("LLM_API_KEY is not configured.")

        url = f"{self.settings.llm_api_base.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.settings.llm_api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self.settings.llm_model,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()

        return str(data["choices"][0]["message"]["content"]).strip()
