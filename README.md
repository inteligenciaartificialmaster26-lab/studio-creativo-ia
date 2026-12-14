# Studio Creativo IA

Aplicación web colaborativa para agencias de marketing y publicidad desarrollada con **Python + Streamlit**, **Supabase** (Auth, PostgreSQL y Storage), **Claude (Anthropic)** y **Stable Diffusion (Stability AI)**.

## Funcionalidades principales
1. **Generación de imágenes (Stability AI)**: *prompt* detallado, selector de estilos (*Realismo fotográfico*, *Ilustración digital*, *Pintura al óleo*, *Anime*, *Minimalista publicitario*, *Arte 3D / CGI*) añadido automáticamente al *prompt*, formato configurable, galería compartida con vista previa y descarga PNG.
2. **Edición editorial con Claude (Anthropic)**: resumir, expandir ideas, corregir gramática y estilo, generar variaciones, edición manual, historial inmutable de versiones, comparación (*diff*) y botón para revertir a cualquier versión previa.
3. **Colaboración y roles**: trabajo simultáneo sobre Supabase, comentarios/notas en cada imagen y texto, y flujo de verificación (`borrador` → `en_revision` → `aprobado` / `rechazado`) con trazabilidad en `approval_logs`.
4. **Ética y seguridad**:
   - **En tránsito**: exigencia de HTTPS/TLS en las conexiones hacia Supabase y Stability AI (y SDK oficial HTTPS de Anthropic).
   - **En reposo**: cifrado simétrico Fernet (`APP_ENCRYPTION_KEY`) para *prompts*, textos, versiones, comentarios y notas antes de persistir en PostgreSQL.
   - **Moderación**: filtrado de *prompts*, textos generados y firmas binarias de imágenes antes de mostrarse al usuario.
   - **Políticas de uso ético**: sección dedicada sobre mitigación de sesgos, derechos de autor y transparencia de IA.

## Roles disponibles en la agencia
1. **Diseñador**: genera imágenes, previsualiza/descarga, comenta y envía piezas visuales a revisión.
2. **Redactor**: crea y edita textos con Claude, consulta el historial (*diff*), revierte versiones, comenta y envía textos a revisión.
3. **Verificador**: revisa piezas en espera (`en_revision`), aprueba o rechaza activos con observaciones y comenta.

## Requisitos previos
- Python 3.9 o superior.
- Un proyecto activo en [Supabase](https://supabase.com/).
- Claves de API de [Anthropic](https://console.anthropic.com/) y [Stability AI](https://platform.stability.ai/).

## Instalación y configuración

1. **Crear y activar entorno virtual**
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. **Configurar variables de entorno**
   Copia `.env.example` como `.env` y completa tus credenciales:
   ```bash
   cp .env.example .env
   ```
   Genera la clave de cifrado en reposo `APP_ENCRYPTION_KEY`:
   ```bash
   python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```
   *(El archivo `.gitignore` excluye `.env`, `.venv/` y archivos temporales del control de versiones.)*

3. **Inicializar la base de datos en Supabase**
   - Abre el **SQL Editor** de tu proyecto en Supabase.
   - Copia y ejecuta el contenido completo de [`supabase/schema.sql`](supabase/schema.sql).
   - Esto crea las tablas `profiles`, `images`, `texts`, `text_versions`, `comments`, `approval_logs`, el trigger de creación automática de perfiles, las políticas RLS y el bucket privado `studio-images`.

4. **Ejecutar la aplicación**
   ```bash
   streamlit run app.py
   ```

## Pruebas automatizadas

Con `unittest` (incluido en Python):
```bash
python3 -m unittest discover -s tests -v
```

O con `pytest` (si está instalado en tu `.venv`):
```bash
pytest -v
```

## Estado de las fases
- [x] **Fase 1**: Base del proyecto, configuración segura, esquema Supabase y autenticación por roles (`Diseñador`, `Redactor`, `Verificador`).
- [x] **Fase 2**: Generación de imágenes con Stability AI, selector de estilos y galería con descarga.
- [x] **Fase 3**: Edición de texto con Claude, historial de versiones, comparación (*diff*) y reversión.
- [x] **Fase 4**: Colaboración, comentarios en imágenes/textos y flujo de verificación/aprobación.
- [x] **Fase 5**: Cifrado en reposo/tránsito, moderación de *prompts*/resultados y página de políticas éticas.
