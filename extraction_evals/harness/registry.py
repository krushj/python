"""Pluggable extractor registry.

Adding a new extractor (Mistral OCR, faster-whisper AudioExtractor, a video
keyframe captioner) is: write an adapter subclassing Extractor, decorate it with
@register. The eval core discovers it here — no other file changes.
"""
from __future__ import annotations

from typing import Callable, Type

from extractors.base import Extractor

_REGISTRY: dict[str, Type[Extractor]] = {}


def register(cls: Type[Extractor]) -> Type[Extractor]:
    if not getattr(cls, "name", None) or cls.name == "base":
        raise ValueError(f"{cls.__name__} must set a unique `name` class attribute")
    _REGISTRY[cls.name] = cls
    return cls


def available_names() -> list[str]:
    _ensure_imported()
    return sorted(_REGISTRY)


def build(names: list[str] | None = None) -> list[Extractor]:
    """Instantiate the requested extractors (or all registered ones)."""
    _ensure_imported()
    chosen = names or list(_REGISTRY)
    out: list[Extractor] = []
    for n in chosen:
        cls = _REGISTRY.get(n)
        if cls is None:
            raise KeyError(f"unknown extractor {n!r}; registered: {sorted(_REGISTRY)}")
        out.append(cls())
    return out


_IMPORTED = False


def _ensure_imported() -> None:
    """Import adapter modules so their @register side-effects fire."""
    global _IMPORTED
    if _IMPORTED:
        return
    # importing the modules triggers registration
    import extractors.docling_extractor        # noqa: F401
    import extractors.docling_visual_extractor  # noqa: F401
    import extractors.llamaparse_extractor      # noqa: F401
    import extractors.textract_extractor        # noqa: F401
    import extractors.unstructured_extractor    # noqa: F401
    _IMPORTED = True
