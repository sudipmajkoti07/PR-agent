"""Shared pytest configuration ensuring tests never connect to a real database or spawn workers."""
import os

# Must run before any `app.*` module imports `dotenv.load_dotenv()`
os.environ["DATABASE_URL"] = ""
os.environ["INLINE_WORKER"] = "false"
os.environ.setdefault("GITHUB_WEBHOOK_SECRET", "test-secret-123")
