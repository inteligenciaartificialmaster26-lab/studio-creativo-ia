"""Servicio de colaboración: comentarios, permisos por rol y flujo de verificación."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from src.services.auth_service import PermissionDeniedError, require_role
from src.services.supabase_client import AuthSession


VALID_TARGET_TYPES: Tuple[str, ...] = ("image", "text")
VALID_DECISIONS: Tuple[str, ...] = ("aprobado", "rechazado")

_TARGET_TABLES: Dict[str, str] = {
    "image": "images",
    "text": "texts",
}

_SUBMIT_ROLES: Dict[str, Tuple[str, ...]] = {
    "image": ("Diseñador",),
    "text": ("Redactor",),
}


class CollaborationError(RuntimeError):
    """Error controlado en comentarios o transiciones del flujo de aprobación."""


@dataclass(frozen=True)
class CommentRecord:
    """Representa una nota o comentario sobre una imagen o texto."""

    id: str
    target_type: str
    target_id: str
    author_id: str
    body: str
    created_at: str
    author_name: str = ""
    author_role: str = ""


@dataclass(frozen=True)
class ApprovalLogRecord:
    """Representa un evento de cambio de estado en el flujo de verificación."""

    id: str
    target_type: str
    target_id: str
    reviewer_id: str
    from_status: str
    to_status: str
    note: str
    created_at: str
    reviewer_name: str = ""
    reviewer_role: str = ""


class CollabService:
    """Gestiona comentarios compartidos y el flujo `borrador -> en_revision -> aprobado/rechazado`."""

    def __init__(
        self,
        supabase_client: Any,
        cipher: Optional[Any] = None,
        moderator: Optional[Any] = None,
    ) -> None:
        if supabase_client is None:
            raise ValueError("Se requiere un cliente de Supabase válido.")
        self._client = supabase_client
        self._cipher = cipher
        self._moderator = moderator

    def _encrypt(self, value: str) -> str:
        if self._cipher is not None and value:
            return self._cipher.encrypt(value)
        return value

    def _decrypt(self, value: str) -> str:
        if self._cipher is not None and value:
            return self._cipher.decrypt(value)
        return value

    @staticmethod
    def _validate_target(target_type: str, target_id: str) -> str:
        if target_type not in VALID_TARGET_TYPES:
            raise CollaborationError(
                f"Tipo de pieza inválido '{target_type}'. Usa 'image' o 'text'."
            )
        if not (target_id or "").strip():
            raise CollaborationError("Identificador de pieza vacío.")
        return _TARGET_TABLES[target_type]

    def add_comment(
        self,
        session: Optional[AuthSession],
        target_type: str,
        target_id: str,
        body: str,
    ) -> CommentRecord:
        """Añade un comentario sobre una imagen o texto (permitido para los 3 roles)."""
        require_role(session, ("Diseñador", "Redactor", "Verificador"))
        assert session is not None
        self._validate_target(target_type, target_id)

        clean_body = (body or "").strip()
        if not clean_body:
            raise CollaborationError("Escribe un comentario antes de enviarlo.")

        if self._moderator is not None:
            check = self._moderator.moderate_prompt(clean_body)
            if not check.allowed:
                raise CollaborationError(check.reason)

        comment_id = str(uuid.uuid4())
        payload = {
            "id": comment_id,
            "target_type": target_type,
            "target_id": target_id,
            "author_id": session.user_id,
            "body_enc": self._encrypt(clean_body),
        }

        try:
            res = self._client.table("comments").insert(payload).execute()
            row = (getattr(res, "data", None) or [payload])[0]
        except Exception as exc:
            raise CollaborationError(f"No se pudo guardar el comentario: {exc}") from exc

        return CommentRecord(
            id=str(row.get("id", comment_id)),
            target_type=target_type,
            target_id=target_id,
            author_id=session.user_id,
            body=clean_body,
            created_at=str(row.get("created_at", "")),
            author_name=session.full_name or session.email,
            author_role=session.role,
        )

    def list_comments(self, target_type: str, target_id: str) -> List[CommentRecord]:
        """Devuelve los comentarios de una imagen o texto ordenados cronológicamente."""
        self._validate_target(target_type, target_id)
        try:
            res = (
                self._client.table("comments")
                .select("id, target_type, target_id, author_id, body_enc, created_at")
                .eq("target_type", target_type)
                .eq("target_id", target_id)
                .order("created_at", desc=False)
                .execute()
            )
            rows = getattr(res, "data", None) or []
        except Exception as exc:
            raise CollaborationError(f"No se pudieron cargar los comentarios: {exc}") from exc

        profiles = self._fetch_profiles_map()
        comments: List[CommentRecord] = []
        for row in rows:
            author_id = str(row.get("author_id", ""))
            prof = profiles.get(author_id, {})
            comments.append(
                CommentRecord(
                    id=str(row.get("id", "")),
                    target_type=str(row.get("target_type", target_type)),
                    target_id=str(row.get("target_id", target_id)),
                    author_id=author_id,
                    body=self._decrypt(str(row.get("body_enc", ""))),
                    created_at=str(row.get("created_at", "")),
                    author_name=prof.get("name", ""),
                    author_role=prof.get("role", ""),
                )
            )
        return comments

    def submit_for_review(
        self,
        session: Optional[AuthSession],
        target_type: str,
        target_id: str,
        note: str = "",
    ) -> ApprovalLogRecord:
        """Envía una pieza en estado `borrador` o `rechazado` a `en_revision`."""
        table_name = self._validate_target(target_type, target_id)
        require_role(session, _SUBMIT_ROLES[target_type])
        assert session is not None

        current_status = self._get_current_status(table_name, target_id)
        if current_status not in ("borrador", "rechazado"):
            raise CollaborationError(
                f"Solo se pueden enviar a revisión piezas en estado 'borrador' o 'rechazado' "
                f"(estado actual: '{current_status}')."
            )

        return self._transition_status(
            session=session,
            target_type=target_type,
            table_name=table_name,
            target_id=target_id,
            from_status=current_status,
            to_status="en_revision",
            note=(note or "").strip() or "Enviado a verificación",
        )

    def review_asset(
        self,
        session: Optional[AuthSession],
        target_type: str,
        target_id: str,
        decision: str,
        note: str = "",
    ) -> ApprovalLogRecord:
        """Permite al Verificador aprobar o rechazar una pieza en estado `en_revision`."""
        table_name = self._validate_target(target_type, target_id)
        require_role(session, ("Verificador",))
        assert session is not None

        if decision not in VALID_DECISIONS:
            raise CollaborationError(
                f"Decisión inválida '{decision}'. Debe ser 'aprobado' o 'rechazado'."
            )

        clean_note = (note or "").strip()
        if decision == "rechazado" and not clean_note:
            raise CollaborationError(
                "Indica el motivo o correcciones necesarias al rechazar una pieza."
            )

        current_status = self._get_current_status(table_name, target_id)
        if current_status != "en_revision":
            raise CollaborationError(
                f"Solo se pueden verificar piezas en estado 'en_revision' "
                f"(estado actual: '{current_status}')."
            )

        return self._transition_status(
            session=session,
            target_type=target_type,
            table_name=table_name,
            target_id=target_id,
            from_status=current_status,
            to_status=decision,
            note=clean_note or ("Aprobado para campaña" if decision == "aprobado" else ""),
        )

    def get_approval_history(self, target_type: str, target_id: str) -> List[ApprovalLogRecord]:
        """Consulta el historial de cambios de estado de una imagen o texto."""
        self._validate_target(target_type, target_id)
        try:
            res = (
                self._client.table("approval_logs")
                .select(
                    "id, target_type, target_id, reviewer_id, from_status, to_status, "
                    "note_enc, created_at"
                )
                .eq("target_type", target_type)
                .eq("target_id", target_id)
                .order("created_at", desc=False)
                .execute()
            )
            rows = getattr(res, "data", None) or []
        except Exception as exc:
            raise CollaborationError(
                f"No se pudo obtener la bitácora de verificación: {exc}"
            ) from exc

        profiles = self._fetch_profiles_map()
        logs: List[ApprovalLogRecord] = []
        for row in rows:
            reviewer_id = str(row.get("reviewer_id", ""))
            prof = profiles.get(reviewer_id, {})
            logs.append(
                ApprovalLogRecord(
                    id=str(row.get("id", "")),
                    target_type=str(row.get("target_type", target_type)),
                    target_id=str(row.get("target_id", target_id)),
                    reviewer_id=reviewer_id,
                    from_status=str(row.get("from_status", "")),
                    to_status=str(row.get("to_status", "")),
                    note=self._decrypt(str(row.get("note_enc", ""))),
                    created_at=str(row.get("created_at", "")),
                    reviewer_name=prof.get("name", ""),
                    reviewer_role=prof.get("role", ""),
                )
            )
        return logs

    def _get_current_status(self, table_name: str, target_id: str) -> str:
        """Obtiene el estado actual de una pieza en PostgreSQL."""
        try:
            res = (
                self._client.table(table_name)
                .select("status")
                .eq("id", target_id)
                .limit(1)
                .execute()
            )
            rows = getattr(res, "data", None) or []
        except Exception as exc:
            raise CollaborationError(f"No se pudo consultar el estado de la pieza: {exc}") from exc

        if not rows:
            raise CollaborationError("La pieza solicitada no existe.")
        return str(rows[0].get("status", "borrador"))

    def _transition_status(
        self,
        session: AuthSession,
        target_type: str,
        table_name: str,
        target_id: str,
        from_status: str,
        to_status: str,
        note: str,
    ) -> ApprovalLogRecord:
        """Actualiza el estado de la pieza y registra la transición en `approval_logs`."""
        log_id = str(uuid.uuid4())
        log_payload = {
            "id": log_id,
            "target_type": target_type,
            "target_id": target_id,
            "reviewer_id": session.user_id,
            "from_status": from_status,
            "to_status": to_status,
            "note_enc": self._encrypt(note) if note else "",
        }

        try:
            self._client.table(table_name).update({"status": to_status}).eq("id", target_id).execute()
            res = self._client.table("approval_logs").insert(log_payload).execute()
            row = (getattr(res, "data", None) or [log_payload])[0]
        except Exception as exc:
            raise CollaborationError(
                f"No se pudo actualizar el estado de la pieza: {exc}"
            ) from exc

        return ApprovalLogRecord(
            id=str(row.get("id", log_id)),
            target_type=target_type,
            target_id=target_id,
            reviewer_id=session.user_id,
            from_status=from_status,
            to_status=to_status,
            note=note,
            created_at=str(row.get("created_at", "")),
            reviewer_name=session.full_name or session.email,
            reviewer_role=session.role,
        )

    def _fetch_profiles_map(self) -> Dict[str, Dict[str, str]]:
        """Construye un mapa `user_id -> {name, role}` para etiquetar comentarios y revisiones."""
        try:
            res = self._client.table("profiles").select("id, full_name, email, role").execute()
            rows = getattr(res, "data", None) or []
            return {
                str(r["id"]): {
                    "name": str(r.get("full_name") or r.get("email") or ""),
                    "role": str(r.get("role") or ""),
                }
                for r in rows
                if r.get("id")
            }
        except Exception:
            return {}
