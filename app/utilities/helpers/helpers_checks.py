from utilities.children_gender import children_gender_error
from config import settings
from utilities.clothes_tnved_content import clothes_tnved_content_error
from utilities.exceptions import SizeTypeException
from utilities.socks_children import validate_socks_sizes
from utilities.saving_helpers import validate_gloves_size
from models import Shoe, Linen, Parfum, Socks, Clothes, Cosmetics, Toys
from tezaurus.runtime_catalogs import (
    get_all_countries,
    get_clothes_tnved_codes,
    get_clothes_tnved_genders,
    get_rd_countries,
)
from utilities.categories_data.accessories_data import (
    GLOVES_TNVEDS,
    GLOVES_TYPES,
    HATS_TNVEDS,
    HATS_TYPES,
    SHAWLS_TNVEDS,
    SHAWLS_TYPES,
)
from utilities.categories_data.subcategories_data import ClothesSubcategories
from utilities.categories_data.swimming_accessories_data import SWIMMING_ACCESSORIES_TNVEDS, SWIMMING_ACCESSORIES_TYPES


def rd_name_clean(value) -> str:
    # безопасно чистим "№", даже если None
    return (value or "").replace("№", "").strip()


def _has_rd_fields(item) -> bool:
    return bool(
        (getattr(item, "rd_name", "") or "").strip()
        and (getattr(item, "rd_type", "") or "").strip()
        and getattr(item, "rd_date", None)
    )


def _get_countries_without_rd(item) -> list[str]:
    """
    Ограниченные страны БЕЗ РД — по категории (по классу модели).
    """
    if isinstance(item, Clothes) or isinstance(item, Socks):
        return get_rd_countries(settings.Clothes.CATEGORY_PROCESS)

    if isinstance(item, Shoe):
        return get_rd_countries(settings.Shoes.CATEGORY_PROCESS)

    if isinstance(item, Linen):
        return get_rd_countries(settings.Linen.CATEGORY_PROCESS)

    if isinstance(item, Parfum):
        return get_rd_countries(settings.Parfum.CATEGORY_PROCESS)

    if isinstance(item, Cosmetics):
        from views.main.categories.cosmetics.subcategories import get_subcategory_config
        config = get_subcategory_config(item.subcategory) or {}
        return get_rd_countries(settings.Cosmetics.CATEGORY_PROCESS) or list(config.get("default_countries") or ())

    if isinstance(item, Toys):
        from views.main.categories.toys.subcategories import get_subcategory_config
        config = get_subcategory_config(item.subcategory) or {}
        return get_rd_countries(settings.Toys.CATEGORY_PROCESS) or list(config.get("default_countries") or ())

    # если вдруг неизвестная модель — безопасный дефолт
    return get_all_countries()


def _check_country_by_rd(item) -> str | bool:
    """
    Универсальная проверка страны с учётом РД.

    Возвращает:
      - False, если корректно
      - str, если ошибка
    """
    country_value = (getattr(item, "country", "") or "").upper().strip()

    if not country_value:
        return "Страна не заполнена"

    has_rd = _has_rd_fields(item)

    allowed = get_all_countries() if has_rd else _get_countries_without_rd(item)
    allowed_up = {str(c).upper().strip() for c in allowed}

    if country_value in allowed_up:
        return False

    if has_rd:
        return f"Недопустимая страна: {country_value}. Допустимые страны: {allowed}"

    return f"{settings.Clothes.UPLOAD_COUNTRY_ERROR} Допустимые страны без РД: {allowed}"


def _append_err(base: str, extra: str | bool) -> str:
    if not extra:
        return base
    return f"{base}; {extra}"


def _check_clothes_compatibility(clothes) -> str | bool:
    """
    Проверяет, сочетаются ли type/gender/tnved/size у одной позиции.
    Возвращает:
      - False, если позиция корректна
      - str "[Тип Пол, ТНВЭД] ..." — если есть ошибки
    """
    def _needs_gender(subcat) -> bool:
        return subcat in ('', ClothesSubcategories.underwear.value, ClothesSubcategories.common.value, None, 'None')

    def _norm_tnved(s: str) -> str:
        return (s or '').replace(' ', '').replace('-', '').strip()

    cl_type   = (clothes.type or '').strip()
    cl_gender = (clothes.gender or '').strip()
    cl_tnved  = (clothes.tnved_code or '').strip()
    cl_subcat = getattr(clothes, 'subcategory', None)

    gender_error = children_gender_error(bool(getattr(clothes, "is_children", False)), cl_gender,
                                         clothes_type=cl_type, subcategory=cl_subcat)
    if gender_error:
        return f"[{clothes.article or cl_type}] {gender_error}"

    content_error = clothes_tnved_content_error(cl_tnved, getattr(clothes, "content", None))
    if content_error:
        return f"[{clothes.article or cl_type}, {cl_tnved}] {content_error}"

    # --- Проверка пола ---
    need_gender = _needs_gender(cl_subcat)
    type_ok = True

    if need_gender:
        correct_genders = get_clothes_tnved_genders(cl_subcat, cl_type)
        gender_ok = bool(cl_gender) and cl_gender in correct_genders
    else:
        gender_ok = True
        match cl_subcat:
            case ClothesSubcategories.swimming_accessories.value:
                allowed_tnveds = SWIMMING_ACCESSORIES_TNVEDS
                allowed_types = SWIMMING_ACCESSORIES_TYPES
            case ClothesSubcategories.hats.value:
                allowed_tnveds = HATS_TNVEDS
                allowed_types = HATS_TYPES
            case ClothesSubcategories.gloves.value:
                allowed_tnveds = GLOVES_TNVEDS
                allowed_types = GLOVES_TYPES
            case ClothesSubcategories.shawls.value:
                allowed_tnveds = SHAWLS_TNVEDS
                allowed_types = SHAWLS_TYPES
            case _:
                allowed_tnveds = ()
                allowed_types = ()
        type_ok = cl_type.upper() in allowed_types

    # --- Проверка ТНВЭД ---
    tnved_ok = True
    if cl_tnved:
        if need_gender:
            allowed_tnveds = get_clothes_tnved_codes(cl_subcat, cl_type, cl_gender)
        allowed_tnveds = {_norm_tnved(x) for x in allowed_tnveds}
        tnved_ok = _norm_tnved(cl_tnved) in allowed_tnveds

    # --- Проверка соответствия размеров типу (только для РОССИЯ) ---
    size_errors = []  # ← собираем несоответствия

    for sq in getattr(clothes, "sizes_quantities", []) or []:
        sq_size = (getattr(sq, "size", "") or "").strip()
        sq_size_type = (getattr(sq, "size_type", "") or "").strip()

        try:
            if validate_gloves_size(sq_size, sq_size_type, cl_subcat):
                continue
        except SizeTypeException:
            size_errors.append(sq_size)
            continue
        if sq_size_type == settings.Clothes.DEFAULT_SIZE_TYPE and sq_size not in settings.Clothes.CLOTHES_ST_RUSSIA:
            size_errors.append(sq_size)
        if sq_size_type == settings.Clothes.INTERNATIONAL_SIZE_TYPE and 'ЕДИНЫЙ' in sq_size.upper():
            size_errors.append(sq_size)

    sizes_ok = not size_errors

    # --- Итог ---
    country_err = _check_country_by_rd(clothes)
    if type_ok and gender_ok and tnved_ok and sizes_ok and not country_err:
        return False

    # Формируем короткое описание для отчёта
    t = cl_type or '—'
    g = cl_gender or '—'
    n = cl_tnved or '—'

    base = f"[{t} {g}, {n}]"

    if size_errors:
        bad = ", ".join(size_errors)
        base = f"{base} — несоответствующие размеры: {bad}"
    if not type_ok:
        base = f"{base} — недопустимый вид товара для подкатегории {cl_subcat or 'common'}"

    base = _append_err(base, country_err)

    return base

def _check_socks_compatibility(sock: Socks) -> str | bool:
    error = _check_country_by_rd(sock)
    try:
        validate_socks_sizes([(sq.size, sq.quantity, sq.size_type) for sq in sock.sizes_quantities],
                             bool(getattr(sock, 'is_children', False)), sock.gender)
    except SizeTypeException as exc:
        error = _append_err(error, str(exc)) if error else str(exc)
    return error or False


def _check_linen_compatibility(linen) -> str | bool:
    content = (linen.content or '')
    tnved = (linen.tnved_code or '')
    l_type = (linen.type or '')

    content_up = str(content).upper()
    tnved_norm = str(tnved).replace('.0', '').strip()
    type_up = str(l_type).strip().upper()

    errors = []

    # --- ПРАВИЛО ПО ХЛОПКУ ТОЛЬКО ДЛЯ ОПРЕДЕЛЕННЫХ ТИПОВ ---
    required_tnved = None
    if 'ХЛОПОК' in content_up:
        if 'ПОЛОТЕНЦЕ' in type_up:
            required_tnved = '6302910000'
        elif type_up == 'КОМПЛЕКТ ПОСТЕЛЬНОГО БЕЛЬЯ':
            required_tnved = '6302100001'

    if required_tnved and tnved_norm != required_tnved:
        art = (linen.article or '—')
        t = (linen.type or '—')
        errors.append(
            f"[арт. {art}, тип {t}] Состав содержит ХЛОПОК → допустим только ТНВЭД {required_tnved} "
            f"(сейчас: {tnved_norm or 'пусто'})"
        )

    l_textile_type = (linen.textile_type or '').strip()
    _linen_textile_type_exclude: tuple = ('СИНТЕПОН',)

    linen_ok = ((l_type or '').strip() in settings.Linen.TYPES and l_textile_type not in _linen_textile_type_exclude)

    if not linen_ok:
        t_bad = '' if (l_type or '').strip() in settings.Linen.TYPES else ((l_type or '').strip() or '—')
        tt_bad = '' if l_textile_type not in _linen_textile_type_exclude else (l_textile_type or '—')
        errors.append(f"[{t_bad} {tt_bad}]")

    # --- Страна (универсально) ---
    country_err = _check_country_by_rd(linen)
    if country_err:
        errors.append(str(country_err))

    if not errors:
        return False

    return "; ".join(errors)


def _check_shoes_compatibility(shoe: Shoe) -> str | bool:
    """
    Проверяет материалы обуви + страну (через универсальный _check_country_by_rd).

    Возвращает:
      - False, если позиция корректна
      - str, если есть ошибки
    """
    s_material_top = (shoe.material_top or "").strip().capitalize()
    s_material_lining = (shoe.material_lining or "").strip().capitalize()

    excepted = settings.Shoes.EXCEPTED_MATERIALS_TOP_LINING

    top_bad = s_material_top in excepted
    lining_bad = s_material_lining in excepted

    # --- Страна ---
    country_err = _check_country_by_rd(shoe)

    # --- Всё корректно ---
    if not top_bad and not lining_bad and not country_err:
        return False

    # --- База по материалам ---
    top = s_material_top if top_bad else "—"
    linen = s_material_lining if lining_bad else "—"
    base = f"[Материал верха {top}, Материал подкладки {linen}]"

    # --- Добавляем страну ---
    base = _append_err(base, country_err)

    return base


def _check_parfum_compatibility(parfum: Parfum) -> str | bool:
    """
    Минимальная проверка парфюма под новые правила ЧЗ:
    - страна с учётом РД (универсальный _check_country_by_rd)

    Возвращает:
      - False если ок
      - str если ошибка
    """
    country_err = _check_country_by_rd(parfum)
    if not country_err:
        return False

    return country_err
