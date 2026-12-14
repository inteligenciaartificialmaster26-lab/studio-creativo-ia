"""Vista de edición de contenido con Claude, historial de versiones, diff y reversión."""

from __future__ import annotations

from typing import Optional

import streamlit as st

from src.services.auth_service import PermissionDeniedError, has_permission
from src.services.collab_service import CollabService
from src.services.supabase_client import AuthSession
from src.services.text_service import (
    CLAUDE_OPERATIONS,
    TextService,
    TextServiceError,
    compute_text_diff,
)
from src.ui.collab_view import render_asset_collaboration_panel
from src.ui.components import show_friendly_error


def render_texts_view(
    session: AuthSession,
    text_service: TextService,
    collab_service: Optional[CollabService] = None,
) -> None:
    """Renderiza el taller editorial con Claude, comparación diff y reversión."""
    st.subheader("Taller editorial con Claude (Anthropic)")

    can_edit = has_permission(session.role, "edit_text")
    if can_edit:
        with st.expander("✍️ Crear nueva pieza de texto", expanded=False):
            with st.form("create_text_form", clear_on_submit=True):
                new_title = st.text_input(
                    "Título de la pieza",
                    placeholder="Copy lanzamiento campaña primavera",
                )
                new_content = st.text_area(
                    "Borrador inicial",
                    placeholder="Escribe aquí la idea base o el copy inicial de la campaña...",
                    height=130,
                )
                created = st.form_submit_button("Guardar borrador inicial", use_container_width=True)

            if created:
                try:
                    record, version = text_service.create_text(
                        session=session,
                        title=new_title,
                        initial_content=new_content,
                    )
                    st.success(
                        f"Pieza **'{record.title}'** creada (versión v{version.version_number})."
                    )
                    st.session_state["selected_text_id"] = record.id
                    st.rerun()
                except (TextServiceError, PermissionDeniedError) as exc:
                    show_friendly_error(str(exc))
    else:
        st.info(
            f"Tu rol es **{session.role}**. Solo el rol **Redactor** puede crear o editar textos "
            "con Claude y revertir versiones; puedes consultar el contenido y el historial."
        )

    try:
        texts = text_service.list_texts()
    except TextServiceError as exc:
        show_friendly_error(str(exc))
        return

    if not texts:
        st.info("No hay piezas textuales creadas todavía.")
        return

    options_map = {t.id: f"{t.title} [{t.status}]" for t in texts}
    default_id = st.session_state.get("selected_text_id")
    option_ids = list(options_map.keys())
    default_idx = option_ids.index(default_id) if default_id in option_ids else 0

    selected_id = st.selectbox(
        "Selecciona una pieza textual",
        options=option_ids,
        index=default_idx,
        format_func=lambda tid: options_map[tid],
    )
    st.session_state["selected_text_id"] = selected_id
    selected_text = next(t for t in texts if t.id == selected_id)

    try:
        versions = text_service.get_versions(selected_id)
    except TextServiceError as exc:
        show_friendly_error(str(exc))
        return

    if not versions:
        st.warning("Esta pieza aún no tiene versiones registradas.")
        return

    current_version = next(
        (v for v in versions if v.id == selected_text.current_version_id),
        versions[-1],
    )

    st.markdown(
        f"**Pieza:** {selected_text.title} | **Estado:** `{selected_text.status}` | "
        f"**Versión actual:** `v{current_version.version_number}` ({current_version.operation})"
    )

    col_editor, col_claude = st.columns([3, 2])
    with col_editor:
        st.markdown("#### Contenido actual")
        edited_area = st.text_area(
            "Texto de la versión actual",
            value=current_version.content,
            height=240,
            disabled=not can_edit,
            key=f"text_editor_{selected_id}_{current_version.id}",
        )
        if can_edit and st.button("Guardar cambios manuales como nueva versión", use_container_width=True):
            try:
                saved = text_service.save_manual_version(
                    session=session,
                    text_id=selected_id,
                    new_content=edited_area,
                )
                st.success(f"Guardada versión **v{saved.version_number}**.")
                st.rerun()
            except (TextServiceError, PermissionDeniedError) as exc:
                show_friendly_error(str(exc))

    with col_claude:
        st.markdown("#### Acciones editoriales con Claude")
        extra_instruction = st.text_input(
            "Indicaciones adicionales (opcional)",
            placeholder="Ej.: público joven, formato LinkedIn, máximo 80 palabras",
            disabled=not can_edit,
            key=f"claude_instr_{selected_id}",
        )

        for op_key, op_meta in CLAUDE_OPERATIONS.items():
            if st.button(
                f"✨ {op_meta['label']}",
                disabled=not can_edit,
                use_container_width=True,
                key=f"btn_{op_key}_{selected_id}",
            ):
                with st.spinner(f"Aplicando '{op_meta['label']}' con Claude..."):
                    try:
                        new_ver = text_service.apply_claude_edit(
                            session=session,
                            text_id=selected_id,
                            operation=op_key,
                            source_content=edited_area,
                            extra_instruction=extra_instruction,
                        )
                        st.success(f"Generada versión **v{new_ver.version_number}** ({new_ver.operation}).")
                        st.rerun()
                    except (TextServiceError, PermissionDeniedError) as exc:
                        show_friendly_error(str(exc))

    st.divider()
    st.markdown("### Historial de versiones, comparación (diff) y reversión")

    ver_labels = {
        v.id: f"v{v.version_number} — {v.operation}"
        + (f" ({v.author_name})" if v.author_name else "")
        for v in versions
    }

    if len(versions) >= 2:
        col_a, col_b = st.columns(2)
        with col_a:
            ver_a_id = st.selectbox(
                "Comparar desde (Versión A)",
                options=[v.id for v in versions],
                index=max(0, len(versions) - 2),
                format_func=lambda vid: ver_labels[vid],
                key=f"diff_a_{selected_id}",
            )
        with col_b:
            ver_b_id = st.selectbox(
                "Comparar contra (Versión B)",
                options=[v.id for v in versions],
                index=len(versions) - 1,
                format_func=lambda vid: ver_labels[vid],
                key=f"diff_b_{selected_id}",
            )

        ver_a = next(v for v in versions if v.id == ver_a_id)
        ver_b = next(v for v in versions if v.id == ver_b_id)
        diff_output = compute_text_diff(
            ver_a.content,
            ver_b.content,
            old_label=f"v{ver_a.version_number}",
            new_label=f"v{ver_b.version_number}",
        )
        st.code(diff_output, language="diff")
    else:
        st.info("Genera al menos una segunda versión para visualizar la comparación (diff).")

    for ver in reversed(versions):
        is_current = ver.id == current_version.id
        header = f"v{ver.version_number} — {ver.operation}" + (" (Actual)" if is_current else "")
        with st.expander(header, expanded=False):
            if ver.instruction:
                st.caption(f"Indicación: {ver.instruction}")
            st.write(ver.content)
            if can_edit and not is_current:
                if st.button(
                    f"↩️ Revertir a v{ver.version_number}",
                    key=f"revert_{ver.id}",
                ):
                    try:
                        reverted = text_service.revert_to_version(
                            session=session,
                            text_id=selected_id,
                            target_version_id=ver.id,
                        )
                        st.success(
                            f"Texto revertido a v{ver.version_number} "
                            f"(registrado como **v{reverted.version_number}**)."
                        )
                        st.rerun()
                    except (TextServiceError, PermissionDeniedError) as exc:
                        show_friendly_error(str(exc))

    if collab_service is not None:
        st.divider()
        st.markdown("### Colaboración y envío a verificación")
        render_asset_collaboration_panel(
            session=session,
            collab_service=collab_service,
            target_type="text",
            target_id=selected_text.id,
            current_status=selected_text.status,
            key_prefix=f"txt_view_{selected_text.id}",
        )
