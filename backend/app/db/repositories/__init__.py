"""Picks the storage implementation. This is the ONE place to change when switching storage.

`Storage` holds every repository. They all share ONE engine (one connection pool), so
adding a repository doesn't open a second pool against the same database.
"""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.repositories.base import ConversationRepository
from app.db.repositories.blog_base import BlogRepository
from app.db.repositories.blog_sql import SqlBlogRepository
from app.db.repositories.sql import SqlConversationRepository
from app.db.session import create_engine


@dataclass(frozen=True, slots=True)
class Storage:
    conversations: ConversationRepository
    blogs: BlogRepository
    engine: AsyncEngine

    async def close(self) -> None:
        """Close the shared connection pool (called once, on app shutdown)."""
        await self.engine.dispose()


def create_storage(database_url: str) -> Storage:
    # Any SQL database: only DATABASE_URL changes.
    # A non-SQL store: return e.g. MongoConversationRepository(...) / MongoBlogRepository(...)
    # here instead.
    engine = create_engine(database_url)
    return Storage(
        conversations=SqlConversationRepository(engine),
        blogs=SqlBlogRepository(engine),
        engine=engine,
    )
