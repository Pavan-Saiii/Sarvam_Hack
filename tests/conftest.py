from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.db.models import BudgetSettings, Expense
from app.db.session import Base, engine, get_db
from app.main import app


@pytest.fixture(scope="session")
def create_test_tables() -> None:
    Base.metadata.create_all(engine)


@pytest.fixture
def db_session(create_test_tables: None) -> Generator[Session, None, None]:
    """Provide a PostgreSQL session wrapped in an outer transaction that always rolls back."""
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
        session.execute(delete(BudgetSettings))
        session.flush()
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def client(db_session: Session) -> Generator[TestClient, None, None]:
    """FastAPI TestClient bound to the rolled-back PostgreSQL session."""

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()