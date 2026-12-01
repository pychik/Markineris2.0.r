"""Recovery response and delivery checks without a database or mail provider."""
import ast
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock
from sqlalchemy import column

from flask import Flask, flash, jsonify, redirect, request
from sqlalchemy.exc import SQLAlchemyError

ROOT = Path(__file__).resolve().parents[1]


class PasswordRestoreTests(unittest.TestCase):
    def setUp(self):
        path = ROOT / 'app/utilities/helpers/h_user_cp.py'
        node = next(n for n in ast.parse(path.read_text()).body
                    if isinstance(n, ast.FunctionDef) and n.name == 'h_get_restore_link')
        self.app = Flask(__name__)
        self.app.secret_key = 'test'
        self.user = Mock(id=12, email='client@example.org', login_name='client', role='user')
        self.user.em_messages.filter.return_value.count.return_value = 0
        self.user.restore_link.filter_by.return_value.first.return_value = None
        self.mailer = Mock()
        self.mailer.return_value.send_email.return_value = 'success accepted'
        self.db = NS(session=Mock())
        messages = NS(**{name: name for name in (
            'GET_RESTORE_LINK_ADMINS_ERROR', 'GET_RESTORE_LINK_USERS_ERROR',
            'GET_RESTORE_LINK_EMAIL_DUPLICATE_ERROR', 'GET_RESTORE_LINK_EMAIL_ERROR',
            'EMAIL_SEND_LIMIT_ERROR', 'GET_RESTORE_LINK_SUCCESS')})
        self.env = dict(Response=object, request=request, flash=flash, jsonify=jsonify,
                        redirect=redirect, current_user=NS(is_authenticated=False),
                        settings=NS(ADMIN_USER='admin', SUPER_USER='super', MARKINERIS_ADMIN_USER='moderator',
                                    EMAIL_USER_SEND_LIMIT=5, Messages=messages,
                                    Mail=NS(EXPIRATION_RESTORE_LINK=10800,
                                            RESTORE_LINK_TEXT='Recover', RESTORE_LINK_SUBJECT='Recover')),
                        url_for=lambda endpoint, **kw: '/reset/token' if 'r_link' in kw else '/login',
                        check_email=Mock(return_value=True), User=NS(query=Mock()),
                        EmailMessage=Mock(created_at=column('created_at')), RestoreLink=Mock(), datetime=datetime,
                        url_encrypt=Mock(return_value='token'), db=self.db,
                        MailSender=self.mailer, SQLAlchemyError=SQLAlchemyError, logger=Mock())
        self.env['User'].query.filter_by.return_value.first.return_value = self.user
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), 'exec'), self.env)

    def call(self, email='client@example.org', ajax=True):
        headers = {'X-Requested-With': 'XMLHttpRequest'} if ajax else {}
        with self.app.test_request_context('/get_restore_link', method='POST',
                                           data={'user_email': email}, headers=headers):
            return self.env['h_get_restore_link']()

    def test_success_commits_before_delivery_and_uses_absolute_url(self):
        self.mailer.return_value.send_email.side_effect = lambda: (
            self.db.session.commit.assert_called_once() or 'success accepted')
        response = self.call(' client@example.org ')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json['success'])
        self.assertEqual(response.json['code'], 'sent')
        self.assertIn('href="http://localhost/reset/token"', self.mailer.call_args.kwargs['message'])
        self.env['User'].query.filter_by.assert_called_once_with(email='client@example.org')

    def test_invalid_missing_duplicate_and_unknown_email(self):
        self.assertEqual(self.call('').json['code'], 'invalid_email')
        self.assertEqual(self.call('invalid').json['code'], 'invalid_email')
        self.env['check_email'].return_value = False
        self.assertEqual(self.call().json['code'], 'duplicate_email')
        self.env['check_email'].return_value = True
        self.env['User'].query.filter_by.return_value.first.return_value = None
        self.assertEqual(self.call().status_code, 404)
        self.mailer.assert_not_called()

    def test_authenticated_and_restricted_accounts(self):
        self.env['current_user'] = NS(is_authenticated=True, role='user', id=12)
        self.assertEqual(self.call().json['code'], 'already_authenticated')
        self.env['current_user'].is_authenticated = False
        self.user.role = 'moderator'
        self.assertEqual(self.call().json['code'], 'role_forbidden')
        self.mailer.assert_not_called()

    def test_daily_limit_prevents_delivery(self):
        self.user.em_messages.filter.return_value.count.return_value = 5
        self.assertEqual(self.call().status_code, 429)
        self.mailer.assert_not_called()
        self.db.session.commit.assert_not_called()

    def test_provider_error_is_not_reported_as_success(self):
        self.mailer.return_value.send_email.return_value = 'error private provider details'
        response = self.call()
        self.assertEqual(response.status_code, 502)
        self.assertFalse(response.json['success'])
        self.assertNotIn('private', response.json['message'])

    def test_provider_exception(self):
        self.mailer.return_value.send_email.side_effect = OSError('network unavailable')
        self.assertEqual(self.call().json['code'], 'mail_error')

    def test_database_failure_rolls_back_without_delivery(self):
        self.db.session.commit.side_effect = SQLAlchemyError('private database details')
        response = self.call()
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json['code'], 'storage_error')
        self.db.session.rollback.assert_called_once()
        self.mailer.assert_not_called()

    def test_active_link_reused_and_expired_link_replaced(self):
        link = NS(link='/reset/existing', created_at=datetime.now(), status=True)
        self.user.restore_link.filter_by.return_value.first.return_value = link
        self.assertEqual(self.call().status_code, 200)
        self.env['RestoreLink'].assert_not_called()
        self.assertIn('http://localhost/reset/existing', self.mailer.call_args.kwargs['message'])
        link.created_at = datetime(2020, 1, 1)
        self.assertEqual(self.call().status_code, 200)
        self.assertFalse(link.status)
        self.env['RestoreLink'].assert_called_once_with(link='/reset/token')

    def test_ordinary_form_still_redirects_with_flash(self):
        response = self.call(ajax=False)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, '/login')


if __name__ == '__main__':
    unittest.main()
