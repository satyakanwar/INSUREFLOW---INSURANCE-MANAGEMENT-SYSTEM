"""Split page text into overlapping chunks.

- Chunks never cross a page boundary, so each citation names the exact page the text came from.
- Boundaries prefer paragraph breaks, then sentence ends, then spaces; a single over-long "word" is hard-split.
- Consecutive chunks of the same page share up to `overlap` characters (cut at a word boundary) to keep context.
"""

import re
from dataclasses import dataclass

from .pdf_extract import PageText

_SENTENCE_END = re.compile(r"(?<=[.!?;:])\s+")


@dataclass(frozen=True)
class TextChunk:
    index: int  # 0-based, across the whole document
    page: int
    text: str


def _pieces(text: str, size: int) -> list[str]:
    """Paragraphs, split further into sentences and then words until every piece fits in `size`."""
    out: list[str] = []
    for para in (p.strip() for p in text.split("\n\n")):
        if not para:
            continue
        if len(para) <= size:
            out.append(para)
            continue
        for sentence in _SENTENCE_END.split(para):
            sentence = sentence.strip()
            if len(sentence) <= size:
                if sentence:
                    out.append(sentence)
                continue
            word_buf = ""
            for word in sentence.split():
                while len(word) > size:  # pathological token (e.g. a long URL or table row without spaces)
                    if word_buf:
                        out.append(word_buf)
                        word_buf = ""
                    out.append(word[:size])
                    word = word[size:]
                if word_buf and len(word_buf) + 1 + len(word) > size:
                    out.append(word_buf)
                    word_buf = word
                else:
                    word_buf = f"{word_buf} {word}" if word_buf else word
            if word_buf:
                out.append(word_buf)
    return out


def _tail(text: str, overlap: int) -> str:
    if overlap <= 0 or len(text) <= overlap:
        return text if overlap > 0 else ""
    tail = text[-overlap:]
    space = tail.find(" ")
    return tail[space + 1 :] if 0 <= space < len(tail) - 1 else tail


def chunk_pages(pages: list[PageText], size: int = 1200, overlap: int = 200) -> list[TextChunk]:
    if size <= 0 or not 0 <= overlap < size:
        raise ValueError("chunk size must be positive and overlap in [0, size)")
    chunks: list[TextChunk] = []
    for page in pages:
        pieces = _pieces(page.text, size)
        current = ""
        has_new = False  # current holds text not yet emitted (not just the overlap carried from the previous chunk)
        for piece in pieces:
            sep = "\n" if current else ""
            if current and len(current) + len(sep) + len(piece) > size:
                if has_new:
                    chunks.append(TextChunk(len(chunks), page.page, current))
                carry = _tail(current, overlap)
                # keep the carried overlap only if the next piece still fits after it
                current = carry if carry and len(carry) + 1 + len(piece) <= size else ""
                sep = "\n" if current else ""
                has_new = False
            current = f"{current}{sep}{piece}"
            has_new = True
        if current and has_new:
            chunks.append(TextChunk(len(chunks), page.page, current))
    return chunks
