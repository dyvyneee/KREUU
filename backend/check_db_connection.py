import asyncio

from sqlalchemy import text

from app.db.database import engine


async def main() -> None:
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text("SELECT version()"))
            version = result.scalar_one()
    finally:
        await engine.dispose()

    print(f"Database connected successfully: {version}")


if __name__ == "__main__":
    asyncio.run(main())