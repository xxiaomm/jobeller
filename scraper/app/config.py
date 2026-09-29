import os

API_URL = os.environ.get(
    "JOBELLER_API_URL",
    os.environ.get("JOBELL_API_URL", "http://localhost:8001"),
)
API_KEY = os.environ.get("JOBELLER_API_KEY", "dev-scraper-key-change-me")
