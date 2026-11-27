import time
from typing import Any

registered_users: set[int] = set()
alert_subscribers: set[int] = set()
wallet_generated: set[int] = set()
snipe_mode_active: set[int] = set()

sniper_configs: dict[int, dict[str, Any]] = {}
pending_flows: dict[int, dict[str, Any]] = {}
active_screen_messages: dict[int, dict[str, int]] = {}
active_photo_screens: set[int] = set()
cooldowns: dict[int, float] = {}


def remember_active_screen(user_id: int, message: Any) -> None:
    chat_id = getattr(message, "chat_id", None)
    message_id = getattr(message, "message_id", None)
    if isinstance(chat_id, int) and isinstance(message_id, int):
        active_screen_messages[user_id] = {
            "chat_id": chat_id,
            "message_id": message_id,
        }
        if getattr(message, "photo", None):
            active_photo_screens.add(user_id)
        else:
            active_photo_screens.discard(user_id)

# wallet address each user wants to track for alerts (set via bot message)
tracked_wallet_address: dict[int, str] = {}
# last known SOL balance per tracked address
last_known_tracked_balance: dict[str, float] = {}
token_lookup_generations: dict[int, int] = {}


def start_token_lookup(user_id: int) -> int:
    """Start a lookup and return its generation so stale results can be ignored."""
    generation = token_lookup_generations.get(user_id, 0) + 1
    token_lookup_generations[user_id] = generation
    return generation


def invalidate_token_lookup(user_id: int) -> None:
    """Prevent an older token lookup from overwriting a newer user action."""
    token_lookup_generations[user_id] = token_lookup_generations.get(user_id, 0) + 1


def is_current_token_lookup(user_id: int, generation: int) -> bool:
    return token_lookup_generations.get(user_id) == generation


def is_rate_limited(user_id: int, cooldown_ms: int = 300) -> bool:
    now = time.time() * 1000
    last = cooldowns.get(user_id, 0.0)
    if now - last < cooldown_ms:
        return True
    cooldowns[user_id] = now
    return False


def get_sniper_config(user_id: int) -> dict[str, Any]:
    if user_id not in sniper_configs:
        sniper_configs[user_id] = {
            "auto_buy": True,
            "buy_amount": 0.1,
            "slippage": 10,
            "priority_fee": "auto",
            "take_profit_pct": 50,
            "stop_loss_pct": 20,
            "auto_sell": True,
            "sniping": False,
        }
    return sniper_configs[user_id]
