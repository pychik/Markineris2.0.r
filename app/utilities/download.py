import re
import zipfile
from abc import ABC
from copy import copy
from datetime import datetime
from io import BytesIO
from typing import Generator, Optional, Union

from flask import flash, redirect, Response, send_file, url_for
from pandas import DataFrame
from xlsxwriter import Workbook
from xlsxwriter.worksheet import Worksheet

from config import settings
from utilities.socks_children import socks_size_for_export
from models import FastOrderCompanies, Order, db, User
from .categories_data.accessories_data import HATS_DEC_DICT, GLOVES_DEC_DICT, SHAWLS_DEC_DICT
from .categories_data.categories_codes.clothes_category_code_mapper import resolve_clothes_category_code
from .categories_data.subcategories_data import ClothesSubcategories, Category
from .abstract import ProcessorInterface
from .support import order_count, helper_paginate_data, check_leather, category_order_load_options
from .categories_data.underwear_data import UNDERWEAR_DEC_DICT, UNDERWEAR_TNVEDS
from .categories_data.swimming_accessories_data import SWIMMING_ACCESSORIES_DEC_DICT
from .categories_data.subcategories_logic import get_subcategory
from .saving_helpers import (
    NO_ARTICLE_PLACEHOLDERS,
    NO_ARTICLE_VALUE,
    NO_TRADEMARK_PLACEHOLDERS,
    NO_TRADEMARK_VALUE,
    normalize_length_width_size_type,
    normalize_length_width_size_value,
)
from .telegram import TelegramProcessor


PLACEHOLDER_EXPORTS = {
    "article": (NO_ARTICLE_PLACEHOLDERS, NO_ARTICLE_VALUE),
    "trademark": (NO_TRADEMARK_PLACEHOLDERS, NO_TRADEMARK_VALUE),
}


class OrdersProcessor(ProcessorInterface, ABC):
    def __init__(self, category: str, company_idn: str, orders_list: list, flag_046: bool = False, has_aggr: bool = False) -> None:
        self.source_orders_list = orders_list
        (self._orders_list,
         self._orders_list_outer,
         self._orders_list_inner) = self.prepare_ext_data(orders_list=orders_list, flag_046=flag_046, has_aggr=has_aggr)

        self.company_idn = company_idn
        self.path = ''
        self.category = category
        self.start_data = []
        self.additional_info = []
        self.flag_046 = flag_046

    @property
    def orders_list(self) -> list:
        return self._orders_list

    @property
    def orders_list_outer(self) -> list:
        return self._orders_list_outer

    @property
    def orders_list_inner(self) -> list:
        return self._orders_list_inner

    @staticmethod
    def archive_excels(excel_files: list[tuple[BytesIO, str]], filename: str) -> tuple[BytesIO, str]:
        """
        Takes a list of tuples containing BytesIO Excel files and their respective filenames,
        and returns a BytesIO object of a zip archive containing these files.
        """

        # Create a BytesIO object for the zip archive
        archive = BytesIO()
        with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as zip_archive:
            for file_obj, f_name in excel_files:
                file_obj.seek(0)
                zip_archive.writestr(f_name, file_obj.read())

        archive.seek(0)
        return archive, filename

    @staticmethod
    def safe_filename_part(value: str | None, default: str = "company") -> str:
        value = str(value or "").strip()
        if not value:
            value = default
        value = re.sub(r'[\\/:*?"<>|]+', "_", value)
        value = re.sub(r"\s+", "_", value)
        return value.strip("._ ")[:80] or default

    @staticmethod
    def group_orders_by_fast_order_company(order_id: int, orders_list: list) -> list[tuple[FastOrderCompanies | None, list]]:
        company_ids = {
            item.fast_order_company_id
            for item in orders_list
            if getattr(item, "fast_order_company_id", None)
        }
        companies = (
            FastOrderCompanies.query
            .filter(
                FastOrderCompanies.order_id == order_id,
                FastOrderCompanies.id.in_(company_ids),
            )
            .all()
        ) if company_ids else []
        companies_by_id = {company.id: company for company in companies}
        grouped: dict[str, dict] = {}
        for item in orders_list:
            company_id = getattr(item, "fast_order_company_id", None)
            company = companies_by_id.get(company_id)
            key = str(company.id) if company else "unknown"
            bucket = grouped.setdefault(key, {"company": company, "items": []})
            bucket["items"].append(item)
        return sorted(
            ((data["company"], data["items"]) for data in grouped.values()),
            key=lambda row: (row[0].processing_company_label if row[0] else "Компания не указана"),
        )

    @staticmethod
    def prepare_batches(orders_divided: list, batch_size=400):
        """
        Делит каждый список в `orders_divided` на батчи и добавляет индекс к имени файла.

        :param orders_divided: Список кортежей (список данных, имя файла).
        :param batch_size: Размер батча (по умолчанию 400).
        :return: Список кортежей (имя файла с индексом, данные батча).
        """
        for data_list, file_name in orders_divided:
            for batch_index, i in enumerate(range(0, len(data_list), batch_size), start=1):
                start_index = i + 1
                end_index = min(i + batch_size, len(data_list))
                batch_indexed_name = f"{batch_index}_{file_name}_{start_index}-{end_index}.xlsx"
                batch_data = data_list[i:i + batch_size]
                yield batch_data, batch_indexed_name

    def excel_add_worksheet_data(self, company_idn: str, company_name: str, company_type: str, edo_type: str,
                                 edo_id: str, mark_type: str,
                                 user_name: str, user_phone: str, user_email: str, partner: str) -> None:
        # self.additional_info = [[user_name, user_phone, user_email],
        self.additional_info = [[user_name, ],
                                ['Код партнера', partner],
                                [company_type, company_name, company_idn],
                                [edo_type, edo_id],
                                ['Тип этикетки', mark_type],
                                ]

    def process_to_excel(self, list_of_orders: Generator) -> list[tuple[BytesIO, str],]:

        """
            receives list of orders in sequence
            :param list_of_orders: (self._orders_list_outer, name),
                                   (self._orders_list_inner, name),
            return excel table and it's name
        """
        res_tables = []
        for el in list_of_orders:
            if not el[0]:
                continue
            output = BytesIO()
            workbook = Workbook(output)
            worksheet_1 = workbook.add_worksheet(name=self.company_idn)
            worksheet_2 = workbook.add_worksheet(name=settings.SHEET_NAME_2)

            # Some data we want to write to the worksheet.
            main_data = self.get_excel_start_data_ext() if hasattr(self, 'get_excel_start_data_ext') else self.excel_start_data_ext(category=self.category, flag_046=self.flag_046)
            if (any(
                    getattr(position, "gtin", None)
                    or any(getattr(sq, "gtin", None) for sq in getattr(position, "sizes_quantities", ()))
                    for position in self.source_orders_list)
                    and self.category not in {settings.Cosmetics.CATEGORY, settings.Toys.CATEGORY}
                    and not self.flag_046):
                prefixes = ("GTIN", "gtin", "value", "Штрихкод товара")
                main_data = [[prefixes[index] if index < len(prefixes) else "", *row]
                             for index, row in enumerate(main_data)]
            main_data.extend(el[0])
            OrdersProcessor.add_to_excel(worksheet=worksheet_1, data=main_data, row=0, col=0)

            df_dict = {}

            df_dict["df1"] = DataFrame(main_data)
            OrdersProcessor.add_to_excel(worksheet=worksheet_2, data=self.additional_info, row=0, col=0)
            df_dict["df2"] = DataFrame(self.additional_info)

            OrdersProcessor.adjusting_df(df=df_dict["df1"], worksheet=worksheet_1) if not self.flag_046 else None
            OrdersProcessor.adjusting_df(df=df_dict["df2"], worksheet=worksheet_2)
            workbook.close()
            df_dict.clear()

            output.name = el[1]
            output.seek(0)
            output.flush()
            res_tables.append((output, output.name,))
        return res_tables

    @staticmethod
    def get_filename(order_num: int, category: str, pos_count: int, count: int,
                     partner_code: str, company_type: str, company_name: str, flag_046: bool = False) -> tuple[str, str]:
        table_format = '029' if not flag_046 else '046'
        name = f"{table_format}{order_num} {partner_code} {category} {company_type} " \
               f"{company_name.split(' ')[0] if len(company_name.split(' ')) > 1 else company_name} {pos_count}-{count}"
        e_name = f"{table_format}__{order_num}__{category} {company_type} " \
                 f"{company_name.split(' ')[0] if len(company_name.split(' ')) > 1 else company_name} {pos_count}-{count}"
        return f"{name}.zip", e_name

    @staticmethod
    def set_styles(workbook: Workbook,  worksheet: Worksheet, row: int):
        little_format = workbook.add_format({'font_size': 6, 'text_wrap': 'true'})
        for i in range(2, row+1):
            worksheet.set_row(row=i, cell_format=little_format)

    @staticmethod
    def add_to_excel(worksheet: Worksheet, data: Optional[Union[tuple, list]], row: int, col: int) -> None:
        col_n = copy(col)
        for data_row in data:
            for data_cell in data_row:
                worksheet.write(row, col, data_cell)
                col += 1
            col = col_n
            row += 1

    @staticmethod
    def excel_start_data(category: str):
        res = []
        if category == settings.Shoes.CATEGORY:
            res = copy(settings.Shoes.START)
        if category == settings.Linen.CATEGORY:
            res = copy(settings.Linen.START)
        if category == settings.Parfum.CATEGORY:
            res = copy(settings.Parfum.START)
        if category == settings.Clothes.CATEGORY:
            res = copy(settings.Clothes.START)
        return res

    @staticmethod
    def excel_start_data_ext(category: str,  flag_046: bool = False):
        res = []
        if category == settings.Shoes.CATEGORY:
            res = copy(settings.Shoes.START_EXT_046) if flag_046 else copy(settings.Shoes.START_EXT)
        if category == settings.Linen.CATEGORY:
            res = copy(settings.Linen.START_EXT)
        if category == settings.Parfum.CATEGORY:
            res = copy(settings.Parfum.START_EXT)
        if category == settings.Toys.CATEGORY:
            res = copy(settings.Toys.START_EXT)
        if category == settings.Clothes.CATEGORY:
            res = copy(settings.Clothes.START_EXT_046) if flag_046 else copy(settings.Clothes.START_EXT)
        if category == settings.Socks.CATEGORY:
            res = copy(settings.Socks.START_EXT_046) if flag_046 else copy(settings.Socks.START_EXT)
        return res

    @staticmethod
    def adjusting_df(df: DataFrame, worksheet: Worksheet):
        for idx, col in enumerate(df):  # loop through all columns
            series = df[col]
            max_len = max((
                series.astype(str).map(len).max(),  # len of largest item
                len(str(series.name))  # len of column name/header
            )) + 1  # adding a little extra space
            worksheet.set_column(idx, idx, max_len)

    @staticmethod
    def set_autowidth_columns(worksheet, data: list[list], start_col: int = 0):
        """
        Устанавливает ширину колонок по максимальной длине содержимого в каждой колонке.

        :param worksheet: объект worksheet (XlsxWriter)
        :param data: список списков (строки данных)
        :param start_col: колонка начала данных
        """
        if not data:
            return

        col_widths = {}

        for row in data:
            for col_idx, cell in enumerate(row):
                col = start_col + col_idx
                length = len(str(cell)) if cell is not None else 0
                col_widths[col] = max(col_widths.get(col, 0), length)

        for col, width in col_widths.items():
            worksheet.set_column(col, col, width + 2)  # немного запаса

    def make_aggr_excel_table(self, order) -> tuple[BytesIO, str]:
        """
        Генерация Excel-файла с таблицей наборов по НОВОМУ шаблону.
        - Шапка: 3 строки (0..2)
        - Данные: с 4-й строки (row = 3)
        - Количество наборов: колонка O (index 14)
        - 'Состав набора' (F): ТИП+ПОЛ+ТОВАРНЫЙ ЗНАК+ арт. + АРТИКУЛ+ ЦВЕТ+РАЗМЕР / ...
        """
        output = BytesIO()
        workbook = Workbook(output)
        worksheet = workbook.add_worksheet('Наборы')

        # --- ШАПКА (3 строки) ---
        headers = [
            ['Код товара', 'ТНВЭД', 'Наименование набора', 'Товарный знак', 'Товарная группа', 'Состав набора',
             'Количество маркированных товаров в наборе', 'Код товара для набора', 'Количество в наборе',
             'Статус карточки товара в Каталоге', 'Результат обработки данных в Каталоге', '', '', '', 'количество'],
            ['gtin', 'tnved', '2478', '2504', '23768', '16271', '23821', 'set-gtins', 'gtins-quantity', 'status',
             'result', '', '', '', ''],
            ['GTIN товара', 'Группа/код ТНВЭД (обязательно)', 'Текстовое наименование набора (обязательно)',
             'Наименование товарного знака (обязательно)',
             'Наименование товарной группы, значение из справочника (обязательно)',
             'Текстовое описание всех компонентов набора', 'Число маркированных товаров, входящих в набор',
             'Несколько значений заполняются с помощью разделителя "|||"',
             'Количество каждого товара, входящего в набор. Несколько значений заполняются с помощью разделителя "|||"',
             'Текстовое поле (Черновик или На модерации)', 'Заполняется автоматически при загрузке в систему', '', '',
             '', '']
        ]
        for r_idx, row_vals in enumerate(headers):
            for c_idx, cell in enumerate(row_vals):
                worksheet.write(r_idx, c_idx, cell)

        # --- ДАННЫЕ С 4-Й СТРОКИ ---
        row = 3
        data_rows = []

        for aggr in order.aggr_orders:
            sizes = aggr.aggr_clothes_sizes if aggr.category == 'clothes' else aggr.aggr_socks_sizes
            if not sizes:
                continue

            tnved = None
            composition_chunks = []  # для F
            qty_chunks = []  # для I
            name_parts = []  # для C
            grouped = {}

            for s in sizes:
                size_obj = s.cqs if aggr.category == 'clothes' else s.sqs
                item = size_obj.clothes if aggr.category == 'clothes' else size_obj.socks

                if tnved is None:
                    tnved = getattr(item, 'tnved_code', '') or ''

                type_ = getattr(item, 'type', '') or ''
                gender = getattr(item, 'gender', '') or ''  # ПОЛ
                trademark = OrdersProcessor.placeholder_export_value(getattr(item, 'trademark', ''), "trademark")
                article = OrdersProcessor.placeholder_export_value(getattr(item, 'article', ''), "article")
                color = getattr(item, 'color', '') or ''
                size_val = OrdersProcessor.normalize_length_width_size_for_export(
                    getattr(size_obj, 'size', ''),
                    getattr(size_obj, 'size_type', ''),
                )
                qty_val = getattr(s, 'quantity', None) or getattr(size_obj, 'quantity', '')

                # Группировка по типу — для человекочитаемого имени набора
                grouped.setdefault(type_, []).append((size_val, qty_val, color))

                # Состав (строго по формуле)
                chunk = f"{type_} {gender} {OrdersProcessor.eatp(trademark, 'trademark')} {OrdersProcessor.eatp(article, 'article')} {color} {size_val}"
                composition_chunks.append(chunk)

                # количества в наборе
                qty_chunks.append(str(qty_val))

            # Наименование набора — «Набор {тип (qty шт, р. size color; ...)} и {тип ...}»
            for type_, entries in grouped.items():
                parts = []
                for size_val, qty_val, color in entries:
                    parts.append(f"{qty_val} шт, р. {size_val} {color}".strip())
                name_parts.append(f"{type_} ({'; '.join(parts)})")
            full_name = "Набор " + " и ".join(name_parts)

            # Кол-во маркированных товаров в наборе (G)
            marked_items_count = sum(
                q if isinstance(q, int) else 0
                for entries in grouped.values()
                for (_, q, __) in entries
            ) or ''

            # Возьмём товарный знак из первого встреченного элемента (для колонки D — обязательно)
            first_trademark = ''
            # Попытаемся найти не-пустой trademark из первого размера
            for s in sizes:
                size_obj = s.cqs if aggr.category == 'clothes' else s.sqs
                item = size_obj.clothes if aggr.category == 'clothes' else size_obj.socks
                first_trademark = OrdersProcessor.placeholder_export_value(getattr(item, 'trademark', ''), "trademark")
                if first_trademark:
                    break

            # Заполняем A..O (индексы 0..14)
            values = [''] * 15
            values[0] = ''  # A: GTIN
            values[1] = tnved or ''  # B: ТНВЭД
            values[2] = full_name  # C: Наименование набора
            values[3] = first_trademark  # D: Товарный знак (обязательно)
            values[4] = 'Предметы одежды, белье постельное, столовое, туалетное и кухонное'  # E: Товарная группа
            values[5] = " / ".join([p for p in composition_chunks if p])  # F: Состав набора
            values[6] = marked_items_count  # G: Кол-во маркированных товаров в наборе
            values[7] = ''  # H: set-gtins
            values[8] = "|".join(qty_chunks)              # I: количество в наборе
            values[9] = ''  # J: Статус карточки
            values[10] = ''  # K: Результат обработки
            # L, M, N — пустые
            values[14] = aggr.quantity or 0  # O: КОЛ-ВО НАБОРОВ (строго колонка O)

            worksheet.write_row(row, 0, values)
            data_rows.append(values)
            row += 1

        self.set_autowidth_columns(worksheet, headers + data_rows)
        workbook.close()
        output.seek(0)
        return output, f'Наборы_{order.order_idn or order.id}.xlsx'

    def make_file(self, order: Order, order_num: int, category: str, pos_count: int, orders_pos_count: int,
                  c_partner_code: str, company_type: str, company_name: str, company_idn: str, edo_type: str,
                  edo_id: str, mark_type: str, c_name: str, c_phone: str, c_email: str, ) -> tuple[BytesIO, str]:
        self.path, e_name = self.get_filename(order_num=order_num, category=category,
                                      pos_count=pos_count, count=orders_pos_count,
                                      partner_code=c_partner_code, company_type=company_type,
                                      company_name=company_name, flag_046=self.flag_046)
        self.excel_add_worksheet_data(company_idn=company_idn, company_name=company_name,
                                      company_type=company_type,
                                      edo_type=edo_type, edo_id=edo_id, mark_type=mark_type,
                                      user_name=c_name, user_phone=c_phone,
                                      user_email=c_email, partner=c_partner_code)

        if getattr(order, "is_moderation", False):
            excel_files = []
            for fast_company, company_orders in self.group_orders_by_fast_order_company(
                order_id=order.id,
                orders_list=self.source_orders_list,
            ):
                company_label = fast_company.processing_company_label if fast_company else "Компания не указана"
                company_inn = fast_company.processing_company_inn if fast_company else ""
                company_processor = self.__class__(
                    category=self.category,
                    company_idn=company_inn or company_idn,
                    orders_list=company_orders,
                    flag_046=self.flag_046,
                    has_aggr=getattr(order, "has_aggr", False),
                )
                company_processor.excel_add_worksheet_data(
                    company_idn=company_idn,
                    company_name=company_name,
                    company_type=company_type,
                    edo_type=edo_type,
                    edo_id=edo_id,
                    mark_type=mark_type,
                    user_name=c_name,
                    user_phone=c_phone,
                    user_email=c_email,
                    partner=c_partner_code,
                )
                company_suffix = self.safe_filename_part(company_label)
                batch_name = f"{e_name}_{company_suffix}"
                excel_files.extend(
                    company_processor.process_to_excel(
                        list_of_orders=self.prepare_batches(
                            orders_divided=[(company_processor.orders_list, batch_name)]
                        )
                    )
                )
            return OrdersProcessor.archive_excels(excel_files=excel_files, filename=self.path)

        if getattr(order, "is_gtin_order", False):
            e_name = f"{e_name}_GTIN"

        excel_files = self.process_to_excel(list_of_orders=OrdersProcessor
                                            .prepare_batches(orders_divided=[(self.orders_list_outer, f"{e_name}_ВВЕЗЕН"),
                                                                             (self.orders_list_inner, f"{e_name}_РФ_ВНУТР")]))

        if getattr(order, 'has_aggr', False):
            aggr_table, aggr_filename = self.make_aggr_excel_table(order=order)
            excel_files.append((aggr_table, aggr_filename))

        return OrdersProcessor.archive_excels(excel_files=excel_files, filename=self.path)

    @staticmethod
    def export_gtin_row(row, position, category, flag_046, include_gtin, size=None):
        if not include_gtin:
            return row
        gtin = getattr(size, "gtin", None) or getattr(position, "gtin", None) or ""
        if category in {settings.Cosmetics.CATEGORY, settings.Toys.CATEGORY}:
            row[0] = gtin
        elif flag_046:
            row[1] = gtin
        else:
            row.insert(0, gtin)
        return row

    @staticmethod
    def eatp(value: str, field_type: str) -> str:
        """
        empty_article_trademark_process
        Обрабатывает входное значение в зависимости от типа поля.

        :param value: Входное значение (строка).
        :param field_type: Тип поля ('article' или 'trademark').
        :return: Преобразованное значение в зависимости от условий.
        """
        match field_type:
            case "article" if OrdersProcessor.is_placeholder(value, field_type):
                return ""
            case "trademark" if OrdersProcessor.is_placeholder(value, field_type):
                return ""
            case "article":
                return "арт. " + str(value or '')
            case _:
                return value

    @staticmethod
    def is_placeholder(value: str | None, field_type: str) -> bool:
        placeholders, _ = PLACEHOLDER_EXPORTS.get(field_type, (set(), ''))
        return str(value or '').strip().upper() in placeholders

    @staticmethod
    def placeholder_export_value(value: str | None, field_type: str) -> str:
        _, replacement = PLACEHOLDER_EXPORTS.get(field_type, (set(), ''))
        if OrdersProcessor.is_placeholder(value, field_type):
            return replacement
        return str(value or '').strip()

    @staticmethod
    def normalize_export_content(value: str | None) -> str:
        content = str(value or '').strip()
        if not content:
            return ''
        if '\r' not in content and '\n' not in content and '_x000D_' not in content:
            return content

        normalized = content.replace('_x000D_', '\n').replace('\r\n', '\n').replace('\r', '\n')
        parts = [part.strip() for part in normalized.split('\n') if part.strip()]
        if not parts:
            return ''

        result = parts[0]
        for part in parts[1:]:
            separator = ' ' if result.rstrip().endswith(',') else ', '
            result = f"{result.rstrip()}{separator}{part}"

        return re.sub(r'\s+', ' ', result).strip()

    @staticmethod
    def normalize_length_width_size_for_export(size: str | None, size_type: str | None) -> str:
        return normalize_length_width_size_value(size, size_type)

    @staticmethod
    def normalize_length_width_size_type_for_export(size_type: str | None) -> str:
        return normalize_length_width_size_type(size_type)


class ShoesProcessor(OrdersProcessor):

    @staticmethod
    def prepare_ext_data(orders_list: list, flag_046: bool = False, has_aggr: bool = False) -> tuple[list, list, list]:
        include_gtin = any(
            getattr(position, "gtin", None)
            or any(getattr(sq, "gtin", None) for sq in getattr(position, "sizes_quantities", ()))
            for position in orders_list
        )
        res_list_common = []
        res_list_outer = []
        res_list_inner = []

        actual_date = datetime.now().strftime('%d.%m.%Y')
        for el in orders_list:

            tnved = ShoesProcessor.get_tnved(material=el.material_top, gender=el.gender) \
                if not el.tnved_code else el.tnved_code
            declar_doc = f"{el.rd_type[0]} {el.rd_name} от {el.rd_date.strftime('%d.%m.%Y')}" if el.rd_date else ''
            for sq in el.sizes_quantities:
                trademark = OrdersProcessor.placeholder_export_value(el.trademark, "trademark")
                article = OrdersProcessor.placeholder_export_value(el.article, "article")
                full_name = f'{el.type} {el.gender} {OrdersProcessor.eatp(value=el.trademark, field_type="trademark")} ' \
                            f'{OrdersProcessor.eatp(value=el.article, field_type="article")} цвет. {el.color} р.{sq.size}'

                temp_list = [tnved, full_name,
                             trademark, "Артикул", article,
                             el.type, el.color, sq.size, el.material_top,
                             el.material_lining, el.material_bottom, tnved, '', '',
                             el.article_price, el.tax, el.box_quantity * sq.quantity, el.box_quantity,
                             sq.quantity, el.country, declar_doc,
                             ] if not flag_046 else \
                    ['', '', '', article, actual_date, full_name, trademark, '',
                     settings.COUNTRIES_CODES.get(el.country), settings.Shoes.TYPES_CODES.get(el.type), el.material_top,
                             el.material_lining, el.material_bottom, el.color, settings.Shoes.SIZES_CODES.get(sq.size),
                     '' if sq.size in settings.Shoes.SIZES_ND else sq.size, tnved, '', sq.quantity, declar_doc, ]

                if include_gtin:
                    temp_list = OrdersProcessor.export_gtin_row(temp_list, el, settings.Shoes.CATEGORY, flag_046, include_gtin, size=sq)
                res_list_common.append(temp_list)
                if el.country.upper() in settings.COUNTRIES_INNER:
                    res_list_inner.append(temp_list)
                else:
                    res_list_outer.append(temp_list)

        return res_list_common, res_list_outer, res_list_inner

    @staticmethod
    def get_tnved(material: str, gender: str) -> str:
        tnved_tuple = settings.Shoes.TNVED_CODE
        if material in settings.Shoes.SHOE_NL and gender == settings.Shoes.GENDERS[1]:
            return tnved_tuple[2]
        if material in settings.Shoes.SHOE_NL:
            return tnved_tuple[1]

        if material in settings.Shoes.SHOE_AL:
            return tnved_tuple[0]
        if material in settings.Shoes.SHOE_OT:
            return tnved_tuple[3]
        else:
            return tnved_tuple[0]


class LinenProcessor(OrdersProcessor):

    @staticmethod
    def build_set_item_quantity_text(position_type: str, quantity: int) -> str:
        if quantity == 1 and position_type in {"ПОДОДЕЯЛЬНИК", "НАВОЛОЧКА"}:
            return ""
        return f" {quantity} шт."

    @staticmethod
    def build_set_items_description(el) -> str:
        parts = []
        for item in sorted(el.set_items, key=lambda value: value.sort_order or 0):
            quantity = item.quantity or 0
            quantity_text = LinenProcessor.build_set_item_quantity_text(item.position_type, quantity)
            parts.append(f"{item.position_type} р. {item.size} {item.unit}{quantity_text}")
        return "; ".join(parts)

    @staticmethod
    def prepare_ext_data(orders_list: list, flag_046: bool = False, has_aggr: bool = False) -> tuple[list, list, list]:
        include_gtin = any(
            getattr(position, "gtin", None)
            or any(getattr(sq, "gtin", None) for sq in getattr(position, "sizes_quantities", ()))
            for position in orders_list
        )
        res_list_common = []
        res_list_outer = []
        res_list_inner = []

        for el in orders_list:
            tnved = settings.Linen.TNVED_CODE if not el.tnved_code else el.tnved_code
            declar_doc = f"{el.rd_type[0]} {el.rd_name} от {el.rd_date.strftime('%d.%m.%Y')}" if el.rd_date else ''
            table_type = el.type if el.type != settings.Linen.KPB_TYPE else 'КОМПЛЕКТ'
            if getattr(el, "set_items", None):
                trademark = OrdersProcessor.placeholder_export_value(el.trademark, "trademark")
                article = OrdersProcessor.placeholder_export_value(el.article, "article")
                content = OrdersProcessor.normalize_export_content(el.content)
                set_description = LinenProcessor.build_set_items_description(el)
                full_name = f'{el.type} ({set_description}) {OrdersProcessor.eatp(value=el.trademark, field_type="trademark")} ' \
                            f'{OrdersProcessor.eatp(value=el.article, field_type="article")} цвет {el.color}'
                fin_quantity = el.kpb_quantity or 1
                temp_list = [tnved, full_name,
                             trademark, "Артикул", article,
                             table_type, el.color, el.customer_age, el.textile_type, content, set_description,
                             tnved, settings.Linen.NUMBER_STANDART, '', '', el.article_price, el.tax,
                             fin_quantity, '', '', el.country, declar_doc, ]
                if include_gtin:
                    temp_list = OrdersProcessor.export_gtin_row(temp_list, el, settings.Linen.CATEGORY, flag_046, include_gtin)
                res_list_common.append(temp_list)
                if el.country.upper() in settings.COUNTRIES_INNER:
                    res_list_inner.append(temp_list)
                else:
                    res_list_outer.append(temp_list)
                continue

            for sq in el.sizes_quantities:
                trademark = OrdersProcessor.placeholder_export_value(el.trademark, "trademark")
                article = OrdersProcessor.placeholder_export_value(el.article, "article")
                content = OrdersProcessor.normalize_export_content(el.content)
                if el.with_packages == 'да':
                    full_name = f'Комплект {el.type} {OrdersProcessor.eatp(value=el.trademark, field_type="trademark")} {sq.quantity} шт. ' \
                                f'{OrdersProcessor.eatp(value=el.article, field_type="article")} цвет {el.color}, р.{sq.size} {sq.unit}'
                    fin_quantity = el.box_quantity
                else:
                    full_name = f'{el.type} {OrdersProcessor.eatp(value=el.trademark, field_type="trademark")} ' \
                                f'{OrdersProcessor.eatp(value=el.article, field_type="article")} цвет {el.color}, р.{sq.size} {sq.unit}'
                    fin_quantity = sq.quantity * el.box_quantity
                temp_list = [tnved, full_name,
                             trademark, "Артикул", article,
                             table_type, el.color, el.customer_age, el.textile_type, content, sq.size,
                             tnved, settings.Linen.NUMBER_STANDART, '', '', el.article_price, el.tax,
                             fin_quantity, '', '', el.country, declar_doc, ]
                if include_gtin:
                    temp_list = OrdersProcessor.export_gtin_row(temp_list, el, settings.Linen.CATEGORY, flag_046, include_gtin, size=sq)
                res_list_common.append(temp_list)
                if el.country.upper() in settings.COUNTRIES_INNER:
                    res_list_inner.append(temp_list)
                else:
                    res_list_outer.append(temp_list)

        return res_list_common, res_list_outer, res_list_inner


class ParfumProcessor(OrdersProcessor):

    @staticmethod
    def prepare_ext_data(orders_list: list, flag_046: bool = False, has_aggr: bool = False) -> tuple[list, list, list]:
        include_gtin = any(
            getattr(position, "gtin", None)
            or any(getattr(sq, "gtin", None) for sq in getattr(position, "sizes_quantities", ()))
            for position in orders_list
        )
        res_list_common = []
        res_list_outer = []
        res_list_inner = []

        for el in orders_list:
            trademark = OrdersProcessor.placeholder_export_value(el.trademark, "trademark")
            if el.with_packages == 'да':
                full_name = f'Набор {el.type} {OrdersProcessor.eatp(value=el.trademark, field_type="trademark")} {el.quantity} шт., ' \
                            f'{el.volume} {el.volume_type}'
                fin_quantity = el.box_quantity
            else:
                full_name = f'{el.type} {OrdersProcessor.eatp(value=el.trademark, field_type="trademark")} , ' \
                            f'{el.volume} {el.volume_type}'
                fin_quantity = el.quantity

            tnved = ParfumProcessor.get_tnved(parfum_type=el.type) if not el.tnved_code else el.tnved_code
            declar_doc = f"{el.rd_type[0]} {el.rd_name} от {el.rd_date.strftime('%d.%m.%Y')}" if el.rd_date else ''
            temp_list = [tnved, full_name,
                         trademark, el.volume_type, el.volume,
                         el.package_type, el.material_package, el.type,
                         tnved, settings.Parfum.NUMBER_STANDART,
                         settings.Parfum.STATUS, '',
                         el.article_price, el.tax, fin_quantity, '', '', el.country,
                         declar_doc, ]
            if include_gtin:
                temp_list = OrdersProcessor.export_gtin_row(temp_list, el, settings.Parfum.CATEGORY, flag_046, include_gtin)
            res_list_common.append(temp_list)
            if el.country.upper() in settings.COUNTRIES_INNER:
                res_list_inner.append(temp_list)
            else:
                res_list_outer.append(temp_list)

        return res_list_common, res_list_outer, res_list_inner

    @staticmethod
    def get_tnved(parfum_type: str) -> str:
        tnved_tuple = settings.Parfum.TNVED_CODE
        parfum_list = settings.Parfum.TYPES
        if parfum_type in parfum_list[:6]:
            return tnved_tuple[0]
        else:
            return tnved_tuple[1]


class CosmeticsProcessor(OrdersProcessor):
    RAZOR_SUBCATEGORY = "razor_blades_and_cassettes"
    RAZOR_REPLACEABLE_TNVED_CODE = "8212109000"
    TOOTH_SUBCATEGORY = "cosmetics_tooth"
    NAILS_SUBCATEGORY = "cosmetics_nails"
    BLANK_STRING_VALUES = {"none", "null", "undefined"}
    NAILS_START_EXT = [
        ['Код товара', 'Код ТНВЭД', 'Код категории', 'Полное наименование товара', 'Товарный знак',
         'Номинальное количество', 'Номинальное количество', 'Вид товара', 'Предназначено для детей',
         'Характеристика срока использования товара', 'Состав товара', 'Состав товара', 'Комплектация',
         'Срок службы товара', 'Срок службы товара', 'Код ТНВЭД',
         'Статус карточки товара в Каталоге', 'Результат обработки данных в Каталоге',
         '', '', '', '', '', ''],
        ['GTIN', 'Tnved', 'k3', '2478', '2504', '23820', '23820', '12', '15823', '23513',
         '23847', '23847', '28', '23515', '23515', '13933', 'status', 'result',
         '', '', '', 'количество', 'страна', 'сертификация'],
        ['value', 'value', 'value', 'value', 'value', 'type', 'value', 'value', 'value', 'value',
         'type', 'value', 'value', 'type', 'value', 'value', 'value', 'value',
         '', '', '', 'количество', 'страна', 'сертификация'],
        ['', '', 'Значение из справочника, id', 'Текстовое значение',
         'Значение из справочника, Текстовое значение', 'Тип (из справочника)', 'Числовое значение',
         'Значение из справочника, Текстовое значение', 'Значение из справочника, Текстовое значение',
         'Значение из справочника, Текстовое значение', 'Тип (из справочника)', 'Текстовое значение',
         'Текстовое значение', 'Тип (из справочника)', 'Числовое значение',
         'Значение из справочника, Текстовое значение', 'Текстовое поле (Черновик или На модерации)',
         'Заполняется автоматически при загрузке в систему', '', '', '', 'количество', 'страна',
         'сертификация']
    ]
    NAILS_PRELOAD_START = [
        'Код ТНВЭД',
        'Код категории',
        'Полное_наименование_товара',
        'Товарный знак',
        'Тип ном._кол-ва',
        'Номинальное_количество',
        'Вид товара',
        'Для детей',
        'Хар-ка срока использования',
        'Тип состава',
        'Состав товара',
        'Комплектация',
        'Ед. срока службы',
        'Срок службы',
        'Код ТНВЭД',
        'Дата_от',
        'Дата_до',
        'Количество',
        'Страна',
        'Декларация соответствия',
    ]
    MATERIAL_WITH_CHILDREN_START_EXT = [
        ['Код товара', 'Код ТНВЭД', 'Код категории', 'Полное наименование товара', 'Товарный знак',
         'Номинальное количество', 'Номинальное количество', 'Вид товара', 'Предназначено для детей',
         'Состав товара / материал изделия', 'Характеристика срока использования товара', 'Срок службы товара',
         'Срок службы товара', 'Код ТНВЭД', 'Статус карточки товара в Каталоге',
         'Результат обработки данных в Каталоге', '', '', '', '', '', ''],
        ['GTIN', 'Tnved', 'k3', '2478', '2504', '23820', '23820', '12', '15823', '24341', '23513', '23515',
         '23515', '13933', 'status', 'result', '', '', '', 'количество', 'страна', 'сертификация'],
        ['value', 'value', 'value', 'value', 'value', 'type', 'value', 'value', 'value', 'value', 'value', 'type',
         'value', 'value', 'value', 'value', '', '', '', 'количество', 'страна', 'сертификация'],
        ['', '', 'Значение из справочника, id', 'Текстовое значение',
         'Значение из справочника, Текстовое значение', 'Тип (из справочника)', 'Числовое значение',
         'Значение из справочника, Текстовое значение', 'Значение из справочника, Текстовое значение',
         'Текстовое значение', 'Значение из справочника, Текстовое значение', 'Тип (из справочника)',
         'Числовое значение', 'Значение из справочника, Текстовое значение',
         'Текстовое поле (Черновик или На модерации)', 'Заполняется автоматически при загрузке в систему',
         '', '', '', 'количество', 'страна', 'сертификация']
    ]
    MATERIAL_WITH_CHILDREN_PRELOAD_START = [
        'Код ТНВЭД',
        'Код категории',
        'Полное_наименование_товара',
        'Товарный знак',
        'Тип ном._кол-ва',
        'Номинальное_количество',
        'Вид товара',
        'Для детей',
        'Состав товара / материал изделия',
        'Хар-ка срока использования',
        'Ед. срока службы',
        'Срок службы',
        'Код ТНВЭД',
        'Дата_от',
        'Дата_до',
        'Количество',
        'Страна',
        'Декларация соответствия',
    ]
    TOOTH_START_EXT = [
        ['Код товара', 'Код ТНВЭД', 'Код категории', 'Полное наименование товара', 'Товарный знак',
         'Номинальное количество', 'Номинальное количество', 'Вид товара', 'Предназначено для детей',
         'Характеристика срока использования товара', 'Состав товара', 'Состав товара',
         'Состав товара / материал изделия', 'Срок службы товара', 'Срок службы товара', 'Код ТНВЭД',
         'Статус карточки товара в Каталоге', 'Результат обработки данных в Каталоге',
         '', '', '', '', '', ''],
        ['GTIN', 'Tnved', 'k3', '2478', '2504', '23820', '23820', '12', '15823', '23513',
         '23847', '23847', '24341', '23515', '23515', '13933', 'status', 'result',
         '', '', '', 'количество', 'страна', 'сертификация'],
        ['value', 'value', 'value', 'value', 'value', 'type', 'value', 'value', 'value', 'value',
         'type', 'value', 'value', 'type', 'value', 'value', 'value', 'value',
         '', '', '', 'количество', 'страна', 'сертификация'],
        ['', '', 'Значение из справочника, id', 'Текстовое значение',
         'Значение из справочника, Текстовое значение', 'Тип (из справочника)', 'Числовое значение',
         'Значение из справочника, Текстовое значение', 'Значение из справочника, Текстовое значение',
         'Значение из справочника, Текстовое значение', 'Тип (из справочника)', 'Текстовое значение',
         'Текстовое значение', 'Тип (из справочника)', 'Числовое значение',
         'Значение из справочника, Текстовое значение', 'Текстовое поле (Черновик или На модерации)',
         'Заполняется автоматически при загрузке в систему', '', '', '', 'количество', 'страна',
         'сертификация']
    ]
    TOILET_PAPER_START_EXT = [
        ['Код товара', 'Код ТНВЭД', 'Код категории', 'Полное наименование товара', 'Товарный знак',
         'Номинальное количество', 'Номинальное количество', 'Вид товара', 'Характеристика слоев изделия',
         'Предназначено для детей', 'Состав товара / материал изделия', 'Характеристика срока использования товара',
         'Срок службы товара', 'Срок службы товара', 'Код ТНВЭД', 'Статус карточки товара в Каталоге',
         'Результат обработки данных в Каталоге', '', '', '', '', '', ''],
        ['GTIN', 'Tnved', 'k3', '2478', '2504', '23820', '23820', '12', '24342', '15823', '24341', '23513', '23515',
         '23515', '13933', 'status', 'result', '', '', '', 'количество', 'страна', 'сертификация'],
        ['value', 'value', 'value', 'value', 'value', 'type', 'value', 'value', 'value', 'value', 'value', 'value', 'type',
         'value', 'value', 'value', 'value', '', '', '', 'количество', 'страна', 'сертификация'],
        ['', '', 'Значение из справочника, id', 'Текстовое значение',
         'Значение из справочника, Текстовое значение', 'Тип (из справочника)', 'Числовое значение',
         'Значение из справочника, Текстовое значение', 'Значение из справочника, Текстовое значение',
         'Значение из справочника, Текстовое значение', 'Текстовое значение', 'Значение из справочника, Текстовое значение',
         'Тип (из справочника)', 'Числовое значение', 'Значение из справочника, Текстовое значение',
         'Текстовое поле (Черновик или На модерации)', 'Заполняется автоматически при загрузке в систему',
         '', '', '', 'количество', 'страна', 'сертификация']
    ]
    TOILET_PAPER_PRELOAD_START = [
        'Код ТНВЭД',
        'Код категории',
        'Полное_наименование_товара',
        'Товарный знак',
        'Тип ном._кол-ва',
        'Номинальное_количество',
        'Вид товара',
        'Характеристика слоев изделия',
        'Для детей',
        'Состав товара / материал изделия',
        'Хар-ка срока использования',
        'Ед. срока службы',
        'Срок службы',
        'Код ТНВЭД',
        'Дата_от',
        'Дата_до',
        'Количество',
        'Страна',
        'Декларация соответствия',
    ]
    MATERIAL_NO_CHILDREN_START_EXT = [
        ['Код товара', 'Код ТНВЭД', 'Код категории', 'Полное наименование товара', 'Товарный знак',
         'Номинальное количество', 'Номинальное количество', 'Вид товара', 'Состав товара / материал изделия',
         'Характеристика срока использования товара', 'Срок службы товара', 'Срок службы товара', 'Код ТНВЭД',
         'Статус карточки товара в Каталоге', 'Результат обработки данных в Каталоге', '', '', '', '', ''],
        ['GTIN', 'Tnved', 'k3', '2478', '2504', '23820', '23820', '12', '24341', '23513', '23515', '23515', '13933',
         'status', 'result', '', '', 'количество', 'страна', 'сертификация'],
        ['value', 'value', 'value', 'value', 'value', 'type', 'value', 'value', 'value', 'value', 'type', 'value', 'value',
         'value', 'value', '', '', 'количество', 'страна', 'сертификация'],
        ['', '', 'Значение из справочника, id', 'Текстовое значение',
         'Значение из справочника, Текстовое значение', 'Тип (из справочника)', 'Числовое значение',
         'Значение из справочника, Текстовое значение', 'Текстовое значение', 'Значение из справочника, Текстовое значение',
         'Тип (из справочника)', 'Числовое значение', 'Значение из справочника, Текстовое значение',
         'Текстовое поле (Черновик или На модерации)', 'Заполняется автоматически при загрузке в систему',
         '', '', 'количество', 'страна', 'сертификация']
    ]
    MATERIAL_NO_CHILDREN_PRELOAD_START = [
        'Код ТНВЭД',
        'Код категории',
        'Полное_наименование_товара',
        'Товарный знак',
        'Тип ном._кол-ва',
        'Номинальное_количество',
        'Вид товара',
        'Состав товара / материал изделия',
        'Хар-ка срока использования',
        'Ед. срока службы',
        'Срок службы',
        'Код ТНВЭД',
        'Дата_от',
        'Дата_до',
        'Количество',
        'Страна',
        'Декларация соответствия',
    ]

    @classmethod
    def is_razor_subcategory(cls, subcategory: str | None) -> bool:
        return str(subcategory or '').strip() == cls.RAZOR_SUBCATEGORY

    @classmethod
    def is_tooth_subcategory(cls, subcategory: str | None) -> bool:
        return str(subcategory or '').strip() == cls.TOOTH_SUBCATEGORY

    @classmethod
    def is_nails_subcategory(cls, subcategory: str | None) -> bool:
        return str(subcategory or '').strip() == cls.NAILS_SUBCATEGORY

    @classmethod
    def clean_optional_value(cls, value) -> str:
        cleaned = str(value or '').strip()
        if cleaned.lower() in cls.BLANK_STRING_VALUES:
            return ''
        return cleaned

    @staticmethod
    def get_subcategory_config(subcategory: str | None) -> dict | None:
        from views.main.categories.cosmetics.subcategories import get_subcategory_config

        return get_subcategory_config(subcategory)

    @classmethod
    def has_export_material_field(cls, subcategory: str | None) -> bool:
        config = cls.get_subcategory_config(subcategory) or {}
        return bool(config.get("export_has_material_field"))

    @classmethod
    def has_export_children_field(cls, subcategory: str | None) -> bool:
        config = cls.get_subcategory_config(subcategory) or {}
        return bool(config.get("export_has_children_field"))

    @classmethod
    def has_export_layers_field(cls, subcategory: str | None) -> bool:
        config = cls.get_subcategory_config(subcategory) or {}
        return bool(config.get("export_has_layers_field"))

    @classmethod
    def is_material_with_children_subcategory(cls, subcategory: str | None) -> bool:
        return cls.has_export_material_field(subcategory) and cls.has_export_children_field(subcategory) and not cls.has_export_layers_field(subcategory)

    @classmethod
    def is_material_with_children_and_layers_subcategory(cls, subcategory: str | None) -> bool:
        return cls.has_export_material_field(subcategory) and cls.has_export_children_field(subcategory) and cls.has_export_layers_field(subcategory)

    @classmethod
    def is_material_no_children_subcategory(cls, subcategory: str | None) -> bool:
        return cls.has_export_material_field(subcategory) and not cls.has_export_children_field(subcategory) and not cls.has_export_layers_field(subcategory)

    @staticmethod
    def build_full_name(el) -> str:
        trademark = OrdersProcessor.eatp(str(el.trademark or '').strip(), "trademark").strip()
        parts = [str(el.type or '').strip(), trademark, str(el.full_name_extra or '').strip()]
        return " ".join(part for part in parts if part).strip()

    @staticmethod
    def get_children_value(el) -> str:
        value = getattr(el, "for_children", False)
        if isinstance(value, str):
            return "ДА" if value.strip().upper() == "ДА" else "НЕТ"
        return "ДА" if bool(value) else "НЕТ"

    @classmethod
    def get_category_code(cls, subcategory: str, tnved_code: str | None = None) -> str:
        from views.main.categories.cosmetics.subcategories.registry import SUBCATEGORY_CONFIG

        config = cls.get_subcategory_config(subcategory)
        if config:
            category_code_by_tnved = config.get("category_code_by_tnved", {}) or {}
            if tnved_code and category_code_by_tnved:
                resolved = str(category_code_by_tnved.get(str(tnved_code).strip(), '') or '').strip()
                if resolved:
                    return resolved
            return str(config.get("category_code", "") or "")

        # Fallback for legacy/invalid subcategory values to keep exports working.
        default_config = next(iter(SUBCATEGORY_CONFIG.values()), None)
        if not default_config:
            return ""

        return str(default_config.get("category_code", "") or "")

    @staticmethod
    def get_certification(el) -> str:
        if not el.rd_type or not el.rd_name or not el.rd_date:
            return ''
        return f"{el.rd_type[0]} {el.rd_name} от {el.rd_date.strftime('%d.%m.%Y')}"

    def get_excel_start_data_ext(self):
        first_subcategory = self.source_orders_list[0].subcategory if self.source_orders_list else None
        if self.is_razor_subcategory(first_subcategory):
            return copy(settings.Cosmetics.START_EXT_RAZOR)
        if self.is_tooth_subcategory(first_subcategory):
            return copy(self.TOOTH_START_EXT)
        if self.is_nails_subcategory(first_subcategory):
            return copy(self.NAILS_START_EXT)
        if self.is_material_with_children_and_layers_subcategory(first_subcategory):
            return copy(self.TOILET_PAPER_START_EXT)
        if self.is_material_no_children_subcategory(first_subcategory):
            return copy(self.MATERIAL_NO_CHILDREN_START_EXT)
        if self.is_material_with_children_subcategory(first_subcategory):
            return copy(self.MATERIAL_WITH_CHILDREN_START_EXT)
        return copy(settings.Cosmetics.START_EXT)

    @staticmethod
    def prepare_ext_data(orders_list: list, flag_046: bool = False, has_aggr: bool = False) -> tuple[list, list, list]:
        include_gtin = any(
            getattr(position, "gtin", None)
            or any(getattr(sq, "gtin", None) for sq in getattr(position, "sizes_quantities", ()))
            for position in orders_list
        )
        res_list_common = []
        res_list_outer = []
        res_list_inner = []

        for el in orders_list:
            trademark = OrdersProcessor.placeholder_export_value(el.trademark, "trademark")
            full_name = CosmeticsProcessor.build_full_name(el)
            category_code = CosmeticsProcessor.get_category_code(el.subcategory, el.tnved_code)
            certification = CosmeticsProcessor.get_certification(el)
            children_value = CosmeticsProcessor.get_children_value(el)
            content = OrdersProcessor.normalize_export_content(CosmeticsProcessor.clean_optional_value(el.content))
            content_type = CosmeticsProcessor.clean_optional_value(el.content_type)
            complectation = CosmeticsProcessor.clean_optional_value(el.complectation)

            if CosmeticsProcessor.is_razor_subcategory(el.subcategory):
                is_replaceable_razor = str(el.tnved_code or '').strip() == CosmeticsProcessor.RAZOR_REPLACEABLE_TNVED_CODE
                temp_list = [
                    '',
                    el.tnved_code,
                    category_code,
                    full_name,
                    trademark,
                    el.nominal_quantity_type,
                    el.nominal_quantity,
                    el.type,
                    el.blade_count if is_replaceable_razor else '',
                    complectation if is_replaceable_razor else '',
                    el.usage_term_type,
                    'мес',
                    el.service_life,
                    el.tnved_code,
                    '',
                    '',
                    el.sl_date_from.strftime('%d.%m.%Y') if el.sl_date_from else '',
                    el.sl_date_to.strftime('%d.%m.%Y') if el.sl_date_to else '',
                    el.quantity,
                    el.country,
                    certification,
                ]
            elif CosmeticsProcessor.is_tooth_subcategory(el.subcategory):
                tnved_code = str(el.tnved_code or '').strip()
                content_type = content_type if tnved_code in ('3306100000', '3306900000') else ''
                content_product = content if tnved_code in ('3306100000', '3306900000') else ''
                content_material = content if tnved_code in ('3306200000', '9603210000') else ''
                temp_list = [
                    '',
                    el.tnved_code,
                    category_code,
                    full_name,
                    trademark,
                    el.nominal_quantity_type,
                    el.nominal_quantity,
                    el.type,
                    children_value,
                    el.usage_term_type,
                    content_type,
                    content_product,
                    content_material,
                    'мес',
                    el.service_life,
                    el.tnved_code,
                    '',
                    '',
                    el.sl_date_from.strftime('%d.%m.%Y') if el.sl_date_from else '',
                    el.sl_date_to.strftime('%d.%m.%Y') if el.sl_date_to else '',
                    '',
                    el.quantity,
                    el.country,
                    certification,
                ]
            elif CosmeticsProcessor.is_nails_subcategory(el.subcategory):
                temp_list = [
                    '',
                    el.tnved_code,
                    category_code,
                    full_name,
                    trademark,
                    el.nominal_quantity_type,
                    el.nominal_quantity,
                    el.type,
                    children_value,
                    el.usage_term_type,
                    content_type,
                    content,
                    complectation,
                    'мес',
                    el.service_life,
                    el.tnved_code,
                    '',
                    '',
                    el.sl_date_from.strftime('%d.%m.%Y') if el.sl_date_from else '',
                    el.sl_date_to.strftime('%d.%m.%Y') if el.sl_date_to else '',
                    '',
                    el.quantity,
                    el.country,
                    certification,
                ]
            elif CosmeticsProcessor.is_material_with_children_subcategory(el.subcategory):
                temp_list = [
                    '',
                    el.tnved_code,
                    category_code,
                    full_name,
                    trademark,
                    el.nominal_quantity_type,
                    el.nominal_quantity,
                    el.type,
                    children_value,
                    content,
                    el.usage_term_type,
                    'мес',
                    el.service_life,
                    el.tnved_code,
                    '',
                    '',
                    el.sl_date_from.strftime('%d.%m.%Y') if el.sl_date_from else '',
                    el.sl_date_to.strftime('%d.%m.%Y') if el.sl_date_to else '',
                    '',
                    el.quantity,
                    el.country,
                    certification,
                ]
            elif CosmeticsProcessor.is_material_with_children_and_layers_subcategory(el.subcategory):
                temp_list = [
                    '',
                    el.tnved_code,
                    category_code,
                    full_name,
                    trademark,
                    el.nominal_quantity_type,
                    el.nominal_quantity,
                    el.type,
                    el.layers_characteristic,
                    children_value,
                    content,
                    el.usage_term_type,
                    'мес',
                    el.service_life,
                    el.tnved_code,
                    '',
                    '',
                    el.sl_date_from.strftime('%d.%m.%Y') if el.sl_date_from else '',
                    el.sl_date_to.strftime('%d.%m.%Y') if el.sl_date_to else '',
                    '',
                    el.quantity,
                    el.country,
                    certification,
                ]
            elif CosmeticsProcessor.is_material_no_children_subcategory(el.subcategory):
                temp_list = [
                    '',
                    el.tnved_code,
                    category_code,
                    full_name,
                    trademark,
                    el.nominal_quantity_type,
                    el.nominal_quantity,
                    el.type,
                    content,
                    el.usage_term_type,
                    'мес',
                    el.service_life,
                    el.tnved_code,
                    '',
                    '',
                    el.sl_date_from.strftime('%d.%m.%Y') if el.sl_date_from else '',
                    el.sl_date_to.strftime('%d.%m.%Y') if el.sl_date_to else '',
                    el.quantity,
                    el.country,
                    certification,
                ]
            else:
                temp_list = [
                    '',
                    el.tnved_code,
                    category_code,
                    full_name,
                    trademark,
                    el.nominal_quantity_type,
                    el.nominal_quantity,
                    el.type,
                    children_value,
                    el.usage_term_type,
                    content_type,
                    content,
                    'мес',
                    el.service_life,
                    el.tnved_code,
                    '',
                    '',
                    el.sl_date_from.strftime('%d.%m.%Y') if el.sl_date_from else '',
                    el.sl_date_to.strftime('%d.%m.%Y') if el.sl_date_to else '',
                    '',
                    el.quantity,
                    el.country,
                    certification,
                ]
            if include_gtin:
                temp_list = OrdersProcessor.export_gtin_row(temp_list, el, settings.Cosmetics.CATEGORY, flag_046, include_gtin)
            res_list_common.append(temp_list)
            if (el.country or '').upper() in settings.COUNTRIES_INNER:
                res_list_inner.append(temp_list)
            else:
                res_list_outer.append(temp_list)

        return res_list_common, res_list_outer, res_list_inner


class ToysProcessor(OrdersProcessor):
    DOLL_ACCESSORIES_SUBCATEGORY = "doll_accessories"
    NO_CATEGORY_CODE_SUBCATEGORIES = {"scale_models_other", "electric_train_sets"}
    DRIVE_TYPE_SUBCATEGORIES = {
        "motorized_toys",
        "animal_creature",
        "musical_toy_instruments",
        "dolls_human_figures",
    }
    DRIVE_TYPE_START_EXT_COLUMN = (
        "Тип привода в движение",
        "15453",
        "value",
        "Значение из справочника, Текстовое значение",
    )
    DRIVE_TYPE_PRELOAD_COLUMN = "Тип привода в движение"

    @staticmethod
    def has_drive_type_subcategory(orders_list: list) -> bool:
        return any(getattr(el, "subcategory", None) in ToysProcessor.DRIVE_TYPE_SUBCATEGORIES for el in orders_list)

    @staticmethod
    def has_category_code_subcategory(orders_list: list) -> bool:
        return any(
            getattr(el, "subcategory", None) not in ToysProcessor.NO_CATEGORY_CODE_SUBCATEGORIES
            for el in orders_list
        )

    @staticmethod
    def remove_start_column(start_rows: list, column_index: int) -> list:
        rows = [list(row) for row in start_rows]
        for row in rows:
            if len(row) > column_index:
                row.pop(column_index)
        return rows

    @staticmethod
    def get_drive_type_start_ext() -> list:
        start_ext = [list(row) for row in settings.Toys.START_EXT]
        for row, value in zip(start_ext, ToysProcessor.DRIVE_TYPE_START_EXT_COLUMN):
            row.insert(10, value)
        return start_ext

    @staticmethod
    def get_drive_type_preload_start() -> list:
        start_preload = copy(settings.Toys.START_PRELOAD)
        start_preload.insert(9, ToysProcessor.DRIVE_TYPE_PRELOAD_COLUMN)
        return start_preload

    @staticmethod
    def build_full_name(el) -> str:
        trademark = OrdersProcessor.eatp(str(el.trademark or '').strip(), "trademark").strip()
        parts = [str(el.type or '').strip(), trademark, str(el.full_name_extra or '').strip()]
        return " ".join(part for part in parts if part).strip()

    @staticmethod
    def get_certification(el) -> str:
        if not el.rd_type or not el.rd_name or not el.rd_date:
            return ''
        return f"{el.rd_type[0]} {el.rd_name} от {el.rd_date.strftime('%d.%m.%Y')}"

    def get_excel_start_data_ext(self):
        if ToysProcessor.has_drive_type_subcategory(self.source_orders_list):
            start_ext = ToysProcessor.get_drive_type_start_ext()
        else:
            start_ext = copy(settings.Toys.START_EXT)
        if not ToysProcessor.has_category_code_subcategory(self.source_orders_list):
            return ToysProcessor.remove_start_column(start_ext, 2)
        return start_ext

    @staticmethod
    def prepare_ext_data(orders_list: list, flag_046: bool = False, has_aggr: bool = False) -> tuple[list, list, list]:
        include_gtin = any(
            getattr(position, "gtin", None)
            or any(getattr(sq, "gtin", None) for sq in getattr(position, "sizes_quantities", ()))
            for position in orders_list
        )
        res_list_common = []
        res_list_outer = []
        res_list_inner = []
        include_category_code = ToysProcessor.has_category_code_subcategory(orders_list)

        for el in orders_list:
            trademark = OrdersProcessor.placeholder_export_value(el.trademark, "trademark")
            full_name = ToysProcessor.build_full_name(el)
            certification = ToysProcessor.get_certification(el)
            content = OrdersProcessor.normalize_export_content(el.content)
            temp_list = [
                '',
                el.tnved_code,
                full_name,
                trademark,
                el.okpd2_code,
                el.model_article_type,
                el.model_article,
                'нет',
                el.type,
            ]
            if include_category_code:
                temp_list.insert(2, el.category_code)
            if ToysProcessor.has_drive_type_subcategory(orders_list):
                temp_list.append(el.drive_type or '')
            temp_list.extend([
                el.material,
                el.min_child_age,
                el.usage_term_type,
                '',
                content,
                el.service_life_type,
                el.service_life,
                el.tnved_code,
                '',
                '',
                el.sl_date_from.strftime('%d.%m.%Y') if el.sl_date_from else '',
                el.sl_date_to.strftime('%d.%m.%Y') if el.sl_date_to else '',
                el.quantity,
                el.country,
                certification,
            ])
            if include_gtin:
                temp_list = OrdersProcessor.export_gtin_row(temp_list, el, settings.Toys.CATEGORY, flag_046, include_gtin)
            res_list_common.append(temp_list)
            if (el.country or '').upper() in settings.COUNTRIES_INNER:
                res_list_inner.append(temp_list)
            else:
                res_list_outer.append(temp_list)

        return res_list_common, res_list_outer, res_list_inner


class ClothesProcessor(OrdersProcessor):

    @staticmethod
    def prepare_ext_data(orders_list: list, flag_046: bool = False, has_aggr: bool = False) -> tuple[list, list, list]:
        include_gtin = any(
            getattr(position, "gtin", None)
            or any(getattr(sq, "gtin", None) for sq in getattr(position, "sizes_quantities", ()))
            for position in orders_list
        )
        res_list_common = []
        res_list_outer = []
        res_list_inner = []
        actual_date = datetime.now().strftime('%d.%m.%Y')
        for el in orders_list:

            tnved = el.tnved_code
            category_code = resolve_clothes_category_code(tnved)

            declar_doc = f"{el.rd_type[0]} {el.rd_name} от {el.rd_date.strftime('%d.%m.%Y')}" \
                if all([el.rd_date, el.rd_type, el.rd_name]) else ''
            for sq in el.sizes_quantities:
                quantity = sq.quantity * el.box_quantity
                if has_aggr and sq.aggr_order_size:
                    quantity *= sq.aggr_order_size.aggr_order.quantity
                trademark = OrdersProcessor.placeholder_export_value(el.trademark, "trademark")
                article = OrdersProcessor.placeholder_export_value(el.article, "article")
                size_type = OrdersProcessor.normalize_length_width_size_type_for_export(sq.size_type)
                size = OrdersProcessor.normalize_length_width_size_for_export(sq.size, sq.size_type)
                content = OrdersProcessor.normalize_export_content(el.content)

                gender_dec = ClothesProcessor.get_gender_dec(clothes_type=el.type, gender=el.gender, subcategory=el.subcategory)
                gender = ClothesProcessor.get_gender(gender=el.gender) if not flag_046 \
                    else ClothesProcessor.get_gender_046(gender=el.gender)
                full_name = f'{el.type} {gender_dec} ' \
                            f'{OrdersProcessor.eatp(value=el.trademark, field_type="trademark")} {OrdersProcessor.eatp(value=el.article, field_type="article")} цвет {el.color} р. {size}'

                temp_list = [tnved, category_code, full_name,
                             trademark, 'Артикул', article, el.type, el.color, gender, size_type, size,
                             content, tnved, (settings.Clothes.CHILDREN_NUMBER_STANDART if el.is_children
                                              else settings.Clothes.NUMBER_STANDART),
                             '', '', el.article_price, el.tax, quantity, '', '', el.country,
                             declar_doc, ] if not flag_046 else \
                            ['', '', article, actual_date, full_name, trademark, settings.COUNTRIES_CODES.get(el.country), '',
                             '', settings.Clothes.TYPES_CODES.get(el.type), '', tnved,
                             settings.Clothes.SYZE_TYPES_CODES.get(size_type), size, '', el.color, '', gender,
                             content, 'НЕТ', 'ДА', 'НЕТ', 'НЕТ', 'НЕТ', '', 'НЕТ', '', '', '',
                             quantity, declar_doc, ]
                if include_gtin:
                    temp_list = OrdersProcessor.export_gtin_row(temp_list, el, settings.Clothes.CATEGORY, flag_046, include_gtin, size=sq)
                res_list_common.append(temp_list)
                if el.country.upper() in settings.COUNTRIES_INNER:
                    res_list_inner.append(temp_list)
                else:
                    res_list_outer.append(temp_list)

        return res_list_common, res_list_outer, res_list_inner

    @staticmethod
    def get_tnved(clothes_type: str, gender: str, content: str) -> str:
        tnved_tuple = settings.Clothes.TNVED_CODE
        leather = check_leather(content)
        upper_clothes = settings.Clothes.UPPER_TYPES
        gender_list = settings.Clothes.GENDERS
        tnved = tnved_tuple[3]
        if leather:
            tnved = tnved_tuple[0]
        elif clothes_type in upper_clothes:
            tnved = tnved_tuple[3]
        elif gender == gender_list[1]:
            tnved = tnved_tuple[1]
        elif gender == gender_list[0] or gender == gender_list[2] or gender == gender_list[3]:
            tnved = tnved_tuple[2]

        return tnved

    @staticmethod
    def get_gender_dec(clothes_type: str, gender: str, subcategory: str) -> Optional[str]:
        match subcategory:
            case ClothesSubcategories.underwear.value:
                declination_dict = UNDERWEAR_DEC_DICT
            case ClothesSubcategories.swimming_accessories.value:
                declination_dict = SWIMMING_ACCESSORIES_DEC_DICT
            case ClothesSubcategories.hats.value:
                declination_dict = HATS_DEC_DICT
            case ClothesSubcategories.gloves.value:
                declination_dict = GLOVES_DEC_DICT
            case ClothesSubcategories.shawls.value:
                declination_dict = SHAWLS_DEC_DICT
            case _:
                declination_dict = settings.Clothes.DEC

        if declination_dict.get(clothes_type):
            return declination_dict.get(clothes_type).get(gender, '')
        else:
            return ''

    @staticmethod
    def get_gender(gender: str) -> Optional[str]:
        gender_value = gender.capitalize()
        return settings.Clothes.GENDERS_ORDER.get(gender_value)

    @staticmethod
    def get_gender_046(gender: str) -> Optional[str]:
        gender_value = gender.capitalize()
        return settings.Clothes.GENDERS_ORDER_046.get(gender_value)


class SocksProcessor(OrdersProcessor):

    @staticmethod
    def prepare_ext_data(orders_list: list, flag_046: bool = False, has_aggr: bool = False) -> tuple[list, list, list]:
        include_gtin = any(
            getattr(position, "gtin", None)
            or any(getattr(sq, "gtin", None) for sq in getattr(position, "sizes_quantities", ()))
            for position in orders_list
        )
        res_list_common = []
        res_list_outer = []
        res_list_inner = []

        actual_date = datetime.now().strftime('%d.%m.%Y')
        for el in orders_list:

            tnved = el.tnved_code
            category_code = resolve_clothes_category_code(tnved)

            declar_doc = f"{el.rd_type[0]} {el.rd_name} от {el.rd_date.strftime('%d.%m.%Y')}" \
                if all([el.rd_date, el.rd_type, el.rd_name]) else ''
            for sq in el.sizes_quantities:
                quantity = sq.quantity * el.box_quantity
                if has_aggr and sq.aggr_order_size:
                    quantity *= sq.aggr_order_size.aggr_order.quantity
                trademark = OrdersProcessor.placeholder_export_value(el.trademark, "trademark")
                article = OrdersProcessor.placeholder_export_value(el.article, "article")
                size_type = OrdersProcessor.normalize_length_width_size_type_for_export(sq.size_type)
                size = OrdersProcessor.normalize_length_width_size_for_export(sq.size, sq.size_type)
                size, size_type = socks_size_for_export(size, size_type, flag_046)
                content = OrdersProcessor.normalize_export_content(el.content)

                gender_dec = 'детские' if getattr(el, 'is_children', False) else (
                    SocksProcessor.get_gender_dec(clothes_type=el.type, gender=el.gender) or '')
                gender = SocksProcessor.get_gender(gender=el.gender) if not flag_046 \
                    else SocksProcessor.get_gender_046(gender=el.gender)
                full_name = f'{el.type} {gender_dec} ' \
                            f'{OrdersProcessor.eatp(value=el.trademark, field_type="trademark")} {OrdersProcessor.eatp(value=el.article, field_type="article")} цвет {el.color} р. {size}'

                temp_list = [tnved, category_code, full_name,
                             trademark, 'Артикул', article, el.type, el.color, gender, size_type, size,
                             content, tnved, (settings.Socks.CHILDREN_NUMBER_STANDART if getattr(el, "is_children", False)
                                              else settings.Socks.NUMBER_STANDART),
                             '', '', el.article_price, el.tax, quantity, '', '', el.country,
                             declar_doc, ] if not flag_046 else \
                            ['', '', article, actual_date, full_name, trademark, settings.COUNTRIES_CODES.get(el.country), '',
                             '', settings.Socks.TYPES_CODES.get(el.type), '', tnved,
                             settings.Socks.SYZE_TYPES_CODES.get(size_type), size, '', el.color, '', gender,
                             content, 'НЕТ', 'ДА', 'НЕТ', 'НЕТ', 'НЕТ', '', 'НЕТ', '', '', '',
                             quantity, declar_doc, ]
                if include_gtin:
                    temp_list = OrdersProcessor.export_gtin_row(temp_list, el, settings.Socks.CATEGORY, flag_046, include_gtin, size=sq)
                res_list_common.append(temp_list)
                if el.country.upper() in settings.COUNTRIES_INNER:
                    res_list_inner.append(temp_list)
                else:
                    res_list_outer.append(temp_list)

        return res_list_common, res_list_outer, res_list_inner

    @staticmethod
    def get_gender_dec(clothes_type: str, gender: str) -> Optional[str]:
        declination_dict = settings.Socks.DEC
        return declination_dict.get('socks').get(gender)


    @staticmethod
    def get_gender(gender: str) -> Optional[str]:
        gender_value = gender.capitalize()
        #same genders as in clothes
        return settings.Clothes.GENDERS_ORDER.get(gender_value)

    @staticmethod
    def get_gender_046(gender: str) -> Optional[str]:
        # same genders as in clothes
        gender_value = gender.capitalize()
        return settings.Clothes.GENDERS_ORDER_046.get(gender_value)


# not used currently
def orders_list_get(model: db.Model) -> Optional[Union[tuple, list]]:
    order_list = [o for o in model]
    if order_list:
        return order_list
    else:
        return None, None


def get_download_info(o_id, user: User, flag_046: bool = False) -> Union[Response, tuple]:
    category_name_excel = ''  # for filename if we got subcategory

    # Read the category without triggering joined loads of all position tables.
    category = (Order.query.with_entities(Order.category)
                .filter(Order.id == o_id, ~Order.to_delete).scalar())
    load_options = (category_order_load_options(category)
                    if category in settings.CATEGORIES_UPLOAD else [lazyload("*")])
    order = (Order.query.options(*load_options)
             .filter(Order.id == o_id, ~Order.to_delete).first())
    if not order:
        flash(message=settings.Messages.EMPTY_ORDER, category='error')
        # return redirect(url_for('main.enter'))
        return (None,) * 12

    order_num = order.order_idn
    company_idn = order.company_idn
    company_type = order.company_type
    company_name = order.company_name
    edo_type = order.edo_type
    edo_id = order.edo_id
    mark_type = order.mark_type
    c_name = user.login_name
    c_phone = user.phone
    c_email = user.email
    if not user.partners:
        c_partner_code = settings.NO_PARTNER_CODE
    else:
        c_partner_code = user.partners[0].code if user.role != settings.SUPER_USER else settings.SU_PARTNER

    if order.category == settings.Shoes.CATEGORY:
        order_list = order.shoes
        if not order_list:
            flash(message=settings.Messages.EMPTY_ORDER, category='error')

            return (None,) * 12  # say hi hardcode

        category = settings.Shoes.CATEGORY
        rd_exist, quantity_list_raw, pos_count, orders_pos_count = order_count(category=category, order_list=order_list, order_has_aggr=order.has_aggr, order_id=order.id)

        op = ShoesProcessor(category=settings.Shoes.CATEGORY, company_idn=company_idn, orders_list=order_list,
                            flag_046=flag_046)
    elif order.category == settings.Clothes.CATEGORY:
        # order_list, old_tnved, new_tnved = helper_get_clothes_divided_list(order_id=o_id,)
        order_list = order.clothes
        if not order_list:
            flash(message=settings.Messages.EMPTY_ORDER, category='error')

            return (None,) * 12

        category = settings.Clothes.CATEGORY
        rd_exist, quantity_list_raw, pos_count, orders_pos_count = order_count(category=category, order_list=order_list, order_has_aggr=order.has_aggr, order_id=order.id)

        from utilities.support import get_subcategory
        subcategory = get_subcategory(order_id=o_id, category=settings.Clothes.CATEGORY)

        category_name_excel = settings.SUB_CATEGORIES_DICT.get(subcategory) if subcategory in ClothesSubcategories.__members__  and subcategory != ClothesSubcategories.common.value else category

        op = ClothesProcessor(category=category, company_idn=company_idn, orders_list=order_list, flag_046=flag_046, has_aggr=order.has_aggr)

    elif order.category == settings.Socks.CATEGORY:
        # order_list, old_tnved, new_tnved = helper_get_clothes_divided_list(order_id=o_id,)
        order_list = order.socks
        if not order_list:
            flash(message=settings.Messages.EMPTY_ORDER, category='error')

            return (None,) * 12

        category = settings.Socks.CATEGORY
        rd_exist, quantity_list_raw, pos_count, orders_pos_count = order_count(category=category, order_list=order_list, order_has_aggr=order.has_aggr, order_id=order.id)

        op = SocksProcessor(category=category, company_idn=company_idn, orders_list=order_list, flag_046=flag_046, has_aggr=order.has_aggr)

    elif order.category == settings.Linen.CATEGORY:
        order_list = order.linen
        if not order_list:
            flash(message=settings.Messages.EMPTY_ORDER, category='error')

            return (None,) * 12

        category = settings.Linen.CATEGORY
        rd_exist, quantity_list_raw, pos_count, orders_pos_count = order_count(category=category, order_list=order_list, order_has_aggr=order.has_aggr, order_id=order.id)

        op = LinenProcessor(category=category, company_idn=company_idn, orders_list=order_list)
    elif order.category == settings.Parfum.CATEGORY:
        order_list = order.parfum
        pos_count = len(order_list)
        if not order_list:
            flash(message=settings.Messages.EMPTY_ORDER, category='error')

            return (None,) * 12

        rd_exist = True if [el.rd_type for el in order_list if el.rd_type] else False
        orders_pos_count = sum([el.quantity for el in order_list])
        category = settings.Parfum.CATEGORY
        op = ParfumProcessor(category=category, company_idn=company_idn, orders_list=order_list)
    elif order.category == settings.Cosmetics.CATEGORY:
        order_list = order.cosmetics
        if not order_list:
            flash(message=settings.Messages.EMPTY_ORDER, category='error')
            return (None,) * 12

        category = settings.Cosmetics.CATEGORY
        from utilities.support import get_subcategory
        subcategory = get_subcategory(order_id=o_id, category=category)
        if subcategory:
            order_list = [el for el in order_list if el.subcategory == subcategory]
        if not order_list:
            flash(message=settings.Messages.EMPTY_ORDER, category='error')
            return (None,) * 12
        rd_exist = True if [el.rd_type for el in order_list if el.rd_type] else False
        pos_count = len(order_list)
        orders_pos_count = sum([el.quantity for el in order_list])
        category_name_excel = settings.SUB_CATEGORIES_DICT.get(subcategory, category)
        op = CosmeticsProcessor(category=category, company_idn=company_idn, orders_list=order_list)
    elif order.category == settings.Toys.CATEGORY:
        order_list = order.toys
        if not order_list:
            flash(message=settings.Messages.EMPTY_ORDER, category='error')
            return (None,) * 12

        category = settings.Toys.CATEGORY
        from utilities.support import get_subcategory
        subcategory = get_subcategory(order_id=o_id, category=category)
        if subcategory:
            order_list = [el for el in order_list if el.subcategory == subcategory]
        if not order_list:
            flash(message=settings.Messages.EMPTY_ORDER, category='error')
            return (None,) * 12
        rd_exist = True if [el.rd_type for el in order_list if el.rd_type] else False
        pos_count = len(order_list)
        orders_pos_count = sum([el.quantity for el in order_list])
        category_name_excel = settings.SUB_CATEGORIES_DICT.get(subcategory, category)
        op = ToysProcessor(category=category, company_idn=company_idn, orders_list=order_list)

    else:
        flash(message=settings.Messages.CATEGORY_UNKNOWN_ERROR, category='error')

        return (None,) * 12

    category_name_excel = category if not category_name_excel else category_name_excel
    files_list = op.make_file(order=order, order_num=order_num, category=category_name_excel, pos_count=pos_count, orders_pos_count=orders_pos_count,
                              c_partner_code=c_partner_code, company_type=company_type, company_name=company_name,
                              company_idn=company_idn, edo_type=edo_type, edo_id=edo_id, mark_type=mark_type,
                              c_name=c_name, c_phone=c_phone, c_email=c_email)

    return rd_exist, company_idn, company_type, company_name, edo_type, edo_id, \
        mark_type, pos_count, orders_pos_count, category, \
        c_partner_code, files_list


# todo decompose common methods

def orders_download_common(user: User, o_id: int, flag_046: bool = False):

    rd_exist, company_idn, company_type, company_name, edo_type, edo_id, \
        mark_type, pos_count, orders_pos_count, category, \
        c_partner_code, files_list = get_download_info(o_id=o_id, user=user, flag_046=flag_046)
    if not mark_type:
        return redirect(url_for('main.index'))

    return send_file(files_list[0], download_name=files_list[1], as_attachment=True)


def orders_process_send_order(o_id: int, user: User, order_comment: str, order_idn: str,
                              su_exec_order_name: str = None,
                              flag_046: bool = False) -> bool:
    # if user.role == settings.ORD_USER and user.admin_parent_id:
    #     order_num = User.query.filter_by(id=user.admin_parent_id).order_by(desc(User.id)).first().admin_order_num
    #
    # elif user.role in [settings.ADMIN_USER, settings.SUPER_USER]:
    #     order_num = user.admin_order_num
    # else:
    #     flash(message=settings.Messages.TELEGRAM_SEND_ERROR, category='error')
    #     return False

    if user.is_at2:
        telegram_raw = user.telegram
        telegram_id = telegram_raw[0].channel_id if telegram_raw else settings.Telegram.TELEGRAM_MAIN_GROUP_ID
    else:
        telegram_id = settings.Telegram.TELEGRAM_MAIN_GROUP_ID

    rd_exist, company_idn, company_type, company_name, \
        edo_type, edo_id, mark_type, \
        pos_count,  orders_pos_count, \
        category,  p_code, files_list = get_download_info(o_id=o_id, user=user,
                                                          flag_046=flag_046)
    if not files_list:
        flash(message=settings.Messages.CATEGORY_UNKNOWN_ERROR, category='error')
        return False

    admin_user = User.query.filter_by(id=user.admin_parent_id).first() if user.role == settings.ORD_USER else user
    message = TelegramProcessor.make_message_tg(user=user, admin_user=admin_user if admin_user else None,
                                                order_comment=order_comment, company_idn=company_idn,
                                                company_type=company_type, company_name=company_name,
                                                edo_type=edo_type, edo_id=edo_id, mark_type=mark_type,
                                                pos_count=pos_count, orders_pos_count=orders_pos_count,
                                                su_exec_order_name=su_exec_order_name, reports_quantity=len(files_list),
                                                rd_exist=rd_exist, tg_order_num=order_idn
                                                )

    TelegramProcessor.send_message_tg.delay(
        message=message,
        group_id=telegram_id,
        files_list=files_list,
    ) if user.admin_parent_id != 2\
        else TelegramProcessor.send_message_text.delay(message=message, chat_id=telegram_id)
    # если клиент ruznak то не отправляем файл

    return True


def upload_errors_file(error_list: list) -> BytesIO:
    buf_error_list = map(lambda x: f"{x}\n".encode(), error_list)
    output = BytesIO()
    for e in buf_error_list:
        output.write(e)

    output.seek(0)
    return output


def _cosmetics_common_preload(company_idn: str, orders_list: list) -> tuple[list, list]:
    is_razor_preload = bool(orders_list) and CosmeticsProcessor.is_razor_subcategory(orders_list[0].subcategory)
    is_tooth_preload = bool(orders_list) and CosmeticsProcessor.is_tooth_subcategory(orders_list[0].subcategory)
    is_nails_preload = bool(orders_list) and CosmeticsProcessor.is_nails_subcategory(orders_list[0].subcategory)
    is_material_with_children_and_layers_preload = bool(orders_list) and CosmeticsProcessor.is_material_with_children_and_layers_subcategory(orders_list[0].subcategory)
    is_material_no_children_preload = bool(orders_list) and CosmeticsProcessor.is_material_no_children_subcategory(orders_list[0].subcategory)
    is_material_with_children_preload = bool(orders_list) and CosmeticsProcessor.is_material_with_children_subcategory(orders_list[0].subcategory)
    if is_razor_preload:
        start_list = copy(settings.Cosmetics.START_PRELOAD_RAZOR)
    elif is_tooth_preload:
        start_list = [
            'Код ТНВЭД',
            'Код категории',
            'Полное_наименование_товара',
            'Товарный знак',
            'Тип ном._кол-ва',
            'Номинальное_количество',
            'Вид товара',
            'Для детей',
            'Хар-ка срока использования',
            'Тип состава',
            'Состав товара',
            'Состав товара / материал изделия',
            'Ед. срока службы',
            'Срок службы',
            'Код ТНВЭД',
            'Дата_от',
            'Дата_до',
            'Количество',
            'Страна',
            'Декларация соответствия',
        ]
    elif is_nails_preload:
        start_list = copy(CosmeticsProcessor.NAILS_PRELOAD_START)
    elif is_material_with_children_and_layers_preload:
        start_list = copy(CosmeticsProcessor.TOILET_PAPER_PRELOAD_START)
    elif is_material_no_children_preload:
        start_list = copy(CosmeticsProcessor.MATERIAL_NO_CHILDREN_PRELOAD_START)
    elif is_material_with_children_preload:
        start_list = copy(CosmeticsProcessor.MATERIAL_WITH_CHILDREN_PRELOAD_START)
    else:
        start_list = copy(settings.Cosmetics.START_PRELOAD)

    c_proc = CosmeticsProcessor(company_idn=company_idn, category=settings.Cosmetics.CATEGORY, orders_list=orders_list)
    res_list_raw = c_proc.orders_list
    if is_razor_preload:
        res_list = list(map(lambda x: [
            x[1],   # Код ТНВЭД
            x[2],   # Код категории
            x[3],   # Полное наименование
            x[4],   # Товарный знак
            x[5],   # Тип ед. в потреб. упаковке
            x[6],   # Кол-во ед. в потреб. упаковке
            x[7],   # Вид товара
            x[8],   # Кол-во лезвий
            x[9],   # Комплектация
            x[10],  # Хар-ка срока использования
            x[11],  # Ед. срока службы
            x[12],  # Срок службы
            x[13],  # Код ТНВЭД
            x[16],  # Дата_от
            x[17],  # Дата_до
            x[18],  # Количество
            x[19],  # Страна
            x[20],  # Сертификация
        ], res_list_raw))
    elif is_tooth_preload:
        def build_tooth_preload_row(x):
            return [
                x[1],   # Код ТНВЭД
                x[2],   # Код категории
                x[3],   # Полное наименование
                x[4],   # Товарный знак
                x[5],   # Тип ном. кол-ва
                x[6],   # Номинальное количество
                x[7],   # Вид товара
                x[8],   # Для детей
                x[9],   # Хар-ка срока использования
                x[10],  # Тип состава
                x[11],  # Состав товара
                x[12],  # Состав товара / материал изделия
                x[13],  # Ед. срока службы
                x[14],  # Срок службы
                x[15],  # Код ТНВЭД
                x[18],  # Дата_от
                x[19],  # Дата_до
                x[21],  # Количество
                x[22],  # Страна
                x[23],  # Сертификация
            ]
        res_list = list(map(build_tooth_preload_row, res_list_raw))
    elif is_nails_preload:
        res_list = list(map(lambda x: [
            x[1],   # Код ТНВЭД
            x[2],   # Код категории
            x[3],   # Полное наименование
            x[4],   # Товарный знак
            x[5],   # Тип ном. кол-ва
            x[6],   # Номинальное количество
            x[7],   # Вид товара
            x[8],   # Для детей
            x[9],   # Хар-ка срока использования
            x[10],  # Тип состава
            x[11],  # Состав товара
            x[12],  # Комплектация
            x[13],  # Ед. срока службы
            x[14],  # Срок службы
            x[15],  # Код ТНВЭД
            x[18],  # Дата_от
            x[19],  # Дата_до
            x[21],  # Количество
            x[22],  # Страна
            x[23],  # Сертификация
        ], res_list_raw))
    elif is_material_with_children_and_layers_preload:
        res_list = list(map(lambda x: [
            x[1],   # Код ТНВЭД
            x[2],   # Код категории
            x[3],   # Полное наименование
            x[4],   # Товарный знак
            x[5],   # Тип ном. кол-ва
            x[6],   # Номинальное количество
            x[7],   # Вид товара
            x[8],   # Характеристика слоев изделия
            x[9],   # Для детей
            x[10],  # Состав товара / материал изделия
            x[11],  # Хар-ка срока использования
            x[12],  # Ед. срока службы
            x[13],  # Срок службы
            x[14],  # Код ТНВЭД
            x[17],  # Дата_от
            x[18],  # Дата_до
            x[20],  # Количество
            x[21],  # Страна
            x[22],  # Сертификация
        ], res_list_raw))
    elif is_material_no_children_preload:
        res_list = list(map(lambda x: [
            x[1],   # Код ТНВЭД
            x[2],   # Код категории
            x[3],   # Полное наименование
            x[4],   # Товарный знак
            x[5],   # Тип ном. кол-ва
            x[6],   # Номинальное количество
            x[7],   # Вид товара
            x[8],   # Состав товара / материал изделия
            x[9],   # Хар-ка срока использования
            x[10],  # Ед. срока службы
            x[11],  # Срок службы
            x[12],  # Код ТНВЭД
            x[15],  # Дата_от
            x[16],  # Дата_до
            x[17],  # Количество
            x[18],  # Страна
            x[19],  # Сертификация
        ], res_list_raw))
    elif is_material_with_children_preload:
        res_list = list(map(lambda x: [
            x[1],   # Код ТНВЭД
            x[2],   # Код категории
            x[3],   # Полное наименование
            x[4],   # Товарный знак
            x[5],   # Тип ном. кол-ва
            x[6],   # Номинальное количество
            x[7],   # Вид товара
            x[8],   # Для детей
            x[10],  # Хар-ка срока использования
            x[9],   # Состав товара / материал изделия
            x[11],  # Ед. срока службы
            x[12],  # Срок службы
            x[13],  # Код ТНВЭД
            x[16],  # Дата_от
            x[17],  # Дата_до
            x[19],  # Количество
            x[20],  # Страна
            x[21],  # Сертификация
        ], res_list_raw))
    else:
        res_list = list(map(lambda x: [
            x[1],   # Код ТНВЭД
            x[2],   # Код категории
            x[3],   # Полное наименование
            x[4],   # Товарный знак
            x[5],   # Тип ном. кол-ва
            x[6],   # Номинальное количество
            x[7],   # Вид товара
            x[8],   # Для детей
            x[9],   # Хар-ка срока использования
            x[10],  # Тип состава
            x[11],  # Состав товара
            x[12],  # Ед. срока службы
            x[13],  # Срок службы
            x[14],  # Код ТНВЭД
            x[17],  # Дата_от
            x[18],  # Дата_до
            x[20],  # Количество
            x[21],  # Страна
            x[22],  # Сертификация
        ], res_list_raw))

    return start_list, res_list


def orders_common_preload(category: str, company_idn: str, orders_list: list, has_aggr: bool = False) -> tuple:
    start_list, res_list = [], []

    if category == settings.Shoes.CATEGORY:
        # start_list = copy(settings.Shoes.START_RELOAD)
        start_list = copy(settings.Shoes.START_CRM_PRELOAD)
        sp = ShoesProcessor(company_idn=company_idn, category=category, orders_list=orders_list, has_aggr=has_aggr)
        res_list_raw = sp.orders_list
        if any(
            getattr(position, "gtin", None)
            or any(getattr(sq, "gtin", None) for sq in getattr(position, "sizes_quantities", ()))
            for position in orders_list
        ):
            # Preview columns use the original category layout.
            res_list_raw = [row[1:] for row in res_list_raw]
        # res_list = list(map(lambda x: x[:12] + x[14:], res_list_raw))
        res_list = list(map(lambda x: x[1:11] + x[14:], res_list_raw))
    elif category == settings.Clothes.CATEGORY:
        # start_list = copy(settings.Clothes.START_PRELOAD)
        start_list = copy(settings.Clothes.START_CRM_PRELOAD)
        cp = ClothesProcessor(company_idn=company_idn, category=category, orders_list=orders_list, has_aggr=has_aggr)
        res_list_raw = cp.orders_list
        if any(
            getattr(position, "gtin", None)
            or any(getattr(sq, "gtin", None) for sq in getattr(position, "sizes_quantities", ()))
            for position in orders_list
        ):
            # Preview columns use the original category layout.
            res_list_raw = [row[1:] for row in res_list_raw]
        # res_list = list(map(lambda x: x[:12] + x[15:18] + x[20:], res_list_raw))
        res_list = list(map(lambda x: x[1:11] + x[15:18] + x[20:], res_list_raw))
    elif category == settings.Socks.CATEGORY:
        start_list = copy(settings.Socks.START_PRELOAD)
        cp = SocksProcessor(company_idn=company_idn, category=category, orders_list=orders_list, has_aggr=has_aggr)
        res_list_raw = cp.orders_list
        if any(
            getattr(position, "gtin", None)
            or any(getattr(sq, "gtin", None) for sq in getattr(position, "sizes_quantities", ()))
            for position in orders_list
        ):
            # Preview columns use the original category layout.
            res_list_raw = [row[1:] for row in res_list_raw]
        res_list = list(map(lambda x: x[:12] + x[15:18] + x[20:], res_list_raw))
    elif category == settings.Linen.CATEGORY:
        # start_list = copy(settings.Linen.START_PRELOAD)
        start_list = copy(settings.Linen.START_CRM_PRELOAD)
        lp = LinenProcessor(company_idn=company_idn, category=category, orders_list=orders_list, has_aggr=has_aggr)
        res_list_raw = lp.orders_list
        if any(
            getattr(position, "gtin", None)
            or any(getattr(sq, "gtin", None) for sq in getattr(position, "sizes_quantities", ()))
            for position in orders_list
        ):
            # Preview columns use the original category layout.
            res_list_raw = [row[1:] for row in res_list_raw]
        # res_list = list(map(lambda x: x[:12] + x[15:18] + x[20:], res_list_raw))
        res_list = list(map(lambda x: x[1:11] + x[15:18] + x[20:], res_list_raw))
    elif category == settings.Parfum.CATEGORY:
        # start_list = copy(settings.Parfum.START_PRELOAD)
        start_list = copy(settings.Parfum.START_CRM_PRELOAD)
        p_proc = ParfumProcessor(company_idn=company_idn, category=category, orders_list=orders_list, has_aggr=has_aggr)
        res_list_raw = p_proc.orders_list
        if any(
            getattr(position, "gtin", None)
            or any(getattr(sq, "gtin", None) for sq in getattr(position, "sizes_quantities", ()))
            for position in orders_list
        ):
            # Preview columns use the original category layout.
            res_list_raw = [row[1:] for row in res_list_raw]
        # res_list = list(map(lambda x: x[:9] + x[12:15] + x[17:], res_list_raw))
        res_list = list(map(lambda x: x[1:8] + x[12:15] + x[17:], res_list_raw))
    elif category == settings.Cosmetics.CATEGORY:
        start_list, res_list = _cosmetics_common_preload(company_idn=company_idn, orders_list=orders_list)
    elif category == settings.Toys.CATEGORY:
        has_drive_type = ToysProcessor.has_drive_type_subcategory(orders_list)
        start_list = (
            ToysProcessor.get_drive_type_preload_start()
            if has_drive_type
            else copy(settings.Toys.START_PRELOAD)
        )
        include_category_code = ToysProcessor.has_category_code_subcategory(orders_list)
        if not include_category_code and len(start_list) > 1:
            start_list.pop(1)
        res_list = []
        for el in orders_list:
            row = [
                el.tnved_code,
                ToysProcessor.build_full_name(el),
                OrdersProcessor.placeholder_export_value(el.trademark, "trademark"),
                el.okpd2_code,
                el.model_article_type,
                el.model_article,
                'нет',
                el.type,
            ]
            if include_category_code:
                row.insert(1, el.category_code)
            if has_drive_type:
                row.append(el.drive_type or '')
            row.extend([
                el.material,
                el.min_child_age,
                el.usage_term_type,
                OrdersProcessor.normalize_export_content(el.content),
                el.service_life_type,
                el.service_life,
                el.tnved_code,
                el.sl_date_from.strftime('%d.%m.%Y') if el.sl_date_from else '',
                el.sl_date_to.strftime('%d.%m.%Y') if el.sl_date_to else '',
                el.quantity,
                el.country,
                ToysProcessor.get_certification(el),
            ])
            res_list.append(row)

    page, per_page, offset, pagination, order_list = helper_paginate_data(data=res_list,
                                                                          per_page=settings.PAGINATION_PER_PAGE_PRELOAD)
    return start_list, page, per_page, offset, pagination, order_list


# temoporary double code for preload because of table specifics
def crm_orders_common_preload(category: str, company_idn: str, orders_list: list, has_aggr: bool = False) -> tuple:
    start_list, res_list = [], []

    if category == settings.Shoes.CATEGORY:
        start_list = copy(settings.Shoes.START_CRM_PRELOAD)
        sp = ShoesProcessor(company_idn=company_idn, category=category, orders_list=orders_list, has_aggr=has_aggr)
        res_list_raw = sp.orders_list
        res_list = list(map(lambda x: x[1:11] + x[14:], res_list_raw))
        # res_list = list(map(lambda x: x[:12] + x[14:], res_list_raw))
    elif category == settings.Clothes.CATEGORY:
        start_list = copy(settings.Clothes.START_CRM_PRELOAD)
        cp = ClothesProcessor(company_idn=company_idn, category=category, orders_list=orders_list, has_aggr=has_aggr)
        res_list_raw = cp.orders_list
        res_list = list(map(lambda x: x[1:11] + x[15:18] + x[20:], res_list_raw))
    elif category == settings.Socks.CATEGORY:
        start_list = copy(settings.Clothes.START_CRM_PRELOAD)
        cp = SocksProcessor(company_idn=company_idn, category=category, orders_list=orders_list, has_aggr=has_aggr)
        res_list_raw = cp.orders_list
        res_list = list(map(lambda x: x[1:11] + x[15:18] + x[20:], res_list_raw))
    elif category == settings.Linen.CATEGORY:
        start_list = copy(settings.Linen.START_CRM_PRELOAD)
        lp = LinenProcessor(company_idn=company_idn, category=category, orders_list=orders_list, has_aggr=has_aggr)
        res_list_raw = lp.orders_list
        res_list = list(map(lambda x: x[1:11] + x[15:18] + x[20:], res_list_raw))
    elif category == settings.Parfum.CATEGORY:
        start_list = copy(settings.Parfum.START_CRM_PRELOAD)
        p_proc = ParfumProcessor(company_idn=company_idn, category=category, orders_list=orders_list, has_aggr=has_aggr)
        res_list_raw = p_proc.orders_list
        res_list = list(map(lambda x: x[1:8] + x[12:15] + x[17:], res_list_raw))
    elif category == settings.Cosmetics.CATEGORY:
        start_list, res_list = _cosmetics_common_preload(company_idn=company_idn, orders_list=orders_list)

    page, per_page, offset, pagination, order_list = helper_paginate_data(data=res_list,
                                                                          per_page=settings.PAGINATION_PER_PAGE_PRELOAD,
                                                                          css_framework='bootstrap4')
    return start_list, page, per_page, offset, pagination, order_list
