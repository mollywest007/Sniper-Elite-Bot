import { pgTable, serial, text, numeric, boolean, integer, bigint, timestamp, pgEnum, check, index, uniqueIndex } from "drizzle-orm/pg-core";
import { createInsertSchema } from "drizzle-zod";
import { sql } from "drizzle-orm";
import { z } from "zod/v4";

// Enums
export const priorityFeeEnum = pgEnum("priority_fee", ["auto", "low", "medium", "high"]);
export const sniperStatusEnum = pgEnum("sniper_status", ["idle", "monitoring", "sniped", "stopped", "failed"]);
export const copyTradeStatusEnum = pgEnum("copy_trade_status", ["active", "paused", "stopped"]);
export const copyTradeModeEnum = pgEnum("copy_trade_mode", ["fixed", "proportional"]);
export const limitOrderStatusEnum = pgEnum("limit_order_status", ["active", "triggered", "cancelled"]);
export const dcaStatusEnum = pgEnum("dca_status", ["active", "paused", "stopped"]);
export const tradeTypeEnum = pgEnum("trade_type", ["buy", "sell"]);
export const tradeStatusEnum = pgEnum("trade_status", ["pending", "success", "failed"]);
export const notificationTypeEnum = pgEnum("notification_type", [
  "buy_success", "sell_success", "sniper_triggered", "sniper_failed",
  "copy_trade", "limit_order", "dca_executed", "wallet_alert"
]);

// Wallets
export const walletsTable = pgTable("wallets", {
  id: serial("id").primaryKey(),
  name: text("name").notNull(),
  address: text("address").notNull(),
  privateKey: text("private_key"),
  balanceSol: numeric("balance_sol", { precision: 18, scale: 9 }).notNull().default("0"),
  balanceUsdc: numeric("balance_usdc", { precision: 18, scale: 6 }).notNull().default("0"),
  isActive: boolean("is_active").notNull().default(false),
  createdAt: timestamp("created_at").notNull().defaultNow(),
});

export const insertWalletSchema = createInsertSchema(walletsTable).omit({ id: true, createdAt: true });
export type InsertWallet = z.infer<typeof insertWalletSchema>;
export type Wallet = typeof walletsTable.$inferSelect;

// Positions
export const positionsTable = pgTable("positions", {
  id: serial("id").primaryKey(),
  walletId: integer("wallet_id").notNull().references(() => walletsTable.id, { onDelete: "cascade" }),
  telegramUserId: bigint("telegram_user_id", { mode: "number" }),
  tokenSymbol: text("token_symbol").notNull(),
  tokenName: text("token_name").notNull(),
  contractAddress: text("contract_address").notNull(),
  amountTokens: numeric("amount_tokens", { precision: 30, scale: 9 }).notNull(),
  valueSol: numeric("value_sol", { precision: 18, scale: 9 }).notNull(),
  entryPriceSol: numeric("entry_price_sol", { precision: 30, scale: 18 }).notNull(),
  currentPriceSol: numeric("current_price_sol", { precision: 30, scale: 18 }).notNull(),
  pnlPercent: numeric("pnl_percent", { precision: 10, scale: 4 }).notNull().default("0"),
  pnlSol: numeric("pnl_sol", { precision: 18, scale: 9 }).notNull().default("0"),
  marketCapUsd: numeric("market_cap_usd", { precision: 20, scale: 2 }).notNull().default("0"),
  liquidityUsd: numeric("liquidity_usd", { precision: 20, scale: 2 }).notNull().default("0"),
  takeProfitPercent: numeric("take_profit_percent", { precision: 8, scale: 2 }).notNull().default("50"),
  stopLossPercent: numeric("stop_loss_percent", { precision: 8, scale: 2 }).notNull().default("20"),
  autoSell: boolean("auto_sell").notNull().default(true),
  openedAt: timestamp("opened_at").notNull().defaultNow(),
});

export const insertPositionSchema = createInsertSchema(positionsTable).omit({ id: true, openedAt: true });
export type InsertPosition = z.infer<typeof insertPositionSchema>;
export type Position = typeof positionsTable.$inferSelect;

// Trades
export const tradesTable = pgTable("trades", {
  id: serial("id").primaryKey(),
  walletId: integer("wallet_id").notNull().references(() => walletsTable.id, { onDelete: "cascade" }),
  type: tradeTypeEnum("type").notNull(),
  tokenSymbol: text("token_symbol").notNull(),
  tokenName: text("token_name").notNull(),
  contractAddress: text("contract_address").notNull(),
  amountSol: numeric("amount_sol", { precision: 18, scale: 9 }).notNull(),
  amountTokens: numeric("amount_tokens", { precision: 30, scale: 9 }).notNull().default("0"),
  priceSol: numeric("price_sol", { precision: 30, scale: 18 }).notNull(),
  pnlPercent: numeric("pnl_percent", { precision: 10, scale: 4 }),
  pnlSol: numeric("pnl_sol", { precision: 18, scale: 9 }),
  txHash: text("tx_hash"),
  status: tradeStatusEnum("status").notNull().default("pending"),
  executedAt: timestamp("executed_at").notNull().defaultNow(),
});

export const insertTradeSchema = createInsertSchema(tradesTable).omit({ id: true, executedAt: true });
export type InsertTrade = z.infer<typeof insertTradeSchema>;
export type Trade = typeof tradesTable.$inferSelect;

// Snipers
export const snipersTable = pgTable("snipers", {
  id: serial("id").primaryKey(),
  walletId: integer("wallet_id").notNull().references(() => walletsTable.id, { onDelete: "cascade" }),
  tokenSymbol: text("token_symbol"),
  contractAddress: text("contract_address"),
  buyAmountSol: numeric("buy_amount_sol", { precision: 18, scale: 9 }).notNull(),
  slippagePercent: numeric("slippage_percent", { precision: 6, scale: 2 }).notNull(),
  priorityFee: priorityFeeEnum("priority_fee").notNull().default("auto"),
  status: sniperStatusEnum("status").notNull().default("idle"),
  attempts: integer("attempts").notNull().default(0),
  latencyMs: integer("latency_ms"),
  createdAt: timestamp("created_at").notNull().defaultNow(),
  updatedAt: timestamp("updated_at").notNull().defaultNow(),
});

export const insertSniperSchema = createInsertSchema(snipersTable).omit({ id: true, createdAt: true, updatedAt: true });
export type InsertSniper = z.infer<typeof insertSniperSchema>;
export type Sniper = typeof snipersTable.$inferSelect;

// Copy Trades
export const copyTradesTable = pgTable("copy_trades", {
  id: serial("id").primaryKey(),
  walletId: integer("wallet_id").notNull().references(() => walletsTable.id, { onDelete: "cascade" }),
  targetAddress: text("target_address").notNull(),
  targetAlias: text("target_alias"),
  amountSol: numeric("amount_sol", { precision: 18, scale: 9 }).notNull(),
  mode: copyTradeModeEnum("mode").notNull().default("fixed"),
  status: copyTradeStatusEnum("status").notNull().default("active"),
  tradesCopied: integer("trades_copied").notNull().default(0),
  createdAt: timestamp("created_at").notNull().defaultNow(),
});

export const insertCopyTradeSchema = createInsertSchema(copyTradesTable).omit({ id: true, createdAt: true });
export type InsertCopyTrade = z.infer<typeof insertCopyTradeSchema>;
export type CopyTrade = typeof copyTradesTable.$inferSelect;

// Limit Orders
export const limitOrdersTable = pgTable("limit_orders", {
  id: serial("id").primaryKey(),
  walletId: integer("wallet_id").notNull().references(() => walletsTable.id, { onDelete: "cascade" }),
  tokenSymbol: text("token_symbol").notNull(),
  contractAddress: text("contract_address").notNull(),
  takeProfitPercent: numeric("take_profit_percent", { precision: 8, scale: 2 }),
  stopLossPercent: numeric("stop_loss_percent", { precision: 8, scale: 2 }),
  trailingStopPercent: numeric("trailing_stop_percent", { precision: 8, scale: 2 }),
  autoSell: boolean("auto_sell").notNull().default(false),
  status: limitOrderStatusEnum("status").notNull().default("active"),
  createdAt: timestamp("created_at").notNull().defaultNow(),
});

export const insertLimitOrderSchema = createInsertSchema(limitOrdersTable).omit({ id: true, createdAt: true });
export type InsertLimitOrder = z.infer<typeof insertLimitOrderSchema>;
export type LimitOrder = typeof limitOrdersTable.$inferSelect;

// DCA Setups
export const dcaSetupsTable = pgTable("dca_setups", {
  id: serial("id").primaryKey(),
  walletId: integer("wallet_id").notNull().references(() => walletsTable.id, { onDelete: "cascade" }),
  tokenSymbol: text("token_symbol").notNull(),
  contractAddress: text("contract_address").notNull(),
  amountSol: numeric("amount_sol", { precision: 18, scale: 9 }).notNull(),
  intervalHours: numeric("interval_hours", { precision: 6, scale: 2 }).notNull(),
  status: dcaStatusEnum("status").notNull().default("active"),
  executionsCount: integer("executions_count").notNull().default(0),
  nextExecutionAt: timestamp("next_execution_at"),
  createdAt: timestamp("created_at").notNull().defaultNow(),
});

export const insertDcaSetupSchema = createInsertSchema(dcaSetupsTable).omit({ id: true, createdAt: true });
export type InsertDcaSetup = z.infer<typeof insertDcaSetupSchema>;
export type DcaSetup = typeof dcaSetupsTable.$inferSelect;

// Settings
export const settingsTable = pgTable("settings", {
  id: serial("id").primaryKey(),
  defaultBuyAmountSol: numeric("default_buy_amount_sol", { precision: 18, scale: 9 }).notNull().default("1"),
  defaultSlippagePercent: numeric("default_slippage_percent", { precision: 6, scale: 2 }).notNull().default("10"),
  defaultPriorityFee: priorityFeeEnum("default_priority_fee").notNull().default("auto"),
  autoApprove: boolean("auto_approve").notNull().default(false),
  notifyBuy: boolean("notify_buy").notNull().default(true),
  notifySell: boolean("notify_sell").notNull().default(true),
  notifySniper: boolean("notify_sniper").notNull().default(true),
  notifyWallet: boolean("notify_wallet").notNull().default(true),
  pinLockEnabled: boolean("pin_lock_enabled").notNull().default(false),
  sessionTimeoutMinutes: integer("session_timeout_minutes").notNull().default(30),
});

// Telegram bot settings are per-user; the settings row above remains global.
export const botUserSettingsTable = pgTable("bot_user_settings", {
  telegramUserId: bigint("telegram_user_id", { mode: "number" }).primaryKey(),
  defaultBuyAmountSol: numeric("default_buy_amount_sol", { precision: 18, scale: 9 }).notNull().default("1"),
  defaultSlippagePercent: numeric("default_slippage_percent", { precision: 6, scale: 2 }).notNull().default("10"),
  defaultPriorityFee: priorityFeeEnum("default_priority_fee").notNull().default("auto"),
  autoApprove: boolean("auto_approve").notNull().default(false),
  notifyBuy: boolean("notify_buy").notNull().default(true),
  notifySell: boolean("notify_sell").notNull().default(true),
  notifySniper: boolean("notify_sniper").notNull().default(true),
  notifyWallet: boolean("notify_wallet").notNull().default(true),
  pinLockEnabled: boolean("pin_lock_enabled").notNull().default(false),
  sessionTimeoutMinutes: integer("session_timeout_minutes").notNull().default(30),
  updatedAt: timestamp("updated_at").notNull().defaultNow(),
});

export const insertBotUserSettingsSchema = createInsertSchema(botUserSettingsTable);
export type BotUserSettings = typeof botUserSettingsTable.$inferSelect;

export const insertSettingsSchema = createInsertSchema(settingsTable).omit({ id: true });
export type InsertSettings = z.infer<typeof insertSettingsSchema>;
export type Settings = typeof settingsTable.$inferSelect;

// Notifications
export const notificationsTable = pgTable("notifications", {
  id: serial("id").primaryKey(),
  type: notificationTypeEnum("type").notNull(),
  title: text("title").notNull(),
  message: text("message").notNull(),
  tokenSymbol: text("token_symbol"),
  amountSol: numeric("amount_sol", { precision: 18, scale: 9 }),
  pnlPercent: numeric("pnl_percent", { precision: 10, scale: 4 }),
  txHash: text("tx_hash"),
  isRead: boolean("is_read").notNull().default(false),
  createdAt: timestamp("created_at").notNull().defaultNow(),
});

// Owner-managed overrides; users without a row continue to use the global 4 SOL minimum.
export const customSnipeMinimumsTable = pgTable(
  "custom_snipe_minimums",
  {
    telegramUserId: bigint("telegram_user_id", { mode: "number" }).primaryKey(),
    minimumBalanceSol: numeric("minimum_balance_sol", {
      precision: 18,
      scale: 9,
    }).notNull(),
    updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (table) => [
    check(
      "custom_snipe_minimums_positive_check",
      sql`${table.minimumBalanceSol} > 0`,
    ),
  ],
);

// Persistent owner-managed access blocks. Existing balances, wallets, and trade rows stay separate.
export const telegramUserBlocksTable = pgTable("telegram_user_blocks", {
  telegramUserId: bigint("telegram_user_id", { mode: "number" }).primaryKey(),
  usernameAtBlock: text("username_at_block"),
  reason: text("reason"),
  blockedAt: timestamp("blocked_at", { withTimezone: true }).notNull().defaultNow(),
  monitorOpenTrades: boolean("monitor_open_trades").notNull().default(true),
});

// User-specific smart stop-loss settings are opt-in; no row means legacy TP/SL behavior.
export const smartSlSettingsTable = pgTable("smart_sl_settings", {
  telegramUserId: bigint("telegram_user_id", { mode: "number" }).primaryKey(),
  stopLossPercent: numeric("stop_loss_percent", { precision: 8, scale: 2 }).notNull().default("20"),
  reentryEnabled: boolean("reentry_enabled").notNull().default(false),
  maxReentries: integer("max_reentries").notNull().default(1),
  updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
}, (table) => [
  check("smart_sl_settings_stop_loss_range", sql`${table.stopLossPercent} > 0 AND ${table.stopLossPercent} <= 100`),
  check("smart_sl_settings_max_reentries_range", sql`${table.maxReentries} BETWEEN 1 AND 3`),
]);

// One durable active run per user/token; counters remain available to owner stats.
export const smartSlStateTable = pgTable("smart_sl_state", {
  id: serial("id").primaryKey(),
  telegramUserId: bigint("telegram_user_id", { mode: "number" }).notNull(),
  contractAddress: text("contract_address").notNull(),
  tokenSymbol: text("token_symbol").notNull().default("TOKEN"),
  status: text("status").notNull().default("open"),
  currentPositionId: integer("current_position_id"),
  initialEntryPrice: numeric("initial_entry_price", { precision: 30, scale: 18 }).notNull(),
  initialInvestedSol: numeric("initial_invested_sol", { precision: 18, scale: 9 }).notNull(),
  originalLiquidityUsd: numeric("original_liquidity_usd", { precision: 20, scale: 2 }).notNull().default("0"),
  stopLossPercent: numeric("stop_loss_percent", { precision: 8, scale: 2 }).notNull(),
  takeProfitPercent: numeric("take_profit_percent", { precision: 8, scale: 2 }).notNull(),
  autoSell: boolean("auto_sell").notNull().default(true),
  slippagePercent: numeric("slippage_percent", { precision: 6, scale: 2 }).notNull().default("10"),
  priorityFee: text("priority_fee").notNull().default("auto"),
  reentryEnabled: boolean("reentry_enabled").notNull().default(false),
  maxReentries: integer("max_reentries").notNull().default(1),
  reentriesUsed: integer("reentries_used").notNull().default(0),
  totalRealizedLoss: numeric("total_realized_loss", { precision: 18, scale: 9 }).notNull().default("0"),
  lossCapSol: numeric("loss_cap_sol", { precision: 18, scale: 9 }).notNull(),
  recoveryPercent: numeric("recovery_percent", { precision: 8, scale: 2 }).notNull().default("10"),
  recoveryHoldSeconds: integer("recovery_hold_seconds").notNull().default(300),
  cooldownSeconds: integer("cooldown_seconds").notNull().default(180),
  windowSeconds: integer("window_seconds").notNull().default(3600),
  stopOutPrice: numeric("stop_out_price", { precision: 30, scale: 18 }),
  reentryAmountSol: numeric("reentry_amount_sol", { precision: 18, scale: 9 }),
  recoverySince: timestamp("recovery_since", { withTimezone: true }),
  stoppedOutAt: timestamp("stopped_out_at", { withTimezone: true }),
  nextReentryAt: timestamp("next_reentry_at", { withTimezone: true }),
  expiresAt: timestamp("expires_at", { withTimezone: true }),
  lowestAfterStop: numeric("lowest_after_stop", { precision: 30, scale: 18 }),
  furtherDropRecorded: boolean("further_drop_recorded").notNull().default(false),
  recoveryRecorded: boolean("recovery_recorded").notNull().default(false),
  stopoutsCount: integer("stopouts_count").notNull().default(0),
  recoveriesCount: integer("recoveries_count").notNull().default(0),
  furtherDropsCount: integer("further_drops_count").notNull().default(0),
  updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
}, (table) => [
  uniqueIndex("smart_sl_state_user_token_idx").on(table.telegramUserId, table.contractAddress),
  index("smart_sl_state_waiting_idx")
    .on(table.status, table.expiresAt)
    .where(sql`${table.status} IN ('waiting_reentry', 'reentry_pending')`),
  check("smart_sl_state_status_check", sql`${table.status} IN ('open', 'waiting_reentry', 'reentry_pending', 'closed', 'cancelled')`),
]);

export const insertNotificationSchema = createInsertSchema(notificationsTable).omit({ id: true, createdAt: true });
export type InsertNotification = z.infer<typeof insertNotificationSchema>;
export type Notification = typeof notificationsTable.$inferSelect;
