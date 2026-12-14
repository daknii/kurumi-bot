-- 0007_phase5_games_events.sql (SQLite)
-- Phase 5: Minigames, Trivia stats, Seasonal Events & Cooperative Raid Boss logs.

CREATE TABLE IF NOT EXISTS game_stats (
    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    game_type TEXT NOT NULL CHECK (
        game_type IN ('tictactoe', 'rps', 'hangman', '2048', 'minesweeper', 'scramble', 'trivia')
    ),
    wins INTEGER NOT NULL DEFAULT 0 CHECK (wins >= 0),
    losses INTEGER NOT NULL DEFAULT 0 CHECK (losses >= 0),
    draws INTEGER NOT NULL DEFAULT 0 CHECK (draws >= 0),
    current_streak INTEGER NOT NULL DEFAULT 0 CHECK (current_streak >= 0),
    best_streak INTEGER NOT NULL DEFAULT 0 CHECK (best_streak >= 0),
    best_score INTEGER NOT NULL DEFAULT 0 CHECK (best_score >= 0),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (user_id, game_type)
);

CREATE INDEX IF NOT EXISTS idx_game_stats_leaderboard
    ON game_stats (game_type, wins DESC, best_streak DESC);

CREATE TABLE IF NOT EXISTS seasonal_events (
    event_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    xp_multiplier REAL NOT NULL DEFAULT 1.0 CHECK (xp_multiplier >= 0.5 AND xp_multiplier <= 5.0),
    coin_multiplier REAL NOT NULL DEFAULT 1.0 CHECK (coin_multiplier >= 0.5 AND coin_multiplier <= 5.0),
    starts_at TEXT NOT NULL,
    ends_at TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1))
);

CREATE TABLE IF NOT EXISTS raid_boss_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    boss_name TEXT NOT NULL,
    max_hp INTEGER NOT NULL CHECK (max_hp >= 1),
    defeated INTEGER NOT NULL DEFAULT 0 CHECK (defeated IN (0, 1)),
    participants_count INTEGER NOT NULL DEFAULT 0 CHECK (participants_count >= 0),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
