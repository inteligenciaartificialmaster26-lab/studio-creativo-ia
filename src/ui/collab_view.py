"""Vista de colaboración, comentarios y flujo de verificación por roles."""

from __future__ import annotations

import streamlit as st

from src.config.settings import ASSET_STATUSES
from src.services.auth_service import PermissionDeniedError, has_permission
from src.services.collab_service import CollabService, CollaborationError
from src.services.image_service import ImageGenerationError, ImageService
from src.services.supabase_client import AuthSession
from src.services.text_service import TextService, TextServiceError
from src.ui.components import show_friendly_error


_STATUS_LABELS = {
    "borrador": "📝 Borrador",
    "en_revision": "🕒 En revisión",
    "aprobado": "✅ Aprobado",
    "rechazado": "❌ Rechazado",
}


def render_asset_collaboration_panel(
    session: AuthSession,
    collab_service: CollabService,
    target_type: str,
    target_id: str,
    current_status: str,
    key_prefix: str,
) -> None:
    """Panel reutilizable de comentarios, envío a revisión y verificación para una pieza."""
    st.markdown(f"**Estado actual:** {_STATUS_LABELS.get(current_status, current_status)}")

    can_submit = (
        (target_type == "image" and has_permission(session.role, "submit_image_review"))
        or (target_type == "text" and has_permission(session.role, "submit_text_review"))
    )
    can_verify = has_permission(session.role, "verify_asset")

    # 1. Controles de transición de estado según rol
    if can_submit and current_status in ("borrador", "rechazado"):
        with st.form(f"submit_review_form_{key_prefix}", clear_on_submit=True):
            submit_note = st.text_input(
                "Nota para el Verificador (opcional)",
                placeholder="Lista para revisión de campaña",
                key=f"sub_note_{key_prefix}",
            )
            if st.form_submit_button("📤 Enviar a verificación", use_container_width=True):
                try:
                    collab_service.submit_for_review(
                        session=session,
                        target_type=target_type,
                        target_id=target_id,
                        note=submit_note,
                    )
                    st.success("Pieza enviada a revisión.")
                    st.rerun()
                except (CollaborationError, PermissionDeniedError) as exc:
                    show_friendly_error(str(exc))

    if can_verify and current_status == "en_revision":
        with st.container(border=True):
            st.markdown("**Acción de Verificador**")
            review_note = st.text_input(
                "Observaciones / motivo (obligatorio si rechazas)",
                placeholder="Cumple con guía de marca / Ajustar contraste en titular...",
                key=f"rev_note_{key_prefix}",
            )
            col_ok, col_ko = st.columns(2)
            with col_ok:
                if st.button("✅ Aprobar", key=f"approve_{key_prefix}", use_container_width=True):
                    try:
                        collab_service.review_asset(
                            session=session,
                            target_type=target_type,
                            target_id=target_id,
                            decision="aprobado",
                            note=review_note,
                        )
                        st.success("Pieza aprobada.")
                        st.rerun()
                    except (CollaborationError, PermissionDeniedError) as exc:
                        show_friendly_error(str(exc))
            with col_ko:
                if st.button("❌ Rechazar", key=f"reject_{key_prefix}", use_container_width=True):
                    try:
                        collab_service.review_asset(
                            session=session,
                            target_type=target_type,
                            target_id=target_id,
                            decision="rechazado",
                            note=review_note,
                        )
                        st.warning("Pieza marcada como rechazada.")
                        st.rerun()
                    except (CollaborationError, PermissionDeniedError) as exc:
                        show_friendly_error(str(exc))

    # 2. Comentarios del equipo sobre la pieza
    st.markdown("**Comentarios del equipo**")
    try:
        comments = collab_service.list_comments(target_type, target_id)
        if not comments:
            st.caption("Aún no hay comentarios en esta pieza.")
        else:
            for item in comments:
                author = item.author_name or "Usuario"
                role_tag = f" ({item.author_role})" if item.author_role else ""
                st.markdown(f"- **{author}{role_tag}:** {item.body}")
    except CollaborationError as exc:
        show_friendly_error(str(exc))

    with st.form(f"comment_form_{key_prefix}", clear_on_submit=True):
        comment_body = st.text_input(
            "Añadir nota o comentario",
            placeholder="Escribe una sugerencia o feedback para el equipo...",
            key=f"cbody_{key_prefix}",
        )
        if st.form_submit_button("💬 Publicar comentario", use_container_width=True):
            try:
                collab_service.add_comment(
                    session=session,
                    target_type=target_type,
                    target_id=target_id,
                    body=comment_body,
                )
                st.success("Comentario publicado.")
                st.rerun()
            except (CollaborationError, PermissionDeniedError) as exc:
                show_friendly_error(str(exc))

    # 3. Historial de verificación / cambios de estado
    try:
        logs = collab_service.get_approval_history(target_type, target_id)
        if logs:
            with st.expander(f"Historial de verificación ({len(logs)})", expanded=False):
                for entry in reversed(logs):
                    who = entry.reviewer_name or "Usuario"
                    role_tag = f" ({entry.reviewer_role})" if entry.reviewer_role else ""
                    st.markdown(
                        f"- `{entry.from_status}` → `{entry.to_status}` por **{who}{role_tag}**"
                        + (f": *{entry.note}*" if entry.note else "")
                    )
    except CollaborationError as exc:
        show_friendly_error(str(exc))


def render_collab_view(
    session: AuthSession,
    collab_service: CollabService,
    image_service: ImageService,
    text_service: TextService,
) -> None:
    """Renderiza el tablero central de colaboración, revisión y aprobación."""
    col_head, col_refresh = st.columns([4, 1])
    with col_head:
        st.subheader("Centro de colaboración y verificación")
        st.caption(
            "Coordina al Diseñador, Redactor y Verificador en tiempo real mediante Supabase."
        )
    with col_refresh:
        st.write("")
        if st.button("🔄 Sincronizar", use_container_width=True, key="collab_sync_btn"):
            st.rerun()

    try:
        images = image_service.list_images()
        texts = text_service.list_texts()
    except (ImageGenerationError, TextServiceError) as exc:
        show_friendly_error(str(exc))
        return

    all_statuses = [img.status for img in images] + [txt.status for txt in texts]
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Borradores", all_statuses.count("borrador"))
    m2.metric("En revisión", all_statuses.count("en_revision"))
    m3.metric("Aprobados", all_statuses.count("aprobado"))
    m4.metric("Rechazados", all_statuses.count("rechazado"))

    st.divider()

    col_f1, col_f2 = st.columns(2)
    with col_f1:
        kind_choice = st.radio(
            "Tipo de activo",
            options=["Imágenes", "Textos"],
            horizontal=True,
            key="collab_kind_radio",
        )
    with col_f2:
        default_status_idx = 2 if session.role == "Verificador" else 0
        status_filter = st.selectbox(
            "Filtrar por estado",
            options=["Todos"] + list(ASSET_STATUSES),
            index=default_status_idx,
            key="collab_status_filter",
        )

    if kind_choice == "Imágenes":
        filtered = [
            img for img in images if status_filter == "Todos" or img.status == status_filter
        ]
        if not filtered:
            st.info("No hay imágenes con el estado seleccionado.")
            return

        selected_img_id = st.selectbox(
            "Selecciona una imagen para revisar o comentar",
            options=[img.id for img in filtered],
            format_func=lambda iid: next(
                f"{x.title} [{x.status}] — {x.style}" for x in filtered if x.id == iid
            ),
            key="collab_img_select",
        )
        selected_img = next(img for img in filtered if img.id == selected_img_id)

        col_prev, col_panel = st.columns([1, 1])
        with col_prev:
            st.markdown(f"#### {selected_img.title}")
            st.caption(
                f"Estilo: **{selected_img.style}**"
                + (f" | Autor: {selected_img.author_name}" if selected_img.author_name else "")
            )
            try:
                img_bytes = image_service.download_image_bytes(selected_img.storage_path)
                st.image(img_bytes, use_container_width=True)
            except ImageGenerationError as exc:
                show_friendly_error(str(exc))
        with col_panel:
            render_asset_collaboration_panel(
                session=session,
                collab_service=collab_service,
                target_type="image",
                target_id=selected_img.id,
                current_status=selected_img.status,
                key_prefix=f"center_img_{selected_img.id}",
            )
    else:
        filtered_texts = [
            txt for txt in texts if status_filter == "Todos" or txt.status == status_filter
        ]
        if not filtered_texts:
            st.info("No hay textos con el estado seleccionado.")
            return

        selected_txt_id = st.selectbox(
            "Selecciona una pieza textual para revisar o comentar",
            options=[txt.id for txt in filtered_texts],
            format_func=lambda tid: next(
                f"{x.title} [{x.status}]" for x in filtered_texts if x.id == tid
            ),
            key="collab_txt_select",
        )
        selected_txt = next(txt for txt in filtered_texts if txt.id == selected_txt_id)

        col_prev, col_panel = st.columns([1, 1])
        with col_prev:
            st.markdown(f"#### {selected_txt.title}")
            if selected_txt.author_name:
                st.caption(f"Autor: {selected_txt.author_name}")
            try:
                cur_ver = text_service.get_current_version(selected_txt.id)
                if cur_ver is not None:
                    st.caption(f"Versión actual: v{cur_ver.version_number} ({cur_ver.operation})")
                    st.text_area(
                        "Contenido vigente",
                        value=cur_ver.content,
                        height=260,
                        disabled=True,
                        key=f"collab_txt_preview_{selected_txt.id}",
                    )
                else:
                    st.info("Sin contenido registrado.")
            except TextServiceError as exc:
                show_friendly_error(str(exc))
        with col_panel:
            render_asset_collaboration_panel(
                session=session,
                collab_service=collab_service,
                target_type="text",
                target_id=selected_txt.id,
                current_status=selected_txt.status,
                key_prefix=f"center_txt_{selected_txt.id}",
            )
