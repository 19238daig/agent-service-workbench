"""Disable and revoke long-lived demo experience accounts created by one-click login."""
import argparse
import asyncio
from datetime import timedelta

from dotenv import load_dotenv
from sqlalchemy import select, update

from smart_cs.db.database import configured_database
from smart_cs.db.models import AuthCredential, AuthSession, User, utcnow
from smart_cs.settings import ENV_PATH


async def main(max_age_hours: int):
    load_dotenv(ENV_PATH)
    database = configured_database()
    if database is None:
        raise ValueError('Database is not configured')
    cutoff = utcnow() - timedelta(hours=max_age_hours)
    try:
        async with database.sessions.begin() as session:
            users = (await session.scalars(select(User).where(
                User.role == 'customer', User.source == 'demo_experience', User.created_at < cutoff))).all()
            ids = [user.id for user in users]
            if ids:
                await session.execute(update(AuthSession).where(AuthSession.user_id.in_(ids)).values(revoked_at=utcnow()))
                await session.execute(update(AuthCredential).where(AuthCredential.user_id.in_(ids)).values(enabled=False))
        print(f'Disabled {len(ids)} demo account(s) older than {max_age_hours} hour(s).')
        return 0
    finally:
        await database.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--max-age-hours', type=int, default=24)
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.max_age_hours)))
