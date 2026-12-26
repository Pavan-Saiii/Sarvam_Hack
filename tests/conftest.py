from collections.abc import Generator

import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.db.models import Expense
from app.db.session import engine


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    """Provide a PostgreSQL session wrapped in an outer transaction that always rolls back.

    Uses SQLAlchemy 2.0 SAVEPOINT nesting so even explicit session.commit() calls
    inside tested code never persist or mutate development data. Clears active
    expenses inside the rolled-back transaction so existing dev rows never pollute
    test assertions.
    """
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(
        bind=connection,
        join_transaction_mode="create_savepoint",
        autoflush=False,
        expire_on_commit=False,
    )
    try:
        session.execute(delete(Expense))
        session.flush()
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()
