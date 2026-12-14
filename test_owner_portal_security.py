"""Offline owner-auth regressions; no production/staging DB or email access."""

import re
import unittest
import os
from contextlib import contextmanager
from unittest.mock import patch

from flask import Flask
from werkzeug.security import generate_password_hash

import we_sell_admin_portal as owner_module


class _Result:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class _FakeConnection:
    def __init__(self, password_hash, session_version=7):
        self.row = {"password_hash": password_hash, "session_version": session_version}

    def execute(self, query, params=None):
        if "FROM wesell_admin_security" not in query:
            raise AssertionError("Unexpected owner database query")
        if "password_hash" in query:
            return _Result(self.row)
        return _Result({"session_version": self.row["session_version"]})


class OwnerPortalSecurityTests(unittest.TestCase):
    def setUp(self):
        self.env_patch = patch.dict(os.environ, {"WESELL_ADMIN_EMAIL": "owner@example.invalid"})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.db = _FakeConnection(generate_password_hash(
            "fixture-correct-password", method="pbkdf2:sha256:600000"
        ))

        @contextmanager
        def fake_db():
            yield self.db

        self.db_patch = patch.object(owner_module, "rental_db", fake_db)
        self.db_patch.start()
        self.addCleanup(self.db_patch.stop)

        self.app = Flask(__name__)
        self.app.secret_key = "offline-only-test-secret"
        self.app.testing = True
        self.app.config["WESELL_ADMIN_EMAIL"] = "owner@example.invalid"
        self.app.register_blueprint(owner_module.owner_portal)

        @self.app.get("/_owner-guard-test")
        @owner_module.owner_required
        def protected_fixture():
            return "owner-only", 200

        self.client = self.app.test_client()

    def _csrf(self):
        response = self.client.get("/we-sell-admin/login")
        self.assertEqual(response.status_code, 200)
        match = re.search(rb'name="csrf"\s+value="([^"]+)"', response.data)
        self.assertIsNotNone(match)
        return match.group(1).decode()

    def test_login_accepts_valid_credentials_and_sets_versioned_session(self):
        response = self.client.post("/we-sell-admin/login", data={
            "csrf": self._csrf(),
            "email": "owner@example.invalid",
            "password": "fixture-correct-password",
        })
        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as session:
            self.assertIs(session["we_sell_owner"], True)
            self.assertEqual(session["owner_session_version"], 7)
        protected = self.client.get("/_owner-guard-test")
        self.assertEqual(protected.status_code, 200)

    def test_invalid_credentials_do_not_create_owner_session(self):
        response = self.client.post("/we-sell-admin/login", data={
            "csrf": self._csrf(),
            "email": "owner@example.invalid",
            "password": "wrong-password",
        })
        self.assertEqual(response.status_code, 200)
        with self.client.session_transaction() as session:
            self.assertNotIn("we_sell_owner", session)

    def test_unauthorized_and_stale_sessions_are_rejected(self):
        denied = self.client.get("/_owner-guard-test")
        self.assertEqual(denied.status_code, 302)
        self.assertIn("/we-sell-admin/login", denied.headers["Location"])

        with self.client.session_transaction() as session:
            session["we_sell_owner"] = True
            session["owner_session_version"] = 6
        stale = self.client.get("/_owner-guard-test")
        self.assertEqual(stale.status_code, 302)
        with self.client.session_transaction() as session:
            self.assertFalse(session)


if __name__ == "__main__":
    unittest.main(verbosity=2)
