from telegram import InlineKeyboardMarkup, InlineKeyboardButton
from .state import wallet_generated, alert_subscribers


def btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text, callback_data=data)


def kb(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(list(rows))


def kb_main(user_id: int | None = None) -> InlineKeyboardMarkup:
    wallet_label = (
        "💼 Wallet"
        if (user_id is not None and user_id in wallet_generated)
        else "💼 Start Your Wallet"
    )
    wallet_target = "wallet:panel" if (user_id is not None and user_id in wallet_generated) else "wallet:show"
    rows = [
        [btn(wallet_label, wallet_target),          btn("🔄 Refresh", "menu:refresh")],
        [btn("🎯 AI Sniper", "sniper:panel"),       btn("👥 Copy Trade", "copy:menu")],
        [btn("⚡ Buy / Sell", "sniper:paste_ca"),   btn("📊 Positions", "portfolio")],
        [btn("🔔 Alerts", "alerts:menu"),           btn("⚙️ Settings", "settings:menu")],
        [btn("🔐 Security", "security:menu"),       btn("❓ Help", "help:show")],
        [btn("🔎 Search Token", "search:token"),    btn("📊 Trade History", "wins:show")],
    ]
    return InlineKeyboardMarkup(rows)


def kb_back(target: str, label: str = "◀️ Back") -> InlineKeyboardMarkup:
    return kb([btn(label, target)])


def kb_sniper(cfg: dict) -> InlineKeyboardMarkup:
    return kb(
        [btn(f"🤖 Auto Buy: {'✅ ON' if cfg['auto_buy'] else 'OFF'}", "sniper:toggle:autoBuy")],
        [
            btn("⏹ Stop Sniping" if cfg["sniping"] else "▶️ Start Sniping",
                "sniper:stop" if cfg["sniping"] else "sniper:start"),
            btn("✏️ Edit Config", "sniper:edit"),
        ],
        [btn("📋 Paste CA to Snipe", "sniper:paste_ca"), btn("🗂 My Snipers", "sniper:list")],
        [btn("👥 Copy Trade", "copy:menu"),              btn("📌 Limit Orders", "limits:menu")],
        [btn("◀️ Back", "menu:home")],
    )


def kb_wallet() -> InlineKeyboardMarkup:
    return kb(
        [btn("💳 Deposit", "deposit:show"),  btn("↗️ Withdraw", "withdraw:start")],
        [btn("🧾 TX History", "wallet:history"), btn("🔄 Refresh", "wallet:refresh")],
        [btn("◀️ Main Menu", "menu:home")],
    )


def kb_wallet_setup() -> InlineKeyboardMarkup:
    return kb(
        [btn("✅ Start Wallet", "wallet:setup:confirm")],
        [btn("◀️ Back to Menu", "wallet:setup:cancel")],
    )


def kb_deposit() -> InlineKeyboardMarkup:
    return kb(
        [btn("✅ Verify My Deposit", "deposit:verify")],
        [btn("◀️ Wallet", "wallet:panel")],
    )


def kb_sniper_edit(cfg: dict) -> InlineKeyboardMarkup:
    f = cfg
    return kb(
        [btn(f"💰 Amount: {f['buy_amount']:.4f} SOL", "sniper:set:amount")],
        [btn(f"↔️ Slippage: {f['slippage']}%", "sniper:set:slippage")],
        [btn("⚙️ Auto", "sniper:fee:auto"),   btn("🐢 Low", "sniper:fee:low")],
        [btn("⚖️ Medium", "sniper:fee:medium"), btn("⚡ High", "sniper:fee:high")],
        [btn(f"🎯 TP: +{f['take_profit_pct']}%", "sniper:set:tp"),
         btn(f"🛡 SL: -{f['stop_loss_pct']}%", "sniper:set:sl")],
        [btn("🧠 Smart SL & Re-entry", "smart_sl:menu")],
        [btn(f"💸 Auto Sell: {'✅ ON' if f['auto_sell'] else 'OFF'}", "sniper:toggle:autoSell")],
        [btn("◀️ Sniper Panel", "sniper:panel")],
    )


def kb_smart_sl(settings: dict | None) -> InlineKeyboardMarkup:
    stop_loss = (
        f"{settings['stop_loss_percent']:g}%"
        if settings
        else "Existing rule"
    )
    reentry = bool(settings and settings["reentry_enabled"])
    maximum = int(settings["max_reentries"]) if settings else 1
    return kb(
        [btn(f"Stop-loss: {stop_loss}", "smart_sl:noop")],
        [
            btn("10%", "smart_sl:set:10"),
            btn("20%", "smart_sl:set:20"),
            btn("30%", "smart_sl:set:30"),
            btn("50%", "smart_sl:set:50"),
        ],
        [btn("Custom %", "smart_sl:custom"), btn("100% — none", "smart_sl:set:100")],
        [btn(f"Re-entry: {'ON' if reentry else 'OFF'}", "smart_sl:toggle_reentry")],
        [
            btn(f"Max re-entries: {maximum}", "smart_sl:noop"),
            btn("1", "smart_sl:max:1"),
            btn("2", "smart_sl:max:2"),
            btn("3", "smart_sl:max:3"),
        ],
        [btn("◀️ Sniper Config", "sniper:edit")],
    )


def kb_alerts(user_id: int) -> InlineKeyboardMarkup:
    is_on = user_id in alert_subscribers
    return kb(
        [btn("🔕 Disable Alerts" if is_on else "🔔 Enable Alerts",
             f"alerts:toggle:{'false' if is_on else 'true'}")],
        [btn("💳 Deposit", "alerts:type:deposit"), btn("↗️ Withdraw", "alerts:type:withdraw")],
        [btn("🐋 Large TX", "alerts:type:largetx"), btn("🟢 Token Buy", "alerts:type:buy")],
        [btn("🔴 Token Sell", "alerts:type:sell")],
        [btn("🖊 Change Wallet", "alerts:set_wallet")],
        [btn("◀️ Back", "menu:home")],
    )


