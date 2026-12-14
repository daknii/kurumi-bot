-- 0006_phase4_pets.sql (SQLite)
-- Phase 4: Collectible pets, timed egg incubation, bestiary, solo & group expeditions.

CREATE TABLE IF NOT EXISTS user_pets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    species_id TEXT NOT NULL,
    nickname TEXT NOT NULL DEFAULT '',
    rarity TEXT NOT NULL CHECK (rarity IN ('common', 'uncommon', 'rare', 'epic', 'legendary')),
    is_shiny INTEGER NOT NULL DEFAULT 0 CHECK (is_shiny IN (0, 1)),
    is_active INTEGER NOT NULL DEFAULT 0 CHECK (is_active IN (0, 1)),
    level INTEGER NOT NULL DEFAULT 1 CHECK (level >= 1),
    xp INTEGER NOT NULL DEFAULT 0 CHECK (xp >= 0),
    stars INTEGER NOT NULL DEFAULT 0 CHECK (stars BETWEEN 0 AND 5),
    base_atk INTEGER NOT NULL DEFAULT 5 CHECK (base_atk >= 1),
    base_def INTEGER NOT NULL DEFAULT 5 CHECK (base_def >= 1),
    base_hunt INTEGER NOT NULL DEFAULT 5 CHECK (base_hunt >= 1),
    base_end INTEGER NOT NULL DEFAULT 5 CHECK (base_end >= 1),
    train_atk INTEGER NOT NULL DEFAULT 0 CHECK (train_atk >= 0),
    train_def INTEGER NOT NULL DEFAULT 0 CHECK (train_def >= 0),
    train_hunt INTEGER NOT NULL DEFAULT 0 CHECK (train_hunt >= 0),
    train_end INTEGER NOT NULL DEFAULT 0 CHECK (train_end >= 0),
    affection INTEGER NOT NULL DEFAULT 80 CHECK (affection BETWEEN 0 AND 100),
    hunger INTEGER NOT NULL DEFAULT 80 CHECK (hunger BETWEEN 0 AND 100),
    energy INTEGER NOT NULL DEFAULT 100 CHECK (energy BETWEEN 0 AND 100),
    status TEXT NOT NULL DEFAULT 'idle' CHECK (status IN ('idle', 'exploring', 'adventure')),
    busy_until TEXT,
    last_cared_at TEXT,
    hatched_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_user_pets_one_active
    ON user_pets (owner_id)
    WHERE is_active = 1;

CREATE INDEX IF NOT EXISTS idx_user_pets_owner
    ON user_pets (owner_id);

CREATE TABLE IF NOT EXISTS pet_incubations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    egg_item_id TEXT NOT NULL,
    species_id TEXT NOT NULL,
    rarity TEXT NOT NULL CHECK (rarity IN ('common', 'uncommon', 'rare', 'epic', 'legendary')),
    is_shiny INTEGER NOT NULL DEFAULT 0 CHECK (is_shiny IN (0, 1)),
    channel_id INTEGER,
    hatches_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'incubating' CHECK (status IN ('incubating', 'hatched'))
);

CREATE INDEX IF NOT EXISTS idx_pet_incubations_due
    ON pet_incubations (status, hatches_at);

CREATE TABLE IF NOT EXISTS user_bestiary (
    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    species_id TEXT NOT NULL,
    first_hatched_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    times_hatched INTEGER NOT NULL DEFAULT 1 CHECK (times_hatched >= 1),
    has_shiny INTEGER NOT NULL DEFAULT 0 CHECK (has_shiny IN (0, 1)),
    PRIMARY KEY (user_id, species_id)
);

CREATE TABLE IF NOT EXISTS expeditions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER,
    kind TEXT NOT NULL CHECK (kind IN ('solo', 'group')),
    zone_id TEXT NOT NULL,
    leader_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'lobby' CHECK (status IN ('lobby', 'running', 'completed', 'cancelled')),
    completes_at TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_expeditions_due
    ON expeditions (status, completes_at);

CREATE TABLE IF NOT EXISTS expedition_participants (
    expedition_id INTEGER NOT NULL REFERENCES expeditions(id) ON DELETE CASCADE,
    pet_id INTEGER NOT NULL REFERENCES user_pets(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    PRIMARY KEY (expedition_id, pet_id)
);
