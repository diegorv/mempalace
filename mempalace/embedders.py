"""
embedders.py — Resolve an embedding model name to a ChromaDB embedding function.

Default path is ``None`` — the backend uses ChromaDB's built-in
``all-MiniLM-L6-v2`` (384 dim, English-first, onnxruntime). Users who need
multilingual recall (e.g. pt-BR + en corpora) can opt in to a different model
by setting ``MEMPALACE_EMBEDDING_MODEL`` or the ``embedding_model`` key in
``~/.mempalace/config.json``.

Supported aliases (resolved to a concrete HuggingFace repo + configuration):

    multilingual-e5-small   → intfloat/multilingual-e5-small   (384 dim, 512 tok)
    multilingual-e5-base    → intfloat/multilingual-e5-base    (768 dim, 512 tok)
    multilingual-e5-large   → intfloat/multilingual-e5-large   (1024 dim, 512 tok)
    paraphrase-multilingual → sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2

Any other string is treated as a HuggingFace repo name verbatim.

All non-default models require the optional ``sentence-transformers``
dependency. Install with::

    pip install "mempalace[multilingual]"

or::

    pip install sentence-transformers

Switching models requires rebuilding the palace — embeddings from different
models are not directly comparable in the same HNSW space.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


class EmbedderNotAvailable(RuntimeError):
    """Raised when the requested embedder cannot be constructed.

    Usually means the optional ``sentence-transformers`` package is missing
    or the model name isn't recognized.
    """


@dataclass(frozen=True)
class EmbedderSpec:
    """Resolved configuration for a named embedding model."""

    model_name: str  # HuggingFace repo name (canonical)
    dim: Optional[int]  # Expected output dimensionality (None if unknown)
    query_prefix: str = ""  # Prepended to queries before embedding
    passage_prefix: str = ""  # Prepended to documents before embedding


# ── Known model aliases ────────────────────────────────────────────────────
# Models in this table have been verified to work with the ChromaDB
# ``SentenceTransformerEmbeddingFunction`` and have known dimensionality.
_ALIASES: dict = {
    "multilingual-e5-small": EmbedderSpec(
        model_name="intfloat/multilingual-e5-small",
        dim=384,
        query_prefix="query: ",
        passage_prefix="passage: ",
    ),
    "multilingual-e5-base": EmbedderSpec(
        model_name="intfloat/multilingual-e5-base",
        dim=768,
        query_prefix="query: ",
        passage_prefix="passage: ",
    ),
    "multilingual-e5-large": EmbedderSpec(
        model_name="intfloat/multilingual-e5-large",
        dim=1024,
        query_prefix="query: ",
        passage_prefix="passage: ",
    ),
    "paraphrase-multilingual": EmbedderSpec(
        model_name="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        dim=384,
    ),
}


def resolve_spec(model: Optional[str]) -> Optional[EmbedderSpec]:
    """Turn a config value into an :class:`EmbedderSpec`, or ``None`` for the default.

    Treats empty strings and the literal default as ``None`` so callers can
    unconditionally pass the config value through.
    """
    if not model:
        return None
    model = model.strip()
    if not model:
        return None
    if model in _ALIASES:
        return _ALIASES[model]
    # Unknown alias — treat as raw HF repo. Unknown dim; no prefixes.
    return EmbedderSpec(model_name=model, dim=None)


def get_embedding_function(model: Optional[str]):
    """Return a ChromaDB-compatible embedding function for ``model``, or ``None``.

    ``None`` means "use the backend's default" — callers should not pass an
    ``embedding_function=`` at all in that case, so ChromaDB selects its
    built-in ``all-MiniLM-L6-v2``.

    For any non-default model, requires ``sentence-transformers``. Raises
    :class:`EmbedderNotAvailable` with a concrete install hint if missing.
    """
    spec = resolve_spec(model)
    if spec is None:
        return None

    try:
        from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction
    except ImportError as exc:  # pragma: no cover - defensive
        raise EmbedderNotAvailable(
            "ChromaDB embedding_functions module unavailable: " + str(exc)
        ) from exc

    try:
        base = SentenceTransformerEmbeddingFunction(model_name=spec.model_name)
    except (ImportError, ModuleNotFoundError) as exc:
        raise EmbedderNotAvailable(
            f"Model '{spec.model_name}' requires sentence-transformers.\n"
            "Install with:  pip install 'mempalace[multilingual]'\n"
            f"Underlying error: {exc}"
        ) from exc

    # Models that need per-input prefixes (e.g. intfloat/e5 family) get wrapped
    # so writes and queries attach the right prefix automatically.
    if not spec.query_prefix and not spec.passage_prefix:
        return base

    return _PrefixedEmbedder(base, spec.query_prefix, spec.passage_prefix)


class _PrefixedEmbedder:
    """Wraps a SentenceTransformerEmbeddingFunction to prepend input prefixes.

    E5-family models expect ``"query: "`` and ``"passage: "`` prefixes; skipping
    them measurably degrades retrieval quality. ChromaDB calls the embedder
    the same way for writes and queries, so we default to the passage prefix
    and provide ``embed_query`` for explicit query-time calls. Callers that
    want query prefixing should route through :func:`embed_query` (currently
    unused by ChromaDB's query path — left for future wiring in
    ``backends/chroma.py::query``).
    """

    def __init__(self, base, query_prefix: str, passage_prefix: str):
        self._base = base
        self._query_prefix = query_prefix
        self._passage_prefix = passage_prefix

    def __call__(self, input):
        # ChromaDB's embedding_function protocol: called with a list of
        # strings for both writes and queries. We can't distinguish here —
        # default to the passage prefix (the far more common case: writes
        # outnumber queries by orders of magnitude).
        if self._passage_prefix:
            input = [self._passage_prefix + t for t in input]
        return self._base(input)

    def embed_query(self, texts):
        """Explicit query-time embedding with the query prefix.

        Not part of ChromaDB's standard embedding_function protocol; exposed
        for callers that want the E5 query prefix applied (see e5 model card).
        """
        if self._query_prefix:
            texts = [self._query_prefix + t for t in texts]
        return self._base(texts)

    # Proxy attribute access so tests / introspection see the underlying model.
    def __getattr__(self, item):
        return getattr(self._base, item)
