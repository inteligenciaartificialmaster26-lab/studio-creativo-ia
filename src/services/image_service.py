"""Servicio de generación de imágenes con Stability AI y galería en Supabase."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    import requests
except ImportError:  # pragma: no cover - manejado explícitamente en tiempo de ejecución
    requests = None

from src.config.settings import IMAGE_STYLES, Settings
from src.services.auth_service import require_role
from src.services.supabase_client import AuthSession


VALID_ASPECT_RATIOS: Tuple[str, ...] = ("1:1", "16:9", "4:5", "9:16", "3:2")


class ImageGenerationError(RuntimeError):
    """Error controlado durante la generación, carga o descarga de imágenes."""


@dataclass(frozen=True)
class ImageRecord:
    """Representa una pieza visual almacenada en Supabase."""

    id: str
    author_id: str
    title: str
    style: str
    prompt: str
    full_prompt: str
    storage_path: str
    status: str
    moderation_status: str
    created_at: str
    author_name: str = ""


def build_styled_prompt(prompt: str, style: str) -> str:
    """Combina el prompt del usuario con los descriptores del estilo seleccionado."""
    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        raise ImageGenerationError("Describe la imagen en el prompt antes de generar.")
    if style not in IMAGE_STYLES:
        raise ImageGenerationError(
            f"Estilo '{style}' no válido. Elige uno de los estilos disponibles."
        )
    style_modifier = IMAGE_STYLES[style]
    return f"{clean_prompt}, {style_modifier}"


def _translate_stability_http_error(status_code: int, detail: str = "") -> str:
    """Traduce códigos HTTP de Stability AI a mensajes claros en castellano."""
    if status_code == 400:
        return f"La solicitud de imagen no es válida. Revisa el prompt o parámetros. {detail}".strip()
    if status_code == 401:
        return "La clave STABILITY_API_KEY es inválida o ha expirado."
    if status_code == 402:
        return "Créditos insuficientes en tu cuenta de Stability AI."
    if status_code == 403:
        return "El contenido del prompt fue bloqueado por los filtros de seguridad de Stability AI."
    if status_code == 429:
        return "Límite de peticiones alcanzado en Stability AI. Espera unos segundos e inténtalo de nuevo."
    if status_code >= 500:
        return "El servicio de Stability AI no está disponible temporalmente. Inténtalo más tarde."
    return f"Error de Stability AI (HTTP {status_code}): {detail}".strip()


class ImageService:
    """Orquesta generación con Stability AI, subida a Storage y catálogo en PostgreSQL."""

    def __init__(
        self,
        supabase_client: Any,
        settings: Settings,
        http_post: Optional[Callable[..., Any]] = None,
        cipher: Optional[Any] = None,
        moderator: Optional[Any] = None,
    ) -> None:
        if supabase_client is None:
            raise ValueError("Se requiere un cliente de Supabase válido.")
        self._client = supabase_client
        self._settings = settings
        self._http_post = http_post or (requests.post if requests is not None else None)
        self._cipher = cipher
        self._moderator = moderator

    def _encrypt(self, text: str) -> str:
        """Cifra texto en reposo cuando hay un cifrador configurado (Fase 5)."""
        if self._cipher is not None:
            return self._cipher.encrypt(text)
        return text

    def _decrypt(self, value: str) -> str:
        """Descifra texto almacenado cuando hay un cifrador configurado (Fase 5)."""
        if self._cipher is not None:
            return self._cipher.decrypt(value)
        return value

    def generate_image_bytes(
        self,
        prompt: str,
        style: str,
        aspect_ratio: str = "1:1",
        negative_prompt: str = "",
    ) -> Tuple[bytes, str]:
        """Genera una imagen PNG llamando a Stability AI y devuelve `(bytes, full_prompt)`."""
        if not self._settings.stability_api_key or "tu-clave" in self._settings.stability_api_key:
            raise ImageGenerationError(
                "Falta configurar `STABILITY_API_KEY` en el archivo `.env`."
            )
        if aspect_ratio not in VALID_ASPECT_RATIOS:
            raise ImageGenerationError(
                f"Relación de aspecto '{aspect_ratio}' no soportada."
            )
        if self._http_post is None:
            raise ImageGenerationError(
                "La librería 'requests' no está instalada. Ejecuta `pip install -r requirements.txt`."
            )

        full_prompt = build_styled_prompt(prompt, style)

        if self._moderator is not None:
            mod_result = self._moderator.moderate_prompt(full_prompt)
            if not mod_result.allowed:
                raise ImageGenerationError(mod_result.reason)

        headers = {
            "Authorization": f"Bearer {self._settings.stability_api_key}",
            "Accept": "image/*",
        }
        data: Dict[str, Any] = {
            "prompt": full_prompt,
            "output_format": "png",
            "aspect_ratio": aspect_ratio,
        }
        if negative_prompt.strip():
            data["negative_prompt"] = negative_prompt.strip()

        try:
            response = self._http_post(
                self._settings.stability_api_url,
                headers=headers,
                files={"none": ""},
                data=data,
                timeout=60,
            )
        except Exception as exc:
            raise ImageGenerationError(
                f"No se pudo conectar con Stability AI: {exc}"
            ) from exc

        status_code = getattr(response, "status_code", 0)
        if status_code != 200:
            detail = ""
            try:
                payload = response.json()
                detail = str(payload.get("errors") or payload.get("message") or "")
            except Exception:
                detail = getattr(response, "text", "")[:200]
            raise ImageGenerationError(_translate_stability_http_error(status_code, detail))

        image_bytes = getattr(response, "content", b"")
        if not image_bytes:
            raise ImageGenerationError("Stability AI devolvió una respuesta vacía sin imagen.")

        if self._moderator is not None:
            img_check = self._moderator.moderate_image_bytes(image_bytes)
            if not img_check.allowed:
                raise ImageGenerationError(img_check.reason)

        return image_bytes, full_prompt

    def generate_and_save(
        self,
        session: Optional[AuthSession],
        title: str,
        prompt: str,
        style: str,
        aspect_ratio: str = "1:1",
        negative_prompt: str = "",
    ) -> Tuple[ImageRecord, bytes]:
        """Genera una imagen (solo Diseñador), la sube a Supabase Storage y la registra en BD."""
        require_role(session, ("Diseñador",))
        assert session is not None

        clean_title = (title or "").strip()
        if not clean_title:
            raise ImageGenerationError("Asigna un título a la pieza visual.")

        image_bytes, full_prompt = self.generate_image_bytes(
            prompt=prompt,
            style=style,
            aspect_ratio=aspect_ratio,
            negative_prompt=negative_prompt,
        )

        image_id = str(uuid.uuid4())
        storage_path = f"{session.user_id}/{image_id}.png"
        bucket = self._settings.supabase_bucket

        try:
            self._client.storage.from_(bucket).upload(
                path=storage_path,
                file=image_bytes,
                file_options={"content-type": "image/png"},
            )
        except Exception as exc:
            raise ImageGenerationError(
                f"La imagen se generó, pero falló su subida a Supabase Storage: {exc}"
            ) from exc

        row_payload = {
            "id": image_id,
            "author_id": session.user_id,
            "title": clean_title,
            "style": style,
            "prompt_enc": self._encrypt(prompt.strip()),
            "full_prompt_enc": self._encrypt(full_prompt),
            "storage_path": storage_path,
            "status": "borrador",
            "moderation_status": "aprobado",
        }

        try:
            result = self._client.table("images").insert(row_payload).execute()
            inserted_rows = getattr(result, "data", None) or [row_payload]
            row = inserted_rows[0]
        except Exception as exc:
            raise ImageGenerationError(
                f"La imagen se subió a Storage, pero no se pudo guardar en la base de datos: {exc}"
            ) from exc

        record = self._row_to_record(row, author_name=session.full_name or session.email)
        return record, image_bytes

    def list_images(
        self,
        style_filter: Optional[str] = None,
        status_filter: Optional[str] = None,
    ) -> List[ImageRecord]:
        """Obtiene el catálogo de imágenes ordenado del más reciente al más antiguo."""
        try:
            query = (
                self._client.table("images")
                .select(
                    "id, author_id, title, style, prompt_enc, full_prompt_enc, "
                    "storage_path, status, moderation_status, created_at"
                )
                .order("created_at", desc=True)
            )
            if style_filter and style_filter != "Todos":
                query = query.eq("style", style_filter)
            if status_filter and status_filter != "Todos":
                query = query.eq("status", status_filter)
            result = query.execute()
            rows = getattr(result, "data", None) or []
        except Exception as exc:
            raise ImageGenerationError(
                f"No se pudo cargar la galería de imágenes: {exc}"
            ) from exc

        authors_map = self._fetch_authors_map()
        return [
            self._row_to_record(row, author_name=authors_map.get(row.get("author_id", ""), ""))
            for row in rows
        ]

    def download_image_bytes(self, storage_path: str) -> bytes:
        """Descarga los bytes de una imagen almacenada en Supabase Storage."""
        if not storage_path:
            raise ImageGenerationError("Ruta de almacenamiento vacía.")
        try:
            data = self._client.storage.from_(self._settings.supabase_bucket).download(storage_path)
        except Exception as exc:
            raise ImageGenerationError(
                f"No se pudo descargar la imagen '{storage_path}': {exc}"
            ) from exc

        if not isinstance(data, (bytes, bytearray)):
            raise ImageGenerationError("El archivo descargado no tiene formato binario válido.")
        raw_bytes = bytes(data)
        if self._moderator is not None:
            img_check = self._moderator.moderate_image_bytes(raw_bytes)
            if not img_check.allowed:
                raise ImageGenerationError(img_check.reason)
        return raw_bytes

    def _fetch_authors_map(self) -> Dict[str, str]:
        """Consulta nombres visibles de autores para mostrarlos en la galería."""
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

    def _row_to_record(self, row: Dict[str, Any], author_name: str = "") -> ImageRecord:
        """Convierte una fila de PostgreSQL en un objeto `ImageRecord`."""
        return ImageRecord(
            id=str(row.get("id", "")),
            author_id=str(row.get("author_id", "")),
            title=str(row.get("title", "")),
            style=str(row.get("style", "")),
            prompt=self._decrypt(str(row.get("prompt_enc", ""))),
            full_prompt=self._decrypt(str(row.get("full_prompt_enc", ""))),
            storage_path=str(row.get("storage_path", "")),
            status=str(row.get("status", "borrador")),
            moderation_status=str(row.get("moderation_status", "aprobado")),
            created_at=str(row.get("created_at", "")),
            author_name=author_name,
        )
