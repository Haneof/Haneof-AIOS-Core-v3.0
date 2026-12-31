"""Rebuildable projections over the AIOS v3.0 world.

World truth lives in the versioned world store. Query modules may be rebuilt and
must expose freshness/watermark state rather than pretending a stale projection is
current.
"""

from importlib import import_module

from .search import (
    MindSearchHit,
    MindSearchPage,
    SearchHit,
    SearchPage,
    WorldSearchIndex,
    derive_dimension,
    normalize_alias,
    tokens_for,
)

__all__ = [
    "AdHocTopicCard",
    "DynamicTopicAssociator",
    "MindSearchHit",
    "MindSearchPage",
    "SearchHit",
    "SearchPage",
    "WorldSearchIndex",
    "derive_dimension",
    "normalize_alias",
    "tokens_for",
]


def __getattr__(name: str):
    if name in {"AdHocTopicCard", "DynamicTopicAssociator"}:
        module = import_module(".topic_associator", __name__)
        value = getattr(module, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(__all__))
