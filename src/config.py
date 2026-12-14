"""Configurações centrais carregadas a partir de variáveis de ambiente (.env)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = BASE_DIR / ".env"

# Carrega variáveis do arquivo .env local, se existir (sem sobrescrever variáveis já definidas no sistema)
load_dotenv(dotenv_path=ENV_FILE, override=False)

DEFAULT_GEMINI_MODEL = "gemini-4-hydrogen"
DEFAULT_DATABASE_RELATIVE_PATH = "data/gastos_nfce.db"

# Estimativa conservadora de tokens economizados por item resolvido via cache local
ESTIMATED_TOKENS_PER_CACHED_ITEM = 95


@dataclass(frozen=True)
class Settings:
    """Configurações imutáveis da aplicação."""

    gemini_api_key: str
    gemini_model: str
    database_path: Path

    @property
    def has_gemini_key(self) -> bool:
        """Indica se há uma chave de API Gemini válida configurada."""
        return bool(self.gemini_api_key and self.gemini_api_key.strip())


def load_settings() -> Settings:
    """Carrega e resolve as configurações atuais da aplicação."""
    load_dotenv(dotenv_path=ENV_FILE, override=False)

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    model = os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
    raw_db_path = os.getenv("DATABASE_PATH", DEFAULT_DATABASE_RELATIVE_PATH).strip() or DEFAULT_DATABASE_RELATIVE_PATH

    db_path = Path(raw_db_path)
    if not db_path.is_absolute():
        db_path = BASE_DIR / db_path

    return Settings(
        gemini_api_key=api_key,
        gemini_model=model,
        database_path=db_path,
    )
