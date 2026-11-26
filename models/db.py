from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from typing import AsyncIterator
from sqlalchemy.orm import DeclarativeBase

class Base(DeclarativeBase):
    pass

engine = create_async_engine("sqlite+aiosqlite:///./test.db", echo=True)
SessionFactory = async_sessionmaker(engine, expire_on_commit=False)

# supplies and cleans up the async session for each request
async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionFactory() as session:
        yield session

