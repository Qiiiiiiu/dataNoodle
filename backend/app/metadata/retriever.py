from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.llm import EmbeddingProvider, cosine_similarity
from app.models.semantic import AssetEmbeddingRecord, SemanticModelRecord, TermDictionaryRecord


def normalize_term(text: str) -> str:
    return "".join(text.strip().lower().split())


@dataclass
class LexicalHit:
    term: str
    source: str
    target_model: str
    target_field: str
    canonical_value: str
    weight: float


@dataclass
class VectorHit:
    asset_key: str
    asset_type: str
    model_name: str
    field_name: str | None
    score: float
    search_text: str


@dataclass
class RetrievalResult:
    candidate_models: list[str] = field(default_factory=list)
    model_scores: dict[str, float] = field(default_factory=dict)
    lexical_hits: list[LexicalHit] = field(default_factory=list)
    vector_hits: list[VectorHit] = field(default_factory=list)
    enum_hints: dict[str, list[dict[str, str]]] = field(default_factory=dict)

    def to_trace_dict(self) -> dict[str, Any]:
        return {
            "candidate_models": self.candidate_models,
            "model_scores": {k: round(v, 4) for k, v in self.model_scores.items()},
            "lexical_hits": [
                {
                    "term": h.term,
                    "source": h.source,
                    "target_model": h.target_model,
                    "target_field": h.target_field,
                    "canonical_value": h.canonical_value,
                    "weight": h.weight,
                }
                for h in self.lexical_hits
            ],
            "vector_hits": [
                {
                    "asset_key": h.asset_key,
                    "model_name": h.model_name,
                    "field_name": h.field_name,
                    "score": round(h.score, 4),
                }
                for h in self.vector_hits[:8]
            ],
            "enum_hints": self.enum_hints,
        }


@dataclass
class _InMemoryIndex:
    terms_longest_first: list[LexicalHit] = field(default_factory=list)
    embeddings: list[tuple[str, str, str, str | None, str, list[float]]] = field(
        default_factory=list
    )
    active_models: set[str] = field(default_factory=set)


class HybridRetriever:
    """Two-path hybrid retriever (Path 1: lexical dictionary, Path 2: dense vector search).

    Supports atomic hot-reload of in-memory structures whenever configs or feedback update.
    """

    def __init__(self, embedder: EmbeddingProvider) -> None:
        self.embedder = embedder
        self._index = _InMemoryIndex()

    @property
    def is_loaded(self) -> bool:
        return bool(self._index.active_models)

    async def reload(self, session: AsyncSession) -> dict[str, int]:
        """Atomically rebuild in-memory lexical dictionary and normalized vector table."""
        models = (
            (await session.execute(select(SemanticModelRecord))).scalars().all()
        )
        active_models = {m.name for m in models if m.status != "schema_broken"}

        term_rows = (await session.execute(select(TermDictionaryRecord))).scalars().all()
        lexical_items = [
            LexicalHit(
                term=r.term,
                source=r.source,
                target_model=r.target_model,
                target_field=r.target_field,
                canonical_value=r.canonical_value,
                weight=float(r.weight),
            )
            for r in term_rows
            if r.target_model in active_models
        ]
        # Longest terms first so "华东大区" matches before "华东"
        lexical_items.sort(key=lambda item: (-len(item.term), -item.weight))

        emb_rows = (await session.execute(select(AssetEmbeddingRecord))).scalars().all()
        emb_items = [
            (
                r.asset_key,
                r.asset_type,
                r.model_name,
                r.field_name,
                r.search_text,
                list(r.embedding_json),
            )
            for r in emb_rows
            if r.model_name in active_models and r.embedding_json
        ]

        # Atomic reference swap
        self._index = _InMemoryIndex(
            terms_longest_first=lexical_items,
            embeddings=emb_items,
            active_models=active_models,
        )
        return {
            "active_models": len(active_models),
            "dictionary_terms": len(lexical_items),
            "embedding_vectors": len(emb_items),
        }

    def _lexical_match(self, question: str) -> list[LexicalHit]:
        norm_q = normalize_term(question)
        hits: list[LexicalHit] = []
        matched_spans: list[tuple[int, int]] = []
        seen_targets: set[tuple[str, str, str]] = set()

        for item in self._index.terms_longest_first:
            norm_t = normalize_term(item.term)
            if not norm_t:
                continue
            pos = norm_q.find(norm_t)
            if pos == -1:
                continue
            end = pos + len(norm_t)
            # Avoid shorter sub-term duplicating an already matched longer span
            overlaps_longer = any(pos >= s and end <= e for s, e in matched_spans)
            key = (item.target_model, item.target_field, item.canonical_value)
            if overlaps_longer and key in seen_targets:
                continue
            matched_spans.append((pos, end))
            seen_targets.add(key)
            hits.append(item)

        return hits

    async def _vector_search(self, question: str, top_k: int = 10) -> list[VectorHit]:
        if not self._index.embeddings:
            return []
        q_vec = (await self.embedder.embed_texts([question]))[0]
        scored: list[VectorHit] = []
        for item in self._index.embeddings:
            asset_key, asset_type, model_name, field_name, search_text, vec = item
            sim = cosine_similarity(q_vec, vec)
            if math.isfinite(sim) and sim > 0:
                scored.append(
                    VectorHit(
                        asset_key=asset_key,
                        asset_type=asset_type,
                        model_name=model_name,
                        field_name=field_name,
                        score=sim,
                        search_text=search_text,
                    )
                )
        scored.sort(key=lambda h: h.score, reverse=True)
        return scored[:top_k]

    async def retrieve(self, question: str, top_k_models: int = 2) -> RetrievalResult:
        lexical_hits = self._lexical_match(question)
        vector_hits = await self._vector_search(question, top_k=10)

        model_scores: dict[str, float] = {}
        enum_hints: dict[str, list[dict[str, str]]] = {}

        # Path 1 fusion: high precision weight
        for rank, hit in enumerate(lexical_hits, start=1):
            rrf = hit.weight * (2.0 / (10 + rank))
            model_scores[hit.target_model] = model_scores.get(hit.target_model, 0.0) + rrf
            if hit.source in ("auto_enum", "glossary", "user_feedback") and (
                hit.canonical_value != hit.target_field
            ):
                enum_hints.setdefault(hit.target_model, []).append(
                    {
                        "matched_term": hit.term,
                        "field": hit.target_field,
                        "canonical_value": hit.canonical_value,
                    }
                )

        # Path 2 fusion: semantic RRF + raw similarity boost
        for rank, hit in enumerate(vector_hits, start=1):
            rrf = (1.0 / (15 + rank)) + (hit.score * 0.5)
            model_scores[hit.model_name] = model_scores.get(hit.model_name, 0.0) + rrf

        ranked_models = sorted(
            model_scores.keys(), key=lambda m: model_scores[m], reverse=True
        )[:top_k_models]

        return RetrievalResult(
            candidate_models=ranked_models,
            model_scores=model_scores,
            lexical_hits=lexical_hits,
            vector_hits=vector_hits,
            enum_hints={m: enum_hints.get(m, []) for m in ranked_models if enum_hints.get(m)},
        )
