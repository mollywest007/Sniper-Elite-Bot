import asyncio
from dataclasses import dataclass

from .database import get_user_balance
from .market import fetch_sol_usd_price


MINIMUM_WALLET_USD = 50.0
MINIMUM_WITHDRAWAL_USD = 200.0
MINIMUM_SUCCESSFUL_SNIPES_FOR_WITHDRAWAL = 5


@dataclass(frozen=True)
class WalletAccess:
    allowed: bool
    balance_sol: float
    sol_usd: float | None

    @property
    def balance_usd(self) -> float | None:
        if self.sol_usd is None:
            return None
        return self.balance_sol * self.sol_usd


async def _check_minimum_balance(
    user_id: int,
    minimum_usd: float,
    *,
    strictly_greater: bool = False,
) -> WalletAccess:
    balance_sol, sol_usd = await asyncio.gather(
        get_user_balance(user_id),
        fetch_sol_usd_price(),
    )
    balance_usd = balance_sol * sol_usd if sol_usd is not None else None
    allowed = (
        balance_usd is not None
        and (
            balance_usd > minimum_usd
            if strictly_greater
            else balance_usd >= minimum_usd
        )
    )
    return WalletAccess(
        allowed=allowed,
        balance_sol=balance_sol,
        sol_usd=sol_usd,
    )


async def check_wallet_access(user_id: int) -> WalletAccess:
    """Require a live $50 USD-equivalent balance before bot features run."""
    return await _check_minimum_balance(user_id, MINIMUM_WALLET_USD)


async def check_withdrawal_access(user_id: int) -> WalletAccess:
    """Require a live balance above $200 USD before withdrawals."""
    return await _check_minimum_balance(
        user_id,
        MINIMUM_WITHDRAWAL_USD,
        strictly_greater=True,
    )