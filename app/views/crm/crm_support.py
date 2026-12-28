from datetime import datetime, timedelta
from math import floor as m_floor
from sqlalchemy import text
from uuid import uuid4
from models import db, TransactionStatuses, TransactionTypes, balance_change_sql
from config import settings
from logger import logger


def agent_fee_edit_on_cancel_order(total_order_price: int, admin_info: dict, order_idn: str) -> str:
    admin_id = admin_info.get('admin_id')
    admin_name = admin_info.get('admin_name')
    agent_fee = admin_info.get('agent_fee')

    created_at = datetime.now()
    uuid_postfix = str(uuid4())
    bill_path = f'patch_{admin_name}{uuid_postfix}'

    agent_fee_part = m_floor(total_order_price * agent_fee / 100)

    transaction_agent_commission_stmt = (
        f"""INSERT into public.user_transactions (
                                type, 
                                amount, 
                                status, 
                                transaction_type,
                                agent_fee, 
                                promo_info, 
                                bill_path, 
                                created_at,
                                user_id, 
                                cancel_comment
                            )
                            VALUES(
                                False, 
                                {agent_fee_part}, 
                                {TransactionStatuses.success.value}, 
                                '{TransactionTypes.agent_commission_cancel.value}',
                                {agent_fee},
                                '', 
                                '{bill_path}_{TransactionTypes.agent_commission_cancel.value}', 
                                '{created_at}',
                                {admin_id},
                                'Отменен заказ {order_idn}'
                            );
                            """
    )
    agent_balance_stmt = balance_change_sql(
        admin_id, -agent_fee_part, bill_path=f'{bill_path}_{TransactionTypes.agent_commission_cancel.value}',
    )
    agent_balance_and_commission_stmt = transaction_agent_commission_stmt + agent_balance_stmt
    return agent_balance_and_commission_stmt


def get_order_user_context(user_id: int) -> dict:
    """
    Возвращает подробную информацию по пользователю: является ли агентом,
    его роль, админ и др. для дальнейшей логики возврата.
    """
    query = text("""
        SELECT id, is_at2, role, admin_parent_id
        FROM public.users
        WHERE id = :user_id
    """).bindparams(user_id=user_id)

    result = db.session.execute(query).fetchone()
    if not result:
        raise Exception("User not found")

    return dict(result._mapping)


def build_refund_sql_on_order_cancel(order_idn: str, user_info: dict, order_cost: int, op_cost: int) -> str:
    user_id = user_info["id"]
    is_at2 = user_info["is_at2"]
    role = user_info["role"]
    admin_id = user_info["admin_parent_id"]

    created_at = datetime.now()
    bill_path = f'patch_ServerCancel_transaction{uuid4()}'

    sql = ""

    # --- Тип2 агент ---
    if is_at2 and role == settings.ORD_USER:
        sql += f"""
            INSERT INTO public.user_transactions(
                type, amount, op_cost, status, transaction_type, bill_path, created_at, user_id, wo_account_info
            )
            VALUES (
                True, {order_cost}, {op_cost}, {TransactionStatuses.success.value},
                '{TransactionTypes.refund_funds.value}', '{bill_path}', '{created_at}', {admin_id}, '{order_idn}'
            );
        """ + balance_change_sql(admin_id, order_cost, bill_path=bill_path)

    # --- Тип1 агент ---
    elif not is_at2 and role == settings.ORD_USER:

        # 1. Возврат агенту (тип1 клиент)
        sql += f"""
            INSERT INTO public.user_transactions(
                type, amount, op_cost, status, transaction_type, bill_path, created_at, user_id, wo_account_info
            )
            VALUES (
                True, {order_cost}, {op_cost}, {TransactionStatuses.success.value},
                '{TransactionTypes.refund_funds.value}', '{bill_path}', '{created_at}', {user_id}, '{order_idn}'
            );
        """ + balance_change_sql(user_id, order_cost, bill_path=bill_path)

        # 2. Списание комиссии с админа, если у него роль 'admin'
        admin_info = db.session.execute(text("""
            SELECT a.id AS admin_id, COALESCE(ut.agent_fee, a.agent_fee) AS agent_fee,
                   a.login_name AS admin_name, a.role, os.transaction_id,
                   CASE
                       WHEN os.transaction_id IS NULL THEN 'нет ссылки на списание'
                       WHEN ut.id IS NULL THEN 'не найдено подходящее списание клиента'
                       WHEN ut.agent_fee IS NULL THEN 'в списании нет ставки комиссии'
                   END AS fallback_reason
            FROM public.users a
            LEFT JOIN public.orders_stats os ON os.order_idn = :order_idn
            LEFT JOIN public.user_transactions ut ON ut.id = os.transaction_id
                AND ut.user_id = :user_id AND ut.transaction_type = :payment_type
            WHERE a.id = :admin_id
        """).bindparams(admin_id=admin_id, order_idn=order_idn, user_id=user_id,
                        payment_type=TransactionTypes.order_payment.value)).fetchone()

        if admin_info and admin_info.role == settings.ADMIN_USER:
            if admin_info.fallback_reason:
                logger.warning(
                    f"Отмена комиссии по заказу {order_idn}, agent_id={admin_id}, "
                    f"transaction_id={admin_info.transaction_id}: {admin_info.fallback_reason}. "
                    f"Используется текущая ставка агента {admin_info.agent_fee}%"
                )
            sql += agent_fee_edit_on_cancel_order(order_cost, dict(admin_info._mapping), order_idn=order_idn)
    # --- Обычный пользователь ---
    else:
        sql += f"""
            INSERT INTO public.user_transactions(
                type, amount, op_cost, status, transaction_type, bill_path, created_at, user_id, wo_account_info
            )
            VALUES (
                True, {order_cost}, {op_cost}, {TransactionStatuses.success.value},
                '{TransactionTypes.refund_funds.value}', '{bill_path}', '{created_at}', {user_id}, '{order_idn}'
            );
        """ + balance_change_sql(user_id, order_cost, bill_path=bill_path)

    # Общие действия
    sql += f"""
        UPDATE public.orders_stats SET op_cost = NULL WHERE order_idn = '{order_idn}';
    """

    return sql


def h_cancel_order_process_payment(order_idn: str, user_id: int) -> None:
    # Получение суммы заказа
    oc_query = text("""
        SELECT ROUND(CAST(os.op_cost AS DECIMAL(10,2)) * CAST(os.marks_count AS INTEGER)) AS order_amount,
               os.op_cost as op_cost
        FROM public.orders_stats os
        WHERE order_idn = :order_idn;
    """).bindparams(order_idn=order_idn)

    amount_res = db.session.execute(oc_query).fetchone()
    order_cost, op_cost = (amount_res.order_amount, amount_res.op_cost) if amount_res else (0, 0)

    # Получение контекста пользователя
    user_info = get_order_user_context(user_id)

    # Сбор SQL на основании роли и типа
    refund_sql = build_refund_sql_on_order_cancel(order_idn, user_info, order_cost, op_cost)

    # Выполнение
    db.session.execute(text(refund_sql))


def get_weekly_order_summary(user_id: int) -> str:
    today = datetime.today().date()
    monday = today - timedelta(days=today.weekday())

    sql_query = text("""
            SELECT COUNT(*) 
            FROM public.orders 
            WHERE manager_id = :manager_id AND stage > 7 AND stage != 9
              AND sent_at::date BETWEEN :start_date AND :end_date
        """).bindparams(
        manager_id=user_id,
        start_date=monday,
        end_date=today
    )

    result = db.session.execute(sql_query).fetchone()
    order_count = result[0] if result else 0

    summary_str = f"{monday.strftime('%d.%m.%Y')}-{today.strftime('%d.%m.%Y')} - {order_count} шт."

    return summary_str