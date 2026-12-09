"""
Thai in the search index.

Thai is written without spaces between words, and SQLite's full-text
tokenizer only splits text at spaces and punctuation - so a whole Thai
sentence was one "word" to it. Searching สมาธิ in "การฝึกสมาธิทำให้จิตใจสงบ"
found nothing; only the whole run of text did.

So the index (db.py's documents_search) keeps its own copy of each page's
text with every Thai run split into words by pythainlp - the same
dictionary-based splitter the spell-check uses - and an invisible
zero-width space (SEPARATOR) between the words: the tokenizer is told that
is a separator, and a search result's excerpt reads as the page did once
it's taken out again. Queries are split the same way, so a Thai word or
phrase is looked up as the same words in the same order (db.search).

Two more things the tokenizer needed telling:
  - Thai vowel and tone marks are part of a word (TOKENIZER's tokenchars).
    By default it splits at them, so ไม่ ("not"), ไม้ ("wood") and ไม were
    all the same word to it, and a highlight stopped short of a trailing
    vowel.
  - Nothing else: Latin text is tokenized as before (café still matches
    cafe).

A dictionary splitter keeps compound words whole (ความอดทน is one word), so
a search for part of one (อดทน) also looks for it as plain text - see
db.search.
"""
import re
import unicodedata

SEPARATOR = "​"  # zero-width space: between Thai words in the index, invisible if shown
_THAI_RUN = re.compile(r"[฀-๿]+")
# Thai combining marks: the vowels above and below a letter, and the tone marks.
THAI_MARKS = "".join(chr(c) for c in range(0x0E00, 0x0E80) if unicodedata.category(chr(c)) == "Mn")
TOKENIZER = f"unicode61 tokenchars '{THAI_MARKS}' separators '{SEPARATOR}'"


def has_thai(text) -> bool:
    return bool(text) and bool(_THAI_RUN.search(str(text)))


def words(thai_run: str) -> list[str]:
    """A run of Thai text as words (pythainlp's newmm, its default)."""
    from pythainlp.tokenize import word_tokenize  # loads its dictionary - only when there's Thai
    return [w for w in word_tokenize(thai_run, engine="newmm", keep_whitespace=False) if w.strip()]


_PARAGRAPHS = re.compile(r"\n\s*\n")


def _is_thai(ch: str) -> bool:
    return "฀" <= ch <= "๿"


def flow(text):
    """`text` with each paragraph's printed lines joined up - pages keep the
    scan's line breaks for checking (see page_text.py), but a word or phrase
    that wraps from one line to the next is one word or phrase to search.
    The same joins as the book's (pipeline/paragraphs.join_lines): Thai lines
    meet without a space, a hyphen that split a word goes, anything else
    gets a space. Registered as the SQL function search_text."""
    if text is None or "\n" not in str(text):
        return text
    out = []
    for block in _PARAGRAPHS.split(str(text)):
        joined, spaced = "", False
        for raw in block.split("\n"):
            line = raw.strip()
            if not line:
                continue
            if not joined:
                joined = line
            elif spaced:  # the line before ended between two phrases (see join_lines)
                joined += " " + line
            elif joined.endswith("-") and len(joined) > 1 and _is_thai(joined[-2]) and _is_thai(line[0]):
                joined = joined[:-1] + line  # a Thai word split across the lines
            elif joined.endswith("-") and len(joined) > 1 and joined[-2].isalpha() and line[0].isalpha():
                joined += line  # "well-" + "known"
            elif _is_thai(joined[-1]) and _is_thai(line[0]):
                joined += line
            else:
                joined += " " + line
            spaced = raw != raw.rstrip()
        out.append(joined)
    return "\n\n".join(out)


def index_form(text):
    """`text` as the search index keeps it: its lines joined up (flow), and
    every Thai run split into words with SEPARATOR between them. Registered
    as the SQL function thai_index_form (see db.get_connection)."""
    text = flow(text)
    if text is None or not has_thai(text):
        return text
    return _THAI_RUN.sub(lambda m: SEPARATOR.join(words(m.group(0))), str(text))


def query_terms(chunk: str) -> list[str]:
    """One space-separated piece of a search, as the index's words: a Thai
    piece split the same way the index was (so the same words in the same
    order find it), anything else as it is."""
    return [t for t in re.split(rf"[\s{SEPARATOR}]+", index_form(chunk)) if t]
