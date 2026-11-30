import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def conn(tmp_path):
    from qre.database import db
    c = db.connect(tmp_path / "test.db")
    db.init_db(c)
    yield c
    c.close()


@pytest.fixture(scope="session")
def demo_db(tmp_path_factory):
    """Base de démonstration partagée (lecture seule dans les tests)."""
    from qre.common.config import get_settings
    from qre.data_engine.demo import load_demo
    from qre.database import db
    p = tmp_path_factory.mktemp("demo") / "demo.db"
    root = tmp_path_factory.mktemp("root")
    (root / "data" / "samples").mkdir(parents=True)
    with db.open_db(p) as c:
        load_demo(c, root)
    return p
