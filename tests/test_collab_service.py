"""Pruebas unitarias para CollabService, roles, comentarios y aprobación (Fase 4)."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from src.services.auth_service import PermissionDeniedError
from src.services.collab_service import CollabService, CollaborationError
from src.services.supabase_client import AuthSession


class _InMemoryTable:
    def __init__(self, rows=None):
        self.rows = list(rows or [])
        self._op = None
        self._filters = []
        self._limit = None

    def insert(self, payload):
        row = dict(payload)
        row.setdefault("created_at", "2026-12-12T15:00:00Z")
        self.rows.append(row)
        self._op = ("insert", row)
        return self

    def select(self, *_args):
        self._op = ("select", None)
        self._filters = []
        self._limit = None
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

        if self._limit is not None:
            matched = matched[: self._limit]
        return SimpleNamespace(data=matched)


class _FakeSupabaseClient:
    def __init__(self):
        self.tables = {
            "images": _InMemoryTable([{"id": "img-1", "status": "borrador"}]),
            "texts": _InMemoryTable([{"id": "txt-1", "status": "borrador"}]),
            "comments": _InMemoryTable(),
            "approval_logs": _InMemoryTable(),
            "profiles": _InMemoryTable(
                [
                    {"id": "u-dis", "full_name": "Ana", "email": "ana@ag.com", "role": "Diseñador"},
                    {"id": "u-red", "full_name": "Luis", "email": "luis@ag.com", "role": "Redactor"},
                    {"id": "u-ver", "full_name": "Eva", "email": "eva@ag.com", "role": "Verificador"},
                ]
            ),
        }

    def table(self, name):
        return self.tables[name]


class CollabServiceTests(unittest.TestCase):
    """Pruebas del servicio de colaboración y verificación por roles."""

    def setUp(self):
        self.db = _FakeSupabaseClient()
        self.service = CollabService(self.db)
        self.disenador = AuthSession("u-dis", "ana@ag.com", "Ana", "Diseñador")
        self.redactor = AuthSession("u-red", "luis@ag.com", "Luis", "Redactor")
        self.verificador = AuthSession("u-ver", "eva@ag.com", "Eva", "Verificador")

    def test_all_roles_can_comment_on_images_and_texts(self):
        c1 = self.service.add_comment(self.disenador, "image", "img-1", "Ajusté la paleta cálida.")
        c2 = self.service.add_comment(self.verificador, "image", "img-1", "Buen contraste para móvil.")
        c3 = self.service.add_comment(self.redactor, "text", "txt-1", "Revisar CTA final.")

        self.assertEqual(c1.author_role, "Diseñador")
        self.assertEqual(c2.author_role, "Verificador")
        self.assertEqual(c3.target_type, "text")

        img_comments = self.service.list_comments("image", "img-1")
        self.assertEqual(len(img_comments), 2)
        self.assertEqual(img_comments[0].body, "Ajusté la paleta cálida.")

        with self.assertRaises(CollaborationError):
            self.service.add_comment(self.disenador, "image", "img-1", "   ")

    def test_submit_for_review_enforces_creator_role_by_asset_type(self):
        with self.assertRaises(PermissionDeniedError):
            self.service.submit_for_review(self.redactor, "image", "img-1")

        with self.assertRaises(PermissionDeniedError):
            self.service.submit_for_review(self.disenador, "text", "txt-1")

        log_img = self.service.submit_for_review(self.disenador, "image", "img-1", "Lista para revisar")
        self.assertEqual(log_img.from_status, "borrador")
        self.assertEqual(log_img.to_status, "en_revision")

        log_txt = self.service.submit_for_review(self.redactor, "text", "txt-1")
        self.assertEqual(log_txt.to_status, "en_revision")

    def test_full_verification_workflow_reject_resubmit_and_approve(self):
        # No se puede verificar si sigue en borrador
        with self.assertRaises(CollaborationError):
            self.service.review_asset(self.verificador, "image", "img-1", "aprobado")

        # Diseñador envía a revisión
        self.service.submit_for_review(self.disenador, "image", "img-1")

        # Solo Verificador puede aprobar o rechazar
        with self.assertRaises(PermissionDeniedError):
            self.service.review_asset(self.disenador, "image", "img-1", "aprobado")
        with self.assertRaises(PermissionDeniedError):
            self.service.review_asset(self.redactor, "image", "img-1", "aprobado")

        # Rechazar exige motivo
        with self.assertRaises(CollaborationError):
            self.service.review_asset(self.verificador, "image", "img-1", "rechazado", "")

        rej_log = self.service.review_asset(
            self.verificador,
            "image",
            "img-1",
            "rechazado",
            "Falta más espacio para el logotipo",
        )
        self.assertEqual(rej_log.to_status, "rechazado")

        # Diseñador reenvía tras corregir y Verificador aprueba
        self.service.submit_for_review(self.disenador, "image", "img-1", "Corregido margen superior")
        app_log = self.service.review_asset(
            self.verificador,
            "image",
            "img-1",
            "aprobado",
            "Aprobada para pauta",
        )
        self.assertEqual(app_log.to_status, "aprobado")

        history = self.service.get_approval_history("image", "img-1")
        self.assertEqual([h.to_status for h in history], ["en_revision", "rechazado", "en_revision", "aprobado"])


if __name__ == "__main__":
    unittest.main()
