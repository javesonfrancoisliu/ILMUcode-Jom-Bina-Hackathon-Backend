"""Idempotent demo seed for local matching runs.

Run after Postgres is up:
    python -m scripts.seed_demo
"""

from __future__ import annotations

import argparse
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import SessionLocal, init_models
from app.models import (
    AgentProfile,
    Property,
    StudentProfile,
    Unit,
    UnitPhoto,
    User,
)
from app.models.base import new_id, utcnow
from app.runtime import run_async
from app.shared.config import get_settings

DEMO_PASSWORD = "Demo1234!"
SEED_PHOTO_COUNT = 6
LEGACY_DEMO_IMAGE_PREFIX = "https://images.rentaja.demo/"


def build_seed_photo_urls(
    *,
    unit_index: int,
    count: int = 3,
    base_url: str | None = None,
) -> list[str]:
    resolved_base = (base_url or get_settings().seed_image_base_url).strip().rstrip("/")
    return [
        f"{resolved_base}/room-{((unit_index + offset) % SEED_PHOTO_COUNT) + 1}.jpg"
        for offset in range(count)
    ]


async def _refresh_legacy_demo_photos(session: AsyncSession) -> int:
    legacy_rows = list(
        (
            await session.scalars(
                select(UnitPhoto)
                .where(UnitPhoto.url.like(f"{LEGACY_DEMO_IMAGE_PREFIX}%"))
                .order_by(UnitPhoto.unit_id, UnitPhoto.position)
            )
        ).all()
    )
    if not legacy_rows:
        return 0
    unit_positions: dict[str, int] = {}
    for row in legacy_rows:
        unit_idx = unit_positions.setdefault(row.unit_id, len(unit_positions))
        urls = build_seed_photo_urls(unit_index=unit_idx, count=max(row.position + 1, 3))
        row.url = urls[row.position]
    return len(legacy_rows)


async def _link_existing(
    session: AsyncSession,
    *,
    student_clerk_sub: str | None,
    agent_clerk_sub: str | None,
) -> None:
    """Bind existing demo accounts to real Clerk subjects."""
    for email, sub in (
        ("aina@student.demo", student_clerk_sub),
        ("faizal@agent.demo", agent_clerk_sub),
    ):
        if not sub:
            continue
        user = await session.scalar(select(User).where(User.email == email))
        if user is None:
            continue
        conflict = await session.scalar(
            select(User).where(User.clerk_user_id == sub, User.id != user.id)
        )
        if conflict is not None:
            await session.delete(conflict)
            await session.flush()
        user.clerk_user_id = sub


async def seed(
    *,
    student_clerk_sub: str | None = None,
    agent_clerk_sub: str | None = None,
) -> None:
    """Seed the demo dataset if it is not already present."""
    await init_models()
    async with SessionLocal() as session:
        existing = await session.scalar(select(User).where(User.email == "aina@student.demo"))
        if existing is not None:
            refreshed_photos = await _refresh_legacy_demo_photos(session)
            if student_clerk_sub or agent_clerk_sub:
                await _link_existing(
                    session,
                    student_clerk_sub=student_clerk_sub,
                    agent_clerk_sub=agent_clerk_sub,
                )
            if refreshed_photos or student_clerk_sub or agent_clerk_sub:
                await session.commit()
                print(
                    f"Seed already applied; updated {refreshed_photos} placeholder photo(s)."
                )
            else:
                print("Seed already applied (aina@student.demo exists). Nothing to do.")
            return

        # --- Agents ---------------------------------------------------------
        faizal = User(
            id=new_id("usr"),
            role="agent",
            email="faizal@agent.demo",
            full_name="Faizal Rahman",
            clerk_user_id=agent_clerk_sub,
            role_locked=True,
        )
        mei = User(
            id=new_id("usr"),
            role="agent",
            email="mei@agent.demo",
            full_name="Mei Lin",
            role_locked=True,
        )
        admin = User(
            id=new_id("usr"),
            role="admin",
            email="admin@rentaja.demo",
            full_name="RentAja Admin",
            role_locked=True,
        )
        students = [
            User(
                id=new_id("usr"),
                role="student",
                email="aina@student.demo",
                full_name="Aina Zulkifli",
                clerk_user_id=student_clerk_sub,
                role_locked=True,
            ),
            User(
                id=new_id("usr"),
                role="student",
                email="daniel@student.demo",
                full_name="Daniel Tan",
                role_locked=True,
            ),
            User(
                id=new_id("usr"),
                role="student",
                email="nurul@student.demo",
                full_name="Nurul Izzah",
                role_locked=True,
            ),
            User(
                id=new_id("usr"),
                role="student",
                email="weiming@student.demo",
                full_name="Wei Ming",
                role_locked=True,
            ),
            User(
                id=new_id("usr"),
                role="student",
                email="priya@student.demo",
                full_name="Priya Nair",
                role_locked=True,
            ),
            User(
                id=new_id("usr"),
                role="student",
                email="haziq@student.demo",
                full_name="Haziq Azman",
                role_locked=True,
            ),
        ]
        session.add_all([faizal, mei, admin, *students])
        await session.flush()

        session.add_all(
            [
                AgentProfile(
                    user_id=faizal.id,
                    display_name="Faizal Properties",
                    agency_name="Faizal Properties Sdn Bhd",
                    ren_number="REN 12345",
                    phone="+60123456789",
                    whatsapp="+60123456789",
                    office_hours="Mon-Fri, 9am-6pm",
                    phone_enabled=True,
                    whatsapp_enabled=True,
                    email_enabled=True,
                    contact_enabled=True,
                    verified_at=utcnow(),
                    response_time_minutes=120,
                ),
                AgentProfile(
                    user_id=mei.id,
                    display_name="Mei Lin",
                    agency_name="Urban Nest Realty",
                    ren_number="REN 54321",
                    phone="+60198887777",
                    whatsapp="+60198887777",
                    office_hours="Tue-Sat, 10am-7pm",
                    phone_enabled=False,
                    whatsapp_enabled=True,
                    email_enabled=False,
                    contact_enabled=True,
                    verified_at=None,
                    response_time_minutes=240,
                ),
            ]
        )
        await session.flush()

        # --- Students -------------------------------------------------------
        aina, daniel, nurul, weiming, priya, haziq = students
        session.add_all(
            [
                StudentProfile(
                    user_id=aina.id,
                    university="Sunway University",
                    budget_min=50000,
                    budget_max=90000,
                    move_in_date=date(2027, 1, 10),
                    lease_months=12,
                    matchable=True,
                    phone="+60111222333",
                    bio="Second-year CS student. Quiet, keeps the kitchen clean. Prefer a female roommate.",
                    prefs={
                        "amenities": ["wifi", "aircon", "parking", "washer"],
                        "sleep": "early",
                        "cleanliness": 4,
                        "smoking": False,
                        "guests": "rarely",
                        "gender": "female",
                        "roommate_gender": "female",
                        "room_type": "single",
                        "commute_max_minutes": 30,
                        "nationality": "Malaysian",
                        "race": "Malay",
                        "languages": ["English", "Bahasa Melayu"],
                        "hobbies": ["Reading", "Badminton", "Cooking"],
                    },
                ),
                StudentProfile(
                    user_id=daniel.id,
                    university="Sunway University",
                    budget_min=60000,
                    budget_max=100000,
                    move_in_date=date(2027, 1, 15),
                    lease_months=12,
                    matchable=True,
                    phone="+60122334455",
                    prefs={
                        "amenities": ["wifi", "aircon", "gym"],
                        "sleep": "late",
                        "cleanliness": 3,
                        "smoking": False,
                        "guests": "sometimes",
                        "gender": "male",
                        "roommate_gender": "any",
                        "room_type": "single",
                        "nationality": "Malaysian",
                        "race": "Chinese",
                        "languages": ["English", "Mandarin", "Bahasa Melayu"],
                        "hobbies": ["Gym & Fitness", "Gaming", "Music"],
                    },
                ),
                StudentProfile(
                    user_id=nurul.id,
                    university="Sunway University",
                    budget_min=55000,
                    budget_max=85000,
                    move_in_date=date(2027, 1, 12),
                    lease_months=12,
                    matchable=True,
                    phone="+60133445566",
                    prefs={
                        "amenities": ["wifi", "aircon", "washer"],
                        "sleep": "early",
                        "cleanliness": 4,
                        "smoking": False,
                        "guests": "rarely",
                        "gender": "female",
                        "roommate_gender": "female",
                        "room_type": "single",
                        "nationality": "Malaysian",
                        "race": "Malay",
                        "languages": ["English", "Bahasa Melayu"],
                        "hobbies": ["Badminton", "Cafe Hopping", "Reading"],
                    },
                ),
                StudentProfile(
                    user_id=weiming.id,
                    university="Sunway University",
                    budget_min=45000,
                    budget_max=75000,
                    move_in_date=date(2027, 1, 8),
                    lease_months=12,
                    matchable=True,
                    phone="+60144556677",
                    prefs={
                        "amenities": ["wifi", "parking"],
                        "sleep": "flexible",
                        "cleanliness": 3,
                        "smoking": False,
                        "guests": "sometimes",
                        "gender": "male",
                        "roommate_gender": "any",
                        "room_type": "single",
                        "nationality": "Malaysian",
                        "race": "Chinese",
                        "languages": ["English", "Mandarin", "Cantonese"],
                        "hobbies": ["Gaming", "Movies", "Study Groups"],
                    },
                ),
                StudentProfile(
                    user_id=priya.id,
                    university="Sunway University",
                    budget_min=60000,
                    budget_max=95000,
                    move_in_date=date(2027, 1, 20),
                    lease_months=12,
                    matchable=True,
                    phone="+60155667788",
                    prefs={
                        "amenities": ["wifi", "aircon", "parking"],
                        "sleep": "early",
                        "cleanliness": 5,
                        "smoking": False,
                        "guests": "rarely",
                        "gender": "female",
                        "roommate_gender": "female",
                        "room_type": "single",
                        "nationality": "Malaysian",
                        "race": "Indian",
                        "languages": ["English", "Tamil", "Bahasa Melayu"],
                        "hobbies": ["Cooking", "Photography", "Music"],
                    },
                ),
                StudentProfile(
                    user_id=haziq.id,
                    university="Sunway University",
                    budget_min=40000,
                    budget_max=70000,
                    move_in_date=date(2027, 1, 5),
                    lease_months=9,
                    matchable=True,
                    phone="+60166778899",
                    prefs={
                        "amenities": ["wifi", "aircon"],
                        "sleep": "late",
                        "cleanliness": 2,
                        "smoking": True,
                        "guests": "often",
                        "gender": "male",
                        "roommate_gender": "any",
                        "room_type": "sharing",
                        "nationality": "Malaysian",
                        "race": "Malay",
                        "languages": ["English", "Bahasa Melayu"],
                        "hobbies": ["Gym & Fitness", "Badminton", "Gaming"],
                    },
                ),
            ]
        )

        # --- Properties -----------------------------------------------------
        sunset = Property(
            id=new_id("prp"),
            agent_id=faizal.id,
            area="Bandar Sunway",
            address_private="12 Jalan PJS 11/9, Bandar Sunway",
            public_address="Bandar Sunway, near Sunway Pyramid",
            lat=Decimal("3.067200"),
            lng=Decimal("101.606000"),
            verified=True,
        )
        lakeview = Property(
            id=new_id("prp"),
            agent_id=faizal.id,
            area="Subang Jaya",
            address_private="8 Jalan SS15/4, Subang Jaya",
            public_address="SS15, Subang Jaya",
            lat=Decimal("3.056000"),
            lng=Decimal("101.585000"),
            verified=True,
        )
        urban = Property(
            id=new_id("prp"),
            agent_id=mei.id,
            area="Puchong",
            address_private="22 Jalan Puteri 1/2, Puchong",
            public_address="Puchong Jaya",
            lat=Decimal("3.030000"),
            lng=Decimal("101.620000"),
            verified=False,
        )
        campus = Property(
            id=new_id("prp"),
            agent_id=mei.id,
            area="Bandar Sunway",
            address_private="5 Jalan PJS 9/1, Bandar Sunway",
            public_address="Sunway South Quay",
            lat=Decimal("3.070000"),
            lng=Decimal("101.610000"),
            verified=True,
        )
        session.add_all([sunset, lakeview, urban, campus])
        await session.flush()

        # --- Units ----------------------------------------------------------
        unit_specs = [
            # prop, title, rent, deposit, available, lease, gender, room, status, amenities
            (sunset, "Sunset Villa · Room 3", 68000, 2, date(2027, 1, 5), 12, "female", "single", "published",
             ["wifi", "aircon", "parking", "washer", "security"]),
            (sunset, "Sunset Villa · Room 1", 72000, 2, date(2027, 1, 5), 12, "any", "single", "published",
             ["wifi", "aircon", "parking", "security"]),
            (sunset, "Sunset Villa · Master", 95000, 2, date(2027, 1, 15), 12, "any", "master", "published",
             ["wifi", "aircon", "parking", "washer", "gym", "security"]),
            (lakeview, "Lakeview · Room A", 55000, 2, date(2027, 1, 1), 12, "any", "single", "published",
             ["wifi", "aircon", "washer"]),
            (lakeview, "Lakeview · Room B", 62000, 2, date(2027, 2, 20), 12, "any", "single", "published",
             ["wifi", "aircon", "parking"]),
            (lakeview, "Lakeview · Room C", 48000, 2, date(2027, 1, 8), 12, "female", "sharing", "published",
             ["wifi", "aircon", "washer", "security"]),
            (urban, "Urban Nest · Room 2", 50000, 2, date(2027, 1, 10), 12, "any", "single", "published",
             ["wifi", "aircon"]),
            (campus, "Campus Court · Room 4", 78000, 2, date(2027, 3, 15), 12, "any", "single", "published",
             ["wifi", "aircon", "parking", "gym", "pool"]),
            (campus, "Campus Court · Room 5", 58000, 1, date(2027, 1, 3), 18, "any", "single", "published",
             ["wifi", "aircon", "security"]),
            (sunset, "Sunset Villa · Room 9", 88000, 2, date(2027, 1, 5), 12, "any", "single", "draft",
             ["wifi", "aircon", "parking"]),
            (sunset, "Sunset Villa · Room 12", 99000, 2, date(2027, 1, 5), 12, "any", "single", "published",
             ["wifi", "aircon", "parking"]),
        ]
        photos = []
        published_index = 0
        for prop, title, rent, deposit, available, lease, gender, room_type, status, amenities in unit_specs:
            unit = Unit(
                id=new_id("un"),
                property_id=prop.id,
                title=title,
                rent_sen=rent,
                deposit_months=deposit,
                available_from=available,
                min_lease_months=lease,
                gender_policy=gender,
                room_type=room_type,
                status=status,
                amenities=amenities,
            )
            session.add(unit)
            await session.flush()
            if status == "published":
                unit_urls = build_seed_photo_urls(
                    unit_index=published_index,
                    count=3,
                )
                for position, url in enumerate(unit_urls):
                    photos.append(
                        UnitPhoto(
                            id=new_id("pho"),
                            unit_id=unit.id,
                            url=url,
                            position=position,
                        )
                    )
                published_index += 1
        session.add_all(photos)
        await session.commit()

    print("Seed complete.")
    print("  Students: aina@student.demo, daniel@student.demo, nurul@student.demo,")
    print("            weiming@student.demo, priya@student.demo, haziq@student.demo")
    print("  Agents:   faizal@agent.demo, mei@agent.demo")
    if student_clerk_sub or agent_clerk_sub:
        print(
            "  Linked subs: "
            f"student={student_clerk_sub or '-'} agent={agent_clerk_sub or '-'}"
        )


def main() -> None:
    """Run the script entry point."""
    parser = argparse.ArgumentParser(description="Seed the RentAja demo dataset.")
    parser.add_argument(
        "--student-clerk-sub",
        default=None,
        help="bind aina@student.demo to a real Clerk subject",
    )
    parser.add_argument(
        "--agent-clerk-sub",
        default=None,
        help="bind faizal@agent.demo to a real Clerk subject",
    )
    args = parser.parse_args()
    run_async(
        seed(
            student_clerk_sub=args.student_clerk_sub,
            agent_clerk_sub=args.agent_clerk_sub,
        )
    )


if __name__ == "__main__":
    main()
