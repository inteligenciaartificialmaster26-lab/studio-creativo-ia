"""Punto de entrada principal de Studio Creativo IA (Streamlit)."""

from __future__ import annotations

import streamlit as st

from src.config.settings import ROLE_DESCRIPTIONS, load_settings
from src.security.encryption import ContentCipher, EncryptionError, enforce_https_url
from src.security.moderation import ContentModerator
from src.services.auth_service import AuthError, AuthService, has_permission
from src.services.collab_service import CollabService
from src.services.image_service import ImageService
from src.services.supabase_client import AuthSession, SupabaseConfigError, create_supabase_client
from src.services.text_service import TextService
from src.ui.collab_view import render_collab_view
from src.ui.components import render_app_header, render_sidebar_session, show_friendly_error
from src.ui.ethics_view import render_ethics_view
from src.ui.images_view import render_images_view
from src.ui.login_view import render_login_view
from src.ui.texts_view import render_texts_view


def _on_authenticated(session: AuthSession) -> None:
    """Almacena la sesión autenticada en Streamlit y recarga la interfaz."""
    st.session_state["auth_session"] = session
    st.rerun()


def _render_home_summary(session: AuthSession) -> None:
    """Muestra el resumen del espacio de trabajo en la Fase 1."""
    st.subheader("Panel inicial de trabajo")
    st.success(f"Sesión iniciada como **{session.full_name or session.email}** ({session.role}).")

    col1, col2, col3 = st.columns(3)
    with col1:
        st.metric("Generación de imágenes", "Habilitado" if has_permission(session.role, "generate_image") else "Solo lectura")
    with col2:
        st.metric("Edición de textos (Claude)", "Habilitado" if has_permission(session.role, "edit_text") else "Solo lectura")
    with col3:
        st.metric("Verificación / Aprobación", "Habilitado" if has_permission(session.role, "verify_asset") else "Envío a revisión")

    st.markdown("### Tu rol en Studio Creativo IA")
    st.write(ROLE_DESCRIPTIONS.get(session.role, ""))
    st.success(
        "Todas las fases de **Studio Creativo IA** están activas: autenticación por roles, "
        "generación visual, edición con Claude, flujo de verificación, cifrado y moderación ética."
    )


def main() -> None:
    """Configura e inicia la aplicación web Streamlit."""
    st.set_page_config(
        page_title="Studio Creativo IA",
        page_icon="🎨",
        layout="wide",
    )

    render_app_header()
    settings = load_settings()

    missing_base = settings.validate_base_auth()
    if missing_base:
        show_friendly_error(
            "Configuración incompleta: crea el archivo `.env` a partir de `.env.example` "
            f"y configura las variables: {', '.join(missing_base)}."
        )
        st.stop()

    try:
        enforce_https_url(settings.supabase_url, "SUPABASE_URL")
        enforce_https_url(settings.stability_api_url, "STABILITY_API_URL")
    except EncryptionError as exc:
        show_friendly_error(str(exc))
        st.stop()

    cipher: ContentCipher | None = None
    if settings.app_encryption_key and "genera_una_clave" not in settings.app_encryption_key:
        try:
            cipher = ContentCipher(settings.app_encryption_key)
        except EncryptionError as exc:
            show_friendly_error(str(exc))
            st.stop()

    moderator = ContentModerator()

    current_session: AuthSession | None = st.session_state.get("auth_session")
    access_token = current_session.access_token if current_session else None

    try:
        supabase_client = create_supabase_client(settings, access_token=access_token)
    except SupabaseConfigError as exc:
        show_friendly_error(str(exc))
        st.stop()

    auth_service = AuthService(supabase_client)

    if current_session is None:
        render_login_view(auth_service=auth_service, on_authenticated=_on_authenticated)
        return

    def _logout() -> None:
        try:
            auth_service.logout()
        except AuthError as exc:
            show_friendly_error(str(exc))
            return
        st.session_state.pop("auth_session", None)
        st.rerun()

    render_sidebar_session(current_session, on_logout=_logout)

    tab_inicio, tab_imagenes, tab_textos, tab_colab, tab_etica = st.tabs(
        [
            "🏠 Inicio",
            "🖼️ Imágenes",
            "✍️ Textos e historial",
            "🤝 Colaboración y verificación",
            "🛡️ Ética y seguridad",
        ]
    )

    image_service = ImageService(
        supabase_client=supabase_client,
        settings=settings,
        cipher=cipher,
        moderator=moderator,
    )
    text_service = TextService(
        supabase_client=supabase_client,
        settings=settings,
        cipher=cipher,
        moderator=moderator,
    )
    collab_service = CollabService(
        supabase_client=supabase_client,
        cipher=cipher,
        moderator=moderator,
    )

    with tab_inicio:
        _render_home_summary(current_session)
    with tab_imagenes:
        render_images_view(
            session=current_session,
            image_service=image_service,
            collab_service=collab_service,
        )
    with tab_textos:
        render_texts_view(
            session=current_session,
            text_service=text_service,
            collab_service=collab_service,
        )
    with tab_colab:
        render_collab_view(
            session=current_session,
            collab_service=collab_service,
            image_service=image_service,
            text_service=text_service,
        )
    with tab_etica:
        render_ethics_view(settings=settings, cipher=cipher, moderator=moderator)


if __name__ == "__main__":
    main()
