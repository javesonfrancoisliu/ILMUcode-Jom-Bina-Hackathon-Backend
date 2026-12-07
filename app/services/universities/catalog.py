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
    _public("usm", "Universiti Sains Malaysia", "USM", (), (5.3553, 100.2947)),
    _public("ukm", "Universiti Kebangsaan Malaysia", "UKM", (), (2.9290, 101.7859)),
    _public("upm", "Universiti Putra Malaysia", "UPM", (), (2.9897, 101.7258)),
    _public("utm", "Universiti Teknologi Malaysia", "UTM", (), (1.5585, 103.6380)),
    _public(
        "utm-kl",
        "Universiti Teknologi Malaysia (Kuala Lumpur)",
        "UTM KL",
        ("utmkl",),
        (3.1720, 101.7200),
    ),
    _public("uitm", "Universiti Teknologi MARA", "UiTM", (), (3.0697, 101.5037)),
    _public(
        "iium",
        "International Islamic University Malaysia",
        "IIUM",
        ("universiti islam antarabangsa malaysia", "uiam"),
        (3.2517, 101.7358),
    ),
    _public("unimas", "Universiti Malaysia Sarawak", "UNIMAS", (), (1.4597, 110.4300)),
    _public("ums", "Universiti Malaysia Sabah", "UMS", (), (6.0353, 116.1167)),
    _public("uum", "Universiti Utara Malaysia", "UUM", (), (6.4547, 100.5033)),
    _public("upsi", "Universiti Pendidikan Sultan Idris", "UPSI", (), (3.6843, 101.5254)),
    _public("umt", "Universiti Malaysia Terengganu", "UMT", (), (5.4032, 103.0890)),
    _public("umk", "Universiti Malaysia Kelantan", "UMK", (), (5.9969, 102.4033)),
    _public("upnm", "Universiti Pertahanan Nasional Malaysia", "UPNM", (), (3.0333, 101.7167)),
    _public("usim", "Universiti Sains Islam Malaysia", "USIM", (), (2.8447, 101.7850)),
    _public("unisza", "Universiti Sultan Zainal Abidin", "UniSZA", (), (5.3907, 103.0830)),
    _public("uthm", "Universiti Tun Hussein Onn Malaysia", "UTHM", (), (1.8592, 103.0858)),
    _public("utem", "Universiti Teknikal Malaysia Melaka", "UTeM", (), (2.3083, 102.3177)),
    _public("unimap", "Universiti Malaysia Perlis", "UniMAP", (), (6.4641, 100.3537)),
    _public(
        "umpsa",
        "Universiti Malaysia Pahang Al-Sultan Abdullah",
        "UMPSA",
        (),
        (3.7223, 103.1229),
    ),
    _private("sunway", "Sunway University", None, ("sunway",), (3.0665, 101.6036)),
    _private("taylors", "Taylor's University", None, ("taylor's", "taylors"), (3.0620, 101.6160)),
    _private(
        "apu",
        "Asia Pacific University of Technology & Innovation",
        "APU",
        ("asia pacific university",),
        (3.0550, 101.6980),
    ),
    _private("ucsi", "UCSI University", "UCSI", (), (3.0795, 101.7332)),
    _private("utar", "Universiti Tunku Abdul Rahman", "UTAR", (), (4.3385, 101.1387)),
    _private("mmu", "Multimedia University", "MMU", (), (2.9276, 101.6429)),
    _private("uniten", "Universiti Tenaga Nasional", "UNITEN", (), (2.9687, 101.7315)),
    _private("utp", "Universiti Teknologi PETRONAS", "UTP", (), (4.3852, 100.9790)),
    _private("msu", "Management and Science University", "MSU", (), (3.0851, 101.5328)),
    _private("inti", "INTI International University", "INTI", (), (2.8135, 101.7572)),
    _private("unikl", "Universiti Kuala Lumpur", "UniKL", (), (3.1585, 101.7011)),
    _private("oum", "Open University Malaysia", "OUM", (), (3.0993, 101.5916)),
    _private("help", "HELP University", "HELP", (), (3.1492, 101.5471)),
    _private(
        "luct",
        "Limkokwing University of Creative Technology",
        "LUCT",
        ("limkokwing",),
        (2.9231, 101.6575),
    ),
    _private("segi", "SEGi University", "SEGi", (), (3.1490, 101.5773)),
    _private("kdu", "KDU University College", "KDU", (), (3.0805, 101.5702)),
    _private("imu", "International Medical University", "IMU", (), (3.0602, 101.6768)),
    _private("mahsa", "MAHSA University", "MAHSA", (), (2.9603, 101.5777)),
    _private("aimst", "AIMST University", "AIMST", (), (5.7216, 100.4818)),
    _private("unisel", "Universiti Selangor", "UNISEL", (), (3.4159, 101.4401)),
    _private("unirazak", "Universiti Tun Abdul Razak", "UNIRAZAK", (), (3.1601, 101.7178)),
    _private("unitar", "UNITAR International University", "UNITAR", (), (3.0999, 101.6001)),
    _private("city-uni", "City University Malaysia", None, (), (3.1026, 101.6111)),
    _private("uoc", "University of Cyberjaya", "UoC", (), (2.9308, 101.6373)),
    _private("lincoln", "Lincoln University College", None, (), (3.0950, 101.5931)),
    _private("quest", "Quest International University", "QIU", (), (4.5826, 101.0949)),
    _private("aiu", "Albukhary International University", "AIU", (), (6.1319, 100.3850)),
    _private("nilai", "Nilai University", None, (), (2.8152, 101.7697)),
    _private("miu", "Manipal International University", "MIU", (), (2.8130, 101.7660)),
    _private("perdana", "Perdana University", None, (), (3.1534, 101.6663)),
    _private("wou", "Wawasan Open University", "WOU", (), (5.4272, 100.3239)),
    _private("aeu", "Asia e University", "AeU", (), (3.0768, 101.5899)),
    _private(
        "unimy",
        "Universiti Malaysia of Computer Science & Engineering",
        "UniMY",
        (),
        (2.9118, 101.6531),
    ),
    _private("uptm", "Universiti Poly-Tech Malaysia", "UPTM", (), (3.1223, 101.7376)),
    _private("iukl", "Infrastructure University Kuala Lumpur", "IUKL", (), (2.9782, 101.7399)),
    _private("uis", "Universiti Islam Selangor", "UIS", (), (2.8908, 101.7866)),
    _private("mediu", "Al-Madinah International University", "MEDIU", (), (3.0836, 101.7004)),
    _foreign(
        "monash",
        "Monash University Malaysia",
        None,
        ("monash", "monash university"),
        (3.0640, 101.6010),
    ),
    _foreign("nottingham", "University of Nottingham Malaysia", "UNM", (), (2.9450, 101.8740)),
    _foreign("curtin", "Curtin University Malaysia", None, (), (4.5117, 114.0167)),
    _foreign(
        "swinburne",
        "Swinburne University of Technology Sarawak Campus",
        "Swinburne Sarawak",
        (),
        (1.5319, 110.3569),
    ),
    _foreign("heriot-watt", "Heriot-Watt University Malaysia", "HWUM", (), (2.8995, 101.6726)),
    _foreign(
        "southampton",
        "University of Southampton Malaysia",
        "UoSM",
        (),
        (1.4402, 103.6165),
    ),
    _foreign("numed", "Newcastle University Medicine Malaysia", "NUMed", (), (1.4328, 103.6175)),
    _foreign("reading", "University of Reading Malaysia", "UoRM", (), (1.4301, 103.6158)),
    _foreign("xiamen", "Xiamen University Malaysia", "XMUM", (), (2.8329, 101.7029)),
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
