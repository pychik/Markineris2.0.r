from utilities.children_gender import children_gender_error
from datetime import datetime
from functools import wraps
import re
from time import time
from typing import Optional

from flask import flash
from sqlalchemy.sql import desc, text

from config import settings
from utilities.socks_children import normalize_socks_size, validate_socks_sizes
from logger import logger
from models import User, Order, Shoe, ShoeQuantitySize, Socks, SocksQuantitySize, Linen, LinenQuantitySize, LinenSetItem, Parfum, \
    Clothes, ClothesQuantitySize, Cosmetics, Toys, db, AggrOrder, AggrClothesSize, AggrSocksSize

from utilities.categories_data.subcategories_data import ClothesSubcategories
from utilities.categories_data.accessories_data import normalize_clothes_type_for_subcategory
from utilities.helpers.helpers_checks import _check_linen_compatibility, _check_clothes_compatibility, \
    _check_shoes_compatibility, _check_socks_compatibility, _check_parfum_compatibility, _check_country_by_rd, rd_name_clean
from utilities.exceptions import SizeTypeException
from utilities.order_quantity import parse_quantity
from utilities.gtin_orders import validate_order_copy_companies, validate_gtin_fields, validate_gtin_company, apply_size_gtins, parse_size_gtins
from utilities.saving_helpers import append_or_merge_position, get_clothes_size_type, get_socks_size_type, normalize_article_placeholder, \
    normalize_length_width_size_type, normalize_length_width_size_value, normalize_trademark_placeholder, process_input_str, \
    validate_clothes_size_type_for_subcategory, validate_parfum_trademark
from utilities.validators import normalize_mark_type_full, trademark_matches_product_type, TRADEMARK_PRODUCT_TYPE_ERROR


def time_count(func):
    @wraps(func)
    def wrapper(*args, **kw):
        t_start = time()
        result = func(*args, **kw)
        res = f"{func.__name__}, :  {time() - t_start}"
        logger.info(res)
        return result
    return wrapper


def _copy_pc_approval_flag(new_order: Order, source_obj) -> bool:
    return bool(getattr(new_order, "is_moderation", False) and getattr(source_obj, "is_approved", False))


def save_shoes(order: Order, form_dict: dict, sizes_quantities: list) -> Order:
    rd_date = datetime.strptime(form_dict.get("rd_date"), '%d.%m.%Y').date() if form_dict.get("rd_date") else None
    article = normalize_article_placeholder(form_dict.get("article"))

    new_shoe_order = Shoe(weight_grams=form_dict["weight_grams"], trademark=process_input_str(form_dict.get("trademark")),
                          article=article, type=form_dict.get("type"),
                          color=form_dict.get("color"), box_quantity=form_dict.get("box_quantity"),
                          material_top=form_dict.get("material_top"),
                          material_lining=form_dict.get("material_lining"),
                          material_bottom=form_dict.get("material_bottom"),
                          gender=form_dict.get("gender"), country=form_dict.get("country"),
                          with_packages=True if form_dict.get("with_packages") == "True" else False,
                          tnved_code=form_dict.get("tnved_code"), article_price=form_dict.get("article_price"),
                          tax=form_dict.get("tax"), rd_type=form_dict.get("rd_type"),
                          rd_name=rd_name_clean(form_dict.get("rd_name")),
                          rd_date=rd_date)

    extend_sq = (ShoeQuantitySize(size=el[0], quantity=el[1]) for el in sizes_quantities)
    new_shoe_order.sizes_quantities.extend(extend_sq)
    new_shoe_order.gtin, new_shoe_order.gtin_company_key = validate_gtin_fields(
        form_dict.get("gtin"), form_dict.get("gtin_company_key"))
    apply_size_gtins(new_shoe_order, form_dict.get("size_gtins"), sizes_quantities)
    append_or_merge_position(order.shoes, new_shoe_order, settings.Shoes.CATEGORY)

    return order


def save_clothes(order: Order, form_dict: dict, sizes_quantities: list, subcategory: str = None) -> Order:
    error = children_gender_error(form_dict.get("is_children") == "yes", form_dict.get("gender"),
                                  clothes_type=form_dict.get("type"), subcategory=subcategory)
    if error:
        raise SizeTypeException(error)
    rd_date = datetime.strptime(form_dict.get("rd_date"), '%d.%m.%Y').date() if form_dict.get("rd_date") else None
    article = normalize_article_placeholder(form_dict.get("article"))
    # Browser form submissions encode textarea line breaks as CRLF.
    content = (form_dict.get("content") or "").replace('\r\n', ' ').replace('\r', ' ').replace('\n', ' ')[:100]
    normalized_subcategory = subcategory if subcategory else ClothesSubcategories.common.value
    clothes_type = normalize_clothes_type_for_subcategory(form_dict.get("type"), normalized_subcategory)

    new_clothes_order = Clothes(weight_grams=form_dict["weight_grams"], trademark=process_input_str(form_dict.get("trademark")),
                                article=article,
                                type=clothes_type,
                                is_children=form_dict.get("is_children") == "yes",
                                color=form_dict.get("color"),
                                content=content, box_quantity=form_dict.get("box_quantity"),
                                gender=form_dict.get("gender"), country=form_dict.get("country"),
                                tnved_code=form_dict.get("tnved_code"), article_price=form_dict.get("article_price"),
                                tax=form_dict.get("tax"), rd_type=form_dict.get("rd_type"),
                                rd_name=rd_name_clean(form_dict.get("rd_name")),
                                rd_date=rd_date, subcategory=normalized_subcategory)

    extend_sq = (
        ClothesQuantitySize(
            size=el[0],
            quantity=el[1],
            size_type=get_clothes_size_type(el[0], el[2], subcategory=normalized_subcategory)
        )
        for el in sizes_quantities
    )
    new_clothes_order.sizes_quantities.extend(extend_sq)
    new_clothes_order.gtin, new_clothes_order.gtin_company_key = validate_gtin_fields(
        form_dict.get("gtin"), form_dict.get("gtin_company_key"))
    apply_size_gtins(new_clothes_order, form_dict.get("size_gtins"), sizes_quantities)
    append_or_merge_position(order.clothes, new_clothes_order, settings.Clothes.CATEGORY)
    return order


def save_socks(order: Order, form_dict: dict, sizes_quantities: list) -> Order:
    is_children = form_dict.get("is_children") == "yes"
    sizes_quantities = [(normalize_socks_size(size, kind), qty, get_socks_size_type(size, kind))
                        for size, qty, kind in sizes_quantities]
    validate_socks_sizes(sizes_quantities, is_children, form_dict.get("gender"))
    rd_date = datetime.strptime(form_dict.get("rd_date"), '%d.%m.%Y').date() if form_dict.get("rd_date") else None
    article = normalize_article_placeholder(form_dict.get("article"))

    new_socks_order = Socks(is_children=is_children, weight_grams=form_dict["weight_grams"], trademark=process_input_str(form_dict.get("trademark")),
                              article=article,
                              type=form_dict.get("type"),
                              color=form_dict.get("color"),
                              content=form_dict.get("content")[:101], box_quantity=form_dict.get("box_quantity"),
                              gender=form_dict.get("gender"), country=form_dict.get("country"),
                              tnved_code=form_dict.get("tnved_code"), article_price=form_dict.get("article_price"),
                              tax=form_dict.get("tax"), rd_type=form_dict.get("rd_type"),
                              rd_name=rd_name_clean(form_dict.get("rd_name")),
                              rd_date=rd_date)
    extend_sq = (
        SocksQuantitySize(size=el[0], quantity=el[1], size_type=get_socks_size_type(el[0], el[2]))
        for el in sizes_quantities
    )
    new_socks_order.sizes_quantities.extend(extend_sq)
    new_socks_order.gtin, new_socks_order.gtin_company_key = validate_gtin_fields(
        form_dict.get("gtin"), form_dict.get("gtin_company_key"))
    apply_size_gtins(new_socks_order, form_dict.get("size_gtins"), sizes_quantities)
    append_or_merge_position(order.socks, new_socks_order, settings.Socks.CATEGORY)
    return order


def save_linen(order: Order, form_dict: dict, sizes_quantities: list) -> Order:
    # with_p = form_dict.get("with_packages")
    with_p = "False"
    rd_date = datetime.strptime(form_dict.get("rd_date"), '%d.%m.%Y').date() if form_dict.get("rd_date") else None
    article = normalize_article_placeholder(form_dict.get("article"))

    new_linen_order = Linen(weight_grams=form_dict["weight_grams"], trademark=process_input_str(form_dict.get("trademark")),
                            article=article,
                            type=form_dict.get("type"),
                            color=form_dict.get("color"),
                            with_packages='да' if form_dict.get("with_packages") == "True" else 'нет',
                            box_quantity=form_dict.get("box_quantity"),
                            kpb_quantity=form_dict.get("kpb_quantity") if form_dict.get("type") == settings.Linen.KPB_TYPE else 1,
                            customer_age=form_dict.get("customer_age"), textile_type=form_dict.get("textile_type"),
                            content=form_dict.get("content"), country=form_dict.get("country"),
                            tnved_code=form_dict.get("tnved_code"), article_price=form_dict.get("article_price"),
                            tax=form_dict.get("tax"), rd_type=form_dict.get("rd_type"),
                            rd_name=rd_name_clean(form_dict.get("rd_name")),
                            rd_date=rd_date)

    if form_dict.get("type") == settings.Linen.KPB_TYPE:
        extend_set_items = (
            LinenSetItem(position_type=el[0], size=el[1], unit=el[2], quantity=el[3], sort_order=el[4])
            for el in sizes_quantities
        )
        new_linen_order.set_items.extend(extend_set_items)
    elif with_p == "True":
        max_sq = max(sizes_quantities, key=lambda x: int(x[0].split('*')[0] * int(x[0].split('*')[1])))
        append_sq = LinenQuantitySize(size=max_sq[0], unit=max_sq[1], quantity=max_sq[2])
        new_linen_order.sizes_quantities.append(append_sq)

    else:
        extend_sq = (LinenQuantitySize(size=el[0], unit=el[1], quantity=el[2]) for el in sizes_quantities)
        new_linen_order.sizes_quantities.extend(extend_sq)

    new_linen_order.gtin, new_linen_order.gtin_company_key = validate_gtin_fields(
        form_dict.get("gtin"), form_dict.get("gtin_company_key"))
    apply_size_gtins(new_linen_order, form_dict.get("size_gtins"), sizes_quantities)
    append_or_merge_position(order.linen, new_linen_order, settings.Linen.CATEGORY)
    return order


def save_parfum(order: Order, form_dict: dict) -> Order:
    with_p = form_dict.get("with_packages")
    rd_date = datetime.strptime(form_dict.get("rd_date"), '%d.%m.%Y').date() if form_dict.get("rd_date") else None
    trademark = validate_parfum_trademark(form_dict.get("trademark"))
    new_parfum_order = Parfum(weight_grams=form_dict["weight_grams"], trademark=trademark,
                              volume_type=form_dict.get("volume_type"),
                              volume=form_dict.get("volume"), package_type=form_dict.get("package_type"),
                              material_package=form_dict.get("material_package"), type=form_dict.get("type"),
                              with_packages='да' if form_dict.get("with_packages") == "True" else 'нет',
                              box_quantity=form_dict.get("box_quantity"),
                              quantity=form_dict.get("quantity"), country=form_dict.get("country"),
                              tnved_code=form_dict.get("tnved_code"), article_price=form_dict.get("article_price"),
                              tax=form_dict.get("tax"), rd_type=form_dict.get("rd_type"),
                              rd_name=rd_name_clean(form_dict.get("rd_name")),
                              rd_date=rd_date)

    new_parfum_order.gtin, new_parfum_order.gtin_company_key = validate_gtin_fields(
        form_dict.get("gtin"), form_dict.get("gtin_company_key"))
    append_or_merge_position(order.parfum, new_parfum_order, settings.Parfum.CATEGORY)
    return order


def save_cosmetics(order: Order, form_dict: dict, subcategory: str) -> Order:
    quantity_raw = form_dict.get("quantity")
    nominal_quantity_raw = form_dict.get("nominal_quantity")
    blade_count_raw = form_dict.get("blade_count")
    layers_characteristic = process_input_str(form_dict.get("layers_characteristic") or "")
    content_type = process_input_str(form_dict.get("content_type"))
    if content_type.lower() in {"none", "null", "undefined"}:
        content_type = ""
    content = process_input_str(form_dict.get("content"))
    if content.lower() in {"none", "null", "undefined"}:
        content = ""
    complectation = process_input_str(form_dict.get("complectation"))
    if complectation.lower() in {"none", "null", "undefined"}:
        complectation = ""

    quantity = parse_quantity(quantity_raw)

    try:
        nominal_quantity = int(nominal_quantity_raw) if nominal_quantity_raw not in (None, "") else None
    except (TypeError, ValueError):
        nominal_quantity = None

    try:
        blade_count = int(blade_count_raw) if blade_count_raw not in (None, "") else None
    except (TypeError, ValueError):
        blade_count = None

    if subcategory == "razor_blades_and_cassettes" and str(form_dict.get("tnved_code") or "").strip() != "8212109000":
        blade_count = None
        complectation = ""

    rd_date = datetime.strptime(form_dict.get("rd_date"), '%d.%m.%Y').date() if form_dict.get("rd_date") else None
    rd_date_to = datetime.strptime(form_dict.get("rd_date_to"), '%d.%m.%Y').date() if form_dict.get("rd_date_to") else None
    sl_date_from = datetime.strptime(form_dict.get("sl_date_from"), '%d.%m.%Y').date() if form_dict.get("sl_date_from") else None
    sl_date_to = datetime.strptime(form_dict.get("sl_date_to"), '%d.%m.%Y').date() if form_dict.get("sl_date_to") else None

    new_cosmetics_order = Cosmetics(
        weight_grams=form_dict["weight_grams"],
        trademark=normalize_trademark_placeholder(form_dict.get("trademark")),
        type=form_dict.get("type"),
        full_name_extra=process_input_str(form_dict.get("full_name_extra")),
        country=form_dict.get("country"),
        tnved_code=form_dict.get("tnved_code"),
        article_price=form_dict.get("article_price"),
        tax=form_dict.get("tax"),
        rd_type=form_dict.get("rd_type"),
        rd_name=rd_name_clean(form_dict.get("rd_name")),
        rd_date=rd_date,
        rd_date_to=rd_date_to,
        subcategory=subcategory,
        nominal_quantity=nominal_quantity,
        nominal_quantity_type=form_dict.get("nominal_quantity_type"),
        quantity=quantity,
        blade_count=blade_count,
        complectation=complectation,
        layers_characteristic=layers_characteristic,
        for_children=form_dict.get("for_children") == "yes",
        usage_term_type=form_dict.get("usage_term_type"),
        content_type=content_type,
        content=content,
        service_life=form_dict.get("service_life") or None,
        sl_date_from=sl_date_from,
        sl_date_to=sl_date_to,
    )

    new_cosmetics_order.gtin, new_cosmetics_order.gtin_company_key = validate_gtin_fields(
        form_dict.get("gtin"), form_dict.get("gtin_company_key"))
    append_or_merge_position(order.cosmetics, new_cosmetics_order, settings.Cosmetics.CATEGORY)
    return order


def save_toys(order: Order, form_dict: dict, subcategory: str) -> Order:
    quantity_raw = form_dict.get("quantity")
    service_life_raw = form_dict.get("service_life")
    quantity = parse_quantity(quantity_raw)

    try:
        service_life = int(service_life_raw) if service_life_raw not in (None, "") else None
    except (TypeError, ValueError):
        service_life = None

    rd_date = datetime.strptime(form_dict.get("rd_date"), '%d.%m.%Y').date() if form_dict.get("rd_date") else None
    sl_date_from = datetime.strptime(form_dict.get("sl_date_from"), '%d.%m.%Y').date() if form_dict.get("sl_date_from") else None
    sl_date_to = datetime.strptime(form_dict.get("sl_date_to"), '%d.%m.%Y').date() if form_dict.get("sl_date_to") else None
    model_article = normalize_article_placeholder(form_dict.get("model_article"))
    if form_dict.get("no_model_article") or not model_article:
        model_article = "отсутствует"
    okpd2_name = form_dict.get("okpd2_name")
    category_code = form_dict.get("category_code")
    try:
        from views.main.categories.toys.subcategories import get_subcategory_config
        subcategory_config = get_subcategory_config(subcategory) or {}
        tnved_code = str(form_dict.get("tnved_code") or "").strip()
        if subcategory_config:
            category_code = (
                (subcategory_config.get("category_code_by_tnved") or {}).get(tnved_code)
                or subcategory_config.get("category_code")
                or ""
            )
        okpd2_choices = subcategory_config.get("okpd2_choices_by_tnved", {}).get(form_dict.get("tnved_code"), ())
        okpd2_name = next(
            (name for code, name in okpd2_choices if str(code).strip() == str(form_dict.get("okpd2_code") or "").strip()),
            okpd2_name,
        )
    except (ImportError, ValueError, TypeError):
        pass

    new_toys_order = Toys(
        weight_grams=form_dict["weight_grams"],
        trademark=normalize_trademark_placeholder(form_dict.get("trademark")),
        type=form_dict.get("type"),
        full_name_extra=process_input_str(form_dict.get("full_name_extra")),
        country=form_dict.get("country"),
        tnved_code=form_dict.get("tnved_code"),
        article_price=form_dict.get("article_price"),
        tax=form_dict.get("tax"),
        rd_type=form_dict.get("rd_type"),
        rd_name=(form_dict.get("rd_name") or "").replace('№', ''),
        rd_date=rd_date,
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
        service_life_type="мес",
        service_life=service_life,
        sl_date_from=sl_date_from,
        sl_date_to=sl_date_to,
        quantity=quantity,
    )

    new_toys_order.gtin, new_toys_order.gtin_company_key = validate_gtin_fields(
        form_dict.get("gtin"), form_dict.get("gtin_company_key"))
    append_or_merge_position(order.toys, new_toys_order, settings.Toys.CATEGORY)
    return order


def common_save_db(order: Order, form_dict: dict, category: str, subcategory: str = None, sizes_quantities: list = None) -> Order:
    gtin, company_key = validate_gtin_fields(form_dict.get("gtin"), form_dict.get("gtin_company_key"))
    if gtin:
        validate_gtin_company(getattr(order, settings.CATEGORIES_DICT[category]), gtin, company_key)
    size_mapping = parse_size_gtins(form_dict.get("size_gtins"))
    for size_gtin, size_key in (size_mapping or {}).values():
        validate_gtin_company(getattr(order, settings.CATEGORIES_DICT[category]), size_gtin, size_key)
    weight_raw = str(form_dict.get("weight_grams") or "").strip()
    if not weight_raw.isdecimal() or int(weight_raw) <= 0:
        raise ValueError("Укажите общий вес позиции в граммах: целое число больше 0")
    form_dict["weight_grams"] = int(weight_raw)
    tnved_code_raw = form_dict.get("tnved_code")

    form_dict.update({"tnved_code": tnved_code_raw if tnved_code_raw else ''})

    for k, value in form_dict.items():
        if k == "weight_grams":
            continue
        if value is None:
            form_dict[k] = ''
        elif isinstance(value, str):
            form_dict[k] = value.replace('--', '')
        else:
            form_dict[k] = str(value).replace('--', '')

    match category:
        case settings.Shoes.CATEGORY:
            order = save_shoes(order=order, form_dict=form_dict, sizes_quantities=sizes_quantities)
        case settings.Clothes.CATEGORY:
            order = save_clothes(order=order, form_dict=form_dict, subcategory=subcategory, sizes_quantities=sizes_quantities)
        case settings.Socks.CATEGORY:
            order = save_socks(order=order, form_dict=form_dict, sizes_quantities=sizes_quantities)
        case settings.Linen.CATEGORY:
            order = save_linen(order=order, form_dict=form_dict, sizes_quantities=sizes_quantities)
        case settings.Parfum.CATEGORY:
            order = save_parfum(order=order, form_dict=form_dict)
        case settings.Cosmetics.CATEGORY:
            order = save_cosmetics(order=order, form_dict=form_dict, subcategory=subcategory)
        case settings.Toys.CATEGORY:
            order = save_toys(order=order, form_dict=form_dict, subcategory=subcategory)
    return order


def common_save_copy_order(u_id: int, user: User, category: str, order: Order) -> Optional[int]:

    try:
        category_position_attribute = {
            settings.Shoes.CATEGORY: 'shoes',
            settings.Clothes.CATEGORY: 'clothes',
            settings.Socks.CATEGORY: 'socks',
            settings.Linen.CATEGORY: 'linen',
            settings.Parfum.CATEGORY: 'parfum',
            settings.Cosmetics.CATEGORY: 'cosmetics',
            settings.Toys.CATEGORY: 'toys',
        }
        source_positions = getattr(order, category_position_attribute.get(category, ''), ())
        validate_order_copy_companies(order, source_positions)
        copyable_positions = [position for position in source_positions if position.weight_grams and position.weight_grams > 0]
        skipped_count = len(source_positions) - len(copyable_positions)
        if skipped_count:
            flash(f"Не скопировано позиций без веса: {skipped_count}. По новым правилам необходимо указывать вес позиции в граммах.", "warning")
        if not copyable_positions:
            raise ValueError("Нет позиций с указанным весом для копирования")
        for position_num, position in enumerate(copyable_positions, start=1):
            if trademark_matches_product_type(position.trademark, position.type):
                raise ValueError(f"Позиция {position_num}: {TRADEMARK_PRODUCT_TYPE_ERROR}")

        normalized_mark_type = normalize_mark_type_full(order.mark_type, category=order.category or category)

        new_order = Order(company_type=order.company_type, company_name=order.company_name,
                          edo_type=order.edo_type, edo_id=order.edo_id,
                          company_idn=order.company_idn, mark_type=normalized_mark_type,
                          category=order.category, processed=False, has_aggr=order.has_aggr)

        match category:
            case settings.Shoes.CATEGORY:
                new_order = save_copy_order_shoes(order_category_list=copyable_positions, new_order=new_order)
            case settings.Clothes.CATEGORY:
                new_order = save_copy_order_clothes(order_category_list=copyable_positions, new_order=new_order, old_aggrs=order.aggr_orders)
            case settings.Socks.CATEGORY:
                new_order = save_copy_order_socks(order_category_list=copyable_positions, new_order=new_order, old_aggrs=order.aggr_orders)
            case settings.Linen.CATEGORY:
                new_order = save_copy_order_linen(order_category_list=copyable_positions, new_order=new_order)
            case settings.Parfum.CATEGORY:
                new_order = save_copy_order_parfum(order_category_list=copyable_positions, new_order=new_order)
            case settings.Cosmetics.CATEGORY:
                new_order = save_copy_order_cosmetics(order_category_list=copyable_positions, new_order=new_order)
            case settings.Toys.CATEGORY:
                new_order = save_copy_order_toys(order_category_list=copyable_positions, new_order=new_order)

        user.orders.append(new_order)
        db.session.flush()
        new_order_id = new_order.id
        db.session.commit()

        return new_order_id
    except Exception as e:
        db.session.rollback()
        message = f"{settings.Messages.ORDER_ADD_ERROR} {e}"
        flash(message=message, category='error')
        logger.error(message)

        return None


def save_copy_order_shoes(order_category_list: list[Shoe], new_order: Order) -> Order:
    incompatible_items = []
    kept_linen_count = 0
    for shoe in order_category_list:
        # Проверяем на совместимость типов полов тнвэдов
        result = _check_shoes_compatibility(shoe)
        if result:  # несовместима — сохраняем сообщение
            incompatible_items.append(result)
            continue

        new_shoes = Shoe(weight_grams=shoe.weight_grams, trademark=normalize_trademark_placeholder(shoe.trademark),
                                article=normalize_article_placeholder(shoe.article), type=shoe.type,
                                color=shoe.color, box_quantity=shoe.box_quantity,
                                material_top=shoe.material_top,
                                material_lining=shoe.material_lining,
                                material_bottom=shoe.material_bottom,
                                gender=shoe.gender, country=shoe.country,
                                with_packages=shoe.with_packages,
                                tnved_code=shoe.tnved_code, article_price=shoe.article_price,
                                tax=shoe.tax, rd_type=shoe.rd_type, rd_name=shoe.rd_name.replace('№', ''), rd_date=shoe.rd_date,
                                fast_order_company_id=shoe.fast_order_company_id,
            gtin=getattr(shoe, "gtin", None), gtin_company_key=getattr(shoe, "gtin_company_key", None),
                                sizes_quantities=list((ShoeQuantitySize(
                                    size=sq.size,
                                    gtin=getattr(sq, "gtin", None), gtin_company_key=getattr(sq, "gtin_company_key", None),
                                    quantity=sq.quantity,
                                    is_approved=_copy_pc_approval_flag(new_order, sq),
                                )
                                                                    for sq in shoe.sizes_quantities)))
        append_or_merge_position(new_order.shoes, new_shoes, settings.Shoes.CATEGORY)
        kept_linen_count += 1
    if kept_linen_count == 0:
        raise Exception("Не удалось скопировать ни одной позиции: все позиции не проходят новые правила ЧЗ."
                        + (" Подробности: " + ", ".join(incompatible_items) if incompatible_items else ""))
    if incompatible_items:
        flash(message="Из скопированного заказа были удалены позиции согласно новым правилам ЧЗ."
                      " Обратите внимание:" + ", ".join(incompatible_items), category="warning")
    return new_order


def save_copy_order_clothes(order_category_list: list[Clothes], new_order: Order,
                                old_aggrs: list[AggrOrder] = None) -> Order:
    old_sq_map = {}  # {old_id: new_sq_instance}
    incompatible_items = []
    kept_clothes_count = 0

    for clothes in order_category_list:
        # Проверяем на совместимость типов полов тнвэдов
        result = _check_clothes_compatibility(clothes)
        if result:  # несовместима — сохраняем сообщение
            incompatible_items.append(result)
            continue

        new_sizes = []
        for sq in clothes.sizes_quantities:
            normalized_size_type = normalize_length_width_size_type(sq.size_type)
            try:
                validate_clothes_size_type_for_subcategory(normalized_size_type, clothes.subcategory)
            except SizeTypeException as exc:
                incompatible_items.append(f"[{clothes.article}: {exc}]")
                new_sizes = []
                break
            new_sq = ClothesQuantitySize(
                size=normalize_length_width_size_value(sq.size, sq.size_type),
                gtin=getattr(sq, "gtin", None), gtin_company_key=getattr(sq, "gtin_company_key", None),
                quantity=sq.quantity,
                size_type=normalized_size_type,
                is_approved=_copy_pc_approval_flag(new_order, sq),
            )
            new_sizes.append(new_sq)
        if not new_sizes:
            continue

        new_clothes = Clothes(weight_grams=clothes.weight_grams,
            trademark=normalize_trademark_placeholder(clothes.trademark),
            article=normalize_article_placeholder(clothes.article),
            type=normalize_clothes_type_for_subcategory(clothes.type, clothes.subcategory),
            color=clothes.color, content=clothes.content, box_quantity=clothes.box_quantity,
            is_children=clothes.is_children,
            gender=clothes.gender, country=clothes.country, tnved_code=clothes.tnved_code,
            article_price=clothes.article_price, tax=clothes.tax,
            rd_type=clothes.rd_type, rd_name=rd_name_clean(clothes.rd_name),
            rd_date=clothes.rd_date, subcategory=clothes.subcategory,
            fast_order_company_id=clothes.fast_order_company_id,
            gtin=getattr(clothes, "gtin", None), gtin_company_key=getattr(clothes, "gtin_company_key", None),
            sizes_quantities=new_sizes
        )
        append_or_merge_position(new_order.clothes, new_clothes, settings.Clothes.CATEGORY,
                                 old_sq_map=old_sq_map,
                                 source_size_pairs=[(sq.id, new_sq) for sq, new_sq in zip(clothes.sizes_quantities, new_sizes)])
        kept_clothes_count += 1
    if kept_clothes_count == 0:
        raise Exception("Не удалось скопировать ни одной позиции: все позиции не проходят новые правила ЧЗ."
                    + (" Подробности: " + ", ".join(incompatible_items) if incompatible_items else ""))

    if old_aggrs:
        for aggr in old_aggrs:
            new_aggr = AggrOrder(name=aggr.name, note=aggr.note, category=aggr.category, quantity=aggr.quantity)

            total = 0
            kept = 0
            for aggr_size in aggr.aggr_clothes_sizes:
                total += 1
                new_sq = old_sq_map.get(aggr_size.cqs_id)
                if new_sq:
                    kept += 1
                    new_aggr.aggr_clothes_sizes.append(
                        AggrClothesSize(cqs=new_sq, total_quantity=aggr_size.total_quantity)
                    )

            if kept == 0:
                # вообще не создаём пустой набор
                # (или можно создать, но добавить предупреждение)
                incompatible_items.append(f"[Набор '{aggr.name}': все позиции удалены]")
                continue

            if kept < total:
                incompatible_items.append(
                    f"[Набор '{aggr.name}': удалено {total - kept} из {total} позиций]"
                )

            new_order.aggr_orders.append(new_aggr)

    if incompatible_items:
        flash(message="Из скопированного заказа были удалены позиции согласно новым правилам ЧЗ."
                      " Обратите внимание:" + ", ".join(incompatible_items), category="warning")
    return new_order


def save_copy_order_socks(order_category_list: list[Socks], new_order: Order, old_aggrs: list[AggrOrder] = None) -> Order:
    old_sq_map = {}  # {old_id: new_sq_instance}
    incompatible_items = []
    kept_socks_count = 0

    for sock in order_category_list:
        result = _check_socks_compatibility(sock)
        if result:
            incompatible_items.append(result)
            continue

        new_sizes = []
        for sq in sock.sizes_quantities:
            new_sq = SocksQuantitySize(
                size=normalize_length_width_size_value(sq.size, sq.size_type),
                gtin=getattr(sq, "gtin", None), gtin_company_key=getattr(sq, "gtin_company_key", None),
                quantity=sq.quantity,
                size_type=normalize_length_width_size_type(sq.size_type),
                is_approved=_copy_pc_approval_flag(new_order, sq),
            )
            new_sizes.append(new_sq)

        new_socks = Socks(is_children=sock.is_children, weight_grams=sock.weight_grams,
            trademark=normalize_trademark_placeholder(sock.trademark),
            article=normalize_article_placeholder(sock.article), type=sock.type,
            color=sock.color, content=sock.content, box_quantity=sock.box_quantity,
            gender=sock.gender, country=sock.country, tnved_code=sock.tnved_code,
            article_price=sock.article_price, tax=sock.tax,
            rd_type=sock.rd_type, rd_name=rd_name_clean(sock.rd_name),
            rd_date=sock.rd_date,
            fast_order_company_id=sock.fast_order_company_id,
            gtin=getattr(sock, "gtin", None), gtin_company_key=getattr(sock, "gtin_company_key", None),
            sizes_quantities=new_sizes
        )
        append_or_merge_position(new_order.socks, new_socks, settings.Socks.CATEGORY,
                                 old_sq_map=old_sq_map,
                                 source_size_pairs=[(sq.id, new_sq) for sq, new_sq in zip(sock.sizes_quantities, new_sizes)])
        kept_socks_count += 1

    if kept_socks_count == 0:
        raise Exception(
            "Не удалось скопировать ни одной позиции: все позиции не проходят новые правила ЧЗ."
            + (" Подробности: " + ", ".join(incompatible_items) if incompatible_items else "")
        )

    # Копируем агрегаты (наборы) — с учётом удалённых позиций
    if old_aggrs:
        for aggr in old_aggrs:
            new_aggr = AggrOrder(name=aggr.name, note=aggr.note, category=aggr.category, quantity=aggr.quantity)

            total = 0
            kept = 0
            for aggr_size in aggr.aggr_socks_sizes:
                total += 1
                new_sq = old_sq_map.get(aggr_size.sqs_id)
                if new_sq:
                    kept += 1
                    new_aggr.aggr_socks_sizes.append(
                        AggrSocksSize(sqs=new_sq, total_quantity=aggr_size.total_quantity)
                    )

            if kept == 0:
                incompatible_items.append(f"[Набор '{aggr.name}': все позиции удалены]")
                continue

            if kept < total:
                incompatible_items.append(
                    f"[Набор '{aggr.name}': удалено {total - kept} из {total} позиций]"
                )

            new_order.aggr_orders.append(new_aggr)

    if incompatible_items:
        flash(
            message="Из скопированного заказа были удалены позиции согласно новым правилам ЧЗ."
                    " Обратите внимание:" + ", ".join(incompatible_items),
            category="warning"
        )

    return new_order


def save_copy_order_linen(order_category_list: list[Linen], new_order: Order) -> Order:
    incompatible_items = []
    kept_linen_count = 0
    for linen in order_category_list:
        if linen.type == settings.Linen.KPB_TYPE and not linen.set_items:
            incompatible_items.append(
                f"[{linen.article or 'без артикула'}: комплект постельного белья старого формата без позиций комплекта]"
            )
            continue

        # Проверяем на совместимость типов полов тнвэдов
        result = _check_linen_compatibility(linen)
        if result:  # несовместима — сохраняем сообщение
            incompatible_items.append(result)
            continue

        new_linen = Linen(weight_grams=linen.weight_grams, trademark=normalize_trademark_placeholder(linen.trademark),
                                     article=normalize_article_placeholder(linen.article), type=linen.type,
                                     color=linen.color, with_packages=linen.with_packages,
                                     box_quantity=linen.box_quantity,
                                     kpb_quantity=linen.kpb_quantity,
                                     is_approved=_copy_pc_approval_flag(new_order, linen),
                                     customer_age=linen.customer_age, textile_type=linen.textile_type,
                                     content=linen.content,
                                     country=linen.country,
                                     tnved_code=linen.tnved_code, article_price=linen.article_price,
                                     tax=linen.tax, rd_type=linen.rd_type, rd_name=linen.rd_name.replace('№', ''),
                                     rd_date=linen.rd_date,
                                     fast_order_company_id=linen.fast_order_company_id,
            gtin=getattr(linen, "gtin", None), gtin_company_key=getattr(linen, "gtin_company_key", None),
                                     sizes_quantities=[
                LinenQuantitySize(
                    size=sq.size,
                    gtin=getattr(sq, "gtin", None), gtin_company_key=getattr(sq, "gtin_company_key", None),
                    unit=sq.unit,
                    quantity=sq.quantity,
                    is_approved=_copy_pc_approval_flag(new_order, sq),
                )
                for sq in linen.sizes_quantities
            ],
            set_items=[
                LinenSetItem(
                    position_type=item.position_type,
                    size=item.size,
                    unit=item.unit,
                    quantity=item.quantity,
                    sort_order=item.sort_order,
                )
                for item in linen.set_items
            ],
        )
        append_or_merge_position(new_order.linen, new_linen, settings.Linen.CATEGORY)
        kept_linen_count += 1
    if kept_linen_count == 0:
        raise Exception("Не удалось скопировать ни одной позиции: все позиции не проходят новые правила ЧЗ."
                        + (" Подробности: " + ", ".join(incompatible_items) if incompatible_items else ""))
    if incompatible_items:
        flash(message="Из скопированного заказа были удалены позиции согласно новым правилам ЧЗ."
                      " Обратите внимание:" + ", ".join(incompatible_items), category="warning")
    return new_order


def save_copy_order_parfum(order_category_list: list[Parfum], new_order: Order) -> Order:
    incompatible_items = []
    kept_parfum_count = 0
    for parfum in order_category_list:
        try:
            trademark = validate_parfum_trademark(parfum.trademark)
        except ValueError:
            incompatible_items.append(
                f"позиция с товарным знаком '{parfum.trademark or ''}' не скопирована: "
                f"для парфюма нужен корректный товарный знак"
            )
            continue

        if _check_parfum_compatibility(parfum):
            incompatible_items.append(
                f"позиция с товарным знаком '{trademark}' не скопирована: "
                f"страна '{parfum.country or ''}' отсутствует в допустимом списке для парфюма"
            )
            continue

        new_parfum = Parfum(weight_grams=parfum.weight_grams,
            trademark=trademark,
            volume_type=parfum.volume_type,
            volume=parfum.volume,
            package_type=parfum.package_type,
            material_package=parfum.material_package,
            type=parfum.type,
            with_packages=parfum.with_packages,
            box_quantity=parfum.box_quantity,
            quantity=parfum.quantity,
            country=parfum.country,
            tnved_code=parfum.tnved_code,
            article_price=parfum.article_price,
            tax=parfum.tax,
            rd_type=parfum.rd_type,
            rd_name=rd_name_clean(parfum.rd_name),
            rd_date=parfum.rd_date,
            is_approved=_copy_pc_approval_flag(new_order, parfum),
            fast_order_company_id=parfum.fast_order_company_id,
            gtin=getattr(parfum, "gtin", None), gtin_company_key=getattr(parfum, "gtin_company_key", None),
        )
        append_or_merge_position(new_order.parfum, new_parfum, settings.Parfum.CATEGORY)
        kept_parfum_count += 1

    if kept_parfum_count == 0:
        raise Exception(
            "Не удалось скопировать ни одной позиции парфюма: товарный знак или страна без РД не соответствуют текущим требованиям."
            + (" Подробности: " + ", ".join(incompatible_items) if incompatible_items else "")
        )

    if incompatible_items:
        flash(
            message="Из скопированного заказа были удалены позиции парфюма с некорректным товарным знаком или страной без РД. "
                    "Обратите внимание: " + ", ".join(incompatible_items),
            category="warning"
        )

    return new_order


def save_copy_order_cosmetics(order_category_list: list[Cosmetics], new_order: Order) -> Order:
    incompatible_items = []
    for cosmetics in order_category_list:
        country_error = _check_country_by_rd(cosmetics)
        if country_error:
            incompatible_items.append(str(country_error))
            continue
        new_cosmetics = Cosmetics(weight_grams=cosmetics.weight_grams,
            trademark=normalize_trademark_placeholder(cosmetics.trademark),
            type=cosmetics.type,
            full_name_extra=cosmetics.full_name_extra,
            country=cosmetics.country,
            tnved_code=cosmetics.tnved_code,
            article_price=cosmetics.article_price,
            tax=cosmetics.tax,
            rd_type=cosmetics.rd_type,
            rd_name=cosmetics.rd_name.replace('№', '') if cosmetics.rd_name else cosmetics.rd_name,
            rd_date=cosmetics.rd_date,
            rd_date_to=cosmetics.rd_date_to,
            subcategory=cosmetics.subcategory,
            nominal_quantity=cosmetics.nominal_quantity,
            nominal_quantity_type=cosmetics.nominal_quantity_type,
            quantity=cosmetics.quantity,
            blade_count=cosmetics.blade_count,
            complectation=cosmetics.complectation,
            layers_characteristic=cosmetics.layers_characteristic,
            for_children=cosmetics.for_children,
            usage_term_type=cosmetics.usage_term_type,
            content_type=cosmetics.content_type,
            content=cosmetics.content,
            service_life=cosmetics.service_life,
            sl_date_from=cosmetics.sl_date_from,
            sl_date_to=cosmetics.sl_date_to,
            is_approved=_copy_pc_approval_flag(new_order, cosmetics),
            fast_order_company_id=cosmetics.fast_order_company_id,
            gtin=getattr(cosmetics, "gtin", None), gtin_company_key=getattr(cosmetics, "gtin_company_key", None),
        )
        append_or_merge_position(new_order.cosmetics, new_cosmetics, settings.Cosmetics.CATEGORY)
    if not new_order.cosmetics:
        raise Exception("Не удалось скопировать ни одной позиции: " + ", ".join(incompatible_items))
    if incompatible_items:
        flash(message="Из скопированного заказа были удалены позиции: " + ", ".join(incompatible_items), category="warning")
    return new_order


def save_copy_order_toys(order_category_list: list[Toys], new_order: Order) -> Order:
    incompatible_items = []
    for toy in order_category_list:
        country_error = _check_country_by_rd(toy)
        if country_error:
            incompatible_items.append(str(country_error))
            continue
        new_toys = Toys(weight_grams=toy.weight_grams,
            trademark=normalize_trademark_placeholder(toy.trademark),
            type=toy.type,
            full_name_extra=toy.full_name_extra,
            country=toy.country,
            tnved_code=toy.tnved_code,
            article_price=toy.article_price,
            tax=toy.tax,
            rd_type=toy.rd_type,
            rd_name=rd_name_clean(toy.rd_name),
            rd_date=toy.rd_date,
            rd_date_to=toy.rd_date_to,
            subcategory=toy.subcategory,
            category_code=toy.category_code,
            okpd2_code=toy.okpd2_code,
            okpd2_name=toy.okpd2_name,
            model_article_type=toy.model_article_type,
            model_article=toy.model_article,
            drive_type=toy.drive_type,
            material=toy.material,
            min_child_age=toy.min_child_age,
            usage_term_type=toy.usage_term_type,
            content=toy.content,
            service_life_type="мес",
            service_life=toy.service_life,
            sl_date_from=toy.sl_date_from,
            sl_date_to=toy.sl_date_to,
            quantity=toy.quantity,
            is_approved=_copy_pc_approval_flag(new_order, toy),
            fast_order_company_id=toy.fast_order_company_id,
            gtin=getattr(toy, "gtin", None), gtin_company_key=getattr(toy, "gtin_company_key", None),
        )
        append_or_merge_position(new_order.toys, new_toys, settings.Toys.CATEGORY)
    if not new_order.toys:
        raise Exception("Не удалось скопировать ни одной позиции: " + ", ".join(incompatible_items))
    if incompatible_items:
        flash(message="Из скопированного заказа были удалены позиции: " + ", ".join(incompatible_items), category="warning")
    return new_order


def get_rows_marks(o_id: int, category: str) -> tuple[int, int]:
    def _fetch_counts(res) -> tuple[int, int]:
        row = res.fetchone()
        if not row:
            return 0, 0
        row_count, mark_count = row
        return int(row_count or 0), int(mark_count or 0)

    match category:
        case settings.Shoes.CATEGORY:
            res = db.session.execute(text(f"""
                SELECT COUNT(shoes_quantity_sizes.quantity),
                 SUM(public.shoes.box_quantity*public.shoes_quantity_sizes.quantity)
                       FROM public.orders 
                           JOIN public.shoes ON public.orders.id = public.shoes.order_id
                           JOIN  public.shoes_quantity_sizes ON public.shoes.id= public.shoes_quantity_sizes.shoe_id
                       WHERE public.orders.category=:category AND public.orders.id=:o_id
                       GROUP BY public.orders.id
                       """).bindparams(category=settings.Shoes.CATEGORY, o_id=o_id))
            row_count, mark_count = _fetch_counts(res)
        case settings.Clothes.CATEGORY | settings.Socks.CATEGORY:
            if category == settings.Clothes.CATEGORY:
                table, sizes, parent_fk, links, size_fk = 'clothes', 'cl_quantity_sizes', 'cl_id', 'aggr_clothes_sizes', 'cqs_id'
            else:
                table, sizes, parent_fk, links, size_fk = 'socks', 'socks_quantity_sizes', 'socks_id', 'aggr_socks_sizes', 'sqs_id'
            res = db.session.execute(text(f"""
                SELECT COUNT(qs.quantity), SUM(
                    CASE WHEN o.has_aggr THEN COALESCE(a.total_quantity, 0) ELSE p.box_quantity * qs.quantity END)
                FROM public.orders o
                JOIN public.{table} p ON p.order_id = o.id
                JOIN public.{sizes} qs ON qs.{parent_fk} = p.id
                LEFT JOIN public.{links} a ON a.{size_fk} = qs.id
                WHERE o.category = :category AND o.id = :o_id
                GROUP BY o.id
            """).bindparams(category=category, o_id=o_id))
            row_count, mark_count = _fetch_counts(res)
        case settings.Linen.CATEGORY:
            res = db.session.execute(text("""
                SELECT
                    COUNT(
                        CASE
                            WHEN public.linen.type = :kpb_type THEN public.linen.id
                            ELSE public.linen_quantity_sizes.quantity
                        END
                    ),
                    SUM(
                        CASE
                            WHEN public.linen.type = :kpb_type THEN COALESCE(public.linen.kpb_quantity, 1)
                            ELSE COALESCE(public.linen.box_quantity * public.linen_quantity_sizes.quantity, 0)
                        END
                    )
                    FROM public.orders
                      JOIN public.linen ON public.orders.id = public.linen.order_id
                      LEFT JOIN public.linen_quantity_sizes ON public.linen.id=public.linen_quantity_sizes.lin_id
                    WHERE public.orders.category=:category AND public.orders.id=:o_id
                    GROUP BY public.orders.id
                    """).bindparams(category=settings.Linen.CATEGORY, o_id=o_id, kpb_type=settings.Linen.KPB_TYPE))
            row_count, mark_count = _fetch_counts(res)
        case settings.Parfum.CATEGORY:
            res = db.session.execute(text("""
                SELECT COUNT(parfum.quantity), SUM(parfum.quantity)
                    FROM public.orders 
                        JOIN public.parfum ON public.orders.id = public.parfum.order_id
                    WHERE public.orders.category=:category AND public.orders.id=:o_id
                    GROUP BY public.orders.id
                    """).bindparams(category=settings.Parfum.CATEGORY, o_id=o_id))
            row_count, mark_count = _fetch_counts(res)
        case settings.Cosmetics.CATEGORY:
            res = db.session.execute(text("""
                SELECT COUNT(cosmetics.id), COALESCE(SUM(public.cosmetics.quantity), 0)
                    FROM public.orders
                        JOIN public.cosmetics ON public.orders.id = public.cosmetics.order_id
                    WHERE public.orders.category=:category AND public.orders.id=:o_id
                    GROUP BY public.orders.id
                    """).bindparams(category=settings.Cosmetics.CATEGORY, o_id=o_id))
            row_count, mark_count = _fetch_counts(res)

        case settings.Toys.CATEGORY:
            res = db.session.execute(text("""
                SELECT COUNT(toys.id), COALESCE(SUM(public.toys.quantity), 0)
                    FROM public.orders
                        JOIN public.toys ON public.orders.id = public.toys.order_id
                    WHERE public.orders.category=:category AND public.orders.id=:o_id
                    GROUP BY public.orders.id
                    """).bindparams(category=settings.Toys.CATEGORY, o_id=o_id))
            row_count, mark_count = _fetch_counts(res)

        case _:
            row_count, mark_count = 0, 0
    return row_count, mark_count


def get_delete_stmts(category: str, o_id: int) -> list:
    stmts = []
    match category:
        case settings.Shoes.CATEGORY:
            stmt1 = f"""DELETE FROM public.shoes_quantity_sizes AS sqs
                                        USING public.shoes AS sh
                                        WHERE sqs.shoe_id = sh.id AND sh.order_id = {o_id}
                                    """
            stmt2 = f"""DELETE FROM public.shoes AS sh

                                        WHERE sh.order_id = {o_id}
                                        """
            stmt3 = f"""DELETE FROM public.orders AS o WHERE o.id={o_id}"""

            stmts.extend((stmt1, stmt2, stmt3))

        case settings.Clothes.CATEGORY:
            stmt1 = f"""DELETE FROM public.cl_quantity_sizes AS cqs
                                                USING public.clothes AS cl, public.orders AS o
                                                WHERE cqs.cl_id = cl.id AND cl.order_id={o_id}
                                            """
            stmt2 = f"""DELETE FROM public.clothes AS cl
                                                USING public.orders AS o
                                                WHERE cl.order_id={o_id}
                                                """
            stmt3 = f"""DELETE FROM public.orders AS o WHERE o.id = {o_id}"""
            stmts.extend((stmt1, stmt2, stmt3))
        case settings.Socks.CATEGORY:
            stmt1 = f"""DELETE FROM public.socks_quantity_sizes AS sqs
                                                        USING public.socks AS sk, public.orders AS o
                                                        WHERE sqs.socks_id = sk.id AND sk.order_id={o_id}
                                                    """
            stmt2 = f"""DELETE FROM public.socks AS sk
                                                        USING public.orders AS o
                                                        WHERE sk.order_id={o_id}
                                                        """
            stmt3 = f"""DELETE FROM public.orders AS o WHERE o.id = {o_id}"""
            stmts.extend((stmt1, stmt2, stmt3))
        case settings.Linen.CATEGORY:
            stmt1 = f"""DELETE FROM public.linen_quantity_sizes AS lqs
                                                USING public.linen AS ln, public.orders AS o
                                                WHERE lqs.lin_id=ln.id AND ln.order_id={o_id}
                                            """
            stmt2 = f"""DELETE FROM public.linen_set_items AS lsi
                                                USING public.linen AS ln, public.orders AS o
                                                WHERE lsi.lin_id=ln.id AND ln.order_id={o_id}
                                            """
            stmt3 = f"""DELETE FROM public.linen AS ln
                                                USING public.orders AS o
                                                WHERE ln.order_id={o_id}
                                                """
            stmt4 = f"""DELETE FROM public.orders AS o WHERE o.id={o_id}"""
            stmts.extend((stmt1, stmt2, stmt3, stmt4))
        case settings.Parfum.CATEGORY:
            stmt1 = f"""DELETE FROM public.parfum AS pm
                                                USING public.orders AS o
                                                WHERE pm.order_id={o_id}
                                                """
            stmt2 = f"""DELETE FROM public.orders AS o WHERE o.id={o_id}"""
            stmts.extend((stmt1, stmt2))
        case settings.Toys.CATEGORY:
            stmt1 = f"""DELETE FROM public.toys AS ty
                                                USING public.orders AS o
                                                WHERE ty.order_id={o_id}
                                                """
            stmt2 = f"""DELETE FROM public.orders AS o WHERE o.id={o_id}"""
            stmts.extend((stmt1, stmt2))
        case _:
            flash(message=settings.Messages.ORDER_DELETE_ERROR)
            raise Exception
    return stmts


def get_delete_pos_stmts(category: str, m_id: int, o_id: int) -> str:
    stmt = ""
    match category:
        case settings.Shoes.CATEGORY:
            stmt = f"DELETE FROM public.shoes WHERE public.shoes.id={m_id} AND public.shoes.order_id={o_id}"
        case settings.Clothes.CATEGORY:
            stmt = f"DELETE FROM public.clothes WHERE public.clothes.id={m_id} AND public.clothes.order_id={o_id}"
        case settings.Socks.CATEGORY:
            stmt = f"DELETE FROM public.socks AS sm WHERE sm.id={m_id} AND sm.order_id={o_id}"
        case settings.Linen.CATEGORY:
            stmt = f"DELETE FROM public.linen WHERE public.linen.id={m_id} AND public.linen.order_id={o_id}"
        case settings.Parfum.CATEGORY:
            stmt = f"DELETE FROM public.parfum AS pm WHERE pm.id={m_id} AND pm.order_id={o_id}"
        case settings.Cosmetics.CATEGORY:
            stmt = f"DELETE FROM public.cosmetics AS cm WHERE cm.id={m_id} AND cm.order_id={o_id}"
        case settings.Toys.CATEGORY:
            stmt = f"DELETE FROM public.toys AS ty WHERE ty.id={m_id} AND ty.order_id={o_id}"
        case _:
            flash(message=settings.Messages.ORDER_DELETE_ERROR)
            raise Exception
    return stmt


def helper_check_partner_codes_admin(partner_id: int, admin_id: int) -> tuple[bool, any]:
    try:
        res = db.session.execute(text("""
                                    SELECT
                                        u.login_name as admin_name,
                                        u.is_at2 as admin_is_at2,
                                        u.phone as admin_phone
                                        FROM public.users u
                                        LEFT JOIN  public.users_partners up on up.user_id=u.id
                                        WHERE u.id=:admin_id
                                        GROUP BY u.id, up.user_id, up.partner_code_id
                                        HAVING up.partner_code_id=:partner_id
                                        ORDER BY u.id DESC
                                 """).bindparams(admin_id=admin_id, partner_id=partner_id)).fetchone()

        if res:
            return True, res
        else:
            return False, ''
    except Exception as e:
        logger.error(
            "Произошло исключение при проверке партнер кодов агента"
            f"\nОшибка {e}"
        )
        return False, ''


def get_sql_admin_partner_codes(u_id: int) -> Optional[list]:
    res = db.session.execute(text(f"""
                            SELECT partner_codes.id, partner_codes.code, users_partners.partner_code_id, users.login_name
                            FROM users
                             JOIN users_partners ON users_partners.user_id=users.id
                             JOIN partner_codes on partner_codes.id=users_partners.partner_code_id
                            WHERE users.id={u_id};
                            """)).fetchall()
    return res
