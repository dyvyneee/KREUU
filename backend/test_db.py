import asyncio

from sqlalchemy import text

from app.db.database import engine


async def main():
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text("SELECT version()"))

            print("DATABASE CONNECTION SUCCESSFUL!")
            print("POSTGRESQL VERSION:")
            print(result.scalar())

    except Exception as error:
        print("DATABASE CONNECTION FAILED!")
        print(f"Error: {error}")

    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())