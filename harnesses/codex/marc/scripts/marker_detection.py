"""Tolerant heading detection shared by the review gate and claim protocol.

These transformations are for suspected markers only. Counting still parses
the original exact grammar, with its existing author-association checks.
"""
from __future__ import annotations

import html
import re
import unicodedata

_TAG_RE = re.compile(r"<!--|-->|<[^>\r\n\u2028\u2029\x0b\x0c]*>")
_DECOR_RE = re.compile(r"[`*_~\\]")
# Narrow Cyrillic look-alikes in role names, including the reported sec/techlead
# evasion (#422). General script-confusable matching is out of scope: a full
# skeleton mapping can turn unrelated multilingual prose into marker suspects.
_ROLE_CONFUSABLES = str.maketrans("ѕесатһ", "secath")


def detection_lines(body: str, limit: int) -> list[str]:
    """Return candidate prefixes within the first substantive heading lines.

    Empty markup-only lines don't spend the detection window (#422). Preserve
    U+2028's existing line-break interpretation, but also inspect a joined
    variant of each physical line to catch an embedded separator inside a
    marker word. Ordinary preambles still consume the window.
    """
    text = html.unescape(unicodedata.normalize("NFKC", body))
    text = unicodedata.normalize("NFKC", text)
    text = "".join(ch for ch in text if unicodedata.category(ch) not in ("Cf", "Mn"))
    text = _DECOR_RE.sub("", _TAG_RE.sub("", text))

    def normalize(line: str) -> str:
        line = re.sub(r"\s+", " ", line).strip().lower().translate(_ROLE_CONFUSABLES)
        return line.lstrip("#> -+=|").lstrip()

    candidates = []
    count = 0
    for line in re.split(r"[\r\n\u2029\x0b\x0c]", text):
        if "\u2028" in line:
            joined = normalize(line.replace("\u2028", ""))
            if joined:
                candidates.append(joined)
        for part in line.split("\u2028"):
            normalized = normalize(part)
            if not normalized:
                continue
            candidates.append(normalized)
            count += 1
            if count == limit:
                return candidates
    return candidates
