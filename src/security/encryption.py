"""Cifrado de contenido en reposo (Fernet) y validación de seguridad en tránsito (HTTPS)."""

from __future__ import annotations

from typing import Any, Optional

try:
    from cryptography.fernet import Fernet, InvalidToken
except ImportError:  # pragma: no cover - manejado explícitamente en tiempo de ejecución
    Fernet = None
    InvalidToken = Exception


_ENC_PREFIX = "enc:v1:"


class EncryptionError(RuntimeError):
    """Error de configuración o procesamiento criptográfico."""


def enforce_https_url(url: str, label: str = "Endpoint") -> str:
    """Garantiza que las comunicaciones externas utilicen cifrado en tránsito (HTTPS/TLS)."""
    clean = (url or "").strip()
    if not clean:
        raise EncryptionError(f"La URL de '{label}' está vacía.")
    if not clean.lower().startswith("https://"):
        raise EncryptionError(
            f"Conexión insegura detectada en '{label}': se requiere protocolo HTTPS para cifrado en tránsito."
        )
    return clean


def generate_encryption_key() -> str:
    """Genera una clave Fernet base64 válida de 32 bytes para `APP_ENCRYPTION_KEY`."""
    if Fernet is None:
        raise EncryptionError(
            "La librería 'cryptography' no está instalada. Ejecuta `pip install -r requirements.txt`."
        )
    return Fernet.generate_key().decode("ascii")


class ContentCipher:
    """Cifra y descifra contenido sensible antes de persistirlo en PostgreSQL."""

    def __init__(self, key: str, backend: Optional[Any] = None) -> None:
        clean_key = (key or "").strip()
        if not clean_key:
            raise EncryptionError("Falta configurar `APP_ENCRYPTION_KEY` para cifrado en reposo.")

        if backend is not None:
            self._fernet = backend
            return

        if Fernet is None:
            raise EncryptionError(
                "La librería 'cryptography' no está instalada. Ejecuta `pip install -r requirements.txt`."
            )

        try:
            self._fernet = Fernet(clean_key.encode("utf-8"))
        except Exception as exc:
            raise EncryptionError(
                "La clave `APP_ENCRYPTION_KEY` no tiene formato Fernet válido (32 bytes en base64)."
            ) from exc

    def encrypt(self, plaintext: str) -> str:
        """Cifra una cadena de texto añadiendo el prefijo versionado `enc:v1:`."""
        if plaintext == "":
            return ""
        try:
            token = self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")
        except Exception as exc:
            raise EncryptionError(f"No se pudo cifrar el contenido: {exc}") from exc
        return f"{_ENC_PREFIX}{token}"

    def decrypt(self, stored_value: str) -> str:
        """Descifra valores con prefijo `enc:v1:` o devuelve texto heredado sin cifrar."""
        if not stored_value:
            return ""
        if not stored_value.startswith(_ENC_PREFIX):
            # Retrocompatibilidad con registros guardados antes de activar el cifrado en reposo.
            return stored_value

        token = stored_value[len(_ENC_PREFIX) :]
        try:
            plain_bytes = self._fernet.decrypt(token.encode("ascii"))
            return plain_bytes.decode("utf-8")
        except InvalidToken as exc:
            raise EncryptionError(
                "No se pudo descifrar el contenido: la clave `APP_ENCRYPTION_KEY` no coincide o el dato fue alterado."
            ) from exc
        except Exception as exc:
            raise EncryptionError(f"Error al descifrar contenido almacenado: {exc}") from exc
