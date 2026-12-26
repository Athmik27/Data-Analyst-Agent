"""Hybrid retrieval over the data dictionary and the live schema.

Score = normalised BM25 (lexical relevance) + a bonus when the query names a table or
column identifier exactly. Everything runs in memory, so it works on any SQLite file,
including CSVs the user just uploaded.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from rank_bm25 import BM25Plus

from ..tools.schema import describe_database, table_text

DEFAULT_DICTIONARY = Path(__file__).resolve().parent.parent / "data" / "dictionary.md"
_TOKEN = re.compile(r"[a-z0-9_]+")


def _tokens(text: str) -> list[str]:
    out = []
    for t in _TOKEN.findall(text.lower()):
        out.append(t)
        out.extend(p for p in t.split("_") if p and p != t)
        if len(t) > 3 and t.endswith("s"):  # crude plural folding: orders -> order
            out.append(t[:-1])
    return out


@dataclass(frozen=True)
class Chunk:
    id: str
    title: str
    text: str
    identifiers: frozenset[str]
    pinned: bool = False  # always included in results (core business definitions)


PINNED_TITLES = {"business definitions"}


def _split_dictionary(md: str) -> list[Chunk]:
    chunks = []
    for part in re.split(r"(?m)^## ", md):
        part = part.strip()
        if not part or part.startswith("# "):
            continue
        title, _, body = part.partition("\n")
        key = title.strip().lower()
        chunks.append(
            Chunk(f"dict:{key}", title.strip(), f"{title}\n{body}".strip(), frozenset(), pinned=key in PINNED_TITLES)
        )
    return chunks


class DictionaryIndex:
    def __init__(self, chunks: list[Chunk]):
        if not chunks:
            raise ValueError("DictionaryIndex needs at least one chunk")
        self.chunks = chunks
        self._bm25 = BM25Plus([_tokens(c.title + " " + c.text) for c in chunks])

    @classmethod
    def from_sources(cls, db_path: Path | str, dictionary_path: Path | str | None = DEFAULT_DICTIONARY):
        chunks: list[Chunk] = []
        # The bundled dictionary describes the sample DB only; skip it for other databases.
        db_tables = describe_database(db_path)
        names = {d["table"] for d in db_tables}
        if dictionary_path and Path(dictionary_path).exists() and {"orders", "customers"} <= names:
            chunks += _split_dictionary(Path(dictionary_path).read_text(encoding="utf-8"))
        for d in db_tables:
            ids = {d["table"].lower(), *(c["name"].lower() for c in d["columns"])}
            chunks.append(Chunk(f"schema:{d['table']}", f"Schema {d['table']}", table_text(d), frozenset(ids)))
        return cls(chunks)

    def search(self, query: str, k: int = 4) -> list[Chunk]:
        q = _tokens(query)
        raw = self._bm25.get_scores(q)
        top = max(raw) if len(raw) and max(raw) > 0 else 1.0
        qset = set(q)
        scored = []
        for chunk, s in zip(self.chunks, raw):
            bonus = 0.2 if chunk.identifiers & qset else 0.0
            scored.append((s / top + bonus, chunk))
        scored.sort(key=lambda x: x[0], reverse=True)
        pinned = [c for c in self.chunks if c.pinned]
        ranked = [c for _, c in scored if not c.pinned]
        return pinned + ranked[:k]

    def context_for(self, query: str, k: int = 4) -> str:
        return "\n\n".join(c.text for c in self.search(query, k))
