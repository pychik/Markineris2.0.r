"""Glove size validation and copying, without a database connection."""
from app.utilities.children_gender import children_gender_error
import ast
import re
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Optional

from test_children_clothes import load_function

ROOT = Path(__file__).resolve().parents[1]


class SizeTypeException(Exception):
    pass


class GlovesSizesTests(unittest.TestCase):
    def setUp(self):
        self.clothes_settings = NS(
            DEFAULT_SIZE_TYPE='РОССИЯ', INTERNATIONAL_SIZE_TYPE='МЕЖДУНАРОДНЫЙ',
            PALM_CIRCUMFERENCE_SIZE_TYPE='ОБХВАТ ЛАДОНИ', LENGTH_WIDTH_SIZE_TYPE='ДЛИНА-ШИРИНА',
            ROST_SIZE_TYPE='РОСТ', CLOTHES_ST_RUSSIA=('18', '20', '22'),
            SIZE_ALL_DICT={'РОССИЯ': (), 'МЕЖДУНАРОДНЫЙ': (), 'ОСОБЫЕ_РАЗМЕРЫ': ()},
            CATEGORY='одежда', UPLOAD_STANDART_ROW=7, UPLOAD_SIZE_ERROR='Неверный размер',
            UNITE_SIZE_VALUE='ONE SIZE',
        )
        self.ns = dict(re=re, settings=NS(Clothes=self.clothes_settings), SizeTypeException=SizeTypeException)
        self.validate = load_function('app/utilities/saving_helpers.py', 'validate_gloves_size', self.ns)
        self.ns.update(validate_clothes_size_type_for_subcategory=lambda *args: None,
                       is_length_width_size_type=lambda kind: kind == 'ДЛИНА-ШИРИНА')
        self.get_type = load_function('app/utilities/saving_helpers.py', 'get_clothes_size_type', self.ns)

    def test_numeric_boundaries_and_units(self):
        for kind, good, bad in [
            ('РОССИЯ', ['0', '12', '7'], ['7.5', '7,5', '-1', '12.5', '18', '8-10', 'ONE SIZE', '8 см', '']),
            ('ОБХВАТ ЛАДОНИ', ['8', '30', '20'], ['20.5', '20,5', '7.5', '31', '8-10', '20 см', 'ONE SIZE', 'NaN', '']),
        ]:
            for size in good:
                with self.subTest(kind=kind, size=size):
                    self.assertEqual(self.get_type(size, kind, 'gloves'), kind)
            for size in bad:
                with self.subTest(kind=kind, size=size), self.assertRaises(SizeTypeException):
                    self.get_type(size, kind, 'gloves')

    def test_other_subcategories_and_international_unchanged(self):
        self.assertEqual(self.get_type('18', 'РОССИЯ', 'common'), 'РОССИЯ')
        with self.assertRaises(SizeTypeException):
            self.get_type('20', 'ОБХВАТ ЛАДОНИ', 'common')
        for size in ['S', 'ONE SIZE', '7.5']:
            self.assertEqual(self.get_type(size, 'МЕЖДУНАРОДНЫЙ', 'gloves'), 'МЕЖДУНАРОДНЫЙ')

    def test_excel_validation_uses_same_rules(self):
        self.ns.update(Optional=Optional, val_error_start=lambda **kw: 'J7')
        check = load_function('app/utilities/upload_order/upload_clothes.py', '_size', self.ns, 'ValidateClothesMixin')
        for kind, size, valid in [('РОССИЯ', '0', True), ('РОССИЯ', '18', False),
                                  ('ОБХВАТ ЛАДОНИ', '30', True), ('ОБХВАТ ЛАДОНИ', '20 см', False),
                                  ('ОБХВАТ ЛАДОНИ', '20.5', False), ('РОССИЯ', '7,5', False)]:
            rows = [[None] * 14]
            result = check(size, kind, 7, 'J', 6, rows, 'gloves')
            self.assertEqual(result is None, valid)
            if valid:
                self.assertEqual(rows[0][6], size)

    def compatibility(self):
        self.ns.update(
            ClothesSubcategories=NS(**{key: NS(value=key) for key in ('gloves', 'common', 'underwear', 'hats', 'shawls', 'swimming_accessories')}),
            GLOVES_TNVEDS=('4203299000',), GLOVES_TYPES=('ПЕРЧАТКИ',),
            clothes_tnved_content_error=lambda *args: None,
            _check_country_by_rd=lambda item: None,
            _append_err=lambda base, err: base,
        )
        self.ns['children_gender_error'] = children_gender_error
        return load_function('app/utilities/helpers/helpers_checks.py', '_check_clothes_compatibility', self.ns)

    def position(self, article, sizes):
        return NS(article=article, type='ПЕРЧАТКИ', gender='Унисекс', tnved_code='4203299000',
                  subcategory='gloves', content='КОЖА', weight_grams=100, trademark='Тест',
                  color='ЧЕРНЫЙ', box_quantity=1, is_children=False, country='КИТАЙ',
                  article_price=100, tax=22, rd_type=None, rd_name='', rd_date=None,
                  fast_order_company_id=None,
                  sizes_quantities=[NS(id=i, size=size, size_type=kind, quantity=2)
                                    for i, (size, kind) in enumerate(sizes, 1)])

    def test_copy_excludes_entire_position(self):
        flashes = []
        def merge(target, item, category, old_sq_map, source_size_pairs):
            target.append(item)
            old_sq_map.update(source_size_pairs)
        self.ns.update(
            _check_clothes_compatibility=self.compatibility(), Clothes=NS, Order=NS, AggrOrder=NS,
            ClothesQuantitySize=NS, AggrClothesSize=NS,
            normalize_length_width_size_type=lambda value: value,
            normalize_length_width_size_value=lambda value, kind: value,
            _copy_pc_approval_flag=lambda *args: False,
            normalize_trademark_placeholder=lambda value: value,
            normalize_article_placeholder=lambda value: value,
            normalize_clothes_type_for_subcategory=lambda value, subcategory: value,
            rd_name_clean=lambda value: value or '', append_or_merge_position=merge,
            flash=lambda **kw: flashes.append(kw),
        )
        # A lightweight constructor supplies the relationship on a new set.
        self.ns['AggrOrder'] = lambda **kw: NS(**kw, aggr_clothes_sizes=[])
        copy_order = load_function('app/utilities/saving_uts.py', 'save_copy_order_clothes', self.ns)
        bad = self.position('BAD', [('10', 'РОССИЯ'), ('18', 'РОССИЯ')])
        good = self.position('GOOD', [('20', 'ОБХВАТ ЛАДОНИ')])
        good.sizes_quantities[0].id = 3
        order = NS(clothes=[])
        self.assertIs(copy_order([bad, good], order), order)
        self.assertEqual([item.article for item in order.clothes], ['GOOD'])
        self.assertIn('18', flashes[0]['message'])
        self.assertEqual(len(bad.sizes_quantities), 2)  # Source order is untouched.
        with self.assertRaisesRegex(Exception, 'ни одной позиции'):
            copy_order([bad], NS(clothes=[]))

    def test_export_keeps_plain_size_and_type_in_separate_columns(self):
        from datetime import datetime
        processor = NS(placeholder_export_value=lambda value, field: value,
                       eatp=lambda value, field_type: value,
                       normalize_length_width_size_type_for_export=lambda value: value,
                       normalize_length_width_size_for_export=lambda value, kind: value,
                       normalize_export_content=lambda value: value)
        self.clothes_settings.NUMBER_STANDART = 'ТР ТС 017/2011'
        self.clothes_settings.CHILDREN_NUMBER_STANDART = 'ТР ТС 007/2011'
        self.ns.update(datetime=datetime, OrdersProcessor=processor,
                       resolve_clothes_category_code=lambda value: 'test',
                       ClothesProcessor=NS(get_gender_dec=lambda **kwargs: 'мужские', get_gender=lambda gender: gender))
        self.ns['settings'].COUNTRIES_INNER = ()
        export = load_function('app/utilities/download.py', 'prepare_ext_data', self.ns, 'ClothesProcessor')
        position = self.position('A1', [('12', 'РОССИЯ'), ('20', 'ОБХВАТ ЛАДОНИ')])
        rows, _, _ = export([position])
        self.assertEqual([(row[9], row[10]) for row in rows], [('РОССИЯ', '12'), ('ОБХВАТ ЛАДОНИ', '20')])
        for row, size in zip(rows, ['12', '20']):
            self.assertTrue(row[2].endswith('р. ' + size))
            self.assertNotIn('см', row[2])

    def test_046_exports_temporary_palm_code(self):
        from datetime import datetime
        tree = ast.parse((ROOT / 'app/utilities/param_lists.py').read_text())
        size_codes = ast.literal_eval(next(node.value for node in tree.body
                                          if isinstance(node, ast.AnnAssign) and node.target.id == 'CLOTHES_ST_DICT'))
        self.clothes_settings.SYZE_TYPES_CODES = size_codes
        self.clothes_settings.TYPES_CODES = {'ПЕРЧАТКИ': '<4080000006> ПЕРЧАТКИ'}
        self.ns['settings'].COUNTRIES_CODES = {'КИТАЙ': '<156> КИТАЙ'}
        self.ns['settings'].COUNTRIES_INNER = ()
        self.ns.update(
            datetime=datetime, resolve_clothes_category_code=lambda value: 'test',
            OrdersProcessor=NS(placeholder_export_value=lambda value, field: value,
                               eatp=lambda value, field_type: value,
                               normalize_length_width_size_type_for_export=lambda value: value,
                               normalize_length_width_size_for_export=lambda value, kind: value,
                               normalize_export_content=lambda value: value),
            ClothesProcessor=NS(get_gender_dec=lambda **kwargs: 'мужские', get_gender_046=lambda gender: gender),
        )
        export = load_function('app/utilities/download.py', 'prepare_ext_data', self.ns, 'ClothesProcessor')
        position = self.position('A1', [('12', 'РОССИЯ'), ('20', 'ОБХВАТ ЛАДОНИ'), ('XL', 'МЕЖДУНАРОДНЫЙ')])
        rows, _, _ = export([position], flag_046=True)
        self.assertEqual([(row[12], row[13]) for row in rows],
                         [('<1764000029> РОССИЯ', '12'), ('<-> ОБХВАТ ЛАДОНИ', '20'),
                          ('<1764000037> МЕЖДУНАРОДНЫЙ', 'XL')])
        self.assertTrue(rows[1][4].endswith('р. 20'))

    def test_excel_template_has_type_ranges_and_valid_examples(self):
        from openpyxl import load_workbook
        from app.utilities.clothes_tnved_content import clothes_tnved_content_error
        from test_excel_templates import generated_workbook
        workbook = load_workbook(generated_workbook(
            'gloves', size_types=('РОССИЯ', 'ОБХВАТ ЛАДОНИ', 'МЕЖДУНАРОДНЫЙ')))
        self.assertEqual(workbook['Справочники']['G3'].value, 'ОБХВАТ ЛАДОНИ')
        sheet = workbook['Справочник размеров одежды']
        self.assertEqual([sheet.cell(row, 3).value for row in range(3, 16)], [str(i) for i in range(13)])
        for row in (7, 8):
            data = workbook['Данные']
            self.assertTrue(self.validate(data.cell(row, 10).value, data.cell(row, 9).value, 'gloves'))
            self.assertIsNone(clothes_tnved_content_error(data.cell(row, 12).value, data.cell(row, 11).value))
        workbook.close()


if __name__ == '__main__':
    unittest.main()
