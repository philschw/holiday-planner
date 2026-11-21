import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# Importing app creates the module-level app; keep that one away from ./data.
os.environ.setdefault("DB_PATH", os.path.join(tempfile.mkdtemp(), "import.db"))

import app as planner  # noqa: E402


@pytest.fixture
def app(tmp_path):
    return planner.create_app({"DB_PATH": str(tmp_path / "planner.db"), "BACKUP_MINUTES": 0})


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def trip(app):
    def load(trip_id=1):
        with app.app_context():
            return planner.load_trip(trip_id)
    return load
