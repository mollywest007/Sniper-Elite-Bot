from .config import BOT_WALLET_ADDRESS, MINIMUM_SNIPE_BALANCE_SOL


def trunc(addr: str | None, chars: int = 6) -> str:
    if not addr:
        return "N/A"
    if len(addr) <= chars * 2 + 3:
        return addr
    return f"{addr[:chars]}...{addr[-chars:]}"


def f_sol(v, d: int = 4) -> str:
    try:
        return f"{float(v):.{d}f}"
    except (TypeError, ValueError):
        return "0.0000"


def f_usd(n: float) -> str:
    if n >= 1_000_000:
        return f"${n/1_000_000:.2f}M"
    if n >= 1_000:
        return f"${n/1_000:.2f}K"
    return f"${n:.2f}"


def f_pct(v) -> str:
    try:
        n = float(v)
        sign = "+" if n >= 0 else ""
        return f"{sign}{n:.2f}%"
    except (TypeError, ValueError):
        return "+0.00%"


def f_price(v) -> str:
    try:
        n = float(v)
        if n == 0:
            return "N/A"
        return f"{n:.8g}"
    except (TypeError, ValueError):
        return "N/A"


def screen_welcome(balance: float | None) -> str:
    if balance is not None:
        account_status = "✅ Account  `Ready`"
        wallet_status = f"💼 Wallet value  `{f_sol(balance)} SOL`"
        setup_note = ""
    else:
        account_status = "🟡 Account  `Setup needed`"
        wallet_status = "💼 Wallet value  `—`"
        setup_note = (
            "\nTap *Wallet* to activate your bot account on the shared wallet. "
            "This doesn't import another wallet; never send a private key or "
            "recovery phrase.\n"
        )

    return (
        "⚡ *Phase Snipe*\n"
        "_Your Solana trading control center, right inside Telegram._\n\n"
        "Explore token markets, tune your strategy settings, monitor positions, "
        "and manage your bot account from one place.\n\n"
        "🔎 *Live token insights*  ·  Search a Solana address and review price, "
        "liquidity, volume, 24h movement, and pair details.\n"
        "🎛️ *Strategy controls*  ·  Configure buy size, slippage, priority fee, "
        "and take-profit / stop-loss levels.\n"
        "📊 *Position monitoring*  ·  Refresh quotes and follow position value, "
        "estimated P/L, and TP/SL levels.\n"
        "📚 *Trade journal*  ·  Review recorded closes, wins, and losses.\n"
        "💼 *Wallet tools*  ·  Check your bot-account balance, verify deposits, "
        "view transactions, and request eligible SOL withdrawals.\n"
        "🔔 *Wallet alerts*  ·  Track SOL balance changes for an address you choose.\n\n"
        "⚠️ *Trading transparency*\n"
        "Buy and close actions currently update the bot's internal portfolio; "
        "they do not submit token swaps on-chain. TP/SL checks can notify and "
        "close the internal record, not sell tokens. P/L is an estimate based "
        "on market quotes, not guaranteed proceeds.\n\n"
        f"{account_status}\n"
        f"{wallet_status}\n"
        f"{setup_note}\n"
        "Choose an action below."
    )


def screen_wallet_setup() -> str:
    return (
        "💼 *Wallet Setup*\n\n"
        "Activate your account on the bot's shared wallet. This doesn't import "
        "another wallet.\n\n"
        "_Never send a private key or recovery phrase._"
    )


def screen_wallet_generated(user_id: int | None = None) -> str:
    return (
        "💼 *Wallet Access Ready*\n\n"
        "Your private Telegram account ledger is ready.\n\n"
        "📍 *Address*\n"
        f"`{BOT_WALLET_ADDRESS}`\n\n"
        "⚡ *Execution wallet* · shared bot address\n\n"
        "_Tap the address to copy it. Deposits are credited to your account "
        "only when verified with its transaction hash._"
    )


def screen_wallet(
    balance: float,
    positions_value: float = 0,
    unrealized_pnl: float = 0,
    wallet_ready: bool = False,
) -> str:
    total_value = balance + positions_value
    pnl_sign = "+" if unrealized_pnl >= 0 else ""
    title = "✅ *Wallet Ready*\n\n" if wallet_ready else "*Wallet*\n\n"
    key_status = (
        "🔐 *Bot private key* · stored in the bot\n\n"
        if wallet_ready
        else ""
    )
    return (
        f"{title}"
        f"{key_status}"
        f"*Address*\n`{BOT_WALLET_ADDRESS}`\n\n"
        f"*Available SOL*  ·  `{f_sol(balance)} SOL`\n"
        f"*Token Holdings*  ·  `{f_sol(positions_value)} SOL`\n"
        f"*Unrealized P/L*  ·  `{pnl_sign}{f_sol(unrealized_pnl)} SOL`\n"
        f"*Total Wallet Value*  ·  `{f_sol(total_value)} SOL`\n\n"
        "_Tap the address to copy it_"
    )


def screen_deposit(user_id: int | None = None) -> str:
    return (
        "💳 *Deposit SOL*\n\n"
        "Send SOL to this address:\n\n"
        f"`{BOT_WALLET_ADDRESS}`\n\n"
        "Tap the address above to copy it.\n\n"
        "This address is shared. After the transfer is confirmed, send the "
        "transaction hash to verify the deposit."
    )


def screen_minimum_balance(
    balance_sol: float,
    sol_usd: float | None,
    minimum_usd: float = 50.0,
    action: str = "use this feature",
) -> str:
    if sol_usd is None:
        return (
            "🔒 *Wallet minimum required*\n\n"
            "This feature is temporarily unavailable because the live SOL/USD "
            "price could not be loaded.\n\n"
            "Please try again in a moment."
        )
    threshold_text = "more than" if action == "withdraw" else "at least"
    return (
        "🔒 *Wallet minimum required*\n\n"
        f"Keep {threshold_text} *${minimum_usd:.2f}* in your wallet "
        f"to {action}.\n\n"
        f"Current balance  `{f_usd(balance_sol * sol_usd)}`\n"
        f"Available       `{f_sol(balance_sol)} SOL`\n"
        f"SOL price       `{f_usd(sol_usd)}`\n\n"
        "Use *Wallet → Deposit* to add funds, then try again."
    )


def screen_snipe_minimum_balance(balance_sol: float) -> str:
    return (
        "🆕 *NEW UPDATE*\n\n"
        "*Snipe balance requirement*\n"
        f"A minimum balance of `{f_sol(MINIMUM_SNIPE_BALANCE_SOL)} SOL` is required to snipe.\n\n"
        "*Reason*\n"
        "Market conditions are highly volatile, so a well-funded balance is needed "
        "for reliable snipe execution.\n\n"
        f"Available  `{f_sol(balance_sol)} SOL`"
    )


def screen_sniper_panel(cfg: dict) -> str:
    status = "✅ Active — paste a CA to review and buy" if cfg["sniping"] else "⏸ Idle"
    return (
        "🎯 *Sniper Panel*\n\n"
        f"Status       {status}\n\n"
        f"🤖 Auto Buy     {'✅ ON' if cfg['auto_buy'] else 'OFF'}\n"
        f"💰 Amount       `{f_sol(cfg['buy_amount'])} SOL`\n"
        f"↔️ Slippage     `{cfg['slippage']}%`\n"
        f"⚙️ Priority     `{cfg['priority_fee']}`\n"
        f"🎯 Take Profit  `+{cfg['take_profit_pct']}%`\n"
        f"🛡 Stop Loss    `-{cfg['stop_loss_pct']}%`\n"
        f"💸 Auto Sell    {'✅ ON' if cfg['auto_sell'] else 'OFF'}\n\n"
        "Integrations:\n"
        "[Raydium](https://raydium.io)\n"
        "[Jupiter](https://jup.ag)\n"
        "[Pump fun](https://pump.fun)"
    )


def screen_sniper_edit(cfg: dict) -> str:
    return (
        "✏️ *Edit Sniper Config*\n\n"
        f"💰 Amount       `{f_sol(cfg['buy_amount'])} SOL`\n"
        f"↔️ Slippage     `{cfg['slippage']}%`\n"
        f"⚙️ Priority     `{cfg['priority_fee']}`\n"
        f"🎯 Take Profit  `+{cfg['take_profit_pct']}%`\n"
        f"🛡 Stop Loss    `-{cfg['stop_loss_pct']}%`\n\n"
        "Tap a field below to change it:"
    )


def screen_trade_history(trades: list[dict], page_number: int = 1) -> str:
    if not trades:
        empty_message = (
            "No completed trades yet."
            if page_number == 1
            else "No completed trades on this page."
        )
        return (
            "📊 *My Trade History — Wins & Losses*\n\n"
            f"{empty_message}\n\n"
            "_Open positions are available in Portfolio._"
        )

    wins = losses = even = 0
    net_pnl = 0.0
    known_results = 0
    lines = []
    for trade in trades:
        try:
            pnl_sol = float(trade["pnl_sol"])
            pnl_percent = float(trade["pnl_percent"])
        except (KeyError, TypeError, ValueError):
            pnl_sol = pnl_percent = None

        if pnl_sol is None or pnl_percent is None:
            icon, outcome, result = "⚪", "CLOSED", "P/L unavailable"
        else:
            known_results += 1
            net_pnl += pnl_sol
            if pnl_sol > 0:
                wins += 1
                icon, outcome = "🟢", "WIN"
            elif pnl_sol < 0:
                losses += 1
                icon, outcome = "🔴", "LOSS"
            else:
                even += 1
                icon, outcome = "⚪", "EVEN"
            pnl_sign = "+" if pnl_sol > 0 else ""
            result = (
                f"`{pnl_sign}{f_sol(pnl_sol)} SOL` · `{f_pct(pnl_percent)}`"
            )

        symbol = str(trade.get("token_symbol") or "TOKEN").replace("`", "")[:24]
        executed_at = trade.get("executed_at")
        closed_at = (
            executed_at.strftime("%d %b %H:%M")
            if hasattr(executed_at, "strftime")
            else "time unavailable"
        )
        sell_price = trade.get("price_sol")
        sell_price_text = (
            f"{f_price(sell_price)} SOL"
            if sell_price is not None
            else "unavailable"
        )
        address = trunc(trade.get("contract_address"), 4)
        lines.append(
            f"{icon} {outcome} · `{symbol}`  {result}\n"
            f"   Closed {closed_at} · Sell `{sell_price_text}` · CA `{address}`"
        )

    net_result = (
        f"{f_sol(net_pnl)} SOL"
        if known_results
        else "unavailable"
    )
    return (
        "📊 *My Trade History — Wins & Losses*\n\n"
        f"Page {page_number} · newest closes first\n"
        f"Results in this list: 🟢 `{wins}` wins · 🔴 `{losses}` losses"
        f" · ⚪ `{even}` even\n"
        f"Net realized P/L: `{net_result}`\n\n"
        + "\n\n".join(lines)
        + "\n\n_Completed closes only · open positions are in Portfolio._"
    )


def screen_token_search(market: dict) -> str:
    symbol = market.get("symbol") or "TOKEN"
    name = market.get("name") or "Unknown"
    address = market.get("address") or "N/A"
    market_cap = float(market.get("market_cap") or 0)
    fdv = float(market.get("fdv") or 0)
    liquidity = float(market.get("liquidity") or 0)
    volume_24h = float(market.get("volume_24h") or 0)
    market_cap_text = f_usd(market_cap) if market_cap > 0 else "N/A"
    fdv_text = f_usd(fdv) if fdv > 0 else "N/A"
    liquidity_text = f_usd(liquidity) if liquidity > 0 else "N/A"
    volume_text = f_usd(volume_24h) if volume_24h > 0 else "N/A"
    pair_address = market.get("pair_address") or "N/A"
    pair_url = market.get("pair_url") or ""
    pair_line = f"Pair          `{pair_address}`\n"
    if pair_url:
        pair_line += f"[View live pair]({pair_url})\n"
    return (
        f"🪙 *Token Information — {symbol}*\n"
        f"{name}\n\n"
        f"📍 Contract Address\n`{address}`\n\n"
        f"💵 Price         `{f_price(market.get('price_usd'))} USD`\n"
        f"◎ Price in SOL  `{f_price(market.get('price_sol'))} SOL`\n"
        f"💎 Market Cap    `{market_cap_text}`\n"
        f"📐 FDV           `{fdv_text}`\n"
        f"💧 Liquidity     `{liquidity_text}`\n"
        f"📊 24h Volume    `{volume_text}`\n"
        f"📈 24h Change    `{f_pct(market.get('price_change_24h'))}`\n"
        f"🟢 24h Buys      `{market.get('buys_24h', 0):,}`\n"
        f"🔴 24h Sells     `{market.get('sells_24h', 0):,}`\n"
        f"🔁 DEX           `{market.get('dex') or 'Unknown'}`\n"
        f"{pair_line}\n"
        "_Live data from DexScreener · values reflect the selected Solana pair_"
    )


def screen_withdraw_confirm(to_address: str, amount: float) -> str:
    return (
        "⚠️ *Withdrawal Confirmation*\n\n"
        f"💰 Amount       `{f_sol(amount)} SOL`\n"
        f"📍 To           `{trunc(to_address, 10)}`\n"
        f"📤 From         `{trunc(BOT_WALLET_ADDRESS, 8)}`\n\n"
        "_This action cannot be undone._\n\n"
        "Allow *20–30 minutes* for the payment to arrive after submission.\n\n"
        "Confirm the transaction?"
    )


def screen_withdrawal_snipe_requirement(
    successful_snipes: int,
    required: int = 5,
) -> str:
    progress = min(max(int(successful_snipes), 0), required)
    return (
        "🔒 *Withdrawal Activity Requirement*\n\n"
        f"Complete `{required}` successful bot buy records before withdrawing.\n"
        f"Progress: `{progress}/{required}`\n\n"
        "Only completed internal buy records count; failed attempts do not."
    )
