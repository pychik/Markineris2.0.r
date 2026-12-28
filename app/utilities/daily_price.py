from decimal import Decimal
from itertools import groupby

from sqlalchemy.sql import text
from sqlalchemy.sql.elements import TextClause

from config import settings
from models import db, Price
from utilities.sql_categories_aggregations import SQLQueryCategoriesAll


def effective_price_id(client_price_id: int | None, agent_price_id: int | None, is_at2: bool) -> int | None:
    """На едином счёте действует только пакет агента, в остальных случаях приоритет у клиента."""
    return agent_price_id if is_at2 or client_price_id is None else client_price_id


def _transaction_groups(orders, prices, is_basic):
    """Заказы одного пользователя в порядке поступления в CRM. Первые два ИНН оплачиваются вместе."""
    first = []
    remaining = {}
    first_ids = []
    for order in orders:
        company = order.company_idn
        if company not in first_ids and len(first_ids) < 2:
            first_ids.append(company)
        if company in first_ids:
            first.append(order)
        else:
            remaining.setdefault(company, []).append(order)

    groups = [(first_ids, first)]
    groups.extend(([company], group) for company, group in remaining.items())
    for company_ids, group in groups:
        marks = sum(order.marks_count for order in group)
        price = _price_from_tuple(prices, is_basic, marks)
        yield company_ids, group, marks, price, round(marks * price)


def get_cocmd(user_id: int, price_id: int, order_id: str | None = None,
              start_stage: int = settings.OrderStage.NEW) -> dict:
    """Стоимость неоплаченных заказов по транзакциям. Цена марки с копейками, суммы в целых рублях."""
    orders = db.session.execute(get_unpaid_orders_stmt(
        u_id=user_id, o_id=order_id, start_stage=start_stage)).fetchall()
    prices, is_basic = _get_price_tuple_once(price_id)
    report = {'smc': sum(o.marks_count for o in orders), 'sco': len(orders), 'ao_price': 0}
    result = {'pc': {}, 'lpc': [], 'report_data': report, 'current_order': {}}
    for i, (companies, group, marks, price, amount) in enumerate(_transaction_groups(orders, prices, is_basic)):
        report['ao_price'] += amount
        order_idns = [o.order_idn for o in group]
        if i == 0:
            result['pc'] = {'company_idns': companies, 'order_idns': order_idns,
                            'marks_count': marks, 'op_cost': price, 'amount': amount}
        else:
            result['lpc'].append({'company_idn': companies[0], 'order_idns': order_idns,
                                  'lpc_marks_count': marks, 'lpc_op_cost': price, 'amount': amount})
        if order_id is not None:
            current = next((o for o in group if o.id == order_id), None)
            if current:
                result['current_order'] = {
                    'cost_type': 'lpc' if i else 'pc', 'new_idn': False, 'order_id': order_id,
                    'op_cost': price, 'order_cost': price * current.marks_count, 'marks_count': current.marks_count,
                }
    if result['current_order'] and not result['lpc']:
        result['current_order']['cost_type'] = 'pmc'
    return result


def get_unpaid_orders_stmt(u_id: int, o_id: int = None, start_stage: int = settings.OrderStage.NEW) -> TextClause:
    return text(f"""SELECT o.id as id,
                                    o.payment as payment,
                                    o.order_idn as order_idn,
                                    o.category as category,
                                    o.company_idn as company_idn,
                                    o.crm_created_at as crm_created_at,
                                    {SQLQueryCategoriesAll.get_stmt(field='marks_count')} as marks_count
                              FROM public.users u
                                  JOIN public.orders o ON o.user_id = u.id  
                                  LEFT JOIN public.users a ON u.admin_parent_id = a.id  
                                  {SQLQueryCategoriesAll.get_joins()}
                                  LEFT JOIN public.users managers ON o.manager_id = managers.id
                              WHERE u.id=:u_id AND o.payment != True AND o.to_delete != True
                                AND ((o.stage >= :start_stage AND o.stage != :stage) OR o.id = :o_id)
                              GROUP BY  o.id, o.crm_created_at
                              ORDER BY o.crm_created_at ASC, o.id
                             """).bindparams(u_id=u_id, o_id=o_id, start_stage=start_stage, stage=settings.OrderStage.CANCELLED)


def helper_get_user_price(price_id: int | None, pos_count: int) -> Decimal:
    prices, is_basic = _get_price_tuple_once(price_id)
    return _price_from_tuple(prices, is_basic, pos_count)


def helper_find_price_index(target: int) -> int:
    quant_list = list(filter(lambda x: target <= x, settings.Prices.RANGES))
    if quant_list:
        index = settings.Prices.RANGES.index(quant_list[0])
    else:
        index = -1
    return index


def _price_from_tuple(price_tuple: tuple, is_basic: bool, pos_count: int) -> Decimal:
    index = helper_find_price_index(target=pos_count)
    if is_basic and index != -1:
        index += 1
    return Decimal(str(price_tuple[index]))


def _get_price_tuple_once(price_id: int | None) -> tuple[tuple, bool]:
    if not price_id:
        return settings.Prices.BASIC_PRICES, True

    row = (
        Price.query.with_entities(
            Price.price_1, Price.price_2, Price.price_3, Price.price_4, Price.price_5,
            Price.price_6, Price.price_7, Price.price_8, Price.price_9, Price.price_10, Price.price_11,
        )
        .filter_by(id=price_id)
        .first()
    )
    if not row:
        raise ValueError(f"Price with id={price_id} not found")

    return tuple(row), False


def get_unpaid_at2_agent_marks_stmt(
        agent_id: int,
        start_stage: int,
        cancelled_stage: int,
) -> TextClause:
    """
    Возвращает число марок по заказам в порядке поступления в CRM для каждого пользователя.
    Учитывает:
    - Собственные заказы агента (u.id = agent_id)
    - Заказы всех клиентов агента (u.admin_parent_id = agent_id)
    """
    return text(f"""
        SELECT
            u.id AS user_id, o.company_idn,
            {SQLQueryCategoriesAll.get_stmt(field='marks_count')} AS marks_count
        FROM public.users u
            JOIN public.orders o ON o.user_id = u.id
            {SQLQueryCategoriesAll.get_joins()}
        WHERE (
                u.id = :agent_id
                OR u.admin_parent_id = :agent_id
              )
          AND o.payment != TRUE
          AND o.to_delete != TRUE
          AND o.stage >= :start_stage
          AND o.stage != :cancelled_stage
        GROUP BY u.id, o.id
        ORDER BY u.id, o.crm_created_at, o.id
    """).bindparams(
        agent_id=agent_id,
        start_stage=start_stage,
        cancelled_stage=cancelled_stage
    )


def get_reserved_amount_at2(
        agent_id: int,
        price_id: int | None,
        start_stage: int = settings.OrderStage.NEW
) -> int:
    """На едином счёте списания группируются отдельно для каждого пользователя."""
    stmt = get_unpaid_at2_agent_marks_stmt(agent_id, start_stage, settings.OrderStage.CANCELLED)
    rows = db.session.execute(stmt).fetchall()
    if not rows:
        return 0

    prices, is_basic = _get_price_tuple_once(price_id)
    reserved = 0
    for _, orders in groupby(rows, key=lambda row: row.user_id):
        for _, _, _, _, amount in _transaction_groups(orders, prices, is_basic):
            reserved += amount
    return reserved
