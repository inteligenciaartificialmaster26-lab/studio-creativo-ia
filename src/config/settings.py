"""Carga y validación de configuración desde variables de entorno (.env)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - respaldo cuando python-dotenv no está instalado
    load_dotenv = None


# Roles oficiales de la agencia definidos para Studio Creativo IA
VALID_ROLES: Tuple[str, ...] = ("Diseñador", "Redactor", "Verificador")
DEFAULT_ROLE: str = "Diseñador"

ROLE_DESCRIPTIONS: Dict[str, str] = {
    "Diseñador": "Genera, previsualiza y descarga imágenes; envía piezas visuales a revisión y comenta.",
    "Redactor": "Crea y edita textos con Claude, gestiona versiones/diff, envía textos a revisión y comenta.",
    "Verificador": "Revisa piezas en espera, aprueba o rechaza activos de campaña y deja observaciones.",
}

# Estados del flujo de trabajo colaborativo
ASSET_STATUSES: Tuple[str, ...] = ("borrador", "en_revision", "aprobado", "rechazado")

# Estilos predefinidos para añadir al prompt en generación de imágenes (Fase 2)
IMAGE_STYLES: Dict[str, str] = {
    "Realismo fotográfico": "photorealistic, ultra detailed, natural studio lighting, 8k photography",
    "Ilustración digital": "digital illustration, clean vector aesthetic, vibrant modern editorial art",
    "Pintura al óleo": "oil painting on canvas, visible rich brushstrokes, classic gallery lighting",
    "Anime": "anime style, crisp cel shading, expressive lighting, high quality Japanese animation",
    "Minimalista publicitario": "minimalist commercial advertising style, clean negative space, sharp focus",
    "Arte 3D / CGI": "3D octane render, soft studio shadows, sleek commercial product visualization",
}


def _load_env_fallback(env_path: Path) -> None:
    """Carga sencilla de archivos .env si python-dotenv no está disponible."""
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class Settings:
    """Contenedor inmutable de la configuración de la aplicación."""

    supabase_url: str
    supabase_key: str
    supabase_bucket: str
    anthropic_api_key: str
    anthropic_model: str
    stability_api_key: str
    stability_api_url: str
    app_encryption_key: str

    def validate_base_auth(self) -> List[str]:
        """Devuelve la lista de claves faltantes necesarias para la Fase 1 (Supabase Auth/DB)."""
        missing: List[str] = []
        if not self.supabase_url or "tu-proyecto" in self.supabase_url:
            missing.append("SUPABASE_URL")
        if not self.supabase_key or "tu_supabase" in self.supabase_key:
            missing.append("SUPABASE_KEY")
        return missing

    def validate_all(self) -> List[str]:
        """Devuelve todas las claves faltantes para operar el stack completo."""
        missing = self.validate_base_auth()
        if not self.anthropic_api_key or "tu-clave" in self.anthropic_api_key:
            missing.append("ANTHROPIC_API_KEY")
        if not self.stability_api_key or "tu-clave" in self.stability_api_key:
            missing.append("STABILITY_API_KEY")
        if not self.app_encryption_key or "genera_una_clave" in self.app_encryption_key:
            missing.append("APP_ENCRYPTION_KEY")
        return missing


def _get_config_value(key: str, default: str = "") -> str:
    """Lee una variable desde el entorno (`.env`) o desde `st.secrets` en Streamlit Cloud."""
    env_val = os.getenv(key)
    if env_val is not None and env_val.strip():
        return env_val.strip()
    try:
        import streamlit as st

        secret_val = st.secrets.get(key)
        if secret_val is not None:
            return str(secret_val).strip()
    except Exception:
        pass
    return default


def load_settings(env_file: Optional[Path] = None) -> Settings:
    """Carga variables desde `.env` (si existe) o `st.secrets` y construye `Settings`."""
    target_env = env_file or Path(".env")
    if load_dotenv is not None:
        load_dotenv(dotenv_path=target_env, override=False)
    else:
        _load_env_fallback(target_env)

    return Settings(
        supabase_url=_get_config_value("SUPABASE_URL"),
        supabase_key=_get_config_value("SUPABASE_KEY"),
        supabase_bucket=_get_config_value("SUPABASE_BUCKET", "studio-images") or "studio-images",
        anthropic_api_key=_get_config_value("ANTHROPIC_API_KEY"),
        anthropic_model=_get_config_value("ANTHROPIC_MODEL", "claude-sonnet-4-20250514")
        or "claude-sonnet-4-20250514",
        stability_api_key=_get_config_value("STABILITY_API_KEY"),
        stability_api_url=_get_config_value(
            "STABILITY_API_URL",
            "https://api.stability.ai/v2beta/stable-image/generate/core",
        )
        or "https://api.stability.ai/v2beta/stable-image/generate/core",
        app_encryption_key=_get_config_value("APP_ENCRYPTION_KEY"),
    )
