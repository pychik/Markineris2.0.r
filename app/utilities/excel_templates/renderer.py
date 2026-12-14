"""Excel presentation and validation; independent of Flask and catalog storage."""

import json
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from xml.etree.ElementTree import fromstring

from openpyxl import Workbook
from openpyxl.formula.translate import Translator
from openpyxl.styles import Alignment, Border, Fill, Font, NamedStyle, Protection
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.dimensions import ColumnDimension, RowDimension, SheetFormatProperties
from openpyxl.worksheet.page import PageMargins, PrintOptions, PrintPageSetup
from openpyxl.worksheet.properties import WorksheetProperties
from openpyxl.worksheet.views import SheetView, SheetViewList

from .presentation import apply_presentation

FIRST_DATA_ROW = 7
LAST_DATA_ROW = 1608
LAYOUT_DIR = Path(__file__).with_name('layouts')
TEMPLATE_FILENAMES = {
    'shoes': 'обувь_по каждому размеру.xlsx',
    'clothes': 'одежда_по каждому размеру.xlsx',
    'underwear': 'нижнее белье_по каждому размеру.xlsx',
    'swimming_accessories': 'купальные принадлежности_по каждому размеру.xlsx',
    'hats': 'шляпы_по каждому размеру.xlsx',
    'gloves': 'перчатки_по каждому размеру.xlsx',
    'shawls': 'шали_по каждому размеру.xlsx',
    'socks': 'носки_по каждому размеру.xlsx',
    'linen': 'белье_по каждому размеру.xlsx',
    'parfum': 'парфюм_по каждой позиции.xlsx',
}


@dataclass(frozen=True)
class Reference:
    key: str
    title: str
    data_columns: tuple[str, ...]
    reference_column: str
    values: tuple[str, ...]


@dataclass(frozen=True)
class TemplateCatalogs:
    references: tuple[Reference, ...]
    # Product type, display gender, ten-digit code, description.
    tnved_rows: tuple[tuple[str, str, str, str], ...]
    example_updates: tuple[tuple[str, str], ...] = ()


@lru_cache(maxsize=16)
def _layout(key):
    return json.loads((LAYOUT_DIR / f'{key}.json').read_text(encoding='utf-8'))


def _add_styles(book):
    classes = {'font': Font, 'fill': Fill, 'border': Border,
               'alignment': Alignment, 'protection': Protection}
    for index, value in enumerate(_layout('styles')):
        components = {key: cls.from_tree(fromstring(value[key])) for key, cls in classes.items()}
        book.add_named_style(NamedStyle(name=f'layout_{index}', number_format=value['number_format'], **components))


def _restore_sheet(book, layout):
    sheet = book.create_sheet(layout['name'])
    # Legacy workbooks use their own default font even for unstyled cells.
    if 'body' in layout:
        for row in sheet.iter_rows(max_row=8, max_col=layout['last_column']):
            for cell in row:
                cell.style = f"layout_{layout['default_style']}"
    for coordinate, value, style in layout['cells']:
        cell = sheet[coordinate]
        cell.value = value
        cell.style = f'layout_{style}'
    for dimensions in layout['columns']:
        dim = ColumnDimension(sheet, index=get_column_letter(dimensions['min']), **dimensions)
        sheet.column_dimensions[dim.index] = dim
    for row, dimensions in layout['rows']:
        sheet.row_dimensions[row] = RowDimension(sheet, index=row, **dimensions)
    for merged in layout['merges']:
        sheet.merge_cells(merged)
    sheet.views = SheetViewList(sheetView=[SheetView.from_tree(fromstring(layout['view']))])
    for key, attr, cls in (
        ('format', 'sheet_format', SheetFormatProperties),
        ('properties', 'sheet_properties', WorksheetProperties),
        ('page_margins', 'page_margins', PageMargins),
        ('page_setup', 'page_setup', PrintPageSetup),
        ('print_options', 'print_options', PrintOptions),
    ):
        setattr(sheet, attr, cls.from_tree(fromstring(layout[key])))
    sheet.sheet_state = layout['state']
    return sheet


def _fill_body(sheet, layout):
    for row in range(9, LAST_DATA_ROW + 1):
        sheet.row_dimensions[row].height = layout['body_height']
        for column, value, style in layout['body']:
            cell = sheet.cell(row, column)
            cell.style = f'layout_{style}'
            if isinstance(value, str) and value.startswith('='):
                cell.value = Translator(value, origin=f'{cell.column_letter}9').translate_formula(cell.coordinate)
            else:
                cell.value = value


def _validate(sheet, columns, **kwargs):
    validation = DataValidation(allow_blank=True, showErrorMessage=True, errorStyle='stop', **kwargs)
    for column in columns:
        validation.add(f'{column}{FIRST_DATA_ROW}:{column}{LAST_DATA_ROW}')
    sheet.add_data_validation(validation)


def _write_text(cell, value):
    # Catalog entries are text, including values starting with Excel operators.
    cell.value = str(value)
    cell.data_type = 's'


def _fill_references(book, data, key, catalogs):
    sheet = book.create_sheet('Справочники', 1)
    header_font = Font(name='Calibri', size=11, bold=True)
    vertical_row = 11
    if key == 'shoes':
        sheet.column_dimensions['A'].width = 45
        sheet.column_dimensions['B'].width = 65
        sheet['A3'], sheet['B3'] = 'Наименование атрибута', 'Значение атрибута'
        for row, value in enumerate(('Модель', 'Артикул', 'Модель / Артикул'), start=6):
            sheet.cell(row, 1, 'Модель / артикул производителя(тип)')
            sheet.cell(row, 2, value)

    for reference in catalogs.references:
        if not reference.values:
            raise ValueError(f'Empty Excel reference: {reference.key}')
        column = reference.reference_column
        start = vertical_row if key == 'shoes' else 2
        if key != 'shoes':
            sheet[f'{column}1'] = reference.title
            sheet[f'{column}1'].font = header_font
            sheet[f'{column}1'].alignment = Alignment(wrap_text=True, vertical='top')
            sheet.column_dimensions[column].width = 30
        for row, value in enumerate(reference.values, start=start):
            cell = sheet[f'{column}{row}']
            _write_text(cell, value)
            if key == 'shoes':
                sheet.cell(row, 1, reference.title)
        end = start + len(reference.values) - 1
        name = f'Upload_{reference.key}'
        book.defined_names.add(DefinedName(name, attr_text=f"'Справочники'!${column}${start}:${column}${end}"))
        _validate(data, reference.data_columns, type='list', formula1=name, showDropDown=False)
        vertical_row = end + 3

    sheet.row_dimensions[1].height = 45


def _fill_tnved(book, catalogs):
    sheet = book.create_sheet('ТНВЭД')
    sheet.append(('Вид товара', 'Пол', 'Код ТН ВЭД', 'Описание'))
    for cell in sheet[1]:
        cell.font = Font(name='Calibri', bold=True)
    for values in catalogs.tnved_rows:
        row = sheet.max_row + 1
        for column, value in enumerate(values, start=1):
            _write_text(sheet.cell(row, column), value)
    for column, width in zip('ABCD', (45, 24, 20, 100)):
        sheet.column_dimensions[column].width = width
    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = sheet.dimensions


def _add_field_checks(sheet, key):
    _validate(sheet, ('B',), type='textLength', operator='lessThan', formula1=1025)
    _validate(sheet, ('C',), type='textLength', operator='lessThan', formula1=129)
    if key != 'parfum':
        _validate(sheet, ('E',), type='textLength', operator='lessThan', formula1=129)
    if key in {'clothes', 'underwear', 'swimming_accessories', 'hats', 'gloves', 'shawls', 'socks'}:
        if key == 'gloves':
            formula = ('IF(OR($I7="РОССИЯ",$I7="ОБХВАТ ЛАДОНИ"),'
                       'AND(MOD(IFERROR(VALUE(SUBSTITUTE($J7,",",".")),-1),1)=0,'
                       'ISNUMBER(IFERROR(VALUE(SUBSTITUTE($J7,",",".")),"")),'
                       'IFERROR(VALUE(SUBSTITUTE($J7,",",".")),-1)>=IF($I7="РОССИЯ",0,8),'
                       'IFERROR(VALUE(SUBSTITUTE($J7,",",".")),31)<=IF($I7="РОССИЯ",12,30)),'
                       'LEN($J7)<=100)')
            _validate(sheet, ('J',), type='custom', formula1=formula)
        else:
            _validate(sheet, ('J',), type='textLength', operator='lessThan', formula1=100)
    weight_column = next(cell.column_letter for cell in sheet[1] if cell.value == 'Вес в граммах')
    _validate(sheet, (weight_column,), type='whole', operator='greaterThan', formula1=0,
              errorTitle='Вес в граммах', error='Укажите целое число больше 0.')


def build_workbook(key: str, catalogs: TemplateCatalogs, *, appearance: str = 'new') -> BytesIO:
    """Build a workbook entirely in memory using declarative presentation layouts."""
    if key not in TEMPLATE_FILENAMES:
        raise ValueError(f'Unsupported Excel template: {key}')
    if appearance not in ('new', 'old'):
        raise ValueError(f'Unsupported Excel appearance: {appearance}')
    layout = _layout(key)
    book = Workbook()
    book.remove(book.active)
    _add_styles(book)
    for sheet_layout in layout['sheets']:
        sheet = _restore_sheet(book, sheet_layout)
        if sheet.title == 'Данные':
            _fill_body(sheet, sheet_layout)
    for name, reference in layout['names'].items():
        book.defined_names.add(DefinedName(name, attr_text=reference))
    data = book['Данные']
    for coordinate, value in catalogs.example_updates:
        _write_text(data[coordinate], value)
    _fill_references(book, data, key, catalogs)
    _fill_tnved(book, catalogs)
    _add_field_checks(data, key)
    if appearance == 'new':
        apply_presentation(book, key)
    book.calculation.fullCalcOnLoad = True
    book.calculation.forceFullCalc = True
    stream = BytesIO()
    book.save(stream)
    stream.seek(0)
    return stream
