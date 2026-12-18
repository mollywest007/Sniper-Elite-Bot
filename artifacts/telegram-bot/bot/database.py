import asyncio
import asyncpg
import secrets
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP
from typing import Any, Optional
from .config import (
    DATABASE_URL,
    BOT_WALLET_ADDRESS,
)
from .logger import logger
from .config import MINIMUM_SNIPE_BALANCE_SOL

_pool: Optional[asyncpg.Pool] = None


class DepositAlreadyCreditedError(RuntimeError):
    """Raised when a transaction hash has already credited an account."""


class InsufficientSnipeBalanceError(ValueError):
    """Raised when a user has less than the required balance to snipe."""


class DuplicateManualPayoutSignatureError(RuntimeError):
    """Raised when a transaction signature was already used for a payout."""


class UserResetConflictError(RuntimeError):
    """Raised when reset rows differ from the counts shown for confirmation."""


def _dsn() -> str:
    url = DATABASE_URL
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    return url


async def init_pool() -> None:
    global _pool
    _pool = await asyncpg.create_pool(_dsn(), min_size=4, max_size=15)
    logger.info("Database pool created")


async def close_pool() -> None:
    global _pool
    if _pool:
        await _pool.close()


def pool() -> asyncpg.Pool:
    assert _pool is not None, "DB pool not initialized"
    return _pool


async def seed() -> None:
    async with pool().acquire() as conn:
        wallets = await conn.fetch("SELECT id, address FROM wallets LIMIT 1")
        if not wallets:
            await conn.execute(
                """INSERT INTO wallets (name, address, private_key, balance_sol, balance_usdc, is_active)
                   VALUES ($1,$2,$3,'0','0',true)""",
                "Bot Wallet", BOT_WALLET_ADDRESS, "",
            )
            logger.info("Seeded bot wallet")
        elif wallets[0]["address"] != BOT_WALLET_ADDRESS:
            await conn.execute(
                "UPDATE wallets SET address=$1, private_key='' WHERE id=$2",
                BOT_WALLET_ADDRESS, wallets[0]["id"],
            )
            logger.info("Updated wallet address to %s", BOT_WALLET_ADDRESS)

        settings = await conn.fetch("SELECT id FROM settings LIMIT 1")
        if not settings:
            await conn.execute("INSERT INTO settings DEFAULT VALUES")
            logger.info("Seeded default settings")

        await conn.execute(
            """CREATE TABLE IF NOT EXISTS bot_users (
                telegram_id BIGINT PRIMARY KEY,
                wallet_generated BOOLEAN NOT NULL DEFAULT FALSE,
                first_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                username TEXT,
                username_checked_at TIMESTAMPTZ
            )"""
        )
        await conn.execute(
            """ALTER TABLE bot_users ADD COLUMN IF NOT EXISTS
               last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW()"""
        )
        await conn.execute(
            """CREATE TABLE IF NOT EXISTS bot_accounts (
                telegram_user_id BIGINT PRIMARY KEY REFERENCES bot_users(telegram_id)
                    ON DELETE CASCADE,
                wallet_id INTEGER NOT NULL REFERENCES wallets(id),
                wallet_address TEXT NOT NULL,
                balance_sol NUMERIC(18,9) NOT NULL DEFAULT 0,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )"""
        )
        await conn.execute(
            """CREATE TABLE IF NOT EXISTS bot_transactions (
                id BIGSERIAL PRIMARY KEY,
                telegram_user_id BIGINT NOT NULL REFERENCES bot_accounts(telegram_user_id)
                    ON DELETE CASCADE,
                transaction_type TEXT NOT NULL CHECK (
                    transaction_type IN ('deposit', 'withdrawal', 'trade')
                ),
                amount_sol NUMERIC(18,9) NOT NULL,
                balance_after NUMERIC(18,9) NOT NULL,
                tx_hash TEXT,
                description TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )"""
        )
        await conn.execute(
            """CREATE TABLE IF NOT EXISTS bot_manual_payouts (
                id BIGSERIAL PRIMARY KEY,
                telegram_user_id BIGINT NOT NULL
                    REFERENCES bot_accounts(telegram_user_id) ON DELETE CASCADE,
                destination_address TEXT NOT NULL,
                amount_sol NUMERIC(18,9) NOT NULL CHECK (amount_sol > 0),
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'paid', 'rejected')),
                tx_signature TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                processed_at TIMESTAMPTZ,
                processed_by BIGINT
            )"""
        )
        await conn.execute(
            """CREATE INDEX IF NOT EXISTS bot_manual_payouts_status_created_idx
               ON bot_manual_payouts(status, created_at)"""
        )
        await conn.execute(
            """CREATE UNIQUE INDEX IF NOT EXISTS bot_manual_payouts_tx_signature_idx
               ON bot_manual_payouts(tx_signature)
               WHERE tx_signature IS NOT NULL"""
        )
        for table in ("positions", "trades", "snipers", "copy_trades", "limit_orders", "dca_setups"):
            await conn.execute(
                f"""ALTER TABLE {table}
                    ADD COLUMN IF NOT EXISTS telegram_user_id BIGINT
                    REFERENCES bot_accounts(telegram_user_id) ON DELETE CASCADE"""
            )
            await conn.execute(
                f"""CREATE INDEX IF NOT EXISTS {table}_telegram_user_id_idx
                    ON {table}(telegram_user_id)"""
            )
        await conn.execute(
            """ALTER TABLE positions
               ADD COLUMN IF NOT EXISTS take_profit_percent NUMERIC(8,2)
                   NOT NULL DEFAULT 50"""
        )
        await conn.execute(
            """ALTER TABLE positions
               ADD COLUMN IF NOT EXISTS stop_loss_percent NUMERIC(8,2)
                   NOT NULL DEFAULT 20"""
        )
        await conn.execute(
            """ALTER TABLE positions
               ADD COLUMN IF NOT EXISTS auto_sell BOOLEAN
                   NOT NULL DEFAULT TRUE"""
        )
        await conn.execute(
            """ALTER TABLE positions
               ADD COLUMN IF NOT EXISTS invested_sol NUMERIC(18,9)"""
        )
        await conn.execute(
            """UPDATE positions
               SET invested_sol=ROUND(amount_tokens * entry_price_sol, 9)
               WHERE invested_sol IS NULL"""
        )
        await conn.execute(
            """ALTER TABLE positions
               ALTER COLUMN invested_sol SET NOT NULL"""
        )
        await conn.execute(
            "ALTER TABLE positions ALTER COLUMN auto_sell SET DEFAULT TRUE"
        )
        await conn.execute(
            """CREATE INDEX IF NOT EXISTS bot_transactions_user_created_idx
               ON bot_transactions(telegram_user_id, created_at DESC)"""
        )
        await conn.execute(
            """CREATE UNIQUE INDEX IF NOT EXISTS bot_transactions_type_hash_idx
               -- A verified deposit hash may only credit one Telegram account.
               ON bot_transactions(transaction_type, tx_hash)
               WHERE tx_hash IS NOT NULL"""
        )


async def load_wallet_generated_users() -> set[int]:
    async with pool().acquire() as conn:
        rows = await conn.fetch(
            """SELECT telegram_id FROM bot_users WHERE wallet_generated = TRUE
               UNION
               SELECT telegram_user_id FROM bot_transactions"""
        )
        return {int(r["telegram_id"]) for r in rows}


async def activate_wallet_account(user_id: int) -> None:
    """Activate a Telegram user's ledger on the configured shared wallet."""
    async with pool().acquire() as conn:
        async with conn.transaction():
            wallet = await conn.fetchrow(
                "SELECT id, address FROM wallets WHERE address=$1",
                BOT_WALLET_ADDRESS,
            )
            if not wallet:
                raise RuntimeError("Shared bot wallet is not configured")
            await conn.execute(
                """INSERT INTO bot_users
                       (telegram_id, wallet_generated, last_seen_at)
                   VALUES ($1, TRUE, NOW())
                   ON CONFLICT (telegram_id)
                   DO UPDATE SET wallet_generated = TRUE, last_seen_at = NOW()""",
                user_id,
            )
            await conn.execute(
                """INSERT INTO bot_accounts
                       (telegram_user_id, wallet_id, wallet_address)
                   VALUES ($1, $2, $3)
                   ON CONFLICT (telegram_user_id) DO NOTHING""",
                user_id, wallet["id"], wallet["address"],
            )


async def ensure_bot_user(user_id: int) -> None:
    async with pool().acquire() as conn:
        await conn.execute(
            """INSERT INTO bot_users (telegram_id)
               VALUES ($1)
               ON CONFLICT DO NOTHING""",
            user_id,
        )
        wallet = await conn.fetchrow(
            "SELECT id, address FROM wallets WHERE address=$1", BOT_WALLET_ADDRESS
        )
        if not wallet:
            raise RuntimeError("Shared bot wallet is not configured")
        await conn.execute(
            """INSERT INTO bot_accounts
                   (telegram_user_id, wallet_id, wallet_address)
               VALUES ($1, $2, $3)
               ON CONFLICT (telegram_user_id) DO NOTHING""",
            user_id, wallet["id"], wallet["address"],
        )


def _normalize_telegram_username(username: str | None) -> str | None:
    normalized = username.strip().lstrip("@").lower() if username else None
    return normalized or None


async def touch_bot_user(user_id: int, username: str | None = None) -> None:
    """Record recent activity and the user's current Telegram username."""
    normalized_username = _normalize_telegram_username(username)
    async with pool().acquire() as conn:
        await conn.execute(
            """INSERT INTO bot_users
                   (telegram_id, last_seen_at, username, username_checked_at)
               VALUES ($1, NOW(), $2, NOW())
               ON CONFLICT (telegram_id)
               DO UPDATE SET
                   last_seen_at = NOW(),
                   username = EXCLUDED.username,
                   username_checked_at = NOW()""",
            user_id, normalized_username,
        )


async def get_user_ids_pending_username_backfill() -> list[int]:
    async with pool().acquire() as conn:
        rows = await conn.fetch(
            """SELECT telegram_id FROM bot_users
               WHERE username_checked_at IS NULL
               ORDER BY telegram_id"""
        )
    return [int(row["telegram_id"]) for row in rows]


async def save_backfilled_telegram_username(
    user_id: int,
    username: str | None,
) -> bool:
    """Save a reachable user's current username without touching other fields."""
    normalized_username = _normalize_telegram_username(username)
    async with pool().acquire() as conn:
        result = await conn.execute(
            """UPDATE bot_users
               SET username=$1, username_checked_at=NOW()
               WHERE telegram_id=$2 AND username_checked_at IS NULL""",
            normalized_username, user_id,
        )
    return result.endswith(" 1")


async def find_user_ids_by_username(username: str) -> list[int]:
    """Return every exact, case-normalized username match; never choose implicitly."""
    normalized_username = _normalize_telegram_username(username)
    if not normalized_username:
        return []
    async with pool().acquire() as conn:
        rows = await conn.fetch(
            """SELECT telegram_id FROM bot_users
               WHERE username=$1
               ORDER BY telegram_id""",
            normalized_username,
        )
    return [int(row["telegram_id"]) for row in rows]


async def get_custom_snipe_minimum(user_id: int) -> Decimal | None:
    async with pool().acquire() as conn:
        value = await conn.fetchval(
            """SELECT minimum_balance_sol
               FROM custom_snipe_minimums
               WHERE telegram_user_id=$1""",
            user_id,
        )
    return Decimal(str(value)) if value is not None else None


async def set_custom_snipe_minimum(
    user_id: int,
    minimum_balance_sol: Decimal | str | float,
) -> None:
    value = Decimal(str(minimum_balance_sol))
    if not value.is_finite() or value <= 0:
        raise ValueError("Custom snipe minimum must be a positive number")
    async with pool().acquire() as conn:
        await conn.execute(
            """INSERT INTO custom_snipe_minimums
                   (telegram_user_id, minimum_balance_sol, updated_at)
               VALUES ($1, $2, NOW())
               ON CONFLICT (telegram_user_id)
               DO UPDATE SET
                   minimum_balance_sol=EXCLUDED.minimum_balance_sol,
                   updated_at=NOW()""",
            user_id,
            value,
        )


async def clear_custom_snipe_minimum(user_id: int) -> bool:
    async with pool().acquire() as conn:
        result = await conn.execute(
            "DELETE FROM custom_snipe_minimums WHERE telegram_user_id=$1",
            user_id,
        )
    return result.endswith(" 1")


async def list_custom_snipe_minimums() -> list[dict[str, Any]]:
    async with pool().acquire() as conn:
        rows = await conn.fetch(
            """SELECT m.telegram_user_id, m.minimum_balance_sol, u.username
               FROM custom_snipe_minimums AS m
               LEFT JOIN bot_users AS u ON u.telegram_id=m.telegram_user_id
               ORDER BY m.telegram_user_id"""
        )
    return [
        {
            "telegram_user_id": int(row["telegram_user_id"]),
            "minimum_balance_sol": Decimal(str(row["minimum_balance_sol"])),
            "username": row["username"],
        }
        for row in rows
    ]


async def is_user_blocked(user_id: int) -> bool:
    """Check the persistent access list without changing any user data."""
    async with pool().acquire() as conn:
        return bool(
            await conn.fetchval(
                "SELECT EXISTS (SELECT 1 FROM telegram_user_blocks WHERE telegram_user_id=$1)",
                user_id,
            )
        )


async def get_blocked_user_ids() -> set[int]:
    async with pool().acquire() as conn:
        rows = await conn.fetch("SELECT telegram_user_id FROM telegram_user_blocks")
    return {int(row["telegram_user_id"]) for row in rows}


async def get_user_block(user_id: int) -> dict[str, Any] | None:
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            """SELECT telegram_user_id, username_at_block, reason, blocked_at,
                      monitor_open_trades
               FROM telegram_user_blocks
               WHERE telegram_user_id=$1""",
            user_id,
        )
    if not row:
        return None
    return {
        "telegram_user_id": int(row["telegram_user_id"]),
        "username_at_block": row["username_at_block"],
        "reason": row["reason"],
        "blocked_at": row["blocked_at"],
        "monitor_open_trades": bool(row["monitor_open_trades"]),
    }


async def get_user_block_preview(user_id: int) -> dict[str, Any]:
    """Read a target's public username, ledger balance, and open positions."""
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            """SELECT u.username,
                      COALESCE(a.balance_sol, 0) AS balance_sol,
                      (SELECT count(*) FROM positions p
                       WHERE p.telegram_user_id=$1) AS open_positions
               FROM (SELECT $1::BIGINT AS telegram_id) target
               LEFT JOIN bot_users u ON u.telegram_id=target.telegram_id
               LEFT JOIN bot_accounts a ON a.telegram_user_id=target.telegram_id""",
            user_id,
        )
    return {
        "username": row["username"] if row else None,
        "balance_sol": Decimal(str(row["balance_sol"])) if row else Decimal("0"),
        "open_positions": int(row["open_positions"]) if row else 0,
    }


async def create_user_block(
    user_id: int,
    username_at_block: str | None,
    reason: str | None,
    monitor_open_trades: bool,
) -> bool:
    """Add one persistent block without updating user, account, or trade rows."""
    async with pool().acquire() as conn:
        inserted_id = await conn.fetchval(
            """INSERT INTO telegram_user_blocks
                   (telegram_user_id, username_at_block, reason, blocked_at,
                    monitor_open_trades)
               VALUES ($1, $2, $3, NOW(), $4)
               ON CONFLICT (telegram_user_id) DO NOTHING
               RETURNING telegram_user_id""",
            user_id,
            username_at_block,
            reason,
            monitor_open_trades,
        )
    return inserted_id is not None


async def remove_user_block(user_id: int) -> bool:
    """Remove only the selected user's access block."""
    async with pool().acquire() as conn:
        removed_id = await conn.fetchval(
            """DELETE FROM telegram_user_blocks
               WHERE telegram_user_id=$1
               RETURNING telegram_user_id""",
            user_id,
        )
    return removed_id is not None


async def list_user_blocks() -> list[dict[str, Any]]:
    async with pool().acquire() as conn:
        rows = await conn.fetch(
            """SELECT telegram_user_id, username_at_block, reason, blocked_at,
                      monitor_open_trades
               FROM telegram_user_blocks
               ORDER BY blocked_at DESC, telegram_user_id"""
        )
    return [
        {
            "telegram_user_id": int(row["telegram_user_id"]),
            "username_at_block": row["username_at_block"],
            "reason": row["reason"],
            "blocked_at": row["blocked_at"],
            "monitor_open_trades": bool(row["monitor_open_trades"]),
        }
        for row in rows
    ]


async def _fetch_user_reset_counts(conn: asyncpg.Connection, user_id: int) -> dict[str, int]:
    row = await conn.fetchrow(
        """SELECT
             (SELECT count(*) FROM bot_users WHERE telegram_id=$1) AS bot_users,
             (SELECT count(*) FROM custom_snipe_minimums WHERE telegram_user_id=$1) AS custom_snipe_minimums,
             (SELECT count(*) FROM bot_accounts WHERE telegram_user_id=$1) AS bot_accounts,
             (SELECT count(*) FROM bot_transactions WHERE telegram_user_id=$1) AS bot_transactions,
             (SELECT count(*) FROM bot_manual_payouts WHERE telegram_user_id=$1) AS bot_manual_payouts,
             (SELECT count(*) FROM copy_trades WHERE telegram_user_id=$1) AS copy_trades,
             (SELECT count(*) FROM dca_setups WHERE telegram_user_id=$1) AS dca_setups,
             (SELECT count(*) FROM limit_orders WHERE telegram_user_id=$1) AS limit_orders,
             (SELECT count(*) FROM positions WHERE telegram_user_id=$1) AS positions,
             (SELECT count(*) FROM snipers WHERE telegram_user_id=$1) AS snipers,
             (SELECT count(*) FROM trades WHERE telegram_user_id=$1) AS trades""",
        user_id,
    )
    return {key: int(row[key]) for key in row.keys()}


async def get_user_reset_counts(user_id: int) -> dict[str, int]:
    async with pool().acquire() as conn:
        return await _fetch_user_reset_counts(conn, user_id)


async def reset_user_account_data(
    user_id: int,
    expected_counts: dict[str, int],
) -> dict[str, int]:
    """Delete only one Telegram user's rows; leave shared wallets and globals alone."""
    async with pool().acquire() as conn:
        async with conn.transaction():
            # These locks prevent new foreign-key child rows from racing the reset.
            await conn.fetchrow(
                "SELECT telegram_id FROM bot_users WHERE telegram_id=$1 FOR UPDATE",
                user_id,
            )
            await conn.fetchrow(
                "SELECT telegram_user_id FROM bot_accounts "
                "WHERE telegram_user_id=$1 FOR UPDATE",
                user_id,
            )
            current_counts = await _fetch_user_reset_counts(conn, user_id)
            if (
                current_counts != expected_counts
                or current_counts["bot_users"] != 1
                or current_counts["bot_accounts"] != 1
            ):
                raise UserResetConflictError(
                    "Account rows changed after reset confirmation."
                )

            for statement in (
                "DELETE FROM custom_snipe_minimums WHERE telegram_user_id=$1",
                "DELETE FROM bot_transactions WHERE telegram_user_id=$1",
                "DELETE FROM bot_manual_payouts WHERE telegram_user_id=$1",
                "DELETE FROM positions WHERE telegram_user_id=$1",
                "DELETE FROM trades WHERE telegram_user_id=$1",
                "DELETE FROM snipers WHERE telegram_user_id=$1",
                "DELETE FROM copy_trades WHERE telegram_user_id=$1",
                "DELETE FROM dca_setups WHERE telegram_user_id=$1",
                "DELETE FROM limit_orders WHERE telegram_user_id=$1",
                "DELETE FROM bot_accounts WHERE telegram_user_id=$1",
                "DELETE FROM bot_users WHERE telegram_id=$1",
            ):
                await conn.execute(statement, user_id)
            return current_counts


async def get_monthly_user_count() -> int:
    """Return base (931) + distinct users active in the last 30 days."""
    BASE = 931
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            """SELECT COUNT(*) AS cnt FROM bot_users
               WHERE last_seen_at >= NOW() - INTERVAL '30 days'"""
        )
        return BASE + (int(row["cnt"]) if row else 0)


async def get_wallet_balance() -> float:
    """Read cached balance from DB (fast)."""
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            "SELECT balance_sol FROM wallets WHERE address=$1", BOT_WALLET_ADDRESS
        )
        return float(row["balance_sol"]) if row else 0.0


async def update_wallet_balance(amount: float) -> None:
    async with pool().acquire() as conn:
        await conn.execute(
            "UPDATE wallets SET balance_sol=$1 WHERE address=$2",
            f"{amount:.9f}", BOT_WALLET_ADDRESS,
        )


async def sync_wallet_balance(address: str) -> float:
    """Fetch real SOL balance from Solana RPC, save to DB, return it.
    Falls back to cached DB value if RPC is unreachable.
    """
    from .solana import fetch_sol_balance
    live = await fetch_sol_balance(address)
    if live is None:
        return await get_wallet_balance()
    async with pool().acquire() as conn:
        await conn.execute(
            "UPDATE wallets SET balance_sol=$1 WHERE address=$2",
            f"{live:.9f}", address,
        )
    return live


async def get_user_balance(user_id: int, *, ensure: bool = True) -> float:
    """Read only this Telegram user's internal ledger balance.

    The shared Solana wallet is deliberately not used here. It is the common
    on-chain address, while balances shown in the bot belong to bot_accounts.
    """
    if ensure:
        await ensure_bot_user(user_id)
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            "SELECT balance_sol FROM bot_accounts WHERE telegram_user_id=$1",
            user_id,
        )
        return float(row["balance_sol"]) if row else 0.0


async def get_display_balance(user: Any, refresh: bool = False) -> float:
    """Return the authenticated Telegram user's isolated ledger balance."""
    user_id = getattr(user, "id", None)
    if user_id is None:
        return 0.0
    return await get_user_balance(int(user_id))


def normalise_withdrawal_amount(
    requested: str | float | Decimal,
    available: str | float | Decimal,
) -> Decimal | None:
    """Accept the displayed rounded maximum without allowing an overdraft.

    Balances are stored to nine decimal places but displayed to four. A user
    entering the displayed value can therefore be a few lamports above the
    exact ledger amount. In that one rounding case, debit the exact available
    amount instead of rejecting a valid full withdrawal.
    """
    try:
        requested_dec = Decimal(str(requested))
        available_dec = Decimal(str(available))
    except (InvalidOperation, ValueError, TypeError):
        return None

    if requested_dec <= 0 or available_dec < 0:
        return None

    if requested_dec > available_dec:
        displayed_requested = requested_dec.quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )
        displayed_available = available_dec.quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )
        if displayed_requested != displayed_available:
            return None
        requested_dec = available_dec

    return requested_dec.quantize(Decimal("0.000000001"), rounding=ROUND_DOWN)


async def create_manual_payout_request(
    user_id: int,
    destination_address: str,
    amount_sol: str | float | Decimal,
) -> dict[str, Any]:
    """Reserve balance and create a pending manual payout in one transaction."""
    try:
        amount = Decimal(str(amount_sol)).quantize(
            Decimal("0.000000001"),
            rounding=ROUND_DOWN,
        )
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("Invalid payout amount") from exc
    if amount <= 0 or not destination_address:
        raise ValueError("A destination and positive payout amount are required")

    await ensure_bot_user(user_id)
    async with pool().acquire() as conn:
        async with conn.transaction():
            balance_row = await conn.fetchrow(
                """UPDATE bot_accounts
                   SET balance_sol=balance_sol-$1, updated_at=NOW()
                   WHERE telegram_user_id=$2 AND balance_sol >= $1
                   RETURNING balance_sol""",
                f"{amount:.9f}",
                user_id,
            )
            if not balance_row:
                raise ValueError("Insufficient user balance")

            payout = await conn.fetchrow(
                """INSERT INTO bot_manual_payouts
                   (telegram_user_id, destination_address, amount_sol)
                   VALUES ($1,$2,$3)
                   RETURNING *""",
                user_id,
                destination_address,
                f"{amount:.9f}",
            )
            ledger_hash = f"manual-payout-request-{secrets.token_hex(24)}"
            await conn.execute(
                """INSERT INTO bot_transactions
                   (telegram_user_id, transaction_type, amount_sol,
                    balance_after, tx_hash, description)
                   VALUES ($1,'withdrawal',$2,$3,$4,$5)""",
                user_id,
                f"{-amount:.9f}",
                balance_row["balance_sol"],
                ledger_hash,
                f"Manual payout request #{payout['id']}",
            )
            result = dict(payout)
            result["amount_sol"] = float(payout["amount_sol"])
            result["balance_after"] = float(balance_row["balance_sol"])
            return result


async def get_manual_payout_request(request_id: int) -> dict[str, Any] | None:
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM bot_manual_payouts WHERE id=$1",
            request_id,
        )
    return dict(row) if row else None


async def get_pending_manual_payouts(limit: int = 10) -> list[dict[str, Any]]:
    async with pool().acquire() as conn:
        rows = await conn.fetch(
            """SELECT * FROM bot_manual_payouts
               WHERE status='pending'
               ORDER BY created_at ASC
               LIMIT $1""",
            max(1, min(int(limit), 50)),
        )
    return [dict(row) for row in rows]


async def mark_manual_payout_paid(
    request_id: int,
    tx_signature: str,
    admin_user_id: int,
) -> dict[str, Any] | None:
    try:
        async with pool().acquire() as conn:
            async with conn.transaction():
                payout = await conn.fetchrow(
                    "SELECT * FROM bot_manual_payouts WHERE id=$1 FOR UPDATE",
                    request_id,
                )
                if not payout or payout["status"] != "pending":
                    return None
                updated = await conn.fetchrow(
                    """UPDATE bot_manual_payouts
                       SET status='paid', tx_signature=$2, processed_at=NOW(),
                           processed_by=$3
                       WHERE id=$1 AND status='pending'
                       RETURNING *""",
                    request_id,
                    tx_signature,
                    admin_user_id,
                )
                return dict(updated) if updated else None
    except asyncpg.UniqueViolationError as exc:
        raise DuplicateManualPayoutSignatureError(
            "This transaction signature was already used"
        ) from exc


async def reject_manual_payout_request(
    request_id: int,
    admin_user_id: int,
) -> dict[str, Any] | None:
    async with pool().acquire() as conn:
        async with conn.transaction():
            payout = await conn.fetchrow(
                "SELECT * FROM bot_manual_payouts WHERE id=$1 FOR UPDATE",
                request_id,
            )
            if not payout or payout["status"] != "pending":
                return None

            amount = Decimal(str(payout["amount_sol"]))
            balance_row = await conn.fetchrow(
                """UPDATE bot_accounts
                   SET balance_sol=balance_sol+$1, updated_at=NOW()
                   WHERE telegram_user_id=$2
                   RETURNING balance_sol""",
                f"{amount:.9f}",
                payout["telegram_user_id"],
            )
            if not balance_row:
                raise ValueError("User account is unavailable for payout refund")

            updated = await conn.fetchrow(
                """UPDATE bot_manual_payouts
                   SET status='rejected', processed_at=NOW(), processed_by=$2
                   WHERE id=$1 AND status='pending'
                   RETURNING *""",
                request_id,
                admin_user_id,
            )
            if not updated:
                return None

            refund_hash = f"manual-payout-refund-{request_id}-{secrets.token_hex(16)}"
            await conn.execute(
                """INSERT INTO bot_transactions
                   (telegram_user_id, transaction_type, amount_sol,
                    balance_after, tx_hash, description)
                   VALUES ($1,'withdrawal',$2,$3,$4,$5)""",
                payout["telegram_user_id"],
                f"{amount:.9f}",
                balance_row["balance_sol"],
                refund_hash,
                f"Refund for rejected manual payout #{request_id}",
            )
            result = dict(updated)
            result["amount_sol"] = float(amount)
            result["balance_after"] = float(balance_row["balance_sol"])
            return result


async def _change_user_balance(
    user_id: int,
    delta: float,
    transaction_type: str,
    *,
    tx_hash: str | None = None,
    description: str | None = None,
) -> float:
    """Atomically update one account and append its ledger entry.

    A conditional debit prevents negative balances and prevents two concurrent
    Telegram updates from spending the same funds.
    """
    if transaction_type not in ("deposit", "withdrawal", "trade"):
        raise ValueError(f"Unsupported transaction type: {transaction_type}")
    await ensure_bot_user(user_id)
    async with pool().acquire() as conn:
        async with conn.transaction():
            if delta < 0:
                row = await conn.fetchrow(
                    """UPDATE bot_accounts
                       SET balance_sol = balance_sol + $1, updated_at = NOW()
                       WHERE telegram_user_id=$2 AND balance_sol >= $3
                       RETURNING balance_sol""",
                    f"{delta:.9f}", user_id, f"{abs(delta):.9f}",
                )
            else:
                row = await conn.fetchrow(
                    """UPDATE bot_accounts
                       SET balance_sol = balance_sol + $1, updated_at = NOW()
                       WHERE telegram_user_id=$2
                       RETURNING balance_sol""",
                    f"{delta:.9f}", user_id,
                )
            if not row:
                raise ValueError("Insufficient user balance")
            balance = row["balance_sol"]
            await conn.execute(
                """INSERT INTO bot_transactions
                   (telegram_user_id, transaction_type, amount_sol,
                    balance_after, tx_hash, description)
                   VALUES ($1,$2,$3,$4,$5,$6)""",
                user_id, transaction_type, f"{delta:.9f}",
                balance, tx_hash, description,
            )
            return float(balance)


async def credit_user_deposit(
    user_id: int, amount_sol: float, tx_hash: str, description: str = "Verified deposit"
) -> float:
    """Credit a deposit after an external/on-chain verifier attributes it."""
    if amount_sol <= 0 or not tx_hash:
        raise ValueError("Deposit amount and transaction hash are required")
    try:
        return await _change_user_balance(
            user_id, amount_sol, "deposit", tx_hash=tx_hash, description=description
        )
    except asyncpg.UniqueViolationError as exc:
        raise DepositAlreadyCreditedError(
            "This deposit transaction hash has already been credited"
        ) from exc


async def debit_user_balance(
    user_id: int,
    amount_sol: float,
    transaction_type: str,
    tx_hash: str,
    description: str,
) -> float:
    if amount_sol <= 0:
        raise ValueError("Amount must be positive")
    return await _change_user_balance(
        user_id, -amount_sol, transaction_type,
        tx_hash=tx_hash, description=description,
    )


async def execute_user_trade(
    user_id: int,
    wallet_id: int,
    contract_address: str,
    amount_sol: float,
    slippage_percent: float,
    priority_fee: str,
    tx_hash: str,
    market: dict[str, Any] | None = None,
    take_profit_percent: float = 50,
    stop_loss_percent: float = 20,
    auto_sell: bool = True,
    minimum_balance_sol: Decimal | str | float = MINIMUM_SNIPE_BALANCE_SOL,
) -> int:
    """Debit, ledger, and persist a trade/sniper atomically for one user."""
    if amount_sol <= 0:
        raise ValueError("Amount must be positive")
    minimum_balance = Decimal(str(minimum_balance_sol))
    if not minimum_balance.is_finite() or minimum_balance <= 0:
        raise ValueError("Minimum snipe balance must be positive")
    if take_profit_percent <= 0 or stop_loss_percent <= 0:
        raise ValueError("Take profit and stop loss must be positive")
    if not market:
        raise ValueError("Token market price is unavailable")
    try:
        price_sol = float(market["price_sol"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("Token market price is unavailable")
    if price_sol <= 0:
        raise ValueError("Token market price is unavailable")
    amount_tokens = amount_sol / price_sol
    await ensure_bot_user(user_id)
    async with pool().acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                """UPDATE bot_accounts
                   SET balance_sol = balance_sol - $1, updated_at = NOW()
                   WHERE telegram_user_id=$2
                     AND balance_sol >= $1
                     AND balance_sol >= $3
                   RETURNING balance_sol""",
                f"{amount_sol:.9f}", user_id, minimum_balance,
            )
            if not row:
                raise InsufficientSnipeBalanceError(
                    f"Minimum snipe balance is {minimum_balance:.2f} SOL"
                )
            balance = row["balance_sol"]
            await conn.execute(
                """INSERT INTO bot_transactions
                   (telegram_user_id, transaction_type, amount_sol,
                    balance_after, tx_hash, description)
                   VALUES ($1,'trade',$2,$3,$4,$5)""",
                user_id, f"{-amount_sol:.9f}", balance, tx_hash,
                f"Buy {contract_address}",
            )
            await conn.execute(
                """INSERT INTO trades
                   (telegram_user_id, wallet_id, type, token_symbol, token_name,
                    contract_address, amount_sol, amount_tokens, price_sol,
                    tx_hash, status)
                   VALUES ($1,$2,'buy',$3,$4,$5,$6,$7,$8,$9,
                           'success'::trade_status)""",
                user_id, wallet_id,
                market.get("symbol") or "TOKEN",
                market.get("name") or "Unknown",
                contract_address,
                f"{amount_sol:.9f}",
                f"{amount_tokens:.9f}",
                f"{price_sol:.18f}",
                tx_hash,
            )
            await conn.execute(
                """INSERT INTO snipers
                   (telegram_user_id, wallet_id, contract_address,
                    buy_amount_sol, slippage_percent, priority_fee, status, attempts)
                   VALUES ($1,$2,$3,$4,$5,$6::priority_fee,'sniped'::sniper_status,1)""",
                user_id, wallet_id, contract_address, f"{amount_sol:.9f}",
                f"{slippage_percent:.2f}", priority_fee,
            )
            position = await conn.fetchrow(
                """INSERT INTO positions
                   (telegram_user_id, wallet_id, token_symbol, token_name,
                    contract_address, amount_tokens, invested_sol, value_sol,
                    entry_price_sol, current_price_sol, pnl_percent, pnl_sol,
                    market_cap_usd, liquidity_usd,
                    take_profit_percent, stop_loss_percent, auto_sell)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,$7,$8,$8,'0','0',$9,$10,$11,$12,$13)
                   RETURNING id""",
                user_id,
                wallet_id,
                market.get("symbol") or "TOKEN",
                market.get("name") or "Unknown",
                contract_address,
                f"{amount_tokens:.9f}",
                f"{amount_sol:.9f}",
                f"{price_sol:.18f}",
                f"{float(market.get('market_cap') or 0):.2f}",
                f"{float(market.get('liquidity') or 0):.2f}",
                f"{take_profit_percent:.2f}",
                f"{stop_loss_percent:.2f}",
                auto_sell,
            )
            return int(position["id"])


async def settle_position_if_triggered(
    position_id: int,
    current_price_sol: float,
    market: dict[str, Any],
    *,
    force: bool = False,
    user_id: int | None = None,
) -> dict[str, Any] | None:
    """Close an open position and credit its remaining market value.

    The position lock and ledger credit share one transaction so a scheduled
    monitor cannot sell the same position twice or credit a partial result.
    The buy amount was already debited when the position opened, so credit only
    the current proceeds here; the difference from the buy cost is the P/L.
    With force=True, close it manually regardless of TP/SL. When user_id is
    provided, only that user's position can be closed.
    """
    if current_price_sol <= 0:
        return None

    async with pool().acquire() as conn:
        async with conn.transaction():
            if user_id is None:
                position = await conn.fetchrow(
                    "SELECT * FROM positions WHERE id=$1 FOR UPDATE",
                    position_id,
                )
            else:
                position = await conn.fetchrow(
                    """SELECT * FROM positions
                       WHERE id=$1 AND telegram_user_id=$2
                       FOR UPDATE""",
                    position_id,
                    user_id,
                )
            if not position:
                return None

            try:
                current_price = Decimal(str(current_price_sol))
                amount_tokens = Decimal(str(position["amount_tokens"]))
                invested_sol = Decimal(str(position["invested_sol"]))
                if not current_price.is_finite() or current_price <= 0:
                    return None
                value_sol = (amount_tokens * current_price).quantize(
                    Decimal("0.000000001"),
                    rounding=ROUND_HALF_UP,
                )
                pnl_sol = value_sol - invested_sol
                pnl_percent = (
                    float(pnl_sol / invested_sol * 100)
                    if invested_sol
                    else 0.0
                )
            except (InvalidOperation, TypeError, ValueError):
                logger.exception(
                    "Invalid cost basis or quote for position %s", position_id
                )
                return None
            take_profit_percent = float(position["take_profit_percent"])
            stop_loss_percent = float(position["stop_loss_percent"])

            if not force and (
                not position["auto_sell"]
                or (
                    pnl_percent < take_profit_percent
                    and pnl_percent > -stop_loss_percent
                )
            ):
                await conn.execute(
                    """UPDATE positions
                       SET value_sol=$1, current_price_sol=$2, pnl_percent=$3,
                           pnl_sol=$4, market_cap_usd=$5, liquidity_usd=$6
                       WHERE id=$7""",
                    f"{value_sol:.9f}",
                    f"{current_price_sol:.18f}",
                    f"{pnl_percent:.4f}",
                    f"{pnl_sol:.9f}",
                    f"{float(market.get('market_cap') or 0):.2f}",
                    f"{float(market.get('liquidity') or 0):.2f}",
                    position_id,
                )
                return None

            reason = (
                "manual_close"
                if force
                else "take_profit"
                if pnl_percent >= take_profit_percent
                else "stop_loss"
            )
            tx_prefix = "internal-close" if force else "auto-sell"
            tx_hash = f"{tx_prefix}-{position_id}-{secrets.token_hex(24)}"
            balance_row = await conn.fetchrow(
                """UPDATE bot_accounts
                   SET balance_sol = balance_sol + $1, updated_at = NOW()
                   WHERE telegram_user_id=$2
                   RETURNING balance_sol""",
                f"{value_sol:.9f}",
                position["telegram_user_id"],
            )
            if not balance_row:
                raise ValueError("User account is unavailable for position settlement")

            await conn.execute(
                """INSERT INTO bot_transactions
                   (telegram_user_id, transaction_type, amount_sol,
                    balance_after, tx_hash, description)
                   VALUES ($1,'trade',$2,$3,$4,$5)""",
                position["telegram_user_id"],
                f"{value_sol:.9f}",
                balance_row["balance_sol"],
                tx_hash,
                (
                    f"Manual portfolio close {position['token_symbol']}"
                    if force
                    else f"Auto-sell {position['token_symbol']} "
                    f"({reason.replace('_', ' ')})"
                ),
            )
            await conn.execute(
                """INSERT INTO trades
                   (telegram_user_id, wallet_id, type, token_symbol, token_name,
                    contract_address, amount_sol, amount_tokens, price_sol,
                    pnl_percent, pnl_sol, tx_hash, status)
                   VALUES ($1,$2,'sell',$3,$4,$5,$6,$7,$8,$9,$10,$11,
                           'success'::trade_status)""",
                position["telegram_user_id"],
                position["wallet_id"],
                position["token_symbol"],
                position["token_name"],
                position["contract_address"],
                f"{value_sol:.9f}",
                f"{amount_tokens:.9f}",
                f"{current_price_sol:.18f}",
                f"{pnl_percent:.4f}",
                f"{pnl_sol:.9f}",
                tx_hash,
            )
            await conn.execute(
                "DELETE FROM positions WHERE id=$1",
                position_id,
            )
            await conn.execute(
                """UPDATE snipers
                   SET status='stopped'::sniper_status, updated_at=NOW()
                   WHERE id=(
                       SELECT id FROM snipers
                       WHERE telegram_user_id=$1
                         AND contract_address=$2
                         AND status='sniped'::sniper_status
                       ORDER BY created_at DESC
                       LIMIT 1
                   )""",
                position["telegram_user_id"],
                position["contract_address"],
            )
            return {
                "user_id": int(position["telegram_user_id"]),
                "symbol": position["token_symbol"],
                "contract_address": position["contract_address"],
                "reason": reason,
                "current_price_sol": current_price_sol,
                "value_sol": float(value_sol),
                "pnl_sol": float(pnl_sol),
                "pnl_percent": pnl_percent,
                "balance_sol": float(balance_row["balance_sol"]),
                "tx_hash": tx_hash,
            }


async def sync_address_balance(address: str) -> float | None:
    """Fetch real SOL balance from Solana RPC for any address (used by monitors)."""
    from .solana import fetch_sol_balance
    return await fetch_sol_balance(address)


async def get_wallet() -> Optional[dict[str, Any]]:
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM wallets WHERE address=$1", BOT_WALLET_ADDRESS
        )
        return dict(row) if row else None


async def get_or_create_settings() -> dict[str, Any]:
    async with pool().acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM settings LIMIT 1")
        if row:
            return dict(row)
        row = await conn.fetchrow("INSERT INTO settings DEFAULT VALUES RETURNING *")
        return dict(row)


async def update_settings(settings_id: int, **kwargs: Any) -> None:
    if not kwargs:
        return
    cols = ", ".join(f"{k}=${i+2}" for i, k in enumerate(kwargs))
    vals = list(kwargs.values())
    async with pool().acquire() as conn:
        await conn.execute(
            f"UPDATE settings SET {cols} WHERE id=$1", settings_id, *vals
        )


async def get_trades(limit: int = 8, user_id: int | None = None) -> list[dict[str, Any]]:
    if user_id is not None:
        await ensure_bot_user(user_id)
    async with pool().acquire() as conn:
        if user_id is None:
            rows = await conn.fetch(
                "SELECT * FROM trades ORDER BY executed_at DESC LIMIT $1", limit
            )
        else:
            rows = await conn.fetch(
                """SELECT * FROM trades
                   WHERE telegram_user_id=$1
                   ORDER BY executed_at DESC LIMIT $2""",
                user_id, limit,
            )
        return [dict(r) for r in rows]


async def get_trade_history(
    user_id: int, limit: int = 12, offset: int = 0
) -> list[dict[str, Any]]:
    """Return this user's completed sell trades with realized P/L."""
    await ensure_bot_user(user_id)
    async with pool().acquire() as conn:
        rows = await conn.fetch(
            """SELECT id, token_symbol, contract_address, amount_sol,
                      price_sol, pnl_percent, pnl_sol, tx_hash, executed_at
               FROM trades
               WHERE telegram_user_id=$1
                 AND type='sell'
                 AND status='success'::trade_status
               ORDER BY executed_at DESC
               LIMIT $2 OFFSET $3""",
            user_id,
            max(1, min(int(limit), 50)),
            max(0, min(int(offset), 1_000_000)),
        )
        return [dict(row) for row in rows]


async def insert_trade(
    telegram_user_id: int,
    wallet_id: int,
    trade_type: str,
    token_symbol: str,
    token_name: str,
    contract_address: str,
    amount_sol: float,
    price_sol: str,
    tx_hash: str,
    status: str = "success",
) -> None:
    async with pool().acquire() as conn:
        await conn.execute(
            """INSERT INTO trades
               (telegram_user_id, wallet_id, type, token_symbol, token_name, contract_address,
                amount_sol, price_sol, tx_hash, status)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10::trade_status)""",
            telegram_user_id, wallet_id, trade_type, token_symbol, token_name, contract_address,
            f"{amount_sol:.9f}", price_sol, tx_hash, status,
        )


async def get_snipers(limit: int = 8, user_id: int | None = None) -> list[dict[str, Any]]:
    if user_id is not None:
        await ensure_bot_user(user_id)
    async with pool().acquire() as conn:
        if user_id is None:
            rows = await conn.fetch(
                "SELECT * FROM snipers ORDER BY created_at DESC LIMIT $1", limit
            )
        else:
            rows = await conn.fetch(
                """SELECT * FROM snipers
                   WHERE telegram_user_id=$1
                   ORDER BY created_at DESC LIMIT $2""",
                user_id, limit,
            )
        return [dict(r) for r in rows]


async def insert_sniper(
    telegram_user_id: int,
    wallet_id: int,
    contract_address: str,
    buy_amount_sol: float,
    slippage_percent: float,
    priority_fee: str,
    status: str = "monitoring",
) -> None:
    async with pool().acquire() as conn:
        await conn.execute(
            """INSERT INTO snipers
               (telegram_user_id, wallet_id, contract_address, buy_amount_sol, slippage_percent,
                priority_fee, status, attempts)
               VALUES ($1,$2,$3,$4,$5,$6::priority_fee,$7::sniper_status,1)""",
            telegram_user_id, wallet_id, contract_address,
            f"{buy_amount_sol:.9f}", f"{slippage_percent:.2f}",
            priority_fee, status,
        )


async def update_sniper_status(
    sniper_id: int, status: str, user_id: int | None = None
) -> None:
    if user_id is not None:
        await ensure_bot_user(user_id)
    async with pool().acquire() as conn:
        if user_id is None:
            await conn.execute(
                "UPDATE snipers SET status=$1::sniper_status WHERE id=$2",
                status, sniper_id,
            )
        else:
            await conn.execute(
                """UPDATE snipers SET status=$1::sniper_status
                   WHERE id=$2 AND telegram_user_id=$3""",
                status, sniper_id, user_id,
            )


async def get_positions(
    user_id: int | None = None,
    *,
    ensure: bool = True,
) -> list[dict[str, Any]]:
    if user_id is not None and ensure:
        await ensure_bot_user(user_id)
    async with pool().acquire() as conn:
        if user_id is None:
            rows = await conn.fetch(
                """SELECT p.* FROM positions p
                   WHERE NOT EXISTS (
                       SELECT 1 FROM telegram_user_blocks b
                       WHERE b.telegram_user_id=p.telegram_user_id
                         AND b.monitor_open_trades=FALSE
                   )"""
            )
        else:
            rows = await conn.fetch(
                "SELECT * FROM positions WHERE telegram_user_id=$1", user_id
            )
        return [dict(r) for r in rows]


async def get_successful_snipe_count(user_id: int) -> int:
    """Count successful bot buy records for withdrawal eligibility."""
    await ensure_bot_user(user_id)
    async with pool().acquire() as conn:
        count = await conn.fetchval(
            """SELECT COUNT(*)
               FROM trades
               WHERE telegram_user_id=$1
                 AND type='buy'
                 AND status='success'::trade_status""",
            user_id,
        )
    return int(count or 0)


async def refresh_user_positions(user_id: int) -> list[dict[str, Any]]:
    """Refresh open position values from live market prices."""
    positions = await get_positions(user_id)
    if not positions:
        return positions

    from .market import fetch_token_market

    quotes = await asyncio.gather(
        *(
            fetch_token_market(
                p["contract_address"],
                force_refresh=True,
            )
            for p in positions
        ),
        return_exceptions=True,
    )
    async with pool().acquire() as conn:
        for position, quote in zip(positions, quotes):
            if not isinstance(quote, dict):
                continue
            try:
                current_price = float(quote["price_sol"])
                amount_tokens = float(position["amount_tokens"])
                entry_price = float(position["entry_price_sol"])
                value_sol = amount_tokens * current_price
                invested_sol = float(position["invested_sol"])
                pnl_sol = value_sol - invested_sol
                pnl_percent = (pnl_sol / invested_sol * 100) if invested_sol else 0
            except (KeyError, TypeError, ValueError, ZeroDivisionError):
                continue
            await conn.execute(
                """UPDATE positions
                   SET value_sol=$1, current_price_sol=$2, pnl_percent=$3,
                       pnl_sol=$4, market_cap_usd=$5, liquidity_usd=$6
                   WHERE id=$7 AND telegram_user_id=$8""",
                f"{value_sol:.9f}",
                f"{current_price:.18f}",
                f"{pnl_percent:.4f}",
                f"{pnl_sol:.9f}",
                f"{float(quote.get('market_cap') or 0):.2f}",
                f"{float(quote.get('liquidity') or 0):.2f}",
                position["id"],
                user_id,
            )
    return await get_positions(user_id)


async def get_wallet_valuation(
    user_id: int,
    *,
    refresh_positions: bool = False,
    ensure_user: bool = True,
    summary_only: bool = False,
) -> dict[str, Any]:
    """Return the latest stored valuation; live refresh is optional."""
    if ensure_user and not refresh_positions:
        await ensure_bot_user(user_id)

    if refresh_positions:
        positions, cash_balance = await asyncio.gather(
            refresh_user_positions(user_id),
            get_user_balance(user_id, ensure=False),
        )
        positions_value = sum(float(p["value_sol"]) for p in positions)
        unrealized_pnl = sum(float(p["pnl_sol"]) for p in positions)
    else:
        async with pool().acquire() as conn:
            if summary_only:
                # Wallet/menu views need totals, not every position row.
                # Aggregate inside PostgreSQL to reduce data transfer and
                # Python work while always reading the authoritative balance.
                row = await conn.fetchrow(
                    """SELECT a.balance_sol AS account_balance_sol,
                              COALESCE(SUM(p.value_sol), 0) AS positions_value,
                              COALESCE(SUM(p.pnl_sol), 0) AS unrealized_pnl
                       FROM bot_accounts AS a
                       LEFT JOIN positions AS p
                         ON p.telegram_user_id = a.telegram_user_id
                       WHERE a.telegram_user_id = $1
                       GROUP BY a.telegram_user_id, a.balance_sol""",
                    user_id,
                )
                cash_balance = float(row["account_balance_sol"]) if row else 0.0
                positions_value = float(row["positions_value"]) if row else 0.0
                unrealized_pnl = float(row["unrealized_pnl"]) if row else 0.0
                positions = []
            else:
                # Detailed portfolio view still needs each saved position.
                rows = await conn.fetch(
                    """SELECT a.balance_sol AS account_balance_sol, p.*
                       FROM bot_accounts AS a
                       LEFT JOIN positions AS p
                         ON p.telegram_user_id = a.telegram_user_id
                       WHERE a.telegram_user_id = $1""",
                    user_id,
                )
                cash_balance = float(rows[0]["account_balance_sol"]) if rows else 0.0
                positions = []
                for row in rows:
                    position = dict(row)
                    position.pop("account_balance_sol", None)
                    if position.get("id") is not None:
                        positions.append(position)
                positions_value = sum(float(p["value_sol"]) for p in positions)
                unrealized_pnl = sum(float(p["pnl_sol"]) for p in positions)

    return {
        "cash_balance": cash_balance,
        "positions": positions,
        "positions_value": positions_value,
        "unrealized_pnl": unrealized_pnl,
        "total_value": cash_balance + positions_value,
    }


async def get_copy_trades(limit: int = 5, user_id: int | None = None) -> list[dict[str, Any]]:
    if user_id is not None:
        await ensure_bot_user(user_id)
    async with pool().acquire() as conn:
        if user_id is None:
            rows = await conn.fetch(
                "SELECT * FROM copy_trades ORDER BY created_at DESC LIMIT $1", limit
            )
        else:
            rows = await conn.fetch(
                """SELECT * FROM copy_trades WHERE telegram_user_id=$1
                   ORDER BY created_at DESC LIMIT $2""",
                user_id, limit,
            )
        return [dict(r) for r in rows]


async def get_limit_orders(limit: int = 5, user_id: int | None = None) -> list[dict[str, Any]]:
    if user_id is not None:
        await ensure_bot_user(user_id)
    async with pool().acquire() as conn:
        if user_id is None:
            rows = await conn.fetch(
                "SELECT * FROM limit_orders ORDER BY created_at DESC LIMIT $1", limit
            )
        else:
            rows = await conn.fetch(
                """SELECT * FROM limit_orders WHERE telegram_user_id=$1
                   ORDER BY created_at DESC LIMIT $2""",
                user_id, limit,
            )
        return [dict(r) for r in rows]


async def get_user_transactions(user_id: int, limit: int = 8) -> list[dict[str, Any]]:
    await ensure_bot_user(user_id)
    async with pool().acquire() as conn:
        rows = await conn.fetch(
            """SELECT transaction_type AS type, amount_sol, tx_hash,
                      description, created_at
               FROM bot_transactions
               WHERE telegram_user_id=$1
               ORDER BY created_at DESC LIMIT $2""",
            user_id, limit,
        )
        return [dict(r) for r in rows]


async def count_table(table: str) -> int:
    async with pool().acquire() as conn:
        row = await conn.fetchrow(f"SELECT COUNT(*) AS n FROM {table}")
        return int(row["n"]) if row else 0
