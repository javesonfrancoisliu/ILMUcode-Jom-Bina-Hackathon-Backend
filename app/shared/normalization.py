import re

SAFE_TAG_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 &/'-]*$")
PREFER_NOT_TO_SAY = "prefer_not_to_say"


def _capitalize_word(word: str) -> str:
    if word == "&":
        return "&"
    parts: list[str] = []
    current = ""
    for ch in word:
        if ch in {"-", "/", "'"}:
            if current:
                parts.append(current[0].upper() + current[1:].lower())
                current = ""
            parts.append(ch)
        else:
            current += ch
    if current:
        parts.append(current[0].upper() + current[1:].lower())
    return "".join(parts)


def normalize_profile_tag(
    raw: str,
    *,
    max_length: int = 32,
    allow_prefer_not_to_say: bool = False,
) -> str:
    collapsed = " ".join(raw.split())
    if not collapsed:
        raise ValueError("Value cannot be empty.")
    if len(collapsed) > max_length:
        raise ValueError(f"Value must be {max_length} characters or fewer.")
    lowered = collapsed.lower()
    if allow_prefer_not_to_say and lowered in {PREFER_NOT_TO_SAY, "prefer not to say"}:
        return PREFER_NOT_TO_SAY
    if not SAFE_TAG_PATTERN.match(collapsed):
        raise ValueError(
            "Only letters, numbers, spaces, and basic punctuation (&, /, ', -) are allowed."
        )
    return " ".join(_capitalize_word(word) for word in collapsed.split(" "))


def normalize_profile_tags(
    values: list[str],
    *,
    max_items: int,
    max_length: int = 32,
    strict: bool = True,
) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for item in values:
        if not isinstance(item, str):
            continue
        cleaned = " ".join(item.split())
        if not cleaned:
            continue
        try:
            normalized = normalize_profile_tag(cleaned, max_length=max_length)
        except ValueError:
            if strict:
                raise
            continue
        key = normalized.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(normalized)
        if len(result) >= max_items:
            break
    return result
