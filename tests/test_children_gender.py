"""Children's mode across forms, saved orders, copying and Excel, without services."""
import ast
from copy import copy
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS
import unittest

from app.utilities.children_gender import (
    CHILDREN_MODE_UNAVAILABLE_TYPES, children_gender_error, children_mode_unavailable,
    parse_children_flag,
)

ROOT = Path(__file__).resolve().parents[1]
SUBCATEGORIES = ('common', 'underwear', 'swimming_accessories', 'hats', 'gloves', 'shawls')


def load_function(path, name, namespace):
    node = next(n for n in ast.walk(ast.parse((ROOT / path).read_text()))
                if isinstance(n, ast.FunctionDef) and n.name == name)
    node.decorator_list = []
    node.returns = None
    for arg in node.args.args + node.args.kwonlyargs:
        arg.annotation = None
    # Route imports are replaced with read-only test doubles below.
    node.body = [n for n in node.body if not isinstance(n, ast.ImportFrom)]
    exec(compile(ast.Module(body=[node], type_ignores=[]), path, 'exec'), namespace)
    return namespace[name]


def category_settings():
    names = ('Clothes', 'Socks', 'Shoes', 'Linen', 'Parfum', 'Cosmetics', 'Toys')
    return NS(**{name: NS(CATEGORY=name.lower(), CATEGORY_PROCESS=name.lower()) for name in names},
              CATEGORIES_DICT={name.lower(): name.lower() for name in names})


class ChildrenGenderTests(unittest.TestCase):
    def test_clothing_gender_lists_match_exports_and_shoe_genders_stay_separate(self):
        names = {'CLOTHES_GENDERS', 'CLOTHES_GENDER_046', 'CLOTHES_GENDERS_ORDER_RAW',
                 'CLOTHES_GENDERS_ORDER', 'CLOTHES_GENDERS_ORDER_046', 'SHOE_GENDERS'}
        tree = ast.parse((ROOT / 'app/utilities/param_lists.py').read_text())
        nodes = [node for node in tree.body if isinstance(node, ast.AnnAssign)
                 and isinstance(node.target, ast.Name) and node.target.id in names]
        ns = {}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), '<gender lists>', 'exec'), ns)
        self.assertEqual(ns['CLOTHES_GENDERS'], ['Жен.', 'Муж.', 'Унисекс', 'Без указания пола'])
        self.assertEqual(len(ns['CLOTHES_GENDERS']), len(ns['CLOTHES_GENDERS_ORDER_RAW']))
        self.assertEqual(len(ns['CLOTHES_GENDERS']), len(ns['CLOTHES_GENDER_046']))
        self.assertEqual(ns['CLOTHES_GENDERS_ORDER']['Без указания пола'], 'БЕЗ УКАЗАНИЯ ПОЛА')
        self.assertEqual(ns['CLOTHES_GENDERS_ORDER_046']['Без указания пола'],
                         '<1200000004> БЕЗ УКАЗАНИЯ ПОЛА')
        self.assertEqual(ns['SHOE_GENDERS'], ['Женские', 'Мужские', 'Унисекс', 'Детские', 'Мальчик', 'Девочка'])

    def test_rule_is_one_way_and_has_six_explicit_unavailable_types(self):
        self.assertEqual(sum(map(len, CHILDREN_MODE_UNAVAILABLE_TYPES.values())), 6)
        for subcategory in SUBCATEGORIES:
            self.assertIsNone(children_gender_error(True, 'Без указания пола',
                                                  clothes_type='ФУТБОЛКА', subcategory=subcategory))
            for gender in ('Жен.', 'Муж.', 'Унисекс', 'Детск.', ''):
                with self.subTest(subcategory=subcategory, gender=gender):
                    self.assertIn('Без указания пола', children_gender_error(
                        True, gender, clothes_type='ФУТБОЛКА', subcategory=subcategory))
                    self.assertIsNone(children_gender_error(False, gender,
                                                           clothes_type='ФУТБОЛКА', subcategory=subcategory))
        for subcategory, types in CHILDREN_MODE_UNAVAILABLE_TYPES.items():
            for kind in types:
                for gender in ('Муж.', 'Без указания пола'):
                    self.assertIn('недоступен', children_gender_error(True, gender,
                                                                    clothes_type=kind, subcategory=subcategory))
                    self.assertIsNone(children_gender_error(False, gender,
                                                           clothes_type=kind, subcategory=subcategory))
        # The restriction belongs to the exact subcategory, not a matching word elsewhere.
        self.assertFalse(children_mode_unavailable('МАЙКА', 'underwear'))
        self.assertTrue(children_mode_unavailable('--майка ', None))
        self.assertIsNone(children_gender_error(False, 'Без указания пола'))

    def test_web_create_add_and_edit_reject_forbidden_mode_before_persistence(self):
        settings = category_settings()
        for subcategory in SUBCATEGORIES:
            kinds = CHILDREN_MODE_UNAVAILABLE_TYPES.get(subcategory, ('ФУТБОЛКА',))
            for kind in kinds:
                for order_id, position_id in ((None, None), (1, None), (1, 2)):
                    with self.subTest(subcategory=subcategory, kind=kind, order=order_id, position=position_id):
                        flashes = []
                        ns = dict(settings=settings,
                                  request=NS(form={'type': kind, 'gender': 'Муж.', 'is_children': 'yes'},
                                             args={'subcategory': subcategory}, view_args={}),
                                  children_gender_error=children_gender_error,
                                  validate_gtin_fields=lambda *args: None, parse_size_gtins=lambda *args: None,
                                  Category=NS(check_subcategory=lambda **kwargs: True),
                                  validate_order_quantities=lambda *args, **kwargs: None,
                                  is_linen_kpb_type=lambda value: False,
                                  jsonify=lambda **kwargs: kwargs, flash=lambda **kwargs: flashes.append(kwargs),
                                  url_for=lambda *args, **kwargs: '/', redirect=lambda url: 'redirect')
                        route = load_function('app/utilities/support.py', 'preprocess_order_category', ns)
                        response = route(order_id, position_id, 'clothes')
                        if order_id and not position_id:
                            self.assertEqual(response['status'], 'error')
                            self.assertIn('детск', response['message'].lower())
                        else:
                            self.assertEqual(response, 'redirect')
                            self.assertIn('детск', flashes[0]['message'].lower())

    def test_copy_and_checkout_reject_existing_forbidden_child_positions(self):
        for subcategory, types in CHILDREN_MODE_UNAVAILABLE_TYPES.items():
            for kind in types:
                item = NS(type=kind, gender='Муж.', is_children=True, subcategory=subcategory,
                          article='A1', tnved_code='6100000000')
                ns = dict(children_gender_error=children_gender_error)
                check_copy = load_function('app/utilities/helpers/helpers_checks.py',
                                           '_check_clothes_compatibility', ns)
                self.assertIn('недоступен', check_copy(item))
                flashes = []
                ns.update(settings=category_settings(), flash=lambda **kwargs: flashes.append(kwargs))
                check_checkout = load_function('app/utilities/support.py', 'check_order_children_gender', ns)
                self.assertFalse(check_checkout('clothes', NS(clothes=[item])))
                self.assertIn('A1', flashes[0]['message'])
                self.assertIn('недоступен', flashes[0]['message'])

    def test_card_validation_covers_all_subcategories_and_keeps_adults(self):
        ns = dict(settings=category_settings(), children_gender_error=children_gender_error,
                  CATEGORIES_COMMON={'clothes': {'title': 'clothes', 'has_subcategory': True}},
                  _is_valid_card_subcategory=lambda *args: True, CARD_FIELDS={},
                  trademark_matches_product_type=lambda *args: False, check_forbidden_words=lambda *args: None,
                  is_allowed_country_for_rd=lambda *args: True, clothes_tnved_content_error=lambda *args: None,
                  ValidatorProcessor=NS(check_tnveds=lambda **kwargs: False))
        validate = load_function('app/views/main/product_cards/support.py', 'validate_card_form', ns)
        for subcategory in SUBCATEGORIES:
            for kind in CHILDREN_MODE_UNAVAILABLE_TYPES.get(subcategory, ('ФУТБОЛКА',)):
                form = {'type': kind, 'gender': 'Муж.', 'is_children': 'yes'}
                with self.assertRaisesRegex(ValueError, 'детск'):
                    validate('clothes', subcategory, form)
                form['is_children'] = 'no'
                self.assertTrue(validate('clothes', subcategory, form))

    def test_excel_normalizes_allowed_children_and_rejects_unavailable_types(self):
        seen_genders = []
        ns = dict(settings=NS(Clothes=NS(UPLOAD_STANDART_ROW=7),
                              RZ_GENDERS_RD_LIST=('Детские', 'Мальчик', 'Девочка', 'Детск.')), copy=copy,
                  current_user=NS(role='manager', id=3, admin_parent_id=None),
                  parse_children_flag=parse_children_flag, children_gender_error=children_gender_error,
                  children_mode_unavailable=children_mode_unavailable,
                  val_error_start=lambda **kwargs: f"row {kwargs['row_num']} col {kwargs.get('col', '')}")
        validate = load_function('app/utilities/upload_order/upload_clothes.py', 'full_validate_standart', ns)
        stub = NS(**{name: lambda **kwargs: None for name in (
            'check_rows_cols', '_trademark', '_article', '_type', '_color', '_size_type', '_size',
            '_content', '_tnved', '_quantity', '_country')},
            _rd_general=lambda **kwargs: (None,) * 4,
            _gender=lambda **kwargs: seen_genders.append(kwargs['value']))
        def row(kind='ФУТБОЛКА', flag='Да'):
            return ['Бренд', 'A1', kind, 'БЕЛЫЙ', 'Муж.', 'РОССИЯ', '42',
                    'ХЛОПОК', '6100000000', '2', 'РОССИЯ', '', '', '', flag]
        for subcategory in SUBCATEGORIES:
            rows, errors = validate(stub, [row()], subcategory)
            self.assertEqual(errors, [])
            self.assertEqual(rows[0][4], 'Без указания пола')
            self.assertEqual(seen_genders[-1], 'Без указания пола')
            self.assertEqual(rows[0][14], 'yes')
            old_row = row()[:14]
            rows, errors = validate(stub, [old_row], subcategory)
            self.assertEqual(errors, [])
            self.assertEqual((rows[0][4], rows[0][14]), ('Муж.', 'no'))
        for subcategory, types in CHILDREN_MODE_UNAVAILABLE_TYPES.items():
            for kind in types:
                rows, errors = validate(stub, [row(kind)], subcategory)
                self.assertEqual(rows[0][4], 'Муж.')
                self.assertIn('row 7 col S', errors[0])
                self.assertIn('недоступен', errors[0])
                _, errors = validate(stub, [row(kind, 'Нет')], subcategory)
                self.assertEqual(errors, [])
        _, errors = validate(stub, [row(flag='неизвестно')], 'common')
        self.assertIn('row 7 col S', errors[0])

    def test_excel_saves_flag_without_moving_weight_or_sizes(self):
        ns = dict(datetime=datetime, Clothes=lambda **kwargs: NS(sizes_quantities=[], **kwargs),
                  ClothesQuantitySize=lambda **kwargs: NS(**kwargs),
                  ClothesSubcategories=NS(**{name: NS(value=name) for name in SUBCATEGORIES}),
                  settings=category_settings(), append_or_merge_position=lambda items, item, category: items.append(item))
        save = load_function('app/utilities/upload_order/upload_saving_uts.py', 'upload_clothes_st', ns)
        for subcategory in SUBCATEGORIES:
            order = NS(clothes=[])
            save([['Бренд', 'A1', 'ФУТБОЛКА', 'БЕЛЫЙ', 'Без указания пола', 'РОССИЯ', '42',
                   'ХЛОПОК', '6100000000', '2', 'РОССИЯ', '', '', '', 'yes', 250]], order, subcategory)
            item = order.clothes[0]
            self.assertTrue(item.is_children)
            self.assertEqual(item.weight_grams, 250)
            self.assertEqual((item.sizes_quantities[0].size, item.sizes_quantities[0].quantity), ('42', '2'))

    def test_excel_reader_supports_new_and_old_headers(self):
        import pandas as pd
        columns = [f'column_{index}' for index in range(20)]
        columns[18] = 'Детская одежда'
        frame = pd.DataFrame([[None] * 20 for _ in range(7)], columns=columns)
        frame.iloc[4, 5] = 'выберите ВИД Одежды из выпадающего списка или со второго листа (справочник)'
        frame.iloc[5, 2:17] = ['Бренд', None, 'A1', 'ФУТБОЛКА', 'БЕЛЫЙ', 'Муж.',
                               'РОССИЯ', '42', 'ХЛОПОК', '6100000000', '2', 'РОССИЯ', '', '', '']
        frame.iloc[5, 18] = 'Да'
        frame.iloc[5, 17] = 250
        ns = dict(settings=NS(ORDER_LIMIT_UPLOAD_ARTICLES=100, ORDER_LIMIT_ARTICLES=100),
                  UploadClothes=NS(ValidateStandart=lambda: NS(
                      full_validate_standart=lambda order_list, subcategory: order_list)))
        read = load_function('app/utilities/upload_order/upload_clothes.py', 'get_article_info_standart', ns)
        instance = NS(df=frame, subcategory='common')
        self.assertEqual(read(instance)[0][14], 'Да')
        self.assertEqual(instance.data_row_indexes, [5])
        instance.df = frame.drop(columns='Детская одежда')
        self.assertEqual(read(instance)[0][14], '')


if __name__ == '__main__':
    unittest.main()
