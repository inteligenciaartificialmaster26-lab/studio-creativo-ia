"""Pruebas unitarias para configuración, roles y AuthService (Fase 1)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.config.settings import VALID_ROLES, load_settings
from src.services.auth_service import (
    AuthError,
    AuthService,
    PermissionDeniedError,
    has_permission,
    require_role,
)
from src.services.supabase_client import AuthSession, SupabaseConfigError, create_supabase_client


class _FakeQueryBuilder:
    """Simula consultas encadenadas de PostgREST en Supabase."""

    def __init__(self, rows=None):
        self._rows = rows or []
        self.upserted_payload = None

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, *_args, **_kwargs):
        return self

    def limit(self, *_args, **_kwargs):
        return self

    def upsert(self, payload, **_kwargs):
        self.upserted_payload = payload
        return self

    def execute(self):
        return SimpleNamespace(data=self._rows)


class _FakeAuthClient:
    """Simula el cliente `supabase.auth` para pruebas sin red."""

    def __init__(self, sign_up_resp=None, sign_in_resp=None, error=None):
        self._sign_up_resp = sign_up_resp
        self._sign_in_resp = sign_in_resp
        self._error = error
        self.signed_out = False

    def sign_up(self, _payload):
        if self._error:
            raise self._error
        return self._sign_up_resp

    def sign_in_with_password(self, _payload):
        if self._error:
            raise self._error
        return self._sign_in_resp

    def sign_out(self):
        if self._error:
            raise self._error
        self.signed_out = True


class _FakeSupabaseClient:
    """Cliente Supabase simulado para pruebas unitarias de AuthService."""

    def __init__(self, auth_client, profile_rows=None):
        self.auth = auth_client
        self.query_builder = _FakeQueryBuilder(profile_rows)
        self.postgrest_token = None
        self.postgrest = SimpleNamespace(auth=self._set_postgrest_token)

    def _set_postgrest_token(self, token):
        self.postgrest_token = token

    def table(self, _name):
        return self.query_builder


class SettingsTests(unittest.TestCase):
    """Pruebas del módulo de configuración."""

    def test_valid_roles_match_agency_definition(self):
        self.assertEqual(VALID_ROLES, ("Diseñador", "Redactor", "Verificador"))

    def test_load_settings_and_missing_base_validation(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            env_path = Path(tmp_dir) / ".env"
            env_path.write_text(
                "SUPABASE_URL=https://ejemplo.supabase.co\n"
                "SUPABASE_KEY=\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                settings = load_settings(env_file=env_path)
                self.assertEqual(settings.supabase_url, "https://ejemplo.supabase.co")
                self.assertEqual(settings.validate_base_auth(), ["SUPABASE_KEY"])

    def test_create_supabase_client_raises_if_missing_credentials(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            env_path = Path(tmp_dir) / ".env"
            env_path.write_text("", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                settings = load_settings(env_file=env_path)
                with self.assertRaises(SupabaseConfigError):
                    create_supabase_client(settings)


class AuthServiceTests(unittest.TestCase):
    """Pruebas del servicio de autenticación y permisos por rol."""

    def test_register_validates_fields_and_roles(self):
        client = _FakeSupabaseClient(_FakeAuthClient())
        service = AuthService(client)

        with self.assertRaises(AuthError):
            service.register("correo-invalido", "12345678", "Ana Pérez", "Diseñador")

        with self.assertRaises(AuthError):
            service.register("ana@agencia.com", "123", "Ana Pérez", "Diseñador")

        with self.assertRaises(AuthError):
            service.register("ana@agencia.com", "12345678", "Ana Pérez", "Administrador")

    def test_register_with_immediate_session_creates_profile(self):
        response = SimpleNamespace(
            user=SimpleNamespace(id="user-123"),
            session=SimpleNamespace(access_token="jwt-abc", refresh_token="ref-xyz"),
        )
        client = _FakeSupabaseClient(_FakeAuthClient(sign_up_resp=response))
        service = AuthService(client)

        result = service.register(
            email="Laura@Agencia.com",
            password="PasswordSegura123",
            full_name="Laura Gómez",
            role="Verificador",
        )

        self.assertFalse(result.requires_email_confirmation)
        self.assertIsNotNone(result.session)
        self.assertEqual(result.session.role, "Verificador")
        self.assertEqual(result.session.email, "laura@agencia.com")
        self.assertEqual(client.query_builder.upserted_payload["role"], "Verificador")

    def test_register_requiring_email_confirmation(self):
        response = SimpleNamespace(
            user=SimpleNamespace(id="user-456"),
            session=None,
        )
        client = _FakeSupabaseClient(_FakeAuthClient(sign_up_resp=response))
        service = AuthService(client)

        result = service.register(
            email="carlos@agencia.com",
            password="PasswordSegura123",
            full_name="Carlos Ruiz",
            role="Redactor",
        )

        self.assertTrue(result.requires_email_confirmation)
        self.assertIsNone(result.session)

    def test_login_retrieves_role_from_profile(self):
        response = SimpleNamespace(
            user=SimpleNamespace(id="user-789", user_metadata={"full_name": "Meta"}),
            session=SimpleNamespace(access_token="jwt-login", refresh_token="ref-login"),
        )
        profile_rows = [
            {
                "id": "user-789",
                "email": "marta@agencia.com",
                "full_name": "Marta Díaz",
                "role": "Redactor",
            }
        ]
        client = _FakeSupabaseClient(
            _FakeAuthClient(sign_in_resp=response),
            profile_rows=profile_rows,
        )
        service = AuthService(client)

        session = service.login("marta@agencia.com", "PasswordSegura123")
        self.assertEqual(session.role, "Redactor")
        self.assertEqual(session.full_name, "Marta Díaz")
        self.assertEqual(client.postgrest_token, "jwt-login")

    def test_login_translates_invalid_credentials_to_spanish(self):
        client = _FakeSupabaseClient(
            _FakeAuthClient(error=RuntimeError("Invalid login credentials"))
        )
        service = AuthService(client)

        with self.assertRaises(AuthError) as ctx:
            service.login("marta@agencia.com", "clave-erronea")
        self.assertIn("Correo o contraseña incorrectos", str(ctx.exception))

    def test_logout_calls_sign_out(self):
        auth_client = _FakeAuthClient()
        client = _FakeSupabaseClient(auth_client)
        service = AuthService(client)
        service.logout()
        self.assertTrue(auth_client.signed_out)

    def test_permissions_and_require_role(self):
        self.assertTrue(has_permission("Diseñador", "generate_image"))
        self.assertFalse(has_permission("Redactor", "generate_image"))
        self.assertTrue(has_permission("Redactor", "edit_text"))
        self.assertTrue(has_permission("Verificador", "verify_asset"))
        self.assertFalse(has_permission("Diseñador", "verify_asset"))

        session_redactor = AuthSession(
            user_id="1",
            email="r@agencia.com",
            full_name="Redactor",
            role="Redactor",
        )
        with self.assertRaises(PermissionDeniedError):
            require_role(session_redactor, ("Verificador",))

        require_role(session_redactor, ("Redactor", "Verificador"))


if __name__ == "__main__":
    unittest.main()
