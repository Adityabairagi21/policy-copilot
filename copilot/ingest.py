"""Turn policy markdown files into section-level chunks.

Each chunk is one numbered section (e.g. FIN-01 §4.2), so a citation points at the
exact clause a person can open and check. The heading path is kept in the chunk text
because headings carry much of the meaning ("Tier 2 cities" only makes sense under
"Hotel limits").
"""
from __future__ import annotations

import re
from dataclasses import dataclass, asdict
from pathlib import Path

FRONT_MATTER = re.compile(r"^---\n(.*?)\n---\n", re.S)
HEADING = re.compile(r"^(#{1,4})\s+(.*)$")
SECTION_NO = re.compile(r"^(\d+(?:\.\d+)*)\.?\s+(.*)$")


@dataclass
class Chunk:
    chunk_id: str      # e.g. "FIN-01#4.2"
    doc_id: str        # e.g. "FIN-01"
    doc_title: str
    section: str       # e.g. "4.2"
    heading: str       # e.g. "Hotel limits (per night) > Tier 2 cities"
    text: str          # body text only
    version: str
    effective: str

    @property
    def citation(self) -> str:
        return f"{self.doc_id} §{self.section}" if self.section else self.doc_id

    def index_text(self) -> str:
        """What gets embedded / keyword-indexed: title + heading path + body."""
        return f"{self.doc_title}. {self.heading}. {self.text}"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["citation"] = self.citation
        return d


def parse_front_matter(raw: str) -> tuple[dict, str]:
    m = FRONT_MATTER.match(raw)
    if not m:
        raise ValueError("policy file is missing its front matter block")
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    for required in ("doc_id", "title"):
        if required not in meta:
            raise ValueError(f"front matter is missing '{required}'")
    return meta, raw[m.end():]


def chunk_markdown(raw: str) -> list[Chunk]:
    raw = raw.replace("\r\n", "\n")
    meta, body = parse_front_matter(raw)
    chunks: list[Chunk] = []
    path: dict[int, tuple[str, str]] = {}  # heading level -> (section no, title)
    buf: list[str] = []

    def flush():
        text = " ".join(l.strip() for l in buf if l.strip())
        buf.clear()
        if not text or not path:
            return
        deepest = max(path)
        section = path[deepest][0]
        heading = " > ".join(path[l][1] for l in sorted(path) if l > 1)
        chunks.append(Chunk(
            chunk_id=f"{meta['doc_id']}#{section or 'intro'}",
            doc_id=meta["doc_id"], doc_title=meta["title"], section=section,
            heading=heading or meta["title"], text=text,
            version=meta.get("version", ""), effective=meta.get("effective", ""),
        ))

    for line in body.splitlines():
        h = HEADING.match(line)
        if h:
            flush()
            level = len(h.group(1))
            title = h.group(2).strip()
            sm = SECTION_NO.match(title)
            number, name = (sm.group(1), sm.group(2)) if sm else ("", title)
            for deeper in [l for l in path if l >= level]:
                del path[deeper]
            path[level] = (number, name)
        else:
            buf.append(line)
    flush()
    return chunks


def load_corpus(policy_dir: Path) -> list[Chunk]:
    chunks: list[Chunk] = []
    for f in sorted(Path(policy_dir).glob("*.md")):
        chunks.extend(chunk_markdown(f.read_text(encoding="utf-8")))
    ids = [c.chunk_id for c in chunks]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"duplicate section ids: {sorted(dupes)}")
    return chunks
