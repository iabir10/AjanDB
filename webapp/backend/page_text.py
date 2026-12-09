"""
A page's text as the book has it.

Pages are stored the way they're checked: each printed line on a line of its
own, exactly as the scan has it (see convert.pdf_to_markdown and
pipeline/vision_ocr.PROMPT), so the text beside the scan in the review
matches it line for line. A book - the Word files, the Markdown export, what
Data Generation works from - wants paragraphs instead. This joins each
paragraph's wrapped lines back up (pipeline/paragraphs.reflow: Thai without
a space, a word split by a hyphen mended), and keeps the lines that are
meant to be lines: verse, a chant, a list, a heading, a table, an image.

Whether a paragraph's lines are wrapped prose is judged against how much a
full line of the same book holds - so a chant's short lines stay as they
are while the prose around it flows.

Only pages that keep the scan's lines are joined: those read from a PDF
since 2026-12-09 (documents.lines_kept - see convert._lines_kept). A page
from before has its paragraphs as one line each already, any line break in
it meant (verse, a list); a text file's line breaks are its author's.
"""
import re

from . import convert  # noqa: F401 - puts the pipeline on sys.path
from pipeline import paragraphs  # noqa: E402

_BLOCKS = re.compile(r"\n\s*\n")
# Lines markdown gives a meaning of their own: a heading, a list item, a
# quote, a table row, an image, a "*[...]*" note. Never joined to others.
_STRUCTURE = re.compile(r"^\s*(#{1,6}\s|[-*+]\s|\d+[.)]\s|>|\||!\[|\*\[)")


def _blocks(markdown: str) -> list[list[str]]:
    """The page's paragraphs (blocks between blank lines), each as its lines -
    as stored, a space at a line's end included: it says the break fell
    between two phrases (see paragraphs.join_lines)."""
    blocks = []
    for block in _BLOCKS.split((markdown or "").strip()):
        lines = [line for line in block.split("\n") if line.strip()]
        if lines:
            blocks.append(lines)
    return blocks


def _flowable(lines: list[str]) -> bool:
    return len(lines) > 1 and not any(_STRUCTURE.match(line) for line in lines)


def full_width(markdowns: list[str]) -> float:
    """How much a full line holds in these pages: measured on paragraphs of
    more than one line only - a one-line paragraph (a heading, or a page
    stored before pages kept their lines, one long line a paragraph) says
    nothing about where the page's lines wrap."""
    lines = [line.strip() for markdown in markdowns for block in _blocks(markdown) if _flowable(block)
             for line in block]
    return paragraphs.full_line_width(lines)


def as_book(markdown: str, full: float | None = None) -> str:
    """One page's text with its wrapped paragraphs joined back up (see the
    module docstring). `full`: how much a full line of the book holds
    (full_width over all its pages); by default, this page's own."""
    if full is None:
        full = full_width([markdown])
    out = []
    for lines in _blocks(markdown):
        out.append(paragraphs.reflow("\n".join(lines), full) if _flowable(lines)
                   else "\n".join(line.rstrip() for line in lines))
    return "\n\n".join(out)


def book_pages(chunks: list[dict]) -> list[dict]:
    """A book's pages (as db.get_book_chunks gives them) with their text as
    the book has it, each judged against the whole book's full line width.
    Only pages that keep the scan's printed lines (`lines_kept`) are joined:
    a page from before, whose paragraphs are already one line each, and a
    text file's own line breaks stay as they are."""
    full = full_width([chunk["markdown"] for chunk in chunks if chunk.get("lines_kept")])
    return [{**chunk, "markdown": as_book(chunk["markdown"], full)} if chunk.get("lines_kept") else chunk
            for chunk in chunks]


def book_text(page: dict, full: float | None = None) -> str:
    """One page's text as the book has it (see book_pages). `full`: how much
    a full line of its book holds (full_width over the book's pages) - pass
    it whenever the book is at hand: judged against itself alone, a page of
    nothing but verse or a chant looks like full lines and gets joined."""
    return as_book(page["markdown"], full) if page.get("lines_kept") else page["markdown"]
