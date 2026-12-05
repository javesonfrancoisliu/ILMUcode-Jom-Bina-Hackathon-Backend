from app.shared.db import format_alembic_database_url, normalize_database_url


def test_normalize_database_url_converts_postgres_schemes() -> None:
    assert (
        normalize_database_url("postgres://user:pass@host:5432/rentaja")
        == "postgresql+psycopg://user:pass@host:5432/rentaja"
    )
    assert (
        normalize_database_url("postgresql://user:pass@host:5432/rentaja")
        == "postgresql+psycopg://user:pass@host:5432/rentaja"
    )
    assert (
        normalize_database_url("postgresql+psycopg://user:pass@host:5432/rentaja")
        == "postgresql+psycopg://user:pass@host:5432/rentaja"
    )


def test_format_alembic_database_url_escapes_percent_signs() -> None:
    assert (
        format_alembic_database_url("postgres://user:p%40ss%251@host:5432/rentaja")
        == "postgresql+psycopg://user:p%%40ss%%251@host:5432/rentaja"
    )
