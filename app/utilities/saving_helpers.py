"""Helpers for merging duplicate order positions during save flows."""

from __future__ import annotations

import re
from typing import Any

from config import settings
from utilities.socks_children import CHILDREN_AGE_SIZES, validate_socks_age
from utilities.exceptions import SizeTypeException

NO_TRADEMARK_VALUE = 'без товарного знака'
NO_ARTICLE_VALUE = 'отсутствует'
NO_TRADEMARK_PLACEHOLDERS = {'БЕЗ ТОВАРНОГО ЗНАКА', 'БЕЗ БРЕНДА', 'НЕТ'}
NO_ARTICLE_PLACEHOLDERS = {'БЕЗ АРТИКУЛА', 'НЕТ АРТИКУЛА', 'БЕЗ БРЕНДА', 'ОТСУТСТВУЕТ', 'НЕТ'}
LEGACY_LENGTH_WIDTH_SIZE_TYPE = 'ДЛИНА*ШИРИНА'
NO_ROST_CLOTHES_SUBCATEGORIES = {'gloves', 'hats', 'shawls'}
PARFUM_TRADEMARK_REQUIRED_ERROR = (
    'Для парфюма необходимо указать товарный знак. '
    'Значения вроде "нет", "без знака", "без товарного знака", '
    '"парфюмерная вода", "духи", "туалетная вода", "мл", "парфюм" не принимаются.'
)
PARFUM_NO_TRADEMARK_EXACT_VALUES = {
    'б з',
    'б тз',
    'без бренда',
    'без знака',
    'без марки',
    'без товарного знака',
    'без товарный знак',
    'без тз',
    'без тм',
    'нет',
    'нет бренда',
    'нет знака',
    'нет марки',
    'нет товарного знака',
    'нет товарный знак',
    'нет тз',
    'нет тм',
    'нету',
    'nan',
    'no brand',
    'null',
    'none',
    'отсутствует',
    'отсутствует бренд',
    'отсутствует знак',
    'отсутствует товарного знака',
    'отсутствует товарный знак',
    'отсутствует тз',
    'духи',
    'мл',
    'парфюм',
    'парфюмерная вода',
    'туалетная вода',
    'undefined',
}
PARFUM_FORBIDDEN_TRADEMARK_TOKEN_SETS = (
    {'парфюмерная', 'вода'},
    {'туалетная', 'вода'},
    {'духи'},
    {'мл'},
    {'парфюм'},
)
PARFUM_NO_TRADEMARK_NEGATION_TOKENS = {
    'без',
    'нет',
    'нету',
    'no',
    'none',
    'отсутствие',
    'отсутствует',
    'отсутствуют',
}
PARFUM_NO_TRADEMARK_DESCRIPTOR_TOKENS = {
    'бренд',
    'бренда',
    'знак',
    'знака',
    'марка',
    'марки',
    'товарного',
    'товарный',
    'тз',
    'тм',
}


def process_input_str(value: str | None) -> str:
    """Normalize free-form text fields before they are stored or compared."""
    if value is None:
        return ""
    return value.replace("\"", '').replace("\'", '').replace(":", '').replace("?", '').strip()


def normalize_trademark_placeholder(value: str) -> str:
    """Replace placeholder-only trademark values with the canonical fallback."""
    cleaned = process_input_str(value or "")
    if not cleaned:
        return cleaned

    if cleaned.upper() in NO_TRADEMARK_PLACEHOLDERS:
        return NO_TRADEMARK_VALUE

    compact = cleaned.replace(' ', '')
    if compact and len(set(compact)) == 1 and not compact[0].isalnum():
        return NO_TRADEMARK_VALUE

    return cleaned


def _normalize_parfum_trademark_key(value: str | None) -> str:
    cleaned = process_input_str(value or "").lower().replace("ё", "е")
    cleaned = re.sub(r'[^0-9a-zа-я]+', ' ', cleaned)
    return re.sub(r'\s+', ' ', cleaned).strip()


def is_missing_parfum_trademark(value: str | None) -> bool:
    normalized = _normalize_parfum_trademark_key(value)
    if not normalized:
        return True

    if not any(ch.isalnum() for ch in normalized):
        return True

    if normalized in PARFUM_NO_TRADEMARK_EXACT_VALUES:
        return True

    tokens = set(normalized.split())
    if any(forbidden_tokens <= tokens for forbidden_tokens in PARFUM_FORBIDDEN_TRADEMARK_TOKEN_SETS):
        return True

    if tokens and tokens <= PARFUM_NO_TRADEMARK_NEGATION_TOKENS:
        return True

    return bool(
        tokens & PARFUM_NO_TRADEMARK_NEGATION_TOKENS
        and tokens & PARFUM_NO_TRADEMARK_DESCRIPTOR_TOKENS
    )


def validate_parfum_trademark(value: str | None) -> str:
    trademark = process_input_str(value)
    if is_missing_parfum_trademark(trademark):
        raise ValueError(PARFUM_TRADEMARK_REQUIRED_ERROR)
    return trademark


def normalize_placeholder_value(value: Any, placeholders: set[str], replacement: str) -> Any:
    normalized = normalize_key_value(value)
    if isinstance(normalized, str) and normalized.upper() in placeholders:
        return replacement
    return normalized


def normalize_article_placeholder(value: str | None) -> str:
    return normalize_placeholder_value(process_input_str(value), NO_ARTICLE_PLACEHOLDERS, NO_ARTICLE_VALUE)


def is_length_width_size_type(size_type: str | None) -> bool:
    return str(size_type or '').strip() in {settings.Clothes.LENGTH_WIDTH_SIZE_TYPE, LEGACY_LENGTH_WIDTH_SIZE_TYPE}


def validate_gloves_size(size: str, size_type: str, subcategory: str | None) -> bool:
    """Validate numeric glove sizes; return whether this rule handled the size."""
    palm_type = settings.Clothes.PALM_CIRCUMFERENCE_SIZE_TYPE
    if size_type == palm_type and subcategory != 'gloves':
        raise SizeTypeException("Тип размера 'ОБХВАТ ЛАДОНИ' доступен только для перчаток.")
    if subcategory != 'gloves' or size_type not in {settings.Clothes.DEFAULT_SIZE_TYPE, palm_type}:
        return False
    minimum, maximum = (8, 30) if size_type == palm_type else (0, 12)
    if not re.fullmatch(r'[0-9]+', size or '') or not minimum <= float(size.replace(',', '.')) <= maximum:
        raise SizeTypeException(
            f"Размер '{size}' для типа '{size_type}' должен быть целым числом от {minimum} до {maximum} без единиц измерения."
        )
    return True


def normalize_length_width_size_type(size_type: str | None) -> str:
    normalized_type = str(size_type or '').strip()
    if is_length_width_size_type(normalized_type):
        return settings.Clothes.LENGTH_WIDTH_SIZE_TYPE
    return normalized_type


def normalize_length_width_size_value(size: str | None, size_type: str | None) -> str:
    normalized_size = str(size or '').strip()
    if not is_length_width_size_type(size_type):
        return normalized_size

    return (
        normalized_size
        .replace('*', '-')
        .replace('x', '-')
        .replace('X', '-')
        .replace('х', '-')
        .replace('Х', '-')
    )


def is_rost_size_type_disallowed_for_subcategory(subcategory: str | None, size_type: str | None) -> bool:
    return (
        str(subcategory or '').strip() in NO_ROST_CLOTHES_SUBCATEGORIES
        and str(size_type or '').strip() == settings.Clothes.ROST_SIZE_TYPE
    )


def validate_clothes_size_type_for_subcategory(size_type: str | None, subcategory: str | None) -> None:
    if is_rost_size_type_disallowed_for_subcategory(subcategory, size_type):
        raise SizeTypeException(
            f"Тип размера '{settings.Clothes.ROST_SIZE_TYPE}' недоступен для шапок, перчаток и шалей."
        )


def normalize_key_value(value: Any) -> Any:
    """Trim string values before they participate in merge keys."""
    if value is None:
        return ""
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned.lower() in {"none", "null", "undefined"}:
            return ""
        return cleaned
    return value


def normalize_int_key(value: Any) -> int:
    """Convert nullable numeric-like values to an integer key component."""
    if value in (None, ''):
        return 0
    return int(value)


def normalize_float_key(value: Any) -> float:
    """Convert nullable numeric-like values to a float key component."""
    if value in (None, ''):
        return 0.0
    return float(value)


def get_clothes_size_type(size: str, provided_type: str, subcategory: str | None = None) -> str:
    """Validate a clothes size value and map it to the normalized size type."""
    if not provided_type:
        raise SizeTypeException("Тип размера не указан.")

    provided_type = provided_type.strip()
    validate_clothes_size_type_for_subcategory(provided_type, subcategory)
    if validate_gloves_size(size, provided_type, subcategory):
        return provided_type
    length_width_size_type = settings.Clothes.LENGTH_WIDTH_SIZE_TYPE

    if is_length_width_size_type(provided_type):
        normalized_size = (size or '').strip()
        size_match = re.fullmatch(r'(\d+(?:[.,]\d+)?)\s*[-*xх]\s*(\d+(?:[.,]\d+)?)\s+(мм|см)', normalized_size)
        if not size_match:
            raise SizeTypeException(
                f"Размер '{size}' не соответствует типу '{length_width_size_type}'."
            )
        length_value, width_value, unit_value = size_match.groups()
        if unit_value not in {'мм', 'см'}:
            raise SizeTypeException(
                f"Размер '{size}' не соответствует типу '{length_width_size_type}'."
            )
        if float(length_value.replace(',', '.')) <= 0 or float(width_value.replace(',', '.')) <= 0:
            raise SizeTypeException(
                f"Размер '{size}' не соответствует типу '{length_width_size_type}'."
            )
        return length_width_size_type

    valid_keys = settings.Clothes.SIZE_ALL_DICT.keys()
    if provided_type not in valid_keys:
        raise SizeTypeException(f"Неизвестный тип размера: '{provided_type}'.")

    if provided_type == 'РОССИЯ':
        valid_sizes = settings.Clothes.CLOTHES_ST_RUSSIA
        if size not in valid_sizes:
            raise SizeTypeException(
                f"Размер '{size}' не соответствует типу 'РОССИЯ'."
            )
        return settings.Clothes.DEFAULT_SIZE_TYPE

    if provided_type == 'МЕЖДУНАРОДНЫЙ':
        return settings.Clothes.INTERNATIONAL_SIZE_TYPE

    if provided_type == 'ОСОБЫЕ_РАЗМЕРЫ':
        return settings.Clothes.INTERNATIONAL_SIZE_TYPE

    if provided_type == 'РОСТ':
        return settings.Clothes.ROST_SIZE_TYPE

    raise SizeTypeException(f"Не удалось определить size_type для '{provided_type}'.")


def get_socks_size_type(size: str, provided_type: str) -> str:
    """Validate a socks size value and map UI-only size groups to export size types."""
    normalized_size = str(size or '').strip().upper()
    normalized_type = str(provided_type or '').strip()

    if normalized_size == settings.Socks.UNITE_SIZE_VALUE:
        return settings.Socks.INTERNATIONAL_SIZE_TYPE

    if normalized_size == 'ЕДИНЫЙ РАЗМЕР':
        return settings.Socks.DEFAULT_SIZE_TYPE

    if normalized_type == settings.Socks.SPECIAL_SIZE_TYPE:
        return settings.Socks.INTERNATIONAL_SIZE_TYPE

    if normalized_type in CHILDREN_AGE_SIZES:
        validate_socks_age(size, normalized_type)

    if normalized_type in settings.Socks.SIZE_TYPES_ALL:
        return normalized_type

    raise SizeTypeException(f"Неизвестный тип размера носков: '{provided_type}'.")


def build_position_key(item: Any, category: str) -> tuple:
    """Build a stable comparison key for an order position."""
    common = (
        normalize_placeholder_value(item.trademark, NO_TRADEMARK_PLACEHOLDERS, NO_TRADEMARK_VALUE),
        normalize_key_value(item.tnved_code),
        normalize_key_value(item.country),
        normalize_key_value(item.rd_type),
        normalize_key_value(item.rd_name),
        item.rd_date,
        normalize_float_key(item.article_price),
        normalize_int_key(item.tax),
        normalize_key_value(item.type),
        getattr(item, "weight_grams", None) is None,
        normalize_int_key(getattr(item, "fast_order_company_id", None)),
        normalize_key_value(getattr(item, "gtin", None)),
        normalize_key_value(getattr(item, "gtin_company_key", None)),
    )

    match category:
        case settings.Shoes.CATEGORY:
            return common + (
                normalize_placeholder_value(item.article, NO_ARTICLE_PLACEHOLDERS, NO_ARTICLE_VALUE),
                normalize_key_value(item.color),
                normalize_key_value(item.material_top),
                normalize_key_value(item.material_lining),
                normalize_key_value(item.material_bottom),
                normalize_key_value(item.gender),
            )
        case settings.Clothes.CATEGORY:
            return common + (
                normalize_placeholder_value(item.article, NO_ARTICLE_PLACEHOLDERS, NO_ARTICLE_VALUE),
                normalize_key_value(item.color),
                normalize_key_value(item.gender),
                normalize_key_value(item.content),
                normalize_key_value(item.subcategory),
                bool(getattr(item, "is_children", False)),
            )
        case settings.Socks.CATEGORY:
            return common + (
                normalize_placeholder_value(item.article, NO_ARTICLE_PLACEHOLDERS, NO_ARTICLE_VALUE),
                normalize_key_value(item.color),
                normalize_key_value(item.gender),
                normalize_key_value(item.content),
                bool(getattr(item, "is_children", False)),
            )
        case settings.Linen.CATEGORY:
            linen_set_marker = ("regular_linen",)
            if getattr(item, "set_items", None):
                linen_set_marker = (
                    "linen_set",
                    tuple(
                        (
                            normalize_key_value(set_item.position_type),
                            normalize_key_value(set_item.size),
                            normalize_key_value(set_item.unit),
                            normalize_int_key(set_item.quantity),
                        )
                        for set_item in sorted(
                            item.set_items,
                            key=lambda value: (
                                normalize_key_value(value.position_type),
                                normalize_key_value(value.size),
                                normalize_key_value(value.unit),
                            )
                        )
                    ),
                )
            return common + (
                normalize_placeholder_value(item.article, NO_ARTICLE_PLACEHOLDERS, NO_ARTICLE_VALUE),
                normalize_key_value(item.color),
                normalize_key_value(item.customer_age),
                normalize_key_value(item.textile_type),
                normalize_key_value(item.content),
                linen_set_marker,
            )
        case settings.Parfum.CATEGORY:
            return common + (
                normalize_key_value(item.volume_type),
                normalize_key_value(item.volume),
                normalize_key_value(item.package_type),
                normalize_key_value(item.material_package),
            )
        case settings.Cosmetics.CATEGORY:
            return common + (
                normalize_key_value(item.full_name_extra),
                normalize_key_value(item.subcategory),
                normalize_key_value(item.nominal_quantity_type),
                normalize_int_key(item.nominal_quantity),
                normalize_int_key(getattr(item, "blade_count", None)),
                normalize_key_value(getattr(item, "complectation", None)),
                normalize_key_value(getattr(item, "layers_characteristic", None)),
                bool(item.for_children),
                normalize_key_value(item.usage_term_type),
                normalize_key_value(item.content_type),
                normalize_key_value(item.content),
                normalize_int_key(item.service_life),
                item.sl_date_from,
                item.sl_date_to,
            )
        case settings.Toys.CATEGORY:
            return common + (
                normalize_key_value(item.full_name_extra),
                normalize_key_value(item.subcategory),
                normalize_key_value(item.category_code),
                normalize_key_value(item.okpd2_code),
                normalize_key_value(item.okpd2_name),
                normalize_key_value(item.model_article_type),
                normalize_placeholder_value(item.model_article, NO_ARTICLE_PLACEHOLDERS, NO_ARTICLE_VALUE),
                normalize_key_value(getattr(item, "drive_type", None)),
                normalize_key_value(item.material),
                normalize_key_value(item.min_child_age),
                normalize_key_value(item.usage_term_type),
                normalize_key_value(item.content),
                normalize_key_value("мес"),
                normalize_int_key(item.service_life),
                item.sl_date_from,
                item.sl_date_to,
            )
    raise ValueError(f"Unsupported category for merge: {category}")


def build_size_key(size_obj: Any, category: str) -> tuple:
    """Build a stable comparison key for a size row inside one position."""
    match category:
        case settings.Shoes.CATEGORY:
            return (normalize_key_value(size_obj.size),)
        case settings.Clothes.CATEGORY | settings.Socks.CATEGORY:
            return (
                normalize_length_width_size_value(size_obj.size, size_obj.size_type),
                normalize_length_width_size_type(size_obj.size_type),
            )
        case settings.Linen.CATEGORY:
            return (normalize_key_value(size_obj.size), normalize_key_value(getattr(size_obj, "unit", None)))
    raise ValueError(f"Unsupported category for size merge: {category}")


def merge_size_quantities(existing_item: Any, new_item: Any, category: str, old_sq_map: dict | None = None,
                          source_size_pairs: list[tuple[int, object]] | None = None) -> None:
    """Merge size quantities from a new position into an existing one."""
    existing_by_key = {build_size_key(size_obj, category): size_obj for size_obj in existing_item.sizes_quantities}
    source_old_ids = {id(size_obj): old_id for old_id, size_obj in (source_size_pairs or [])}

    for new_size_obj in list(new_item.sizes_quantities):
        key = build_size_key(new_size_obj, category)
        existing_size_obj = existing_by_key.get(key)
        target_size_obj = new_size_obj
        if existing_size_obj is None:
            existing_item.sizes_quantities.append(new_size_obj)
            existing_by_key[key] = new_size_obj
        else:
            existing_size_obj.quantity = normalize_int_key(existing_size_obj.quantity) + normalize_int_key(new_size_obj.quantity)
            target_size_obj = existing_size_obj

        if old_sq_map is not None:
            old_sq_id = source_old_ids.get(id(new_size_obj))
            if old_sq_id is not None:
                old_sq_map[old_sq_id] = target_size_obj


def append_or_merge_position(order_positions: Any, new_item: Any, category: str, old_sq_map: dict | None = None,
                             source_size_pairs: list[tuple[int, object]] | None = None):
    """Append a new position or merge it into an existing matching one."""
    new_key = build_position_key(new_item, category)
    # logger.info(f"merge check category={category} new_key={new_key}")
    for existing_item in order_positions:
        existing_key = build_position_key(existing_item, category)
        # logger.info(f"merge compare category={category} existing_key={existing_key}")
        if existing_key != new_key:
            continue
        existing_sizes = {build_size_key(sq, category): sq for sq in getattr(existing_item, "sizes_quantities", ())}
        incoming_sizes = {build_size_key(sq, category): sq for sq in getattr(new_item, "sizes_quantities", ())}
        metadata = lambda sq: (getattr(sq, "gtin", None) or "", getattr(sq, "gtin_company_key", None) or "")
        if any(metadata(existing_sizes[key]) != metadata(incoming_sizes[key])
               for key in existing_sizes.keys() & incoming_sizes.keys()):
            continue
        existing_gtins = {metadata(sq)[0]: key for key, sq in existing_sizes.items() if metadata(sq)[0]}
        if any(metadata(sq)[0] in existing_gtins and existing_gtins[metadata(sq)[0]] != key
               for key, sq in incoming_sizes.items() if metadata(sq)[0]):
            continue

        if new_item.weight_grams is not None:
            existing_item.weight_grams = (existing_item.weight_grams or 0) + new_item.weight_grams

        if category in (settings.Parfum.CATEGORY, settings.Cosmetics.CATEGORY, settings.Toys.CATEGORY):
            existing_item.quantity = normalize_int_key(existing_item.quantity) + normalize_int_key(new_item.quantity)
            return existing_item

        if category == settings.Linen.CATEGORY and getattr(new_item, "set_items", None):
            existing_kpb_quantity = normalize_int_key(getattr(existing_item, "kpb_quantity", None)) or 1
            new_kpb_quantity = normalize_int_key(getattr(new_item, "kpb_quantity", None)) or 1
            existing_item.kpb_quantity = existing_kpb_quantity + new_kpb_quantity
            return existing_item

        merge_size_quantities(existing_item, new_item, category, old_sq_map=old_sq_map,
                              source_size_pairs=source_size_pairs)
        return existing_item

    order_positions.append(new_item)
    if old_sq_map is not None:
        for old_sq_id, size_obj in (source_size_pairs or []):
            old_sq_map[old_sq_id] = size_obj
    return new_item
