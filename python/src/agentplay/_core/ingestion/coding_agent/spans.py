"""Universal transcript payload shapes.

Every coding-agent source (local ~/.claude file walks,
and so on) normalizes its raw transcript into this single
shape. Extractors only ever see `SpanData` lists — they don't know
which source produced them.

Shared source constants (`MAX_SESSION_BYTES`, `OversizedSessionError`)
live in `_sources/_base.py`, so extractors only
import `spans` and sources additionally import `_sources/_base`.

# Why dataclasses, not Pydantic

These shapes flow inside a single extractor call. They're not
persisted, not validated at API boundaries, and not exposed through
JSON. `@dataclass` is lighter and keeps the parsers simple.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

_SENTINEL_MODEL_IDS: frozenset[str] = frozenset(
    {"default", "default_routing", "unknown", "none", "n/a"}
)
_STRIP_SENTINEL_SUFFIX_RE = re.compile(
    r"\s*\((?:default|default_routing|unknown|none|n/a)\)$", re.IGNORECASE
)


def model_id_or_none(raw: object) -> str | None:
    """Return a trustworthy model identifier, or ``None`` for a sentinel.

    Transcript formats occasionally emit internal placeholders such as
    ``<synthetic>`` instead of the model that generated a user-visible turn.
    They are not model identifiers and must not become model buckets in
    per-model views or pricing. This deliberately does not
    guess aliases: a real provider model id is preserved exactly.
    """
    if not isinstance(raw, str):
        return None
    model_id = raw.strip()
    if not model_id:
        return None
    if model_id.startswith("<") and model_id.endswith(">"):
        return None
    if model_id.startswith("(") and model_id.endswith(")"):
        return None
    # Strip trailing parenthetical sentinels so composite strings like
    # "claude-sonnet-4-6 (default_routing)" resolve to the real model.
    model_id = _STRIP_SENTINEL_SUFFIX_RE.sub("", model_id).strip()
    if not model_id:
        return None
    if model_id.lower() in _SENTINEL_MODEL_IDS:
        return None
    return model_id


@dataclass
class DiscoveredSession:
    """Lightweight session info — what a source returns from discovery.

    Carries just enough to decide whether to fetch the full transcript
    (size estimate, time bounds). The actual spans live behind a second
    call (`get_spans_by_session(session_id)`).
    """

    session_id: str
    span_count: int
    last_span_time: datetime
    start_time: datetime
    end_time: datetime


@dataclass
class SpanData:
    """One span from a parsed transcript.

    The unit every parser emits and every analyzer consumes. Shape is
    loosely inspired by OpenTelemetry's Span (parent_id, span_kind,
    status_code, attributes) while
    Claude Code / Codex / Copilot transcripts get synthesized into that
    shape by their respective parsers.

    `attributes` is the bag where every parser stashes source-specific
    fields. The convenience properties below name the ones we read
    everywhere so call sites don't sprinkle string keys.
    """

    span_id: str
    trace_id: str
    parent_id: str | None
    name: str
    span_kind: str  # AGENT | TOOL | LLM | CHAIN | ... (OpenInference-style taxonomy)
    status_code: str  # OK | ERROR | UNSET
    start_time: datetime
    end_time: datetime
    attributes: dict = field(default_factory=dict)


    @property
    def tool_name(self) -> str | None:
        return self.attributes.get("tool.name") or self.attributes.get("name")

    @property
    def input_value(self) -> str | None:
        return self.attributes.get("input.value")

    @property
    def output_value(self) -> str | None:
        return self.attributes.get("output.value")


    @property
    def project_name(self) -> str | None:
        # Both flat ("project.name") and nested ({"project": {"name": ...}})
        # shapes: our synthesized spans emit flat, nested is also accepted.
        if "project.name" in self.attributes:
            return self.attributes["project.name"]
        project = self.attributes.get("project")
        if isinstance(project, dict):
            return project.get("name")
        return None

    @property
    def model_name(self) -> str | None:
        return self.attributes.get("llm.model_name")


    @property
    def prompt_tokens(self) -> int:
        return int(self.attributes.get("llm.token_count.prompt", 0))

    @property
    def completion_tokens(self) -> int:
        return int(self.attributes.get("llm.token_count.completion", 0))


@dataclass
class TraceData:
    """One trace — typically one agent session or one conversation turn.

    `root_span` is the synthesized `Session` span every parser emits as
    `span_id = "<trace_id>:root"`. Turn spans and tool spans hang off it.
    """

    trace_id: str
    start_time: datetime
    end_time: datetime
    spans: list[SpanData] = field(default_factory=list)


__all__ = [
    "DiscoveredSession",
    "SpanData",
    "TraceData",
    "model_id_or_none",
]
