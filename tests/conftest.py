import os

# Ensure tests use an isolated database so they never touch app.db
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///test_app.db"
