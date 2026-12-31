from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import Settings
from app.core.llm import EmbeddingProvider
from app.metadata.retriever import HybridRetriever, normalize_term
from app.metadata.semantic_schema import (
    GlossaryFileSpec,
    SemanticModelFile,
    SemanticModelSpec,
)
from app.models.platform import ColumnEnumProfile, TableMeta
from app.models.semantic import (
    AssetEmbeddingRecord,
    SemanticFieldRecord,
    SemanticModelRecord,
    TermDictionaryRecord,
)


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class IndexSyncService:
    """5-step Config-to-DB indexing pipeline (YAML + Glossary + Auto Enums -> SQLite + Hot Reload).

    Features:
    - Pydantic validation + L1 physical table cross-verification (flags schema_broken).
    - Hash-diffed embeddings (0 remote API calls when asset search_text is unchanged).
    - Atomic hot-reload into HybridRetriever.
    """

    def __init__(
        self,
        settings: Settings,
        embedder: EmbeddingProvider,
        retriever: HybridRetriever,
    ) -> None:
        self.settings = settings
        self.embedder = embedder
        self.retriever = retriever

    def _discover_yaml_files(self, semantic_dir: Path) -> tuple[list[Path], Path | None]:
        if not semantic_dir.exists():
            return [], None
        glossary_path: Path | None = None
        model_paths: list[Path] = []
        for path in sorted(semantic_dir.rglob("*.yml")) + sorted(semantic_dir.rglob("*.yaml")):
            if path.name.lower() in ("glossary.yml", "glossary.yaml"):
                glossary_path = path
            else:
                model_paths.append(path)
        return model_paths, glossary_path

    async def sync_all(
        self,
        session: AsyncSession,
        *,
        semantic_dir: Path | None = None,
    ) -> dict[str, Any]:
        root_dir = semantic_dir or self.settings.resolved_semantic_dir()
        model_paths, glossary_path = self._discover_yaml_files(root_dir)

        # Load L1 physical tables for schema cross-verification
        l1_tables_rows = (
            (
                await session.execute(
                    select(TableMeta).options(
                        selectinload(TableMeta.columns),
                        selectinload(TableMeta.enum_profiles),
                    )
                )
            )
            .scalars()
            .all()
        )
        l1_by_name = {t.table_name: t for t in l1_tables_rows}

        # Step 1 & 2: Validate & upsert SemanticModels + SemanticFields
        synced_models: list[str] = []
        broken_models: list[str] = []
        term_entries: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
        embedding_targets: dict[str, dict[str, Any]] = {}

        def _add_term(
            term: str,
            source: str,
            target_model: str,
            target_field: str,
            canonical_value: str,
            weight: float,
        ) -> None:
            norm = normalize_term(term)
            if not norm:
                return
            key = (norm, source, target_model, target_field, canonical_value)
            term_entries[key] = {
                "term": term.strip(),
                "normalized_term": norm,
                "source": source,
                "target_model": target_model,
                "target_field": target_field,
                "canonical_value": canonical_value,
                "weight": weight,
            }

        existing_models = {
            m.name: m
            for m in (
                await session.execute(
                    select(SemanticModelRecord).options(selectinload(SemanticModelRecord.fields))
                )
            )
            .scalars()
            .all()
        }

        parsed_specs: list[SemanticModelSpec] = []
        for path in model_paths:
            raw_yaml = yaml.safe_load(path.read_text(encoding="utf-8"))
            parsed = SemanticModelFile.model_validate(raw_yaml)
            parsed_specs.append(parsed.model)

        for spec in parsed_specs:
            spec_dict = spec.model_dump(by_alias=True)
            content_hash = _sha256(json.dumps(spec_dict, sort_keys=True, ensure_ascii=False))

            # Cross-verify physical tables against L1 if L1 has been synced
            broken_reason: str | None = None
            if l1_by_name:
                if spec.source.table not in l1_by_name:
                    broken_reason = f"Source table '{spec.source.table}' not found in L1 metadata."
                else:
                    for join in spec.joins:
                        if join.target_table not in l1_by_name:
                            broken_reason = (
                                f"Join target table '{join.target_table}' not found in L1 metadata."
                            )
                            break

            status = "schema_broken" if broken_reason else "certified"
            if broken_reason:
                broken_models.append(spec.name)
            else:
                synced_models.append(spec.name)

            rec = existing_models.get(spec.name)
            if rec is None:
                rec = SemanticModelRecord(
                    name=spec.name,
                    source_schema=spec.source.schema_name,
                    source_table=spec.source.table,
                    description=spec.description,
                    spec_json=spec_dict,
                    content_hash=content_hash,
                    status=status,
                    broken_reason=broken_reason,
                    updated_at=_utcnow(),
                )
                session.add(rec)
                await session.flush()
            else:
                rec.source_schema = spec.source.schema_name
                rec.source_table = spec.source.table
                rec.description = spec.description
                rec.spec_json = spec_dict
                rec.content_hash = content_hash
                rec.status = status
                rec.broken_reason = broken_reason
                rec.updated_at = _utcnow()
                await session.execute(
                    delete(SemanticFieldRecord).where(SemanticFieldRecord.model_id == rec.id)
                )

            # Register model-level embedding
            model_search_text = (
                f"[模型] {spec.name} | 物理表: {spec.source.table} | 说明: {spec.description}"
            )
            embedding_targets[f"model:{spec.name}"] = {
                "asset_type": "model",
                "model_name": spec.name,
                "field_name": None,
                "search_text": model_search_text,
            }

            # Register dimensions
            for dim in spec.dimensions:
                session.add(
                    SemanticFieldRecord(
                        model_id=rec.id,
                        field_type="dimension",
                        name=dim.name,
                        label=dim.label or dim.name,
                        data_type=dim.type,
                        expr=dim.expr,
                        filters_json=[],
                        synonyms_json=dim.synonyms,
                        description=dim.description,
                        is_certified=True,
                    )
                )
                for syn in [dim.name, dim.label, *dim.synonyms]:
                    if syn:
                        _add_term(syn, "yaml_synonym", spec.name, dim.name, dim.name, 1.0)

                dim_text = (
                    f"[维度] {dim.label or dim.name} | 标识: {dim.name} | "
                    f"同义词: {', '.join(dim.synonyms)} | 模型: {spec.name} | {dim.description}"
                )
                embedding_targets[f"dimension:{spec.name}.{dim.name}"] = {
                    "asset_type": "dimension",
                    "model_name": spec.name,
                    "field_name": dim.name,
                    "search_text": dim_text,
                }

                # Link L3 auto-profiled enum values for this dimension's physical table.column
                parts = dim.expr.split(".")
                if len(parts) == 2:
                    phys_tbl_name, phys_col_name = parts[0].strip(), parts[1].strip()
                    phys_tbl = l1_by_name.get(phys_tbl_name)
                    if phys_tbl:
                        for prof in phys_tbl.enum_profiles:
                            if prof.column_name == phys_col_name:
                                for item in prof.top_values_json:
                                    val_str = str(item["value"])
                                    _add_term(
                                        val_str,
                                        "auto_enum",
                                        spec.name,
                                        dim.name,
                                        val_str,
                                        0.85,
                                    )

            # Register measures (metrics)
            for m in spec.measures:
                session.add(
                    SemanticFieldRecord(
                        model_id=rec.id,
                        field_type="metric",
                        name=m.name,
                        label=m.label or m.name,
                        data_type=m.type,
                        expr=m.expr,
                        filters_json=m.filters,
                        synonyms_json=m.synonyms,
                        description=m.description,
                        is_certified=True,
                    )
                )
                for syn in [m.name, m.label, *m.synonyms]:
                    if syn:
                        _add_term(syn, "yaml_synonym", spec.name, m.name, m.name, 1.0)

                m_text = (
                    f"[指标] {m.label or m.name} | 标识: {m.name} | "
                    f"同义词: {', '.join(m.synonyms)} | 模型: {spec.name} | "
                    f"过滤口径: {'; '.join(m.filters)} | {m.description}"
                )
                embedding_targets[f"metric:{spec.name}.{m.name}"] = {
                    "asset_type": "metric",
                    "model_name": spec.name,
                    "field_name": m.name,
                    "search_text": m_text,
                }

        # Load global glossary terms
        if glossary_path and glossary_path.exists():
            raw_glossary = yaml.safe_load(glossary_path.read_text(encoding="utf-8"))
            glossary = GlossaryFileSpec.model_validate(raw_glossary)
            for gt in glossary.terms:
                _add_term(
                    gt.term,
                    "glossary",
                    gt.target_model,
                    gt.target_field,
                    gt.canonical_value,
                    1.0,
                )

        # Upsert term_dictionary (preserve user_feedback terms; refresh yaml/glossary/auto_enum)
        await session.execute(
            delete(TermDictionaryRecord).where(
                TermDictionaryRecord.source.in_(["yaml_synonym", "glossary", "auto_enum"])
            )
        )
        for entry in term_entries.values():
            session.add(TermDictionaryRecord(**entry))

        # Step 4: Hash-diffed embeddings (only compute changed/new texts)
        existing_embs = {
            e.asset_key: e
            for e in (await session.execute(select(AssetEmbeddingRecord))).scalars().all()
        }
        to_compute_keys: list[str] = []
        to_compute_texts: list[str] = []
        skipped_count = 0

        for asset_key, meta in embedding_targets.items():
            t_hash = _sha256(meta["search_text"])
            existing = existing_embs.get(asset_key)
            if existing is not None and existing.text_hash == t_hash and existing.embedding_json:
                skipped_count += 1
            else:
                to_compute_keys.append(asset_key)
                to_compute_texts.append(meta["search_text"])

        if to_compute_texts:
            vectors = await self.embedder.embed_texts(to_compute_texts)
            for asset_key, vec in zip(to_compute_keys, vectors, strict=True):
                meta = embedding_targets[asset_key]
                t_hash = _sha256(meta["search_text"])
                existing = existing_embs.get(asset_key)
                if existing is None:
                    session.add(
                        AssetEmbeddingRecord(
                            asset_key=asset_key,
                            asset_type=meta["asset_type"],
                            model_name=meta["model_name"],
                            field_name=meta["field_name"],
                            search_text=meta["search_text"],
                            text_hash=t_hash,
                            embedding_json=vec,
                            updated_at=_utcnow(),
                        )
                    )
                else:
                    existing.search_text = meta["search_text"]
                    existing.text_hash = t_hash
                    existing.embedding_json = vec
                    existing.updated_at = _utcnow()

        await session.commit()

        # Step 5: Atomic hot-reload into HybridRetriever
        index_stats = await self.retriever.reload(session)

        return {
            "synced_models": synced_models,
            "broken_models": broken_models,
            "terms_indexed": len(term_entries),
            "embeddings_computed": len(to_compute_keys),
            "embeddings_skipped": skipped_count,
            "retriever_index": index_stats,
        }

    async def register_feedback_term(
        self,
        session: AsyncSession,
        *,
        term: str,
        target_model: str,
        target_field: str,
        canonical_value: str,
    ) -> dict[str, Any]:
        """Incrementally register a user-feedback/certified glossary term and hot-reload."""
        norm = normalize_term(term)
        stmt = select(TermDictionaryRecord).where(
            TermDictionaryRecord.normalized_term == norm,
            TermDictionaryRecord.source == "user_feedback",
            TermDictionaryRecord.target_model == target_model,
            TermDictionaryRecord.target_field == target_field,
            TermDictionaryRecord.canonical_value == canonical_value,
        )
        existing = (await session.execute(stmt)).scalar_one_or_none()
        if existing is None:
            session.add(
                TermDictionaryRecord(
                    term=term.strip(),
                    normalized_term=norm,
                    source="user_feedback",
                    target_model=target_model,
                    target_field=target_field,
                    canonical_value=canonical_value,
                    weight=1.1,
                )
            )
            await session.commit()
        stats = await self.retriever.reload(session)
        return {"registered_term": term.strip(), "retriever_index": stats}


async def sync_enum_profiles_only(
    session: AsyncSession,
    retriever: HybridRetriever,
) -> int:
    """Helper to sync latest ColumnEnumProfile values into term_dictionary without full reload."""
    models = (await session.execute(select(SemanticModelRecord))).scalars().all()
    profiles = (
        (
            await session.execute(
                select(ColumnEnumProfile).options(selectinload(ColumnEnumProfile.table))
            )
        )
        .scalars()
        .all()
    )
    added = 0
    for model in models:
        spec = SemanticModelSpec.model_validate(model.spec_json)
        for dim in spec.dimensions:
            parts = dim.expr.split(".")
            if len(parts) != 2:
                continue
            ptbl, pcol = parts[0].strip(), parts[1].strip()
            for prof in profiles:
                if prof.table.table_name == ptbl and prof.column_name == pcol:
                    for item in prof.top_values_json:
                        val = str(item["value"])
                        norm = normalize_term(val)
                        exists = (
                            await session.execute(
                                select(TermDictionaryRecord).where(
                                    TermDictionaryRecord.normalized_term == norm,
                                    TermDictionaryRecord.source == "auto_enum",
                                    TermDictionaryRecord.target_model == spec.name,
                                    TermDictionaryRecord.target_field == dim.name,
                                    TermDictionaryRecord.canonical_value == val,
                                )
                            )
                        ).scalar_one_or_none()
                        if exists is None:
                            session.add(
                                TermDictionaryRecord(
                                    term=val,
                                    normalized_term=norm,
                                    source="auto_enum",
                                    target_model=spec.name,
                                    target_field=dim.name,
                                    canonical_value=val,
                                    weight=0.85,
                                )
                            )
                            added += 1
    if added:
        await session.commit()
        await retriever.reload(session)
    return added
