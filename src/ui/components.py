"""Componentes visuales reutilizables para Studio Creativo IA."""

from __future__ import annotations

from typing import Callable

import streamlit as st

from src.config.settings import ROLE_DESCRIPTIONS
from src.services.supabase_client import AuthSession


_ROLE_BADGES = {
    "Diseñador": "🎨 Diseñador",
    "Redactor": "✍️ Redactor",
    "Verificador": "✅ Verificador",
}


def render_app_header() -> None:
    """Muestra la cabecera principal de la aplicación."""
    st.title("Studio Creativo IA")
    st.caption(
        "Plataforma colaborativa de generación visual, edición editorial con IA y flujo de aprobación."
    )


def render_sidebar_session(session: AuthSession, on_logout: Callable[[], None]) -> None:
    """Renderiza el perfil del usuario autenticado y el botón de cierre de sesión."""
    with st.sidebar:
        st.subheader("Sesión activa")
        st.markdown(f"**Usuario:** {session.full_name or session.email}")
        st.markdown(f"**Correo:** `{session.email}`")
        badge = _ROLE_BADGES.get(session.role, session.role)
        st.info(f"**Rol:** {badge}\n\n{ROLE_DESCRIPTIONS.get(session.role, '')}")

        if st.button("Cerrar sesión", use_container_width=True):
            on_logout()


def show_friendly_error(message: str, detail: str = "") -> None:
    """Muestra un mensaje de error claro y opcionalmente un detalle técnico colapsado."""
    st.error(message)
    if detail:
        with st.expander("Detalle técnico"):
            st.code(detail)
