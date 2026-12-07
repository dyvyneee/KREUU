import asyncio

from sqlalchemy import text

from app.db.database import engine


async def main() -> None:
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text("SELECT version()"))
            version = result.scalar_one()

        print("DATABASE CONNECTION SUCCESSFUL!")
        print(f"PostgreSQL version: {version}")

    except Exception as error:
        print("DATABASE CONNECTION FAILED!")
        print(f"Error: {error}")

    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())