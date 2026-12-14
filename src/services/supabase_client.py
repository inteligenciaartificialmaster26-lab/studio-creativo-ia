"""Gestión de cliente Supabase y sesión autenticada."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from src.config.settings import Settings

try:
    from supabase import create_client
except ImportError:  # pragma: no cover - manejado explícitamente en tiempo de ejecución
    create_client = None


class SupabaseConfigError(RuntimeError):
    """Error lanzado cuando falta configuración o dependencia de Supabase."""


@dataclass(frozen=True)
class AuthSession:
    """Representa la sesión activa del usuario autenticado en Studio Creativo IA."""

    user_id: str
    email: str
    full_name: str
    role: str
    access_token: str = ""
    refresh_token: str = ""


def create_supabase_client(settings: Settings, access_token: Optional[str] = None) -> Any:
    """Inicializa el cliente de Supabase validando la configuración requerida."""
    missing = settings.validate_base_auth()
    if missing:
        raise SupabaseConfigError(
            "Faltan variables de entorno de Supabase: " + ", ".join(missing)
        )

    if create_client is None:
        raise SupabaseConfigError(
            "La librería 'supabase' no está instalada. Ejecuta `pip install -r requirements.txt`."
        )

    client = create_client(settings.supabase_url, settings.supabase_key)
    if access_token:
        # Aplicamos el JWT del usuario para respetar las políticas RLS en PostgreSQL y Storage.
        postgrest = getattr(client, "postgrest", None)
        if postgrest is not None and hasattr(postgrest, "auth"):
            postgrest.auth(access_token)
    return client
