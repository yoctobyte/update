import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# Project root = directory containing this file's parent (app/../)
PROJECT_ROOT = Path(__file__).parent.parent.resolve()


class Config:
    TOWN: str = os.environ.get("TOWN", "")
    DATA_ROOT: Path = PROJECT_ROOT / os.environ.get("DATA_ROOT", "data")

    # Derived database URI — requires TOWN to be set
    @classmethod
    def database_uri(cls) -> str:
        if not cls.TOWN:
            raise RuntimeError("TOWN environment variable is not set. Run: export TOWN=<town>")
        db_path = cls.DATA_ROOT / cls.TOWN / "database.db"
        return f"sqlite:///{db_path.resolve()}"

    @classmethod
    def town_config_path(cls) -> Path:
        return cls.DATA_ROOT / cls.TOWN / "config.json"

    @classmethod
    def town_cache_path(cls) -> Path:
        return cls.DATA_ROOT / cls.TOWN / "cache" / "html"

    @classmethod
    def uploads_path(cls) -> Path:
        return cls.DATA_ROOT / cls.TOWN / "uploads"

    @classmethod
    def geo_context(cls) -> dict:
        """Return geographic context for LLM classification."""
        import json
        try:
            cfg = json.loads(cls.town_config_path().read_text(encoding="utf-8"))
        except Exception:
            cfg = {}
        return {
            "town": cls.TOWN,
            "province": cfg.get("province", ""),
            "region_towns": [t.lower() for t in cfg.get("region_towns", []) if t],
            "province_towns": [t.lower() for t in cfg.get("province_towns", []) if t],
        }

    # Flask
    @classmethod
    def _require_env(cls, name: str, known_bad: tuple = ()) -> str:
        val = os.environ.get(name, "")
        if not val:
            raise RuntimeError(
                f"Required environment variable '{name}' is not set.\n"
                f"Run ./genenv.sh to create a .env file with a secure key."
            )
        if val in known_bad:
            raise RuntimeError(
                f"Environment variable '{name}' is set to an insecure default ('{val}').\n"
                f"Run ./genenv.sh to regenerate a secure .env file."
            )
        return val

    SECRET_KEY: str = ""   # set in create_app after validation
    ADMIN_PASSWORD: str = ""  # set in create_app after validation

    # AI models — read from env, else fall back to ~/.config/openai_api_key.txt
    @classmethod
    def _read_openai_key(cls) -> str:
        key = os.environ.get("OPENAI_API_KEY", "")
        if not key:
            try:
                key_file = Path.home() / ".config" / "openai_api_key.txt"
                key = key_file.read_text().strip()
            except (OSError, IOError):
                pass
        return key

    OPENAI_API_KEY: str = ""  # resolved at runtime via _read_openai_key()
    OPENAI_MODEL_DEFAULT: str = os.environ.get("OPENAI_MODEL_DEFAULT", "gpt-4o-mini")
    OPENAI_MODEL_STRONG: str = os.environ.get("OPENAI_MODEL_STRONG", "gpt-4o")

    # Local OpenAI-compatible LLM server (e.g. llama-server). Unset = use OpenAI.
    # When set, ALL text calls go here; vision calls are disabled (text-only model).
    LLM_BASE_URL: str = os.environ.get("LLM_BASE_URL", "")
    LLM_MODEL: str = os.environ.get("LLM_MODEL", "")  # optional; llama-server ignores it
    # Wageningen writing trial: nano tasks -> Jan; writing -> Jan while there is a
    # backlog or homeai is busy, Qwen only when caught up and homeai's queue is empty.
    LLM_AB_ENABLED: bool = os.environ.get("LLM_AB_ENABLED", "0") == "1"
    LLM_QWEN_MAX_BACKLOG: int = int(os.environ.get("LLM_QWEN_MAX_BACKLOG", "10"))
    LLM_LOAD_CHECK_SECONDS: float = float(os.environ.get("LLM_LOAD_CHECK_SECONDS", "30"))
    LLM_NANO_MODEL: str = os.environ.get("LLM_NANO_MODEL", "jan")
    LLM_TIMEOUT: float = float(os.environ.get("LLM_TIMEOUT", "600"))
    # Hosted model served by homeai (haiku | sonnet | opus | fable); empty = home models only.
    # All text tasks go there first. When homeai reports it unavailable (key expired or
    # revoked, rate limit, outage), the home models above take over for
    # LLM_CLOUD_RETRY_SECONDS. A summary always carries the marker of the model that
    # actually wrote it; nothing is relabelled.
    LLM_CLOUD_MODEL: str = os.environ.get("LLM_CLOUD_MODEL", "")
    # Hosted model that takes over the review of a crime or court story when there is doubt
    # (see llm.review_sensitive); empty = the writing model reviews everything itself.
    LLM_REVIEW_MODEL: str = os.environ.get("LLM_REVIEW_MODEL", "sonnet")
    LLM_CLOUD_BASE_URL: str = os.environ.get("LLM_CLOUD_BASE_URL", "http://127.0.0.1:8095/v1")
    LLM_CLOUD_TIMEOUT: float = float(os.environ.get("LLM_CLOUD_TIMEOUT", "180"))
    LLM_CLOUD_RETRY_SECONDS: float = float(os.environ.get("LLM_CLOUD_RETRY_SECONDS", "1800"))
    # Articles extracted in parallel per batch: one per LLM worker behind LLM_BASE_URL
    # (1 = one at a time, as before).
    EXTRACT_WORKERS: int = int(os.environ.get("EXTRACT_WORKERS", "1"))

    # Key for LLM_BASE_URL — from env, else ~/.config/lokaalnieuws/llm_api_key
    @classmethod
    def _read_llm_key(cls) -> str:
        key = os.environ.get("LLM_API_KEY", "")
        if not key:
            try:
                key_file = Path.home() / ".config" / "lokaalnieuws" / "llm_api_key"
                key = key_file.read_text().strip()
            except (OSError, IOError):
                pass
        return key

    # Embedding
    EMBEDDING_MODEL: str = os.environ.get(
        "EMBEDDING_MODEL", "paraphrase-multilingual-MiniLM-L12-v2"
    )
    EMBEDDING_DIM: int = 384
    # Remote embedding server (OpenAI-shaped /v1/embeddings, same model, raw
    # un-normalized vectors). When set, torch/sentence-transformers are never
    # imported. Key: same file as LLM_BASE_URL (Config._read_llm_key).
    EMBED_BASE_URL: str = os.environ.get("EMBED_BASE_URL", "")
    EMBED_REQUEST_TIMEOUT: float = float(os.environ.get("EMBED_REQUEST_TIMEOUT", "5"))
    EMBED_BATCH_TIMEOUT: float = float(os.environ.get("EMBED_BATCH_TIMEOUT", "120"))

    # Story clustering thresholds
    STORY_AUTOMERGE_THRESHOLD: float = float(
        os.environ.get("STORY_AUTOMERGE_THRESHOLD", "0.92")
    )
    STORY_SUGGEST_THRESHOLD: float = float(
        os.environ.get("STORY_SUGGEST_THRESHOLD", "0.85")
    )

    # Public base URL — used for sitemap / absolute links (no trailing slash)
    SITE_URL: str = os.environ.get("SITE_URL", "")

    # Outgoing mail (services/mailer.py). No user or password = no mail is sent.
    # Set them with ./setmail.sh; they live in .env only.
    SMTP_HOST: str = os.environ.get("SMTP_HOST", "mail.smtp2go.com")
    SMTP_PORT: int = int(os.environ.get("SMTP_PORT", "587"))
    SMTP_USER: str = os.environ.get("SMTP_USER", "")
    SMTP_PASSWORD: str = os.environ.get("SMTP_PASSWORD", "")
    # Sender, and the address that gets the notifications; empty = contact.email in config.json.
    MAIL_FROM: str = os.environ.get("MAIL_FROM", "")

    # Scheduling
    FETCH_INTERVAL_MINUTES: int = int(os.environ.get("FETCH_INTERVAL_MINUTES", "15"))
    EMBED_INTERVAL_MINUTES: int = 5
    CLUSTER_INTERVAL_MINUTES: int = 30

    # Clustering KNN lookback window (days)
    CLUSTER_LOOKBACK_DAYS: int = 30

    # APScheduler
    SCHEDULER_API_ENABLED: bool = False
