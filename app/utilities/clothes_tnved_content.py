"""Composition rules shared by clothing forms, imports and order copies."""

import re


LEATHER_TNVED_PREFIX = "4203"
LEATHER_MATERIAL_PATTERN = (
    r"(?:^|[,;\r\n/+])\s*(?:\d+(?:[.,]\d+)?\s*%?\s*)?"
    r"(?:кожа|натуральная\s+кожа|композиционная\s+кожа)"
    r"(?:\s*\d+(?:[.,]\d+)?\s*%?)?\s*(?=$|[,;\r\n/+])"
)
LEATHER_TNVED_CONTENT_ERROR = (
    "ТН ВЭД с первыми цифрами 4203 разрешён только при наличии в составе "
    "материала «Кожа», «Натуральная кожа» или «Композиционная кожа»."
)
LEATHER_TNVED_CONTENT_RULE = {
    "prefix": LEATHER_TNVED_PREFIX,
    "materialPattern": LEATHER_MATERIAL_PATTERN,
    "message": LEATHER_TNVED_CONTENT_ERROR,
}

ARTIFICIAL_FUR_TNVED_CONTENT_ERROR = (
    "ТН ВЭД с первыми цифрами 4304 разрешён только при наличии в составе "
    "материала «Экомех» или «Искусственный мех»."
)
ARTIFICIAL_FUR_TNVED_CONTENT_RULE = {
    "prefix": "4304",
    "materialPattern": (
        r"(?:^|[,;\r\n/+])\s*(?:\d+(?:[.,]\d+)?\s*%?\s*)?"
        r"(?:экомех|искусственный\s+мех)"
        r"(?:\s*\d+(?:[.,]\d+)?\s*%?)?\s*(?=$|[,;\r\n/+])"
    ),
    "message": ARTIFICIAL_FUR_TNVED_CONTENT_ERROR,
}
CLOTHES_TNVED_CONTENT_RULES = (LEATHER_TNVED_CONTENT_RULE, ARTIFICIAL_FUR_TNVED_CONTENT_RULE)
_COMPILED_RULES = tuple(
    (rule, re.compile(rule["materialPattern"], re.IGNORECASE))
    for rule in CLOTHES_TNVED_CONTENT_RULES
)


def clothes_tnved_content_error(tnved_code, content) -> str | None:
    """Require leather for 4203 and artificial fur for 4304, by prefix."""
    code = str(tnved_code or "").strip()
    for rule, pattern in _COMPILED_RULES:
        if code.startswith(rule["prefix"]) and not pattern.search(str(content or "")):
            return rule["message"]
    return None
