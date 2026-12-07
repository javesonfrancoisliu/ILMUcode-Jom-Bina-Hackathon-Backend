"""University directory: catalog, name resolution and seeding."""

from app.services.universities.catalog import (
    UNIVERSITY_CATALOG,
    UniversityRecord,
    UniversityType,
    catalog_rows,
)
from app.services.universities.directory import (
    UniversityDirectory,
    load_directory,
    normalize_name,
    seed_university_catalog,
)

__all__ = [
    "UNIVERSITY_CATALOG",
    "UniversityDirectory",
    "UniversityRecord",
    "UniversityType",
    "catalog_rows",
    "load_directory",
    "normalize_name",
    "seed_university_catalog",
]
