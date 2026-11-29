import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from werkzeug.security import check_password_hash, generate_password_hash

import auth
from auth import (
    configure_auth,
    install_auth_route_guard,
    issue_password_reset_token,
    register_auth_routes,
)
from database.models import Base, User, UserOnboardingProfile


class PasswordResetTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_url = f"sqlite:///{self.temp_dir.name}/test.db"
        self.engine = create_engine(self.database_url)
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.app = Flask(
            __name__,
            template_folder=str(Path(__file__).resolve().parents[1] / "dashboard" / "templates"),
        )
        configure_auth(
            self.app,
            database_url=self.database_url,
            secret_key="password-reset-test-secret",
            legacy_instagram_user_id="legacy-account-id",
            production=False,
        )
        register_auth_routes(self.app)
        install_auth_route_guard(self.app)

    def tearDown(self):
        auth_factory = self.app.extensions["phase3a_auth"].session_factory
        if auth_factory is not None:
            auth_factory.kw["bind"].dispose()
        self.engine.dispose()
        self.temp_dir.cleanup()

    def _create_user(self, email, *, profile=False):
        with self.Session.begin() as session:
            user = User(
                email=email,
                display_name=email.split("@", 1)[0],
                password_hash=generate_password_hash("correct horse battery staple"),
            )
            session.add(user)
            session.flush()
            if profile:
                session.add(UserOnboardingProfile(user_id=user.id))
            return user.id

    def _anonymous_client(self):
        client = self.app.test_client()
        with client.session_transaction() as browser_session:
            browser_session["_csrf_token"] = "reset-csrf-token-32-bytes-long-ok"
        return client

    def _issue_token(self, user_id):
        with self.Session() as session:
            user = session.get(User, user_id)
        with self.app.test_request_context("/"):
            return issue_password_reset_token(user)

    def test_login_page_links_to_forgot_password(self):
        response = self._anonymous_client().get("/login")
        self.assertEqual(response.status_code, 200)
        self.assertIn("/forgot-password", response.get_data(as_text=True))
        self.assertIn("Forgot password?", response.get_data(as_text=True))

    def test_forgot_password_form_renders(self):
        response = self._anonymous_client().get("/forgot-password")
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        self.assertIn("Reset your password", page)
        self.assertIn('name="email"', page)

    def test_forgot_password_unknown_email_shows_same_message(self):
        client = self._anonymous_client()
        response = client.post(
            "/forgot-password",
            data={"csrf_token": "reset-csrf-token-32-bytes-long-ok", "email": "nobody@example.test"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "If an account exists for that email",
            response.get_data(as_text=True),
        )

    def test_forgot_password_known_email_logs_link_without_smtp(self):
        user_id = self._create_user("reset@example.test")
        client = self._anonymous_client()
        with self.assertLogs(self.app.logger, level="WARNING") as logs:
            response = client.post(
                "/forgot-password",
                data={"csrf_token": "reset-csrf-token-32-bytes-long-ok", "email": "reset@example.test"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "If an account exists for that email",
            response.get_data(as_text=True),
        )
        self.assertIn("SMTP is not configured", "\n".join(logs.output))
        self.assertIn("password reset link", "\n".join(logs.output))
        with self.Session() as session:
            user = session.get(User, user_id)
            self.assertIn("password_reset_nonce", user.notification_preferences or {})

    def test_forgot_password_link_ignores_forwarded_host(self):
        # Host-header poisoning: the emailed reset link must always use the
        # trusted public origin, never a forwarded host the request arrived
        # with (production wraps the app in ProxyFix with x_host=1).
        self._create_user("forged-host@example.test")
        client = self._anonymous_client()
        with self.assertLogs(self.app.logger, level="WARNING") as logs:
            response = client.post(
                "/forgot-password",
                data={"csrf_token": "reset-csrf-token-32-bytes-long-ok", "email": "forged-host@example.test"},
                headers={"X-Forwarded-Host": "evil.example.test"},
            )
        self.assertEqual(response.status_code, 200)
        logged = "\n".join(logs.output)
        self.assertIn("https://postenza.app/reset-password?token=", logged)
        self.assertNotIn("evil.example.test", logged)

    def test_public_link_ignores_request_host(self):
        # Direct check of the helper: even inside a request to a forged
        # host, emailed links are built from the canonical public origin.
        from auth import _public_link

        with self.app.test_request_context("/", base_url="http://evil.example.test"):
            self.assertEqual(
                _public_link("/reset-password?token=abc"),
                "https://postenza.app/reset-password?token=abc",
            )
            self.assertEqual(
                _public_link("/auth/verify-email?token=abc"),
                "https://postenza.app/auth/verify-email?token=abc",
            )

    def test_forgot_password_rate_limit(self):
        self._create_user("limited@example.test")
        client = self._anonymous_client()
        for _ in range(3):
            response = client.post(
                "/forgot-password",
                data={"csrf_token": "reset-csrf-token-32-bytes-long-ok", "email": "limited@example.test"},
            )
            self.assertEqual(response.status_code, 200)
        response = client.post(
            "/forgot-password",
            data={"csrf_token": "reset-csrf-token-32-bytes-long-ok", "email": "limited@example.test"},
        )
        self.assertEqual(response.status_code, 429)

    def test_reset_form_renders_for_valid_token(self):
        user_id = self._create_user("form@example.test")
        token = self._issue_token(user_id)
        response = self._anonymous_client().get(f"/reset-password?token={token}")
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        self.assertIn("Choose a new password", page)
        self.assertIn('name="password"', page)
        self.assertIn(token, page)

    def test_reset_rejects_tampered_and_missing_tokens(self):
        user_id = self._create_user("tampered@example.test")
        token = self._issue_token(user_id)
        client = self._anonymous_client()
        response = client.get(f"/reset-password?token={token}tampered")
        self.assertEqual(response.status_code, 400)
        self.assertIn("invalid", response.get_data(as_text=True).lower())
        response = client.get("/reset-password")
        self.assertEqual(response.status_code, 400)

    def test_reset_rejects_short_password(self):
        user_id = self._create_user("short@example.test")
        token = self._issue_token(user_id)
        response = self._anonymous_client().post(
            "/reset-password",
            data={
                "csrf_token": "reset-csrf-token-32-bytes-long-ok",
                "token": token,
                "password": "too short",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("at least 12 characters", response.get_data(as_text=True))

    def test_reset_sets_new_password_logs_user_in_and_is_single_use(self):
        user_id = self._create_user("consume@example.test", profile=True)
        token = self._issue_token(user_id)
        client = self._anonymous_client()
        response = client.post(
            "/reset-password",
            data={
                "csrf_token": "reset-csrf-token-32-bytes-long-ok",
                "token": token,
                "password": "brand new password phrase",
            },
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/onboarding"))
        with client.session_transaction() as browser_session:
            self.assertEqual(browser_session.get("user_id"), str(user_id))
        with self.Session() as session:
            user = session.get(User, user_id)
            self.assertTrue(check_password_hash(user.password_hash, "brand new password phrase"))
            self.assertNotIn("password_reset_nonce", user.notification_preferences or {})
        # The same token cannot be used a second time.
        response = self._anonymous_client().get(f"/reset-password?token={token}")
        self.assertEqual(response.status_code, 400)
        self.assertIn("already been used", response.get_data(as_text=True))

    def test_reset_shows_success_notice_on_onboarding(self):
        user_id = self._create_user("notice@example.test", profile=True)
        token = self._issue_token(user_id)
        client = self._anonymous_client()
        response = client.post(
            "/reset-password",
            data={
                "csrf_token": "reset-csrf-token-32-bytes-long-ok",
                "token": token,
                "password": "brand new password phrase",
            },
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("Your password has been reset.", response.get_data(as_text=True))

    def test_email_verification_success_shows_notice_on_login(self):
        from auth import issue_email_verification_token

        user_id = self._create_user("verified@example.test", profile=True)
        with self.Session() as session:
            user = session.get(User, user_id)
        with self.app.test_request_context("/"):
            token = issue_email_verification_token(user)
        response = self._anonymous_client().get(f"/auth/verify-email?token={token}", follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Email verified", response.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
