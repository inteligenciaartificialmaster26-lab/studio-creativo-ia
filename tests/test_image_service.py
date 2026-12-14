"""Pruebas unitarias para ImageService y construcción de prompts (Fase 2)."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from src.config.settings import IMAGE_STYLES, Settings
from src.services.auth_service import PermissionDeniedError
from src.services.image_service import ImageGenerationError, ImageService, build_styled_prompt
from src.services.supabase_client import AuthSession


def _make_settings(stability_key: str = "sk-test-stability") -> Settings:
    return Settings(
        supabase_url="https://ejemplo.supabase.co",
        supabase_key="anon-key",
        supabase_bucket="studio-images",
        anthropic_api_key="",
        anthropic_model="claude-sonnet-4-20250514",
        stability_api_key=stability_key,
        stability_api_url="https://api.stability.ai/v2beta/stable-image/generate/core",
        app_encryption_key="",
    )


class _FakeStorageBucket:
    def __init__(self, download_bytes: bytes = b"PNGDATA", upload_error=None):
        self.uploaded = None
        self._download_bytes = download_bytes
        self._upload_error = upload_error

    def upload(self, path, file, file_options=None):
        if self._upload_error:
            raise self._upload_error
        self.uploaded = {"path": path, "file": file, "file_options": file_options}
        return {"path": path}

    def download(self, _path):
        return self._download_bytes


class _FakeStorage:
    def __init__(self, bucket):
        self._bucket = bucket
        self.last_bucket_name = None

    def from_(self, bucket_name):
        self.last_bucket_name = bucket_name
        return self._bucket


class _FakeTableQuery:
    def __init__(self, rows=None):
        self._rows = rows or []
        self.inserted_payload = None

    def insert(self, payload):
        self.inserted_payload = payload
        self._rows = [payload]
        return self

    def select(self, *_args, **_kwargs):
        return self

    def order(self, *_args, **_kwargs):
        return self

    def eq(self, *_args, **_kwargs):
        return self

    def execute(self):
        return SimpleNamespace(data=self._rows)


class _FakeSupabaseClient:
    def __init__(self, bucket=None, image_rows=None, profile_rows=None):
        self.storage = _FakeStorage(bucket or _FakeStorageBucket())
        self.images_table = _FakeTableQuery(image_rows or [])
        self.profiles_table = _FakeTableQuery(profile_rows or [])

    def table(self, name):
        if name == "images":
            return self.images_table
        return self.profiles_table


class ImageServiceTests(unittest.TestCase):
    """Pruebas unitarias de generación, almacenamiento y descarga de imágenes."""

    def test_build_styled_prompt_appends_selected_style(self):
        styled = build_styled_prompt("Botella minimalista sobre mármol", "Anime")
        self.assertIn("Botella minimalista sobre mármol", styled)
        self.assertIn(IMAGE_STYLES["Anime"], styled)

    def test_build_styled_prompt_rejects_empty_or_invalid_style(self):
        with self.assertRaises(ImageGenerationError):
            build_styled_prompt("   ", "Anime")
        with self.assertRaises(ImageGenerationError):
            build_styled_prompt("Reloj de lujo", "EstiloInexistente")

    def test_generate_and_save_requires_disenador_role(self):
        client = _FakeSupabaseClient()
        service = ImageService(client, _make_settings(), http_post=lambda *a, **kw: None)

        redactor = AuthSession(user_id="u1", email="r@ag.com", full_name="Redactor", role="Redactor")
        with self.assertRaises(PermissionDeniedError):
            service.generate_and_save(redactor, "Título", "Un café", "Realismo fotográfico")

        verificador = AuthSession(
            user_id="u2", email="v@ag.com", full_name="Verificador", role="Verificador"
        )
        with self.assertRaises(PermissionDeniedError):
            service.generate_and_save(verificador, "Título", "Un café", "Realismo fotográfico")

    def test_generate_and_save_calls_api_uploads_storage_and_inserts_db(self):
        captured_request = {}

        def _fake_post(url, headers=None, files=None, data=None, timeout=None):
            captured_request["url"] = url
            captured_request["headers"] = headers
            captured_request["data"] = data
            return SimpleNamespace(status_code=200, content=b"\x89PNG\r\nFAKE")

        bucket = _FakeStorageBucket()
        client = _FakeSupabaseClient(bucket=bucket)
        service = ImageService(client, _make_settings(), http_post=_fake_post)
        designer = AuthSession(
            user_id="user-dis-1",
            email="dis@agencia.com",
            full_name="Sofía Diseño",
            role="Diseñador",
        )

        record, img_bytes = service.generate_and_save(
            session=designer,
            title="Campaña Otoño",
            prompt="Zapatilla deportiva flotando",
            style="Pintura al óleo",
            aspect_ratio="16:9",
        )

        self.assertEqual(img_bytes, b"\x89PNG\r\nFAKE")
        self.assertEqual(captured_request["headers"]["Authorization"], "Bearer sk-test-stability")
        self.assertEqual(captured_request["data"]["aspect_ratio"], "16:9")
        self.assertIn(IMAGE_STYLES["Pintura al óleo"], captured_request["data"]["prompt"])
        self.assertEqual(client.storage.last_bucket_name, "studio-images")
        self.assertTrue(bucket.uploaded["path"].startswith("user-dis-1/"))
        self.assertEqual(record.status, "borrador")
        self.assertEqual(record.style, "Pintura al óleo")

    def test_stability_http_errors_translate_to_spanish(self):
        def _fake_401(*_args, **_kwargs):
            return SimpleNamespace(status_code=401, text="Unauthorized", json=lambda: {})

        service = ImageService(_FakeSupabaseClient(), _make_settings(), http_post=_fake_401)
        with self.assertRaises(ImageGenerationError) as ctx:
            service.generate_image_bytes("Un gato publicitario", "Anime")
        self.assertIn("STABILITY_API_KEY", str(ctx.exception))

        def _fake_429(*_args, **_kwargs):
            return SimpleNamespace(status_code=429, text="Too Many Requests", json=lambda: {})

        service_429 = ImageService(_FakeSupabaseClient(), _make_settings(), http_post=_fake_429)
        with self.assertRaises(ImageGenerationError) as ctx_429:
            service_429.generate_image_bytes("Un gato publicitario", "Anime")
        self.assertIn("Límite de peticiones", str(ctx_429.exception))

    def test_list_images_and_download_bytes(self):
        rows = [
            {
                "id": "img-1",
                "author_id": "u-1",
                "title": "Banner Principal",
                "style": "Ilustración digital",
                "prompt_enc": "Paisaje futurista",
                "full_prompt_enc": "Paisaje futurista, digital illustration...",
                "storage_path": "u-1/img-1.png",
                "status": "borrador",
                "moderation_status": "aprobado",
                "created_at": "2026-12-12T10:00:00Z",
            }
        ]
        profiles = [{"id": "u-1", "full_name": "Elena Diseñadora", "email": "elena@ag.com"}]
        client = _FakeSupabaseClient(
            bucket=_FakeStorageBucket(download_bytes=b"BYTES_PNG"),
            image_rows=rows,
            profile_rows=profiles,
        )
        service = ImageService(client, _make_settings(), http_post=lambda *a, **kw: None)

        items = service.list_images()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].author_name, "Elena Diseñadora")
        self.assertEqual(service.download_image_bytes(items[0].storage_path), b"BYTES_PNG")


if __name__ == "__main__":
    unittest.main()
