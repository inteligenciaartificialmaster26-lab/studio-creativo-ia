"""Vista de inicio de sesión y registro de usuarios en Studio Creativo IA."""

from __future__ import annotations

from typing import Callable

import streamlit as st

from src.config.settings import ROLE_DESCRIPTIONS, VALID_ROLES
from src.services.auth_service import AuthError, AuthService
from src.services.supabase_client import AuthSession
from src.ui.components import show_friendly_error


def render_login_view(
    auth_service: AuthService,
    on_authenticated: Callable[[AuthSession], None],
) -> None:
    """Renderiza las pestañas de inicio de sesión y registro con selector de rol."""
    col_left, col_center, col_right = st.columns([1, 2, 1])
    with col_center:
        st.subheader("Acceso a la agencia")
        tab_login, tab_register = st.tabs(["Iniciar sesión", "Crear cuenta"])

        with tab_login:
            with st.form("login_form", clear_on_submit=False):
                email = st.text_input("Correo electrónico", placeholder="nombre@agencia.com")
                password = st.text_input("Contraseña", type="password")
                submitted = st.form_submit_button("Entrar", use_container_width=True)

            if submitted:
                try:
                    session = auth_service.login(email=email, password=password)
                    on_authenticated(session)
                except AuthError as exc:
                    show_friendly_error(str(exc))
                except Exception as exc:  # pragma: no cover - defensa ante fallos inesperados
                    show_friendly_error(
                        "Ocurrió un error inesperado al iniciar sesión.",
                        str(exc),
                    )

        with tab_register:
            with st.form("register_form", clear_on_submit=False):
                full_name = st.text_input("Nombre completo", placeholder="Laura García")
                reg_email = st.text_input("Correo corporativo", placeholder="laura@agencia.com")
                reg_password = st.text_input(
                    "Contraseña (mínimo 8 caracteres)",
                    type="password",
                )
                role = st.selectbox(
                    "Rol en la agencia",
                    options=list(VALID_ROLES),
                    help="Define los permisos iniciales dentro del flujo colaborativo.",
                )
                st.caption(f"Permisos del rol seleccionado: {ROLE_DESCRIPTIONS[role]}")
                reg_submitted = st.form_submit_button("Registrarme", use_container_width=True)

            if reg_submitted:
                try:
                    result = auth_service.register(
                        email=reg_email,
                        password=reg_password,
                        full_name=full_name,
                        role=role,
                    )
                    if result.session is not None:
                        st.success(result.message)
                        on_authenticated(result.session)
                    else:
                        st.info(result.message)
                except AuthError as exc:
                    show_friendly_error(str(exc))
                except Exception as exc:  # pragma: no cover
                    show_friendly_error(
                        "No se pudo completar el registro.",
                        str(exc),
                    )
