import os
from email.message import EmailMessage
from unittest import TestCase
from unittest.mock import patch

from wesell_agreement_delivery import send_smtp


class AgreementSenderTests(TestCase):
    def message(self):
        msg = EmailMessage()
        msg["To"] = "recipient@example.com"
        msg.set_content("Agreement notification")
        return msg

    def test_separate_sender_and_tls(self):
        env = {
            "SMTP_USER": "personal@example.com",
            "SMTP_FROM": "personal@example.com",
            "SMTP_PASSWORD": "unrelated",
            "WESELL_AGREEMENT_SMTP_HOST": "smtp.example.com",
            "WESELL_AGREEMENT_SMTP_USER": "dealerships@gowesell.com",
            "WESELL_AGREEMENT_SMTP_PASSWORD": "test-only",
        }
        msg = self.message()
        with patch.dict(os.environ, env, clear=True), patch("wesell_agreement_delivery.smtplib.SMTP") as smtp:
            send_smtp(msg)
            client = smtp.return_value.__enter__.return_value
            client.starttls.assert_called_once()
            client.login.assert_called_once_with("dealerships@gowesell.com", "test-only")
            client.send_message.assert_called_once_with(msg, from_addr="dealerships@gowesell.com")
            self.assertEqual(msg["From"].addresses[0].addr_spec, "dealerships@gowesell.com")
            self.assertEqual(str(msg["Reply-To"]), "dealerships@gowesell.com")

    def test_does_not_fallback_to_personal_mail(self):
        env = {"SMTP_USER": "personal@example.com", "SMTP_PASSWORD": "test-only", "SMTP_HOST": "smtp.example.com"}
        with patch.dict(os.environ, env, clear=True), patch("wesell_agreement_delivery.smtplib.SMTP") as smtp:
            with self.assertRaisesRegex(ValueError, "Configure dealership agreement SMTP"):
                send_smtp(self.message())
            smtp.assert_not_called()

    def test_invalid_port(self):
        with patch.dict(os.environ, {"WESELL_AGREEMENT_SMTP_PORT": "invalid"}, clear=True):
            with self.assertRaisesRegex(ValueError, "SMTP port"):
                send_smtp(self.message())

    def test_new_invite_uses_business_countersigner_not_personal(self):
        from unittest.mock import MagicMock
        from flask import Flask
        from wesell_agreement_delivery import attempt_delivery

        conn = MagicMock()
        row = {"id": "test-id", "status": "sent", "dealer_id": 1,
               "dealer_email": "dealer@example.com", "reviewer_email": "personal@example.com",
               "dealership_name": "Test Dealer"}
        conn.execute.return_value.fetchone.side_effect = [{"stage": "invite"}, row, {"id": 1}]
        with Flask(__name__).app_context(), patch.dict(os.environ, {
            "WESELL_ADMIN_EMAIL": "personal@example.com",
            "WESELL_AGREEMENT_REVIEW_EMAIL": "personal@example.com"
        }, clear=True), patch("wesell_agreement_delivery.docusign.enabled", return_value=True), \
                patch("wesell_agreement_profiles.dealership_values", return_value={"admin_name": "Dealer"}), \
                patch("wesell_agreement_delivery.docusign.invite") as invite:
            self.assertTrue(attempt_delivery(conn, "test-id", "invite"))
            invite.assert_called_once_with(conn, row, "Dealer", "dealer@example.com",
                                           "dealerships@gowesell.com", False)
