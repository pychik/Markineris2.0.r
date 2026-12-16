"""Поиск активных заказов по email пользователя или ИНН фирмы заказа."""
import re

from flask import jsonify, render_template, request
from sqlalchemy import text

from config import settings
from models import db
from utilities.order_log import CRM_STAGE_LABELS
from utilities.sql_categories_aggregations import SQLQueryCategoriesAll


def account_search_stages(user, search_type="email", board=None):
    if getattr(user, "is_at2", False):
        return ()
    if board is None:
        board = "managers" if user.role == settings.SUPER_MANAGER else "agents"
    if board not in ("agents", "managers"):
        return ()
    if board == "agents" and user.role not in (settings.SUPER_USER, settings.MARKINERIS_ADMIN_USER):
        return ()
    roles = (settings.SUPER_USER, settings.MARKINERIS_ADMIN_USER)
    if search_type == "inn":
        roles += (settings.SUPER_MANAGER,)
    elif search_type != "email":
        return ()
    if user.role not in roles:
        return ()
    stages = (
        settings.OrderStage.NEW, settings.OrderStage.POOL,
        settings.OrderStage.MANAGER_START, settings.OrderStage.MANAGER_EDO,
        settings.OrderStage.MANAGER_PROBLEM, settings.OrderStage.MANAGER_SOLVED,
    )
    if search_type == "inn":
        stages = tuple(sorted((*stages, settings.OrderStage.MANAGER_PROCESSED)))
    if board == "managers":
        stages = tuple(stage for stage in stages if stage != settings.OrderStage.NEW)
    return stages


def get_orders_by_account(user, value, search_type="email", board=None):
    stages = account_search_stages(user, search_type, board)
    if not stages:
        return []
    predicate = "o.company_idn = :account" if search_type == "inn" else "LOWER(u.email) = LOWER(:account)"
    visibility_filter = ""
    params = {"account": value}
    if search_type == "inn" and user.role == settings.SUPER_MANAGER:
        visibility_filter += " AND (o.manager_id IS NULL OR managers.role NOT IN (:superuser_role, :moderator_role))"
        params.update(superuser_role=settings.SUPER_USER, moderator_role=settings.MARKINERIS_ADMIN_USER)
    query = text(f"""
        SELECT o.id, o.order_idn, o.stage, o.category, o.payment,
               o.user_comment, o.processing_info, o.is_moderation,
               o.manager_id, o.to_delete, o.external_problem, o.is_gtin_order,
               o.processing_company_label, o.rd_replacement_consent, o.stage_setter_name,
               o.comment_problem, o.comment_cancel, o.p_started, o.cp_created,
               o.cc_created, o.m_started, o.m_finished,
               MAX(CASE WHEN u.is_at2 THEN 1 ELSE 0 END) AS is_at2,
               MAX(orf.origin_name) AS order_file, MAX(orf.file_link) AS order_file_link,
               COALESCE(o.crm_created_at, o.created_at) AS crm_created_at,
               o.company_type, o.company_name, o.company_idn,
               MAX(managers.login_name) AS manager,
               {SQLQueryCategoriesAll.get_stmt(field='subcategory')} AS subcategory,
               {SQLQueryCategoriesAll.get_stmt(field='rows_count')} AS row_count,
               {SQLQueryCategoriesAll.get_stmt(field='marks_count')} AS pos_count,
               {SQLQueryCategoriesAll.get_stmt(field='declar_doc')} AS declar_doc,
               {SQLQueryCategoriesAll.get_stmt(field='is_rf_order')} AS is_rf_order,
               {SQLQueryCategoriesAll.get_stmt(field='has_children')} AS has_children
        FROM public.users u
        JOIN public.orders o ON o.user_id = u.id
        LEFT JOIN public.users managers ON managers.id = o.manager_id
        LEFT JOIN public.order_files orf ON orf.order_id = o.id
        {SQLQueryCategoriesAll.get_joins()}
        WHERE {predicate}
          AND o.stage IN ({','.join(str(stage) for stage in stages)})
          AND o.to_delete IS NOT TRUE{visibility_filter}
        GROUP BY o.id
        ORDER BY o.stage, crm_created_at, o.id
    """)
    return db.session.execute(query, params).fetchall()


def search_orders_by_account(user, search_type="email"):
    board = request.args.get("board")
    if board is None:
        board = "managers" if user.role == settings.SUPER_MANAGER else "agents"
    stages = account_search_stages(user, search_type, board)
    if not stages:
        return jsonify(status="danger", message="Недостаточно прав для поиска."), 403
    value = (request.form.get("account") or "").strip()
    if search_type == "inn":
        if not re.fullmatch(r"(?:[0-9]{10}|[0-9]{12})", value):
            return jsonify(status="warning", message="Введите ИНН фирмы заказа: 10 или 12 цифр."), 400
    elif len(value) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
        return jsonify(status="warning", message="Введите полный email пользователя."), 400

    from views.crm.helpers import _attach_order_chat_unread

    orders = get_orders_by_account(user, value, search_type, board)
    orders = _attach_order_chat_unread(orders, user.id)
    groups = [
        {"stage": stage, "label": "Отправлены фирме" if stage == settings.OrderStage.POOL else CRM_STAGE_LABELS[stage],
         "orders": [order for order in orders if order.stage == stage]}
        for stage in stages
    ]
    html = render_template("crm_mod_v1/helpers/account_search_results.html",
                           groups=groups, account=value, total=len(orders), search_type=search_type,
                           board=board, filtered_manager_id=request.args.get("filtered_manager_id", type=int))
    return jsonify(status="success", htmlresponse=html)
