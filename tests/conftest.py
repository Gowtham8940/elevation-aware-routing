import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(scope="session")
def engine():
    from app.api import engine
    return engine


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient
    from app.api import app
    return TestClient(app)
