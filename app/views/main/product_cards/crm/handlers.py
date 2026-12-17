import zipfile
from collections import defaultdict
from datetime import datetime
from io import BytesIO

from flask import flash, redirect, render_template, request, jsonify, send_file, url_for
from flask_login import current_user
from pandas import DataFrame
from xlsxwriter import Workbook
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import joinedload
from typing import Optional

from logger import logger
from models import db, ProductCard, ProductCardCompanyStatsSnapshot, User, ModerationStatus
from tezaurus.runtime_catalogs import get_processing_companies
from utilities.download import OrdersProcessor, ShoesProcessor, ClothesProcessor, SocksProcessor, LinenProcessor, \
    ParfumProcessor, CosmeticsProcessor, ToysProcessor
from .helpers import crm_get_cards, helper_categories_counter, split_cards_by_status, product_card_download_common, \
    h_pc_move_render_list_html, h_append_card_log, \
    h_pc_move_pack_cards, h_pc_move_template_for_status, h_pc_move_get_cards_by_status, \
    h_pc_move_apply_status_transition, get_card_download_info, h_find_card_ids_by_article_or_tm, \
    h_cards_ctx_key_for_status, helper_reject_cards_by_rd_date_to_today, is_at2_admin_user, \
    get_crm_card_for_user, apply_crm_cards_scope
from .transitions import validate_transition, check_special_rules, check_owner_or_admin
from ..company_stats import save_product_card_company_stats_snapshot
from ..support import CATEGORIES_COMMON, MODERATION_STATUS_TITLES, json_response, card_has_rd, \
    find_approved_wear_card_for_size_extension
from config import settings


PROCESSING_COMPANY_CATEGORY_TITLES = {
    "clothes": "Одежда / белье / носки",
    "shoes": "Обувь",
    "parfum": "Парфюм",
    "cosmetics": "Косметика",
    "toys": "Игрушки",
    "home_goods": "Товары для дома",
}

PROCESSING_COMPANY_ORIGIN_TITLES = {
    "rf": "РФ",
    "import": "Не РФ",
}


def _crm_processing_company_key(company: dict) -> str:
    return str(
        company.get("key")
        or company.get("inn")
        or company.get("external_id")
        or company.get("id")
        or company.get("company_id")
        or company.get("title")
        or company.get("name")
        or company.get("company_name")
        or ""
    ).strip()


def _crm_processing_company_value(company: dict, *keys: str) -> str:
    for key in keys:
        value = company.get(key)
        if value in (None, ""):
            continue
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


def _crm_processing_company_label(*, inn: str, title: str, external_id: str = "") -> str:
    return " ".join(part for part in ((inn or "").strip(), (title or "").strip()) if part) or external_id or "-"


def _crm_company_stats_label(row: ProductCardCompanyStatsSnapshot) -> str:
    return _crm_processing_company_label(
        inn=row.processing_company_inn,
        title=row.processing_company_title,
        external_id=row.processing_company_external_id,
    )


def _crm_company_stats_latest_scope() -> tuple | None:
    return (
        db.session.query(
            ProductCardCompanyStatsSnapshot.snapshot_date,
            ProductCardCompanyStatsSnapshot.snapshot_hour,
            func.max(ProductCardCompanyStatsSnapshot.snapshot_at).label("snapshot_at"),
        )
        .group_by(
            ProductCardCompanyStatsSnapshot.snapshot_date,
            ProductCardCompanyStatsSnapshot.snapshot_hour,
        )
        .order_by(
            ProductCardCompanyStatsSnapshot.snapshot_date.desc(),
            ProductCardCompanyStatsSnapshot.snapshot_hour.desc(),
        )
        .first()
    )


def _crm_build_company_stats_distribution() -> dict:
    latest = _crm_company_stats_latest_scope()
    if not latest:
        return {
            "has_data": False,
            "snapshot_date": "",
            "snapshot_hour": "",
            "snapshot_at": "",
            "companies": [],
            "company_count": 0,
            "cards_count": 0,
            "category_titles": PROCESSING_COMPANY_CATEGORY_TITLES,
            "origin_titles": PROCESSING_COMPANY_ORIGIN_TITLES,
            "status_titles": MODERATION_STATUS_TITLES,
        }

    rows = (
        ProductCardCompanyStatsSnapshot.query
        .filter(
            ProductCardCompanyStatsSnapshot.snapshot_date == latest.snapshot_date,
            ProductCardCompanyStatsSnapshot.snapshot_hour == latest.snapshot_hour,
        )
        .order_by(
            ProductCardCompanyStatsSnapshot.processing_company_title.asc(),
            ProductCardCompanyStatsSnapshot.processing_company_inn.asc(),
        )
        .all()
    )

    companies: dict[tuple[str, str, str], dict] = {}
    for row in rows:
        key = (
            row.processing_company_inn or "",
            row.processing_company_external_id or "",
            row.processing_company_title or "",
        )
        company = companies.setdefault(
            key,
            {
                "label": _crm_company_stats_label(row),
                "inn": row.processing_company_inn or "",
                "external_id": row.processing_company_external_id or "",
                "title": row.processing_company_title or "",
                "total": 0,
                "categories": defaultdict(lambda: {"category": "", "rf": 0, "import": 0, "unknown": 0, "total": 0}),
                "statuses": defaultdict(int),
            },
        )

        cards_count = int(row.cards_count or 0)
        category = row.processing_company_category or "unknown"
        origin = row.processing_company_origin or "unknown"
        origin_key = origin if origin in PROCESSING_COMPANY_ORIGIN_TITLES else "unknown"
        status = row.status or ""

        company["total"] += cards_count
        company["statuses"][status] += cards_count

        category_stats = company["categories"][category]
        category_stats["category"] = category
        category_stats[origin_key] += cards_count
        category_stats["total"] += cards_count

    prepared_companies = []
    for company in companies.values():
        categories = sorted(
            company["categories"].values(),
            key=lambda item: (
                -item["total"],
                PROCESSING_COMPANY_CATEGORY_TITLES.get(item["category"], item["category"]),
            ),
        )
        statuses = [
            {
                "status": status,
                "title": MODERATION_STATUS_TITLES.get(status, status or "Без статуса"),
                "count": count,
            }
            for status, count in sorted(
                company["statuses"].items(),
                key=lambda item: (-item[1], MODERATION_STATUS_TITLES.get(item[0], item[0])),
            )
        ]
        prepared_companies.append({
            **company,
            "categories": categories,
            "statuses": statuses,
        })

    prepared_companies.sort(key=lambda item: (-item["total"], item["label"].lower()))

    snapshot_at = latest.snapshot_at.strftime("%d.%m.%Y %H:%M") if latest.snapshot_at else ""
    return {
        "has_data": True,
        "snapshot_date": latest.snapshot_date.strftime("%d.%m.%Y"),
        "snapshot_hour": latest.snapshot_hour,
        "snapshot_at": snapshot_at,
        "companies": prepared_companies,
        "company_count": len(prepared_companies),
        "cards_count": sum(company["total"] for company in prepared_companies),
        "category_titles": PROCESSING_COMPANY_CATEGORY_TITLES,
        "origin_titles": PROCESSING_COMPANY_ORIGIN_TITLES,
        "status_titles": MODERATION_STATUS_TITLES,
    }


def _crm_find_processing_company(company_key: str) -> dict | None:
    needle = (company_key or "").strip()
    if not needle:
        return None

    for company in get_processing_companies():
        if not isinstance(company, dict):
            continue

        keys = {
            _crm_processing_company_key(company),
            _crm_processing_company_value(company, "inn", "company_idn"),
            _crm_processing_company_value(company, "external_id", "id", "company_id"),
            _crm_processing_company_value(company, "title", "name", "company_name"),
        }
        if needle in keys:
            return company

    return None


def _truthy_request_flag(name: str, payload: dict) -> bool:
    value = request.form.get(name)
    if value is None:
        value = payload.get(name)
    return str(value or "").strip().lower() in {"1", "true", "yes", "y", "on"}


def _pc_sq_key_for_merge(category: str, sq) -> tuple:
    if category in (settings.Clothes.CATEGORY_PROCESS, settings.Socks.CATEGORY_PROCESS):
        return sq.size, getattr(sq, "size_type", None)
    if category == settings.Linen.CATEGORY_PROCESS:
        return sq.size, getattr(sq, "unit", None)
    return (sq.size,)


def _pc_iter_wear_sqs(card: ProductCard):
    if card.category == settings.Clothes.CATEGORY_PROCESS:
        for c in card.clothes:
            for sq in c.sizes_quantities:
                yield c, sq
    elif card.category == settings.Socks.CATEGORY_PROCESS:
        for s in card.socks:
            for sq in s.sizes_quantities:
                yield s, sq
    elif card.category == settings.Shoes.CATEGORY_PROCESS:
        for sh in card.shoes:
            for sq in sh.sizes_quantities:
                yield sh, sq
    elif card.category == settings.Linen.CATEGORY_PROCESS:
        for l in card.linen:
            for sq in l.sizes_quantities:
                yield l, sq


def _pc_set_all_wear_sizes_approved(card: ProductCard, is_approved: bool) -> None:
    for _, sq in _pc_iter_wear_sqs(card):
        if hasattr(sq, "is_approved"):
            sq.is_approved = is_approved


def _pc_merge_wear_sizes_into_base(card: ProductCard, base: ProductCard) -> tuple[int, int]:
    cfg = CATEGORIES_COMMON.get(base.category)
    if not cfg:
        return 0, 0

    base_items = getattr(base, cfg["rel_name"]) or []
    base_item = base_items[0] if base_items else None
    if not base_item:
        return 0, 0

    base_keys = {
        _pc_sq_key_for_merge(base.category, sq)
        for _, sq in _pc_iter_wear_sqs(base)
    }

    added = 0
    skipped = 0
    for _parent_obj, sq in list(_pc_iter_wear_sqs(card)):
        key = _pc_sq_key_for_merge(card.category, sq)
        if key in base_keys:
            db.session.delete(sq)
            skipped += 1
            continue

        base_item.sizes_quantities.append(sq)
        base_keys.add(key)
        added += 1

    db.session.delete(card)
    return added, skipped


def _pc_apply_processing_company(
    card: ProductCard,
    *,
    external_id: str,
    title: str,
    inn: str,
    label: str,
    payload: dict,
    assigned_at: datetime,
) -> None:
    card.processing_info = label[:100]
    card.processing_company_external_id = external_id[:100]
    card.processing_company_title = title[:255]
    card.processing_company_inn = inn[:20]
    card.processing_company_payload = payload
    card.processing_company_assigned_at = assigned_at


def h_crm_cards():
    category = request.args.get("category")  # slug: clothes/shoes/...
    subcategory = request.args.get("subcategory")  # только для clothes
    filtered_manager_id = request.args.get("filtered_manager_id", None, type=int)
    bck = request.args.get("bck", 0, type=int)

    if not bck:
        categories_counter = {key: "…" for key in (
            "all", "clothes", "shoes", "linen", "parfum", "socks", "cosmetics", "toys"
        )}
        managers_list = []
        if current_user.role in [settings.SUPER_USER, settings.SUPER_MANAGER]:
            managers_list = (
                User.query
                .filter(
                    User.status.is_(True),
                    User.role.in_([settings.MANAGER_USER, settings.SUPER_MANAGER]),
                )
                .with_entities(User.id, User.login_name)
                .order_by(User.login_name.asc())
                .all()
            )
        return render_template("product_cards/crm/crm_main.html", **locals())

    cards = crm_get_cards(
        category=category,
        subcategory=subcategory,
        user=current_user,
        filtered_manager_id=filtered_manager_id,
    )
    buckets = split_cards_by_status(cards)
    sent_no_rd_cards = buckets["sent_no_rd"]
    sent_cards = buckets["sent"]
    in_progress_cards = buckets["in_progress"]
    in_moderation_cards = buckets["in_moderation"]
    clarification_cards = buckets["clarification"]
    approved_cards = buckets["approved"]
    rejected_cards = buckets["rejected"]
    categories_common = CATEGORIES_COMMON
    categories_counter = helper_categories_counter(cards)
    status_counter = {k: len(v) for k, v in buckets.items()}

    companies_pool = get_processing_companies()
    return jsonify({
        "status": "success",
        "htmlresponse": render_template("product_cards/crm/cards/data_block.html", **locals()),
        "categories_counter": categories_counter,
    })


def h_pc_company_stats_distribution():
    stats_ctx = _crm_build_company_stats_distribution()
    can_refresh_company_stats = current_user.role == settings.SUPER_USER
    html = render_template(
        "product_cards/crm/helpers/company_stats_distribution_body.html",
        stats=stats_ctx,
        can_refresh_company_stats=can_refresh_company_stats,
    )
    return jsonify(status="success", html=html, **{
        key: stats_ctx[key]
        for key in ("has_data", "snapshot_date", "snapshot_hour", "snapshot_at", "company_count", "cards_count")
    })


def h_pc_refresh_company_stats_snapshot():
    if current_user.role != settings.SUPER_USER:
        return jsonify(status="error", message="Запуск среза доступен только суперадмину"), 403

    try:
        result = save_product_card_company_stats_snapshot()
        stats_ctx = _crm_build_company_stats_distribution()
        html = render_template(
            "product_cards/crm/helpers/company_stats_distribution_body.html",
            stats=stats_ctx,
            can_refresh_company_stats=True,
        )
        return jsonify(
            status="success",
            message="Срез по компаниям обновлен",
            snapshot_result=result,
            html=html,
            **{
                key: stats_ctx[key]
                for key in ("has_data", "snapshot_date", "snapshot_hour", "snapshot_at", "company_count", "cards_count")
            },
        )
    except Exception:
        logger.exception("pc company stats snapshot refresh error")
        return jsonify(status="error", message="Не удалось обновить срез по компаниям"), 500


def h_pc_lazy_column():
    status_value = (request.args.get("status") or "").strip()
    category = (request.args.get("category") or "").strip() or None
    subcategory = (request.args.get("subcategory") or "").strip() or None
    company_key = (request.args.get("company_id") or "").strip() or None
    filtered_manager_id = request.args.get("filtered_manager_id", None, type=int)

    allowed = {
        ModerationStatus.SENT_NO_RD.value,
        ModerationStatus.SENT.value,
        ModerationStatus.IN_PROGRESS.value,
        ModerationStatus.IN_MODERATION.value,
        ModerationStatus.CLARIFICATION.value,
        ModerationStatus.APPROVED.value,
        ModerationStatus.REJECTED.value,
    }
    if status_value not in allowed:
        return jsonify(status="error", message="Недопустимый статус"), 400

    if category and category not in CATEGORIES_COMMON:
        return jsonify(status="error", message="Неизвестная категория"), 400
    if subcategory and not CATEGORIES_COMMON.get(category, {}).get("has_subcategory"):
        return jsonify(status="error", message="Подкатегория недоступна для выбранной категории"), 400

    cards = h_pc_move_get_cards_by_status(
        status_value=status_value,
        category=category,
        subcategory=subcategory,
        company_key=company_key,
        filtered_manager_id=filtered_manager_id,
    )
    packed = h_pc_move_pack_cards(cards)

    tpl = h_pc_move_template_for_status(status_value)
    if not tpl:
        return jsonify(status="error", message="Шаблон не найден"), 500

    ctx = {"categories_common": CATEGORIES_COMMON}

    if status_value == ModerationStatus.SENT.value:
        ctx["sent_cards"] = packed
    elif status_value == ModerationStatus.SENT_NO_RD.value:
        ctx["sent_no_rd_cards"] = packed
    elif status_value == ModerationStatus.IN_PROGRESS.value:
        ctx["in_progress_cards"] = packed
    elif status_value == ModerationStatus.IN_MODERATION.value:
        ctx["in_moderation_cards"] = packed
    elif status_value == ModerationStatus.CLARIFICATION.value:
        ctx["clarification_cards"] = packed
    elif status_value == ModerationStatus.APPROVED.value:
        ctx["approved_cards"] = packed
    elif status_value == ModerationStatus.REJECTED.value:
        ctx["rejected_cards"] = packed

    html = render_template(tpl, **ctx)

    return jsonify(
        status="success",
        qty=len(packed),
        list_html=html,
        status_value=status_value
    )


def h_pc_managers_list():
    if current_user.role not in [settings.SUPER_USER, settings.SUPER_MANAGER]:
        return json_response(status="error", message="Недостаточно прав", code=403)

    managers = (
        User.query
        .filter(
            User.status.is_(True),
            User.role.in_([settings.MANAGER_USER, settings.SUPER_MANAGER]),
        )
        .with_entities(User.id, User.login_name)
        .order_by(User.login_name.asc())
        .all()
    )

    return jsonify(
        status="success",
        managers=[
            {"id": manager.id, "login": manager.login_name or str(manager.id)}
            for manager in managers
        ],
    )


def h_pc_assign_manager(pc_id: int):
    if current_user.role not in [settings.SUPER_USER, settings.SUPER_MANAGER]:
        return json_response(status="error", message="Недостаточно прав", code=403)

    manager_id = request.form.get("manager_id", type=int)
    if not manager_id:
        payload = request.get_json(silent=True) or {}
        manager_id = payload.get("manager_id")

    try:
        manager_id = int(manager_id)
    except (TypeError, ValueError):
        return json_response(status="error", message="Выберите менеджера", code=400)

    card = ProductCard.query.filter_by(id=pc_id).first()
    if not card:
        return json_response(status="error", message="Карточка не найдена", code=404)

    blocked_statuses = {
        ModerationStatus.SENT,
        ModerationStatus.SENT_NO_RD,
        ModerationStatus.APPROVED,
        ModerationStatus.REJECTED,
    }
    if card.status in blocked_statuses:
        return json_response(
            status="error",
            message="В этом статусе нельзя назначать оператора",
            code=400,
        )

    manager = (
        User.query
        .filter(
            User.id == manager_id,
            User.status.is_(True),
            User.role.in_([settings.MANAGER_USER, settings.SUPER_MANAGER]),
        )
        .with_entities(User.id, User.login_name)
        .first()
    )
    if not manager:
        return json_response(status="error", message="Менеджер не найден", code=404)

    old_manager_login = card.manager.login_name if card.manager else "не назначен"
    new_manager_login = manager.login_name or str(manager.id)

    if card.manager_id == manager.id:
        return jsonify(
            status="success",
            message=f"Карточка №{pc_id} уже закреплена за {new_manager_login}",
            card_id=pc_id,
            manager_id=manager.id,
            manager_login=new_manager_login,
        )

    try:
        dt_str = datetime.now().strftime("%d-%m-%Y %H:%M:%S")
        actor_login = getattr(current_user, "login_name", "") or str(current_user.id)
        card.manager_id = manager.id
        card.card_log = h_append_card_log(
            card.card_log,
            f"\n{dt_str} {actor_login} назначил оператора: {old_manager_login} -> {new_manager_login};",
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("DB error in h_pc_assign_manager")
        return json_response(status="error", message="Ошибка назначения менеджера", code=500)

    return jsonify(
        status="success",
        message=f"Карточка №{pc_id} закреплена за {new_manager_login}",
        card_id=pc_id,
        manager_id=manager.id,
        manager_login=new_manager_login,
    )


def h_pc_bulk_assign_manager():
    if current_user.role not in [settings.SUPER_USER, settings.SUPER_MANAGER]:
        return json_response(status="error", message="Недостаточно прав", code=403)

    raw_ids = request.form.getlist("card_ids[]") or request.form.getlist("card_ids")
    manager_id = request.form.get("manager_id", type=int)
    category = (request.form.get("category") or "").strip() or None
    subcategory = (request.form.get("subcategory") or "").strip() or None
    filtered_manager_id = request.form.get("filtered_manager_id", None, type=int)

    if not manager_id:
        return jsonify({"status": "error", "message": "Выберите оператора"}), 400

    try:
        card_ids = []
        for raw_id in raw_ids:
            raw_id = str(raw_id).strip()
            if raw_id:
                card_ids.append(int(raw_id))
    except ValueError:
        return jsonify({"status": "error", "message": "Некорректные ID карточек"}), 400

    card_ids = list(dict.fromkeys(card_ids))
    if not card_ids:
        return jsonify({"status": "error", "message": "Выберите карточки"}), 400

    manager = (
        User.query
        .filter(
            User.id == manager_id,
            User.status.is_(True),
            User.role.in_([settings.MANAGER_USER, settings.SUPER_MANAGER]),
        )
        .with_entities(User.id, User.login_name)
        .first()
    )
    if not manager:
        return jsonify({"status": "error", "message": "Оператор не найден"}), 404

    allowed_statuses = {
        ModerationStatus.IN_PROGRESS,
        ModerationStatus.IN_MODERATION,
        ModerationStatus.CLARIFICATION,
    }

    try:
        cards = (
            ProductCard.query
            .filter(ProductCard.id.in_(card_ids))
            .with_for_update(of=ProductCard)
            .all()
        )
        cards_by_id = {card.id: card for card in cards}
        missing_ids = [card_id for card_id in card_ids if card_id not in cards_by_id]
        if missing_ids:
            return jsonify({
                "status": "error",
                "message": f"Карточки не найдены: {', '.join(map(str, missing_ids))}",
            }), 404

        status_values = set()
        new_manager_login = manager.login_name or str(manager.id)
        dt_str = datetime.now().strftime("%d-%m-%Y %H:%M:%S")
        actor_login = getattr(current_user, "login_name", "") or str(current_user.id)

        for card_id in card_ids:
            card = cards_by_id[card_id]
            if card.status not in allowed_statuses:
                return jsonify({
                    "status": "error",
                    "message": f"Карточке №{card.id} в этом статусе нельзя назначать оператора",
                }), 400
            status_values.add(card.status.value if hasattr(card.status, "value") else str(card.status))

        changed_count = 0
        for card_id in card_ids:
            card = cards_by_id[card_id]
            if card.manager_id == manager.id:
                continue
            old_manager_login = card.manager.login_name if card.manager else "не назначен"
            card.manager_id = manager.id
            card.card_log = h_append_card_log(
                card.card_log,
                f"\n{dt_str} {actor_login} назначил оператора: {old_manager_login} -> {new_manager_login};",
            )
            changed_count += 1

        db.session.commit()

        updated_columns = {}
        for status_value in sorted(status_values):
            html, qty = h_pc_move_render_list_html(
                status_value,
                category=category,
                subcategory=subcategory,
                filtered_manager_id=filtered_manager_id,
            )
            updated_columns[status_value] = {"qty": qty, "list_html": html}

        return jsonify({
            "status": "success",
            "message": f"Назначено карточек: {changed_count}",
            "assigned_count": changed_count,
            "manager_id": manager.id,
            "manager_login": new_manager_login,
            "updated_columns": updated_columns,
        })

    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("pc_bulk_assign_manager db error")
        return jsonify({"status": "error", "message": "Ошибка БД"}), 500
    except Exception:
        db.session.rollback()
        logger.exception("pc_bulk_assign_manager error")
        return jsonify({"status": "error", "message": "Ошибка"}), 500


def h_pc_change_processing_company(pc_id: int):
    if current_user.role not in [settings.SUPER_USER, settings.SUPER_MANAGER, settings.MANAGER_USER]:
        return json_response(status="error", message="Недостаточно прав", code=403)

    payload = request.get_json(silent=True) or {}
    company_key = str(
        request.form.get("company_key")
        or payload.get("company_key")
        or request.form.get("company_id")
        or payload.get("company_id")
        or ""
    ).strip()

    if not company_key:
        return json_response(status="error", message="Выберите компанию", code=400)

    card = ProductCard.query.filter_by(id=pc_id).first()
    if not card:
        return json_response(status="error", message="Карточка не найдена", code=404)

    if card.status in (ModerationStatus.APPROVED, ModerationStatus.REJECTED):
        return json_response(
            status="error",
            message="Смена компании недоступна для одобренных и отмененных карточек",
            code=400,
        )
    from_status_value = card.status.value if hasattr(card.status, "value") else card.status

    owner_error = check_owner_or_admin(current_user, card)
    if owner_error:
        return json_response(status="error", message=owner_error.message, code=owner_error.status_code)

    company = _crm_find_processing_company(company_key)
    if not company:
        return json_response(status="error", message="Компания не найдена в справочнике", code=404)

    external_id = _crm_processing_company_value(company, "external_id", "id", "company_id")
    title = _crm_processing_company_value(company, "title", "name", "company_name")
    inn = _crm_processing_company_value(company, "inn", "company_idn")
    new_label = _crm_processing_company_label(inn=inn, title=title, external_id=external_id)
    old_label = card.processing_company_label or card.processing_info or "-"
    base_card = find_approved_wear_card_for_size_extension(card)
    is_extension_company_change = bool(
        base_card
        and base_card.processing_company_label
        and base_card.processing_company_label != new_label
    )

    if old_label == new_label:
        return jsonify(
            status="success",
            message=f"Компания карточки №{card.id} уже выбрана",
            card_id=card.id,
            status_value=card.status.value if hasattr(card.status, "value") else card.status,
            company={
                "key": company_key,
                "external_id": external_id,
                "inn": inn,
                "title": title,
                "label": new_label,
                "assigned_at": card.processing_company_assigned_at.strftime("%d.%m.%Y %H:%M")
                if card.processing_company_assigned_at else "",
            },
        )

    dt = datetime.now()
    manager_login = getattr(current_user, "login_name", "") or str(current_user.id)
    company_payload = {
        "manual_change": True,
        "changed_by": current_user.id,
        "changed_at": dt.isoformat(),
        "company": company,
    }

    if is_extension_company_change and not _truthy_request_flag("confirm_all_sizes_company_change", payload):
        return jsonify(
            status="confirm_required",
            message=(
                f"У клиента в основной карточке №{base_card.id} указана компания "
                f"{base_card.processing_company_label}. Если поменять компанию на {new_label}, "
                "новые размеры будут сразу слиты в основную карточку, основная карточка перейдет "
                "в статус 'На модерации', и все размеры нужно будет промодерировать заново. Продолжить?"
            ),
            card_id=card.id,
            base_card_id=base_card.id,
            base_company_label=base_card.processing_company_label,
            new_company_label=new_label,
        )

    try:
        if is_extension_company_change:
            base_old_label = base_card.processing_company_label or base_card.processing_info or "-"
            added, skipped = _pc_merge_wear_sizes_into_base(card, base_card)
            _pc_set_all_wear_sizes_approved(base_card, False)
            _pc_apply_processing_company(
                base_card,
                external_id=external_id,
                title=title,
                inn=inn,
                label=new_label,
                payload={
                    **company_payload,
                    "extension_card_id": card.id,
                    "old_company_label": base_old_label,
                },
                assigned_at=dt,
            )
            base_card.status = ModerationStatus.IN_MODERATION
            base_card.manager_id = current_user.id
            base_card.moderation_at = dt
            base_card.approved_at = None
            base_card.is_repeat_moderation = True
            base_card.card_log = h_append_card_log(
                base_card.card_log,
                (
                    f"\n{dt:%d-%m-%Y %H:%M:%S} {manager_login} сменил компанию для всех размеров: "
                    f"{base_old_label} -> {new_label}; карточка №{card.id} слита в основную "
                    f"(добавлено размеров: {added}, пропущено дублей: {skipped}); "
                    "все размеры отправлены на повторную модерацию;"
                ),
            )
            response_card = base_card
            message = (
                f"Компания основной карточки №{base_card.id} изменена. "
                "Карточка переведена на модерацию, карточка с новыми размерами удалена."
            )
        else:
            _pc_apply_processing_company(
                card,
                external_id=external_id,
                title=title,
                inn=inn,
                label=new_label,
                payload=company_payload,
                assigned_at=dt,
            )
            card.card_log = h_append_card_log(
                card.card_log,
                f"\n{dt:%d-%m-%Y %H:%M:%S} {manager_login} сменил компанию карточки: {old_label} -> {new_label};",
            )
            response_card = card
            message = f"Компания карточки №{card.id} изменена"

        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("DB error in h_pc_change_processing_company")
        return json_response(status="error", message="Ошибка смены компании", code=500)

    return jsonify(
        status="success",
        message=message,
        card_id=response_card.id,
        deleted_card_id=pc_id if is_extension_company_change else None,
        status_value=response_card.status.value if hasattr(response_card.status, "value") else response_card.status,
        reload_statuses=(
            list(dict.fromkeys([from_status_value, ModerationStatus.IN_MODERATION.value]))
            if is_extension_company_change else []
        ),
        company={
            "key": company_key,
            "external_id": external_id,
            "inn": inn,
            "title": title,
            "label": new_label,
            "assigned_at": dt.strftime("%d.%m.%Y %H:%M"),
        },
    )


def h_download_product_card(pc_id: int):
    card = (
        apply_crm_cards_scope(ProductCard.query, current_user)
        .filter(ProductCard.id == pc_id)
        .with_entities(ProductCard.id, ProductCard.user_id)
        .first()
    )
    if not card:
        flash(message="Карточка не найдена", category="error")
        return redirect(url_for('crm_d.cards'))

    user = User.query.get(card.user_id)

    return product_card_download_common(user=user, pc_id=pc_id)


def h_transfer_sent_to_in_progress():

    role = getattr(current_user, "role", None)

    allowed_roles = [settings.SUPER_USER, settings.SUPER_MANAGER, settings.MANAGER_USER]
    if role not in allowed_roles:
        return json_response(status="error", message="Недостаточно прав", code=403)

    dt = datetime.now()
    dt_str = dt.strftime("%d.%m.%Y %H:%M")

    q = ProductCard.query.filter(ProductCard.status == ModerationStatus.SENT)

    cards = q.order_by(ProductCard.id.asc()).all()

    if not cards:
        return json_response(status="error", message="Нет карточек в статусе 'Отправленные'", code=404)

    moved = 0
    try:
        for card in cards:
            card.status = ModerationStatus.IN_PROGRESS
            card.manager_id = current_user.id
            card.taken_at = dt
            card.card_log = h_append_card_log(
                card.card_log,
                f"\n{dt_str} карточка переведена в обработку массовым переносом оператором {current_user.login_name};"
            )
            moved += 1

        db.session.commit()
        # db.session.rollback()
    except Exception as e:
        db.session.rollback()
        return json_response(status="error", message=f"Ошибка переноса: {e}", code=500)

    return json_response(status="success", message=f"Перенесено карточек: {moved}", moved=moved)


def h_download_cards_companies_in_progress():

    CATEGORY_META = {
        "shoes": (CATEGORIES_COMMON["shoes"]["rel_name"], ShoesProcessor, settings.Shoes.CATEGORY),
        "clothes": (CATEGORIES_COMMON["clothes"]["rel_name"], ClothesProcessor, settings.Clothes.CATEGORY),
        "socks": (CATEGORIES_COMMON["socks"]["rel_name"], SocksProcessor, settings.Socks.CATEGORY),
        "linen": (CATEGORIES_COMMON["linen"]["rel_name"], LinenProcessor, settings.Linen.CATEGORY),
        "parfum": (CATEGORIES_COMMON["parfum"]["rel_name"], ParfumProcessor, settings.Parfum.CATEGORY),
        "cosmetics": (CATEGORIES_COMMON["cosmetics"]["rel_name"], CosmeticsProcessor, settings.Cosmetics.CATEGORY),
        "toys": (CATEGORIES_COMMON["toys"]["rel_name"], ToysProcessor, settings.Toys.CATEGORY),
    }

    # ----------------------------
    # helpers
    # ----------------------------
    def _json_error(message: str, code: int = 400):
        return jsonify(status="error", message=message), code

    def _safe_part(s: str) -> str:
        s = (s or "").strip()
        for ch in ['\\', '/', ':', '*', '?', '"', '<', '>', '|']:
            s = s.replace(ch, "_")
        return s[:180]

    def _get_manager_id_from_request() -> Optional[int]:
        mid = request.form.get("manager_id", type=int)
        if mid is None and request.is_json:
            mid = (request.json or {}).get("manager_id")
        return int(mid) if mid else None

    def _pad_rows(rows: list[list], width: int) -> list[list]:
         out = []
         for r in rows:
             r = list(r) if r is not None else []
             if len(r) < width:
                 r = r + [""] * (width - len(r))
             elif len(r) > width:
                 r = r[:width]
             out.append(r)
         return out

    def _set_autowidth_columns(worksheet, data: list[list]):
         if not data:
             return
         col_widths = {}
         for row in data:
             for c, cell in enumerate(row):
                 ln = len(str(cell)) if cell is not None else 0
                 col_widths[c] = max(col_widths.get(c, 0), ln)
         for c, w in col_widths.items():
             worksheet.set_column(c, c, min(w + 2, 80))

    def _build_category_excels(category_key: str, card_items: list[tuple[int, list]], *, flag_046: bool = False) -> \
    list[tuple[BytesIO, str]]:
        """
        Делает 0..2 XLSX файла на категорию:
          - <category>_РФ_ВНУТР.xlsx  (если есть inner)
          - <category>_ВВЕЗЕН.xlsx   (если есть outer)
        В каждой строке данных последний столбец = card_id.
        ШАПКУ НЕ МЕНЯЕМ.
        """
        rel_name, processor_cls, category_for_headers = CATEGORY_META[category_key]

        start_rows = OrdersProcessor.excel_start_data_ext(
            category=category_for_headers,
            flag_046=flag_046
        ) or []

        # ❌ УБРАТЬ: заголовок card_id в шапке не нужен
        # start_rows[0] = start_rows[0] + ["card_id"]

        rows_outer, rows_inner = [], []

        for pc_id, items in card_items:
            if not items:
                continue

            _common, outer, inner = processor_cls.prepare_ext_data(
                orders_list=items,
                flag_046=flag_046,
                has_aggr=False,
            )

            if outer:
                rows_outer.extend([list(r) + [pc_id] for r in outer])
            if inner:
                rows_inner.extend([list(r) + [pc_id] for r in inner])

        # если вообще нет строк — ничего не делаем
        if not rows_outer and not rows_inner:
            return []

        # ширина по максимуму среди реально используемых данных (шапка + outer/inner)
        width = max([len(r) for r in (start_rows + rows_outer + rows_inner)] or [0])
        start_rows_p = _pad_rows(start_rows, width) if start_rows else []
        rows_outer_p = _pad_rows(rows_outer, width)
        rows_inner_p = _pad_rows(rows_inner, width)

        files: list[tuple[BytesIO, str]] = []

        def _make_one_xlsx(sheet_title: str, data_rows: list[list], suffix: str) -> tuple[BytesIO, str]:
            output = BytesIO()
            wb = Workbook(output)
            ws = wb.add_worksheet(sheet_title)
            OrdersProcessor.add_to_excel(ws, data_rows, row=0, col=0)
            _set_autowidth_columns(ws, data_rows)
            wb.close()
            output.seek(0)

            # ✅ убрали IN_PROGRESS из имени
            fname = f"{_safe_part(category_key)}_{suffix}.xlsx"
            return output, fname

        # если inner есть — делаем отдельный файл
        if rows_inner_p:
            data = start_rows_p + rows_inner_p
            files.append(_make_one_xlsx("РФ_ВНУТР", data, "РФ_ВНУТР"))

        # если outer есть — делаем отдельный файл
        if rows_outer_p:
            data = start_rows_p + rows_outer_p
            files.append(_make_one_xlsx("ВВЕЗЕН", data, "ВВЕЗЕН"))

        return files

    # ----------------------------
    # main
    # ----------------------------
    role = getattr(current_user, "role", None)
    manager_id = _get_manager_id_from_request()

    q = ProductCard.query.filter(ProductCard.status == ModerationStatus.IN_PROGRESS)

    # manager_id применяем ТОЛЬКО для manager
    if role == settings.MANAGER_USER:
        q = q.filter(ProductCard.manager_id == (manager_id or current_user.id))

    cards: list[ProductCard] = (
        q.options(joinedload(ProductCard.creator))
         .order_by(ProductCard.id.asc())
         .all()
    )

    if not cards:
        return _json_error("Нет карточек в статусе IN_PROGRESS", 404)

    # разложение карточек по папкам компаний
    company_cards: dict[str, list[ProductCard]] = {}
    for card in cards:
        user = card.creator
        if card.processing_company_label:
            folder = f"{_safe_part(card.processing_company_inn)} {_safe_part(card.processing_company_title)}".strip()
            company_cards.setdefault(folder or "БЕЗ_КОМПАНИИ", []).append(card)
        else:
            owner_label = user.login_name if user else str(card.user_id or card.id)
            folder = f"БЕЗ_КОМПАНИИ/{_safe_part(owner_label)}"
            company_cards.setdefault(folder, []).append(card)

    dt = datetime.now()
    dt_str = dt.strftime("%d.%m.%Y %H:%M")
    is_manager = (role in [settings.MANAGER_USER, settings.SUPER_MANAGER])

    outer_zip = BytesIO()
    wrote_anything = False

    try:
        with zipfile.ZipFile(outer_zip, "w", zipfile.ZIP_DEFLATED) as zf:
            for folder, cards_in_company in company_cards.items():
                by_cat: dict[str, list[tuple[int, list]]] = {}

                for card in cards_in_company:
                    cat_key = card.category
                    if cat_key not in CATEGORY_META:
                        continue

                    rel_name, _processor_cls, _headers_cat = CATEGORY_META[cat_key]
                    items = getattr(card, rel_name)  # rel_name из CATEGORIES_COMMON
                    by_cat.setdefault(cat_key, []).append((card.id, items))

                for cat_key, card_items in by_cat.items():
                    excel_files = _build_category_excels(cat_key, card_items, flag_046=False)

                    for xlsx_io, fname in excel_files:
                        xlsx_io.seek(0)
                        zf.writestr(f"{folder}/{fname}", xlsx_io.read())
                        wrote_anything = True

            # если менеджер — переводим статус и лог
            if is_manager:
                for card in cards:
                    card.status = ModerationStatus.IN_MODERATION
                    card.moderation_at = dt
                    card.card_log = h_append_card_log(
                        card.card_log,
                        f"\n{dt_str} карточка переведена на модерацию оператором {current_user.login_name};"
                    )

        outer_zip.seek(0)

        if not wrote_anything:
            # чтобы не скачивался пустой архив
            db.session.rollback()
            return _json_error(
                "Нечего выгружать: категории карточек не распознаны или данные пустые",
                422
            )

        if is_manager:
            db.session.commit()

    except Exception as e:
        db.session.rollback()
        return _json_error(f"Ошибка формирования архива: {e}", 500)

    filename = f"cards_in_progress_{dt.strftime('%Y%m%d_%H%M')}.zip"

    resp = send_file(
        outer_zip,
        mimetype="application/zip",
        as_attachment=True,
        download_name=filename,
    )

    # ✅ если переводили в модерацию — сообщаем фронту
    if is_manager:
        resp.headers["X-PC-Moved"] = "1"
        resp.headers["X-PC-Moved-From"] = ModerationStatus.IN_PROGRESS.value
        resp.headers["X-PC-Moved-To"] = ModerationStatus.IN_MODERATION.value

    return resp


def h_download_cards_companies_by_status():
    status_str = request.args.get("status")

    if not status_str:
        return jsonify(
            status="error",
            message="Не указан статус"
        ), 400

    try:
        status = ModerationStatus(status_str)
        if status in (ModerationStatus.CREATED, ModerationStatus.PARTIALLY_APPROVED):
            raise ValueError()
    except ValueError:
        return jsonify(
            status="error",
            message="Некорректный статус"
        ), 400

    CATEGORY_META = {
        "shoes": (CATEGORIES_COMMON["shoes"]["rel_name"], ShoesProcessor, settings.Shoes.CATEGORY),
        "clothes": (CATEGORIES_COMMON["clothes"]["rel_name"], ClothesProcessor, settings.Clothes.CATEGORY),
        "socks": (CATEGORIES_COMMON["socks"]["rel_name"], SocksProcessor, settings.Socks.CATEGORY),
        "linen": (CATEGORIES_COMMON["linen"]["rel_name"], LinenProcessor, settings.Linen.CATEGORY),
        "parfum": (CATEGORIES_COMMON["parfum"]["rel_name"], ParfumProcessor, settings.Parfum.CATEGORY),
        "cosmetics": (CATEGORIES_COMMON["cosmetics"]["rel_name"], CosmeticsProcessor, settings.Cosmetics.CATEGORY),
        "toys": (CATEGORIES_COMMON["toys"]["rel_name"], ToysProcessor, settings.Toys.CATEGORY),
    }

    def _json_error(message: str, code: int = 400):
        return jsonify(status="error", message=message), code

    def _safe_part(s: str) -> str:
        s = (s or "").strip()
        for ch in ['\\', '/', ':', '*', '?', '"', '<', '>', '|']:
            s = s.replace(ch, "_")
        return s[:180]

    def _pad_rows(rows: list[list], width: int) -> list[list]:
        out = []
        for r in rows:
            r = list(r) if r is not None else []
            if len(r) < width:
                r = r + [""] * (width - len(r))
            elif len(r) > width:
                r = r[:width]
            out.append(r)
        return out

    def _set_autowidth_columns(worksheet, data: list[list]):
        if not data:
            return
        col_widths = {}
        for row in data:
            for c, cell in enumerate(row):
                ln = len(str(cell)) if cell is not None else 0
                col_widths[c] = max(col_widths.get(c, 0), ln)
        for c, w in col_widths.items():
            worksheet.set_column(c, c, min(w + 2, 80))

    def _build_category_excels(category_key: str, card_items: list[tuple[int, list]], *, flag_046: bool = False) -> list[tuple[BytesIO, str]]:
        rel_name, processor_cls, category_for_headers = CATEGORY_META[category_key]

        start_rows = OrdersProcessor.excel_start_data_ext(
            category=category_for_headers,
            flag_046=flag_046
        ) or []

        rows_outer, rows_inner = [], []

        for pc_id, items in card_items:
            if not items:
                continue

            _common, outer, inner = processor_cls.prepare_ext_data(
                orders_list=items,
                flag_046=flag_046,
                has_aggr=False,
            )

            if outer:
                rows_outer.extend([list(r) + [pc_id] for r in outer])
            if inner:
                rows_inner.extend([list(r) + [pc_id] for r in inner])

        if not rows_outer and not rows_inner:
            return []

        width = max([len(r) for r in (start_rows + rows_outer + rows_inner)] or [0])
        start_rows_p = _pad_rows(start_rows, width) if start_rows else []
        rows_outer_p = _pad_rows(rows_outer, width)
        rows_inner_p = _pad_rows(rows_inner, width)

        files: list[tuple[BytesIO, str]] = []

        def _make_one_xlsx(sheet_title: str, data_rows: list[list], suffix: str) -> tuple[BytesIO, str]:
            output = BytesIO()
            wb = Workbook(output)
            ws = wb.add_worksheet(sheet_title)
            OrdersProcessor.add_to_excel(ws, data_rows, row=0, col=0)
            _set_autowidth_columns(ws, data_rows)
            wb.close()
            output.seek(0)
            # ✅ без IN_PROGRESS в имени
            fname = f"{_safe_part(category_key)}_{suffix}.xlsx"
            return output, fname

        if rows_inner_p:
            files.append(_make_one_xlsx("РФ_ВНУТР", start_rows_p + rows_inner_p, "РФ_ВНУТР"))
        if rows_outer_p:
            files.append(_make_one_xlsx("ВВЕЗЕН", start_rows_p + rows_outer_p, "ВВЕЗЕН"))

        return files

    # --- main ---
    q = ProductCard.query.filter(ProductCard.status == status)

    # ограничение ТОЛЬКО для менеджера
    if current_user.role == settings.MANAGER_USER and status not in [ModerationStatus.SENT, ModerationStatus.SENT_NO_RD]:
        q = q.filter(ProductCard.manager_id == current_user.id)

    # (пока) правила доступа/фильтрации оставь как у вас принято.
    # Если нужно — потом добавите роли как обсуждали ранее.

    cards: list[ProductCard] = (
        q.options(joinedload(ProductCard.creator))
         .order_by(ProductCard.id.asc())
         .all()
    )
    if not cards:
        return _json_error(f"Нет карточек в статусе {status.value}", 404)

    company_cards: dict[str, list[ProductCard]] = {}
    for card in cards:
        user = card.creator
        if card.processing_company_label:
            folder = f"{_safe_part(card.processing_company_inn)} {_safe_part(card.processing_company_title)}".strip()
            company_cards.setdefault(folder or "БЕЗ_КОМПАНИИ", []).append(card)
        else:
            owner_label = user.login_name if user else str(card.user_id or card.id)
            folder = f"БЕЗ_КОМПАНИИ/{_safe_part(owner_label)}"
            company_cards.setdefault(folder, []).append(card)

    dt = datetime.now()
    outer_zip = BytesIO()
    wrote_anything = False

    try:
        with zipfile.ZipFile(outer_zip, "w", zipfile.ZIP_DEFLATED) as zf:
            for folder, cards_in_company in company_cards.items():
                by_cat: dict[str, list[tuple[int, list]]] = {}

                for card in cards_in_company:
                    cat_key = card.category
                    if cat_key not in CATEGORY_META:
                        continue
                    rel_name, _processor_cls, _headers_cat = CATEGORY_META[cat_key]
                    items = getattr(card, rel_name)
                    by_cat.setdefault(cat_key, []).append((card.id, items))

                for cat_key, card_items in by_cat.items():
                    excel_files = _build_category_excels(cat_key, card_items, flag_046=False)
                    for xlsx_io, fname in excel_files:
                        xlsx_io.seek(0)
                        zf.writestr(f"{folder}/{fname}", xlsx_io.read())
                        wrote_anything = True

        outer_zip.seek(0)

        if not wrote_anything:
            return _json_error("Нечего выгружать: данные пустые", 422)

    except Exception as e:
        return _json_error(f"Ошибка формирования архива: {e}", 500)

    filename = f"cards_{status.value}_{dt.strftime('%Y%m%d_%H%M')}.zip"
    return send_file(
        outer_zip,
        mimetype="application/zip",
        as_attachment=True,
        download_name=filename,
    )


def h_pc_take_card_to_processing(pc_id: int):
    category = request.form.get("category") or None
    subcategory = request.form.get("subcategory") or None
    filtered_manager_id = request.form.get("filtered_manager_id", None, type=int)

    dt = datetime.now()
    dt_str = dt.strftime("%d-%m-%Y %H:%M:%S")
    manager_login = getattr(current_user, "login_name", "") or str(current_user.id)
    log_line = f"\n{dt_str} взял {manager_login};"

    try:
        # --- 1. Предварительная проверка карточки ---
        card = (
            ProductCard.query
            .filter(
                ProductCard.id == pc_id,
                ProductCard.manager_id.is_(None),
                ProductCard.status.in_([ModerationStatus.SENT, ModerationStatus.SENT_NO_RD]),
            )
            .first()
        )

        if not card:
            return json_response(
                message="Карточка уже взята в работу или не находится в статусах 'Отправлена' / 'Отправлена без РД'",
                status="error",
                code=400
            )

        from_status = card.status.value  # "sent" или "sent_no_rd"

        # --- 2. Проверка РД для SENT_NO_RD ---
        if card.status == ModerationStatus.SENT_NO_RD and not card_has_rd(card):
            return json_response(
                message="Нельзя взять карточку в работу: для статуса 'Отправлена без РД' необходимо добавить РД в карточку.",
                status="error",
                code=400
            )

        # --- 3. Атомарное обновление (защита от гонок) ---
        updated = (
            ProductCard.query
            .filter(
                ProductCard.id == pc_id,
                ProductCard.manager_id.is_(None),
                ProductCard.status.in_([ModerationStatus.SENT, ModerationStatus.SENT_NO_RD]),
            )
            .update(
                {
                    ProductCard.status: ModerationStatus.IN_PROGRESS,
                    ProductCard.manager_id: current_user.id,
                    ProductCard.taken_at: dt,
                    ProductCard.card_log: func.right(
                        func.coalesce(ProductCard.card_log, "") + log_line,
                        settings.ProducCards.MAX_LOG
                    ),
                },
                synchronize_session=False
            )
        )

        if updated != 1:
            return json_response(
                message="Карточку уже забрал другой оператор",
                status="error",
                code=409
            )

        db.session.commit()

        # --- 4. Перерендер колонок ---
        cards = crm_get_cards(
            category=category,
            subcategory=subcategory,
            user=current_user,
            filtered_manager_id=filtered_manager_id,
        )
        buckets = split_cards_by_status(cards)

        sent_cards = buckets.get(ModerationStatus.SENT.value, [])
        sent_no_rd_cards = buckets.get(ModerationStatus.SENT_NO_RD.value, [])
        in_progress_cards = buckets.get(ModerationStatus.IN_PROGRESS.value, [])

        from_qty = len(sent_cards) if from_status == ModerationStatus.SENT.value else len(sent_no_rd_cards)

        if from_status == ModerationStatus.SENT.value:
            from_list_html = render_template(
                "product_cards/crm/cards/updated_stages/_sent_list.html",
                sent_cards=sent_cards,
                categories_common=CATEGORIES_COMMON,
            )
        else:
            from_list_html = render_template(
                "product_cards/crm/cards/updated_stages/_sent_no_rd_list.html",
                sent_no_rd_cards=sent_no_rd_cards,
                categories_common=CATEGORIES_COMMON,
            )

        to_list_html = render_template(
            "product_cards/crm/cards/updated_stages/_in_progress_list.html",
            in_progress_cards=in_progress_cards,
            categories_common=CATEGORIES_COMMON,
        )

        return json_response(
            status="success",
            message=f"Карточка №{pc_id} закреплена за оператором {manager_login}",

            from_status=from_status,
            from_qty=from_qty,
            from_list_html=from_list_html,

            to_status=ModerationStatus.IN_PROGRESS.value,
            to_qty=len(in_progress_cards),
            to_list_html=to_list_html,
        )

    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("DB error in pc_take_card_to_processing")
        return json_response(message="Ошибка БД", status="error", code=500)

    except Exception:
        db.session.rollback()
        logger.exception("Unexpected error in pc_take_card_to_processing")
        return json_response(message="Неизвестная ошибка", status="error", code=500)


def h_pc_move_finalize_approval(card: ProductCard):
    """Одобряет позиции и объединяет размеры; транзакцию завершает вызывающий код."""
    pc_id = card.id

    def _dt():
        dt = datetime.now()
        return dt, dt.strftime("%d-%m-%Y %H:%M:%S")

    def _manager_login():
        return getattr(current_user, "login_name", "") or str(current_user.id)

    def _sq_key(card: ProductCard, sq) -> tuple:
        # ключ уникальности размера (как у тебя в extract_card_main_and_sizes)
        if card.category in (settings.Clothes.CATEGORY_PROCESS, settings.Socks.CATEGORY_PROCESS):
            return (sq.size, getattr(sq, "size_type", None))
        if card.category == settings.Linen.CATEGORY_PROCESS:
            return (sq.size, getattr(sq, "unit", None))
        # shoes
        return (sq.size,)

    def _iter_sqs(card: ProductCard):
        # отдаёт сами объекты sq (не dict)
        if card.category == settings.Clothes.CATEGORY_PROCESS:
            for c in card.clothes:
                for sq in c.sizes_quantities:
                    yield c, sq
        elif card.category == settings.Socks.CATEGORY_PROCESS:
            for s in card.socks:
                for sq in s.sizes_quantities:
                    yield s, sq
        elif card.category == settings.Shoes.CATEGORY_PROCESS:
            for sh in card.shoes:
                for sq in sh.sizes_quantities:
                    yield sh, sq
        elif card.category == settings.Linen.CATEGORY_PROCESS:
            for l in card.linen:
                for sq in l.sizes_quantities:
                    yield l, sq

    def _card_has_any_sizes(card: ProductCard) -> bool:
        for _, _sq in _iter_sqs(card):
            return True
        return False

    def _set_all_sizes_approved(card: ProductCard) -> None:
        if card.category == settings.Linen.CATEGORY_PROCESS:
            for l in card.linen:
                if l.set_items and hasattr(l, "is_approved"):
                    l.is_approved = True
        for _, sq in _iter_sqs(card):
            if hasattr(sq, "is_approved"):
                sq.is_approved = True

    def _find_base_card_same_article(card: ProductCard):
        """
        Ищем базовую карточку ЭТОГО ЖЕ пользователя по article + color
        (+ subcategory для clothes), но только среди статуса APPROVED.
        Берём самую раннюю (created_at asc) — это будет "основная".
        """
        cfg = CATEGORIES_COMMON.get(card.category)
        if not cfg:
            return None

        model = cfg["model"]
        rel_name = cfg["rel_name"]

        items = getattr(card, rel_name) or []
        main = items[0] if items else None
        if not main or not getattr(main, "article", None):
            return None

        allowed_statuses = (ModerationStatus.APPROVED,)

        q = (
            db.session.query(ProductCard)
            .join(model, ProductCard.id == model.card_id)
            .filter(
                ProductCard.id != card.id,
                ProductCard.user_id == card.user_id,
                ProductCard.category == card.category,
                ProductCard.status.in_(allowed_statuses),
                model.article == main.article,
            )
            .order_by(ProductCard.created_at.asc())
        )

        if hasattr(model, "color"):
            q = q.filter(model.color == getattr(main, "color", None))

        if cfg.get("has_subcategory") and hasattr(model, "subcategory"):
            q = q.filter(model.subcategory == getattr(main, "subcategory", None))

        return q.first()

    def _merge_sizes_into_base_and_delete(card: ProductCard, base: ProductCard) -> int:
        """
        Переносим недостающие sizes_quantities из card в base.
        Перенос делаем APPEND в base_item.sizes_quantities (SQLAlchemy перевесит FK).
        Дубликаты (по ключу) из card удаляем, чтобы не плодить мусор.
        Возвращаем число ДОБАВЛЕННЫХ.
        """
        cfg = CATEGORIES_COMMON.get(base.category)
        if not cfg:
            return 0

        rel_name = cfg["rel_name"]
        base_items = getattr(base, rel_name) or []
        base_item = base_items[0] if base_items else None
        if not base_item:
            return 0

        # существующие ключи в базе
        base_keys = set()
        for _, sq in _iter_sqs(base):
            base_keys.add(_sq_key(base, sq))

        added = 0

        # переносим из card
        for parent_obj, sq in list(_iter_sqs(card)):  # list() чтобы безопасно менять коллекции
            k = _sq_key(card, sq)

            if k in base_keys:
                # такой размер уже есть в базе -> можно просто удалить sq из новой карточки
                # (чтобы при delete(card) не тащить дубль)
                db.session.delete(sq)
                continue

            # перенос: append на базовый parent
            base_item.sizes_quantities.append(sq)
            if hasattr(sq, "is_approved"):
                sq.is_approved = True

            base_keys.add(k)
            added += 1

        # добиваем approved на базе (на всякий)
        _set_all_sizes_approved(base)

        # если нужно, можно обновить статус базы (часто логично)
        # base.status = ModerationStatus.APPROVED
        # if not base.approved_at:
        #     base.approved_at = datetime.now()

        # удаляем карточку-источник
        db.session.delete(card)
        return added

    merge_info = None
    wear_categories = {
        settings.Clothes.CATEGORY_PROCESS,
        settings.Shoes.CATEGORY_PROCESS,
        settings.Linen.CATEGORY_PROCESS,
        settings.Socks.CATEGORY_PROCESS,
    }
    if card.category in wear_categories:
        base = _find_base_card_same_article(card)

        # условие: "если по артикулу есть уже какие-то размеры" -> base существует и у неё есть размеры
        if base and _card_has_any_sizes(base):
            dt, dt_str = _dt()
            mgr = _manager_login()

            added = _merge_sizes_into_base_and_delete(card, base)

            # лог в base
            base.card_log = h_append_card_log(
                base.card_log,
                f"\n{dt_str} добавлены размеры из карточки №{pc_id} (перенесено: {added}) оператором {mgr};"
            )

            # лог в card (успеваем записать до delete) — полезно для аудита
            # card.card_log = h_append_card_log(
            #     card.card_log,
            #     f"\n{dt_str} карточка объединена с карточкой №{base.id} и удалена оператором {mgr};"
            # )

            merge_info = {"base_id": base.id, "added": added}
        else:
            # нет base с размерами -> просто approve sizes на этой карточке
            dt, dt_str = _dt()
            mgr = _manager_login()

            _set_all_sizes_approved(card)
            card.card_log = h_append_card_log(
                card.card_log,
                f"\n{dt_str} все размеры помечены как одобренные оператором {mgr};"
            )
    else:
        cfg = CATEGORIES_COMMON.get(card.category)
        rel_name = cfg.get("rel_name") if cfg else ""
        for unit in getattr(card, rel_name, []) or []:
            if hasattr(unit, "is_approved"):
                unit.is_approved = True
        dt, dt_str = _dt()
        mgr = _manager_login()
        card.card_log = h_append_card_log(
            card.card_log,
            f"\n{dt_str} позиция карточки помечена как одобренная оператором {mgr};"
        )

    return merge_info


def h_pc_move_card(pc_id: int):
    target = (request.form.get("target") or "").strip()
    reject_reason = (request.form.get("reject_reason") or "").strip()

    # фильтры (протаскиваем!)
    category = (request.form.get("category") or "").strip() or None
    subcategory = (request.form.get("subcategory") or "").strip() or None
    filtered_manager_id = request.form.get("filtered_manager_id", None, type=int)

    try:
        card = ProductCard.query.filter_by(id=pc_id).first()
        if not card:
            return jsonify({"status": "error", "message": "Карточка не найдена"}), 404

        from_status = card.status.value if hasattr(card.status, "value") else str(card.status)
        is_sent_no_rd_to_clarification = (
            from_status == ModerationStatus.SENT_NO_RD.value
            and target == ModerationStatus.CLARIFICATION.value
        )

        # SENT не двигаем этим методом
        if from_status == ModerationStatus.SENT.value or (
            from_status == ModerationStatus.SENT_NO_RD.value
            and not is_sent_no_rd_to_clarification
        ):
            return jsonify({"status": "error", "message": "Карточка в 'Отправленные' берётся отдельной кнопкой"}), 400

        if is_sent_no_rd_to_clarification:
            if card.manager_id is not None:
                return jsonify({"status": "error", "message": "Карточка уже взята в работу"}), 409
            if not card_has_rd(card):
                return jsonify({
                    "status": "error",
                    "message": (
                        "Нельзя отправить карточку на уточнение: для статуса "
                        "'Отправлена без РД' необходимо добавить РД в карточку."
                    ),
                }), 400

        # 1) матрица переходов
        if not validate_transition(from_status, target):
            return jsonify({"status": "error", "message": f"Нельзя переместить из '{from_status}' в '{target}'"}), 400

        # 2) владелец / админ
        if not is_sent_no_rd_to_clarification:
            err = check_owner_or_admin(current_user, card)
            if err:
                return jsonify({"status": "error", "message": err.message}), err.status_code

        # 3) особые правила
        err = check_special_rules(current_user, card, target)
        if err:
            return jsonify({"status": "error", "message": err.message}), err.status_code

        if is_sent_no_rd_to_clarification:
            card.manager_id = current_user.id
            if not card.taken_at:
                card.taken_at = datetime.now()

        # 4) меняем статус + тайминги + базовый лог
        try:
            h_pc_move_apply_status_transition(card, target, reject_reason=reject_reason)
        except PermissionError as e:
            db.session.rollback()
            return jsonify({"status": "error", "message": str(e)}), 403
        except ValueError as e:
            db.session.rollback()
            return jsonify({"status": "error", "message": str(e)}), 400

        # 5) спец-логика при APPROVED: merge sizes или approve sizes
        merge_info = None
        if target == ModerationStatus.APPROVED.value:
            merge_info = h_pc_move_finalize_approval(card)

        db.session.commit()

        heavy = {
            ModerationStatus.APPROVED.value,
            ModerationStatus.REJECTED.value,
        }

        from_html, from_qty = h_pc_move_render_list_html(
            from_status,
            category=category,
            subcategory=subcategory,
            filtered_manager_id=filtered_manager_id,
        )

        resp = {
            "status": "success",
            "from": from_status,
            "to": target,
            "from_qty": from_qty,
            "from_list_html": from_html,
            "to_is_heavy": (target in heavy),
        }

        if merge_info:
            resp["message"] = (
                f"Карточка объединена: размеры перенесены в карточку №{merge_info['base_id']} "
                f"(добавлено: {merge_info['added']}), текущая карточка удалена."
            )
            resp["merged_to_card_id"] = merge_info["base_id"]

        if target not in heavy:
            to_html, to_qty = h_pc_move_render_list_html(
                target,
                category=category,
                subcategory=subcategory,
                filtered_manager_id=filtered_manager_id,
            )
            resp.update({
                "to_qty": to_qty,
                "to_list_html": to_html,
            })

        return jsonify(resp)

    except SQLAlchemyError:
        db.session.rollback()
        return jsonify({"status": "error", "message": "Ошибка БД"}), 500
    except Exception:
        db.session.rollback()
        logger.exception("pc_move_card error")
        return jsonify({"status": "error", "message": "Ошибка"}), 500


def h_pc_bulk_move_cards():
    raw_ids = request.form.getlist("card_ids[]") or request.form.getlist("card_ids")
    target = (request.form.get("target") or "").strip()
    reject_reason = (request.form.get("reject_reason") or "").strip()
    category = (request.form.get("category") or "").strip() or None
    subcategory = (request.form.get("subcategory") or "").strip() or None
    filtered_manager_id = request.form.get("filtered_manager_id", None, type=int)

    allowed_bulk_transitions = {
        (ModerationStatus.CLARIFICATION.value, ModerationStatus.IN_MODERATION.value),
        (ModerationStatus.IN_MODERATION.value, ModerationStatus.APPROVED.value),
    }

    try:
        card_ids = []
        for raw_id in raw_ids:
            raw_id = str(raw_id).strip()
            if not raw_id:
                continue
            card_ids.append(int(raw_id))
    except ValueError:
        return jsonify({"status": "error", "message": "Некорректные ID карточек"}), 400

    # Убираем повторяющиеся ID, сохраняя порядок выбора.
    card_ids = list(dict.fromkeys(card_ids))
    if not card_ids:
        return jsonify({"status": "error", "message": "Выберите карточки"}), 400

    if not target:
        return jsonify({"status": "error", "message": "Не указан целевой статус"}), 400

    try:
        cards = (
            ProductCard.query
            .filter(ProductCard.id.in_(card_ids))
            .with_for_update(of=ProductCard)
            .all()
        )
        cards_by_id = {card.id: card for card in cards}
        missing_ids = [card_id for card_id in card_ids if card_id not in cards_by_id]
        if missing_ids:
            return jsonify({
                "status": "error",
                "message": f"Карточки не найдены: {', '.join(map(str, missing_ids))}",
            }), 404

        from_statuses = set()
        for card_id in card_ids:
            card = cards_by_id[card_id]
            from_status = card.status.value if hasattr(card.status, "value") else str(card.status)
            from_statuses.add(from_status)

            if (from_status, target) not in allowed_bulk_transitions:
                return jsonify({
                    "status": "error",
                    "message": f"Массовый перенос из '{from_status}' в '{target}' сейчас не разрешен",
                }), 400

            if not validate_transition(from_status, target):
                return jsonify({
                    "status": "error",
                    "message": f"Нельзя переместить карточку #{card.id} из '{from_status}' в '{target}'",
                }), 400

            err = check_owner_or_admin(current_user, card)
            if err:
                return jsonify({"status": "error", "message": f"#{card.id}: {err.message}"}), err.status_code

            err = check_special_rules(current_user, card, target)
            if err:
                return jsonify({"status": "error", "message": f"#{card.id}: {err.message}"}), err.status_code

        for card_id in card_ids:
            card = cards_by_id[card_id]
            h_pc_move_apply_status_transition(card, target, reject_reason=reject_reason)
            if target == ModerationStatus.APPROVED.value:
                h_pc_move_finalize_approval(card)
                db.session.flush()

        db.session.commit()

        updated_columns = {}
        for status_value in sorted(from_statuses | {target}):
            html, qty = h_pc_move_render_list_html(
                status_value,
                category=category,
                subcategory=subcategory,
                filtered_manager_id=filtered_manager_id,
            )
            updated_columns[status_value] = {
                "qty": qty,
                "list_html": html,
            }

        return jsonify({
            "status": "success",
            "message": (f"Одобрено карточек: {len(card_ids)}" if target == ModerationStatus.APPROVED.value
                        else f"Перенесено на модерацию: {len(card_ids)}"),
            "moved_count": len(card_ids),
            "from_statuses": sorted(from_statuses),
            "to": target,
            "updated_columns": updated_columns,
        })

    except PermissionError as e:
        db.session.rollback()
        return jsonify({"status": "error", "message": str(e)}), 403
    except ValueError as e:
        db.session.rollback()
        return jsonify({"status": "error", "message": str(e)}), 400
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("pc_bulk_move_cards db error")
        return jsonify({"status": "error", "message": "Ошибка БД"}), 500
    except Exception:
        db.session.rollback()
        logger.exception("pc_bulk_move_cards error")
        return jsonify({"status": "error", "message": "Ошибка"}), 500


def h_pc_cards(pc_id: int):
    if current_user.role not in ('supermanager', 'markineris_admin', 'superuser') and not is_at2_admin_user(current_user):
        return jsonify(status="error", message="Нет доступа"), 403

    card = get_crm_card_for_user(pc_id, current_user)
    if not card:
        return jsonify(status="error", message="Карточка не найдена"), 404

    return jsonify(
        status="success",
        logs=card.card_log or ""
    )


def h_search_crm_card():
    mode = (request.form.get("search_mode") or "id").strip().lower()
    q = (request.form.get("q") or "").strip()

    allowed_statuses = {
        ModerationStatus.SENT.value,
        ModerationStatus.SENT_NO_RD.value,
        ModerationStatus.IN_PROGRESS.value,
        ModerationStatus.IN_MODERATION.value,
        ModerationStatus.CLARIFICATION.value,
        ModerationStatus.APPROVED.value,
        ModerationStatus.REJECTED.value,
    }

    # --- 1) Поиск по ID (как раньше) ---
    if mode == "id":
        if not q.isdigit():
            return jsonify(status="error", message="Введите номер карточки"), 400

        pc_id = int(q)

        card = (
            apply_crm_cards_scope(ProductCard.query, current_user)
            .options(joinedload(ProductCard.creator), joinedload(ProductCard.manager))
            .filter(ProductCard.id == pc_id)
            .first()
        )
        if not card:
            return jsonify(status="error", message=f"Карточка №{pc_id} не найдена"), 404

        st = card.status.value if hasattr(card.status, "value") else str(card.status)

        if st not in allowed_statuses:
            return jsonify(status="error", message="Карточка не находится в CRM-статусах"), 400

        if getattr(current_user, "role", None) == "manager":
            if st not in [ModerationStatus.SENT.value, ModerationStatus.SENT_NO_RD.value] and card.manager_id != current_user.id:
                return jsonify(status="error", message="Карточка закреплена за другим оператором"), 403

        tpl = h_pc_move_template_for_status(st)
        if not tpl:
            return jsonify(status="error", message="Шаблон статуса не найден"), 500

        packed = h_pc_move_pack_cards([card])
        one = packed[0]

        ctx = {"categories_common": CATEGORIES_COMMON}
        key = h_cards_ctx_key_for_status(st)
        if key:
            ctx[key] = [one]

        html = render_template(tpl, **ctx)

        return jsonify(
            status="success",
            found_count=1,
            html=(
                f"<div class='mb-2'><b>Статус:</b> "
                f"<u>{MODERATION_STATUS_TITLES.get(st, st)}</u></div>{html}"
            ),
        )

    # --- 2) Поиск по артикулу / trademark ---
    if mode == "article":
        if not q:
            return jsonify(status="error", message="Введите артикул или торговую марку"), 400

        ids = h_find_card_ids_by_article_or_tm(q)
        if not ids:
            return jsonify(status="error", message="Ничего не найдено"), 404

        cards = (
            apply_crm_cards_scope(ProductCard.query, current_user)
            .options(joinedload(ProductCard.creator), joinedload(ProductCard.manager))
            .filter(ProductCard.id.in_(ids))
            .all()
        )

        # фильтр CRM-статусов
        cards = [
            c for c in cards
            if (c.status.value if hasattr(c.status, "value") else str(c.status)) in allowed_statuses
        ]
        if not cards:
            return jsonify(status="error", message="Найденные карточки не находятся в CRM-статусах"), 400

        # права менеджера: SENT можно, остальное — только своё
        if getattr(current_user, "role", None) == settings.MANAGER_USER:
            filtered = []
            for c in cards:
                st = c.status.value if hasattr(c.status, "value") else str(c.status)
                if st in [ModerationStatus.SENT.value, ModerationStatus.SENT_NO_RD.value] or c.manager_id == current_user.id:
                    filtered.append(c)
            cards = filtered
            if not cards:
                return jsonify(status="error", message="Все найденные карточки закреплены за другими операторами"), 403

        packed = h_pc_move_pack_cards(cards)

        # группируем по статусам и рендерим блоками
        order = [
            ModerationStatus.SENT.value,
            ModerationStatus.SENT_NO_RD.value,
            ModerationStatus.IN_PROGRESS.value,
            ModerationStatus.IN_MODERATION.value,
            ModerationStatus.CLARIFICATION.value,
            ModerationStatus.APPROVED.value,
            ModerationStatus.REJECTED.value,
        ]

        by_status = {st: [] for st in order}
        for item in packed:
            by_status.setdefault(item["status"], []).append(item)

        chunks = []
        for st in order:
            items = by_status.get(st) or []
            if not items:
                continue

            tpl = h_pc_move_template_for_status(st)
            if not tpl:
                continue

            ctx = {"categories_common": CATEGORIES_COMMON}
            key = h_cards_ctx_key_for_status(st)
            if key:
                ctx[key] = items

            part_html = render_template(tpl, **ctx)
            title = MODERATION_STATUS_TITLES.get(st, st)

            chunks.append(
                f"<div class='crm-status-block'>"
                f"  <div class='mb-2'><b>Статус:</b> <u>{title}</u> "
                f"  <span class='text-muted'>({len(items)})</span></div>"
                f"  {part_html}"
                f"</div>"
            )

        html = (
            f"<div class='mb-2 text-muted'>"
            f"Поиск по артикулу/ТМ: <b>{q}</b>"
            f"</div>" + "".join(chunks)
        )

        return jsonify(status="success", found_count=len(packed), html=html)

    return jsonify(status="error", message="Некорректный режим поиска"), 400

def h_crm_reject_cards_by_rd_today():
    try:
        res = helper_reject_cards_by_rd_date_to_today()
        return jsonify(res), 200
    except Exception as e:
        db.session.rollback()
        return jsonify(status="error", message=str(e)), 500
