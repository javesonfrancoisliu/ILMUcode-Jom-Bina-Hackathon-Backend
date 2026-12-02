import argparse
import asyncio
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import delete, func, select

from app.shared.config import get_settings
from app.shared.db import create_engine_and_sessionmaker
from app.shared.models import (
    AgentProfile,
    GenderPolicy,
    Property,
    StudentProfile,
    Unit,
    UnitPhoto,
    UnitStatus,
    User,
    uuid7,
)


@dataclass(frozen=True)
class AgentSeedSpec:
    email: str
    display_name: str
    agency_name: str
    ren_number: str
    area: str
    property_name: str
    lat: float
    lng: float


AGENT_SPECS = [
    AgentSeedSpec(
        "faizal@agent.demo",
        "Faizal Properties",
        "Faizal Properties Sdn Bhd",
        "REN 12345",
        "Sunway",
        "Sunset Villa",
        3.0673,
        101.6037,
    ),
    AgentSeedSpec(
        "aisyah@agent.demo",
        "Aisyah Realty",
        "Metro Student Living Sdn Bhd",
        "REN 20411",
        "Subang Jaya",
        "SS15 Courtyard",
        3.0764,
        101.5889,
    ),
    AgentSeedSpec(
        "kevin@agent.demo",
        "Kevin Tan",
        "Klang Valley Rooms",
        "REN 31902",
        "UM",
        "Pantai Hillpark",
        3.1128,
        101.6624,
    ),
    AgentSeedSpec(
        "nurul@agent.demo",
        "Nurul Huda",
        "Bangi Campus Stays",
        "REN 40219",
        "Bangi",
        "Ostia Bangi",
        2.9317,
        101.7634,
    ),
    AgentSeedSpec(
        "raj@agent.demo",
        "Raj Kumar",
        "Cyberjaya Homes",
        "REN 51883",
        "Cyberjaya",
        "Tamarind Suites",
        2.9225,
        101.6371,
    ),
    AgentSeedSpec(
        "mei@agent.demo",
        "Mei Lin",
        "PJ Student Hub",
        "REN 62110",
        "Petaling Jaya",
        "Section 17 Residences",
        3.1235,
        101.6347,
    ),
]

UNIVERSITIES = ["Sunway University", "Taylor's University", "Universiti Malaya", "UKM Bangi"]
GENDER_POLICIES: list[GenderPolicy] = ["mixed", "female", "male"]
PHOTO_BASE = "https://res.cloudinary.com/demo/image/upload"


async def seed_database(database_url: str, *, reset: bool = False) -> None:
    engine, session_maker = create_engine_and_sessionmaker(database_url)
    try:
        async with session_maker() as session, session.begin():
            if reset:
                await session.execute(delete(UnitPhoto))
                await session.execute(delete(Unit))
                await session.execute(delete(Property))
                await session.execute(delete(AgentProfile))
                await session.execute(delete(StudentProfile))
                await session.execute(delete(User))
            else:
                existing = await session.scalar(select(func.count()).select_from(User))
                if existing and existing > 0:
                    return

            admin_user = User(
                id=uuid7(),
                clerk_user_id="seed_admin_01",
                role="admin",
                email="admin@rentaja.demo",
                status="active",
            )
            session.add(admin_user)

            verified_ts = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
            for idx, spec in enumerate(AGENT_SPECS):
                agent_user = User(
                    id=uuid7(),
                    clerk_user_id=f"seed_agent_{idx + 1:02d}",
                    role="agent",
                    email=spec.email,
                    status="active",
                )
                session.add(agent_user)
                session.add(
                    AgentProfile(
                        user_id=agent_user.id,
                        display_name=spec.display_name,
                        agency_name=spec.agency_name,
                        ren_number=spec.ren_number,
                        phone=f"+601234567{idx:02d}",
                        whatsapp=f"+601234567{idx:02d}",
                        office_hours="Mon-Fri, 9am-6pm",
                        verified_at=verified_ts if idx < 4 else None,
                    )
                )
                property_record = Property(
                    id=uuid7(),
                    agent_id=agent_user.id,
                    name=spec.property_name,
                    area=spec.area,
                    address_private=f"Unit {idx + 1}-12, Jalan {spec.area}",
                    lat=spec.lat,
                    lng=spec.lng,
                    verified=idx < 4,
                )
                session.add(property_record)
                for room_idx in range(1, 6):
                    unit_status: UnitStatus = "published" if room_idx <= 3 else "draft"
                    unit = Unit(
                        id=uuid7(),
                        property_id=property_record.id,
                        title=f"{spec.property_name} - Room {room_idx}",
                        rent_sen=55000 + (idx * 5000) + (room_idx * 3000),
                        deposit_months=2,
                        available_from=date(2027, 1, 10),
                        min_lease_months=6,
                        gender_policy=GENDER_POLICIES[(idx + room_idx) % 3],
                        status=unit_status,
                        amenities={"wifi": True, "aircond": room_idx % 2 == 1},
                    )
                    session.add(unit)
                    for pos in range(1, 4):
                        photo_url = f"{PHOTO_BASE}/rentaja_{idx + 1}_{room_idx}_{pos}.jpg"
                        session.add(
                            UnitPhoto(
                                id=uuid7(),
                                unit_id=unit.id,
                                url=photo_url,
                                position=pos,
                            )
                        )

            student_emails = ["aina@student.demo", "daniel@student.demo"] + [
                f"student{n:02d}@student.demo" for n in range(3, 25)
            ]
            for idx, email in enumerate(student_emails):
                student_user = User(
                    id=uuid7(),
                    clerk_user_id=f"seed_student_{idx + 1:02d}",
                    role="student",
                    email=email,
                    status="active",
                )
                session.add(student_user)
                session.add(
                    StudentProfile(
                        user_id=student_user.id,
                        university=UNIVERSITIES[idx % len(UNIVERSITIES)],
                        budget_min_sen=50000 + (idx % 4) * 5000,
                        budget_max_sen=85000 + (idx % 4) * 5000,
                        move_in_date=date(2027, 1, 10),
                        lease_months=12,
                        matchable=True,
                        phone=f"+60111000{idx + 1:03d}",
                        prefs={"sleep": "early" if idx % 2 == 0 else "late", "cleanliness": 4},
                    )
                )
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.seed")
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    asyncio.run(seed_database(get_settings().database_url, reset=args.reset))


if __name__ == "__main__":
    main()
