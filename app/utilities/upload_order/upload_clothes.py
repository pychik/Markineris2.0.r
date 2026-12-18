from utilities.children_gender import parse_children_flag, children_mode_unavailable, children_gender_error
from copy import copy
from flask_login import current_user
from datetime import datetime
import re
from pandas import isna
from typing import Optional, Union

from config import settings
from utilities.clothes_tnved_content import clothes_tnved_content_error
from logger import logger
from tezaurus.runtime_catalogs import (
    get_clothes_tnved_genders,
    get_clothes_tnved_types,
    is_allowed_color,
    is_allowed_country_for_rd,
)
from utilities.categories_data.accessories_data import HATS_TYPES, GLOVES_TYPES, SHAWLS_TYPES, normalize_clothes_type_for_subcategory
from utilities.categories_data.subcategories_data import ClothesSubcategories
from utilities.categories_data.swimming_accessories_data import SWIMMING_ACCESSORIES_TYPES
from utilities.categories_data.underwear_data import UNDERWEAR_TYPES
from utilities.check_tnved import TnvedChecker
from utilities.exceptions import SizeTypeException
from utilities.saving_helpers import is_length_width_size_type, is_rost_size_type_disallowed_for_subcategory, validate_gloves_size
from utilities.upload_order.upload_common import empty_value, val_error_start, UploadCategory, handle_upload_exceptions, \
    check_article_value, normalize_article_placeholder, normalize_trademark_placeholder


class ValidateClothesMixin:
    @staticmethod
    def _normalize_length_width_size(value: str) -> Optional[str]:
        size_match = re.fullmatch(
            r'\s*(\d+(?:[.,]\d+)?)\s*[-*xх]\s*(\d+(?:[.,]\d+)?)\s*(мм|см)\s*',
            value or '',
            flags=re.IGNORECASE,
        )
        if not size_match:
            return None

        length_value, width_value, unit_value = size_match.groups()
        if float(length_value.replace(',', '.')) <= 0 or float(width_value.replace(',', '.')) <= 0:
            return None

        return f"{length_value}-{width_value} {unit_value.lower()}"

    @staticmethod
    def check_rows_cols(order_list: list) -> Optional[str]:
        row_error = None
        if len(order_list) < 1:
            row_error = settings.Messages.UPLOAD_EMPTY_FILE_ERROR
        if len(order_list) > settings.ORDER_LIMIT_ARTICLES:
            row_error = f"Превышен лимит строк {settings.ORDER_LIMIT_ARTICLES}."
        return row_error

    @staticmethod
    @check_article_value
    def _trademark(value: str, row_num: int, col: str, pos: int, order_list: list) -> Optional[str]:
        value = normalize_trademark_placeholder(value)
        if not value or value == 'nan' or isna(value) \
                or len(value) < 1 or value == 'БЕЗ ТОВАРНОГО ЗНАКА':
            order_list[row_num - settings.Clothes.UPLOAD_STANDART_ROW][pos] = 'БЕЗ ТОВАРНОГО ЗНАКА'
        return

    @staticmethod
    @check_article_value
    def _article(value: str, row_num: int, col: str, pos: int, order_list: list) -> Optional[str]:
        value = normalize_article_placeholder(value)
        if not value or value == 'nan' or isna(value) \
                or len(value) < 1 or value.upper() == 'ОТСУТСТВУЕТ':
            order_list[row_num - settings.Clothes.UPLOAD_STANDART_ROW][pos] = 'ОТСУТСТВУЕТ'
        return

    @staticmethod
    @empty_value
    def _type(value: str, row_num: int, col: str, pos: int, order_list: list, subcategory: str = None) -> Optional[
        Union[list, str]]:

        message_ending = ''

        dynamic_subcategories = {
            ClothesSubcategories.common.value,
            ClothesSubcategories.underwear.value,
            "",
            None,
        }
        subcategory_types_map = {
            ClothesSubcategories.underwear.value: get_clothes_tnved_types(ClothesSubcategories.underwear.value),
            ClothesSubcategories.swimming_accessories.value: SWIMMING_ACCESSORIES_TYPES,
            ClothesSubcategories.hats.value: HATS_TYPES,
            ClothesSubcategories.gloves.value: GLOVES_TYPES,
            ClothesSubcategories.shawls.value: SHAWLS_TYPES,
        }

        if subcategory in dynamic_subcategories:
            types_list = get_clothes_tnved_types(subcategory)
        else:
            types_list = subcategory_types_map.get(subcategory, settings.Clothes.TYPES)

        if subcategory in subcategory_types_map:
            message_ending = f', подкатегория {subcategory}'

        value = normalize_clothes_type_for_subcategory(value, subcategory)

        order_list[row_num - settings.Clothes.UPLOAD_STANDART_ROW][pos] = value

        if value not in types_list:
            return f"{val_error_start(row_num=row_num, col=col)} {settings.Clothes.UPLOAD_TYPE_ERROR} {message_ending}"

    @staticmethod
    @empty_value
    def _color(value: str, row_num: int, col: str, pos: int, order_list: list) -> Optional[str]:
        color_value = value.upper()
        order_list[row_num - settings.Clothes.UPLOAD_STANDART_ROW][pos] = color_value
        # value is shoe_color
        if not is_allowed_color(color_value):
            return f"{val_error_start(row_num=row_num, col=col)} {settings.Clothes.UPLOAD_COLOR_ERROR}"

    @staticmethod
    def _size_type(size_type: str, size_value: str, row_num: int, size_col: str, pos: int, order_list: list,
                   subcategory: str = None) -> \
            Optional[str]:
        """
         searches for size_type in size_types_all and if not searches for size_type using size
        :param size_value:
        :param row_num:
        :param size_col:
        :param pos:
        :param order_list:
        :return:
        """

        # corrected_value = value.strip().replace(' ', '')
        # size_value.replace not making because of spaces in sizes

        if subcategory == ClothesSubcategories.gloves.value and size_type in {
            settings.Clothes.DEFAULT_SIZE_TYPE, settings.Clothes.PALM_CIRCUMFERENCE_SIZE_TYPE
        }:
            return
        if size_value in settings.Clothes.UNITE_SIZE_VALUES:
            order_list[row_num - settings.Clothes.UPLOAD_STANDART_ROW][pos] = settings.Clothes.INTERNATIONAL_SIZE_TYPE
            return
        if is_length_width_size_type(size_type):
            if subcategory == ClothesSubcategories.shawls.value:
                order_list[row_num - settings.Clothes.UPLOAD_STANDART_ROW][pos] = settings.Clothes.LENGTH_WIDTH_SIZE_TYPE
                return
            return f"{val_error_start(row_num=row_num, col=size_col)} {settings.Clothes.UPLOAD_SIZE_TYPE_ERROR}"
        if is_rost_size_type_disallowed_for_subcategory(subcategory, size_type):
            return f"{val_error_start(row_num=row_num, col=size_col)} {settings.Clothes.UPLOAD_SIZE_TYPE_ERROR}"
        if size_type in settings.Clothes.CLOTHES_SIZE_TYPES:
            return

        return f"{val_error_start(row_num=row_num, col=size_col)} {settings.Clothes.UPLOAD_SIZE_TYPE_ERROR}"
        # order_list[row_num - settings.Clothes.UPLOAD_STANDART_ROW][pos] = corrected_value

    @staticmethod
    @empty_value
    def _size(value: str,
              size_type: str,
              row_num: int,
              col: str,
              pos: int,
              order_list: list, subcategory: str = None) -> Optional[str]:
        """
        Проверка значения размера с учётом типа размера.

        :param value: значение размера из файла
        :param size_type: тип размера (например "РОССИЯ", "МЕЖДУНАРОДНЫЙ", "РОСТ.")
        :param row_num:
        :param col:
        :param pos:
        :param order_list:
        :return: None, если всё ок, либо строка с ошибкой
        """

        try:
            if validate_gloves_size(value, size_type, subcategory):
                order_list[row_num - settings.Clothes.UPLOAD_STANDART_ROW][pos] = value
                return
        except SizeTypeException as exc:
            return f"{val_error_start(row_num=row_num, col=col)} {exc}"

        # Нормализация / запись значения в order_list (как и раньше)
        if is_length_width_size_type(size_type):
            normalized_size = ValidateClothesMixin._normalize_length_width_size(value)
            if not normalized_size:
                return f"{val_error_start(row_num=row_num, col=col)} {settings.Clothes.UPLOAD_SIZE_ERROR}"
            order_list[row_num - settings.Clothes.UPLOAD_STANDART_ROW][pos] = normalized_size
        elif 'ЕДИНЫЙ' in value:
            order_list[row_num - settings.Clothes.UPLOAD_STANDART_ROW][pos] = settings.Clothes.UNITE_SIZE_VALUE
        else:
            order_list[row_num - settings.Clothes.UPLOAD_STANDART_ROW][pos] = value

        # 1) Россия — размер должен быть в списке разрешённых
        if size_type == settings.Clothes.DEFAULT_SIZE_TYPE:
            if value not in settings.Clothes.CLOTHES_ST_RUSSIA:
                return f"{val_error_start(row_num=row_num, col=col)} {settings.Clothes.UPLOAD_SIZE_ERROR}"

        if len(value) > 100:
            return f"{val_error_start(row_num=row_num, col=col)} {settings.Clothes.UPLOAD_SIZE_ERROR}"

    @staticmethod
    @empty_value
    def _content(order_list: list, value: str, row_num: int, col: str, pos: int,
                 ) -> Optional[str]:

        order_list[row_num - settings.Clothes.UPLOAD_STANDART_ROW][pos] = value.capitalize()
        return

    @staticmethod
    @empty_value
    def _tnved(order_list: list, clothes_type: str, value: str, row_num: int, col: str, pos: int = 8,
               subcategory: str = None,
               gender: str = None) -> Optional[str]:
        # value is tnved
        value = value.replace('.0', '').strip()
        content = order_list[row_num - settings.Clothes.UPLOAD_STANDART_ROW][7]
        content_error = clothes_tnved_content_error(value, content)
        if content_error:
            return f"{val_error_start(row_num=row_num, col=col)} {content_error}"

        result_status, answer = TnvedChecker.tnved_clothes_parse(cloth_type=clothes_type, tnved_code=value,
                                                                 subcategory=subcategory, gender=gender)

        if result_status != 5:
            return f"{val_error_start(row_num=row_num, col=col)} {answer}." \
                   f"{settings.Messages.UPLOAD_TNVED_ERROR}"
        else:
            order_list[row_num - settings.Clothes.UPLOAD_STANDART_ROW][pos] = value

    @staticmethod
    @empty_value
    def _gender(value: str, row_num: int, col: str, subcategory: str = None, cl_type: str = None, ) -> Optional[str]:
        # value is gender
        if subcategory in [ClothesSubcategories.common.value, ClothesSubcategories.underwear.value, '', None]:
            correct_genders = get_clothes_tnved_genders(subcategory, cl_type)
            if value not in correct_genders:
                return f"{val_error_start(row_num=row_num, col=col)} {settings.Clothes.UPLOAD_GENDER_ERROR} Для {cl_type} есть только {correct_genders}"
        if value not in settings.Clothes.GENDERS:
            return f"{val_error_start(row_num=row_num, col=col)} {settings.Clothes.UPLOAD_GENDER_ERROR}"

    @staticmethod
    @empty_value
    def _quantity(value: str, row_num: int, col: str) -> Optional[str]:
        # value is quantity
        if not value.isdigit() or int(value) > settings.Clothes.MAX_QUANTITY or int(value) < settings.Clothes.MIN_QUANTITY:
            return f"{val_error_start(row_num=row_num, col=col)} {settings.Clothes.UPLOAD_QUANTITY_ERROR}"

    @staticmethod
    @empty_value
    def _country(value: str, row_num: int, col: str, pos: int, order_list: list, has_rd: bool = False) -> Optional[str]:
        """
        Если есть хоть одно поле РД -> страна проверяется по общему списку COUNTRIES_LIST.
        Если РД нет -> страна проверяется по спец-списку CLOTHES_COUNTRIES_RD и при ошибке
        возвращаем список допустимых стран.
        """
        country_value = value.upper().strip()
        order_list[row_num - settings.Clothes.UPLOAD_STANDART_ROW][pos] = country_value
        if not is_allowed_country_for_rd(country_value, settings.Clothes.CATEGORY_PROCESS, has_rd):
            return f"{val_error_start(row_num=row_num, col=col)} {settings.Clothes.UPLOAD_COUNTRY_ERROR}"

    @staticmethod
    @empty_value
    def _rd_type(value: str, row_num: int, col: str, pos: int, order_list: list) -> Optional[str]:
        # value is shoe_rd_type
        type_value = value.capitalize()
        order_list[row_num - settings.Clothes.UPLOAD_STANDART_ROW][pos] = type_value
        if type_value not in settings.RD_TYPES:
            return f"{val_error_start(row_num=row_num, col=col)} {settings.Messages.UPLOAD_RD_TYPE_ERROR}"

    @staticmethod
    @empty_value
    def _rd_name(value: str, row_num: int, col: str) -> Optional[str]:
        return None

    @staticmethod
    @empty_value
    def _rd_date(value: str, row_num: int, col: str) -> Optional[str]:
        error_message = f"{val_error_start(row_num=row_num, col=col)} {settings.Messages.UPLOAD_RD_DATE_ERROR}"
        try:
            res = datetime.strptime(value.strip(), "%d.%m.%Y")
        except ValueError:
            res = False
            # logger.error(error_message)
        if not res:
            return error_message

    @staticmethod
    def _rd_general(list_values: list, rz_gender_condition: bool, gender: str, row_num: int, order_list: list, cols: tuple) -> Optional[tuple]:
        res = len(list(filter(lambda x: x is None or x == 'nan' or len(x) == 0, list_values)))

        for i in range(11, 14):
            order_list[row_num - settings.Clothes.UPLOAD_STANDART_ROW][i] = \
                order_list[row_num - settings.Clothes.UPLOAD_STANDART_ROW][i].replace('nan', '')
        if res != 0 and rz_gender_condition:
            return (val_error_start(row_num=row_num) + ' ' +
                    settings.Messages.UPLOAD_RD_GENERAL_REQUIRED_ERROR.format(gender=gender),
                    None, None, None)
        elif res == 0:
            rd_type_error = ValidateClothesMixin._rd_type(value=list_values[0].strip(), row_num=row_num, col=cols[0],
                                                         pos=11, order_list=order_list)
            rd_name_error = ValidateClothesMixin._rd_name(value=list_values[1].strip(), row_num=row_num, col=cols[1])
            rd_date_error = ValidateClothesMixin._rd_date(value=list_values[2].strip(), row_num=row_num, col=cols[2])
            return None, rd_type_error, rd_name_error, rd_date_error
        elif 0 < res < 3:
            return f"{val_error_start(row_num=row_num)} {settings.Messages.UPLOAD_RD_GENERAL_ERROR}", None, None, None
        else:
            return (None,) * 4


class UploadClothes(UploadCategory):

    def get_article_info(self):
        if self.type_upload == settings.Upload.STANDART:
            return self.get_article_info_standart()

    @handle_upload_exceptions
    def get_article_info_standart(self) -> tuple:

        if self.df.iloc[4, 5] != 'выберите ВИД Одежды из выпадающего списка или со второго листа (справочник)':
            raise IndexError
        process_df = self.df.iloc[5:settings.ORDER_LIMIT_UPLOAD_ARTICLES, [2, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, ]]\
            .dropna(how='all').astype(str)

        self.data_row_indexes = list(process_df.index)
        res_list = list(process_df.values.tolist())
        children_column = next((column for column in self.df.columns
                                if str(column).strip() == 'Детская одежда'), None)
        for index, row in zip(self.data_row_indexes, res_list):
            row.append(str(self.df.loc[index, children_column]) if children_column is not None else '')
        if len(res_list) > settings.ORDER_LIMIT_ARTICLES:
            return (settings.ORDER_LIMIT_ARTICLES, len(res_list),), None

        vs = UploadClothes.ValidateStandart()
        return vs.full_validate_standart(order_list=res_list, subcategory=self.subcategory)

    class ValidateStandart(ValidateClothesMixin):

        def full_validate_standart(self, order_list, subcategory: str = None):
            errors_list = []
            error_rows = self.check_rows_cols(order_list=order_list)
            errors_list.append(error_rows) if error_rows is not None else None
            row_num = copy(settings.Clothes.UPLOAD_STANDART_ROW)
            rz_condition = ((current_user.role == 'ordinary_user' and current_user.admin_parent_id == 2)
                            or current_user.id == 2)
            for data_group in order_list:
                # print(data_group)
                cl_type = data_group[2].strip().upper()
                children_error = None
                if len(data_group) == 14:
                    data_group.append('')
                try:
                    child = parse_children_flag(data_group[14])
                    data_group[14] = 'yes' if child else 'no'
                    if child and children_mode_unavailable(cl_type, subcategory):
                        raise ValueError(children_gender_error(child, data_group[4],
                                                              clothes_type=cl_type, subcategory=subcategory))
                    if child:
                        data_group[4] = 'Без указания пола'
                except ValueError as exc:
                    children_error = f"{val_error_start(row_num=row_num, col='S')} {exc}"
                gender = data_group[4].strip()
                size_type = data_group[5].strip().upper()
                size_value = data_group[6].strip().upper()
                gender_condition = gender not in settings.RZ_GENDERS_RD_LIST
                rz_gender_condition = rz_condition and gender_condition
                rd_values = [x.strip() for x in data_group[11:14]]
                has_rd = any(v not in ("", "nan", "None") for v in rd_values)

                trademark_error = self._trademark(value=data_group[0].strip(), row_num=row_num, col='C', pos=0,
                                                  order_list=order_list)
                article_error = self._article(value=data_group[1].strip(), row_num=row_num, col='E', pos=1,
                                              order_list=order_list)
                type_error = self._type(value=cl_type, row_num=row_num, col='F',
                                        pos=2, order_list=order_list, subcategory=subcategory)
                # print(type_error)

                color_error = self._color(value=data_group[3].strip(), row_num=row_num, col='G', pos=3,
                                          order_list=order_list)
                # print(color_error)
                gender_error = self._gender(value=gender, row_num=row_num, col='H', subcategory=subcategory,
                                            cl_type=cl_type)
                # print(gender_error)
                size_type_error = self._size_type(size_type=size_type,
                                                  size_value=size_value,
                                                  row_num=row_num, size_col='I', pos=5, order_list=order_list,
                                                  subcategory=subcategory)
                # print(size_type_error)
                size_error = self._size(value=size_value, size_type=size_type, row_num=row_num, col='J', pos=6,
                                        order_list=order_list, subcategory=subcategory)
                # print(size_error)
                content_error = self._content(order_list=order_list, value=data_group[7].strip(),
                                              row_num=row_num, col='K', pos=7)
                # print(content_error)
                tnved_error = self._tnved(order_list=order_list, clothes_type=cl_type,
                                          value=data_group[8].strip(), row_num=row_num, col='L', pos=8,
                                          subcategory=subcategory, gender=gender)
                # print(tnved_error)
                quantity_error = self._quantity(value=data_group[9].strip(), row_num=row_num, col='M')
                # print(quantity_error)
                country_error = self._country(value=data_group[10].strip(), row_num=row_num, col='N',
                                              pos=10, order_list=order_list, has_rd=has_rd)
                # print(country_error)
                rd_general_error, rd_type_error, \
                    rd_name_error, rd_date_error = self._rd_general(list_values=rd_values,
                                                                    rz_gender_condition=rz_gender_condition,
                                                                    gender=gender,
                                                                    row_num=row_num, order_list=order_list,
                                                                    cols=('O', 'P', 'Q',))
                # print(rd_general_error)
                error_tuple = (trademark_error, article_error, type_error, color_error, size_type_error, size_error, children_error,
                               content_error, tnved_error, gender_error, quantity_error, country_error,
                               rd_general_error, rd_type_error, rd_name_error, rd_date_error )
                for e in error_tuple:
                    errors_list.append(e) if e is not None else None

                row_num += 1

            return order_list, errors_list
