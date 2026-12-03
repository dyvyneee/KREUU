import asyncio

from sqlalchemy import text

from app.db.database import engine


async def main():
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text("SELECT version()"))
            print("Database connected successfully!")
            print(result.scalar())
    except Exception as error:
        print("Database connection failed!")
        print(error)
    finally:
        await engine.dispose()


asyncio.run(main())