"""Retrieval half of the RAG assistant: Markdown help articles + the public plan catalogue, chunked and ranked with BM25.

BM25 is pure Python and needs no embedding service, which keeps the assistant runnable offline and in tests. The corpus is a few
hundred chunks, so building the index in memory on every catalogue refresh is cheap.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_TOKEN = re.compile(r"[a-z0-9]+")
_STOP_WORDS = """
a an and are as at be by can do does for from has have how i if in into is it its me my of on or our so than that the their
them then there these this to up us was we what when where which who why will with you your
"""
_STOP = frozenset(_STOP_WORDS.split())


def tokenize(text: str) -> list[str]:
    out = []
    for tok in _TOKEN.findall(text.lower()):
        if tok in _STOP:
            continue
        # Light stemming so "claims"/"claim", "renewals"/"renewal", "documents"/"document" match.
        if len(tok) > 4 and tok.endswith("ies"):
            tok = tok[:-3] + "y"
        elif len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
            tok = tok[:-1]
        out.append(tok)
    return out


@dataclass(frozen=True)
class Chunk:
    id: str
    title: str
    source: str  # article file stem, or "plan:<code>"
    text: str
    url: str | None = None  # portal path to open for more detail
    tokens: tuple[str, ...] = field(default=(), compare=False, repr=False)
    audience: str = "customer"  # customer | staff (staff articles are served only to verified staff tokens)


CUSTOMER = frozenset({"customer"})
STAFF = frozenset({"customer", "staff"})


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float


def chunk_markdown(source: str, markdown: str) -> list[Chunk]:
    """One chunk per '## ' section; the '# ' title and the 'url:' / 'audience:' header lines apply to every section."""
    title = source.replace("-", " ").title()
    url: str | None = None
    audience = "customer"
    sections: list[tuple[str, list[str]]] = []
    current: tuple[str, list[str]] | None = None
    for line in markdown.splitlines():
        if line.startswith("# "):
            title = line[2:].strip()
        elif line.lower().startswith("url:") and current is None:
            url = line.split(":", 1)[1].strip() or None
        elif line.lower().startswith("audience:") and current is None:
            audience = "staff" if line.split(":", 1)[1].strip().lower() == "staff" else "customer"
        elif line.startswith("## "):
            current = (line[3:].strip(), [])
            sections.append(current)
        elif current is not None:
            current[1].append(line)
    chunks = []
    for i, (heading, body) in enumerate(sections):
        text = "\n".join(body).strip()
        if not text:
            continue
        full_title = f"{title} - {heading}"
        chunks.append(
            Chunk(
                id=f"{source}#{i}",
                title=full_title,
                source=source,
                text=text,
                url=url,
                tokens=tuple(tokenize(f"{full_title} {heading} {text}")),
                audience=audience,
            )
        )
    return chunks


def load_articles(directory: str | Path) -> list[Chunk]:
    chunks: list[Chunk] = []
    for path in sorted(Path(directory).glob("*.md")):
        chunks.extend(chunk_markdown(path.stem, path.read_text(encoding="utf-8")))
    return chunks


def _inr(amount: int) -> str:
    """Indian digit grouping: 500000 -> 5,00,000."""
    s = str(amount)
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups) + "," + tail


def plan_chunks(plans: list[dict[str, Any]]) -> list[Chunk]:
    """Turn the public plan catalogue (product-service PlanOut, camelCase) into one chunk per active plan."""
    chunks = []
    for p in plans:
        if not p.get("isActive", True):
            continue
        name, code = p.get("name", "Plan"), p.get("code", "")
        lines = [
            f"{name} ({code}) is a {str(p.get('planType', '')).replace('_', ' ').lower()} health plan"
            f" in the {p.get('categoryName', '')} category.",
        ]
        if p.get("tagline"):
            lines.append(str(p["tagline"]))
        if p.get("description"):
            lines.append(str(p["description"]))
        lines.append(
            f"Entry age {p.get('minEntryAge')}-{p.get('maxEntryAge')} years; up to {p.get('maxMembers')} member(s); "
            f"policy term {p.get('policyTermYears', 1)} year(s)."
        )
        si = p.get("sumInsuredOptions") or []
        if si:
            lines.append("Sum insured options (Rs): " + ", ".join(_inr(int(x)) for x in si) + ".")
        if p.get("keyFeatures"):
            lines.append("Key features: " + "; ".join(p["keyFeatures"]) + ".")
        for c in p.get("coverage") or []:
            limit = f" (limit: {c['limit']})" if c.get("limit") else ""
            lines.append(f"Covers {c.get('name')}: {c.get('description', '')}{limit}.")
        if p.get("waitingPeriods"):
            lines.append(
                "Waiting periods: " + "; ".join(f"{w.get('condition')} {w.get('months')} months" for w in p["waitingPeriods"]) + "."
            )
        if p.get("exclusions"):
            lines.append("Exclusions: " + "; ".join(p["exclusions"]) + ".")
        if p.get("startingPremiumHint"):
            lines.append(f"Illustrative starting premium from Rs {p['startingPremiumHint']} per year (not insurer-approved).")
        text = "\n".join(lines)
        title = f"Plan: {name}"
        chunks.append(
            Chunk(
                id=f"plan:{code or p.get('id')}",
                title=title,
                source=f"plan:{code}",
                text=text,
                url=f"/plans/{p['id']}" if p.get("id") else "/plans",
                tokens=tuple(tokenize(f"{title} {name} {code} {text}")),
            )
        )
    return chunks


class Bm25Index:
    def __init__(self, chunks: list[Chunk], k1: float = 1.5, b: float = 0.75) -> None:
        self.chunks = chunks
        self.k1, self.b = k1, b
        self._tf = [Counter(c.tokens) for c in chunks]
        self._len = [len(c.tokens) for c in chunks]
        self._avg = (sum(self._len) / len(chunks)) if chunks else 0.0
        df: Counter[str] = Counter()
        for tf in self._tf:
            df.update(tf.keys())
        n = len(chunks)
        self._idf = {t: math.log(1 + (n - d + 0.5) / (d + 0.5)) for t, d in df.items()}

    def __len__(self) -> int:
        return len(self.chunks)

    def search(self, query: str, k: int = 4, min_score: float = 0.5, audiences: frozenset[str] = CUSTOMER) -> list[Hit]:
        terms = set(tokenize(query))
        if not terms or not self.chunks:
            return []
        hits = []
        for i, tf in enumerate(self._tf):
            if self.chunks[i].audience not in audiences:
                continue
            score = 0.0
            for t in terms:
                f = tf.get(t)
                if not f:
                    continue
                norm = self.k1 * (1 - self.b + self.b * self._len[i] / (self._avg or 1))
                score += self._idf[t] * f * (self.k1 + 1) / (f + norm)
            if score >= min_score:
                hits.append(Hit(self.chunks[i], score))
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:k]
