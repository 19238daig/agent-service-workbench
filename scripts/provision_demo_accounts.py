"""Backfill synthetic demo orders and tickets for existing self-registered customers."""
import asyncio

from dotenv import load_dotenv
from sqlalchemy import select

from smart_cs.db.database import configured_database
from smart_cs.db.models import User
from smart_cs.services.demo_accounts import demo_data_enabled, provision_registration_demo
from smart_cs.settings import ENV_PATH


async def main():
    load_dotenv(ENV_PATH)
    if not demo_data_enabled():
        print('Demo provisioning is disabled for this mode.')
        return 0
    database = configured_database()
    if database is None:
        raise ValueError('Database is not configured')
    created = skipped = 0
    try:
        async with database.sessions.begin() as session:
            users = (await session.scalars(
                select(User).where(User.role == 'customer', User.source == 'self_registered').order_by(User.id)
            )).all()
            for user in users:
                result = await provision_registration_demo(session, user.id)
                if result['skipped']:
                    skipped += 1
                else:
                    created += 1
        print(f'Provisioned demo data for {created} account(s); {skipped} already had demo data.')
        return 0
    finally:
        await database.close()


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main()))
