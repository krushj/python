"""The one contract every extractor implements — the whole point of the harness.

A PDF parser, an Excel flattener, a Whisper transcriber, and a keyframe captioner
all return the SAME shape, so the metrics layer never learns what produced its input.

    Extractor.extract(file) -> ExtractionResult(
        text     = "full document as markdown/plain text",
        segments = [Segment(text, locator, metadata), ...],   # page/sheet/timestamp/frame
        metadata = {n_pages, tables:[html...], n_images, modality, ...},
        status   = "ok" | "partial" | "failed",
    )

`locator` is the modality-agnostic address of a segment:
    "page:3"                 (pdf/docx)
    "sheet:Financials!A1"    (xlsx)
    "t=00:01:23.500"         (audio/video)     <- added later, no core change
    "frame:1420"             (video)           <- added later, no core change
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_FAILED = "failed"


@dataclass
class Segment:
    text: str
    locator: str                                   # where this chunk lives (page/sheet/time/frame)
    metadata: dict[str, Any] = field(default_factory=dict)  # {"type": "table"|"text"|"picture", "html": ...}


@dataclass
class ExtractionResult:
    text: str
    segments: list[Segment]
    metadata: dict[str, Any]
    status: str = STATUS_OK

    # -- convenience accessors used by the metrics layer -----------------------
    @property
    def tables_html(self) -> list[str]:
        """HTML for every table found, in reading order."""
        return list(self.metadata.get("tables", []))

    @property
    def n_pages(self) -> int:
        return int(self.metadata.get("n_pages", 0) or 0)

    @property
    def n_images(self) -> int:
        return int(self.metadata.get("n_images", 0) or 0)

    @property
    def n_tables(self) -> int:
        return int(self.metadata.get("n_tables", len(self.tables_html)) or 0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "segments": [asdict(s) for s in self.segments],
            "metadata": self.metadata,
            "status": self.status,
        }


class Extractor(ABC):
    """Base adapter. Subclasses declare identity + capabilities and implement _extract."""

    name: str = "base"
    version: str = "0"
    # which modalities this adapter can handle; the runner routes files accordingly
    modalities: set[str] = {"document"}

    @property
    def cost_per_page(self) -> float:
        from config import PRICING
        return PRICING.get(self.name, 0.0)

    @property
    def residency(self) -> str:
        from config import RESIDENCY
        return RESIDENCY.get(self.name, "unknown")

    def available(self) -> tuple[bool, str]:
        """(is_runnable, reason). Checks the import + credentials WITHOUT running.
        Lets the runner skip an extractor cleanly instead of crashing a whole run."""
        return True, "ok"

    def handles(self, modality: str) -> bool:
        return modality in self.modalities

    def warmup(self) -> None:
        """Pre-load heavy imports / models once, so one-time init cost doesn't
        land on the first file's measured latency. Override if needed; no-op by default."""
        return None

    @abstractmethod
    def _extract(self, file: Path) -> ExtractionResult:
        """Do the real work. Raise on hard failure; the wrapper turns it into a
        failed ExtractionResult so one bad file never aborts the batch."""

    def extract(self, file: Path) -> ExtractionResult:
        try:
            res = self._extract(Path(file))
            res.metadata.setdefault("extractor", self.name)
            res.metadata.setdefault("extractor_version", self.version)
            return res
        except Exception as e:  # noqa: BLE001 — deliberate: isolate per-file failure
            return self.failed(f"{type(e).__name__}: {e}")

    # -- helpers for subclasses ------------------------------------------------
    def failed(self, error: str, **meta: Any) -> ExtractionResult:
        m = {"extractor": self.name, "extractor_version": self.version, "error": error}
        m.update(meta)
        return ExtractionResult(text="", segments=[], metadata=m, status=STATUS_FAILED)
