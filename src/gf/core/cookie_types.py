"""Define the cookie record contract shared across modules.

The TypedDict anchors the type without a circular import.
"""

from typing import TypedDict


class CookieRecord(TypedDict):
    """Describe the canonical cookie record.

    A missing domain or path is an empty string, which marks a legacy record.
    """

    name: str
    value: str
    domain: str
    path: str
