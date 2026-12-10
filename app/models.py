from datetime import date, datetime
from enum import Enum as PyEnum
import hashlib
import hmac

from flask import current_app
from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func, Index, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import deferred

from config import settings
from utilities.categories_data.subcategories_data import ClothesSubcategories

db = SQLAlchemy()


class ValidExceptionsUserDataKinds(PyEnum):
    COMPANY_IDN = "company_idn"
    PHONE = "phone"

    @classmethod
    def choices(cls):
        return [member.value for member in cls]


class ModerationStatus(str, PyEnum):
    CREATED = "created"                  # отправлены на модерацию
    SENT_NO_RD = "sent_no_rd"                  # отправлены на модерацию без РД
    SENT = "sent"                  # отправлены на модерацию
    IN_PROGRESS = "in_progress"    # в обработке
    IN_MODERATION = "in_moderation"    # на модерации
    CLARIFICATION = "clarification" # на уточнении
    APPROVED = "approved"
    PARTIALLY_APPROVED = "partially_approved" # прошли модерацию но требуют доработки по фирмам
    REJECTED = "rejected"          # отклонены


class User(db.Model, UserMixin):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)

    # this field is responsible for order numeration for specific admin
    admin_order_num = db.Column(db.Integer, default=0)
    email = db.Column(db.String(100), unique=True)
    phone = db.Column(db.String(50), default='+79999999999')
    password = db.Column(db.String(255))
    login_name = db.Column(db.String(1000))
    created_at = db.Column(db.DateTime(), default=datetime.now)

    role = db.Column(db.String(100))
    client_code = db.Column(db.String(100))
    status = db.Column(db.Boolean, default=False)
    is_at2 = db.Column(db.Boolean, default=False)  # is agent type 2 ( agent with tg and common balance for clients)
    is_crm = db.Column(db.Boolean, default=True)
    is_send_excel = db.Column(db.Boolean, default=False)
    order_notification = db.Column(db.String(600), default=settings.AGENT_DEFAULT_NOTE)
    agent_fee = db.Column(db.Integer, default=20)
    phone_verified = db.Column(db.Boolean, default=False)

    def get_id(self):
        user_id = str(self.id)
        # Old session and remember cookies stop matching after a password change.
        payload = f"{user_id}:{self.password or ''}".encode()
        signature = hmac.new(current_app.secret_key.encode(), payload, hashlib.sha256).hexdigest()
        return f"{user_id}:{signature}"

    balance = db.Column(db.Integer, default=0)
    pending_balance_rf = db.Column(db.Integer, default=0)  # pending refill balance
    trust_limit = db.Column(db.Integer, default=0)
    # pending_balance_wo = db.Column(db.Integer, default=0)  # pending write off balance

    partners = db.relationship("PartnerCode", secondary='users_partners', backref='users', lazy='joined')
    # telegram = db.relationship('Telegram', backref='users', lazy='dynamic')
    telegram = db.relationship('Telegram', secondary='users_telegrams', back_populates="users", lazy='joined')

    promos = db.relationship('Promo', secondary='users_promos', back_populates="users", lazy='joined')
    bonus_codes = db.relationship('Bonus', secondary='users_bonus_codes', back_populates="users", lazy='joined')

    orders = db.relationship('Order', backref='users', cascade="all,delete", lazy='dynamic',
                             foreign_keys='Order.user_id')

    transactions = db.relationship('UserTransaction', backref='users', lazy='dynamic', foreign_keys='UserTransaction.user_id')

    crm_orders = db.relationship('Order', backref='managers', cascade="all,delete", lazy='dynamic',
                                 foreign_keys='Order.manager_id')

    orders_stats = db.relationship('OrderStat', backref='users', cascade="all,delete", lazy='dynamic',
                                   foreign_keys='OrderStat.user_id')
    orders_stats_m = db.relationship('OrderStat', backref='managers', cascade="all,delete", lazy='dynamic',
                                     foreign_keys='OrderStat.manager_id')

    telegram_message = db.relationship('TelegramMessage', backref='users', cascade="all,delete", lazy='joined')

    admin_parent_id = db.Column(db.Integer(), db.ForeignKey('users.id'))
    admin_group = db.relationship("User", backref=db.backref('admin_parent', remote_side=[id]), lazy='joined',
                                  order_by="desc(User.id)")
    restore_link = db.relationship('RestoreLink', backref="users", cascade="all,delete", lazy='dynamic')
    em_messages = db.relationship('EmailMessage', backref="users", cascade="all,delete", lazy='dynamic')

    prices = db.relationship('Price', back_populates='users', lazy='joined')
    price_id = db.Column(db.Integer, db.ForeignKey('prices.id'))


users_partners = db.Table('users_partners',
                          db.Column('user_id', db.Integer, db.ForeignKey('users.id')),
                          db.Column('partner_code_id', db.Integer, db.ForeignKey('partner_codes.id'))
                          )


users_telegrams = db.Table('users_telegrams',
                           db.Column('user_id', db.Integer, db.ForeignKey('users.id')),
                           db.Column('telegram_id', db.Integer, db.ForeignKey('telegram.id'))
                           )

users_promos = db.Table('users_promos',
                        db.Column('user_id', db.Integer, db.ForeignKey('users.id')),
                        db.Column('promo_id', db.Integer, db.ForeignKey('promos.id')),
                        db.Column('activated_at', db.DateTime, default=datetime.now)
                        )

users_bonus_codes = db.Table('users_bonus_codes',
                             db.Column('user_id', db.Integer, db.ForeignKey('users.id')),
                             db.Column('promo_id', db.Integer, db.ForeignKey('bonus_codes.id')),
                             db.Column('activated_at', db.DateTime, default=datetime.now)
                             )

# class UserPromo(db.Model):
#     __tablename__ = 'users_promos'
#     user_id = db.Column(db.Integer, db.ForeignKey('users.id'), primary_key=True)
#     promo_id = db.Column(db.Integer, db.ForeignKey('promos.id'), primary_key=True)
#     status = db.Column(db.Boolean, default=False)
#
#     user = db.relationship("User", back_populates="promos")
#     promo = db.relationship("Promo", back_populates="users")


class PartnerCode(db.Model):
    __tablename__ = 'partner_codes'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100))
    code = db.Column(db.String(100), unique=True)
    phone = db.Column(db.String(50))
    required_phone = db.Column(db.Boolean, default=False)
    required_email = db.Column(db.Boolean, default=True)
    # users = db.relationship("User", secondary="users_partners")
    # user_id = db.Column(db.Integer, db.ForeignKey('users.id'))


class Telegram(db.Model, UserMixin):
    __tablename__ = 'telegram'
    id = db.Column(db.Integer, primary_key=True)
    channel_id = db.Column(db.String(50))
    name = db.Column(db.String(50))
    comment = db.Column(db.String(50))
    status = db.Column(db.Boolean, default=False)

    # user_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    users = db.relationship("User", secondary="users_telegrams", back_populates="telegram")


class Promo(db.Model, UserMixin):
    __tablename__ = 'promos'
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(50), unique=True)
    value = db.Column(db.Integer, default=10)
    created_at = db.Column(db.DateTime(), default=datetime.now)
    is_archived = db.Column(db.Boolean, default=False)
    updated_at = db.Column(db.DateTime(), onupdate=datetime.now)
    users = db.relationship("User", secondary="users_promos", back_populates="promos")


class Bonus(db.Model, UserMixin):
    __tablename__ = 'bonus_codes'
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(50), unique=True)
    value = db.Column(db.Integer, default=10)
    created_at = db.Column(db.DateTime(), default=datetime.now)
    is_archived = db.Column(db.Boolean, default=False)
    updated_at = db.Column(db.DateTime(), onupdate=datetime.now)
    users = db.relationship("User", secondary="users_bonus_codes", back_populates="bonus_codes")

    def to_dict(self):
        return {
            'id': self.id,
            'code': self.code,
            'value': self.value,
            'created_at': self.created_at,
        }


class Price(db.Model, UserMixin):
    __tablename__ = 'prices'
    id = db.Column(db.Integer, primary_key=True)
    price_code = db.Column(db.String(50), unique=True)
    price_1 = db.Column(db.Numeric(10, 2), default=settings.Prices.F_LTE_100)
    price_2 = db.Column(db.Numeric(10, 2), default=settings.Prices.F_100_500)
    price_3 = db.Column(db.Numeric(10, 2), default=settings.Prices.F_500_1K)
    price_4 = db.Column(db.Numeric(10, 2), default=settings.Prices.F_1K_3K)
    price_5 = db.Column(db.Numeric(10, 2), default=settings.Prices.F_3K_5K)
    price_6 = db.Column(db.Numeric(10, 2), default=settings.Prices.F_5K_10K)
    price_7 = db.Column(db.Numeric(10, 2), default=settings.Prices.F_10K_20K)
    price_8 = db.Column(db.Numeric(10, 2), default=settings.Prices.F_20K_35K)
    price_9 = db.Column(db.Numeric(10, 2), default=settings.Prices.F_35K_50K)
    price_10 = db.Column(db.Numeric(10, 2), default=settings.Prices.F_50K_100K)
    price_11 = db.Column(db.Numeric(10, 2), default=settings.Prices.F_100K)
    price_at2 = db.Column(db.Boolean, default=False)  # price packet for agent type 2
    created_at = db.Column(db.DateTime(), default=datetime.now)
    users = db.relationship('User', back_populates='prices', lazy='dynamic')


class ServiceAccount(db.Model, UserMixin):
    __tablename__ = 'service_accounts'

    id = db.Column(db.Integer, primary_key=True)
    sa_name = db.Column(db.String(50), unique=True)
    sa_type = db.Column(db.String(50))
    sa_qr_path = db.Column(db.String(100))
    sa_reqs = db.Column(db.String(350))
    summ_transfer = db.Column(db.Integer, default=0)
    current_use = db.Column(db.Boolean, default=False)
    is_active = db.Column(db.Boolean, default=False)
    is_archived = db.Column(db.Boolean, default=False)
    archived_at = db.Column(db.DateTime(), default=None, nullable=True)
    created_at = db.Column(db.DateTime(), default=datetime.now)
    transactions = db.relationship('UserTransaction', back_populates='service_accounts', lazy='dynamic')


class TransactionTypes(PyEnum):
    refill_balance: str = "refill_balance"
    agent_withdrawal: str = "agent_withdrawal"
    agent_commission: str = "agent_commission"
    agent_commission_cancel: str = "agent_commission_cancel"
    order_payment: str = "order_payment"
    users_order_payment: str = "users_order_payment"
    technical: str = "technical"
    promo: str = "promo"
    refund_funds: str = "refund_funds"
    subscription: str = "subscription"


class TransactionOperations(PyEnum):
    refill: bool = True
    write_off: bool = False


class TransactionStatuses(PyEnum):
    cancelled: int = 0
    pending: int = 1
    success: int = 2


class UserTransaction(db.Model, UserMixin):
    __tablename__ = 'user_transactions'

    id = db.Column(db.BigInteger, primary_key=True)

    # True if refill and False is write-off
    type = db.Column(db.Boolean, default=False)
    transaction_type = db.Column(
        db.String(32),
        nullable=False,
        default=TransactionTypes.refill_balance.value,
    )
    amount = db.Column(db.Integer)
    op_cost = db.Column(db.Numeric(10, 2), default=0)  # in case transaction for orders write off - price per one mark
    agent_fee = db.Column(db.Integer, default=20)
    status = db.Column(db.Integer, default=TransactionStatuses.pending.value)
    bill_path = db.Column(db.String(150), unique=True)
    created_at = db.Column(db.DateTime(), default=datetime.now)

    # Partial agent withdrawals: link the remainder to its source and retain audit text.
    parent_transaction_id = deferred(db.Column(db.BigInteger, db.ForeignKey('user_transactions.id'), nullable=True, index=True))
    original_amount = deferred(db.Column(db.Integer, nullable=True))
    transaction_comment = deferred(db.Column(db.Text, nullable=True))

    cancel_comment = db.Column(db.Text(), default='')

    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), index=True)
    sa_id = db.Column(db.Integer, db.ForeignKey('service_accounts.id'), index=True)
    promo_info = db.Column(db.String(100), default='')
    wo_account_info = db.Column(db.String(500), default='')

    service_accounts = db.relationship('ServiceAccount', back_populates='transactions',)
    # orders in process for fixing them whenmake transaction and  changing to POOL stage
    orders_ip = db.relationship('Order', backref='user_transactions',  foreign_keys='Order.transaction_id')
    # orders in stats that we can watch in transaction history
    orders = db.relationship('OrderStat', backref='user_transactions',  foreign_keys='OrderStat.transaction_id')
    # orders = db.relationship('Order', backref='user_transactions',  foreign_keys='Order.transaction_id')
    is_bonus = db.Column(db.Boolean, default=False)

    # users.balance до и после проведения. Пусто у старых транзакций и у тех, что баланс не меняют
    # (ожидающие, отменённые). Пишутся через change_user_balance() или balance_change_sql()
    balance_before = db.Column(db.Integer, nullable=True)
    balance_after = db.Column(db.Integer, nullable=True)

    def change_user_balance(self, user: 'User', delta: int) -> None:
        """Меняет user.balance на delta (ORM) и запоминает баланс до и после."""
        self.balance_before = user.balance
        user.balance += delta
        self.balance_after = user.balance


def balance_change_sql(user_id: int, delta: int | float, *, tr_id: int | None = None,
                       bill_path: str | None = None) -> str:
    """SQL: меняет users.balance на delta и пишет баланс до и после в транзакцию (по id или bill_path)"""
    user_id = int(user_id)
    if tr_id is not None:
        where = f"id = {int(tr_id)}"
    else:
        where = "bill_path = '{}'".format(bill_path.replace("'", "''"))
    return f"""
        UPDATE public.user_transactions
        SET balance_before = (SELECT balance FROM public.users WHERE id = {user_id} FOR NO KEY UPDATE)
        WHERE {where};
        WITH u AS (UPDATE public.users SET balance = balance + ({delta}) WHERE id = {user_id} RETURNING balance)
        UPDATE public.user_transactions SET balance_after = u.balance FROM u WHERE {where};
    """


class TelegramMessage(db.Model, UserMixin):
    __tablename__ = 'telegram_messages'
    id = db.Column(db.Integer, primary_key=True)
    send_admin_info = db.Column(db.Boolean(), default=True)
    send_organization_name = db.Column(db.Boolean(), default=True)
    send_organization_idn = db.Column(db.Boolean(), default=True)
    send_login_name = db.Column(db.Boolean(), default=True)
    send_email = db.Column(db.Boolean(), default=True)
    send_phone = db.Column(db.Boolean(), default=True)
    send_client_code = db.Column(db.Boolean(), default=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'))


class RestoreLink(db.Model, UserMixin):
    __tablename__ = 'restore_links'
    id = db.Column(db.Integer, primary_key=True)
    link = db.Column(db.String(150), default='')
    status = db.Column(db.Boolean(), default=True)
    created_at = db.Column(db.DateTime(), default=datetime.now)
    used_at = db.Column(db.DateTime(), nullable=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'))


class EmailMessage(db.Model, UserMixin):
    __tablename__ = 'email_messages'
    id = db.Column(db.Integer, primary_key=True)
    message = db.Column(db.String(500), default='')
    created_at = db.Column(db.DateTime(), default=datetime.now)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'))


class Order(db.Model, UserMixin):
    __tablename__ = "orders"
    id = db.Column(db.Integer, primary_key=True)

    order_log = db.Column(db.String(1000), default="", server_default="")

    has_aggr = db.Column(db.Boolean, default=False, nullable=False, server_default=text("false"))
    category = db.Column(db.String(100), nullable=False, default='')
    is_moderation = db.Column(db.Boolean, default=False, nullable=False, server_default=text("false"), index=True)
    is_gtin_order = db.Column(db.Boolean, default=False, nullable=False, server_default=text("false"))
    company_idn = db.Column(db.String(100))
    company_type = db.Column(db.String(100))
    company_name = db.Column(db.String(100))
    edo_type = db.Column(db.String(100), default="ЭДО-ЛАЙТ")
    edo_id = db.Column(db.String(100), default="")
    mark_type = db.Column(db.String(100), default='МАРКИРОВКА НЕ ВЫБРАНА')
    user_comment = db.Column(db.String(450), default="")
    rd_replacement_consent = db.Column(db.Boolean, nullable=True)

    payment = db.Column(db.Boolean(), default=False)
    processed = db.Column(db.Boolean(), default=False)
    external_problem = db.Column(db.Boolean(), default=False)

    stage = db.Column(db.Integer, default=0, index=True)
    comment_problem = db.Column(db.String(230), default='')
    comment_cancel = db.Column(db.String(230), default='')

    # Информация по УПД и компании, проводящей документы заказа.
    processing_info = db.Column(db.Text, default="")
    # Структурированные реквизиты обычного заказа; для модерации используется FastOrderCompanies.
    processing_company_key = db.Column(db.String(100), nullable=True)
    processing_company_label = db.Column(db.String(255), nullable=True, index=True)
    upd_number = db.Column(db.String(100), nullable=True)

    p_started = db.Column(db.DateTime())  # pool strated
    m_started = db.Column(db.DateTime())  # manager has taken order
    m_finished = db.Column(db.DateTime())  # manager has taken order
    cp_created = db.Column(db.DateTime())  # problem created
    cc_created = db.Column(db.DateTime())  # cancel made

    # save to_delete for bg_tasks not used
    to_delete = db.Column(db.Boolean(), default=False)  # not currently used but can be useful in future
    order_idn = db.Column(db.String(100), unique=True, nullable=True, default=None)

    created_at = db.Column(db.DateTime(), default=datetime.now)  # user started creating order
    crm_created_at = db.Column(db.DateTime())  # order pushed to NEW stage of crm
    sent_at = db.Column(db.DateTime())  # order sent
    closed_at = db.Column(db.DateTime())  # order processed

    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), index=True)
    manager_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    stage_setter_name = db.Column(db.String(100))
    transaction_id = db.Column(db.Integer, db.ForeignKey('user_transactions.id'), index=True)

    order_zip_file = db.relationship('OrderFile', uselist=False, cascade='all,delete', backref='orders')
    fast_order_companies = db.relationship(
        "FastOrderCompanies",
        backref="order",
        cascade="all,delete",
        lazy="selectin",
    )
    messages = db.relationship('OrderMessage', backref='order', cascade='all,delete', lazy='dynamic')
    shoes = db.relationship('Shoe', backref='order', cascade="all,delete", lazy='joined', foreign_keys='Shoe.order_id')
    linen = db.relationship('Linen', backref='order', cascade="all,delete", lazy='joined',
                            foreign_keys='Linen.order_id')
    parfum = db.relationship('Parfum', backref='order', cascade="all,delete", lazy='joined',
                             foreign_keys='Parfum.order_id')
    cosmetics = db.relationship('Cosmetics', backref='order', cascade="all,delete", lazy='joined',
                                foreign_keys='Cosmetics.order_id')
    toys = db.relationship('Toys', backref='order', cascade="all,delete", lazy='joined', foreign_keys='Toys.order_id')
    clothes = db.relationship('Clothes', backref='order', cascade="all,delete", lazy='joined',
                              foreign_keys='Clothes.order_id')
    socks = db.relationship('Socks', backref='order', cascade="all,delete", lazy='joined',
                            foreign_keys='Socks.order_id')


class OrderFile(db.Model, UserMixin):
    __tablename__ = 'order_files'

    id = db.Column(db.Integer, primary_key=True)
    origin_name = db.Column(db.String(100), nullable=False, default='')
    file_system_name = db.Column(db.String(100))
    file_link = db.Column(db.String(100))
    order_id = db.Column(db.Integer, db.ForeignKey('orders.id', ondelete='CASCADE'), index=True)


class FastOrderCompanies(db.Model, UserMixin):
    __tablename__ = "fast_order_companies"

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True)

    company_key = db.Column(db.String(255), nullable=False, index=True)
    processing_company_external_id = db.Column(db.String(100), nullable=False, default="", server_default="")
    processing_company_title = db.Column(db.String(255), nullable=False, default="", server_default="")
    processing_company_inn = db.Column(db.String(20), nullable=False, default="", server_default="", index=True)
    upd_number = db.Column(db.String(100), nullable=False, default="", server_default="")

    created_at = db.Column(db.DateTime(), default=datetime.now)
    updated_at = db.Column(db.DateTime(), default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        db.UniqueConstraint(
            "order_id",
            "company_key",
            name="uq_fast_order_companies_order_company",
        ),
    )

    @property
    def processing_company_label(self) -> str:
        parts = [
            (self.processing_company_title or "").strip(),
            f"({self.processing_company_inn.strip()})" if (self.processing_company_inn or "").strip() else "",
        ]
        return " ".join(part for part in parts if part) or (self.processing_company_external_id or "").strip()


def _fast_order_company_fk():
    return db.Column(
        db.Integer,
        db.ForeignKey("fast_order_companies.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )


class OrderStat(db.Model, UserMixin):
    __tablename__ = 'orders_stats'

    id = db.Column(db.Integer, primary_key=True)
    category = db.Column(db.String(100), nullable=False, default='')
    company_idn = db.Column(db.String(100))
    company_type = db.Column(db.String(100))
    company_name = db.Column(db.String(100))
    order_idn = db.Column(db.String(100), unique=True)
    rows_count = db.Column(db.Integer, default=1)
    marks_count = db.Column(db.Integer, default=1)
    created_at = db.Column(db.DateTime(),)
    op_cost = db.Column(db.Numeric(10, 2), default=None)  # order price per one mark cost
    # payment = db.Column(db.Boolean, default=False)

    comment_problem = db.Column(db.String(230), default='')
    cp_created = db.Column(db.DateTime())  # problem created

    m_started = db.Column(db.DateTime())  # manager have taken order
    m_finished = db.Column(db.DateTime())  # manager have taken order

    crm_created_at = db.Column(db.DateTime())  # order pushed to NEW stage of crm
    sent_at = db.Column(db.DateTime())  # order sent
    # closed_at = db.Column(db.DateTime())  # order processed
    saved_at = db.Column(db.DateTime(), default=datetime.now)  # order saved into order_stats
    stage_setter_name = db.Column(db.String(100))
    manager_id = db.Column(db.Integer, db.ForeignKey('users.id'), index=True)
    # without backref- only sql
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), index=True)
    transaction_id = db.Column(db.Integer, db.ForeignKey('user_transactions.id'), index=True)


class ProductCard(db.Model, UserMixin):
    __tablename__ = "product_cards"

    id = db.Column(db.Integer, primary_key=True)

    category = db.Column(db.String(100), nullable=False, default='', index=True)
    has_aggr = db.Column(db.Boolean, default=False, nullable=False, server_default=text("false"))

    # Информация по закрепленной компании проводчику
    processing_info = db.Column(db.String(100), default="")
    processing_company_external_id = db.Column(db.String(100), default="")
    processing_company_title = db.Column(db.String(255), default="")
    processing_company_inn = db.Column(db.String(20), default="")
    processing_company_origin = db.Column(db.String(20), default="")
    processing_company_category = db.Column(db.String(50), default="")
    processing_company_payload = db.Column(JSONB, nullable=True)
    processing_company_assigned_at = db.Column(db.DateTime())

    @property
    def processing_company_label(self) -> str:
        parts = [
            (self.processing_company_inn or "").strip(),
            (self.processing_company_title or "").strip(),
        ]
        return " ".join(part for part in parts if part)

    # пользователь, который создал карточку (аналог user_id в Order)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), index=True)

    # менеджер-модератор, который ведёт карточку
    manager_id = db.Column(db.Integer, db.ForeignKey('users.id'), index=True)

    # логи карточки
    card_log = db.Column(db.String(2000), default="", server_default="")

    # --- статусы модерации ---

    status = db.Column(
        db.Enum(ModerationStatus, native_enum=False),
        nullable=False,
        default=ModerationStatus.CREATED,
        index=True,
        server_default=text("'created'")
    )

    user_comment = db.Column(db.String(450), default="")
    reject_reason = db.Column(db.String(450), default="")  # если отклонено
    rd_replacement_consent = db.Column(db.Boolean, nullable=True)
    is_repeat_moderation = db.Column(db.Boolean, default=False, nullable=False, server_default=text("false"))

    # --- тайминги по жизни карточки ---

    created_at = db.Column(db.DateTime(), default=datetime.now, index=True)  # пользователь  создал карточку
    sent_at = db.Column(db.DateTime(), index=True)  # отправлена в crm карточек модерации
    taken_at = db.Column(db.DateTime())  # оператор взял в работу
    moderation_at = db.Column(db.DateTime())  # оператор взял на модерацию
    clarification_requested_at = db.Column(db.DateTime())  # отправлена на уточнение
    approved_at = db.Column(db.DateTime(), index=True)  # прошла модерацию
    rejected_at = db.Column(db.DateTime(), index=True)

    creator = db.relationship(
        "User",
        foreign_keys=[user_id],
        primaryjoin="ProductCard.user_id==User.id",
        lazy="joined",
    )

    manager = db.relationship(
        "User",
        foreign_keys=[manager_id],
        primaryjoin="ProductCard.manager_id==User.id",
        lazy="joined",
    )
    shoes = db.relationship(
        'Shoe',
        backref='product_card',
        cascade="all,delete",
        lazy='select',
        foreign_keys='Shoe.card_id',
    )
    linen = db.relationship(
        'Linen',
        backref='product_card',
        cascade="all,delete",
        lazy='select',
        foreign_keys='Linen.card_id',
    )
    parfum = db.relationship(
        'Parfum',
        backref='product_card',
        cascade="all,delete",
        lazy='select',
        foreign_keys='Parfum.card_id',
    )
    cosmetics = db.relationship(
        'Cosmetics',
        backref='product_card',
        cascade="all,delete",
        lazy='select',
        foreign_keys='Cosmetics.card_id',
    )
    toys = db.relationship(
        'Toys',
        backref='product_card',
        cascade="all,delete",
        lazy='select',
        foreign_keys='Toys.card_id',
    )
    clothes = db.relationship(
        'Clothes',
        backref='product_card',
        cascade="all,delete",
        lazy='select',
        foreign_keys='Clothes.card_id',
    )
    socks = db.relationship(
        'Socks',
        backref='product_card',
        cascade="all,delete",
        lazy='select',
        foreign_keys='Socks.card_id',
    )

    # чат по карточке
    messages = db.relationship(
        'CardMessage',
        backref='product_card',
        cascade='all,delete',
        lazy='dynamic'
    )

    def _all_moderation_units(self):
        """
        Возвращает список объектов, по которым принимается решение
        о статусе данных карточки.
        У всех этих объектов должно быть булево поле `is_approved`.
        """
        if self.category == 'clothes':
            # пример — все строки размеров одежды
            return [s for c in self.clothes for s in c.sizes_quantities]

        if self.category == 'linen':
            units = []
            for l in self.linen:
                if l.set_items:
                    units.append(l)
                else:
                    units.extend(l.sizes_quantities)
            return units

        if self.category == 'shoes':
            return [s for sh in self.shoes for s in sh.sizes_quantities]

        if self.category == 'parfum':
            # здесь юнит – сама парфюмерная запись(и)
            return list(self.parfum)    # relationship к Parfum по card_id

        if self.category == 'cosmetics':
            return list(self.cosmetics)

        if self.category == 'toys':
            return list(self.toys)

        if self.category == 'socks':
            return [s for sk in self.socks for s in sk.sizes_quantities]     # как сделаешь

        return []

    @property
    def data_status(self) -> str:
        units = self._all_moderation_units()

        if not units:
            return "empty"

        has_approved = any(u.is_approved for u in units)
        has_pending  = any(not u.is_approved for u in units)

        if has_approved and has_pending:
            return "partially_approved"
        if has_approved:
            return "approved"
        return "pending"


class ProductCardCompanyStatsSnapshot(db.Model, UserMixin):
    __tablename__ = "product_card_company_stats_snapshots"

    id = db.Column(db.Integer, primary_key=True)
    snapshot_date = db.Column(db.Date, nullable=False, default=date.today, index=True)
    snapshot_hour = db.Column(db.Integer, nullable=False, default=0, server_default="0", index=True)
    snapshot_at = db.Column(db.DateTime(), default=datetime.now, nullable=False)
    processing_company_external_id = db.Column(db.String(100), nullable=False, default="", server_default="")
    processing_company_title = db.Column(db.String(255), nullable=False, default="", server_default="")
    processing_company_inn = db.Column(db.String(20), nullable=False, default="", server_default="", index=True)
    processing_company_category = db.Column(db.String(50), nullable=False, default="", server_default="", index=True)
    processing_company_origin = db.Column(db.String(20), nullable=False, default="", server_default="", index=True)
    status = db.Column(db.String(50), nullable=False, default="", server_default="", index=True)
    cards_count = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    created_at = db.Column(db.DateTime(), default=datetime.now, nullable=False)

    __table_args__ = (
        db.UniqueConstraint(
            "snapshot_date",
            "snapshot_hour",
            "processing_company_inn",
            "processing_company_external_id",
            "processing_company_title",
            "processing_company_category",
            "processing_company_origin",
            "status",
            name="uq_pc_company_stats_snapshot_scope",
        ),
        db.Index(
            "ix_pc_company_stats_snapshot_company_date",
            "processing_company_inn",
            "processing_company_external_id",
            "snapshot_date",
            "snapshot_hour",
        ),
    )


class CardMessage(db.Model, UserMixin):
    __tablename__ = "card_messages"

    id = db.Column(db.BigInteger, primary_key=True)

    card_id = db.Column(
        db.Integer,
        db.ForeignKey('product_cards.id', ondelete='CASCADE'),
        index=True,
        nullable=False
    )

    text = db.Column(db.String(2000), nullable=False)

    # внутреннее сообщение (не показывать пользователю, только оператор/модератор/суперюзер)
    is_internal = db.Column(
        db.Boolean,
        default=False,
        nullable=False,
        server_default="false"
    )

    created_at = db.Column(
        db.DateTime(),
        default=datetime.now,
        index=True,
        nullable=False
    )

    author = db.relationship('User')
    author_id = db.Column(
        db.Integer,
        db.ForeignKey('users.id', ondelete='SET NULL'),
        index=True,
        nullable=True
    )

    attachments = db.relationship(
        'CardMessageAttachment',
        back_populates='message',
        cascade='all,delete-orphan',
        lazy='selectin',
        order_by='CardMessageAttachment.id.asc()',
    )


class CardMessageAttachment(db.Model, UserMixin):
    __tablename__ = "card_message_attachments"

    id = db.Column(db.BigInteger, primary_key=True)

    message_id = db.Column(
        db.BigInteger,
        db.ForeignKey('card_messages.id', ondelete='CASCADE'),
        index=True,
        nullable=False,
    )

    original_name = db.Column(db.String(255), nullable=False)
    storage_name = db.Column(db.String(500), nullable=False, unique=True)
    content_type = db.Column(db.String(255), nullable=False, default='application/octet-stream')
    size_bytes = db.Column(db.BigInteger, nullable=False, default=0, server_default="0")
    created_at = db.Column(db.DateTime(), default=datetime.now, index=True, nullable=False)

    message = db.relationship('CardMessage', back_populates='attachments')


class CardChatRead(db.Model):
    __tablename__ = "card_chat_reads"

    id = db.Column(db.BigInteger, primary_key=True)

    card_id = db.Column(
        db.Integer,
        db.ForeignKey("product_cards.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    last_read_message_id = db.Column(db.BigInteger, nullable=False, default=0, server_default="0")
    last_read_at = db.Column(db.DateTime(), default=datetime.now, nullable=False)

    __table_args__ = (
        db.UniqueConstraint("card_id", "user_id", name="uq_card_chat_read_card_user"),
    )


class OrderMessage(db.Model, UserMixin):
    __tablename__ = "order_messages"

    id = db.Column(db.BigInteger, primary_key=True)

    order_id = db.Column(
        db.Integer,
        db.ForeignKey('orders.id', ondelete='CASCADE'),
        index=True,
        nullable=False
    )

    text = db.Column(db.String(2000), nullable=False)

    created_at = db.Column(
        db.DateTime(),
        default=datetime.now,
        index=True,
        nullable=False
    )

    author = db.relationship('User')
    author_id = db.Column(
        db.Integer,
        db.ForeignKey('users.id', ondelete='SET NULL'),
        index=True,
        nullable=True
    )

    attachments = db.relationship(
        'OrderMessageAttachment',
        back_populates='message',
        cascade='all,delete-orphan',
        lazy='selectin',
        order_by='OrderMessageAttachment.id.asc()',
    )


class OrderMessageAttachment(db.Model, UserMixin):
    __tablename__ = "order_message_attachments"

    id = db.Column(db.BigInteger, primary_key=True)

    message_id = db.Column(
        db.BigInteger,
        db.ForeignKey('order_messages.id', ondelete='CASCADE'),
        index=True,
        nullable=False,
    )

    original_name = db.Column(db.String(255), nullable=False)
    storage_name = db.Column(db.String(500), nullable=False, unique=True)
    content_type = db.Column(db.String(255), nullable=False, default='application/octet-stream')
    size_bytes = db.Column(db.BigInteger, nullable=False, default=0, server_default="0")
    created_at = db.Column(db.DateTime(), default=datetime.now, index=True, nullable=False)

    message = db.relationship('OrderMessage', back_populates='attachments')


class OrderChatRead(db.Model):
    __tablename__ = "order_chat_reads"

    id = db.Column(db.BigInteger, primary_key=True)

    order_id = db.Column(
        db.Integer,
        db.ForeignKey("orders.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    last_read_message_id = db.Column(db.BigInteger, nullable=False, default=0, server_default="0")
    last_read_at = db.Column(db.DateTime(), default=datetime.now, nullable=False)

    __table_args__ = (
        db.UniqueConstraint("order_id", "user_id", name="uq_order_chat_read_order_user"),
    )


class CommonMixin:
    id = db.Column(db.BigInteger, primary_key=True)
    type = db.Column(db.String(100))
    weight_grams = db.Column(db.Integer(), nullable=True)
    gtin = db.Column(db.String(14), nullable=True)
    gtin_company_key = db.Column(db.String(100), nullable=True)

    article_price = db.Column(db.Float(), default=0)
    tnved_code = db.Column(db.String(50), default='')
    country = db.Column(db.String(58), default='')
    tax = db.Column(db.Integer(), default=0)
    trademark = db.Column(db.String(100))

    rd_type = db.Column(db.String(50))
    rd_name = db.Column(db.String(100))
    rd_date = db.Column(db.Date())
    rd_date_to = db.Column(db.Date(), index=True)


class OrderCommon(CommonMixin):
    article = db.Column(db.String(100))
    box_quantity = db.Column(db.Integer(), default=1)


class Shoe(db.Model, UserMixin, OrderCommon):
    __tablename__ = "shoes"
    __table_args__ = (
        Index("ix_shoes_article_color", "article", "color"),
    )

    # SHOE_TYPE IS TYPE COMMONMIXIN
    color = db.Column(db.String(50))
    material_top = db.Column(db.String(50))
    material_lining = db.Column(db.String(50))
    material_bottom = db.Column(db.String(50))
    gender = db.Column(db.String(50))
    with_packages = db.Column(db.Boolean(), default=False)
    fast_order_company_id = _fast_order_company_fk()

    sizes_quantities = db.relationship('ShoeQuantitySize', backref='shoes', cascade="all,delete", lazy='joined')
    order_id = db.Column(
        db.Integer,
        db.ForeignKey('orders.id', ondelete='CASCADE'),
        index=True,
        nullable=True
    )

    card_id = db.Column(
        db.Integer,
        db.ForeignKey('product_cards.id', ondelete='CASCADE'),
        index=True,
        nullable=True
    )


class ShoeQuantitySize(db.Model, UserMixin):
    __tablename__ = "shoes_quantity_sizes"
    id = db.Column(db.BigInteger, primary_key=True)
    gtin = db.Column(db.String(14), nullable=True)
    gtin_company_key = db.Column(db.String(100), nullable=True)
    size = db.Column(db.String())
    quantity = db.Column(db.Integer())
    # вес одной штуки этого размера в граммах, заполняется только в карточках товара
    weight_grams = db.Column(db.Integer(), nullable=True)

    is_approved = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )

    shoe_id = db.Column(db.Integer, db.ForeignKey('shoes.id', ondelete='CASCADE'), index=True)


class Linen(db.Model, UserMixin, OrderCommon):
    __tablename__ = "linen"
    __table_args__ = (
        Index("ix_linen_article_color", "article", "color"),
    )

    # BED_LINEN PRODUCT tYPE IS TYPE COMMONMIXIN
    color = db.Column(db.String(50))
    customer_age = db.Column(db.String(50))
    textile_type = db.Column(db.String(50))
    content = db.Column(db.String(100))
    with_packages = db.Column(db.String(50), default="нет")
    kpb_quantity = db.Column(db.Integer(), default=1, server_default="1")
    is_approved = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )
    fast_order_company_id = _fast_order_company_fk()
    sizes_quantities = db.relationship('LinenQuantitySize', backref='linen', cascade="all,delete", lazy='joined')
    set_items = db.relationship(
        'LinenSetItem',
        backref='linen',
        cascade="all,delete",
        lazy='joined',
        order_by='LinenSetItem.sort_order',
    )
    order_id = db.Column(
        db.Integer,
        db.ForeignKey('orders.id', ondelete='CASCADE'),
        index=True,
        nullable=True
    )

    card_id = db.Column(
        db.Integer,
        db.ForeignKey('product_cards.id', ondelete='CASCADE'),
        index=True,
        nullable=True
    )


class LinenSizesUnits(PyEnum):
    mm = "мм"
    sm = "см"
    m = "м"

    @classmethod
    def choices(cls):
        return [member.value for member in cls]


class LinenQuantitySize(db.Model, UserMixin):
    __tablename__ = "linen_quantity_sizes"
    id = db.Column(db.BigInteger, primary_key=True)
    gtin = db.Column(db.String(14), nullable=True)
    gtin_company_key = db.Column(db.String(100), nullable=True)
    size = db.Column(db.String())
    quantity = db.Column(db.Integer())
    unit = db.Column(db.String(10), default=LinenSizesUnits.sm.value, server_default=LinenSizesUnits.mm.value)
    # вес одной штуки этого размера в граммах, заполняется только в карточках товара
    weight_grams = db.Column(db.Integer(), nullable=True)
    is_approved = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )
    lin_id = db.Column(db.Integer, db.ForeignKey('linen.id', ondelete='CASCADE'), index=True)


class LinenSetItem(db.Model, UserMixin):
    __tablename__ = "linen_set_items"
    id = db.Column(db.BigInteger, primary_key=True)
    position_type = db.Column(db.String(50), nullable=False)
    size = db.Column(db.String())
    quantity = db.Column(db.Integer())
    unit = db.Column(db.String(10), default=LinenSizesUnits.sm.value, server_default=LinenSizesUnits.sm.value)
    sort_order = db.Column(db.Integer(), nullable=False, default=0, server_default="0")

    lin_id = db.Column(db.Integer, db.ForeignKey('linen.id', ondelete='CASCADE'), index=True)


class Parfum(db.Model, UserMixin, CommonMixin):

    # PARFUM TYPE IS TYPE (COMMONMIXIN)
    volume_type = db.Column(db.String(50))
    volume = db.Column(db.String(50))
    package_type = db.Column(db.String(50))
    material_package = db.Column(db.String(50))
    with_packages = db.Column(db.String(50), default="нет")
    box_quantity = db.Column(db.Integer(), default=1)
    quantity = db.Column(db.Integer())
    fast_order_company_id = _fast_order_company_fk()
    order_id = db.Column(
        db.Integer,
        db.ForeignKey('orders.id', ondelete='CASCADE'),
        index=True,
        nullable=True
    )

    is_approved = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )

    card_id = db.Column(
        db.Integer,
        db.ForeignKey('product_cards.id', ondelete='CASCADE'),
        index=True,
        nullable=True
    )


class Cosmetics(db.Model, UserMixin, CommonMixin):
    __tablename__ = "cosmetics"

    subcategory = db.Column(db.String(64), nullable=False, index=True)
    full_name_extra = db.Column(db.String(255), default='')
    nominal_quantity = db.Column(db.Integer())
    nominal_quantity_type = db.Column(db.String(20))
    quantity = db.Column(db.Integer())
    blade_count = db.Column(db.Integer())
    complectation = db.Column(db.String(500), nullable=False, default='', server_default='')
    layers_characteristic = db.Column(db.String(50))
    for_children = db.Column(db.Boolean, nullable=False, default=False, server_default="false")
    usage_term_type = db.Column(db.String(100))
    content_type = db.Column(db.String(20))
    content = db.Column(db.Text)
    service_life = db.Column(db.Integer())
    sl_date_from = db.Column(db.Date())
    sl_date_to = db.Column(db.Date(), index=True)
    fast_order_company_id = _fast_order_company_fk()

    order_id = db.Column(
        db.Integer,
        db.ForeignKey('orders.id', ondelete='CASCADE'),
        index=True,
        nullable=True
    )

    is_approved = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )

    card_id = db.Column(
        db.Integer,
        db.ForeignKey('product_cards.id', ondelete='CASCADE'),
        index=True,
        nullable=True
    )


class Toys(db.Model, UserMixin, CommonMixin):
    __tablename__ = "toys"

    subcategory = db.Column(db.String(64), nullable=False, index=True)
    full_name_extra = db.Column(db.String(255), default='')
    category_code = db.Column(db.String(32), default='')
    okpd2_code = db.Column(db.String(32), default='')
    okpd2_name = db.Column(db.String(255), default='')
    model_article_type = db.Column(db.String(32), default='')
    model_article = db.Column(db.String(100), default='')
    drive_type = db.Column(db.String(100), default='')
    material = db.Column(db.String(100), default='')
    min_child_age = db.Column(db.String(32), default='')
    usage_term_type = db.Column(db.String(100), default='')
    content = db.Column(db.Text)
    service_life_type = db.Column(db.String(20), default='')
    service_life = db.Column(db.Integer())
    sl_date_from = db.Column(db.Date())
    sl_date_to = db.Column(db.Date(), index=True)
    quantity = db.Column(db.Integer())
    fast_order_company_id = _fast_order_company_fk()

    order_id = db.Column(
        db.Integer,
        db.ForeignKey('orders.id', ondelete='CASCADE'),
        index=True,
        nullable=True
    )

    is_approved = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )

    card_id = db.Column(
        db.Integer,
        db.ForeignKey('product_cards.id', ondelete='CASCADE'),
        index=True,
        nullable=True
    )


class AggrClothesSize(db.Model):
    __tablename__ = 'aggr_clothes_sizes'

    aggr_order_id = db.Column(db.Integer, db.ForeignKey('aggr_orders.id', ondelete='CASCADE'), primary_key=True, index=True)
    cqs_id = db.Column(db.Integer, db.ForeignKey('cl_quantity_sizes.id', ondelete='CASCADE'), primary_key=True, index=True)
    total_quantity = db.Column(db.Integer, nullable=False)

    aggr_order = db.relationship('AggrOrder', back_populates='aggr_clothes_sizes')
    cqs = db.relationship('ClothesQuantitySize', backref=db.backref('aggr_order_size', uselist=False))


class AggrSocksSize(db.Model):
    __tablename__ = 'aggr_socks_sizes'

    aggr_order_id = db.Column(db.Integer, db.ForeignKey('aggr_orders.id', ondelete='CASCADE'), primary_key=True, index=True)
    sqs_id = db.Column(db.Integer, db.ForeignKey('socks_quantity_sizes.id', ondelete='CASCADE'), primary_key=True, index=True)
    total_quantity = db.Column(db.Integer, nullable=False)  # количество наборов * количество размеров

    aggr_order = db.relationship('AggrOrder', back_populates='aggr_socks_sizes')
    sqs = db.relationship('SocksQuantitySize', backref=db.backref('aggr_order_size', uselist=False))


class AggrOrder(db.Model):
    __tablename__ = "aggr_orders"

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('orders.id', ondelete='CASCADE'), index=True)
    name = db.Column(db.String(100), nullable=False, default='Набор')
    created_at = db.Column(db.DateTime, default=datetime.now)
    note = db.Column(db.String(255), default='')
    category = db.Column(db.String(50), nullable=False)
    quantity = db.Column(db.Integer, nullable=False) # количество самих наборов

    order = db.relationship("Order", backref=db.backref("aggr_orders", cascade="all, delete-orphan"))

    aggr_clothes_sizes = db.relationship("AggrClothesSize", back_populates="aggr_order", cascade="all, delete-orphan")
    aggr_socks_sizes = db.relationship("AggrSocksSize", back_populates="aggr_order", cascade="all, delete-orphan")


class ClothesMixin(db.Model, UserMixin, OrderCommon):
    # __tablename__ = "clothes"
    __abstract__ = True
    # CLOTHES PRODUCT tYPE IS TYPE COMMONMIXIN
    color = db.Column(db.String(50))
    gender = db.Column(db.String(50))

    content = db.Column(db.String(100))


class CQSMixin(db.Model, UserMixin):
    # __tablename__ = "cl_quantity_sizes"
    __abstract__ = True

    id = db.Column(db.BigInteger, primary_key=True)
    gtin = db.Column(db.String(14), nullable=True)
    gtin_company_key = db.Column(db.String(100), nullable=True)
    size = db.Column(db.String())
    quantity = db.Column(db.Integer())
    size_type = db.Column(db.String(50))
    # вес одной штуки этого размера в граммах, заполняется только в карточках товара
    weight_grams = db.Column(db.Integer(), nullable=True)
    is_approved = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )

    # cl_id = db.Column(db.Integer, db.ForeignKey('clothes.id', ondelete='CASCADE'), index=True)


class Clothes(ClothesMixin):
    __tablename__ = "clothes"
    is_children = db.Column(db.Boolean, nullable=False, default=False, server_default="false")
    __table_args__ = (
        Index("ix_clothes_article_color", "article", "color"),
    )

    # CLOTHES PRODUCT tYPE IS TYPE COMMONMIXIN
    # We use subcategory as a scaling option
    subcategory = db.Column(db.String(32), nullable=False, default=ClothesSubcategories.common.value, server_default=ClothesSubcategories.common.value)
    fast_order_company_id = _fast_order_company_fk()
    sizes_quantities = db.relationship('ClothesQuantitySize', backref='clothes', cascade="all,delete", lazy='joined')
    order_id = db.Column(
        db.Integer,
        db.ForeignKey('orders.id', ondelete='CASCADE'),
        index=True,
        nullable=True
    )

    card_id = db.Column(
        db.Integer,
        db.ForeignKey('product_cards.id', ondelete='CASCADE'),
        index=True,
        nullable=True
    )


class ClothesQuantitySize(CQSMixin):
    __tablename__ = "cl_quantity_sizes"

    # id = db.Column(db.BigInteger, primary_key=True)
    # size = db.Column(db.String())
    # quantity = db.Column(db.Integer())
    # size_type = db.Column(db.String(50))
    cl_id = db.Column(db.Integer, db.ForeignKey('clothes.id', ondelete='CASCADE'), index=True)


class Socks(ClothesMixin):
    __tablename__ = "socks"
    is_children = db.Column(db.Boolean, nullable=False, default=False, server_default="false")
    __table_args__ = (
        Index("ix_socks_article_color", "article", "color"),
    )
    sizes_quantities = db.relationship('SocksQuantitySize', backref='socks', cascade="all,delete", lazy='joined')
    fast_order_company_id = _fast_order_company_fk()
    order_id = db.Column(
        db.Integer,
        db.ForeignKey('orders.id', ondelete='CASCADE'),
        index=True,
        nullable=True
    )

    card_id = db.Column(
        db.Integer,
        db.ForeignKey('product_cards.id', ondelete='CASCADE'),
        index=True,
        nullable=True
    )


class SocksQuantitySize(CQSMixin):
    __tablename__ = "socks_quantity_sizes"
    # id = db.Column(db.BigInteger, primary_key=True)
    # size = db.Column(db.String())
    # quantity = db.Column(db.Integer())
    socks_id = db.Column(db.Integer, db.ForeignKey('socks.id', ondelete='CASCADE'), index=True)


class ServerParam(db.Model):
    __tablename__ = "server_params"

    id = db.Column(db.Integer(),  primary_key=True)
    crm_manager_ps_limit = db.Column(db.Integer, default=settings.OrderStage.DEFAULT_PS_LIMIT)
    crm_manager_mo_limit = db.Column(db.Integer, default=settings.OrderStage.DEFAULT_MO_LIMIT)
    crm_manager_po_limit = db.Column(db.Integer, default=settings.OrderStage.DEFAULT_PO_LIMIT)
    auto_pool_rows = db.Column(db.Integer, default=settings.OrderStage.DEFAULT_AP_ROWS)
    auto_pool_marks = db.Column(db.Integer, default=settings.OrderStage.DEFAULT_AP_MARKS)
    auto_sent_minutes = db.Column(db.Integer, default=settings.OrderStage.DEFAULT_AS_MINUTES)
    account_type = db.Column(db.String(18), default=settings.ServiceAccounts.DEFAULT_QR_ACCOUNT_TYPE)

    balance = db.Column(db.Integer, default=0)
    pending_balance_rf = db.Column(db.Integer, default=0)  # pendin refill balance
    # pending_balance_wo = db.Column(db.Integer, default=0)  # pending write off balance


class TgUser(db.Model):
    __tablename__ = "notification_telegram_user"

    tg_user_id = db.Column(db.BigInteger, primary_key=True, unique=True)
    tg_chat_id = db.Column(db.BigInteger)
    tg_username = db.Column(db.String(255))
    verification_code = db.Column(db.String(64), unique=True, index=True)
    flask_user_id = db.Column(db.Integer, nullable=True, default=None, index=True)

    def __repr__(self) -> str:
        return f"User(user_id={self.tg_user_id}, username={self.tg_username}, is_verified={True if self.flask_user_id else False}"


class ReanimateStatus(db.Model):
    __tablename__ = "reanimate_status"
    id = db.Column(db.Integer, primary_key=True)
    comment = db.Column(db.String(255))
    call_result = db.Column(db.String(36))
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), index=True)
    updated_at = db.Column(db.DateTime(), server_default=func.now(), onupdate=func.now())


class ExceptionDataUsers(db.Model):
    __tablename__ = 'exception_data_users'

    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(20), nullable=False, index=True)  # 'company_idn' | 'phone'
    value = db.Column(db.String(128), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.now)

    __table_args__ = (
        db.UniqueConstraint('kind', 'value', name='uq_exceptions_kind_value'),
        db.Index('ix_exceptions_kind_value', 'kind', 'value'),  # полезен для поиска по паре
    )

    def __repr__(self):
        return f"<ExceptionDataUsers {self.kind}={self.value}>"

    @classmethod
    def get_list(cls, kind, values_only=False):
        q = (cls.query.filter_by(kind=kind).order_by(cls.id.desc()))
        if values_only:
            return [r.value for r in q.with_entities(cls.value).all()]
        return q.all()

    @classmethod
    def get_company_idns(cls):
        """Вернуть список строк ИНН."""
        return cls.get_list(ValidExceptionsUserDataKinds.COMPANY_IDN.value, values_only=True)

    @classmethod
    def get_phones(cls):
        """Вернуть список строк телефонов."""
        return cls.get_list(ValidExceptionsUserDataKinds.PHONE.value, values_only=True)


ModelType = User | PartnerCode
