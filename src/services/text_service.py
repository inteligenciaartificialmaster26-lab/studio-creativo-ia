"""Servicio de edición editorial con Claude (Anthropic), historial de versiones y diff."""

from __future__ import annotations

import difflib
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

try:
    import anthropic
except ImportError:  # pragma: no cover - manejado explícitamente en tiempo de ejecución
    anthropic = None

from src.config.settings import Settings
from src.services.auth_service import require_role
from src.services.supabase_client import AuthSession


class TextServiceError(RuntimeError):
    """Error controlado durante creación, edición con Claude o versionado de textos."""


CLAUDE_OPERATIONS: Dict[str, Dict[str, str]] = {
    "resumir": {
        "label": "Resumir",
        "prompt": (
            "Resume el siguiente texto de marketing manteniendo la propuesta de valor, "
            "el llamado a la acción y un tono profesional claro en español."
        ),
    },
    "expandir": {
        "label": "Expandir ideas",
        "prompt": (
            "Expande y enriquece las ideas del siguiente texto publicitario añadiendo "
            "beneficios claros, argumentos persuasivos y fluidez narrativa en español."
        ),
    },
    "corregir": {
        "label": "Corregir gramática y estilo",
        "prompt": (
            "Corrige la ortografía, gramática, puntuación y estilo del siguiente texto "
            "en español, mejorando su claridad y naturalidad sin cambiar el significado."
        ),
    },
    "variaciones": {
        "label": "Generar variaciones",
        "prompt": (
            "Genera 3 variaciones creativas del siguiente texto publicitario en español: "
            "1) Tono profesional, 2) Tono cercano/emocional y 3) Tono directo orientado a conversión."
        ),
    },
}


@dataclass(frozen=True)
class TextRecord:
    """Representa una pieza textual registrada en `public.texts`."""

    id: str
    author_id: str
    title: str
    current_version_id: str
    status: str
    created_at: str
    updated_at: str
    author_name: str = ""


@dataclass(frozen=True)
class TextVersionRecord:
    """Representa una versión inmutable en `public.text_versions`."""

    id: str
    text_id: str
    version_number: int
    operation: str
    instruction: str
    content: str
    author_id: str
    created_at: str
    author_name: str = ""


def compute_text_diff(
    old_text: str,
    new_text: str,
    old_label: str = "Versión anterior",
    new_label: str = "Versión nueva",
) -> str:
    """Calcula un diff unificado legible entre dos versiones de texto."""
    old_lines = (old_text or "").splitlines(keepends=False)
    new_lines = (new_text or "").splitlines(keepends=False)
    diff_lines = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=old_label,
            tofile=new_label,
            lineterm="",
        )
    )
    if not diff_lines:
        return "Sin diferencias entre ambas versiones."
    return "\n".join(diff_lines)


def _extract_claude_text(response: Any) -> str:
    """Extrae el texto útil de una respuesta del SDK de Anthropic."""
    content_blocks = getattr(response, "content", None)
    if not content_blocks and isinstance(response, dict):
        content_blocks = response.get("content", [])

    parts: List[str] = []
    for block in content_blocks or []:
        text = block.get("text") if isinstance(block, dict) else getattr(block, "text", None)
        if text:
            parts.append(str(text))
    return "\n".join(parts).strip()


class TextService:
    """Gestiona textos, edición asistida con Claude, historial de versiones y reversión."""

    def __init__(
        self,
        supabase_client: Any,
        settings: Settings,
        anthropic_client: Optional[Any] = None,
        cipher: Optional[Any] = None,
        moderator: Optional[Any] = None,
    ) -> None:
        if supabase_client is None:
            raise ValueError("Se requiere un cliente de Supabase válido.")
        self._client = supabase_client
        self._settings = settings
        self._anthropic_client = anthropic_client
        self._cipher = cipher
        self._moderator = moderator

    def _encrypt(self, value: str) -> str:
        """Cifra contenido textual cuando hay un cifrador activo (Fase 5)."""
        if self._cipher is not None and value:
            return self._cipher.encrypt(value)
        return value

    def _decrypt(self, value: str) -> str:
        """Descifra contenido textual cuando hay un cifrador activo (Fase 5)."""
        if self._cipher is not None and value:
            return self._cipher.decrypt(value)
        return value

    def _get_anthropic(self) -> Any:
        """Obtiene o construye el cliente oficial de Anthropic."""
        if self._anthropic_client is not None:
            return self._anthropic_client
        if (
            not self._settings.anthropic_api_key
            or "tu-clave" in self._settings.anthropic_api_key
        ):
            raise TextServiceError(
                "Falta configurar `ANTHROPIC_API_KEY` en el archivo `.env`."
            )
        if anthropic is None:
            raise TextServiceError(
                "La librería 'anthropic' no está instalada. Ejecuta `pip install -r requirements.txt`."
            )
        self._anthropic_client = anthropic.Anthropic(api_key=self._settings.anthropic_api_key)
        return self._anthropic_client

    def transform_with_claude(
        self,
        content: str,
        operation: str,
        extra_instruction: str = "",
    ) -> str:
        """Ejecuta una operación editorial con Claude y devuelve el texto resultante."""
        clean_content = (content or "").strip()
        if not clean_content:
            raise TextServiceError("El texto base no puede estar vacío.")
        if operation not in CLAUDE_OPERATIONS:
            raise TextServiceError(
                f"Operación '{operation}' no soportada. "
                f"Opciones válidas: {', '.join(CLAUDE_OPERATIONS.keys())}."
            )

        if self._moderator is not None:
            in_check = self._moderator.moderate_prompt(f"{clean_content}\n{extra_instruction}")
            if not in_check.allowed:
                raise TextServiceError(in_check.reason)

        op_prompt = CLAUDE_OPERATIONS[operation]["prompt"]
        user_prompt = f"{op_prompt}\n"
        if extra_instruction.strip():
            user_prompt += f"\nIndicaciones adicionales de la agencia: {extra_instruction.strip()}\n"
        user_prompt += f"\n--- TEXTO ORIGINAL ---\n{clean_content}\n--- FIN DEL TEXTO ---"

        client = self._get_anthropic()
        try:
            response = client.messages.create(
                model=self._settings.anthropic_model,
                max_tokens=1500,
                system=(
                    "Eres un redactor publicitario senior en una agencia de marketing hispanohablante. "
                    "Responde siempre en español con el texto editado listo para usar, sin preámbulos innecesarios."
                ),
                messages=[{"role": "user", "content": user_prompt}],
            )
        except Exception as exc:
            raise TextServiceError(self._translate_claude_error(exc)) from exc

        output_text = _extract_claude_text(response)
        if not output_text:
            raise TextServiceError("Claude no devolvió contenido en la respuesta.")

        if self._moderator is not None:
            out_check = self._moderator.moderate_output(output_text)
            if not out_check.allowed:
                raise TextServiceError(out_check.reason)

        return output_text

    @staticmethod
    def _translate_claude_error(exc: Exception) -> str:
        """Traduce errores de la API de Anthropic a mensajes comprensibles en castellano."""
        raw = str(exc).lower()
        if "authentication" in raw or "401" in raw or "api_key" in raw:
            return "La clave ANTHROPIC_API_KEY es inválida o no tiene autorización."
        if "rate_limit" in raw or "429" in raw:
            return "Se alcanzó el límite de peticiones de Claude. Espera unos segundos e inténtalo de nuevo."
        if "overloaded" in raw or "529" in raw or "500" in raw:
            return "El servicio de Anthropic está saturado temporalmente. Inténtalo en unos instantes."
        return f"No se pudo procesar el texto con Claude: {exc}"

    def create_text(
        self,
        session: Optional[AuthSession],
        title: str,
        initial_content: str,
    ) -> Tuple[TextRecord, TextVersionRecord]:
        """Crea una nueva pieza textual (solo Redactor) con su versión inicial v1."""
        require_role(session, ("Redactor",))
        assert session is not None

        clean_title = (title or "").strip()
        clean_content = (initial_content or "").strip()
        if not clean_title:
            raise TextServiceError("Introduce un título para la pieza textual.")
        if not clean_content:
            raise TextServiceError("Introduce un borrador inicial para crear el texto.")

        if self._moderator is not None:
            check = self._moderator.moderate_prompt(clean_content)
            if not check.allowed:
                raise TextServiceError(check.reason)

        text_id = str(uuid.uuid4())
        version_id = str(uuid.uuid4())

        text_payload = {
            "id": text_id,
            "author_id": session.user_id,
            "title": clean_title,
            "current_version_id": version_id,
            "status": "borrador",
        }
        version_payload = {
            "id": version_id,
            "text_id": text_id,
            "version_number": 1,
            "operation": "Creación inicial",
            "instruction_enc": "",
            "content_enc": self._encrypt(clean_content),
            "author_id": session.user_id,
        }

        try:
            text_res = self._client.table("texts").insert(text_payload).execute()
            ver_res = self._client.table("text_versions").insert(version_payload).execute()
        except Exception as exc:
            raise TextServiceError(f"No se pudo guardar el texto en Supabase: {exc}") from exc

        text_row = (getattr(text_res, "data", None) or [text_payload])[0]
        ver_row = (getattr(ver_res, "data", None) or [version_payload])[0]
        author_name = session.full_name or session.email

        return (
            self._row_to_text_record(text_row, author_name=author_name),
            self._row_to_version_record(ver_row, author_name=author_name),
        )

    def apply_claude_edit(
        self,
        session: Optional[AuthSession],
        text_id: str,
        operation: str,
        source_content: Optional[str] = None,
        extra_instruction: str = "",
    ) -> TextVersionRecord:
        """Aplica una transformación con Claude y crea una nueva versión en el historial."""
        require_role(session, ("Redactor",))
        assert session is not None

        base_text = source_content
        if base_text is None:
            latest = self.get_current_version(text_id)
            if latest is None:
                raise TextServiceError("No se encontró contenido base para editar.")
            base_text = latest.content

        edited_content = self.transform_with_claude(
            content=base_text,
            operation=operation,
            extra_instruction=extra_instruction,
        )
        op_label = f"Claude: {CLAUDE_OPERATIONS[operation]['label']}"
        return self._append_version(
            session=session,
            text_id=text_id,
            content=edited_content,
            operation=op_label,
            instruction=extra_instruction.strip(),
        )

    def save_manual_version(
        self,
        session: Optional[AuthSession],
        text_id: str,
        new_content: str,
        note: str = "Edición manual",
    ) -> TextVersionRecord:
        """Guarda una edición manual realizada por el Redactor como nueva versión."""
        require_role(session, ("Redactor",))
        clean_content = (new_content or "").strip()
        if not clean_content:
            raise TextServiceError("El contenido no puede quedar vacío.")
        if self._moderator is not None:
            check = self._moderator.moderate_output(clean_content)
            if not check.allowed:
                raise TextServiceError(check.reason)
        return self._append_version(
            session=session,
            text_id=text_id,
            content=clean_content,
            operation=note.strip() or "Edición manual",
            instruction="",
        )

    def revert_to_version(
        self,
        session: Optional[AuthSession],
        text_id: str,
        target_version_id: str,
    ) -> TextVersionRecord:
        """Revierte el texto a una versión anterior generando una nueva versión trazable."""
        require_role(session, ("Redactor",))
        versions = self.get_versions(text_id)
        target = next((v for v in versions if v.id == target_version_id), None)
        if target is None:
            raise TextServiceError("La versión seleccionada para revertir no existe.")

        return self._append_version(
            session=session,
            text_id=text_id,
            content=target.content,
            operation=f"Reversión a v{target.version_number}",
            instruction=f"Revertido desde versión #{target.version_number}",
        )

    def list_texts(self, status_filter: Optional[str] = None) -> List[TextRecord]:
        """Lista todas las piezas textuales ordenadas por última actualización."""
        try:
            query = (
                self._client.table("texts")
                .select("id, author_id, title, current_version_id, status, created_at, updated_at")
                .order("updated_at", desc=True)
            )
            if status_filter and status_filter != "Todos":
                query = query.eq("status", status_filter)
            result = query.execute()
            rows = getattr(result, "data", None) or []
        except Exception as exc:
            raise TextServiceError(f"No se pudo cargar la lista de textos: {exc}") from exc

        authors = self._fetch_authors_map()
        return [
            self._row_to_text_record(row, author_name=authors.get(row.get("author_id", ""), ""))
            for row in rows
        ]

    def get_versions(self, text_id: str) -> List[TextVersionRecord]:
        """Devuelve todas las versiones de un texto ordenadas ascendentemente por número."""
        try:
            result = (
                self._client.table("text_versions")
                .select(
                    "id, text_id, version_number, operation, instruction_enc, "
                    "content_enc, author_id, created_at"
                )
                .eq("text_id", text_id)
                .order("version_number", desc=False)
                .execute()
            )
            rows = getattr(result, "data", None) or []
        except Exception as exc:
            raise TextServiceError(
                f"No se pudo obtener el historial de versiones: {exc}"
            ) from exc

        authors = self._fetch_authors_map()
        return [
            self._row_to_version_record(row, author_name=authors.get(row.get("author_id", ""), ""))
            for row in rows
        ]

    def get_current_version(self, text_id: str) -> Optional[TextVersionRecord]:
        """Obtiene la versión vigente de un texto."""
        versions = self.get_versions(text_id)
        if not versions:
            return None
        try:
            text_res = (
                self._client.table("texts")
                .select("current_version_id")
                .eq("id", text_id)
                .limit(1)
                .execute()
            )
            rows = getattr(text_res, "data", None) or []
            current_id = rows[0].get("current_version_id") if rows else None
        except Exception:
            current_id = None

        if current_id:
            match = next((v for v in versions if v.id == current_id), None)
            if match is not None:
                return match
        return versions[-1]

    def _append_version(
        self,
        session: Optional[AuthSession],
        text_id: str,
        content: str,
        operation: str,
        instruction: str,
    ) -> TextVersionRecord:
        """Inserta una nueva versión incremental y actualiza `current_version_id`."""
        assert session is not None
        existing = self.get_versions(text_id)
        next_number = (max((v.version_number for v in existing), default=0)) + 1
        version_id = str(uuid.uuid4())

        version_payload = {
            "id": version_id,
            "text_id": text_id,
            "version_number": next_number,
            "operation": operation,
            "instruction_enc": self._encrypt(instruction) if instruction else "",
            "content_enc": self._encrypt(content),
            "author_id": session.user_id,
        }

        try:
            ver_res = self._client.table("text_versions").insert(version_payload).execute()
            (
                self._client.table("texts")
                .update({"current_version_id": version_id})
                .eq("id", text_id)
                .execute()
            )
        except Exception as exc:
            raise TextServiceError(
                f"No se pudo registrar la nueva versión del texto: {exc}"
            ) from exc

        ver_row = (getattr(ver_res, "data", None) or [version_payload])[0]
        return self._row_to_version_record(ver_row, author_name=session.full_name or session.email)

    def _fetch_authors_map(self) -> Dict[str, str]:
        """Obtiene el mapa de `user_id -> nombre` para mostrar autores en el historial."""
        try:
            result = self._client.table("profiles").select("id, full_name, email").execute()
            rows = getattr(result, "data", None) or []
            return {
                row["id"]: (row.get("full_name") or row.get("email") or "")
                for row in rows
                if row.get("id")
            }
        except Exception:
            return {}

    def _row_to_text_record(self, row: Dict[str, Any], author_name: str = "") -> TextRecord:
        return TextRecord(
            id=str(row.get("id", "")),
            author_id=str(row.get("author_id", "")),
            title=str(row.get("title", "")),
            current_version_id=str(row.get("current_version_id", "")),
            status=str(row.get("status", "borrador")),
            created_at=str(row.get("created_at", "")),
            updated_at=str(row.get("updated_at", "")),
            author_name=author_name,
        )

    def _row_to_version_record(
        self, row: Dict[str, Any], author_name: str = ""
    ) -> TextVersionRecord:
        return TextVersionRecord(
            id=str(row.get("id", "")),
            text_id=str(row.get("text_id", "")),
            version_number=int(row.get("version_number", 1)),
            operation=str(row.get("operation", "")),
            instruction=self._decrypt(str(row.get("instruction_enc", ""))),
            content=self._decrypt(str(row.get("content_enc", ""))),
            author_id=str(row.get("author_id", "")),
            created_at=str(row.get("created_at", "")),
            author_name=author_name,
        )
