import os
from pathlib import Path
import sys

# Ensure `app/` modules can be imported cleanly without a live PostgreSQL instance
APP_DIR = str(Path(__file__).resolve().parent.parent / "app")
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/testdb")
