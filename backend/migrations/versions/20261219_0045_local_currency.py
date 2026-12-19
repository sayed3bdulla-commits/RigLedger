"""Round 6 (2026-12-19): any local currency, chosen in Settings.

- The stored token for the local currency becomes `LOCAL` instead of `BHD`, in every currency
  column and in `fx_rates`, and the two CHECK constraints follow. Amounts and rates don't move: the
  owner's panel stays in Bahraini dinars with the same numbers.
- `local_currency` (the currency's code, names, signs, decimals and sub-unit) and
  `local_currency_auto_rate` (off) join the versioned settings. A database that already holds
  money in Bahraini dinars (any BHD amount or rate other than the seed, or any partner) is an
  upgrade: it keeps the Bahraini dinar and its 0.376 peg. An empty database (a new install) takes
  the env's `LOCAL_CURRENCY*` values, else US dollars only; the dinar's peg, seeded by 0002 for
  every install, goes unless the chosen currency is the dinar itself.
- `display_currency` "BHD" becomes "LOCAL"; a saved invoice's figures follow the API's new names
  (`..._bhd` → `..._local`).

The downgrade turns every LOCAL back into BHD and the names back.

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-19
"""
import json
from typing import Any, Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0045'
down_revision: Union[str, Sequence[str], None] = '0044'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

EPOCH = "2000-01-01T00:00:00+00:00"
KEY, AUTO_KEY = "local_currency", "local_currency_auto_rate"
# (table, column) that can hold the local currency.
COLUMNS = (
    ("wallet_sales", "currency"),
    ("wallet_sale_parts", "currency"),
    ("electricity_bills", "currency"),
    ("partner_electricity_prices", "currency"),
    ("revenue_records", "currency"),
    ("rentals", "currency"),
    ("device_rates", "rental_price_currency"),
    ("fx_rates", "base"),
    ("fx_rates", "quote"),
)
CHECKED = ("electricity_bills", "partner_electricity_prices")
# The API's names in a saved invoice: every `bhd` is `local`, every `fils` is `minor`.
RENAMES = (("bhd", "local"), ("fils", "minor"))


PEG_SOURCE = "manual:peg_0.376"  # 0002's Bahraini dinar peg


def _holds_dinars(conn: Any) -> bool:
    """An upgrade of a panel that already keeps money in Bahraini dinars: a BHD amount or rate
    (the seed's peg aside), or any partner (the books are in use)."""
    if conn.scalar(sa.text("SELECT EXISTS (SELECT 1 FROM partners)")):
        return True
    for table, column in COLUMNS:
        # Names from COLUMNS above, never from input.
        query = f"SELECT EXISTS (SELECT 1 FROM {table} WHERE {column} = 'BHD'"  # noqa: S608
        if table == "fx_rates":
            query += f" AND source <> '{PEG_SOURCE}'"
        if conn.scalar(sa.text(query + ")")):
            return True
    return False


def seed_value(holds_dinars: bool) -> dict[str, Any]:
    from app.core.config import get_settings
    from app.services.local_currency import seed_fields

    if holds_dinars:
        return seed_fields(get_settings(), "BHD")
    return seed_fields(get_settings())


def _rename_keys(value: Any, pairs: tuple[tuple[str, str], ...], old_code: str,
                 new_code: str, drop: str | None = None) -> Any:
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k == drop:
                continue
            name = k
            for a, b in pairs:
                name = name.replace(a, b)
            if k == "currency" and v == old_code:
                v = new_code
            out[name] = _rename_keys(v, pairs, old_code, new_code, drop)
        return out
    if isinstance(value, list):
        return [_rename_keys(v, pairs, old_code, new_code, drop) for v in value]
    return value


def _invoices(pairs: tuple[tuple[str, str], ...], old_code: str, new_code: str,
              drop: str | None = None) -> None:
    conn = op.get_bind()
    for row_id, data in conn.execute(sa.text("SELECT id, data FROM partner_invoices")).all():
        new = _rename_keys(data, pairs, old_code, new_code, drop)
        if new != data:
            conn.execute(sa.text("UPDATE partner_invoices SET data = CAST(:d AS jsonb) WHERE id = :i"),
                         {"d": json.dumps(new, ensure_ascii=False), "i": row_id})


def _swap(old: str, new: str) -> None:
    for table in CHECKED:
        op.drop_constraint(op.f(f"ck_{table}_currency_known"), table, type_="check")
    if len(new) > 3:  # "LOCAL" needs more than the three letters these columns kept
        for table in CHECKED:
            op.alter_column(table, "currency", type_=sa.String(length=8),
                            existing_type=sa.String(length=3), existing_nullable=False)
    for table, column in COLUMNS:
        # Names from COLUMNS above, never from input.
        op.execute(sa.text(f"UPDATE {table} SET {column} = :new WHERE {column} = :old")  # noqa: S608
                   .bindparams(old=old, new=new))
    if len(new) <= 3:
        for table in CHECKED:
            op.alter_column(table, "currency", type_=sa.String(length=3),
                            existing_type=sa.String(length=8), existing_nullable=False)
    for table in CHECKED:
        op.create_check_constraint(op.f(f"ck_{table}_currency_known"), table,
                                   f"currency IN ('USD', '{new}')")
    op.execute(sa.text(
        "UPDATE app_settings SET value = CAST(:new AS jsonb) "
        "WHERE key = 'display_currency' AND value = CAST(:old AS jsonb)"
    ).bindparams(old=json.dumps(old), new=json.dumps(new)))


def upgrade() -> None:
    conn = op.get_bind()
    value = seed_value(_holds_dinars(conn))
    _swap("BHD", "LOCAL")
    _invoices(RENAMES, "BHD", "LOCAL")
    if value["code"] != "BHD":  # the dinar's peg would be read as this currency's rate
        conn.execute(sa.text("DELETE FROM fx_rates WHERE base = 'LOCAL' AND source = :peg"),
                     {"peg": PEG_SOURCE})
    conn.execute(
        sa.text("INSERT INTO app_settings (key, value, effective_from, reason) VALUES "
                "(:key, CAST(:value AS jsonb), CAST(:eff AS timestamptz), 'initial default')"),
        [{"key": KEY, "value": json.dumps(value, ensure_ascii=False), "eff": EPOCH},
         {"key": AUTO_KEY, "value": "false", "eff": EPOCH}],
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM app_settings WHERE key IN (:a, :b)")
               .bindparams(a=KEY, b=AUTO_KEY))
    _invoices(tuple((b, a) for a, b in RENAMES), "LOCAL", "BHD", drop="local_currency")
    _swap("LOCAL", "BHD")
    # Before 0045 every install had the dinar's peg (0002 seeds it).
    conn = op.get_bind()
    if not conn.scalar(sa.text("SELECT EXISTS (SELECT 1 FROM fx_rates WHERE source = :peg)"),
                       {"peg": PEG_SOURCE}):
        conn.execute(sa.text(
            "INSERT INTO fx_rates (base, quote, rate, as_of, source) VALUES ('BHD', 'USD',"
            " 2.659574468085106382978723404, CAST(:eff AS timestamptz), :peg)"),
            {"eff": EPOCH, "peg": PEG_SOURCE})
