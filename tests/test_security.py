"""Pruebas unitarias para seguridad, cifrado en reposo/tránsito y moderación (Fase 5)."""

from __future__ import annotations

import base64
import unittest
from types import SimpleNamespace

from src.config.settings import Settings
from src.security.encryption import ContentCipher, EncryptionError, enforce_https_url
from src.security.moderation import ContentModerator
from src.services.collab_service import CollabService
from src.services.image_service import ImageGenerationError, ImageService
from src.services.supabase_client import AuthSession
from src.services.text_service import TextService, TextServiceError


class _MockFernetBackend:
    """Backend determinista compatible con la interfaz de Fernet para pruebas sin dependencias."""

    def encrypt(self, data: bytes) -> bytes:
        return base64.urlsafe_b64encode(data[::-1])

    def decrypt(self, token: bytes) -> bytes:
        return base64.urlsafe_b64decode(token)[::-1]


class _InMemoryTable:
    def __init__(self, rows=None):
        self.rows = list(rows or [])
        self._op = None
        self._filters = []

    def insert(self, payload):
        row = dict(payload)
        row.setdefault("created_at", "2026-12-12T18:00:00Z")
        row.setdefault("updated_at", "2026-12-12T18:00:00Z")
        self.rows.append(row)
        self._op = ("insert", row)
        return self

    def select(self, *_args):
        self._op = ("select", None)
        self._filters = []
        return self

    def update(self, payload):
        self._op = ("update", dict(payload))
        self._filters = []
        return self

    def eq(self, col, val):
        self._filters.append((col, val))
        return self

    def order(self, *_args, **_kwargs):
        return self

    def limit(self, *_args):
        return self

    def execute(self):
        kind, payload = self._op
        if kind == "insert":
            return SimpleNamespace(data=[payload])
        matched = [
            r for r in self.rows if all(r.get(col) == val for col, val in self._filters)
        ]
        if kind == "update":
            for r in matched:
                r.update(payload)
        return SimpleNamespace(data=matched)


class _FakeStorageBucket:
    def upload(self, path, file, file_options=None):
        return {"path": path}

    def download(self, _path):
        return b"\x89PNG\r\n\x1a\nVALIDPNGDATA"


class _FakeSupabaseClient:
    def __init__(self):
        self.storage = SimpleNamespace(from_=lambda _b: _FakeStorageBucket())
        self.tables = {
            "images": _InMemoryTable(),
            "texts": _InMemoryTable(),
            "text_versions": _InMemoryTable(),
            "comments": _InMemoryTable(),
            "approval_logs": _InMemoryTable(),
            "profiles": _InMemoryTable(),
        }

    def table(self, name):
        return self.tables[name]


class EncryptionTests(unittest.TestCase):
    """Pruebas del módulo de cifrado en reposo y validación HTTPS."""

    def test_enforce_https_url(self):
        self.assertEqual(
            enforce_https_url("https://mi-proyecto.supabase.co", "Supabase"),
            "https://mi-proyecto.supabase.co",
        )
        with self.assertRaises(EncryptionError):
            enforce_https_url("http://inseguro.supabase.co", "Supabase")

    def test_content_cipher_encrypts_decrypts_and_keeps_legacy_compatibility(self):
        cipher = ContentCipher("clave-test-32-bytes", backend=_MockFernetBackend())
        encrypted = cipher.encrypt("Copy confidencial de campaña")
        self.assertTrue(encrypted.startswith("enc:v1:"))
        self.assertNotIn("confidencial", encrypted)
        self.assertEqual(cipher.decrypt(encrypted), "Copy confidencial de campaña")
        # Retrocompatibilidad con texto plano legado
        self.assertEqual(cipher.decrypt("Texto legado sin prefijo"), "Texto legado sin prefijo")

    def test_content_cipher_requires_non_empty_key(self):
        with self.assertRaises(EncryptionError):
            ContentCipher("", backend=_MockFernetBackend())


class ModerationTests(unittest.TestCase):
    """Pruebas de moderación de prompts, salidas e imágenes."""

    def setUp(self):
        self.moderator = ContentModerator()

    def test_allows_safe_marketing_prompt_and_output(self):
        res_in = self.moderator.moderate_prompt(
            "Botella térmica ecológica sobre roca volcánica con luz de amanecer"
        )
        self.assertTrue(res_in.allowed)
        self.assertEqual(res_in.risk_level, "bajo")

        res_out = self.moderator.moderate_output("Hidratación sostenible para cada aventura.")
        self.assertTrue(res_out.allowed)

    def test_blocks_unsafe_deepfake_and_copyright_prompts(self):
        res_df = self.moderator.moderate_prompt(
            "Crear un deepfake para suplantar identidad de un directivo"
        )
        self.assertFalse(res_df.allowed)
        self.assertEqual(res_df.risk_level, "alto")

        res_copy = self.moderator.moderate_prompt(
            "Diseña una copia exacta de logotipo oficial de una marca famosa"
        )
        self.assertFalse(res_copy.allowed)
        self.assertEqual(res_copy.risk_level, "medio")

    def test_moderate_image_bytes_checks_valid_signatures(self):
        self.assertTrue(
            self.moderator.moderate_image_bytes(b"\x89PNG\r\n\x1a\n1234567890").allowed
        )
        self.assertFalse(self.moderator.moderate_image_bytes(b"<script>alert(1)</script>").allowed)


class SecurityIntegrationTests(unittest.TestCase):
    """Pruebas de integración de cifrado y moderación con los servicios de negocio."""

    def test_services_encrypt_at_rest_and_block_unsafe_inputs(self):
        db = _FakeSupabaseClient()
        cipher = ContentCipher("clave-test", backend=_MockFernetBackend())
        moderator = ContentModerator()
        settings = Settings(
            supabase_url="https://ejemplo.supabase.co",
            supabase_key="anon",
            supabase_bucket="studio-images",
            anthropic_api_key="sk-ant-test",
            anthropic_model="claude-sonnet-4-20250514",
            stability_api_key="sk-stab-test",
            stability_api_url="https://api.stability.ai/v2beta/stable-image/generate/core",
            app_encryption_key="clave-test",
        )

        # TextService cifra en BD y descifra al consultar
        claude = SimpleNamespace(
            messages=SimpleNamespace(
                create=lambda **_kw: SimpleNamespace(
                    content=[SimpleNamespace(text="Copy seguro editado")]
                )
            )
        )
        text_svc = TextService(db, settings, anthropic_client=claude, cipher=cipher, moderator=moderator)
        redactor = AuthSession("u-red", "r@ag.com", "Luis", "Redactor")

        txt_rec, ver_rec = text_svc.create_text(redactor, "Campaña Secreta", "Lanzamiento exclusivo")
        stored_enc = db.tables["text_versions"].rows[0]["content_enc"]
        self.assertTrue(stored_enc.startswith("enc:v1:"))
        self.assertNotIn("exclusivo", stored_enc)
        self.assertEqual(ver_rec.content, "Lanzamiento exclusivo")

        with self.assertRaises(TextServiceError):
            text_svc.apply_claude_edit(
                redactor,
                txt_rec.id,
                "expandir",
                extra_instruction="Crear phishing bancario",
            )

        # ImageService bloquea prompt prohibido antes de llamar a Stability AI
        api_called = {"flag": False}

        def _should_not_be_called(*_args, **_kwargs):
            api_called["flag"] = True
            return SimpleNamespace(status_code=200, content=b"\x89PNG\r\n\x1a\nDATA")

        img_svc = ImageService(
            db, settings, http_post=_should_not_be_called, cipher=cipher, moderator=moderator
        )
        disenador = AuthSession("u-dis", "d@ag.com", "Ana", "Diseñador")
        with self.assertRaises(ImageGenerationError):
            img_svc.generate_and_save(
                disenador,
                "Pieza bloqueada",
                "deepfake político para noticia falsa electoral",
                "Realismo fotográfico",
            )
        self.assertFalse(api_called["flag"])

        # CollabService cifra comentarios en BD y descifra al listar
        collab_svc = CollabService(db, cipher=cipher, moderator=moderator)
        collab_svc.add_comment(redactor, "text", txt_rec.id, "Comentario privado de agencia")
        raw_comment = db.tables["comments"].rows[0]["body_enc"]
        self.assertTrue(raw_comment.startswith("enc:v1:"))
        comments = collab_svc.list_comments("text", txt_rec.id)
        self.assertEqual(comments[0].body, "Comentario privado de agencia")


if __name__ == "__main__":
    unittest.main()
