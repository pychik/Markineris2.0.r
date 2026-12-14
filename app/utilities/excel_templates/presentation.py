"""Shared visual theme. Cell contents, geometry and validation stay untouched."""

from openpyxl.cell.cell import MergedCell
from openpyxl.styles import Border, Font, PatternFill, Side

FONT_NAME = 'Arial'
HEADER_COLOR = '4A4A4A'
INPUT_COLOR = 'FFF9E6'
EXAMPLE_COLOR = 'FFF0BF'
CALCULATED_COLOR = 'F2F2F2'

_HEADER_FONT = Font(name=FONT_NAME, size=11, bold=True, color='FFFFFF')
_BODY_FONT = Font(name=FONT_NAME, size=11, color='333333')
_CALCULATED_FONT = Font(name=FONT_NAME, size=11, color='707070')
_SERVICE_FONT = Font(name=FONT_NAME, size=9, color='777777')
_HINT_FONT = Font(name=FONT_NAME, size=10, color='4A4A4A')
_NOTICE_FONT = Font(name=FONT_NAME, size=10, bold=True, color='805500')
_LABEL_FONT = Font(name=FONT_NAME, size=11, bold=True, color='4A4A4A')

_HEADER_FILL = PatternFill('solid', fgColor=HEADER_COLOR)
_INPUT_FILL = PatternFill('solid', fgColor=INPUT_COLOR)
_EXAMPLE_FILL = PatternFill('solid', fgColor=EXAMPLE_COLOR)
_CALCULATED_FILL = PatternFill('solid', fgColor=CALCULATED_COLOR)
_WHITE_FILL = PatternFill('solid', fgColor='FFFFFF')
_STRIPE_FILL = PatternFill('solid', fgColor='F8F8F8')
_HINT_FILL = PatternFill('solid', fgColor='EAEAEA')
_BORDER = Border(*(Side(style='thin', color='D6D6D6') for _ in range(4)))


def _input_columns(key, last_column):
    # A and B contain generated values. D is the model/article discriminator
    # except in perfume, where it is the volume unit entered by the customer.
    if key == 'shoes':
        return {3, 5, 6, 7, 8, 9, 10, 11, 12, 15, 17, 20, 21, 22, 23, 24}
    return set(range(3, last_column + 1)) - ({4} if key != 'parfum' else set())


def _data_sheet(sheet, key):
    inputs = _input_columns(key, sheet.max_column)
    for row in sheet:
        for cell in row:
            if isinstance(cell, MergedCell):
                continue
            cell.border = _BORDER
            if cell.row == 1:
                cell.font, cell.fill = _HEADER_FONT, _HEADER_FILL
            elif cell.row == 6:
                cell.font, cell.fill = _HINT_FONT, _HINT_FILL
            elif cell.row < 6:
                cell.font, cell.fill = _SERVICE_FONT, _CALCULATED_FILL
                if isinstance(cell.value, str) and 'желт' in cell.value.lower():
                    cell.font, cell.fill = _NOTICE_FONT, _EXAMPLE_FILL
            elif cell.column in inputs:
                cell.font = _BODY_FONT
                cell.fill = _EXAMPLE_FILL if cell.row in (7, 8) else _INPUT_FILL
            else:
                cell.font, cell.fill = _CALCULATED_FONT, _CALCULATED_FILL


def _catalog_sheet(sheet, vertical=False):
    populated = [cell for row in sheet for cell in row if cell.value is not None]
    if not populated:
        return
    header_row = min(cell.row for cell in populated)
    first_column = min(cell.column for cell in populated)
    last_column = max(cell.column for cell in populated)
    for row in sheet.iter_rows(min_row=header_row, min_col=first_column, max_col=last_column):
        for cell in row:
            if isinstance(cell, MergedCell):
                continue
            cell.border = _BORDER
            if cell.row == header_row:
                cell.font, cell.fill = _HEADER_FONT, _HEADER_FILL
            elif vertical and cell.column == first_column:
                cell.font, cell.fill = _LABEL_FONT, _HINT_FILL
            else:
                cell.font = _BODY_FONT
                cell.fill = _WHITE_FILL if cell.row % 2 else _STRIPE_FILL


def apply_presentation(book, key):
    """Apply one theme to every generated template and its reference tabs."""
    for sheet in book:
        sheet.sheet_view.showGridLines = False
        if sheet.title == 'Данные':
            _data_sheet(sheet, key)
        else:
            _catalog_sheet(sheet, vertical=key == 'shoes' and sheet.title == 'Справочники')
        sheet.sheet_properties.tabColor = HEADER_COLOR if sheet.title == 'Данные' else 'F0C419'
