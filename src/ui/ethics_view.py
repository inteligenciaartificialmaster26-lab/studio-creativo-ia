"""Vista de políticas de uso ético, estado de cifrado y probador de moderación."""

from __future__ import annotations

from typing import Optional

import streamlit as st

from src.config.settings import Settings
from src.security.encryption import ContentCipher, EncryptionError, enforce_https_url
from src.security.moderation import ContentModerator


def render_ethics_view(
    settings: Settings,
    cipher: Optional[ContentCipher],
    moderator: ContentModerator,
) -> None:
    """Renderiza el panel de seguridad técnica y políticas de uso ético en la agencia."""
    st.subheader("Ética, privacidad y seguridad de Studio Creativo IA")

    st.markdown("### 1. Estado de protección de datos (en tránsito y en reposo)")
    col_tr, col_rep, col_mod = st.columns(3)

    with col_tr:
        try:
            enforce_https_url(settings.supabase_url, "Supabase")
            enforce_https_url(settings.stability_api_url, "Stability AI")
            st.success("**Cifrado en tránsito (HTTPS/TLS):** Activo en todos los endpoints.")
        except EncryptionError as exc:
            st.error(f"**Cifrado en tránsito:** {exc}")

    with col_rep:
        if cipher is not None:
            st.success(
                "**Cifrado en reposo (Fernet AES-128 + HMAC):** Activo para prompts, textos, "
                "versiones, comentarios y bitácora."
            )
        else:
            st.warning(
                "**Cifrado en reposo:** Desactivado. Configura `APP_ENCRYPTION_KEY` en `.env` "
                "para cifrar contenido sensible antes de guardarlo en PostgreSQL."
            )

    with col_mod:
        st.success(
            "**Moderación previa y posterior:** Activa en generación de imágenes, edición con Claude "
            "y comentarios del equipo."
        )

    st.divider()
    st.markdown("### 2. Políticas de uso ético de IA en la agencia")

    with st.container(border=True):
        st.markdown("#### ⚖️ Mitigación de sesgos y representación justa")
        st.markdown(
            "- Redacta *prompts* inclusivos y evita reforzar estereotipos de género, edad, etnia o discapacidad.\n"
            "- Toda pieza generada por IA debe pasar por revisión humana del rol **Verificador** antes de publicarse.\n"
            "- Ante resultados sesgados, regenera o edita el contenido documentando el motivo en los comentarios."
        )

    with st.container(border=True):
        st.markdown("#### ©️ Derechos de autor y propiedad intelectual")
        st.markdown(
            "- Está prohibido solicitar imitaciones directas de artistas protegidos, marcas registradas o logotipos de terceros sin licencia.\n"
            "- Utiliza los selectores de estilo genéricos del estudio (*Realismo fotográfico*, *Ilustración digital*, *Pintura al óleo*, etc.).\n"
            "- Conserva el historial de versiones y *prompts* como respaldo de autoría asistida dentro de la agencia."
        )

    with st.container(border=True):
        st.markdown("#### 🔍 Transparencia y trazabilidad de contenido generado por IA")
        st.markdown(
            "- Todo material sintético destinado a campañas públicas debe incluir la declaración de uso de IA cuando la normativa o el cliente lo requieran.\n"
            "- Prohibido generar *deepfakes*, suplantación de personas reales o desinformación publicitaria.\n"
            "- Cada cambio de texto y cada aprobación queda auditado en `text_versions` y `approval_logs`."
        )

    st.divider()
    st.markdown("### 3. Verificador rápido de prompts (antes de generar)")
    sample_prompt = st.text_area(
        "Prueba un prompt o texto contra las reglas de moderación",
        placeholder="Escribe aquí un prompt para comprobar si cumple nuestras políticas éticas...",
        height=90,
        key="ethics_moderation_tester",
    )
    if st.button("Evaluar cumplimiento ético", key="ethics_test_btn"):
        result = moderator.moderate_prompt(sample_prompt)
        if result.allowed:
            st.success(f"{result.reason} (Riesgo: {result.risk_level})")
        else:
            st.error(f"{result.reason} (Riesgo: {result.risk_level})")
