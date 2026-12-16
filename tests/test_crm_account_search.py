"""Exercise account search against SQLite without loading the production app."""
import ast
from datetime import datetime
from pathlib import Path
import re
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from flask import Flask, jsonify, request
from jinja2 import Environment, FileSystemLoader
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session


ROOT = Path(__file__).resolve().parents[1]


class AccountSearchTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        engine = create_engine('sqlite://')
        self.session = Session(engine)
        self.addCleanup(engine.dispose)
        self.addCleanup(self.session.close)
        self.session.execute(text("ATTACH DATABASE ':memory:' AS public"))
        self.session.execute(text('CREATE TABLE public.users (id INTEGER PRIMARY KEY, email TEXT, login_name TEXT, role TEXT, is_at2 BOOLEAN)'))
        self.session.execute(text('''CREATE TABLE public.orders (
            id INTEGER PRIMARY KEY, user_id INTEGER, manager_id INTEGER, stage INTEGER,
            to_delete BOOLEAN, order_idn TEXT, category TEXT, payment BOOLEAN,
            user_comment TEXT, processing_info TEXT, is_moderation BOOLEAN, crm_created_at TEXT,
            created_at TEXT, company_type TEXT, company_name TEXT, company_idn TEXT,
            external_problem BOOLEAN, is_gtin_order BOOLEAN, processing_company_label TEXT,
            rd_replacement_consent BOOLEAN, stage_setter_name TEXT, comment_problem TEXT,
            comment_cancel TEXT, p_started TEXT, cp_created TEXT, cc_created TEXT,
            m_started TEXT, m_finished TEXT)'''))
        self.session.execute(text('CREATE TABLE public.order_files (order_id INTEGER, origin_name TEXT, file_link TEXT)'))
        self.session.execute(text("INSERT INTO public.users (id, email, login_name, role) VALUES (1, 'Client@Example.org', 'ClientLogin', 'ordinary'), (2, 'other@example.org', 'other', 'ordinary'), (10, '', 'Chief', 'supermanager'), (11, '', 'Mod', 'm2r_admin')"))
        for stage in range(12):
            self.session.execute(text("INSERT INTO public.orders (id,user_id,stage,order_idn,created_at) VALUES (:id,1,:stage,:number,'2026-11-16')"), {'id': stage + 1, 'stage': stage, 'number': f'1_{stage}'})
        self.session.execute(text("INSERT INTO public.orders (id,user_id,stage,to_delete,order_idn) VALUES (20,1,3,TRUE,'deleted'), (21,2,3,FALSE,'other'), (22,1,3,FALSE,'protected')"))
        self.session.execute(text('UPDATE public.orders SET manager_id=11 WHERE id=22'))
        stages = NS(NEW=1, POOL=2, MANAGER_START=3, MANAGER_EDO=4, MANAGER_PROCESSED=5, MANAGER_PROBLEM=6, MANAGER_SOLVED=7)
        settings = NS(SUPER_USER='superuser', MARKINERIS_ADMIN_USER='m2r_admin',
                      SUPER_MANAGER='supermanager', MANAGER_USER='manager', OrderStage=stages)
        source = ast.parse((ROOT / 'app/views/crm/account_search.py').read_text())
        functions = [node for node in source.body if isinstance(node, ast.FunctionDef)]
        self.rendered = {}
        modules = patch.dict('sys.modules', {'views.crm.helpers': NS(
            _attach_order_chat_unread=lambda orders, viewer_id: orders)})
        modules.start()
        self.addCleanup(modules.stop)
        self.session.execute(text("UPDATE public.orders SET company_idn='1234567890' WHERE user_id=1"))

        def render(template, **values):
            self.rendered.update(values)
            return 'rendered'

        self.namespace = dict(
            settings=settings, db=NS(session=self.session), text=text, re=re, User=object,
            jsonify=jsonify, request=request, render_template=render,
            CRM_STAGE_LABELS={stage: f'Stage {stage}' for stage in range(12)},
            SQLQueryCategoriesAll=NS(get_joins=lambda: '', get_stmt=lambda field: "'common'" if field == 'subcategory' else '0'),
        )
        exec(compile(ast.Module(body=functions, type_ignores=[]), '<account-search>', 'exec'), self.namespace)

    def search(self, role, value='client@example.org', search_type='email', board=None, is_at2=False):
        with self.app.test_request_context(query_string={} if board is None else {'board': board},
                                           method='POST', data={'account': value}):
            result = self.namespace['search_orders_by_account'](NS(id=10, role=role, is_at2=is_at2), search_type=search_type)
            if isinstance(result, tuple):
                return result[0].get_json(), result[1]
            return result.get_json(), 200

    def test_privileged_email_and_active_stages(self):
        for role in ('superuser', 'm2r_admin'):
            result, status = self.search(role, ' client@example.ORG ')
            self.assertEqual(status, 200)
            self.assertEqual(result['status'], 'success')
            self.assertEqual([g['stage'] for g in self.rendered['groups']], [1, 2, 3, 4, 6, 7])
            self.assertEqual(self.rendered['total'], 7)  # Six stages and the moderator's order.
            self.assertNotIn(20, [o.id for g in self.rendered['groups'] for o in g['orders']])

    def test_roles_and_invalid_input(self):
        for role in ('manager', 'supermanager', 'admin', 'ordinary'):
            self.assertEqual(self.search(role)[1], 403)
            self.assertEqual(self.namespace['get_orders_by_account'](NS(role=role), 'client@example.org'), [])
        for value in ('', 'no-at-sign', 'a@b', 'a@b.org extra', 'a' * 255 + '@b.org'):
            self.assertEqual(self.search('superuser', value)[1], 400)
        self.assertEqual(self.search('superuser', value='')[1], 400)
        self.search('superuser', value="foo'OR1=1--@example.org")
        self.assertEqual(self.rendered['total'], 0)
        self.search('superuser', value='%@example.org')
        self.assertEqual(self.rendered['total'], 0)


    def result_ids(self):
        return {order.id for group in self.rendered['groups'] for order in group['orders']}

    def test_inn_matches_order_company_across_accounts(self):
        self.session.execute(text("UPDATE public.orders SET company_idn='1234567890' WHERE id=21"))
        self.session.execute(text("UPDATE public.orders SET company_idn='9999999999' WHERE id=4"))
        for role in ('superuser', 'm2r_admin', 'supermanager'):
            with self.subTest(role=role):
                result, status = self.search(role, ' 1234567890 ', 'inn')
                self.assertEqual(status, 200)
                self.assertEqual(result['status'], 'success')
                self.assertIn(21, self.result_ids())  # Another account with the same company.
                self.assertNotIn(4, self.result_ids())  # Same account with another company.
                self.assertNotIn(20, self.result_ids())  # Deleted order.
                expected_stages = [2, 3, 4, 5, 6, 7] if role == 'supermanager' else [1, 2, 3, 4, 5, 6, 7]
                self.assertEqual([group['stage'] for group in self.rendered['groups']], expected_stages)
                self.assertIn(6, self.result_ids())  # Ready orders are still on the CRM board.
                expected_ids = {2, 3, 5, 6, 7, 8, 21, 22}
                if role == 'supermanager':
                    expected_ids.difference_update({2, 22})
                self.assertEqual(self.result_ids(), expected_ids)
                self.assertEqual(self.rendered['search_type'], 'inn')

    def test_inn_roles_and_format(self):
        for role in ('manager', 'admin', 'ordinary'):
            self.assertEqual(self.search(role, '1234567890', 'inn')[1], 403)
            self.assertEqual(self.namespace['get_orders_by_account'](NS(role=role), '1234567890', 'inn'), [])
        for value in ('', '123', '12345678901', '1234567890123', '12345 7890',
                      '１２３４５６７８９０', "1234567890' OR 1=1--", '%', '+1234567890'):
            self.assertEqual(self.search('superuser', value, 'inn')[1], 400)
        for value in ('0000123456', '123456789012'):
            self.assertEqual(self.search('superuser', value, 'inn')[1], 200)
        self.assertEqual(self.search('superuser', '1234567890', 'unsupported')[1], 403)
        rows = self.namespace['get_orders_by_account'](NS(role='superuser'), "1234567890' OR 1=1--", 'inn')
        self.assertEqual(rows, [])

    def test_inn_stages_follow_selected_board_for_each_role(self):
        for role in ('superuser', 'm2r_admin', 'supermanager'):
            with self.subTest(role=role, board='managers'):
                self.assertEqual(self.search(role, '1234567890', 'inn', 'managers')[1], 200)
                self.assertEqual([group['stage'] for group in self.rendered['groups']], [2, 3, 4, 5, 6, 7])
                self.assertIn(6, self.result_ids())  # Ready orders remain searchable.
                self.assertNotIn(2, self.result_ids())  # Agent-only NEW stage.
        for role in ('superuser', 'm2r_admin'):
            with self.subTest(role=role, board='agents'):
                self.assertEqual(self.search(role, '1234567890', 'inn', 'agents')[1], 200)
                self.assertEqual([group['stage'] for group in self.rendered['groups']], [1, 2, 3, 4, 5, 6, 7])
                self.assertIn(2, self.result_ids())
                self.assertIn(6, self.result_ids())

    def test_supermanager_cannot_search_agent_board_or_unknown_board(self):
        self.assertEqual(self.search('supermanager', '1234567890', 'inn', 'agents')[1], 403)
        self.assertEqual(self.namespace['get_orders_by_account'](
            NS(role='supermanager'), '1234567890', 'inn', 'agents'), [])
        self.assertEqual(self.search('superuser', '1234567890', 'inn', 'unknown')[1], 403)


    def test_supermanager_preserves_executor_visibility(self):
        self.search('supermanager', '1234567890', 'inn', 'managers')
        self.assertEqual(self.result_ids(), {3, 4, 5, 6, 7, 8})
        self.session.execute(text("UPDATE public.users SET role='superuser' WHERE id=11"))
        self.search('supermanager', '1234567890', 'inn', 'managers')
        self.assertNotIn(22, self.result_ids())
        self.session.execute(text('UPDATE public.orders SET manager_id=NULL WHERE id=22'))
        self.search('supermanager', '1234567890', 'inn', 'managers')
        self.assertIn(22, self.result_ids())

    def test_agents_type_2_cannot_search(self):
        for role in ('admin', 'ordinary', 'superuser', 'm2r_admin', 'supermanager'):
            for mode in ('email', 'inn'):
                self.assertEqual(self.search(role, '1234567890', mode, is_at2=True)[1], 403)
        env = Environment(loader=FileSystemLoader(ROOT / 'app/templates'), autoescape=True)
        env.globals.update(url_for=lambda *a, **kw: '/url', csrf_token=lambda: 'csrf')
        for name in ('helpers/search_order_find_manager.html', 'helpers/modals/account_search_modal.html'):
            html = env.get_template('crm_mod_v1/' + name).render(
                current_user=NS(role='superuser', is_at2=True), user=NS(role='superuser'),
                request=NS(path='/crm_dashboard/agents'), managers_list=[])
            self.assertNotIn('id="searchOrderMode"', html)
            self.assertNotIn('id="accountOrdersModal"', html)

    def test_templates_group_escape_and_search_permissions(self):
        env = Environment(loader=FileSystemLoader(ROOT / 'app/templates'), autoescape=True)
        env.globals.update(url_for=lambda *a, **kw: '/url', csrf_token=lambda: 'csrf',
                           current_user=NS(role='superuser'))
        env.filters.update(time_since=lambda value: 'time', time_since_top=lambda value: 'time')
        order = NS(id=42, order_idn='<script>bad</script>', category='одежда', stage=3,
                   is_moderation=False, subcategory='common', row_count=1, pos_count=2,
                   crm_created_at=datetime.now(), company_type='ИП', company_name='<script>bad</script>',
                   company_idn='123', manager='Operator', has_children=True, declar_doc=False,
                   user_comment='', payment=False,  processing_info='')
        order.__dict__.update(is_at2=False, is_gtin_order=False, to_delete=False,
                              external_problem=False, manager_id=10, p_started=None,
                              m_started=datetime.now(), m_finished=datetime.now(), cp_created=datetime.now(),
                              order_file='marks.zip', order_file_link=None, comment_problem='Ошибка',
                              unread_chat_count=0)
        html = env.get_template('crm_mod_v1/helpers/account_search_results.html').render(
            account='client@example.org', total=1, board='agents',
            current_user_can_work_platinum_orders=True, filtered_manager_id=None,
            groups=[dict(stage=3, label='В работе', orders=[order])])
        self.assertIn('cardCommonBlock_42', html)
        self.assertIn('&lt;script&gt;', html)
        self.assertNotIn('<script>bad', html)
        inn_html = env.get_template('crm_mod_v1/helpers/account_search_results.html').render(
            account='0000123456', search_type='inn', total=1, board='agents',
            current_user_can_work_platinum_orders=True, filtered_manager_id=None,
            groups=[dict(stage=3, label='В работе', orders=[order])])
        self.assertIn('ИНН фирмы заказа: 0000123456', inn_html)
        self.assertIn('cardCommonBlock_42', inn_html)
        empty_html = env.get_template('crm_mod_v1/helpers/account_search_results.html').render(
            account='1234567890', search_type='inn', total=0, groups=[])
        self.assertIn('Заказы в CRM для этой фирмы не найдены.', empty_html)
        # Every actionable status uses the exact same template as its CRM board.
        for board, first_stage, viewer_role in [('agents', 1, role) for role in ('superuser', 'm2r_admin')] + [
                ('managers', 2, role) for role in ('superuser', 'm2r_admin', 'supermanager')]:
            for stage in range(first_stage, 8):
                order.stage = stage
                values = dict(account='1234567890', search_type='inn', total=1, board=board,
                              current_user=NS(role=viewer_role, id=10), user=NS(role=viewer_role, id=10),
                              current_user_can_work_platinum_orders=True, filtered_manager_id=None,
                              groups=[dict(stage=stage, label='Stage', orders=[order])])
                result = env.get_template('crm_mod_v1/helpers/account_search_results.html').render(**values)
                self.assertIn('order__footer', result)
                if stage != 4:
                    prefix = 'crmm' if board == 'managers' else 'crma'
                    template_name = f'crm_mod_v1/{prefix}/updated_stages/orders_{stage}.html'
                    expected = env.get_template(template_name).render(update_orders=[order], **values)
                    self.assertIn(expected.strip(), result)
                    stage_variables = {1: 'new_orders', 2: 'pool_orders', 3: 'm_start_orders',
                                       5: 'm_processed_orders', 6: 'm_problem_orders', 7: 'm_solved_orders'}
                    board_values = dict(values)
                    board_values[stage_variables[stage]] = [order]
                    board_html = env.get_template(f'crm_mod_v1/{prefix}/{prefix}_{stage}.html').render(**board_values)
                    board_card = board_html[board_html.index('data-order-id="42"'):]
                    handlers = lambda html: {re.sub(r'\s+', '', code)
                                             for code in re.findall(r'onclick="([^"]*)"', html)}
                    self.assertEqual(handlers(board_card), handlers(expected), (board, stage))
                else:
                    self.assertNotIn('update_spec_block_info(', result)
                    self.assertNotIn('problem_order(', result)
        order.stage = 3
        operator_html = env.get_template('crm_mod_v1/helpers/account_search_results.html').render(
            account='1234567890', search_type='inn', total=1, board='managers',
            current_user_can_work_platinum_orders=True, filtered_manager_id=None,
            groups=[dict(stage=3, label='Stage', orders=[order])])
        self.assertIn('process_post_delete_file(', operator_html)
        self.assertIn('problem_order(', operator_html)
        self.assertIn('update_spec_block_info(', operator_html)
        self.assertIn('orderChatOpen(this)', operator_html)

        template = env.get_template('crm_mod_v1/helpers/search_order_find_manager.html')
        for role in ('ordinary', 'admin', 'manager', 'supermanager', 'superuser', 'm2r_admin'):
            for page in ('/crm/managers', '/crm/agents'):
                html = template.render(current_user=NS(role=role), user=NS(role=role), request=NS(path=page), managers_list=[])
                expected = role in ('superuser', 'supermanager', 'm2r_admin')
                self.assertEqual('id="searchOrderMode"' in html, expected)
                self.assertEqual('<option value="inn">' in html, expected)
                email_expected = role == 'superuser' or (role == 'm2r_admin' and 'manager' not in page)
                self.assertEqual('<option value="email">' in html, email_expected)
                modal = env.get_template('crm_mod_v1/helpers/modals/account_search_modal.html').render(
                    current_user=NS(role=role), request=NS(path=page))
                self.assertEqual('id="accountOrdersModal"' in modal, expected)
                self.assertNotIn('search_orders_login', html)


if __name__ == '__main__':
    unittest.main()
