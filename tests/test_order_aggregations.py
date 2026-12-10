"""Exercise the transferred aggregate service and real model links in memory."""
import ast
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from io import BytesIO
from typing import Optional

from flask import Flask, jsonify, request
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func
from werkzeug.exceptions import NotFound
from openpyxl import load_workbook
from xlsxwriter import Workbook

ROOT = Path(__file__).resolve().parents[1]
db = SQLAlchemy()


class Order(db.Model):
    __tablename__ = 'orders'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, default=1)
    category = db.Column(db.String, default='одежда')
    has_aggr = db.Column(db.Boolean, default=True)
    stage = db.Column(db.Integer, default=0)
    processed = db.Column(db.Boolean, default=False)
    to_delete = db.Column(db.Boolean, default=False)
    is_moderation = db.Column(db.Boolean, default=False)
    order_idn = '1_1'


class Clothes(db.Model):
    __tablename__ = 'clothes'
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('orders.id'))
    box_quantity = db.Column(db.Integer, default=2)
    orders = db.relationship(Order, backref='clothes')
    article_price = 0
    rd_type = None
    tnved_code = '6201900000'
    type = 'КУРТКА'
    gender = 'Муж.'
    trademark = 'Тест'
    article = 'А1'
    color = 'ЧЕРНЫЙ'


class ClothesQuantitySize(db.Model):
    __tablename__ = 'cl_quantity_sizes'
    id = db.Column(db.Integer, primary_key=True)
    cl_id = db.Column(db.Integer, db.ForeignKey('clothes.id'))
    quantity = db.Column(db.Integer, default=3)
    clothes = db.relationship(Clothes, backref='sizes_quantities')
    size = '42'
    size_type = 'РОССИЯ'


class Socks(db.Model):
    __tablename__ = 'socks'
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('orders.id'))
    box_quantity = db.Column(db.Integer, default=2)
    orders = db.relationship(Order, backref='socks')
    article_price = 0
    rd_type = None


class SocksQuantitySize(db.Model):
    __tablename__ = 'socks_quantity_sizes'
    id = db.Column(db.Integer, primary_key=True)
    socks_id = db.Column(db.Integer, db.ForeignKey('socks.id'))
    quantity = db.Column(db.Integer, default=3)
    socks = db.relationship(Socks, backref='sizes_quantities')


def load_nodes(path, names, context, class_name=None):
    body = ast.parse((ROOT / path).read_text()).body
    if class_name:
        body = next(n for n in body if isinstance(n, ast.ClassDef) and n.name == class_name).body
    body = [n for n in body if getattr(n, 'name', None) in names]
    for node in body:
        node.decorator_list = []
    exec(compile(ast.Module(body=body, type_ignores=[]), path, 'exec'), context)


context = dict(globals())
load_nodes('app/models.py', ['AggrOrder', 'AggrClothesSize', 'AggrSocksSize'], context)
settings = NS(CATEGORIES_DICT={'одежда': 'clothes', 'носки и прочее': 'socks'}, OrderStage=NS(CREATING=0),
              **{name: NS(CATEGORY=category) for name, category in (
                  ('Clothes', 'одежда'), ('Socks', 'носки и прочее'), ('Shoes', 'обувь'),
                  ('Linen', 'белье'), ('Parfum', 'духи'), ('Cosmetics', 'косметика'), ('Toys', 'игрушки'))})
context.update(MAX_ORDER_QUANTITY=100000000, re=__import__('re'))
load_nodes('app/utilities/order_quantity.py', ['parse_quantity'], context)
context.update(settings=settings, current_user=NS(id=1), MAX_ORDER_QUANTITY=100000000, re=__import__('re'))


load_nodes('app/utilities/order_agregation.py', ['AggrOrderService', '_get_order', 'h_create_aggr_order', 'h_delete_aggr_order'], context)
load_nodes('app/utilities/support.py', ['order_count'], context)


class AggregateOrderTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite://'
        db.init_app(self.app)
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        self.order = Order()
        self.foreign_order = Order(user_id=2)
        db.session.add_all([self.order, self.foreign_order])
        db.session.flush()
        self.size = ClothesQuantitySize(clothes=Clothes(orders=self.order))
        self.foreign_size = ClothesQuantitySize(clothes=Clothes(orders=self.foreign_order))
        db.session.add_all([self.size, self.foreign_size])
        db.session.commit()
        self.service = context['AggrOrderService'](self.order)

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def create(self, **overrides):
        payload = dict(category='clothes', items=[[self.size.id, 12]], count=4)
        payload.update(overrides)
        with self.app.test_request_context(json=payload):
            return context['h_create_aggr_order'](self.order.id).get_json()

    def test_create_count_delete_and_reuse_size(self):
        self.assertEqual(self.create()['status'], 'success')
        aggr = self.order.aggr_orders[0]
        self.assertEqual((aggr.quantity, self.size.aggr_order_size.total_quantity), (4, 12))
        self.assertEqual(context['order_count']('одежда', self.order.clothes, True, self.order.id)[-1], 12)
        self.assertTrue(self.service.delete(aggr))
        db.session.expire_all()
        self.assertIsNone(self.size.aggr_order_size)
        self.assertEqual(self.create()['status'], 'success')

    def test_foreign_size_and_repeated_assignment_are_rejected(self):
        self.assertEqual(self.create(items=[[self.foreign_size.id, 12]])['status'], 'error')
        self.assertEqual(self.create()['status'], 'success')
        self.assertEqual(self.create()['status'], 'error')
        self.assertEqual(len(self.order.aggr_orders), 1)
        self.assertFalse(context['AggrOrderService'](self.foreign_order).delete(self.order.aggr_orders[0]))

    def test_invalid_counts_totals_and_payloads_do_not_persist(self):
        for count in [0, -1, 1.5, '2.5', True, 100000001]:
            with self.subTest(count=count):
                self.assertEqual(self.create(count=count)['status'], 'error')
        for items in [[], None, ['bad'], [[self.size.id, 11]], [[self.size.id, 12], [self.size.id, 12]]]:
            with self.subTest(items=items):
                self.assertEqual(self.create(items=items)['status'], 'error')
        self.assertEqual(len(self.order.aggr_orders), 0)

    def test_wrong_category_and_nonaggregate_order_are_rejected(self):
        self.assertEqual(self.create(category='socks')['status'], 'error')
        self.order.has_aggr = False
        db.session.commit()
        self.assertEqual(self.create()['status'], 'error')

    def test_finalized_order_and_other_owner_are_not_editable(self):
        self.order.stage = 1
        db.session.commit()
        with self.assertRaises(NotFound):
            self.create()
        with self.app.test_request_context(json={}):
            with self.assertRaises(NotFound):
                context['h_create_aggr_order'](self.foreign_order.id)

    def test_socks_count_matches_primary_aggregate_total(self):
        self.order.category = 'носки и прочее'
        size = SocksQuantitySize(socks=Socks(orders=self.order))
        db.session.add(size)
        db.session.commit()
        self.service.create('socks', [(size.id, 15)], count=5)
        self.assertEqual(context['order_count']('носки и прочее', self.order.socks, True, self.order.id)[-1], 15)

    def test_copy_uses_primary_merge_and_skips_incompatible_positions(self):
        class InvalidSize(Exception):
            pass
        def validate(kind, subcategory):
            if kind == 'BAD':
                raise InvalidSize('obsolete')
        merge_calls = []
        def merge(positions, item, category, old_sq_map, source_size_pairs):
            merge_calls.append(item)
            if not positions:
                positions.append(item)
            for old_id, new_size in source_size_pairs:
                old_sq_map[old_id] = positions[0].sizes_quantities[0]
        copy_context = dict(settings=settings, Order=object, Clothes=NS, ClothesQuantitySize=NS, AggrOrder=object,
                            AggrClothesSize=NS, SizeTypeException=InvalidSize,
                            _check_clothes_compatibility=lambda item: None,
                            normalize_length_width_size_type=lambda value: value,
                            normalize_length_width_size_value=lambda value, kind: value,
                            validate_clothes_size_type_for_subcategory=validate,
                            normalize_trademark_placeholder=lambda value: value,
                            normalize_article_placeholder=lambda value: value,
                            normalize_clothes_type_for_subcategory=lambda value, category: value,
                            rd_name_clean=lambda value: value or '',
                            _copy_pc_approval_flag=lambda *args: False,
                            flash=lambda **kwargs: None,
                            append_or_merge_position=merge)
        copy_context['AggrOrder'] = type('AggregateCopy', (), {
            '__init__': lambda self, **kwargs: self.__dict__.update(aggr_clothes_sizes=[], **kwargs)})
        load_nodes('app/utilities/saving_uts.py', ['save_copy_order_clothes'], copy_context)
        def position(sizes):
            return NS(sizes_quantities=sizes, weight_grams=100, trademark='Тест', article='А1', type='КУРТКА',
                      color='ЧЕРНЫЙ', content='ХЛОПОК', box_quantity=2, is_children=False, gender='Муж.',
                      country='РОССИЯ', tnved_code='6201900000', article_price=0, tax=0, rd_type=None,
                      rd_name=None, rd_date=None, subcategory='common', fast_order_company_id=None)
        first = position([NS(id=1, size='40', size_type='BAD', quantity=1), NS(id=2, size='42', size_type='РОССИЯ', quantity=3)])
        second = position([NS(id=3, size='42', size_type='РОССИЯ', quantity=3)])
        sets = [NS(name=str(i), note='', category='clothes', quantity=4,
                   aggr_clothes_sizes=[NS(cqs_id=i, total_quantity=12)]) for i in [2, 3]]
        target = NS(clothes=[], has_aggr=True, aggr_orders=[])
        copy_context['save_copy_order_clothes']([first, second], target, sets)
        self.assertEqual(len(target.clothes), 1)
        self.assertEqual(len(merge_calls), 1)
        self.assertEqual(len(target.aggr_orders), 1)
        self.assertEqual(target.aggr_orders[0].name, "3")
        for item, aggr in zip(target.clothes, target.aggr_orders):
            self.assertIs(aggr.aggr_clothes_sizes[0].cqs, item.sizes_quantities[0])
            self.assertEqual(aggr.aggr_clothes_sizes[0].total_quantity, 12)

        first.sizes_quantities = [NS(id=2, size='42', size_type='РОССИЯ', quantity=3)]
        target = NS(clothes=[], has_aggr=True, aggr_orders=[])
        merge_calls.clear()
        copy_context['save_copy_order_clothes']([first, second], target, sets)
        self.assertEqual(len(merge_calls), 2)
        self.assertEqual(len(target.clothes), 1)
        self.assertEqual(len(target.aggr_orders), 2)
        for aggr in target.aggr_orders:
            self.assertIs(aggr.aggr_clothes_sizes[0].cqs, target.clothes[0].sizes_quantities[0])

    def test_excel_preserves_set_composition_and_count_column(self):
        self.assertEqual(self.create()['status'], 'success')
        processor = NS(placeholder_export_value=lambda value, field: value,
                       eatp=lambda value, field: value,
                       normalize_length_width_size_for_export=lambda value, kind: value)
        export_context = dict(BytesIO=BytesIO, Workbook=Workbook, OrdersProcessor=processor)
        load_nodes('app/utilities/download.py', ['make_aggr_excel_table'], export_context, 'OrdersProcessor')
        stream, filename = export_context['make_aggr_excel_table'](NS(set_autowidth_columns=lambda *args: None), self.order)
        sheet = load_workbook(stream).active
        self.assertEqual(sheet['O4'].value, 4)
        self.assertEqual(sheet['G4'].value, 3)
        self.assertEqual(sheet['I4'].value, '3')
        self.assertIn('КУРТКА', sheet['F4'].value)
        self.assertTrue(filename.endswith('.xlsx'))


if __name__ == '__main__':
    unittest.main()
