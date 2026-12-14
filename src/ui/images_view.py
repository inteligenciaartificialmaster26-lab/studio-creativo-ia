"""Vista de generación de imágenes y galería visual en Studio Creativo IA."""

from __future__ import annotations

from typing import Optional

import streamlit as st

from src.config.settings import ASSET_STATUSES, IMAGE_STYLES
from src.services.auth_service import PermissionDeniedError, has_permission
from src.services.collab_service import CollabService
from src.services.image_service import (
    VALID_ASPECT_RATIOS,
    ImageGenerationError,
    ImageService,
    build_styled_prompt,
)
from src.services.supabase_client import AuthSession
from src.ui.collab_view import render_asset_collaboration_panel
from src.ui.components import show_friendly_error


_STATUS_LABELS = {
    "borrador": "📝 Borrador",
    "en_revision": "🕒 En revisión",
    "aprobado": "✅ Aprobado",
    "rechazado": "❌ Rechazado",
}


def render_images_view(
    session: AuthSession,
    image_service: ImageService,
    collab_service: Optional[CollabService] = None,
) -> None:
    """Renderiza el generador de imágenes (para Diseñador) y la galería compartida."""
    st.subheader("Estudio visual (Stable Diffusion)")

    can_generate = has_permission(session.role, "generate_image")
    if can_generate:
        with st.expander("✨ Generar nueva imagen publicitaria", expanded=True):
            with st.form("image_generation_form", clear_on_submit=False):
                title = st.text_input(
                    "Título de la pieza",
                    placeholder="Campaña Verano - Botella ecológica en playa",
                )
                prompt = st.text_area(
                    "Prompt detallado",
                    placeholder=(
                        "Describe sujeto, iluminación, composición, paleta de colores y ambiente..."
                    ),
                    height=110,
                )

                col_style, col_ratio = st.columns(2)
                with col_style:
                    style = st.selectbox(
                        "Estilo artístico (se añade al prompt)",
                        options=list(IMAGE_STYLES.keys()),
                    )
                with col_ratio:
                    aspect_ratio = st.selectbox(
                        "Formato / Relación de aspecto",
                        options=list(VALID_ASPECT_RATIOS),
                    )

                negative_prompt = st.text_input(
                    "Elementos a evitar (prompt negativo opcional)",
                    placeholder="texto borroso, marcas de agua, baja calidad",
                )

                if prompt.strip():
                    st.caption(
                        f"**Prompt final que se enviará:** `{build_styled_prompt(prompt, style)}`"
                    )

                submitted = st.form_submit_button("Generar imagen", use_container_width=True)

            if submitted:
                with st.spinner("Generando imagen con Stability AI y guardando en la nube..."):
                    try:
                        record, image_bytes = image_service.generate_and_save(
                            session=session,
                            title=title,
                            prompt=prompt,
                            style=style,
                            aspect_ratio=aspect_ratio,
                            negative_prompt=negative_prompt,
                        )
                        st.success(f"Imagen **'{record.title}'** generada y guardada en la galería.")
                        st.image(image_bytes, caption=f"{record.title} ({record.style})", width=420)
                        st.download_button(
                            label="Descargar imagen recién generada (PNG)",
                            data=image_bytes,
                            file_name=f"{record.id}.png",
                            mime="image/png",
                            key=f"dl_new_{record.id}",
                        )
                    except (ImageGenerationError, PermissionDeniedError) as exc:
                        show_friendly_error(str(exc))
                    except Exception as exc:  # pragma: no cover
                        show_friendly_error(
                            "Error inesperado al generar la imagen.",
                            str(exc),
                        )
    else:
        st.info(
            f"Tu rol es **{session.role}**. Solo el rol **Diseñador** puede generar nuevas imágenes; "
            "puedes explorar la galería y descargar piezas."
        )

    st.divider()
    st.subheader("Galería de la agencia")

    col_f1, col_f2, col_f3 = st.columns([2, 2, 1])
    with col_f1:
        style_filter = st.selectbox(
            "Filtrar por estilo",
            options=["Todos"] + list(IMAGE_STYLES.keys()),
            key="gallery_style_filter",
        )
    with col_f2:
        status_filter = st.selectbox(
            "Filtrar por estado",
            options=["Todos"] + list(ASSET_STATUSES),
            key="gallery_status_filter",
        )
    with col_f3:
        st.write("")
        st.write("")
        st.button("Actualizar galería", use_container_width=True)

    try:
        records = image_service.list_images(
            style_filter=style_filter,
            status_filter=status_filter,
        )
    except ImageGenerationError as exc:
        show_friendly_error(str(exc))
        return

    if not records:
        st.info("Aún no hay imágenes que coincidan con los filtros seleccionados.")
        return

    cols = st.columns(2)
    for idx, item in enumerate(records):
        with cols[idx % 2]:
            with st.container(border=True):
                st.markdown(f"#### {item.title}")
                status_text = _STATUS_LABELS.get(item.status, item.status)
                st.caption(
                    f"Estilo: **{item.style}** | Estado: **{status_text}**"
                    + (f" | Autor: {item.author_name}" if item.author_name else "")
                )

                try:
                    img_bytes = image_service.download_image_bytes(item.storage_path)
                    st.image(img_bytes, use_container_width=True)
                    st.download_button(
                        label="⬇️ Descargar PNG",
                        data=img_bytes,
                        file_name=f"{item.title.lower().replace(' ', '_')}_{item.id[:8]}.png",
                        mime="image/png",
                        key=f"dl_{item.id}",
                        use_container_width=True,
                    )
                except ImageGenerationError as exc:
                    show_friendly_error(str(exc))

                with st.expander("Ver detalles del prompt"):
                    st.markdown(f"**Prompt base:** {item.prompt}")
                    st.markdown(f"**Prompt con estilo:** `{item.full_prompt}`")

                if collab_service is not None:
                    with st.expander("💬 Comentarios y verificación", expanded=False):
                        render_asset_collaboration_panel(
                            session=session,
                            collab_service=collab_service,
                            target_type="image",
                            target_id=item.id,
                            current_status=item.status,
                            key_prefix=f"gal_img_{item.id}",
                        )
