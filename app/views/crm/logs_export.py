"""Download the current operator board's stored order history."""

from datetime import datetime

from flask import Response, abort
from flask_login import current_user

from config import settings
from models import Order


OPERATOR_STAGE_LABELS = {
    2: "Новый заказ",
    3: "В обработке у менеджера",
    4: "Приглашение в ЭДО",
    5: "Заказ готов",
    6: "Проблема в заказе",
    7: "Проблема решена",
}


def h_export_manager_order_logs():
    if current_user.role != settings.SUPER_USER:
        abort(403)

    orders = (
        Order.query.with_entities(Order.order_idn, Order.stage, Order.order_log)
        .filter(Order.stage.in_(OPERATOR_STAGE_LABELS), Order.to_delete.is_not(True))
        .order_by(Order.stage, Order.id)
        .all()
    )
    blocks = ["Логи заказов операторской CRM"]
    for order in orders:
        blocks.append(
            f"Заказ: {order.order_idn}\n"
            f"Статус: {OPERATOR_STAGE_LABELS[order.stage]}\n"
            f"Логи:\n{(order.order_log or '').strip() or 'История действий отсутствует.'}"
        )
    if not orders:
        blocks.append("В выбранных статусах заказов нет.")
    filename = f"crm_order_logs_{datetime.now():%Y%m%d_%H%M%S}.txt"
    return Response(
        "\n\n".join(blocks) + "\n",
        content_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )
