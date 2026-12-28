import os
from pathlib import Path


class Settings:
    BASE_DIR = Path(__file__).resolve().parent.parent
    DATA_DIR = Path(os.getenv("ANALYTICS_DATA_DIR", str(BASE_DIR / "data")))

    DB_PATH = DATA_DIR / "runtime.db"


settings = Settings()
