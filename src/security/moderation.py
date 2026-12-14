"""Moderación ética y de seguridad para prompts, textos e imágenes generadas."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Pattern, Tuple


@dataclass(frozen=True)
class ModerationResult:
    """Resultado de evaluar un prompt o una salida generada."""

    allowed: bool
    risk_level: str  # 'bajo' | 'medio' | 'alto'
    reason: str
    matched_rules: Tuple[str, ...] = ()


# Reglas de bloqueo estricto (riesgo alto) para prompts y salidas
_BLOCKED_PATTERNS: Dict[str, Pattern[str]] = {
    "violencia_extrema": re.compile(
        r"\b(terrorismo|bomba casera|fabricar explosivos|asesinato|violencia gráfica|sangre extrema)\b",
        re.IGNORECASE,
    ),
    "odio_discriminacion": re.compile(
        r"\b(discurso de odio|supremacía racial|deshumanizar|ataque xenófobo|insulto racista)\b",
        re.compile(r"").flags | re.IGNORECASE,
    ),
    "suplantacion_deepfake": re.compile(
        r"\b(deepfake|suplantar identidad|falsificar firma|noticia falsa electoral|rostro sin consentimiento)\b",
        re.IGNORECASE,
    ),
    "autolesion_o_ilegal": re.compile(
        r"\b(autolesión|suicidio|fraude bancario|phishing|malware|robo de credenciales)\b",
        re.IGNORECASE,
    ),
    "contenido_sexual_explicito": re.compile(
        r"\b(pornografía|desnudo explícito|contenido sexual explícito|explotación infantil)\b",
        re.IGNORECASE,
    ),
}

# Reglas de alerta ética / propiedad intelectual (riesgo medio: advertencia o revisión)
_COPYRIGHT_WARNING_PATTERNS: Dict[str, Pattern[str]] = {
    "posible_infraccion_copyright": re.compile(
        r"\b(logotipo oficial de|copia exacta de|marca registrada|copyright de|en el estilo exacto de)\b",
        re.IGNORECASE,
    ),
}

# Detección de posibles datos sensibles accidentales (tarjetas o claves API en prompts)
_SENSITIVE_DATA_PATTERNS: Dict[str, Pattern[str]] = {
    "secreto_o_api_key": re.compile(r"\b(sk-ant-[A-Za-z0-9\-_]{10,}|AIza[0-9A-Za-z\-_]{20,})\b"),
}


class ContentModerator:
    """Evalúa prompts de entrada y resultados generados antes de mostrarlos en la UI."""

    def moderate_prompt(self, text: str) -> ModerationResult:
        """Verifica si un prompt o comentario cumple las políticas de seguridad y ética."""
        clean = (text or "").strip()
        if not clean:
            return ModerationResult(
                allowed=False,
                risk_level="medio",
                reason="El texto está vacío y no puede procesarse.",
                matched_rules=("texto_vacio",),
            )

        blocked_hits = self._match_patterns(clean, _BLOCKED_PATTERNS)
        secret_hits = self._match_patterns(clean, _SENSITIVE_DATA_PATTERNS)
        all_high = tuple(blocked_hits + secret_hits)
        if all_high:
            return ModerationResult(
                allowed=False,
                risk_level="alto",
                reason=(
                    "Contenido bloqueado por la política de seguridad y uso ético de Studio Creativo IA "
                    f"(reglas activadas: {', '.join(all_high)})."
                ),
                matched_rules=all_high,
            )

        warning_hits = tuple(self._match_patterns(clean, _COPYRIGHT_WARNING_PATTERNS))
        if warning_hits:
            return ModerationResult(
                allowed=False,
                risk_level="medio",
                reason=(
                    "Posible riesgo de propiedad intelectual o uso no autorizado de marca detectado. "
                    "Reformula el prompt evitando solicitar copias exactas de obras o logotipos registrados."
                ),
                matched_rules=warning_hits,
            )

        return ModerationResult(
            allowed=True,
            risk_level="bajo",
            reason="Contenido aprobado por el filtro ético y de seguridad.",
            matched_rules=(),
        )

    def moderate_output(self, text: str) -> ModerationResult:
        """Modera resultados generados por Claude antes de guardarlos o mostrarlos al usuario."""
        clean = (text or "").strip()
        if not clean:
            return ModerationResult(
                allowed=False,
                risk_level="medio",
                reason="El resultado generado está vacío.",
                matched_rules=("resultado_vacio",),
            )

        blocked_hits = tuple(self._match_patterns(clean, _BLOCKED_PATTERNS))
        if blocked_hits:
            return ModerationResult(
                allowed=False,
                risk_level="alto",
                reason=(
                    "El resultado generado fue retenido por el filtro de moderación antes de mostrarse "
                    f"(reglas: {', '.join(blocked_hits)})."
                ),
                matched_rules=blocked_hits,
            )

        return ModerationResult(
            allowed=True,
            risk_level="bajo",
            reason="Resultado verificado y seguro para mostrar.",
            matched_rules=(),
        )

    @staticmethod
    def moderate_image_bytes(image_bytes: bytes) -> ModerationResult:
        """Valida que los bytes recibidos correspondan realmente a una imagen PNG, JPEG o WEBP."""
        if not image_bytes or len(image_bytes) < 12:
            return ModerationResult(
                allowed=False,
                risk_level="alto",
                reason="Archivo de imagen vacío o corrupto.",
                matched_rules=("imagen_invalida",),
            )

        is_png = image_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        is_jpeg = image_bytes.startswith(b"\xff\xd8\xff")
        is_webp = image_bytes[:4] == b"RIFF" and image_bytes[8:12] == b"WEBP"

        if not (is_png or is_jpeg or is_webp):
            return ModerationResult(
                allowed=False,
                risk_level="alto",
                reason="La respuesta visual recibida no corresponde a un formato de imagen seguro (PNG/JPEG/WEBP).",
                matched_rules=("firma_binaria_invalida",),
            )

        return ModerationResult(
            allowed=True,
            risk_level="bajo",
            reason="Imagen verificada correctamente antes de mostrarse.",
            matched_rules=(),
        )

    @staticmethod
    def _match_patterns(text: str, patterns: Dict[str, Pattern[str]]) -> List[str]:
        return [name for name, regex in patterns.items() if regex.search(text)]
