"""Pruebas unitarias para TextService, Claude, historial, diff y reversión (Fase 3)."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from src.config.settings import Settings
from src.services.auth_service import PermissionDeniedError
from src.services.supabase_client import AuthSession
from src.services.text_service import TextService, TextServiceError, compute_text_diff


def _make_settings(anthropic_key: str = "sk-ant-test") -> Settings:
    return Settings(
        supabase_url="https://ejemplo.supabase.co",
        supabase_key="anon-key",
        supabase_bucket="studio-images",
        anthropic_api_key=anthropic_key,
        anthropic_model="claude-sonnet-4-20250514",
        stability_api_key="",
        stability_api_url="https://api.stability.ai/v2beta/stable-image/generate/core",
        app_encryption_key="",
    )


class _InMemoryTable:
    """Tabla en memoria para simular inserts, selects y updates de Supabase."""

    def __init__(self, rows=None):
        self.rows = list(rows or [])
        self._op = None
        self._filters = []
        self._update_data = None
        self._order_col = None
        self._order_desc = False
        self._limit = None

    def insert(self, payload):
        row = dict(payload)
        row.setdefault("created_at", "2026-12-12T12:00:00Z")
        row.setdefault("updated_at", "2026-12-12T12:00:00Z")
        self.rows.append(row)
        self._op = ("insert", row)
        return self

    def select(self, *_args):
        self._op = ("select", None)
        self._filters = []
        self._order_col = None
        self._limit = None
        return self

    def update(self, payload):
        self._op = ("update", dict(payload))
        self._filters = []
        return self

    def eq(self, col, val):
        self._filters.append((col, val))
        return self

    def order(self, col, desc=False):
        self._order_col = col
        self._order_desc = desc
        return self

    def limit(self, count):
        self._limit = count
        return self

    def execute(self):
        kind, payload = self._op
        if kind == "insert":
            return SimpleNamespace(data=[payload])

        matched = [
            row
            for row in self.rows
            if all(row.get(col) == val for col, val in self._filters)
        ]

        if kind == "update":
            for row in matched:
                row.update(payload)
            return SimpleNamespace(data=matched)

        if self._order_col:
            matched = sorted(
                matched,
                key=lambda r: r.get(self._order_col, 0),
                reverse=self._order_desc,
            )
        if self._limit is not None:
            matched = matched[: self._limit]
        return SimpleNamespace(data=matched)


class _FakeSupabaseClient:
    def __init__(self):
        self.tables = {
            "texts": _InMemoryTable(),
            "text_versions": _InMemoryTable(),
            "profiles": _InMemoryTable(
                [{"id": "red-1", "full_name": "Carlos Redactor", "email": "carlos@ag.com"}]
            ),
        }

    def table(self, name):
        return self.tables[name]


class _FakeAnthropicMessages:
    def __init__(self, reply_text="Texto mejorado por Claude", error=None):
        self._reply_text = reply_text
        self._error = error
        self.last_call = None

    def create(self, **kwargs):
        self.last_call = kwargs
        if self._error:
            raise self._error
        return SimpleNamespace(content=[SimpleNamespace(text=self._reply_text)])


class _FakeAnthropicClient:
    def __init__(self, reply_text="Texto mejorado por Claude", error=None):
        self.messages = _FakeAnthropicMessages(reply_text=reply_text, error=error)


class TextServiceTests(unittest.TestCase):
    """Pruebas del servicio editorial con Claude, versionado, diff y reversión."""

    def setUp(self):
        self.redactor = AuthSession(
            user_id="red-1",
            email="carlos@ag.com",
            full_name="Carlos Redactor",
            role="Redactor",
        )
        self.disenador = AuthSession(
            user_id="dis-1",
            email="ana@ag.com",
            full_name="Ana Diseñadora",
            role="Diseñador",
        )

    def test_create_text_requires_redactor_role(self):
        service = TextService(_FakeSupabaseClient(), _make_settings(), _FakeAnthropicClient())
        with self.assertRaises(PermissionDeniedError):
            service.create_text(self.disenador, "Título", "Contenido inicial")

    def test_create_text_and_claude_operations_build_version_history(self):
        db = _FakeSupabaseClient()
        claude = _FakeAnthropicClient(reply_text="Versión resumida para campaña")
        service = TextService(db, _make_settings(), anthropic_client=claude)

        text_rec, v1 = service.create_text(
            self.redactor,
            title="Lanzamiento EcoBottle",
            initial_content="Nuestra botella reutilizable mantiene el agua fría 24 horas.",
        )
        self.assertEqual(v1.version_number, 1)
        self.assertEqual(text_rec.current_version_id, v1.id)

        v2 = service.apply_claude_edit(
            session=self.redactor,
            text_id=text_rec.id,
            operation="resumir",
            extra_instruction="Para Instagram",
        )
        self.assertEqual(v2.version_number, 2)
        self.assertEqual(v2.content, "Versión resumida para campaña")
        self.assertIn("Para Instagram", claude.messages.last_call["messages"][0]["content"])

        current = service.get_current_version(text_rec.id)
        self.assertIsNotNone(current)
        self.assertEqual(current.id, v2.id)

    def test_all_four_claude_operations_and_error_translation(self):
        db = _FakeSupabaseClient()
        for op in ("resumir", "expandir", "corregir", "variaciones"):
            claude = _FakeAnthropicClient(reply_text=f"Resultado {op}")
            service = TextService(db, _make_settings(), anthropic_client=claude)
            out = service.transform_with_claude("Texto base de prueba.", op)
            self.assertEqual(out, f"Resultado {op}")

        failing_claude = _FakeAnthropicClient(error=RuntimeError("401 authentication_error"))
        failing_service = TextService(db, _make_settings(), anthropic_client=failing_claude)
        with self.assertRaises(TextServiceError) as ctx:
            failing_service.transform_with_claude("Texto base", "corregir")
        self.assertIn("ANTHROPIC_API_KEY", str(ctx.exception))

    def test_compute_text_diff_and_revert_to_version(self):
        db = _FakeSupabaseClient()
        claude = _FakeAnthropicClient(reply_text="Línea 1\nLínea 2 modificada")
        service = TextService(db, _make_settings(), anthropic_client=claude)

        text_rec, v1 = service.create_text(
            self.redactor,
            title="Guion spot",
            initial_content="Línea 1\nLínea 2 original",
        )
        v2 = service.apply_claude_edit(self.redactor, text_rec.id, "corregir")

        diff = compute_text_diff(v1.content, v2.content, "v1", "v2")
        self.assertIn("-Línea 2 original", diff)
        self.assertIn("+Línea 2 modificada", diff)

        v3 = service.revert_to_version(self.redactor, text_rec.id, v1.id)
        self.assertEqual(v3.version_number, 3)
        self.assertEqual(v3.content, v1.content)
        self.assertIn("Reversión a v1", v3.operation)
        self.assertEqual(service.get_current_version(text_rec.id).id, v3.id)


if __name__ == "__main__":
    unittest.main()
