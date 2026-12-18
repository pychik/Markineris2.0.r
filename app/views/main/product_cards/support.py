from utilities.children_gender import children_gender_error
import time
import functools
from copy import deepcopy
from datetime import datetime
from decimal import Decimal, InvalidOperation
from flask import flash, jsonify, redirect, render_template, request, url_for, Response
from flask_login import current_user
from typing import Union, Any

from sqlalchemy import event
from werkzeug.datastructures import ImmutableMultiDict

from config import settings
from utilities.socks_children import normalize_socks_size, validate_socks_sizes
from utilities.clothes_tnved_content import CLOTHES_TNVED_CONTENT_RULES, clothes_tnved_content_error
from logger import logger
from models import db, Clothes, LinenSizesUnits, ProductCard, ClothesQuantitySize, Shoe, ShoeQuantitySize, Socks, \
    SocksQuantitySize, Linen, LinenQuantitySize, LinenSetItem, Parfum, Cosmetics, Toys, ModerationStatus
from utilities.categories_data.subcategories_data import ClothesSubcategories
from utilities.categories_data.accessories_data import normalize_clothes_type_for_subcategory
from utilities.exceptions import SizeTypeException
from utilities.helpers.helpers_checks import rd_name_clean
from utilities.saving_helpers import get_clothes_size_type, get_socks_size_type, normalize_article_placeholder, \
    normalize_trademark_placeholder, process_input_str, validate_parfum_trademark
from utilities.support import check_forbidden_words, is_linen_kpb_type, parse_linen_kpb_set_items
from utilities.validators import ValidatorProcessor, trademark_matches_product_type, TRADEMARK_PRODUCT_TYPE_ERROR
from tezaurus.processing_companies import PROCESSING_COMPANIES_BATCH_LIMIT, ProcessingCompaniesClient
from tezaurus.runtime_catalogs import get_all_countries, get_colors, get_rd_countries, get_clothes_tnved_pairs_for_types, is_allowed_country_for_rd
from views.main.categories.clothes.subcategories import ClothesSubcategoryProcessor
from views.main.categories.cosmetics.subcategories import CosmeticsSubcategories, \
    get_subcategory_config as get_cosmetics_subcategory_config
from views.main.categories.cosmetics.subcategories.registry import \
    SUBCATEGORY_CONFIG as COSMETICS_SUBCATEGORY_CONFIG
from views.main.categories.toys.subcategories import ToysSubcategories, \
    get_subcategory_config as get_toys_subcategory_config
from views.main.categories.toys.subcategories.registry import SUBCATEGORY_CONFIG as TOYS_SUBCATEGORY_CONFIG
from views.main.product_cards.constants import PC_DISABLED_CARD_CATEGORIES

CATEGORIES_COMMON = {
    "shoes": {
        "title": "обувь",
        "model": Shoe,
        "rel_name": "shoes",
        "has_subcategory": False,
        "subcategories": None,
    },

    "linen": {
        "title": "белье",
        "model": Linen,
        "rel_name": "linen",
        "has_subcategory": False,
        "subcategories": None,
    },

    "parfum": {
        "title": "парфюм",
        "model": Parfum,
        "rel_name": "parfum",
        "has_subcategory": False,
        "subcategories": None,
    },

    "cosmetics": {
        "title": "косметика",
        "model": Cosmetics,
        "rel_name": "cosmetics",
        "has_subcategory": True,
        "subcategories": {
            cfg["slug"]: cfg["title"]
            for cfg in COSMETICS_SUBCATEGORY_CONFIG.values()
        },
    },

    "toys": {
        "title": "игрушки",
        "model": Toys,
        "rel_name": "toys",
        "has_subcategory": True,
        "subcategories": {
            cfg["slug"]: cfg["title"]
            for cfg in TOYS_SUBCATEGORY_CONFIG.values()
        },
    },

    "clothes": {
        "title": "одежда",
        "model": Clothes,
        "rel_name": "clothes",
        "has_subcategory": True,
        "subcategories": {
            "common": "одежда",
            "underwear": "нижнее белье",
            "swimming_accessories": "плавательные аксессуары",
            "hats": "шляпы",
            "gloves": "перчатки",
            "shawls": "шали",
        }
    },

    "socks": {
        "title": "носки и прочее",
        "model": Socks,
        "rel_name": "socks",
        "has_subcategory": False,
        "subcategories": None,
    },
}

CATEGORY_TITLES = {
    key: cfg["title"]
    for key, cfg in CATEGORIES_COMMON.items()
}


def _pc_tnved_choices_from_pairs(pairs) -> list[dict[str, str]]:
    choices = []
    seen = set()
    for pair in pairs or ():
        if not pair:
            continue
        code = str(pair[0] or "").strip()
        if not code or code in seen:
            continue
        seen.add(code)
        label = str(pair[1] or "").strip() if len(pair) > 1 else ""
        choices.append({"code": code, "label": label})
    return choices


def _pc_clothes_tnved_choices(subcategory: str, product_types: list[str] | tuple[str, ...]) -> list[dict[str, str]]:
    return _pc_tnved_choices_from_pairs(get_clothes_tnved_pairs_for_types(subcategory, product_types, is_cards=True))


def _pc_socks_tnved_choices() -> list[dict[str, str]]:
    pairs = []
    for product_type in settings.Socks.TYPES:
        type_data = settings.Socks.SOCKS_TNVED_DICT.get(product_type) or ()
        if len(type_data) > 1:
            pairs.extend(type_data[1] or ())
    return _pc_tnved_choices_from_pairs(pairs)


def _pc_new_card_url(category: str, subcategory: str | None = None) -> str:
    kwargs = {"category": category}
    if subcategory and subcategory != ClothesSubcategories.common.value:
        kwargs["subcategory"] = subcategory
    return url_for("user_product_cards.new_product_card", **kwargs)


def build_pc_category_search_index() -> list[dict[str, Any]]:
    clothes_items = []
    for slug, title in (
        (ClothesSubcategories.common.value, "Одежда основная"),
        (ClothesSubcategories.underwear.value, "Нижнее белье"),
        (ClothesSubcategories.swimming_accessories.value, "Купальные принадлежности"),
        (ClothesSubcategories.hats.value, "Шляпы"),
        (ClothesSubcategories.gloves.value, "Перчатки"),
        (ClothesSubcategories.shawls.value, "Шали"),
    ):
        creds = ClothesSubcategoryProcessor(subcategory=slug, is_cards=True).get_creds()
        clothes_items.append({
            "category": settings.Clothes.CATEGORY_PROCESS,
            "category_title": CATEGORY_TITLES[settings.Clothes.CATEGORY_PROCESS],
            "slug": slug,
            "title": title,
            "url": _pc_new_card_url(settings.Clothes.CATEGORY_PROCESS, slug),
            "allowed_tnved_codes": list(creds.clothes_all_tnved),
            "allowed_tnved_choices": _pc_clothes_tnved_choices(slug, creds.types),
            "product_types": list(creds.types),
        })

    clothes_items.append({
        "category": settings.Socks.CATEGORY_PROCESS,
        "category_title": CATEGORY_TITLES[settings.Socks.CATEGORY_PROCESS],
        "slug": "socks",
        "title": CATEGORY_TITLES[settings.Socks.CATEGORY_PROCESS],
        "url": _pc_new_card_url(settings.Socks.CATEGORY_PROCESS),
        "allowed_tnved_codes": list(settings.Socks.TNVED_ALL),
        "allowed_tnved_choices": _pc_socks_tnved_choices(),
        "product_types": list(settings.Socks.TYPES),
    })

    registry_items = []
    for category, category_title, registry in (
        (settings.Cosmetics.CATEGORY_PROCESS, CATEGORY_TITLES[settings.Cosmetics.CATEGORY_PROCESS], COSMETICS_SUBCATEGORY_CONFIG),
        (settings.Toys.CATEGORY_PROCESS, CATEGORY_TITLES[settings.Toys.CATEGORY_PROCESS], TOYS_SUBCATEGORY_CONFIG),
    ):
        if category in PC_DISABLED_CARD_CATEGORIES:
            continue
        for config in registry.values():
            registry_items.append({
                "category": category,
                "category_title": category_title,
                "slug": config["slug"],
                "title": config["title"],
                "url": _pc_new_card_url(category, config["slug"]),
                "allowed_tnved_codes": list(config["allowed_tnved_codes"]),
                "allowed_tnved_choices": [
                    {"code": code, "label": label}
                    for code, label in config["allowed_tnved_choices"]
                ],
                "product_types": list(config["product_types"]),
            })

    return [*clothes_items, *registry_items]


CARD_FIELDS = {
    "clothes": {
        "is_children": "Детская одежда",
        "article": "Артикул",
        "trademark": "Товарный знак",
        "type": "Тип",
        "color": "Цвет",
        "gender": "Пол",
        "content": "Состав",
        "country": "Страна",
        "tnved_code": "ТН ВЭД",
        "subcategory": "Подкатегория",
    },

    "socks": {
        "is_children": "Детский товар",
        "article": "Артикул",
        "trademark": "Товарный знак",
        "type": "Тип",
        "color": "Цвет",
        "gender": "Пол",
        "content": "Состав",
        "country": "Страна",
        "tnved_code": "ТН ВЭД",
    },

    "linen": {
        "article": "Артикул",
        "trademark": "Товарный знак",
        "type": "Вид товара",
        "color": "Цвет",
        "customer_age": "Возраст",
        "textile_type": "Тип текстиля",
        "content": "Состав",
        "country": "Страна",
        "tnved_code": "ТН ВЭД",
    },

    "shoes": {
        "article": "Артикул",
        "trademark": "Товарный знак",
        "color": "Цвет",
        "material_top": "Материал верха",
        "material_lining": "Материал подкладки",
        "material_bottom": "Материал подошвы",
        "gender": "Пол",
        "country": "Страна",
        "tnved_code": "ТН ВЭД",
    },

    "parfum": {
        "trademark": "Товарный знак",
        "type": "Тип",
        "volume": "Объем",
        "volume_type": "Ед. объема",
        "package_type": "Тип упаковки",
        "material_package": "Материал упаковки",
        "country": "Страна",
        "tnved_code": "ТН ВЭД",
    },

    "cosmetics": {
        "trademark": "Товарный знак",
        "type": "Вид товара",
        "full_name_extra": "Доп. наименование",
        "country": "Страна",
        "tnved_code": "ТН ВЭД",
        "subcategory": "Подкатегория",
        "nominal_quantity": "Номинальное количество",
        "nominal_quantity_type": "Тип ном. кол-ва",
        "blade_count": "Кол-во лезвий",
        "complectation": "Комплектация",
        "layers_characteristic": "Кол-во слоев",
        "for_children": "Для детей",
        "usage_term_type": "Хар-ка срока исп-ния",
        "content_type": "Тип состава",
        "content": "Состав",
        "service_life": "Срок годности, мес.",
        "sl_date_from": "Период годности: дата от",
        "sl_date_to": "Период годности: дата до",
    },

    "toys": {
        "trademark": "Товарный знак",
        "type": "Вид товара",
        "full_name_extra": "Доп. наименование",
        "country": "Страна",
        "tnved_code": "ТН ВЭД",
        "subcategory": "Подкатегория",
        "category_code": "Код категории",
        "okpd2_code": "Код ОКПД2",
        "okpd2_name": "Наименование ОКПД2",
        "model_article_type": "Тип модели/артикула",
        "model_article": "Модель / артикул",
        "drive_type": "Тип привода",
        "material": "Материал изделия",
        "min_child_age": "Минимальный возраст",
        "usage_term_type": "Хар-ка срока исп-ния",
        "content": "Состав",
        "service_life_type": "Ед. срока службы",
        "service_life": "Срок годности, мес.",
        "sl_date_from": "Период годности: дата от",
        "sl_date_to": "Период годности: дата до",
    },
}

WEAR_CARD_CATEGORIES = {
    settings.Clothes.CATEGORY_PROCESS,
    settings.Shoes.CATEGORY_PROCESS,
    settings.Linen.CATEGORY_PROCESS,
    settings.Socks.CATEGORY_PROCESS,
}

MODERATION_STATUS_COLORS = {
    "created": "info",  # голубой
    "sent": "secondary",  # серый
    "in_progress": "primary",  # синий
    "in_moderation": "warning",  # желтый
    "clarification": "warning",  # жёлтый
    "approved": "success",  # зелёный
    "partially_approved": "success",  # зелёный
    "rejected": "danger",  # красный
}

MODERATION_STATUS_TITLES = {
    "created": "Создана",
    "sent": "Отправлена на модерацию",
    "sent_no_rd": "Отправлена на модерацию без РД",
    "in_progress": "В обработке",
    "in_moderation": "На модерации",
    "clarification": "На уточнении",
    "approved": "Одобрена",
    "partially_approved": "Частично одобрена",
    "rejected": "Отклонена",
}

CARD_STATUS_DATETIME_ATTR = {
    ModerationStatus.CREATED.value: "created_at",
    ModerationStatus.SENT_NO_RD.value: "sent_at",
    ModerationStatus.SENT.value: "sent_at",
    ModerationStatus.IN_PROGRESS.value: "taken_at",
    ModerationStatus.IN_MODERATION.value: "moderation_at",
    ModerationStatus.CLARIFICATION.value: "clarification_requested_at",
    ModerationStatus.APPROVED.value: "approved_at",
    ModerationStatus.PARTIALLY_APPROVED.value: "approved_at",
    ModerationStatus.REJECTED.value: "rejected_at",
}

ALLOWED_CARDS_DELETE_STATUSES = {
    ModerationStatus.CREATED,
    ModerationStatus.APPROVED,
    ModerationStatus.REJECTED,
    ModerationStatus.PARTIALLY_APPROVED,
}


def _get_product_cards_countries() -> list[str]:
    return get_all_countries()


def _get_product_cards_rd_countries(category_process: str) -> list[str]:
    return get_rd_countries(category_process)


def _get_subcategory_default_countries(subcategory_config: dict[str, Any], category: str) -> tuple[str, ...]:
    countries = get_rd_countries(category) or subcategory_config["default_countries"]
    return tuple(country.upper() for country in countries)


def _get_all_countries_upper() -> tuple[str, ...]:
    return tuple(country.upper() for country in get_all_countries())


def helper_clothes_info(subcategory: str | None) -> Union[Response,  dict[str, Any]]:

    # Формируем набор глобальных переменных для категории одежда и ее подкатегорий

    price_description = settings.PRICE_DESCRIPTION
    tnved_description = settings.TNVED_DESCRIPTION

    rd_description = settings.RD_DESCRIPTION
    rd_types_list = settings.RD_TYPES

    price_text = settings.PRICES_TEXT
    company_types = settings.COMPANY_TYPES
    edo_types = settings.EDO_TYPES
    tax_list = settings.TAX_LIST
    countries = _get_product_cards_rd_countries(settings.Clothes.CATEGORY_PROCESS)
    rd_countries = _get_product_cards_countries()

    clothes_content = settings.Clothes.CLOTHES_CONTENT
    clothes_nat_content = settings.Clothes.CLOTHES_NAT_CONTENT
    clothes_tnved_content_rule = CLOTHES_TNVED_CONTENT_RULES
    # colors = settings.Clothes.COLORS
    colors = get_colors()
    genders = settings.Clothes.GENDERS

    clothes_size_description = settings.Clothes.CLOTHES_SIZE_DESC
    clothes_length_width_size_type = settings.Clothes.LENGTH_WIDTH_SIZE_TYPE
    category = settings.Clothes.CATEGORY
    category_process_name = settings.Clothes.CATEGORY_PROCESS
    (clothes_all_tnved, clothes_sizes,
     clothes_types_sizes_dict, types, subcategory_name) = ClothesSubcategoryProcessor(
        subcategory=subcategory, is_cards=True).get_creds()

    return locals()


def helper_shoes_info(subcategory: str | None) -> Union[Response, dict[str, Any]]:
    price_description = settings.PRICE_DESCRIPTION
    rd_description = settings.RD_DESCRIPTION
    rd_types_list = settings.RD_TYPES

    category = settings.Shoes.CATEGORY
    category_process_name = settings.Shoes.CATEGORY_PROCESS
    types = settings.Shoes.TYPES
    company_types = settings.COMPANY_TYPES
    edo_types = settings.EDO_TYPES
    tax_list = settings.TAX_LIST
    countries = _get_product_cards_rd_countries(settings.Shoes.CATEGORY_PROCESS)
    rd_countries = _get_product_cards_countries()
    shoe_tnved = settings.Shoes.TNVED_CODE
    shoe_al = settings.Shoes.SHOE_AL
    shoe_ot = settings.Shoes.SHOE_OT
    shoe_nl = settings.Shoes.SHOE_NL
    shoe_sizes = settings.Shoes.SIZES_ALL
    shoe_size_description = settings.Shoes.SHOE_SIZE_DESC

    # colors = settings.Shoes.COLORS
    colors = get_colors()
    genders = settings.Shoes.GENDERS
    materials_up_linen = settings.Shoes.MATERIALS_UP_LINEN
    materials_bottom = settings.Shoes.MATERIALS_BOTTOM

    subcategory = request.args.get('subcategory', '')
    if subcategory:
        flash(message=settings.Messages.STRANGE_REQUESTS + f'подкатегория неизвестна сервису', category='error')
        return redirect(url_for(f'main.enter'))
    return locals()


def helper_socks_info(subcategory: str | None) -> Union[Response,  dict[str, Any]]:

    price_description = settings.PRICE_DESCRIPTION
    tnved_description = settings.TNVED_DESCRIPTION
    socks_all_tnved = settings.Socks.TNVED_ALL

    rd_description = settings.RD_DESCRIPTION
    rd_types_list = settings.RD_TYPES

    price_text = settings.PRICES_TEXT
    company_types = settings.COMPANY_TYPES
    edo_types = settings.EDO_TYPES
    tax_list = settings.TAX_LIST
    countries = _get_product_cards_rd_countries(settings.Socks.CATEGORY_PROCESS)
    rd_countries = _get_product_cards_countries()
    socks_content = settings.Socks.CLOTHES_CONTENT
    socks_types_sizes_dict = settings.Socks.SIZE_ALL_DICT

    category = settings.Socks.CATEGORY
    category_process_name = settings.Socks.CATEGORY_PROCESS

    types = settings.Socks.TYPES
    # colors = settings.Clothes.COLORS
    colors = get_colors()
    genders = settings.Socks.GENDERS
    subcategory = request.args.get('subcategory', '')
    if subcategory:
        flash(message=settings.Messages.STRANGE_REQUESTS + f'подкатегория неизвестна сервису', category='error')
        return redirect(url_for(f'main.enter'))
    return locals()


def helper_linen_info(subcategory: str | None) -> Union[Response, dict[str, Any]]:

    category = settings.Linen.CATEGORY
    category_process_name = settings.Linen.CATEGORY_PROCESS

    price_description = settings.PRICE_DESCRIPTION
    tnved_description = settings.TNVED_DESCRIPTION
    linen_tnved = settings.Linen.TNVED_CODE
    rd_description = settings.RD_DESCRIPTION
    rd_types_list = settings.RD_TYPES

    price_text = settings.PRICES_TEXT
    company_types = settings.COMPANY_TYPES
    edo_types = settings.EDO_TYPES
    tax_list = settings.TAX_LIST
    countries = _get_product_cards_rd_countries(settings.Linen.CATEGORY_PROCESS)
    rd_countries = _get_product_cards_countries()

    types = settings.Linen.TYPES_CARDS
    # colors = settings.Linen.COLORS
    colors = get_colors()
    textile_types = settings.Linen.TEXTILE_TYPES
    customer_ages = settings.Linen.CUSTOMER_AGES
    box_quantity_description = settings.Linen.BOX_QUANTITY_DESCRIPTION
    size_units = LinenSizesUnits.choices()
    subcategory = request.args.get('subcategory', '')
    if subcategory:
        flash(message=settings.Messages.STRANGE_REQUESTS + f'подкатегория неизвестна сервису', category='error')
        return redirect(url_for(f'main.enter'))
    return locals()


def helper_parfum_info(subcategory: str | None) -> Union[Response, dict[str, Any]]:
    price_description = settings.PRICE_DESCRIPTION
    tnved_description = settings.TNVED_DESCRIPTION
    parfum_tnved = settings.Parfum.TNVED_CODE
    rd_description = settings.RD_DESCRIPTION
    rd_types_list = settings.RD_TYPES

    price_text = settings.PRICES_TEXT
    company_types = settings.COMPANY_TYPES
    edo_types = settings.EDO_TYPES
    tax_list = settings.TAX_LIST
    countries = _get_product_cards_rd_countries(settings.Parfum.CATEGORY_PROCESS)
    rd_countries = _get_product_cards_countries()

    category = settings.Parfum.CATEGORY
    category_process_name = settings.Parfum.CATEGORY_PROCESS
    types = settings.Parfum.TYPES
    volume_types = settings.Parfum.VOLUMES
    package_types = settings.Parfum.PACKAGE_TYPES
    material_packages = settings.Parfum.MATERIAL_PACKAGES
    price_text = settings.PRICES_TEXT

    subcategory = request.args.get('subcategory', '')
    if subcategory:
        flash(message=settings.Messages.STRANGE_REQUESTS + f'подкатегория неизвестна сервису', category='error')
        return redirect(url_for(f'main.enter'))

    return locals()


def helper_cosmetics_info(subcategory: str | None) -> Union[Response, dict[str, Any]]:
    if not subcategory:
        return redirect(url_for("user_product_cards.category_subcategories", category=settings.Cosmetics.CATEGORY_PROCESS))
    if not CosmeticsSubcategories.has_value(subcategory):
        flash("Неизвестная подкатегория косметики.", "error")
        return redirect(url_for("user_product_cards.category_subcategories", category=settings.Cosmetics.CATEGORY_PROCESS))

    subcategory_config = get_cosmetics_subcategory_config(subcategory)
    if not subcategory_config:
        flash("Подкатегория косметики пока не настроена.", "error")
        return redirect(url_for("user_product_cards.category_subcategories", category=settings.Cosmetics.CATEGORY_PROCESS))

    category = settings.Cosmetics.CATEGORY
    category_process_name = settings.Cosmetics.CATEGORY_PROCESS
    subcategory_title = subcategory_config["title"]
    category_code = subcategory_config["category_code"]
    allowed_tnved_codes = subcategory_config["allowed_tnved_codes"]
    allowed_tnved_choices = subcategory_config["allowed_tnved_choices"]
    nominal_quantity_types = subcategory_config["nominal_quantity_types"]
    nominal_quantity_types_by_product_type = subcategory_config["nominal_quantity_types_by_product_type"]
    product_types = subcategory_config["product_types"]
    usage_term_types = subcategory_config["usage_term_types"]
    content_type_choices = subcategory_config["content_type_choices"]
    for_children_choices = subcategory_config["for_children_choices"]
    countries = _get_subcategory_default_countries(subcategory_config, settings.Cosmetics.CATEGORY_PROCESS)
    rd_countries = _get_all_countries_upper()
    rd_description = settings.RD_DESCRIPTION
    rd_types_list = settings.RD_TYPES
    with_packages = False
    has_aggr = False
    return locals()


def helper_toys_info(subcategory: str | None) -> Union[Response, dict[str, Any]]:
    if not subcategory:
        return redirect(url_for("user_product_cards.category_subcategories", category=settings.Toys.CATEGORY_PROCESS))
    if not ToysSubcategories.has_value(subcategory):
        flash("Неизвестная подкатегория игрушек.", "error")
        return redirect(url_for("user_product_cards.category_subcategories", category=settings.Toys.CATEGORY_PROCESS))

    subcategory_config = get_toys_subcategory_config(subcategory)
    if not subcategory_config:
        flash("Подкатегория игрушек пока не настроена.", "error")
        return redirect(url_for("user_product_cards.category_subcategories", category=settings.Toys.CATEGORY_PROCESS))

    category = settings.Toys.CATEGORY
    category_process_name = settings.Toys.CATEGORY_PROCESS
    subcategory_title = subcategory_config["title"]
    category_code = subcategory_config["category_code"]
    category_code_by_tnved = subcategory_config.get("category_code_by_tnved", {})
    allowed_tnved_codes = subcategory_config["allowed_tnved_codes"]
    allowed_tnved_choices = subcategory_config["allowed_tnved_choices"]
    allowed_tnved_codes_by_product_type = subcategory_config.get("allowed_tnved_codes_by_product_type", {})
    tnved_group_choices = subcategory_config.get("tnved_group_choices", ())
    okpd2_choices_by_tnved = subcategory_config["okpd2_choices_by_tnved"]
    model_article_types = subcategory_config["model_article_types"]
    product_types = subcategory_config["product_types"]
    drive_type_choices = subcategory_config.get("drive_type_choices", ())
    material_choices = subcategory_config["material_choices"]
    min_child_age_choices = subcategory_config["min_child_age_choices"]
    usage_term_types = subcategory_config["usage_term_types"]
    service_life_types = subcategory_config["service_life_types"]
    countries = _get_subcategory_default_countries(subcategory_config, settings.Toys.CATEGORY_PROCESS)
    rd_countries = _get_all_countries_upper()
    rd_description = settings.RD_DESCRIPTION
    rd_types_list = settings.RD_TYPES
    with_packages = False
    has_aggr = False
    return locals()


def _is_valid_card_subcategory(category_process: str, subcategory: str | None) -> bool:
    if category_process == settings.Clothes.CATEGORY_PROCESS:
        return subcategory in {s.value for s in ClothesSubcategories}
    if category_process == settings.Cosmetics.CATEGORY_PROCESS:
        return CosmeticsSubcategories.has_value(subcategory)
    if category_process == settings.Toys.CATEGORY_PROCESS:
        return ToysSubcategories.has_value(subcategory)
    return True


def validate_card_form(category_process: str, subcategory: str, form_data: ImmutableMultiDict):
    """
    Валидирует данные карточки.
    Генерирует Exception если ошибка.
    """
    cfg = CATEGORIES_COMMON.get(category_process)
    if not cfg:
        raise ValueError("Неизвестная категория")

    has_subcat = cfg.get("has_subcategory", False)

    # -------------------------
    # 0. Проверка подкатегории
    # -------------------------

    if has_subcat:
        if not subcategory:
            if category_process == settings.Clothes.CATEGORY_PROCESS:
                subcategory = ClothesSubcategories.common.value
            else:
                raise ValueError(f"Для категории '{cfg.get('title')}' не указана подкатегория.")

        if not _is_valid_card_subcategory(category_process, subcategory):
            raise ValueError(f"Подкатегория '{subcategory}' не существует для категории '{cfg.get('title')}'.")
    # else:
    #     # Если категория НЕ поддерживает подкатегории, но subcategory передана → ошибка
    #     if subcategory:
    #         raise ValueError(f"Категория '{category}' не имеет подкатегорий.")

    # 1. Запрещённые слова
    if trademark_matches_product_type(form_data.get('trademark'), form_data.get('type')):
        raise ValueError(TRADEMARK_PRODUCT_TYPE_ERROR)
    check_forbidden_words(form_data.get("article", "").strip(), "article")
    check_forbidden_words(form_data.get("trademark", "").strip(), "trademark")
    if category_process == settings.Parfum.CATEGORY_PROCESS:
        validate_parfum_trademark(form_data.get("trademark"))
    if category_process not in (settings.Cosmetics.CATEGORY_PROCESS, settings.Toys.CATEGORY_PROCESS):
        has_rd = str(form_data.get("has_rd") or "").strip().lower() in {"on", "1", "true", "yes"}
        if not is_allowed_country_for_rd(form_data.get("country"), category_process, has_rd):
            raise ValueError("Выберите допустимое значение поля 'Страна'.")
    category_title = CATEGORIES_COMMON.get(category_process).get('title').lower()

    # 2. Цвета (кроме парфюма)
    if "color" in CARD_FIELDS.get(category_process, {}):
        color = form_data.get("color")
        if ValidatorProcessor.check_colors(color=color):
            raise ValueError(settings.Messages.COLOR_INPUT_ERROR.format(color=color))

    if category_process == settings.Clothes.CATEGORY_PROCESS:
        content_error = clothes_tnved_content_error(form_data.get("tnved_code"), form_data.get("content"))
        if content_error:
            raise ValueError(content_error)

    # 3. TНВЭД
    if category_process in (settings.Clothes.CATEGORY_PROCESS, settings.Socks.CATEGORY_PROCESS):
        error = children_gender_error(
            form_data.get("is_children") == "yes", form_data.get("gender"),
            clothes_type=form_data.get("type") if category_process == settings.Clothes.CATEGORY_PROCESS else None,
            subcategory=subcategory,
        )
        if error:
            raise ValueError(error)

    if ValidatorProcessor.check_tnveds(
            category=category_title,
            subcategory=subcategory,
            tnved_str=form_data.get("tnved_code")
    ):
        raise ValueError(settings.Messages.TNVED_ABSENCE_ERROR)

    if category_process == settings.Cosmetics.CATEGORY_PROCESS:
        error = ValidatorProcessor.validate_cosmetics_subcategory_payload(subcategory, form_data)
        if error:
            raise ValueError(error)

    if category_process == settings.Toys.CATEGORY_PROCESS:
        error = ValidatorProcessor.validate_toys_subcategory_payload(subcategory, form_data)
        if error:
            raise ValueError(error)

    # # 4. RD документация
    # rd_name = form_data.get("rd_name")
    # rd_type = form_data.get("rd_type")
    # if (rd_name and not rd_type) or (rd_type and not rd_name):
    #     raise ValueError("Поля разрешительной документации должны быть заполнены полностью или пусты.")

    return True


def parse_sizes_for_category(category: str, form_data_raw, subcategory: str | None = None) -> list[tuple]:
    """
    Возвращает список sizes_quantities в зависимости от категории.

    Для:
      - clothes, socks: (size, quantity, size_type)
      - shoes:          (size, quantity)
      - linen:          (size_str "X*Y", size_unit, quantity)

    form_data_raw — обычно request.form (ImmutableMultiDict).
    """
    category_process = CATEGORIES_COMMON.get(category).get('title').lower()
    if category_process == settings.Clothes.CATEGORY:
        sizes = form_data_raw.getlist("size")
        quantities = form_data_raw.getlist("quantity")
        size_types = form_data_raw.getlist("size_type")

        sizes_quantities = sorted(
            list(zip(sizes, quantities, size_types)),
            key=lambda x: x[0]
        )
        for size, _qty, size_type in sizes_quantities:
            get_clothes_size_type(size, size_type, subcategory=subcategory)

    elif category_process == settings.Socks.CATEGORY:
        sizes = form_data_raw.getlist("size")
        quantities = form_data_raw.getlist("quantity")
        size_types = form_data_raw.getlist("size_type")

        if not (len(sizes) == len(quantities) == len(size_types)):
            raise ValueError("Размеры, типы и количества должны соответствовать друг другу.")

        sizes_quantities = sorted(
            [(normalize_socks_size(size, kind), qty, get_socks_size_type(size, kind))
             for size, qty, kind in zip(sizes, quantities, size_types)],
            key=lambda x: x[0]
        )

        validate_socks_sizes(sizes_quantities, form_data_raw.get("is_children") == "yes",
                             form_data_raw.get("gender"))

    elif category_process == settings.Shoes.CATEGORY:
        sizes = form_data_raw.getlist("size")
        quantities = form_data_raw.getlist("quantity")

        sizes_quantities = sorted(
            list(zip(sizes, quantities)),
            key=lambda x: x[0]
        )

    elif category_process == settings.Linen.CATEGORY:
        if is_linen_kpb_type(form_data_raw.get("type")):
            return parse_linen_kpb_set_items(form_data_raw)

        sizesX = form_data_raw.getlist("sizeX")
        sizesY = form_data_raw.getlist("sizeY")
        sizes = [f"{x}*{y}" for x, y in zip(sizesX, sizesY)]
        sizes_units = form_data_raw.getlist("sizeUnit")
        quantities = form_data_raw.getlist("quantity")

        sizes_quantities = sorted(
            list(zip(sizes, sizes_units, quantities)),
            key=lambda x: x[0]
        )

    else:
        raise Exception("Выбрана некорректная категория")

    return sizes_quantities


# Вес одной штуки в граммах лежит там же, где отметка модерации (ProductCard._all_moderation_units):
# у одежды, носков, обуви и белья в строках размеров, у парфюма, косметики, игрушек и КПБ в самой позиции.
# Из него order_helpers._add_order_item_from_card считает общий вес позиции заказа.
MAX_UNIT_WEIGHT_GRAMS = 100_000
CARD_SIZE_UNIT_MODELS = (ClothesQuantitySize, SocksQuantitySize, ShoeQuantitySize, LinenQuantitySize)
WEIGHT_REQUIRED_MESSAGE = "Укажите вес каждого размера кнопкой «Указать вес»."
SINGLE_WEIGHT_REQUIRED_MESSAGE = "Укажите вес 1 шт. кнопкой «Указать вес»."
WEIGHT_ROWS_MISMATCH_MESSAGE = "Вес не совпал с размерами карточки. Обновите страницу и попробуйте ещё раз."


def parse_unit_weight(value) -> int | None:
    """Пустое значение даёт None, остальное должно быть целым числом граммов от 1 до MAX_UNIT_WEIGHT_GRAMS."""
    raw = str(value if value is not None else "").strip()
    if not raw:
        return None
    if not (raw.isascii() and raw.isdigit() and len(raw) <= 6) or not 0 < int(raw) <= MAX_UNIT_WEIGHT_GRAMS:
        raise ValueError(f"Вес 1 шт. нужно указать в граммах, целым числом от 1 до {MAX_UNIT_WEIGHT_GRAMS}.")
    return int(raw)


def parse_card_form_weights(category: str, form_data, *, required: bool) -> dict:
    """
    Достаёт вес из формы карточки и возвращает поля для form_dict, как с _rd_date_obj:
      _weight_grams - вес одной штуки у позиции без размеров (parfum, cosmetics, toys, КПБ);
      _size_weights - {ключ размера в том виде, как он пришёл из формы: вес одной штуки}.
    При создании (required=True) вес обязателен. Ждать размеры или один вес, у белья решает type (КПБ).
    При редактировании (required=False) разбираются оба поля, а пустой вес оставляет сохранённый.
    Какое поле применить, apply_card_weights решает по сохранённым размерам карточки.
    """
    single = category in (
        settings.Parfum.CATEGORY_PROCESS,
        settings.Cosmetics.CATEGORY_PROCESS,
        settings.Toys.CATEGORY_PROCESS,
    ) or (category == settings.Linen.CATEGORY_PROCESS and is_linen_kpb_type(form_data.get("type")))
    result = {"_weight_grams": parse_unit_weight(form_data.get("weight_grams")), "_size_weights": {}}
    if required and single:
        if result["_weight_grams"] is None:
            raise ValueError(SINGLE_WEIGHT_REQUIRED_MESSAGE)
        return result

    if category in (settings.Clothes.CATEGORY_PROCESS, settings.Socks.CATEGORY_PROCESS):
        keys = list(zip(form_data.getlist("size"), form_data.getlist("size_type")))
        if category == settings.Socks.CATEGORY_PROCESS:
            keys = [(normalize_socks_size(size, kind), get_socks_size_type(size, kind)) for size, kind in keys]
    elif category == settings.Shoes.CATEGORY_PROCESS:
        keys = form_data.getlist("size")
    elif category == settings.Linen.CATEGORY_PROCESS:
        keys = [
            (f"{x}*{y}", unit)
            for x, y, unit in zip(form_data.getlist("sizeX"), form_data.getlist("sizeY"), form_data.getlist("sizeUnit"))
        ]
    else:
        return result

    weights = form_data.getlist("weight")
    if not weights and not required:
        return result
    # input weight стоит в каждой строке размера, поэтому size[i] и weight[i] из одной строки
    if len(weights) != len(keys):
        logger.warning(f"card weights mismatch: category={category} sizes={len(keys)} weights={len(weights)}")
        raise ValueError(WEIGHT_ROWS_MISMATCH_MESSAGE)

    for key, value in zip(keys, weights):
        weight = parse_unit_weight(value)
        if weight is None:
            if required:
                raise ValueError(WEIGHT_REQUIRED_MESSAGE)
            continue
        result["_size_weights"][key] = weight
    return result


def card_weight_unit_label(unit) -> str:
    if isinstance(unit, LinenQuantitySize):
        return f"{unit.size} {unit.unit or ''}".strip()
    if isinstance(unit, (ClothesQuantitySize, SocksQuantitySize)):
        return f"{unit.size} {unit.size_type or ''}".strip()
    if isinstance(unit, ShoeQuantitySize):
        return unit.size or ""
    if isinstance(unit, Linen):
        return "1 комплект"
    return "1 шт."


def set_unit_weight(unit, weight: int | None) -> str | None:
    """Меняет вес и возвращает строку для card_log, или None, если менять нечего."""
    if weight is None or weight == unit.weight_grams:
        return None
    change = f"{card_weight_unit_label(unit)}: {unit.weight_grams or '-'} -> {weight} г"
    unit.weight_grams = weight
    return change


def apply_card_weights(card: ProductCard, form_weights: dict) -> list[str]:
    """Раскладывает вес из parse_card_form_weights по размерам карточки и возвращает изменения для card_log."""
    units = card._all_moderation_units()
    unit_keys = {_card_merge_size_key(card.category, unit) for unit in units if isinstance(unit, CARD_SIZE_UNIT_MODELS)}
    # форма правки присылает сохранённые размеры как есть, незнакомый ключ бывает только со старой страницы
    if set(form_weights["_size_weights"]) - unit_keys:
        raise ValueError(WEIGHT_ROWS_MISMATCH_MESSAGE)

    changes = []
    for unit in units:
        if isinstance(unit, CARD_SIZE_UNIT_MODELS):
            weight = form_weights["_size_weights"].get(_card_merge_size_key(card.category, unit))
        else:
            weight = form_weights["_weight_grams"]
        change = set_unit_weight(unit, weight)
        if change:
            changes.append(change)
    return changes


def normalize_article_for_category(category: str, form_dict: dict) -> str:
    """Приводим артикул к тому виду, в котором он лежит в БД."""
    return normalize_article_placeholder(form_dict.get("article"))


def normalize_color_for_category(form_dict: dict) -> str:
    """Цвет хранится как значение из формы; для сравнения убираем лишние пробелы."""
    return (form_dict.get("color") or "").strip()


def collect_existing_size_keys(user_id: int, category: str, subcategory: str | None,
                               article: str, color: str | None = None, crm_: bool = False,
                               exclude_card_id: int | None = None, is_children: bool | None = None) -> tuple[set, set]:
    """
    Возвращает:
      - set ключей размеров
      - set id карточек, где они найдены
    """
    cfg = CATEGORIES_COMMON[category]
    model = cfg["model"]
    rel_name = cfg["rel_name"]
    has_subcategory = cfg.get("has_subcategory", False)

    rel = getattr(ProductCard, rel_name)

    q = (ProductCard.query
         .filter_by(user_id=user_id, category=category)
         .filter(ProductCard.status != ModerationStatus.REJECTED)
         .join(rel)
         .filter(model.article == article))

    if exclude_card_id:
        q = q.filter(ProductCard.id != exclude_card_id)

    if hasattr(model, "color"):
        q = q.filter(model.color == (color or ""))

    if has_subcategory and subcategory:
        # только для одежды
        q = q.filter(Clothes.subcategory == subcategory)

    if category == settings.Socks.CATEGORY_PROCESS and is_children is not None:
        q = q.filter(model.is_children == is_children)

    cards = q.all()

    size_keys: set = set()
    card_ids: set[int] = set()

    if not cards:
        return size_keys, card_ids

    if category == settings.Clothes.CATEGORY_PROCESS:
        for card in cards:
            for c in card.clothes:
                if has_subcategory and subcategory and c.subcategory != subcategory:
                    continue
                for sq in c.sizes_quantities:
                    size_keys.add((sq.size, sq.size_type))
                    card_ids.add(card.id)

    elif category == settings.Socks.CATEGORY_PROCESS:
        for card in cards:
            for s in card.socks:
                for sq in s.sizes_quantities:
                    size_keys.add((sq.size, sq.size_type))
                    card_ids.add(card.id)

    elif category == settings.Shoes.CATEGORY_PROCESS:
        for card in cards:
            for sh in card.shoes:
                for sq in sh.sizes_quantities:
                    size_keys.add(sq.size)
                    card_ids.add(card.id)

    elif category == settings.Linen.CATEGORY_PROCESS:
        for card in cards:
            for l in card.linen:
                for sq in l.sizes_quantities:
                    size_keys.add((sq.size, sq.unit))
                    card_ids.add(card.id)

    # для парфюма пока не считаем "размеры"
    return size_keys, card_ids


def filter_new_sizes(category: str,
                     sizes_quantities: list,
                     existing_keys: set,
                     subcategory: str | None = None) -> tuple[list, list]:
    """
    На вход:
      sizes_quantities — то, что вернул parse_sizes_for_category.

    Возвращает:
      (новые_размеры, список_строк_пропущенных_размеров_для_сообщения)
    """
    new_sq: list = []
    skipped_labels: list = []

    if category == settings.Clothes.CATEGORY_PROCESS:
        # [(size, qty, size_type_raw)]
        for size, qty, size_type_raw in sizes_quantities:
            key = (size, get_clothes_size_type(size, size_type_raw, subcategory=subcategory))
            if key in existing_keys:
                skipped_labels.append(f"{size} ({size_type_raw})")
            else:
                new_sq.append((size, qty, size_type_raw))

    elif category == settings.Socks.CATEGORY_PROCESS:
        # [(size, qty, size_type_raw)]
        for size, qty, size_type_raw in sizes_quantities:
            eff_type = get_socks_size_type(size, size_type_raw)
            key = (size, eff_type)
            if key in existing_keys:
                skipped_labels.append(f"{size} ({size_type_raw})")
            else:
                new_sq.append((size, qty, size_type_raw))

    elif category == settings.Shoes.CATEGORY_PROCESS:
        # [(size, qty)]
        for size, qty in sizes_quantities:
            key = size
            if key in existing_keys:
                skipped_labels.append(str(size))
            else:
                new_sq.append((size, qty))

    elif category == settings.Linen.CATEGORY_PROCESS:
        # [(size, unit, qty)]
        for size, unit, qty in sizes_quantities:
            key = (size, unit)
            if key in existing_keys:
                skipped_labels.append(f"{size} {unit}")
            else:
                new_sq.append((size, unit, qty))
    else:
        # parfum и пр. — возвращаем как есть
        new_sq = sizes_quantities

    return new_sq, skipped_labels


# ---------- SHOES ----------
def save_shoes_card(
        card: ProductCard,
        form_dict: dict,
        sizes_quantities: list,
        subcategory: str | None = None,
) -> ProductCard:
    """
    Создаёт объект Shoe, привязанный к карточке (card_id), + размеры.
    sizes_quantities: [(size, quantity), ...]
    """
    rd_date = form_dict.get("_rd_date_obj")
    rd_date_to = form_dict.get("_rd_date_to_obj")

    article = normalize_article_placeholder(form_dict.get("article"))

    shoe = Shoe(
        trademark=process_input_str(form_dict.get("trademark") or ""),
        article=article,
        type=form_dict.get("type"),
        color=form_dict.get("color"),
        box_quantity=form_dict.get("box_quantity"),
        material_top=form_dict.get("material_top"),
        material_lining=form_dict.get("material_lining"),
        material_bottom=form_dict.get("material_bottom"),
        gender=form_dict.get("gender"),
        country=form_dict.get("country"),
        with_packages=True if form_dict.get("with_packages") == "True" else False,
        tnved_code=form_dict.get("tnved_code"),
        article_price=form_dict.get("article_price"),
        tax=form_dict.get("tax"),
        rd_type=form_dict.get("rd_type"),
        rd_name=form_dict.get("rd_name"),
        rd_date=rd_date,
        rd_date_to=rd_date_to,
        card_id=card.id,
        # order_id оставляем None
    )

    size_weights = form_dict.get("_size_weights") or {}
    extend_sq = (
        ShoeQuantitySize(size=el[0], quantity=1, weight_grams=size_weights.get(el[0]))
        for el in sizes_quantities
    )
    shoe.sizes_quantities.extend(extend_sq)

    db.session.add(shoe)
    return card


# # ---------- CLOTHES ----------
# def get_clothes_size_type(size: str, provided_type: str) -> str:
#     if not provided_type:
#         raise SizeTypeException("Тип размера не указан.")
#
#     provided_type = provided_type.strip()
#
#     valid_keys = settings.Clothes.SIZE_ALL_DICT.keys()
#     if provided_type not in valid_keys:
#         raise SizeTypeException(f"Неизвестный тип размера: '{provided_type}'.")
#
#     if provided_type == 'РОССИЯ':
#         valid_sizes = settings.Clothes.CLOTHES_ST_RUSSIA
#         if size not in valid_sizes:
#             raise SizeTypeException(
#                 f"Размер '{size}' не соответствует типу 'РОССИЯ'."
#             )
#         return settings.Clothes.DEFAULT_SIZE_TYPE
#
#     if provided_type == 'МЕЖДУНАРОДНЫЙ':
#         return settings.Clothes.INTERNATIONAL_SIZE_TYPE
#
#     if provided_type == 'ОСОБЫЕ_РАЗМЕРЫ':
#         return settings.Clothes.INTERNATIONAL_SIZE_TYPE
#
#     if provided_type == 'РОСТ':
#         return settings.Clothes.ROST_SIZE_TYPE
#
#     raise SizeTypeException(f"Не удалось определить size_type для '{provided_type}'.")


def save_clothes_card(
        card: ProductCard,
        form_dict: dict,
        sizes_quantities: list,
        subcategory: str | None = None,
) -> ProductCard:
    """
    sizes_quantities: [(size, quantity, size_type), ...]
    """
    error = children_gender_error(form_dict.get("is_children") == "yes", form_dict.get("gender"),
                                  clothes_type=form_dict.get("type"), subcategory=subcategory)
    if error:
        raise SizeTypeException(error)
    rd_date = form_dict.get("_rd_date_obj")
    rd_date_to = form_dict.get("_rd_date_to_obj")

    article = normalize_article_placeholder(form_dict.get("article"))
    normalized_subcategory = subcategory or ClothesSubcategories.common.value
    clothes_type = normalize_clothes_type_for_subcategory(form_dict.get("type"), normalized_subcategory)

    clothes = Clothes(
        trademark=process_input_str(form_dict.get("trademark") or ""),
        article=article,
        type=clothes_type,
        is_children=form_dict.get("is_children") == "yes",
        color=form_dict.get("color"),
        content=(form_dict.get("content") or "")[:101],
        box_quantity=form_dict.get("box_quantity"),
        gender=form_dict.get("gender"),
        country=form_dict.get("country"),
        tnved_code=form_dict.get("tnved_code"),
        article_price=form_dict.get("article_price"),
        tax=form_dict.get("tax"),
        rd_type=form_dict.get("rd_type"),
        rd_name=form_dict.get("rd_name"),
        rd_date=rd_date,
        rd_date_to=rd_date_to,
        subcategory=normalized_subcategory,
        card_id=card.id,
        # order_id оставим None
    )

    size_weights = form_dict.get("_size_weights") or {}
    extend_sq = (
        ClothesQuantitySize(
            size=el[0],
            quantity=1,
            size_type=get_clothes_size_type(el[0], el[2], subcategory=clothes.subcategory),
            weight_grams=size_weights.get((el[0], el[2])),
        )
        for el in sizes_quantities
    )
    clothes.sizes_quantities.extend(extend_sq)

    db.session.add(clothes)
    return card


# ---------- SOCKS ----------

def save_socks_card(
        card: ProductCard,
        form_dict: dict,
        sizes_quantities: list,
        subcategory: str | None = None,
) -> ProductCard:
    """
    sizes_quantities: [(size, quantity, size_type), ...]
    """
    rd_date = form_dict.get("_rd_date_obj")
    rd_date_to = form_dict.get("_rd_date_to_obj")

    article = normalize_article_placeholder(form_dict.get("article"))

    is_children = form_dict.get("is_children") == "yes"
    sizes_quantities = [(normalize_socks_size(size, kind), qty, get_socks_size_type(size, kind))
                        for size, qty, kind in sizes_quantities]
    validate_socks_sizes(sizes_quantities, is_children, form_dict.get("gender"))

    socks = Socks(
        is_children=is_children,
        trademark=process_input_str(form_dict.get("trademark") or ""),
        article=article,
        type=form_dict.get("type"),
        color=form_dict.get("color"),
        content=(form_dict.get("content") or "")[:101],
        box_quantity=form_dict.get("box_quantity"),
        gender=form_dict.get("gender"),
        country=form_dict.get("country"),
        tnved_code=form_dict.get("tnved_code"),
        article_price=form_dict.get("article_price"),
        tax=form_dict.get("tax"),
        rd_type=form_dict.get("rd_type"),
        rd_name=form_dict.get("rd_name"),
        rd_date=rd_date,
        rd_date_to=rd_date_to,
        card_id=card.id,
    )

    size_weights = form_dict.get("_size_weights") or {}
    extend_sq = (
        SocksQuantitySize(
            size=el[0],
            quantity=1,
            size_type=get_socks_size_type(el[0], el[2]),
            weight_grams=size_weights.get((el[0], el[2])),
        )
        for el in sizes_quantities
    )
    socks.sizes_quantities.extend(extend_sq)

    db.session.add(socks)
    return card


# ---------- LINEN ----------

def save_linen_card(
        card: ProductCard,
        form_dict: dict,
        sizes_quantities: list,
        subcategory: str | None = None,
) -> ProductCard:
    """
    sizes_quantities: [(size, unit, quantity), ...]
    size = "X*Y"
    """
    # with_p = form_dict.get("with_packages")
    with_p = "False"  # как у тебя в старом коде
    rd_date = form_dict.get("_rd_date_obj")
    rd_date_to = form_dict.get("_rd_date_to_obj")

    article = normalize_article_placeholder(form_dict.get("article"))
    is_kpb = is_linen_kpb_type(form_dict.get("type"))

    linen = Linen(
        trademark=process_input_str(form_dict.get("trademark") or ""),
        article=article,
        type=form_dict.get("type"),
        color=form_dict.get("color"),
        with_packages='да' if form_dict.get("with_packages") == "True" else 'нет',
        box_quantity=form_dict.get("box_quantity"),
        kpb_quantity=1,
        customer_age=form_dict.get("customer_age"),
        textile_type=form_dict.get("textile_type"),
        content=form_dict.get("content"),
        country=form_dict.get("country"),
        tnved_code=form_dict.get("tnved_code"),
        article_price=form_dict.get("article_price"),
        tax=form_dict.get("tax"),
        rd_type=form_dict.get("rd_type"),
        rd_name=form_dict.get("rd_name"),
        rd_date=rd_date,
        rd_date_to=rd_date_to,
        card_id=card.id,
        weight_grams=form_dict.get("_weight_grams") if is_kpb else None,
    )
    size_weights = form_dict.get("_size_weights") or {}

    if is_kpb:
        extend_set_items = (
            LinenSetItem(position_type=el[0], size=el[1], unit=el[2], quantity=el[3], sort_order=el[4])
            for el in sizes_quantities
        )
        linen.set_items.extend(extend_set_items)
    elif with_p == "True":
        # максимум по площади X*Y
        def area(tuple_sq):
            size_str = tuple_sq[0]  # "X*Y"
            try:
                x_str, y_str = size_str.split('*')
                return int(x_str) * int(y_str)
            except Exception:
                return 0

        max_sq = max(sizes_quantities, key=area)
        append_sq = LinenQuantitySize(size=max_sq[0], unit=max_sq[1], quantity=1,
                                      weight_grams=size_weights.get((max_sq[0], max_sq[1])))
        linen.sizes_quantities.append(append_sq)
    else:
        extend_sq = (
            LinenQuantitySize(size=el[0], unit=el[1], quantity=el[2], weight_grams=size_weights.get((el[0], el[1])))
            for el in sizes_quantities
        )
        linen.sizes_quantities.extend(extend_sq)

    db.session.add(linen)
    return card


# ---------- PARFUM ----------

def save_parfum_card(
        card: ProductCard,
        form_dict: dict,
        sizes_quantities: list | None = None,
        subcategory: str | None = None,
) -> ProductCard:
    """
    Для парфюма размеров нет, sizes_quantities не используется.
    """
    rd_date = form_dict.get("_rd_date_obj")
    rd_date_to = form_dict.get("_rd_date_to_obj")
    trademark = validate_parfum_trademark(form_dict.get("trademark"))

    parfum = Parfum(
        trademark=trademark,
        volume_type=form_dict.get("volume_type"),
        volume=form_dict.get("volume"),
        package_type=form_dict.get("package_type"),
        material_package=form_dict.get("material_package"),
        type=form_dict.get("type"),
        with_packages='да' if form_dict.get("with_packages") == "True" else 'нет',
        box_quantity=1,
        quantity=1,
        country=form_dict.get("country"),
        tnved_code=form_dict.get("tnved_code"),
        # article_price=form_dict.get("article_price"),
        # tax=form_dict.get("tax"),
        rd_type=form_dict.get("rd_type"),
        rd_name=form_dict.get("rd_name"),
        rd_date=rd_date,
        rd_date_to=rd_date_to,
        card_id=card.id,
        weight_grams=form_dict.get("_weight_grams"),
        # is_approved оставляем по default=False
    )

    db.session.add(parfum)
    return card


def _parse_optional_int(value) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_optional_ru_date(value):
    value = (value or "").strip()
    if not value:
        return None
    return datetime.strptime(value, "%d.%m.%Y").date()


def _clean_optional_text(value) -> str:
    value = process_input_str(value)
    return "" if value.lower() in {"none", "null", "undefined"} else value


def save_cosmetics_card(
    card: ProductCard,
    form_dict: dict,
    sizes_quantities: list | None = None,
    subcategory: str | None = None,
) -> ProductCard:
    rd_date = form_dict.get("_rd_date_obj")
    rd_date_to = form_dict.get("_rd_date_to_obj")
    sl_date_from = _parse_optional_ru_date(form_dict.get("sl_date_from"))
    sl_date_to = _parse_optional_ru_date(form_dict.get("sl_date_to"))
    subcategory_config = get_cosmetics_subcategory_config(subcategory) or {}
    product_type = str(form_dict.get("type") or "").strip()
    tnved_code = str(form_dict.get("tnved_code") or "").strip()

    content_value_enabled = subcategory_config.get("content_value_enabled", True)
    content_type_enabled = subcategory_config.get("content_type_enabled", True)
    content_type_trigger_types = set(subcategory_config.get("content_type_trigger_product_types") or ())
    content_type_trigger_tnveds = set(subcategory_config.get("content_type_trigger_tnved_codes") or ())
    content_type_visible = content_value_enabled and content_type_enabled
    if content_type_visible and (content_type_trigger_types or content_type_trigger_tnveds):
        content_type_visible = product_type in content_type_trigger_types or tnved_code in content_type_trigger_tnveds

    complectation_visible = (
        product_type in set(subcategory_config.get("complectation_trigger_product_types") or ())
        or tnved_code in set(subcategory_config.get("complectation_trigger_tnved_codes") or ())
    )
    nominal_quantity = _parse_optional_int(form_dict.get("nominal_quantity"))
    nominal_quantity_type = form_dict.get("nominal_quantity_type")
    blade_count = _parse_optional_int(form_dict.get("blade_count"))
    if subcategory == "razor_blades_and_cassettes" and tnved_code != "8212109000":
        blade_count = None
        complectation_visible = False

    layers_enabled = bool(subcategory_config.get("layers_characteristic_choices") or ())
    for_children_enabled = subcategory_config.get("for_children_enabled", True)

    cosmetics = Cosmetics(
        weight_grams=form_dict.get("_weight_grams"),
        trademark=normalize_trademark_placeholder(form_dict.get("trademark")),
        type=product_type,
        full_name_extra=process_input_str(form_dict.get("full_name_extra")),
        country=form_dict.get("country"),
        tnved_code=tnved_code,
        rd_type=form_dict.get("rd_type"),
        rd_name=rd_name_clean(form_dict.get("rd_name")),
        rd_date=rd_date,
        rd_date_to=rd_date_to,
        subcategory=subcategory,
        nominal_quantity=nominal_quantity,
        nominal_quantity_type=nominal_quantity_type,
        blade_count=blade_count,
        complectation=_clean_optional_text(form_dict.get("complectation")) if complectation_visible else "",
        layers_characteristic=_clean_optional_text(form_dict.get("layers_characteristic")) if layers_enabled else "",
        for_children=form_dict.get("for_children") == "yes" if for_children_enabled else False,
        usage_term_type=form_dict.get("usage_term_type"),
        content_type=_clean_optional_text(form_dict.get("content_type")) if content_type_visible else "",
        content=_clean_optional_text(form_dict.get("content")) if content_value_enabled else "",
        service_life=_parse_optional_int(form_dict.get("service_life")),
        sl_date_from=sl_date_from,
        sl_date_to=sl_date_to,
        card_id=card.id,
    )

    db.session.add(cosmetics)
    return card


def save_toys_card(
    card: ProductCard,
    form_dict: dict,
    sizes_quantities: list | None = None,
    subcategory: str | None = None,
) -> ProductCard:
    rd_date = form_dict.get("_rd_date_obj")
    rd_date_to = form_dict.get("_rd_date_to_obj")
    sl_date_from = _parse_optional_ru_date(form_dict.get("sl_date_from"))
    sl_date_to = _parse_optional_ru_date(form_dict.get("sl_date_to"))

    model_article = normalize_article_placeholder(form_dict.get("model_article"))
    if form_dict.get("no_model_article") or not model_article:
        model_article = "отсутствует"

    okpd2_name = form_dict.get("okpd2_name")
    category_code = form_dict.get("category_code")
    subcategory_config = get_toys_subcategory_config(subcategory) or {}
    tnved_code = str(form_dict.get("tnved_code") or "").strip()
    if subcategory_config:
        category_code = (
            (subcategory_config.get("category_code_by_tnved") or {}).get(tnved_code)
            or subcategory_config.get("category_code")
            or ""
        )
        okpd2_choices = subcategory_config.get("okpd2_choices_by_tnved", {}).get(tnved_code, ())
        okpd2_name = next(
            (name for code, name in okpd2_choices if str(code).strip() == str(form_dict.get("okpd2_code") or "").strip()),
            okpd2_name,
        )

    toys = Toys(
        weight_grams=form_dict.get("_weight_grams"),
        trademark=normalize_trademark_placeholder(form_dict.get("trademark")),
        type=form_dict.get("type"),
        full_name_extra=process_input_str(form_dict.get("full_name_extra")),
        country=form_dict.get("country"),
        tnved_code=form_dict.get("tnved_code"),
        rd_type=form_dict.get("rd_type"),
        rd_name=rd_name_clean(form_dict.get("rd_name")),
        rd_date=rd_date,
        rd_date_to=rd_date_to,
        subcategory=subcategory,
        category_code=category_code,
        okpd2_code=form_dict.get("okpd2_code"),
        okpd2_name=okpd2_name,
        model_article_type=form_dict.get("model_article_type"),
        model_article=model_article,
        drive_type=form_dict.get("drive_type"),
        material=form_dict.get("material"),
        min_child_age=form_dict.get("min_child_age"),
        usage_term_type=form_dict.get("usage_term_type"),
        content=form_dict.get("content"),
        service_life_type=form_dict.get("service_life_type") or "мес",
        service_life=_parse_optional_int(form_dict.get("service_life")),
        sl_date_from=sl_date_from,
        sl_date_to=sl_date_to,
        card_id=card.id,
    )

    db.session.add(toys)
    return card


def extract_card_main_and_sizes(card: ProductCard):
    """
    Возвращает main-объект (Clothes/Shoes/...) и список размеров для формы.
    quantity нигде не нужен — не возвращаем.
    """
    cfg = CATEGORIES_COMMON.get(card.category)
    if not cfg:
        raise ValueError("Неизвестная категория карточки")

    rel_name = cfg["rel_name"]  # shoes / clothes / ...
    items = getattr(card, rel_name)
    main = items[0] if items else None

    sizes = []

    if card.category == settings.Clothes.CATEGORY_PROCESS:
        for c in card.clothes:
            for sq in c.sizes_quantities:
                sizes.append({
                    "size": sq.size,
                    "size_type": sq.size_type,
                })

    elif card.category == settings.Socks.CATEGORY_PROCESS:
        for s in card.socks:
            for sq in s.sizes_quantities:
                sizes.append({
                    "size": sq.size,
                    "size_type": sq.size_type,
                })

    elif card.category == settings.Shoes.CATEGORY_PROCESS:
        for sh in card.shoes:
            for sq in sh.sizes_quantities:
                sizes.append({
                    "size": sq.size,
                })

    elif card.category == settings.Linen.CATEGORY_PROCESS:
        for l in card.linen:
            if l.set_items:
                for item in l.set_items:
                    sizes.append({
                        "size": item.size,
                        "unit": item.unit,
                        "position_type": item.position_type,
                        "quantity": item.quantity,
                    })
            else:
                for sq in l.sizes_quantities:
                    sizes.append({
                        "size": sq.size,
                        "unit": sq.unit,
                    })

    elif card.category == settings.Parfum.CATEGORY_PROCESS:
        sizes = []
    elif card.category in (settings.Cosmetics.CATEGORY_PROCESS, settings.Toys.CATEGORY_PROCESS):
        sizes = []

    return main, sizes


def get_card_ctx(category: str, subcategory: str | None = None) -> dict:
    category_ctx_builder = {
        "clothes": helper_clothes_info,
        "socks": helper_socks_info,
        "linen": helper_linen_info,
        "parfum": helper_parfum_info,
        "shoes": helper_shoes_info,
        "cosmetics": helper_cosmetics_info,
        "toys": helper_toys_info,
    }

    builder = category_ctx_builder[category]

    # все helper-ы принимают subcategory (кому не нужно — просто не используют)
    ctx = builder(subcategory=subcategory)

    return ctx


def _parfum_card_key(trademark, volume, volume_type) -> tuple:
    """One perfume card represents one trademark and one stated volume/unit."""
    volume_value = str(volume or "").strip()
    try:
        numeric_volume = Decimal(volume_value.replace(",", "."))
        if numeric_volume.is_finite():
            volume_value = numeric_volume
    except InvalidOperation:
        pass
    return (
        process_input_str(trademark or ""),
        volume_value,
        str(volume_type or "").strip(),
    )


def _find_existing_parfum_card(user_id: int, key: tuple, exclude_card_id: int | None = None):
    query = (
        db.session.query(Parfum)
        .join(ProductCard, ProductCard.id == Parfum.card_id)
        .filter(
            ProductCard.user_id == user_id,
            ProductCard.category == settings.Parfum.CATEGORY_PROCESS,
            ProductCard.status != ModerationStatus.REJECTED,
            Parfum.trademark == key[0],
        )
    )
    if exclude_card_id is not None:
        query = query.filter(ProductCard.id != exclude_card_id)
    return next(
        (item for item in query if _parfum_card_key(item.trademark, item.volume, item.volume_type) == key),
        None,
    )


def check_same_fields_if_exists(*, category: str, subcategory: str | None, form_dict: dict):
    """
    Проверяет, существует ли у текущего пользователя товар с тем же ключом
    (артикул / товарный знак) в рамках категории, и валидирует допустимость
    создания новой карточки товара.

    Логика проверки зависит от категории:

    1. Категория "parfum"
       ------------------
       Для парфюма ключ товара у пользователя: товарный знак, объём и
       единица объёма.

       Если у текущего пользователя уже существует карточка парфюма
       с таким же ключом, создание новой карточки запрещено.

       В этом случае выбрасывается исключение с сообщением:
       - что карточка с таким товарным знаком уже существует;
       - что пользователь должен либо удалить существующую карточку,
         либо изменить товарный знак в создаваемой.

       Остальные поля карточки при этом не сравниваются.

    2. Остальные категории (clothes, shoes, linen, socks)
       ---------------------------------------------------
       Для остальных категорий ключом товара считается комбинация
       артикул (article) + цвет (color)
       в рамках категории (и подкатегории, если она участвует в уникальности).

       Если у пользователя уже существует товар с тем же article + color:
       - все поля, перечисленные в CARD_FIELDS[category], должны полностью
         совпадать со значениями в базе данных;
       - изменение любых из этих полей запрещено.

       В случае расхождений выбрасывается исключение с перечислением полей,
       значения которых менять нельзя, и указанием старых и новых значений.

       Если все поля совпадают, проверка считается пройденной, а дальнейшая
       логика (например, проверка и добавление новых размеров) выполняется
       в других частях кода.

    Параметры:
        category (str):
            Категория товара (ключ из CATEGORIES_COMMON).

        subcategory (str | None):
            Подкатегория товара. Используется только для категорий,
            у которых подкатегория участвует в уникальности товара
            (например, clothes).

        form_dict (dict):
            Данные формы создания карточки товара.

    Исключения:
        Exception:
            Выбрасывается, если:
            - категория не существует;
            - для парфюма уже существует карточка с таким знаком и объёмом;
            - для остальных категорий найден товар с тем же article + color,
              но значения защищённых полей не совпадают.

    Возвращаемое значение:
        None — если проверка пройдена и создание карточки разрешено.
    """

    def _norm(v):
        return ("" if v is None else str(v)).strip()

    if category not in CARD_FIELDS:
        raise Exception(f"Введена не существующая категория {category}")

    cfg = CATEGORIES_COMMON[category]
    model = cfg["model"]
    fields_to_lock = list(CARD_FIELDS[category].keys())

    # =========================
    # PARFUM: товарный знак + объём + единица объёма
    # =========================
    if category == settings.Parfum.CATEGORY_PROCESS:
        trademark = _norm(form_dict.get("trademark"))
        if not trademark:
            return  # или raise
        key = _parfum_card_key(trademark, form_dict.get("volume"), form_dict.get("volume_type"))
        existing = _find_existing_parfum_card(
            user_id=current_user.id,
            key=key,
        )

        if existing:
            raise Exception(
                f"У вас уже есть карточка парфюма с товарным знаком '{key[0]}' "
                f"и объёмом {form_dict.get('volume')} {key[2]} (ID {existing.card_id}). "
                f"Удалите существующую карточку или измените товарный знак, объём либо единицу объёма в текущей."
            )
        return

    if category in (settings.Cosmetics.CATEGORY_PROCESS, settings.Toys.CATEGORY_PROCESS):
        query = (
            db.session.query(model)
            .join(ProductCard, ProductCard.id == model.card_id)
            .filter(
                ProductCard.user_id == current_user.id,
                ProductCard.category == category,
                ProductCard.status != ModerationStatus.REJECTED,
            )
        )
        if subcategory and hasattr(model, "subcategory"):
            query = query.filter(model.subcategory == subcategory)

        def _form_cmp_value(field: str) -> str:
            if field == "trademark":
                return _norm(normalize_trademark_placeholder(form_dict.get(field)))
            if field == "model_article":
                value = normalize_article_placeholder(form_dict.get(field))
                return _norm("отсутствует" if form_dict.get("no_model_article") or not value else value)
            if field == "for_children":
                return "1" if form_dict.get(field) == "yes" else "0"
            if field in ("sl_date_from", "sl_date_to"):
                return _norm(form_dict.get(field))
            return _norm(form_dict.get(field))

        def _db_cmp_value(existing_item, field: str) -> str:
            value = getattr(existing_item, field, None)
            if field == "for_children":
                return "1" if value else "0"
            if field in ("sl_date_from", "sl_date_to") and value:
                return value.strftime("%d.%m.%Y")
            return _norm(value)

        for existing in query.all():
            if all(
                _db_cmp_value(existing, field) == _form_cmp_value(field)
                for field in fields_to_lock
                if field != "subcategory"
            ):
                title = cfg.get("title", category)
                raise Exception(
                    f"У вас уже есть такая карточка в категории '{title}' "
                    f"(ID {existing.card_id}). Новая карточка не создана."
                )
        return

    # =========================
    # ОСТАЛЬНЫЕ: article + совпадение полей
    # =========================
    article_norm = normalize_article_for_category(category, form_dict)
    color_norm = normalize_color_for_category(form_dict)
    key_value = _norm(article_norm)
    if not key_value:
        return

    q = (
        db.session.query(model)
        .join(ProductCard, ProductCard.id == model.card_id)
        .filter(
            ProductCard.user_id == current_user.id,
            ProductCard.category == category,
            ProductCard.status != ModerationStatus.REJECTED,
            model.article == article_norm,
        )
    )

    if hasattr(model, "color"):
        q = q.filter(model.color == color_norm)

    if cfg.get("has_subcategory") and hasattr(model, "subcategory"):
        q = q.filter(model.subcategory == subcategory)

    if category == settings.Socks.CATEGORY_PROCESS:
        q = q.filter(model.is_children == (form_dict.get("is_children") == "yes"))

    existing = q.first()
    if not existing:
        return

    diffs = []
    for field in fields_to_lock:
        label = CARD_FIELDS[category][field]

        if field == "is_children":
            form_val = _norm(form_dict.get(field) == "yes")
        elif field == "article":
            form_val = _norm(normalize_article_for_category(category, form_dict))
        else:
            form_val = _norm(form_dict.get(field))

        db_val = _norm(getattr(existing, field, None))

        if db_val != form_val:
            diffs.append((label, db_val, form_val))

    if diffs:
        changed_labels = ", ".join(label for label, _, _ in diffs)
        details = "; ".join(f"{label}: было '{dbv}', стало '{fv}'" for label, dbv, fv in diffs)

        raise Exception(
            f"У вас уже есть карточка с артикулом '{key_value}' и цветом '{color_norm}' в категории '{category}'. "
            f"Менять значения нельзя для полей: {changed_labels}. "
            f"Несовпадения: {details}"
        )


def get_card_entity_for_prefill(card: ProductCard):
    if card.category == "clothes":
        return card.clothes[0] if card.clothes else None
    if card.category == "socks":
        return card.socks[0] if card.socks else None
    if card.category == "shoes":
        return card.shoes[0] if card.shoes else None
    if card.category == "linen":
        return card.linen[0] if card.linen else None
    if card.category == "parfum":
        return card.parfum[0] if card.parfum else None
    if card.category == "cosmetics":
        return card.cosmetics[0] if card.cosmetics else None
    if card.category == "toys":
        return card.toys[0] if card.toys else None
    return None


def _looks_like_processing_company(value: dict[str, Any]) -> bool:
    return any(
        key in value
        for key in (
            "id",
            "external_id",
            "company_id",
            "company_idn",
            "inn",
            "title",
            "name",
            "company_name",
        )
    )


def _find_processing_company_payload(payload: Any) -> dict[str, Any] | None:
    if isinstance(payload, list):
        for item in payload:
            found = _find_processing_company_payload(item)
            if found:
                return found
        return None

    if not isinstance(payload, dict):
        return None

    for key in (
        "company",
        "processing_company",
        "selected_company",
        "selected",
        "item",
        "result",
    ):
        found = _find_processing_company_payload(payload.get(key))
        if found:
            return found

    for key in ("companies", "items", "results", "data"):
        found = _find_processing_company_payload(payload.get(key))
        if found:
            return found

    return payload if _looks_like_processing_company(payload) else None


def _processing_company_value(company: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = company.get(key)
        if value not in (None, ""):
            if isinstance(value, dict):
                value = next(
                    (
                        value.get(nested_key)
                        for nested_key in ("full", "short", "value", "title", "name")
                        if value.get(nested_key) not in (None, "")
                    ),
                    "",
                )
            return str(value).strip()
    return ""


def _processing_company_client_id(card: ProductCard) -> str:
    return f"card-{card.id}"


def _processing_company_chunks(items: list[Any], size: int) -> list[list[Any]]:
    return [items[idx:idx + size] for idx in range(0, len(items), size)]


def _format_processing_company_batch_errors(errors: list[dict[str, Any]]) -> str:
    cards_text = ", ".join(
        f"#{error['card_id']}: {error['message']}"
        for error in errors
    )
    return (
        "Отправка на модерацию не выполнена из-за ошибок назначения компаний "
        f"в карточках: {cards_text}. "
        "Отправьте остальные карточки отдельно, а ошибочные исправьте или попробуйте снова позже."
    )


def _card_processing_country(card: ProductCard) -> str:
    entity = get_card_entity_for_prefill(card)
    return (getattr(entity, "country", "") or "").strip()


def clear_card_processing_company(card: ProductCard) -> None:
    card.processing_info = ""
    card.processing_company_external_id = ""
    card.processing_company_title = ""
    card.processing_company_inn = ""
    card.processing_company_origin = ""
    card.processing_company_category = ""
    card.processing_company_payload = None
    card.processing_company_assigned_at = None


def copy_card_processing_company(
    target: ProductCard,
    source: ProductCard,
    *,
    assigned_at: datetime | None = None,
) -> dict[str, Any]:
    inherited_at = assigned_at or datetime.now()
    target.processing_info = (source.processing_info or source.processing_company_label or "")[:100]
    target.processing_company_external_id = source.processing_company_external_id or ""
    target.processing_company_title = source.processing_company_title or ""
    target.processing_company_inn = source.processing_company_inn or ""
    target.processing_company_origin = source.processing_company_origin or ""
    target.processing_company_category = source.processing_company_category or ""
    target.processing_company_payload = {
        "inherited_from_card_id": source.id,
        "inherited_at": inherited_at.isoformat(),
        "source_payload": deepcopy(source.processing_company_payload),
    }
    target.processing_company_assigned_at = inherited_at

    return {
        "source_card_id": source.id,
        "label": target.processing_company_label or target.processing_info,
    }


def find_existing_processing_company_card(
    card: ProductCard,
    *,
    processing_request,
) -> ProductCard | None:
    if not card.user_id:
        return None

    return (
        db.session.query(ProductCard)
        .filter(
            ProductCard.id != card.id,
            ProductCard.user_id == card.user_id,
            ProductCard.status != ModerationStatus.REJECTED,
            ProductCard.processing_company_origin == processing_request.origin,
            ProductCard.processing_company_category == processing_request.category,
            (
                (ProductCard.processing_company_inn != "")
                | (ProductCard.processing_company_external_id != "")
                | (ProductCard.processing_company_title != "")
            ),
        )
        .order_by(
            ProductCard.processing_company_assigned_at.asc(),
            ProductCard.created_at.asc(),
            ProductCard.id.asc(),
        )
        .first()
    )


def _save_card_processing_company(
    card: ProductCard,
    *,
    processing_request,
    response_payload: dict[str, Any],
    assigned_at: datetime | None = None,
) -> dict[str, Any]:
    company = _find_processing_company_payload(response_payload)
    if not company:
        raise ValueError(f"Компания обработки не найдена для карточки {card.id}")

    external_id = _processing_company_value(company, "id", "external_id", "company_id")
    title = _processing_company_value(company, "title", "name", "company_name")
    inn = _processing_company_value(company, "inn", "company_idn")

    if not any((external_id, title, inn)):
        raise ValueError(f"У компании обработки нет идентификатора для карточки {card.id}")

    label = " ".join(part for part in (inn, title) if part)
    card.processing_info = (label or title or external_id)[:100]
    card.processing_company_external_id = external_id[:100]
    card.processing_company_title = title[:255]
    card.processing_company_inn = inn[:20]
    card.processing_company_origin = processing_request.origin[:20]
    card.processing_company_category = processing_request.category[:50]
    card.processing_company_payload = {
        "request": processing_request.as_payload(),
        "response": response_payload,
        "company": company,
    }
    card.processing_company_assigned_at = assigned_at or datetime.now()

    return {
        "request": processing_request.as_payload(),
        "company": company,
        "label": card.processing_company_label or card.processing_info,
    }


def assign_tezaurus_processing_company(
    card: ProductCard,
    *,
    client: ProcessingCompaniesClient | None = None,
    assigned_at: datetime | None = None,
) -> dict[str, Any]:
    country = _card_processing_country(card)
    if not country:
        raise ValueError(f"Не указана страна для карточки {card.id}")

    client = client or ProcessingCompaniesClient()
    processing_request = client.build_request(category=card.category, country=country)
    response_payload = client.select(
        category=processing_request.category,
        origin=processing_request.origin,
    )
    return _save_card_processing_company(
        card,
        processing_request=processing_request,
        response_payload=response_payload,
        assigned_at=assigned_at,
    )


def assign_tezaurus_processing_companies(
    cards: list[ProductCard],
    *,
    client: ProcessingCompaniesClient | None = None,
    assigned_at: datetime | None = None,
) -> dict[int, dict[str, Any]]:
    if not cards:
        return {}

    client = client or ProcessingCompaniesClient()
    contexts_by_scope: dict[tuple[int, str, str], list[tuple[ProductCard, str, Any]]] = {}
    errors: list[dict[str, Any]] = []
    for card in cards:
        country = _card_processing_country(card)
        if not country:
            errors.append({
                "card_id": card.id,
                "message": "не указана страна",
            })
            continue

        try:
            processing_request = client.build_request(category=card.category, country=country)
        except ValueError as exc:
            errors.append({
                "card_id": card.id,
                "message": str(exc),
            })
            continue

        context = (card, _processing_company_client_id(card), processing_request)
        scope_key = (card.user_id, processing_request.category, processing_request.origin)
        contexts_by_scope.setdefault(scope_key, []).append(context)

    if errors:
        raise ValueError(_format_processing_company_batch_errors(errors))

    assignments: dict[int, dict[str, Any]] = {}
    representative_contexts = []
    inherited_by_representative: dict[int, list[ProductCard]] = {}

    for scope_contexts in contexts_by_scope.values():
        first_card, _first_client_id, first_request = scope_contexts[0]
        source_card = find_existing_processing_company_card(
            first_card,
            processing_request=first_request,
        )

        if source_card:
            for card, _client_id, _processing_request in scope_contexts:
                assignments[card.id] = copy_card_processing_company(
                    target=card,
                    source=source_card,
                    assigned_at=assigned_at,
                )
            continue

        representative_contexts.append(scope_contexts[0])
        inherited_by_representative[first_card.id] = [
            card for card, _client_id, _processing_request in scope_contexts[1:]
        ]

    response_contexts = []
    for chunk in _processing_company_chunks(representative_contexts, PROCESSING_COMPANIES_BATCH_LIMIT):
        batch_items = [
            processing_request.as_batch_payload(client_id)
            for _card, client_id, processing_request in chunk
        ]
        batch_payload = client.select_batch(batch_items)
        response_items = batch_payload.get("items")
        if not isinstance(response_items, list):
            raise ValueError("Локальный подбор вернул некорректный ответ без items")

        response_by_client_id = {
            str(item.get("client_id")): item
            for item in response_items
            if isinstance(item, dict) and item.get("client_id")
        }

        for card, client_id, processing_request in chunk:
            item_payload = response_by_client_id.get(client_id)
            if not item_payload:
                errors.append({
                    "card_id": card.id,
                    "message": "локальный подбор не вернул карточку",
                })
                continue

            if item_payload.get("ok") is False or item_payload.get("matched") is not True:
                message = item_payload.get("message") or "компания не назначена"
                status_code = item_payload.get("status_code")
                status_text = f" ({status_code})" if status_code else ""
                errors.append({
                    "card_id": card.id,
                    "message": f"{message}{status_text}",
                })
                continue

            if not _find_processing_company_payload(item_payload):
                errors.append({
                    "card_id": card.id,
                    "message": "локальный подбор не нашёл компанию",
                })
                continue

            response_contexts.append((card, processing_request, item_payload))

    if errors:
        raise ValueError(_format_processing_company_batch_errors(errors))

    for card, processing_request, item_payload in response_contexts:
        assignments[card.id] = _save_card_processing_company(
            card,
            processing_request=processing_request,
            response_payload=item_payload,
            assigned_at=assigned_at,
        )
        for inherited_card in inherited_by_representative.get(card.id, []):
            assignments[inherited_card.id] = copy_card_processing_company(
                target=inherited_card,
                source=card,
                assigned_at=assigned_at,
            )

    return assignments


def build_size_keys_for_incoming(category: str, sizes_quantities: list, subcategory: str | None = None) -> set:
    keys = set()

    if category == settings.Clothes.CATEGORY_PROCESS:
        for size, qty, size_type_raw in sizes_quantities:
            keys.add((size, get_clothes_size_type(size, size_type_raw, subcategory=subcategory)))

    elif category == settings.Socks.CATEGORY_PROCESS:
        for size, qty, size_type_raw in sizes_quantities:
            eff_type = get_socks_size_type(size, size_type_raw)
            keys.add((size, eff_type))

    elif category == settings.Shoes.CATEGORY_PROCESS:
        for size, qty in sizes_quantities:
            keys.add(size)

    elif category == settings.Linen.CATEGORY_PROCESS:
        if any(len(item) == 5 for item in sizes_quantities or []):
            return keys
        for size, unit, qty in sizes_quantities:
            keys.add((size, unit))

    return keys


def _card_merge_main_entity(card: ProductCard):
    cfg = CATEGORIES_COMMON.get(card.category)
    if not cfg:
        return None
    items = getattr(card, cfg["rel_name"], None) or []
    return items[0] if items else None


def _card_merge_key(card: ProductCard) -> tuple | None:
    if card.category not in WEAR_CARD_CATEGORIES:
        return None

    main = _card_merge_main_entity(card)
    if not main:
        return None
    if card.category == settings.Linen.CATEGORY_PROCESS and getattr(main, "set_items", None):
        return None

    article = normalize_article_for_category(card.category, {"article": getattr(main, "article", "")})
    color = (getattr(main, "color", "") or "").strip()
    key = [card.category, article, color]

    if card.category == settings.Clothes.CATEGORY_PROCESS:
        key.append(getattr(main, "subcategory", None) or ClothesSubcategories.common.value)
        key.append(bool(main.is_children))
    elif card.category == settings.Socks.CATEGORY_PROCESS:
        key.append(bool(main.is_children))

    return tuple(key)


def find_approved_wear_card_for_size_extension(card: ProductCard) -> ProductCard | None:
    key = _card_merge_key(card)
    if not key:
        return None

    cfg = CATEGORIES_COMMON.get(card.category)
    if not cfg:
        return None

    model = cfg["model"]
    main = _card_merge_main_entity(card)
    if not main:
        return None

    q = (
        db.session.query(ProductCard)
        .join(model, ProductCard.id == model.card_id)
        .filter(
            ProductCard.id != card.id,
            ProductCard.user_id == card.user_id,
            ProductCard.category == card.category,
            ProductCard.status == ModerationStatus.APPROVED,
            model.article == getattr(main, "article", None),
        )
        .order_by(ProductCard.created_at.asc(), ProductCard.id.asc())
    )

    if hasattr(model, "color"):
        q = q.filter(model.color == getattr(main, "color", None))

    if cfg.get("has_subcategory") and hasattr(model, "subcategory"):
        q = q.filter(model.subcategory == getattr(main, "subcategory", None))

    if card.category in (settings.Clothes.CATEGORY_PROCESS, settings.Socks.CATEGORY_PROCESS):
        q = q.filter(model.is_children == main.is_children)

    return q.first()


def _card_merge_size_key(category: str, sq):
    if category in (settings.Clothes.CATEGORY_PROCESS, settings.Socks.CATEGORY_PROCESS):
        return sq.size, sq.size_type
    if category == settings.Shoes.CATEGORY_PROCESS:
        return sq.size
    if category == settings.Linen.CATEGORY_PROCESS:
        return sq.size, sq.unit
    return None


def _card_merge_clone_size(category: str, sq):
    if category == settings.Clothes.CATEGORY_PROCESS:
        return ClothesQuantitySize(size=sq.size, quantity=sq.quantity, size_type=sq.size_type, weight_grams=sq.weight_grams)
    if category == settings.Socks.CATEGORY_PROCESS:
        return SocksQuantitySize(size=sq.size, quantity=sq.quantity, size_type=sq.size_type, weight_grams=sq.weight_grams)
    if category == settings.Shoes.CATEGORY_PROCESS:
        return ShoeQuantitySize(size=sq.size, quantity=sq.quantity, weight_grams=sq.weight_grams)
    if category == settings.Linen.CATEGORY_PROCESS:
        return LinenQuantitySize(size=sq.size, unit=sq.unit, quantity=sq.quantity, weight_grams=sq.weight_grams)
    return None


def _card_merge_copy_rd_if_base_empty(base_main, source_main) -> bool:
    if not base_main or not source_main:
        return False

    if getattr(base_main, "rd_date", None) or not getattr(source_main, "rd_date", None):
        return False

    for field in ("rd_type", "rd_name", "rd_date", "rd_date_to"):
        setattr(base_main, field, getattr(source_main, field, None))
    return True


def merge_selected_created_wear_cards(cards: list[ProductCard]) -> dict:
    """
    Объединяет выбранные CREATED-карточки вещевых категорий перед отправкой.

    Группировка:
      - clothes: category + article + color + subcategory
      - shoes/linen/socks: category + article + color

    Возвращает статистику и список карточек, которые остаются после merge.
    """
    groups: dict[tuple, list[ProductCard]] = {}
    passthrough: list[ProductCard] = []

    for card in cards:
        if card.status != ModerationStatus.CREATED:
            passthrough.append(card)
            continue

        key = _card_merge_key(card)
        if not key:
            passthrough.append(card)
            continue

        groups.setdefault(key, []).append(card)

    kept_cards: list[ProductCard] = list(passthrough)
    merged_cards = 0
    moved_sizes = 0
    skipped_sizes = 0
    copied_rd = 0
    deleted_card_ids: list[int] = []

    for group_cards in groups.values():
        if len(group_cards) == 1:
            kept_cards.append(group_cards[0])
            continue

        group_cards.sort(key=lambda c: (c.created_at or datetime.min, c.id))
        base = group_cards[0]
        base_main = _card_merge_main_entity(base)
        if not base_main:
            kept_cards.append(base)
            continue

        base_size_keys = {
            _card_merge_size_key(base.category, sq)
            for sq in (base_main.sizes_quantities or [])
        }
        base_size_keys.discard(None)

        for duplicate in group_cards[1:]:
            dup_main = _card_merge_main_entity(duplicate)
            if not dup_main:
                kept_cards.append(duplicate)
                continue

            if _card_merge_copy_rd_if_base_empty(base_main, dup_main):
                copied_rd += 1

            for sq in list(dup_main.sizes_quantities or []):
                size_key = _card_merge_size_key(duplicate.category, sq)
                if size_key in base_size_keys:
                    skipped_sizes += 1
                    continue

                cloned_sq = _card_merge_clone_size(duplicate.category, sq)
                if not cloned_sq:
                    skipped_sizes += 1
                    continue

                base_main.sizes_quantities.append(cloned_sq)
                base_size_keys.add(size_key)
                moved_sizes += 1

            db.session.delete(duplicate)
            deleted_card_ids.append(duplicate.id)
            merged_cards += 1

        kept_cards.append(base)

    return {
        "cards": kept_cards,
        "merged_cards": merged_cards,
        "moved_sizes": moved_sizes,
        "skipped_sizes": skipped_sizes,
        "copied_rd": copied_rd,
        "deleted_card_ids": deleted_card_ids,
    }


def assert_frozen_fields_unchanged(card: ProductCard, form_data):
    category = card.category

    if category == settings.Parfum.CATEGORY_PROCESS:
        parfum = card.parfum[0]
        incoming_key = _parfum_card_key(
            form_data.get("trademark"), form_data.get("volume"), form_data.get("volume_type")
        )
        current_key = _parfum_card_key(parfum.trademark, parfum.volume, parfum.volume_type)

        if incoming_key != current_key:
            existing = _find_existing_parfum_card(
                user_id=card.user_id, key=incoming_key, exclude_card_id=card.id
            )
            if existing:
                raise ValueError(
                    f"У вас уже есть карточка парфюма с товарным знаком '{incoming_key[0]}' "
                    f"и объёмом {form_data.get('volume')} {incoming_key[2]} (ID {existing.card_id})."
                )

        # цвета у парфюма нет — пропускаем
        # sizes у парфюма нет — пропускаем
        return

    if category in (settings.Cosmetics.CATEGORY_PROCESS, settings.Toys.CATEGORY_PROCESS):
        if not get_card_entity_for_prefill(card):
            raise ValueError("Не удалось прочитать данные карточки для сравнения.")
        return

    # не парфюм:
    entity = get_card_entity_for_prefill(card)
    if not entity:
        raise ValueError("Не удалось прочитать данные карточки для сравнения.")

    if category == settings.Socks.CATEGORY_PROCESS:
        if entity.is_children != (form_data.get("is_children") == "yes"):
            raise ValueError("Нельзя менять признак детского товара в карточке на уточнении.")

    incoming_article_norm = normalize_article_for_category(category, form_data)

    incoming_color = (form_data.get("color") or "").strip()
    db_color = (entity.color or "").strip()
    if incoming_color != db_color:
        raise ValueError("Нельзя менять цвет (карточка на уточнении).")

    # sizes: сравниваем набор ключей (как ты уже делаешь через collect_existing_size_keys)
    incoming_sq = parse_sizes_for_category(category=category, form_data_raw=form_data,
                                           subcategory=getattr(entity, "subcategory", None))
    current_keys = set()
    if category == settings.Clothes.CATEGORY_PROCESS:
        for c in card.clothes:
            for sq in c.sizes_quantities:
                current_keys.add((sq.size, sq.size_type))
    elif category == settings.Socks.CATEGORY_PROCESS:
        for s in card.socks:
            for sq in s.sizes_quantities:
                current_keys.add((sq.size, sq.size_type))
    elif category == settings.Shoes.CATEGORY_PROCESS:
        for sh in card.shoes:
            for sq in sh.sizes_quantities:
                current_keys.add(sq.size)
    elif category == settings.Linen.CATEGORY_PROCESS:
        for l in card.linen:
            for sq in l.sizes_quantities:
                current_keys.add((sq.size, sq.unit))

    incoming_keys = build_size_keys_for_incoming(
        category,
        incoming_sq,
        subcategory=getattr(entity, "subcategory", None),
    )

    if not (incoming_keys <= current_keys):
        raise ValueError("Нельзя добавлять новые размеры")

    cfg = CATEGORIES_COMMON[category]
    model = cfg["model"]

    q = (
        db.session.query(model)
        .join(ProductCard, ProductCard.id == model.card_id)
        .filter(
            ProductCard.id != card.id,
            ProductCard.user_id == card.user_id,
            ProductCard.category == category,
            ProductCard.status != ModerationStatus.REJECTED,
            model.article == incoming_article_norm,
        )
    )

    if hasattr(model, "color"):
        q = q.filter(model.color == db_color)

    if cfg.get("has_subcategory") and hasattr(model, "subcategory"):
        q = q.filter(model.subcategory == getattr(entity, "subcategory", None))

    if category == settings.Socks.CATEGORY_PROCESS:
        q = q.filter(model.is_children == entity.is_children)

    existing_items = q.all()
    if not existing_items:
        return

    def _norm(v):
        return ("" if v is None else str(v)).strip()

    for existing in existing_items:
        diffs = []
        for field, label in CARD_FIELDS[category].items():
            if field == "is_children":
                form_val = _norm(form_data.get(field) == "yes")
            elif field == "article":
                form_val = _norm(incoming_article_norm)
            elif field == "color":
                form_val = _norm(db_color)
            elif field == "subcategory":
                form_val = _norm(getattr(entity, "subcategory", None))
            else:
                form_val = _norm(form_data.get(field))

            db_val = _norm(getattr(existing, field, None))
            if db_val != form_val:
                diffs.append((label, db_val, form_val))

        if diffs:
            details = "; ".join(f"{label}: было '{dbv}', стало '{fv}'" for label, dbv, fv in diffs)
            raise ValueError(
                f"У вас уже есть карточка с артикулом '{incoming_article_norm}' и цветом '{db_color}' "
                f"(ID {existing.card_id}). Поля товара должны совпадать. Несовпадения: {details}"
            )

    existing_keys, existing_card_ids = collect_existing_size_keys(
        user_id=card.user_id,
        category=category,
        subcategory=getattr(entity, "subcategory", None),
        article=incoming_article_norm,
        color=db_color,
        exclude_card_id=card.id,
        is_children=getattr(entity, "is_children", None),
    )
    duplicates = incoming_keys & existing_keys
    if duplicates:
        ids_str = ", ".join(str(cid) for cid in sorted(existing_card_ids))
        raise ValueError(
            f"Для артикула '{incoming_article_norm}' и цвета '{db_color}' уже есть такие размеры "
            f"в карточках ID: {ids_str}."
        )


FROZEN_FIELDS = {
    "default": {"color", "size", "size_type", "quantity", "sizeX", "sizeY", "sizeUnit"},
    "parfum": set(),
    "single_unit": set(),
}


def update_card_allowed_fields(card: ProductCard, form_dict: dict, form_data):
    category = card.category

    # берём объект категории (первая запись)
    entity = get_card_entity_for_prefill(card)
    if not entity:
        raise ValueError("Нет данных категории в карточке")

    frozen = (
        FROZEN_FIELDS["single_unit"]
        if category in (settings.Parfum.CATEGORY_PROCESS, settings.Cosmetics.CATEGORY_PROCESS, settings.Toys.CATEGORY_PROCESS)
        else FROZEN_FIELDS["default"]
    )

    # разрешённые поля = CARD_FIELDS[category] - frozen(по смыслу)
    for field in CARD_FIELDS[category].keys():
        if field in frozen:
            continue
        if field == "is_children":
            entity.is_children = form_dict.get(field) == "yes"
            continue
        if hasattr(entity, field) and field in form_dict:
            if field == "article":
                setattr(entity, field, normalize_article_for_category(category, form_dict))
            elif field == "model_article":
                value = normalize_article_placeholder(form_dict.get(field))
                setattr(entity, field, "отсутствует" if form_dict.get("no_model_article") or not value else value)
            elif field == "trademark":
                if category in (settings.Cosmetics.CATEGORY_PROCESS, settings.Toys.CATEGORY_PROCESS):
                    setattr(entity, field, normalize_trademark_placeholder(form_dict.get(field)))
                else:
                    setattr(entity, field, process_input_str(form_dict[field] or ""))
            elif field == "for_children":
                setattr(entity, field, form_dict.get(field) == "yes")
            elif field in ("nominal_quantity", "blade_count", "service_life"):
                setattr(entity, field, _parse_optional_int(form_dict.get(field)))
            elif field in ("sl_date_from", "sl_date_to"):
                setattr(entity, field, _parse_optional_ru_date(form_dict.get(field)))
            else:
                setattr(entity, field, form_dict[field])

    if hasattr(entity, "rd_type"):
        entity.rd_type = (form_dict.get("rd_type") or "").strip() or None
    if hasattr(entity, "rd_name"):
        entity.rd_name = (form_dict.get("rd_name") or "").replace("№", "").strip() or None

        # даты берём распарсенные (которые положила validate_rd_block)
    if hasattr(entity, "rd_date"):
        entity.rd_date = form_dict.get("_rd_date_obj")
    if hasattr(entity, "rd_date_to"):
        entity.rd_date_to = form_dict.get("_rd_date_to_obj")


def get_card_allowed_field_changes(card: ProductCard, form_dict: dict) -> list[str]:
    category = card.category
    entity = get_card_entity_for_prefill(card)
    if not entity:
        return []

    frozen = (
        FROZEN_FIELDS["single_unit"]
        if category in (settings.Parfum.CATEGORY_PROCESS, settings.Cosmetics.CATEGORY_PROCESS, settings.Toys.CATEGORY_PROCESS)
        else FROZEN_FIELDS["default"]
    )
    changes: list[str] = []

    def _norm(value):
        if value is None:
            return ""
        if isinstance(value, str):
            return value.strip()
        if hasattr(value, "strftime"):
            return value.strftime("%d.%m.%Y")
        return value

    for field, label in CARD_FIELDS[category].items():
        if field in frozen or not hasattr(entity, field) or (field not in form_dict and field != "is_children"):
            continue
        if field == "is_children":
            form_value = form_dict.get(field) == "yes"
        elif field == "for_children":
            form_value = form_dict.get(field) == "yes"
        elif field == "model_article":
            value = normalize_article_placeholder(form_dict.get(field))
            form_value = "отсутствует" if form_dict.get("no_model_article") or not value else value
        elif field in ("sl_date_from", "sl_date_to"):
            form_value = form_dict.get(field)
        else:
            form_value = form_dict.get(field)
        if _norm(getattr(entity, field, None)) != _norm(form_value):
            changes.append(label)

    rd_changed = False
    if hasattr(entity, "rd_type"):
        rd_changed = rd_changed or _norm(entity.rd_type) != _norm(form_dict.get("rd_type"))
    if hasattr(entity, "rd_name"):
        rd_name = (form_dict.get("rd_name") or "").replace("№", "").strip()
        rd_changed = rd_changed or _norm(entity.rd_name) != rd_name
    if hasattr(entity, "rd_date"):
        rd_changed = rd_changed or getattr(entity, "rd_date", None) != form_dict.get("_rd_date_obj")
    if hasattr(entity, "rd_date_to"):
        rd_changed = rd_changed or getattr(entity, "rd_date_to", None) != form_dict.get("_rd_date_to_obj")
    if rd_changed:
        changes.append("РД")

    return changes


def json_response(message: str, status: str = "success", code: int = 200, **extra):
    payload = {"status": status, "message": message, **extra}
    resp = jsonify(payload)
    resp.status_code = code
    return resp


def card_has_rd(card: ProductCard) -> bool:
    cat = card.category

    def _has_rd_on_item(it) -> bool:
        # return any(
        #     getattr(it, "rd_date", None) and
        #     getattr(it, "rd_type", None) and
        #     getattr(it, "rd_name", None)
        #     for it in (card.clothes or [])
        # )
        return bool(getattr(it, "rd_date", None))

    if cat == "shoes":
        return any(_has_rd_on_item(it) for it in (card.shoes or []))
    if cat == "clothes":
        return any(_has_rd_on_item(it) for it in (card.clothes or []))
    if cat == "socks":
        return any(_has_rd_on_item(it) for it in (card.socks or []))
    if cat == "linen":
        return any(_has_rd_on_item(it) for it in (card.linen or []))
    if cat == "parfum":
        return any(_has_rd_on_item(it) for it in (card.parfum or []))
    if cat == "cosmetics":
        return any(_has_rd_on_item(it) for it in (card.cosmetics or []))
    if cat == "toys":
        return any(_has_rd_on_item(it) for it in (card.toys or []))

    return False


def profile_db_verbose(name=None, max_sql=100):
    def dec(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            q = []
            sql_time = 0.0

            def before(conn, cursor, statement, parameters, context, executemany):
                context._t0 = time.perf_counter()

            def after(conn, cursor, statement, parameters, context, executemany):
                nonlocal sql_time
                sql_time += (time.perf_counter() - context._t0)
                if len(q) < max_sql:
                    q.append(statement.strip().replace("\n", " ")[:220])

            event.listen(db.engine, "before_cursor_execute", before)
            event.listen(db.engine, "after_cursor_execute", after)

            t0 = time.perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                total = time.perf_counter() - t0
                event.remove(db.engine, "before_cursor_execute", before)
                event.remove(db.engine, "after_cursor_execute", after)

                msg = (f"[PROFILE] {name or fn.__name__} total={total * 1000:.1f}ms "
                       f"sql={sql_time * 1000:.1f}ms ({len(q)}+ queries) "
                       f"python={(total - sql_time) * 1000:.1f}ms")

                logger.info(msg)
                for i, s in enumerate(q, 1):
                    logger.info(f"  [SQL {i}] {s}")

        return wrapper

    return dec
