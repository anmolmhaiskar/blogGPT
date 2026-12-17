"""Picks the storage implementation. This is the ONE place to change when switching storage."""

from app.db.repositories.base import ConversationRepository
from app.db.repositories.sql import SqlConversationRepository
from app.db.session import create_engine


def create_repository(database_url: str) -> ConversationRepository:
    # Any SQL database: only DATABASE_URL changes.
    # A non-SQL store: return e.g. MongoConversationRepository(...) here instead.
    return SqlConversationRepository(create_engine(database_url))
