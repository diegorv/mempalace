"""Tests for mempalace.embedders — the embedding-model resolver."""

from unittest.mock import MagicMock, patch

import pytest

from mempalace.embedders import (
    EmbedderNotAvailable,
    EmbedderSpec,
    _PrefixedEmbedder,
    get_embedding_function,
    resolve_spec,
)


# ── resolve_spec ───────────────────────────────────────────────────────


def test_resolve_spec_none_means_default():
    assert resolve_spec(None) is None
    assert resolve_spec("") is None
    assert resolve_spec("   ") is None


def test_resolve_spec_known_alias_e5_small():
    spec = resolve_spec("multilingual-e5-small")
    assert isinstance(spec, EmbedderSpec)
    assert spec.model_name == "intfloat/multilingual-e5-small"
    assert spec.dim == 384
    assert spec.query_prefix == "query: "
    assert spec.passage_prefix == "passage: "


def test_resolve_spec_known_alias_e5_base():
    spec = resolve_spec("multilingual-e5-base")
    assert spec.model_name == "intfloat/multilingual-e5-base"
    assert spec.dim == 768


def test_resolve_spec_known_alias_paraphrase_multilingual():
    spec = resolve_spec("paraphrase-multilingual")
    assert spec.model_name == "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    assert spec.dim == 384
    assert spec.query_prefix == ""


def test_resolve_spec_passes_through_unknown_as_hf_repo():
    spec = resolve_spec("some/custom-model-v2")
    assert spec.model_name == "some/custom-model-v2"
    assert spec.dim is None
    assert spec.query_prefix == ""


# ── get_embedding_function ─────────────────────────────────────────────


def test_get_embedding_function_none_returns_none():
    """Default path: empty config → None, so ChromaDB uses its built-in."""
    assert get_embedding_function(None) is None
    assert get_embedding_function("") is None


def test_get_embedding_function_raises_when_sentence_transformers_missing():
    """If sentence-transformers isn't importable, the error is actionable."""
    fake_st_ef = MagicMock(side_effect=ImportError("No module named 'sentence_transformers'"))
    with patch(
        "chromadb.utils.embedding_functions.SentenceTransformerEmbeddingFunction",
        fake_st_ef,
    ):
        with pytest.raises(EmbedderNotAvailable) as exc_info:
            get_embedding_function("multilingual-e5-small")
    # The error message must include an install hint so users aren't stuck.
    msg = str(exc_info.value)
    assert "sentence-transformers" in msg
    assert "pip install" in msg


def test_get_embedding_function_wraps_e5_with_prefixes():
    """E5 models require 'query: '/'passage: ' prefixes — verify the wrapper kicks in."""
    base = MagicMock()
    with patch(
        "chromadb.utils.embedding_functions.SentenceTransformerEmbeddingFunction",
        return_value=base,
    ):
        ef = get_embedding_function("multilingual-e5-small")
    assert isinstance(ef, _PrefixedEmbedder)
    # Calling the wrapper prepends the passage prefix
    ef(["ola mundo"])
    base.assert_called_once_with(["passage: ola mundo"])


def test_prefixed_embedder_embed_query_uses_query_prefix():
    base = MagicMock(return_value=[[0.1, 0.2]])
    wrapper = _PrefixedEmbedder(base, "query: ", "passage: ")
    wrapper.embed_query(["qual o prazo?"])
    base.assert_called_once_with(["query: qual o prazo?"])


def test_get_embedding_function_unknown_model_without_prefix():
    """Unknown HF repos don't get prefix-wrapping unless listed in aliases."""
    base = MagicMock()
    with patch(
        "chromadb.utils.embedding_functions.SentenceTransformerEmbeddingFunction",
        return_value=base,
    ):
        ef = get_embedding_function("some/other-model")
    # No wrapper when spec has no prefixes configured
    assert ef is base
