"""Experimental Markdown section chunking with exact source offsets."""

from dataclasses import dataclass
import re

VERSION = "academic-markdown-1"
_HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


@dataclass(frozen=True)
class AcademicChunk:
    text: str
    start: int
    end: int
    section: tuple[str, ...]


def chunk_markdown(text: str, *, target_chars: int = 600) -> list[AcademicChunk]:
    """Pack paragraphs within headings and keep display math and code intact.

    The target is soft when a single atomic block is longer. Offsets use
    Python Unicode code-point indices into the input source.
    """
    if target_chars < 1:
        raise ValueError("target_chars must be positive")
    chunks: list[AcademicChunk] = []
    headings: list[tuple[int, str]] = []
    cursor = start = block_end = 0
    fence = ""
    math_end = ""

    def flush(end: int) -> None:
        nonlocal start
        if text[start:end].strip():
            chunks.append(AcademicChunk(text[start:end], start, end, tuple(t for _, t in headings)))
        start = end

    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        end = cursor + len(line)
        found_fence = _FENCE.match(line)
        heading = _HEADING.match(line) if not (fence or math_end) else None
        if heading:
            flush(cursor)
            level = len(heading[1])
            headings = [(depth, title) for depth, title in headings if depth < level]
            headings.append((level, heading[2]))
            block_end = cursor
        elif fence:
            if found_fence and found_fence[1].startswith(fence) and not found_fence[2].strip():
                fence = ""
        elif math_end:
            if stripped.endswith(math_end):
                math_end = ""
        elif found_fence:
            fence = found_fence[1]
        elif stripped.startswith(("$$", "\\[")):
            closing = "$$" if stripped.startswith("$$") else "\\]"
            if not stripped[2:].endswith(closing):
                math_end = closing
        elif not stripped:
            if end - start > target_chars:
                flush(block_end if block_end > start else end)
            block_end = end
        cursor = end

    if len(text) - start > target_chars and start < block_end < len(text):
        flush(block_end)
    flush(len(text))
    return chunks
