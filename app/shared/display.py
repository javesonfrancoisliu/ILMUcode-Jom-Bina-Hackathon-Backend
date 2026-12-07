def format_user_display_name(
    full_name: str | None,
    email: str | None,
    fallback: str = "RentAja Student",
) -> str:
    if isinstance(full_name, str) and full_name.strip():
        return full_name.strip()[:120]
    if isinstance(email, str):
        cleaned = email.strip()
        if cleaned and "@" in cleaned and not cleaned.endswith("@users.clerk.local"):
            local = cleaned.split("@", 1)[0].strip()
            if local:
                return local[:120]
    return fallback
