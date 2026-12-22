"""Pure rules for the opt-in smart stop-loss and re-entry feature."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

RECOVERY_PERCENT = 10.0
RECOVERY_HOLD_SECONDS = 5 * 60
COOLDOWN_SECONDS = 3 * 60
REENTRY_WINDOW_SECONDS = 60 * 60
LOSS_CAP_MULTIPLIER = 2.0
MINIMUM_LIQUIDITY_RATIO = 0.50
FURTHER_DROP_RATIO = 0.90


def stop_loss_triggered(pnl_percent: float, stop_loss_percent: float) -> bool:
    """Treat 100% as explicitly disabled; otherwise use the configured threshold."""
    return (
        stop_loss_percent > 0
        and stop_loss_percent != 100
        and pnl_percent <= -stop_loss_percent
    )


def effective_stop_loss_percent(
    position_stop_loss_percent: float,
    settings: dict[str, Any] | None,
) -> float:
    """Preserve legacy position rules unless a user has opted into settings."""
    if settings is None:
        return float(position_stop_loss_percent)
    return float(settings["stop_loss_percent"])


def loss_cap_sol(original_investment_sol: float, stop_loss_percent: float) -> float:
    """Return the default cap: twice the configured stop-loss fraction of entry."""
    if original_investment_sol <= 0 or stop_loss_percent <= 0:
        return 0.0
    return original_investment_sol * stop_loss_percent / 100 * LOSS_CAP_MULTIPLIER


def liquidity_is_safe(original_liquidity: float, current_liquidity: float) -> bool:
    """Require a known baseline and reject a 50% or larger liquidity collapse."""
    return (
        original_liquidity > 0
        and current_liquidity >= original_liquidity * MINIMUM_LIQUIDITY_RATIO
    )


def reentry_block_reason(
    *,
    enabled: bool,
    reentries_used: int,
    max_reentries: int,
    total_realized_loss: float,
    loss_cap: float,
    original_liquidity: float,
) -> str | None:
    if not enabled:
        return "re-entry is OFF"
    if total_realized_loss >= loss_cap:
        return "total loss cap reached"
    if reentries_used >= max_reentries:
        return "maximum re-entries reached"
    if original_liquidity <= 0:
        return "original liquidity was unavailable"
    return None


def evaluate_reentry_quote(
    state: dict[str, Any],
    current_price: float,
    current_liquidity: float,
    now: datetime,
) -> dict[str, Any]:
    """Evaluate one fresh quote without performing database or trading actions."""
    stop_price = float(state["stop_out_price"])
    expiry = state["expires_at"]
    recovery_since = state.get("recovery_since")
    further_drop_recorded = bool(state.get("further_drop_recorded"))

    if now >= expiry:
        return {"action": "cancel", "reason": "re-entry window expired"}

    if not liquidity_is_safe(
        float(state.get("original_liquidity_usd") or 0),
        current_liquidity,
    ):
        return {
            "action": "cancel",
            "reason": "liquidity fell by 50% or more from the original buy",
        }

    further_drop = (
        not further_drop_recorded
        and current_price <= stop_price * FURTHER_DROP_RATIO
    )
    recovery_price = stop_price * (
        1 + float(state.get("recovery_percent") or RECOVERY_PERCENT) / 100
    )

    if current_price < recovery_price:
        return {
            "action": "wait",
            "recovery_since": None,
            "further_drop": further_drop,
        }

    recovery_since = recovery_since or now
    hold_seconds = int(
        state.get("recovery_hold_seconds") or RECOVERY_HOLD_SECONDS
    )
    cooldown_at = state["next_reentry_at"]
    confirmed = now - recovery_since >= timedelta(seconds=hold_seconds)
    if confirmed and now >= cooldown_at:
        return {
            "action": "ready",
            "recovery_since": recovery_since,
            "further_drop": further_drop,
            "recovery_confirmed": True,
        }

    return {
        "action": "wait",
        "recovery_since": recovery_since,
        "further_drop": further_drop,
        "recovery_confirmed": confirmed,
    }
