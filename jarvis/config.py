import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
ENV_FILE = BASE_DIR / ".env"


def _load_env_file(path: Path) -> None:
    """Load key=value pairs from .env without requiring python-dotenv."""
    try:
        from dotenv import load_dotenv
        load_dotenv(dotenv_path=path)
        return
    except ImportError:
        pass

    if not path.exists():
        return

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_env_file(ENV_FILE)


class Settings:
    """Central configuration loaded from environment variables / .env."""

    def __init__(self) -> None:
        self.reload()

    def reload(self) -> None:
        _load_env_file(ENV_FILE)
        self.ai_provider: str = os.getenv("AI_PROVIDER", "openai").strip().lower()

        # OpenAI (ChatGPT)
        self.openai_api_key: str = os.getenv("OPENAI_API_KEY", "").strip()
        self.openai_model: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip()

        # Anthropic (Claude)
        self.anthropic_api_key: str = os.getenv("ANTHROPIC_API_KEY", "").strip()
        self.anthropic_model: str = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-20250514").strip()

        # Optional Lead Search APIs
        self.serpapi_key: str = os.getenv("SERPAPI_KEY", "").strip()
        self.google_places_api_key: str = os.getenv("GOOGLE_PLACES_API_KEY", "").strip()

        # Cloud Sync (Webhook / Supabase)
        self.cloud_webhook_url: str = os.getenv("CLOUD_WEBHOOK_URL", "").strip()
        self.supabase_url: str = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
        self.supabase_key: str = os.getenv("SUPABASE_KEY", "").strip()
        self.supabase_table: str = os.getenv("SUPABASE_TABLE", "leads").strip()

        # Optional SMTP Email Outreach
        self.smtp_host: str = os.getenv("SMTP_HOST", "").strip()
        self.smtp_port: int = int(os.getenv("SMTP_PORT", "587"))
        self.smtp_user: str = os.getenv("SMTP_USER", "").strip()
        self.smtp_password: str = os.getenv("SMTP_PASSWORD", "").strip()

        # Storage paths
        self.db_path: Path = DATA_DIR / "leads.db"
        self.export_dir: Path = DATA_DIR / "exports"
        self.export_dir.mkdir(parents=True, exist_ok=True)


settings = Settings()
