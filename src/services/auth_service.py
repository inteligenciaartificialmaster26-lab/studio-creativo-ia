"""Servicio de autenticación, perfiles y control de permisos por rol."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, Optional, Set

from src.config.settings import DEFAULT_ROLE, VALID_ROLES
from src.services.supabase_client import AuthSession

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Matriz centralizada de permisos por acción en Studio Creativo IA
ROLE_PERMISSIONS: Dict[str, Set[str]] = {
    "generate_image": {"Diseñador"},
    "submit_image_review": {"Diseñador"},
    "edit_text": {"Redactor"},
    "submit_text_review": {"Redactor"},
    "verify_asset": {"Verificador"},
    "comment": {"Diseñador", "Redactor", "Verificador"},
    "view_assets": {"Diseñador", "Redactor", "Verificador"},
}


class AuthError(RuntimeError):
    """Error de autenticación o validación de credenciales."""


class PermissionDeniedError(PermissionError):
    """Error lanzado cuando un rol intenta ejecutar una acción no autorizada."""


@dataclass(frozen=True)
class RegisterResult:
    """Resultado de un intento de registro de usuario."""

    session: Optional[AuthSession]
    requires_email_confirmation: bool
    message: str


def _extract_attr(obj: Any, name: str, default: Any = None) -> Any:
    """Obtiene un atributo tanto de objetos SDK como de diccionarios."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _translate_auth_error(exc: Exception) -> str:
    """Convierte errores técnicos de Supabase Auth a mensajes claros en castellano."""
    raw = str(exc).lower()
    if "invalid login credentials" in raw or "invalid_credentials" in raw:
        return "Correo o contraseña incorrectos. Verifica tus datos e inténtalo de nuevo."
    if "email not confirmed" in raw:
        return "Debes confirmar tu correo electrónico antes de iniciar sesión."
    if "already registered" in raw or "user already exists" in raw:
        return "Ya existe una cuenta registrada con ese correo electrónico."
    if "password" in raw and ("short" in raw or "at least" in raw):
        return "La contraseña no cumple con la longitud mínima requerida."
    if "rate limit" in raw or "too many requests" in raw:
        return "Demasiados intentos seguidos. Espera unos instantes antes de volver a intentarlo."
    return f"No se pudo completar la operación de autenticación: {exc}"


def has_permission(role: str, action: str) -> bool:
    """Comprueba si un rol tiene permiso para realizar la acción indicada."""
    allowed_roles = ROLE_PERMISSIONS.get(action)
    if allowed_roles is None:
        return False
    return role in allowed_roles


def require_role(session: Optional[AuthSession], allowed_roles: Iterable[str]) -> None:
    """Exige que exista sesión activa y que el rol esté autorizado."""
    if session is None:
        raise PermissionDeniedError("Debes iniciar sesión para realizar esta acción.")
    allowed = tuple(allowed_roles)
    if session.role not in allowed:
        raise PermissionDeniedError(
            f"Tu rol actual ({session.role}) no tiene permisos para esta acción. "
            f"Roles permitidos: {', '.join(allowed)}."
        )


class AuthService:
    """Gestiona registro, inicio/cierre de sesión y consulta de perfiles en Supabase."""

    def __init__(self, supabase_client: Any) -> None:
        if supabase_client is None:
            raise ValueError("Se requiere un cliente de Supabase válido.")
        self._client = supabase_client

    @staticmethod
    def validate_registration(email: str, password: str, full_name: str, role: str) -> None:
        """Valida los campos del formulario de alta antes de llamar a Supabase."""
        clean_email = (email or "").strip()
        clean_name = (full_name or "").strip()

        if not clean_name:
            raise AuthError("El nombre completo es obligatorio.")
        if not clean_email or not _EMAIL_RE.match(clean_email):
            raise AuthError("Introduce un correo electrónico válido.")
        if not password or len(password) < 8:
            raise AuthError("La contraseña debe tener al menos 8 caracteres.")
        if role not in VALID_ROLES:
            raise AuthError(
                f"Rol inválido '{role}'. Los roles permitidos son: {', '.join(VALID_ROLES)}."
            )

    def register(self, email: str, password: str, full_name: str, role: str) -> RegisterResult:
        """Registra un usuario nuevo en Supabase Auth con su rol de agencia."""
        self.validate_registration(email, password, full_name, role)
        clean_email = email.strip().lower()
        clean_name = full_name.strip()

        try:
            response = self._client.auth.sign_up(
                {
                    "email": clean_email,
                    "password": password,
                    "options": {
                        "data": {
                            "full_name": clean_name,
                            "role": role,
                        }
                    },
                }
            )
        except Exception as exc:
            raise AuthError(_translate_auth_error(exc)) from exc

        user = _extract_attr(response, "user")
        session_obj = _extract_attr(response, "session")
        user_id = _extract_attr(user, "id", "")

        if not user_id:
            raise AuthError("Supabase no devolvió el identificador del usuario registrado.")

        # Si el proyecto tiene sesión inmediata (sin verificación por correo), aseguramos el perfil.
        if session_obj is not None:
            access_token = _extract_attr(session_obj, "access_token", "")
            refresh_token = _extract_attr(session_obj, "refresh_token", "")
            self._ensure_profile_row(user_id, clean_email, clean_name, role)
            auth_session = AuthSession(
                user_id=user_id,
                email=clean_email,
                full_name=clean_name,
                role=role,
                access_token=access_token,
                refresh_token=refresh_token,
            )
            return RegisterResult(
                session=auth_session,
                requires_email_confirmation=False,
                message="Cuenta creada correctamente. Bienvenido a Studio Creativo IA.",
            )

        return RegisterResult(
            session=None,
            requires_email_confirmation=True,
            message=(
                "Cuenta registrada. Revisa tu bandeja de entrada para confirmar tu correo "
                "y después inicia sesión."
            ),
        )

    def login(self, email: str, password: str) -> AuthSession:
        """Autentica al usuario con correo y contraseña y recupera su perfil/rol."""
        clean_email = (email or "").strip().lower()
        if not clean_email or not _EMAIL_RE.match(clean_email):
            raise AuthError("Introduce un correo electrónico válido.")
        if not password:
            raise AuthError("Introduce tu contraseña.")

        try:
            response = self._client.auth.sign_in_with_password(
                {"email": clean_email, "password": password}
            )
        except Exception as exc:
            raise AuthError(_translate_auth_error(exc)) from exc

        user = _extract_attr(response, "user")
        session_obj = _extract_attr(response, "session")
        user_id = _extract_attr(user, "id", "")
        if not user_id or session_obj is None:
            raise AuthError("No se pudo obtener una sesión válida desde Supabase.")

        access_token = _extract_attr(session_obj, "access_token", "")
        refresh_token = _extract_attr(session_obj, "refresh_token", "")

        postgrest = getattr(self._client, "postgrest", None)
        if postgrest is not None and hasattr(postgrest, "auth") and access_token:
            postgrest.auth(access_token)

        metadata = _extract_attr(user, "user_metadata", {}) or {}
        profile = self.get_profile(user_id)

        if profile is None:
            fallback_name = metadata.get("full_name", clean_email.split("@")[0])
            fallback_role = metadata.get("role", DEFAULT_ROLE)
            if fallback_role not in VALID_ROLES:
                fallback_role = DEFAULT_ROLE
            self._ensure_profile_row(user_id, clean_email, fallback_name, fallback_role)
            full_name = fallback_name
            role = fallback_role
        else:
            full_name = profile.get("full_name") or metadata.get("full_name", "")
            role = profile.get("role", DEFAULT_ROLE)
            if role not in VALID_ROLES:
                role = DEFAULT_ROLE

        return AuthSession(
            user_id=user_id,
            email=clean_email,
            full_name=full_name,
            role=role,
            access_token=access_token,
            refresh_token=refresh_token,
        )

    def logout(self) -> None:
        """Cierra la sesión activa en Supabase Auth."""
        try:
            self._client.auth.sign_out()
        except Exception as exc:
            raise AuthError(f"No se pudo cerrar la sesión correctamente: {exc}") from exc

    def get_profile(self, user_id: str) -> Optional[Dict[str, Any]]:
        """Consulta el perfil del usuario en la tabla `profiles`."""
        try:
            result = (
                self._client.table("profiles")
                .select("id, email, full_name, role")
                .eq("id", user_id)
                .limit(1)
                .execute()
            )
            rows = getattr(result, "data", None) or []
            return rows[0] if rows else None
        except Exception:
            return None

    def _ensure_profile_row(self, user_id: str, email: str, full_name: str, role: str) -> None:
        """Crea el perfil en `profiles` si el trigger aún no lo generó."""
        try:
            self._client.table("profiles").upsert(
                {
                    "id": user_id,
                    "email": email,
                    "full_name": full_name,
                    "role": role if role in VALID_ROLES else DEFAULT_ROLE,
                },
                on_conflict="id",
            ).execute()
        except Exception:
            # Si RLS o el trigger ya gestionaron la fila, no bloqueamos el login.
            pass
