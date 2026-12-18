"""Generated uploads: legacy layout, current dictionaries and importer compatibility."""

import ast
import importlib.util
import json
import sys
import unittest
from copy import copy
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from xml.etree.ElementTree import fromstring

from flask import Flask, send_file

import pandas as pd
from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.formula.translate import Translator
from openpyxl.styles import Alignment
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
from utilities.excel_templates import generate_template
from utilities.excel_templates.renderer import (
    LAST_DATA_ROW, TEMPLATE_FILENAMES,
    Reference, TemplateCatalogs, build_workbook,
)
from utilities.excel_templates.presentation import FONT_NAME, HEADER_COLOR, INPUT_COLOR, EXAMPLE_COLOR, CALCULATED_COLOR


def catalogs(key):
    """Small catalogs intentionally differing from the historical files."""
    if key == 'shoes':
        fields = [('types', 'F', 'B'), ('colors', 'G', 'B'), ('sizes', 'H', 'B'),
                  ('materials', 'IJ', 'B'), ('bottom', 'K', 'B'), ('genders', 'O', 'B'),
                  ('countries', 'T', 'B'), ('rd', 'U', 'B')]
    elif key == 'parfum':
        fields = [('volumes', 'D', 'E'), ('packages', 'F', 'F'), ('materials', 'G', 'G'),
                  ('types', 'H', 'H'), ('countries', 'K', 'I'), ('rd', 'L', 'J')]
    elif key == 'linen':
        fields = [('types', 'F', 'D'), ('colors', 'G', 'E'), ('ages', 'H', 'F'),
                  ('textiles', 'I', 'G'), ('countries', 'O', 'H'), ('rd', 'P', 'I')]
    else:
        columns = 'ABCDEF' if key == 'socks' else 'DEFGHI'
        fields = [(name, column, ref) for name, column, ref in zip(
            ('types', 'colors', 'genders', 'size_types', 'countries', 'rd'), 'FGHINO', columns)]
        if key == 'socks':
            fields.append(('children', 'S', 'G'))
        else:
            fields.append(('children', 'S', 'J'))
    return TemplateCatalogs(
        tuple(Reference(name, name, tuple(columns), ref,
                        ('Да', 'Нет') if name == 'children' else ('Новое значение', 'Второе значение'))
              for name, columns, ref in fields),
        (('Новый вид', 'Жен.', '0123456789', 'Описание'),),
    )


def generated_workbook(key, **reference_values):
    """In-memory fixtures shared with category tests; no local XLSX required."""
    fixture = catalogs(key)
    references = tuple(replace(reference, values=tuple(reference_values.get(reference.key, reference.values)))
                       for reference in fixture.references)
    return build_workbook(key, replace(fixture, references=references))


def layout_contract(key):
    folder = ROOT / 'app/utilities/excel_templates/layouts'
    return (json.loads((folder / f'{key}.json').read_text()),
            json.loads((folder / 'styles.json').read_text()))


class GeneratedExcelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = {key: build_workbook(key, catalogs(key)).getvalue() for key in TEMPLATE_FILENAMES}

    def test_headers_examples_sizes_and_geometry_match_layout_contract(self):
        for key in TEMPLATE_FILENAMES:
            with self.subTest(template=key):
                layout, styles = layout_contract(key)
                expected = layout['sheets'][0]
                cells = {coordinate: (value, style) for coordinate, value, style in expected['cells']}
                generated = load_workbook(BytesIO(self.files[key]))
                self.assertEqual(generated.sheetnames, ['Данные', 'Справочники',
                                 *[sheet['name'] for sheet in layout['sheets'][1:]], 'ТНВЭД'])
                self.assertEqual(set(map(str, generated['Данные'].merged_cells.ranges)),
                                 set(expected['merges']))
                data = generated['Данные']
                for row in data.iter_rows(max_row=8):
                    for cell in row:
                        value, style = cells.get(cell.coordinate, (None, expected['default_style']))
                        self.assertEqual(cell.value, value, cell.coordinate)
                        if isinstance(cell, MergedCell):
                            continue
                        self.assertEqual(cell.number_format, styles[style]['number_format'], cell.coordinate)
                        self.assertEqual(copy(cell.alignment), Alignment.from_tree(fromstring(styles[style]['alignment'])), cell.coordinate)
                for dimension in expected['columns']:
                    column = get_column_letter(dimension['min'])
                    self.assertEqual(data.column_dimensions[column].width, dimension['width'])
                heights = dict(expected['rows'])
                for row in range(1, 9):
                    self.assertEqual(data.row_dimensions[row].height, heights.get(row, {}).get('ht'))
                for sheet in layout['sheets'][1:]:
                    values = {coordinate: value for coordinate, value, _ in sheet['cells']}
                    for row in generated[sheet['name']]:
                        for cell in row:
                            self.assertEqual(cell.value, values.get(cell.coordinate), cell.coordinate)

    def test_every_template_uses_one_theme_and_keeps_yellow_input_fields(self):
        for key, content in self.files.items():
            with self.subTest(template=key):
                book = load_workbook(BytesIO(content))
                data = book['Данные']
                self.assertEqual(data['A1'].fill.fgColor.rgb[-6:], HEADER_COLOR)
                self.assertEqual(data['C7'].fill.fgColor.rgb[-6:], EXAMPLE_COLOR)
                self.assertEqual(data['C8'].fill.fgColor.rgb[-6:], EXAMPLE_COLOR)
                self.assertEqual(data['C1608'].fill.fgColor.rgb[-6:], INPUT_COLOR)
                self.assertEqual(data['B1608'].fill.fgColor.rgb[-6:], CALCULATED_COLOR)
                for sheet in book:
                    self.assertFalse(sheet.sheet_view.showGridLines)
                    for row in sheet:
                        for cell in row:
                            if cell.value is not None and not isinstance(cell, MergedCell):
                                self.assertEqual(cell.font.name, FONT_NAME, (sheet.title, cell.coordinate))


    def test_validations_cover_all_data_rows_and_resolve_to_current_catalogs(self):
        for key, content in self.files.items():
            with self.subTest(template=key):
                book = load_workbook(BytesIO(content))
                sheet = book['Данные']
                self.assertEqual(sheet.max_row, LAST_DATA_ROW)
                validations = sheet.data_validations.dataValidation
                for validation in validations:
                    for area in validation.sqref.ranges:
                        self.assertEqual((area.min_row, area.max_row), (7, 1608))
                for reference in catalogs(key).references:
                    for column in reference.data_columns:
                        matches = [v for v in validations if v.type == 'list' and f'{column}1608' in v]
                        self.assertEqual(len(matches), 1)
                        self.assertIn(f'{column}7', matches[0])
                        self.assertNotIn(f'{column}1609', matches[0])
                        dest_sheet, address = next(book.defined_names[matches[0].formula1].destinations)
                        values = tuple(c.value for row in book[dest_sheet][address] for c in row)
                        self.assertEqual(values, reference.values)
                weight = next(c.column_letter for c in sheet[1] if c.value == 'Вес в граммах')
                rule = next(v for v in validations if f'{weight}1608' in v)
                self.assertEqual((rule.type, rule.operator, rule.formula1), ('whole', 'greaterThan', '0'))

    def test_formulas_and_socks_named_ranges_survive_last_row(self):
        for key, content in self.files.items():
            with self.subTest(template=key):
                book = load_workbook(BytesIO(content))
                first = book['Данные']['B9']
                last = book['Данные']['B1608']
                # Perfume used to stop generating descriptions after the examples.
                if key != 'parfum':
                    self.assertEqual(last.value, Translator(first.value, origin='B9').translate_formula('B1608'))
                    self.assertEqual(last.data_type, 'f')
                if key == 'socks':
                    for name in ('SocksChildNumeric', 'SocksChildMonths'):
                        self.assertIn(name, last.value)
                        destination, address = next(book.defined_names[name].destinations)
                        self.assertIn(destination, book.sheetnames)
                        self.assertTrue(any(c.value for row in book[destination][address] for c in row))
                if key == 'gloves':
                    rule = next(v for v in book['Данные'].data_validations.dataValidation if 'J1608' in v)
                    self.assertEqual(rule.type, 'custom')
                    self.assertIn('ОБХВАТ ЛАДОНИ', rule.formula1)

    def test_tnved_codes_remain_text_and_catalog_entries_cannot_become_formulas(self):
        fixture = catalogs('clothes')
        reference = Reference('types', 'Вид', ('F',), 'D', ('=1+1', '+123'))
        book = load_workbook(build_workbook('clothes', TemplateCatalogs((reference,), fixture.tnved_rows)))
        self.assertEqual(book['ТНВЭД']['C2'].value, '0123456789')
        self.assertEqual(book['ТНВЭД']['C2'].data_type, 's')
        self.assertEqual(book['Справочники']['D2'].value, '=1+1')
        self.assertEqual(book['Справочники']['D2'].data_type, 's')

    def test_existing_importers_can_read_first_and_last_rows_without_column_changes(self):
        for key, content in self.files.items():
            with self.subTest(template=key):
                category = key if key in ('shoes', 'linen', 'parfum', 'socks') else 'clothes'
                source = ast.parse((ROOT / f'app/utilities/upload_order/upload_{category}.py').read_text())
                cls = next(node for node in source.body if isinstance(node, ast.ClassDef) and node.name == f'Upload{category.capitalize()}')
                method = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == 'get_article_info_standart')
                method.decorator_list = []
                book = load_workbook(BytesIO(content))
                sheet = book['Данные']
                for row in (7, 8):
                    for cell in sheet[row]:
                        cell.value = None
                # Distinct values reveal shifts or dropped fields in the real parser.
                for row in (7, 1608):
                    for column in range(1, sheet.max_column + 1):
                        sheet.cell(row, column, f'{row}:{column}')
                stream = BytesIO()
                book.save(stream)
                stream.seek(0)
                namespace = {'settings': SimpleNamespace(ORDER_LIMIT_UPLOAD_ARTICLES=1700, ORDER_LIMIT_ARTICLES=1600)}
                exec(compile(ast.Module(body=[method], type_ignores=[]), '<existing importer>', 'exec'), namespace)
                capture = SimpleNamespace(full_validate_standart=lambda order_list, **kwargs: (order_list, []))
                namespace[cls.name] = SimpleNamespace(ValidateStandart=lambda: capture, ValidateParfum=lambda: capture)
                uploader = SimpleNamespace(df=pd.read_excel(stream, sheet_name='Данные'), subcategory=key,
                                           ValidateStandart=lambda: capture, ValidateParfum=lambda: capture)
                rows, errors = namespace['get_article_info_standart'](uploader)
                self.assertEqual(errors, [])
                self.assertEqual(len(rows), 2)
                self.assertEqual(rows[0][0], '7:3')
                self.assertEqual(rows[1][0], '1608:3')
                self.assertEqual(uploader.data_row_indexes, [5, 1606])
                self.assertEqual(uploader.df.loc[1606, 'Вес в граммах'], f'1608:{next(c.column for c in sheet[1] if c.value == "Вес в граммах")}')
                if key in ('clothes', 'underwear', 'swimming_accessories', 'hats', 'gloves', 'shawls', 'socks'):
                    self.assertEqual(rows[1][-1], '1608:19')

    def test_generated_clothes_reach_real_children_validation_and_keep_weight_column(self):
        from utilities.children_gender import (
            CHILDREN_MODE_UNAVAILABLE_TYPES, children_gender_error, children_mode_unavailable,
            parse_children_flag,
        )
        source = ast.parse((ROOT / 'app/utilities/upload_order/upload_clothes.py').read_text())
        namespace = dict(
            settings=SimpleNamespace(ORDER_LIMIT_UPLOAD_ARTICLES=1700, ORDER_LIMIT_ARTICLES=1600,
                                     Clothes=SimpleNamespace(UPLOAD_STANDART_ROW=7),
                                     RZ_GENDERS_RD_LIST=('Детские', 'Мальчик', 'Девочка', 'Детск.')),
            current_user=SimpleNamespace(role='manager', id=3, admin_parent_id=None), copy=copy,
            parse_children_flag=parse_children_flag, children_gender_error=children_gender_error,
            children_mode_unavailable=children_mode_unavailable,
            val_error_start=lambda **kwargs: f"строка {kwargs['row_num']}, колонка {kwargs.get('col', '')}",
        )
        for name in ('get_article_info_standart', 'full_validate_standart'):
            node = next(n for n in ast.walk(source) if isinstance(n, ast.FunctionDef) and n.name == name)
            node.decorator_list = []
            exec(compile(ast.Module(body=[node], type_ignores=[]), '<clothes importer>', 'exec'), namespace)
        # Other field rules are independent of this integration check. Keep the
        # real flag parsing, gender normalization and unavailable-type rejection.
        validator = SimpleNamespace(**{name: lambda **kwargs: None for name in (
            'check_rows_cols', '_trademark', '_article', '_type', '_color', '_gender', '_size_type',
            '_size', '_content', '_tnved', '_quantity', '_country')},
            _rd_general=lambda **kwargs: (None,) * 4)
        validator.full_validate_standart = lambda order_list, subcategory: namespace['full_validate_standart'](
            validator, order_list, subcategory)
        namespace['UploadClothes'] = SimpleNamespace(ValidateStandart=lambda: validator)

        def read(book, key):
            stream = BytesIO()
            book.save(stream)
            stream.seek(0)
            uploader = SimpleNamespace(df=pd.read_excel(stream, sheet_name='Данные'),
                                       subcategory='common' if key == 'clothes' else key)
            rows, errors = namespace['get_article_info_standart'](uploader)
            self.assertEqual(uploader.df.loc[5, 'Вес в граммах'], 250)
            return rows, errors

        for key in ('clothes', 'underwear', 'swimming_accessories', 'hats', 'gloves', 'shawls'):
            with self.subTest(template=key):
                book = load_workbook(BytesIO(self.files[key]))
                data = book['Данные']
                self.assertEqual(data['S1'].value, 'Детская одежда')
                self.assertEqual(data['R1'].value, 'Вес в граммах')
                self.assertEqual(data['S1608'].fill.fgColor.rgb[-6:], INPUT_COLOR)
                data['F7'], data['H7'], data['R7'], data['S7'] = 'ФУТБОЛКА', 'Муж.', 250, 'Да'
                data['F8'], data['H8'], data['S8'] = 'ФУТБОЛКА', 'Муж.', 'Нет'
                rows, errors = read(book, key)
                self.assertEqual(errors, [])
                self.assertEqual((rows[0][4], rows[0][14]), ('Без указания пола', 'yes'))
                self.assertEqual((rows[1][4], rows[1][14]), ('Муж.', 'no'))
                for kind in CHILDREN_MODE_UNAVAILABLE_TYPES.get('common' if key == 'clothes' else key, ()):
                    data['F7'] = kind
                    rows, errors = read(book, key)
                    self.assertIn('колонка S', errors[0])
                    self.assertIn('детский режим недоступен', errors[0])
                    self.assertEqual(rows[0][4], 'Муж.')
                data['F7'], data['S7'] = 'ФУТБОЛКА', 'неверный флаг'
                _, errors = read(book, key)
                self.assertIn('колонка S', errors[0])
                # Previously downloaded templates without S retain the adult mode.
                data.delete_cols(19)
                rows, errors = read(book, key)
                self.assertEqual(errors, [])
                self.assertEqual((rows[0][4], rows[0][14]), ('Муж.', 'no'))
                book.close()

    def test_unrelated_downloads_do_not_load_catalogs_and_unknown_keys_fail(self):
        for filename in ('Инструкция_загрузка_excel_заказа.docx', '../одежда_по каждому размеру.xlsx',
                         'обувь_по коробам.xlsx', 'парфюм_по наборам.xlsx', 'белье_по комплектам.xlsx'):
            self.assertIsNone(generate_template(filename))
        with self.assertRaises(ValueError):
            build_workbook('../clothes', catalogs('clothes'))
        with self.assertRaises(ValueError):
            build_workbook('clothes', TemplateCatalogs((Reference('empty', 'Пусто', ('F',), 'D', ()),), ()))

    def test_both_download_routes_send_generated_files_and_preserve_other_downloads(self):
        app = Flask(__name__)
        for path, name in (('app/views/main/main.py', 'download_template_table'),
                           ('app/views/main/requests_common.py', 'download_file')):
            tree = ast.parse((ROOT / path).read_text())
            function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name)
            decorators = [ast.unparse(node) for node in function.decorator_list]
            self.assertIn('login_required', decorators)
            self.assertIn('user_activated', decorators)
            function.decorator_list = []
            calls = []
            def generated(filename):
                calls.append(filename)
                return BytesIO(b'generated workbook') if filename.endswith('.xlsx') else None
            fallback = lambda *args, **kwargs: 'static download'
            namespace = dict(generate_template=generated, send_file=send_file, send_from_directory=fallback,
                             settings=SimpleNamespace(DOWNLOAD_DIR='/tmp'))
            exec(compile(ast.Module(body=[function], type_ignores=[]), path, 'exec'), namespace)
            for query in ('', '?appearance=new', '?appearance=old', '?appearance=unknown'):
                with self.subTest(route=name, query=query), app.test_request_context('/' + query), \
                        patch('utilities.excel_templates.generate_template', generated):
                    response = namespace[name](TEMPLATE_FILENAMES['clothes'])
                    self.assertEqual(response.mimetype, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
                    self.assertIn('attachment', response.headers['Content-Disposition'])
                    self.assertEqual(response.cache_control.max_age, 0)
                    response.direct_passthrough = False
                    self.assertEqual(response.get_data(), b'generated workbook')
                    response.close()
                    self.assertEqual(calls[-1], TEMPLATE_FILENAMES['clothes'])
                    for filename in ('instruction.docx', 'инструкция по упд.pdf'):
                        self.assertEqual(namespace[name](filename), 'static download')


class CatalogAdapterTests(unittest.TestCase):
    def test_adapters_use_current_catalogs_and_keep_category_specific_rules(self):
        clothes = SimpleNamespace(GENDERS=('Жен.', 'Муж.', 'Унисекс', 'Без указания пола'),
                                  CLOTHES_SIZE_TYPES=['РОССИЯ', 'МЕЖДУНАРОДНЫЙ', 'РОСТ'],
                                  ROST_SIZE_TYPE='РОСТ', PALM_CIRCUMFERENCE_SIZE_TYPE='ОБХВАТ ЛАДОНИ',
                                  LENGTH_WIDTH_SIZE_TYPE='ДЛИНА-ШИРИНА')
        settings = SimpleNamespace(
            RD_TYPES=('Декларация соответствия', 'Сертификат'), Clothes=clothes,
            Socks=SimpleNamespace(TYPES=['НОСКИ', 'ГИДРОНОСКИ'], SOCKS_TNVED_DICT={
                                      'НОСКИ': (('6115950000',), (('6115950000', 'Носки'),)),
                                      'ГИДРОНОСКИ': (('6115969900',), (('6115969900', 'Гидроноски'),))},
                                  GENDERS=clothes.GENDERS, SIZE_TYPES_ALL=['РОССИЯ', 'month', 'years']),
            Shoes=SimpleNamespace(TYPES=['БОТИНКИ'], SIZES_ALL=['38'], MATERIALS_UP_LINEN=['КОЖА'],
                                  MATERIALS_BOTTOM=['РЕЗИНА'], GENDERS=['Женские'], TNVEDS_ALL=['6401100000']),
            Linen=SimpleNamespace(TYPES_UPLOAD=['ПРОСТЫНЯ'], CUSTOMER_AGES=['ВЗРОСЛЫЙ'],
                                  TEXTILE_TYPES=['АТЛАС'], TNVED_ALL=['6302100001']),
            Parfum=SimpleNamespace(VOLUMES=['мл'], PACKAGE_TYPES=['ФЛАКОН'], MATERIAL_PACKAGES=['СТЕКЛО'],
                                   TYPES=['ДУХИ', 'ДУШИСТАЯ ВОДА'], TNVED_CODE=['3303001000']),
        )
        runtime = SimpleNamespace(
            get_colors=lambda: ['НОВЫЙ ЦВЕТ'], get_all_countries=lambda: ['РОССИЯ', 'КИТАЙ'],
            get_rd_countries=lambda category: ['РОССИЯ'],
            get_clothes_tnved_types=lambda subcategory: ['НОВЫЙ ВИД'],
            get_clothes_tnved_genders=lambda subcategory, name: ['Жен.'],
            get_clothes_tnved_pairs=lambda subcategory, name, gender: [('0123456789', 'Новое описание')],
        )
        spec = importlib.util.spec_from_file_location('utilities.excel_templates._test_catalogs',
                                                      ROOT / 'app/utilities/excel_templates/catalogs.py')
        adapter = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'config': SimpleNamespace(settings=settings), 'tezaurus.runtime_catalogs': runtime}):
            spec.loader.exec_module(adapter)
            for key in TEMPLATE_FILENAMES:
                with self.subTest(template=key):
                    result = adapter.get_template_catalogs(key)
                    refs = {reference.key: reference.values for reference in result.references}
                    self.assertTrue(all(refs.values()))
                    self.assertEqual(refs['countries'], ('РОССИЯ', 'КИТАЙ'))
                    if key != 'parfum':
                        self.assertEqual(refs['colors'], ('НОВЫЙ ЦВЕТ',))
                    if key in ('clothes', 'underwear'):
                        self.assertEqual(refs['types'], ('НОВЫЙ ВИД',))
                        self.assertEqual(result.tnved_rows, (('НОВЫЙ ВИД', 'Жен.', '0123456789', 'Новое описание'),))
                    if key in ('clothes', 'underwear', 'swimming_accessories', 'hats', 'gloves', 'shawls', 'socks'):
                        self.assertEqual(refs['children'], ('Да', 'Нет'))
                    if key in ('hats', 'gloves', 'shawls'):
                        self.assertNotIn('РОСТ', refs['size_types'])
                    if key == 'gloves':
                        self.assertIn('ОБХВАТ ЛАДОНИ', refs['size_types'])
                    if key == 'shawls':
                        self.assertIn('ДЛИНА-ШИРИНА', refs['size_types'])
                    if key == 'linen':
                        self.assertNotIn('КОМПЛЕКТ ПОСТЕЛЬНОГО БЕЛЬЯ', refs['types'])
                    if key == 'socks':
                        examples = dict(result.example_updates)
                        self.assertEqual((examples['F7'], examples['F8']), ('НОСКИ', 'ГИДРОНОСКИ'))
                        self.assertEqual((examples['L7'], examples['L8']), ('6115950000', '6115969900'))
                        self.assertEqual(examples['J7'], '18')
                        self.assertEqual(examples['H7'], 'Без указания пола')
                    if key == 'parfum':
                        examples = dict(result.example_updates)
                        self.assertEqual((examples['H7'], examples['H8']), ('ДУХИ', 'ДУШИСТАЯ ВОДА'))


if __name__ == '__main__':
    unittest.main()
