"""Seed catalog of Malaysian universities.

The database table is the source of truth at runtime. This catalog only seeds
it. Campus coordinates are filled where they are known; ``None`` means the
commute score stays neutral until a coordinate is stored.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

UniversityType = Literal["public", "private", "foreign_branch"]


@dataclass(frozen=True)
class UniversityRecord:
    """One university and the names it can be recognised by."""

    id: str
    name: str
    type: UniversityType
    short_name: str | None = None
    aliases: tuple[str, ...] = ()
    lat: float | None = None
    lng: float | None = None

    def names(self) -> tuple[str, ...]:
        """Return every name this record answers to."""
        known = [self.name, *self.aliases]
        if self.short_name:
            known.append(self.short_name)
        return tuple(known)


def _public(
    uid: str,
    name: str,
    short_name: str,
    aliases: tuple[str, ...] = (),
    coords: tuple[float, float] | None = None,
) -> UniversityRecord:
    """Build a public university record."""
    lat, lng = coords if coords else (None, None)
    return UniversityRecord(uid, name, "public", short_name, aliases, lat, lng)


def _private(
    uid: str,
    name: str,
    short_name: str | None = None,
    aliases: tuple[str, ...] = (),
    coords: tuple[float, float] | None = None,
) -> UniversityRecord:
    """Build a private university record."""
    lat, lng = coords if coords else (None, None)
    return UniversityRecord(uid, name, "private", short_name, aliases, lat, lng)


def _foreign(
    uid: str,
    name: str,
    short_name: str | None = None,
    aliases: tuple[str, ...] = (),
    coords: tuple[float, float] | None = None,
) -> UniversityRecord:
    """Build a foreign branch campus record."""
    lat, lng = coords if coords else (None, None)
    return UniversityRecord(uid, name, "foreign_branch", short_name, aliases, lat, lng)


UNIVERSITY_CATALOG: tuple[UniversityRecord, ...] = (
    _public("um", "Universiti Malaya", "UM", (), (3.1209, 101.6538)),
    _public("usm", "Universiti Sains Malaysia", "USM"),
    _public("ukm", "Universiti Kebangsaan Malaysia", "UKM"),
    _public("upm", "Universiti Putra Malaysia", "UPM"),
    _public("utm", "Universiti Teknologi Malaysia", "UTM"),
    _public(
        "utm-kl",
        "Universiti Teknologi Malaysia (Kuala Lumpur)",
        "UTM KL",
        ("utmkl",),
        (3.1720, 101.7200),
    ),
    _public("uitm", "Universiti Teknologi MARA", "UiTM"),
    _public(
        "iium",
        "International Islamic University Malaysia",
        "IIUM",
        ("universiti islam antarabangsa malaysia", "uiam"),
    ),
    _public("unimas", "Universiti Malaysia Sarawak", "UNIMAS"),
    _public("ums", "Universiti Malaysia Sabah", "UMS"),
    _public("uum", "Universiti Utara Malaysia", "UUM"),
    _public("upsi", "Universiti Pendidikan Sultan Idris", "UPSI"),
    _public("umt", "Universiti Malaysia Terengganu", "UMT"),
    _public("umk", "Universiti Malaysia Kelantan", "UMK"),
    _public("upnm", "Universiti Pertahanan Nasional Malaysia", "UPNM"),
    _public("usim", "Universiti Sains Islam Malaysia", "USIM"),
    _public("unisza", "Universiti Sultan Zainal Abidin", "UniSZA"),
    _public("uthm", "Universiti Tun Hussein Onn Malaysia", "UTHM"),
    _public("utem", "Universiti Teknikal Malaysia Melaka", "UTeM"),
    _public("unimap", "Universiti Malaysia Perlis", "UniMAP"),
    _public("umpsa", "Universiti Malaysia Pahang Al-Sultan Abdullah", "UMPSA"),
    _private("sunway", "Sunway University", None, ("sunway",), (3.0665, 101.6036)),
    _private("taylors", "Taylor's University", None, ("taylor's", "taylors"), (3.0620, 101.6160)),
    _private(
        "apu",
        "Asia Pacific University of Technology & Innovation",
        "APU",
        ("asia pacific university",),
        (3.0550, 101.6980),
    ),
    _private("ucsi", "UCSI University", "UCSI"),
    _private("utar", "Universiti Tunku Abdul Rahman", "UTAR"),
    _private("mmu", "Multimedia University", "MMU"),
    _private("uniten", "Universiti Tenaga Nasional", "UNITEN"),
    _private("utp", "Universiti Teknologi PETRONAS", "UTP"),
    _private("msu", "Management and Science University", "MSU"),
    _private("inti", "INTI International University", "INTI"),
    _private("unikl", "Universiti Kuala Lumpur", "UniKL"),
    _private("oum", "Open University Malaysia", "OUM"),
    _private("help", "HELP University", "HELP"),
    _private("luct", "Limkokwing University of Creative Technology", "LUCT", ("limkokwing",)),
    _private("segi", "SEGi University", "SEGi"),
    _private("kdu", "KDU University College", "KDU"),
    _private("imu", "International Medical University", "IMU"),
    _private("mahsa", "MAHSA University", "MAHSA"),
    _private("aimst", "AIMST University", "AIMST"),
    _private("unisel", "Universiti Selangor", "UNISEL"),
    _private("unirazak", "Universiti Tun Abdul Razak", "UNIRAZAK"),
    _private("unitar", "UNITAR International University", "UNITAR"),
    _private("city-uni", "City University Malaysia"),
    _private("uoc", "University of Cyberjaya", "UoC"),
    _private("lincoln", "Lincoln University College"),
    _private("quest", "Quest International University", "QIU"),
    _private("aiu", "Albukhary International University", "AIU"),
    _private("nilai", "Nilai University"),
    _private("miu", "Manipal International University", "MIU"),
    _private("perdana", "Perdana University"),
    _private("wou", "Wawasan Open University", "WOU"),
    _private("aeu", "Asia e University", "AeU"),
    _private("unimy", "Universiti Malaysia of Computer Science & Engineering", "UniMY"),
    _private("uptm", "Universiti Poly-Tech Malaysia", "UPTM"),
    _private("iukl", "Infrastructure University Kuala Lumpur", "IUKL"),
    _private("uis", "Universiti Islam Selangor", "UIS"),
    _private("mediu", "Al-Madinah International University", "MEDIU"),
    _foreign(
        "monash",
        "Monash University Malaysia",
        None,
        ("monash", "monash university"),
        (3.0640, 101.6010),
    ),
    _foreign("nottingham", "University of Nottingham Malaysia", "UNM"),
    _foreign("curtin", "Curtin University Malaysia"),
    _foreign("swinburne", "Swinburne University of Technology Sarawak Campus", "Swinburne Sarawak"),
    _foreign("heriot-watt", "Heriot-Watt University Malaysia", "HWUM"),
    _foreign("southampton", "University of Southampton Malaysia", "UoSM"),
    _foreign("numed", "Newcastle University Medicine Malaysia", "NUMed"),
    _foreign("reading", "University of Reading Malaysia", "UoRM"),
    _foreign("xiamen", "Xiamen University Malaysia", "XMUM"),
)


def catalog_rows() -> list[dict[str, Any]]:
    """Return the catalog as insertable ``universities`` rows."""
    return [
        {
            "id": record.id,
            "name": record.name,
            "short_name": record.short_name,
            "aliases": list(record.aliases),
            "type": record.type,
            "lat": record.lat,
            "lng": record.lng,
        }
        for record in UNIVERSITY_CATALOG
    ]


__all__ = ["UNIVERSITY_CATALOG", "UniversityRecord", "UniversityType", "catalog_rows"]
