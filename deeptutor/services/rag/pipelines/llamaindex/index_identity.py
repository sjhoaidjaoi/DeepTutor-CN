"""Versioned vector-space and preprocessing contract for LlamaIndex."""

from dataclasses import replace
import hashlib
import json

from deeptutor.services.embedding.config import EmbeddingConfig
from deeptutor.services.rag.index_versioning import EmbeddingSignature


def index_identity(config: EmbeddingConfig, *, chunk_size: int, chunk_overlap: int) -> dict:
    return {
        "schema": 1,
        "profile_id": config.profile_id,
        "catalog_entry_id": config.catalog_entry_id,
        "canonical_model_key": config.canonical_model_key,
        "model_version": config.api_version or config.model,
        "dimension": config.dim,
        "dimensions_option": config.send_dimensions,
        "normalization_policy": "cosine-at-comparison",
        "similarity_metric": "cosine",
        "query_document_mode": "adapter-role-policy-1",
        "chunking_version": "sentence-and-source-pages-1",
        "chunk_size": chunk_size,
        "chunk_overlap": chunk_overlap,
    }


def stamp_signature(signature: EmbeddingSignature, identity: dict) -> EmbeddingSignature:
    payload = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return replace(signature, index_contract=hashlib.sha256(payload).hexdigest())
