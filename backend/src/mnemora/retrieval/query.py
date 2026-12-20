"""User text sanitization for safe full-text queries (D7)."""

import re
import unicodedata

_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)


def sanitize_query(text: str) -> str:
    """Turn arbitrary user text into a quoted FTS5 query.

    Only alphanumeric tokens survive; each is wrapped as an FTS5 phrase so
    operators, quotes, parentheses and punctuation cannot raise syntax errors.
    """
    normalized = unicodedata.normalize("NFC", text)
    return " ".join(f'"{token}"' for token in _TOKEN.findall(normalized))
