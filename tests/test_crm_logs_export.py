"""Verify the export handler against a small isolated database."""
import ast
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
import unittest

from flask import Flask, Response, abort
from sqlalchemy import Boolean, Column, Integer, String, create_engine, text
from sqlalchemy.orm import declarative_base, sessionmaker


class CrmLogsExportTests(unittest.TestCase):
    def setUp(self):
        base = declarative_base()

        class Order(base):
            __tablename__ = "orders"
            id = Column(Integer, primary_key=True)
            order_idn = Column(String)
            stage = Column(Integer)
            order_log = Column(String)
            to_delete = Column(Boolean)

        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine)()
        self.addCleanup(self.session.close)
        Order.query = self.session.query(Order)
        for stage in range(12):
            self.session.add(Order(id=stage + 1, order_idn=f"N{stage}", stage=stage,
                                   order_log="\nПервая запись;\nВторая запись;", to_delete=False))
        self.session.add_all([
            Order(id=20, order_idn="DELETED", stage=3, to_delete=True),
            Order(id=21, order_idn="EMPTY", stage=3, to_delete=None, order_log=None),
        ])
        self.session.commit()
        source = Path(__file__).resolve().parents[1] / "app/views/crm/logs_export.py"
        tree = ast.parse(source.read_text())
        tree.body = [node for node in tree.body if not isinstance(node, (ast.Import, ast.ImportFrom))]
        self.viewer = SimpleNamespace(role="superuser")
        namespace = dict(datetime=datetime, Response=Response, abort=abort, current_user=self.viewer,
                         settings=SimpleNamespace(SUPER_USER="superuser"), Order=Order)
        exec(compile(tree, str(source), "exec"), namespace)
        app = Flask(__name__)
        app.add_url_rule("/logs.txt", view_func=namespace["h_export_manager_order_logs"])
        self.client = app.test_client()

    def test_only_active_operator_columns_and_preserved_history(self):
        response = self.client.get("/logs.txt")
        self.assertEqual(response.status_code, 200)
        text = response.get_data(as_text=True)
        for stage in range(12):
            self.assertEqual(f"Заказ: N{stage}\n" in text, 2 <= stage <= 7)
        self.assertNotIn("DELETED", text)
        self.assertIn("Заказ: EMPTY\nСтатус: В обработке у менеджера\nЛоги:\nИстория действий отсутствует.", text)
        self.assertIn("Первая запись;\nВторая запись;\n\nЗаказ:", text)
        self.assertIn("Статус: Новый заказ", text)
        self.assertIn("Статус: Проблема решена", text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.content_type, "text/plain; charset=utf-8")
        self.assertRegex(response.headers["Content-Disposition"], r'attachment; filename="crm_order_logs_\d{8}_\d{6}\.txt"')

    def test_other_roles_cannot_download(self):
        for role in ("manager", "supermanager", "m2r_admin", "ordinary_user"):
            with self.subTest(role=role):
                self.viewer.role = role
                response = self.client.get("/logs.txt")
                self.assertEqual(response.status_code, 403)
                self.assertNotIn("Первая запись", response.get_data(as_text=True))

    def test_empty_board_downloads_explanation(self):
        self.session.execute(text("DELETE FROM orders"))
        self.session.commit()
        response = self.client.get("/logs.txt")
        self.assertEqual(response.status_code, 200)
        self.assertIn("заказов нет", response.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
