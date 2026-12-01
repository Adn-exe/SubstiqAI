import os
from pathlib import Path

# Ensure tests use an isolated database so they never touch app.db
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///test_app.db"

for suffix in ("", "-wal", "-shm"):
    p = Path(f"test_app.db{suffix}")
    if p.exists():
        p.unlink()
