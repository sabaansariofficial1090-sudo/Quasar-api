"""
Quasar AI — Phase 1 Migration
Idempotent. Purana data delete NAHI hota.
Run: python migrate_phase1.py
"""

import os
import re

from sqlalchemy import text

from database import engine, SessionLocal
from models import Base, Business, User


def slugify(value: str) -> str:
    value = (value or "").lower().strip()
    value = re.sub(r"[^a-z0-9]+", "-", value)
    value = value.strip("-")[:60]
    return value or "business"


def unique_slug(db, base: str) -> str:
    slug, n = base, 2
    while db.query(Business).filter(Business.slug == slug).first():
        slug = f"{base}-{n}"
        n += 1
    return slug


def run():
    if engine is None:
        print("DATABASE_URL missing — Render env var check karo")
        return

    print("=" * 55)
    print("Quasar AI — Phase 1 Migration")
    print("=" * 55)

    # STEP 1: users.ui_language
    with engine.begin() as conn:
        conn.execute(text(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS "
            "ui_language VARCHAR(20) NOT NULL DEFAULT 'hinglish'"
        ))
    print("STEP 1 done: users.ui_language")

    # STEP 2: saari tables
    Base.metadata.create_all(bind=engine)
    print("STEP 2 done: 7 tables ready")

    db = SessionLocal()
    try:
        # STEP 3: har user ko business row
        created = 0
        for user in db.query(User).all():
            if db.query(Business).filter(Business.owner_id == user.id).first():
                continue
            base = slugify(user.business_name or user.name or f"biz-{user.id}")
            db.add(Business(
                owner_id=user.id,
                name=user.business_name or user.name or "My Business",
                slug=unique_slug(db, base),
            ))
            created += 1
        db.commit()
        print(f"STEP 3 done: {created} business row(s) banaye")

        # STEP 4: business_info.txt import
        imported = 0
        if os.path.exists("business_info.txt"):
            with open("business_info.txt", "r", encoding="utf-8") as f:
                raw = f.read().strip()
            if raw:
                for biz in db.query(Business).all():
                    if not biz.extra_info:
                        biz.extra_info = raw
                        imported += 1
                db.commit()
        print(f"STEP 4 done: business_info.txt -> {imported} business(s)")

        print("-" * 55)
        for biz in db.query(Business).all():
            print(f"  #{biz.id}  {biz.name}  |  slug: {biz.slug}")
        print("-" * 55)

    except Exception as e:
        db.rollback()
        print(f"ERROR: {e}")
        raise
    finally:
        db.close()

    print("\nPhase 1 complete.")


if __name__ == "__main__":
    run()
