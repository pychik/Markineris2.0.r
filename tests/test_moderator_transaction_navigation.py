"""Check moderator navigation against the global platform role filter."""
import ast
from pathlib import Path
from types import SimpleNamespace as NS
import unittest

from flask import Flask, flash, redirect, request


ROOT = Path(__file__).resolve().parents[1]
ENDPOINTS = (
    'admin_control.su_control_specific_ut',
    'admin_control.su_bck_control_specific_ut',
)


class ModeratorNavigationTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, SECRET_KEY='test-only')
        self.user = NS(is_authenticated=True, role='m2r_admin')
        tree = ast.parse((ROOT / 'app/settings/handlers.py').read_text())
        node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                    and n.name == 'manager_forbidden_handler')
        namespace = dict(
            app=self.app, request=request, current_user=self.user, flash=flash, redirect=redirect,
            url_for=lambda endpoint, **kw: '/route/' + endpoint + '/' + '/'.join(map(str, kw.values())),
            settings=NS(MANAGER_USER='manager', SUPER_MANAGER='supermanager',
                        MARKINERIS_ADMIN_USER='m2r_admin',
                        Messages=NS(CRM_MANAGER_USER_FORBIDDEN='platform forbidden')),
        )
        exec(compile(ast.Module(body=[node], type_ignores=[]), 'handlers.py', 'exec'), namespace)
        self.urls = {}
        for i, endpoint in enumerate(ENDPOINTS):
            path = f'/navigation/{i}'
            self.urls[endpoint] = path
            self.app.add_url_rule(path, endpoint, lambda: 'OK', methods=['GET', 'POST'])
        self.app.add_url_rule('/blocked', 'main.blocked', lambda: 'OK')
        self.app.add_url_rule('/future-notification', 'system_notifications.future_endpoint', lambda: 'OK')
        self.client = self.app.test_client()

    def test_moderator_can_load_transaction_views(self):
        for endpoint, path in self.urls.items():
            with self.subTest(endpoint=endpoint):
                method = 'post' if endpoint.startswith('system_notifications.mark_') else 'get'
                self.assertEqual(getattr(self.client, method)(path).status_code, 200)
                with self.client.session_transaction() as session:
                    self.assertFalse(session.get('_flashes'))

    def test_manager_roles_do_not_gain_moderator_access(self):
        for role in ('manager', 'supermanager'):
            self.user.role = role
            for endpoint, path in self.urls.items():
                with self.subTest(role=role, endpoint=endpoint):
                    self.assertEqual(self.client.get(path).status_code, 302)

    def test_other_platform_endpoints_stay_restricted(self):
        for path in ('/blocked', '/future-notification'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 302)



if __name__ == '__main__':
    unittest.main()
