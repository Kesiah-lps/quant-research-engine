-- Schéma QRE v1 (SQLite). Horodatages en UTC ISO-8601. Chaque donnée garde sa provenance.
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_version (
    version     INTEGER PRIMARY KEY,
    applied_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS instrument (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol       TEXT NOT NULL UNIQUE,
    name         TEXT,
    asset_class  TEXT NOT NULL,          -- crypto | equity | etf | cash | fx
    currency     TEXT NOT NULL,          -- devise de cotation
    exchange     TEXT,
    provider     TEXT,
    provider_symbol TEXT,
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS price_bar (
    instrument_id INTEGER NOT NULL REFERENCES instrument(id),
    interval      TEXT NOT NULL,
    ts            TEXT NOT NULL,          -- ouverture de la bougie, UTC
    open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
    volume        REAL,
    adj_close     REAL,
    source        TEXT NOT NULL,
    is_final      INTEGER NOT NULL DEFAULT 1,
    collected_at  TEXT NOT NULL,
    schema_version INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (instrument_id, interval, ts)
);

CREATE TABLE IF NOT EXISTS fx_rate (
    date      TEXT NOT NULL,             -- YYYY-MM-DD
    base      TEXT NOT NULL,
    quote     TEXT NOT NULL,
    rate      REAL NOT NULL,             -- 1 base = rate quote
    source    TEXT NOT NULL,
    collected_at TEXT NOT NULL,
    PRIMARY KEY (date, base, quote)
);

CREATE TABLE IF NOT EXISTS account (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL UNIQUE,
    provider      TEXT,
    base_currency TEXT NOT NULL DEFAULT 'EUR',
    type          TEXT,                  -- broker | exchange | wallet | bank
    universe      TEXT NOT NULL DEFAULT 'real' CHECK (universe IN ('real','paper','backtest')),
    created_at    TEXT NOT NULL
);

-- Journal d'événements = source de vérité du portefeuille
CREATE TABLE IF NOT EXISTS transactions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id    INTEGER NOT NULL REFERENCES account(id),
    instrument_id INTEGER REFERENCES instrument(id),
    ts            TEXT NOT NULL,
    type          TEXT NOT NULL,
    quantity      REAL NOT NULL DEFAULT 0,
    price         REAL NOT NULL DEFAULT 0,
    amount        REAL NOT NULL DEFAULT 0,   -- montant cash (flux, revenus, frais) ; brut pour revenus
    fees          REAL NOT NULL DEFAULT 0,
    tax_withheld  REAL NOT NULL DEFAULT 0,
    currency      TEXT NOT NULL,
    split_ratio   REAL,
    reference     TEXT NOT NULL,             -- identifiant unique (fourni ou hash) → import idempotent
    description   TEXT,
    source        TEXT NOT NULL,             -- csv:<fichier> | manual | demo
    status        TEXT NOT NULL DEFAULT 'importé',
    imported_at   TEXT NOT NULL,
    UNIQUE (account_id, reference)
);
CREATE INDEX IF NOT EXISTS ix_tx_account_ts ON transactions(account_id, ts);

CREATE TABLE IF NOT EXISTS valuation (
    date          TEXT NOT NULL,
    account_id    INTEGER NOT NULL REFERENCES account(id),
    instrument_id INTEGER,                   -- NULL = cash
    quantity      REAL NOT NULL,
    price         REAL,
    value_local   REAL NOT NULL,
    currency      TEXT NOT NULL,
    fx_rate       REAL NOT NULL,
    value_reporting REAL NOT NULL,
    price_source  TEXT,
    computed_at   TEXT NOT NULL,
    PRIMARY KEY (date, account_id, instrument_id)
);

CREATE TABLE IF NOT EXISTS collection_run (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job         TEXT NOT NULL,
    target      TEXT,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    status      TEXT NOT NULL,              -- running | success | partial | failed
    rows_in     INTEGER DEFAULT 0,
    rows_stored INTEGER DEFAULT 0,
    rows_rejected INTEGER DEFAULT 0,
    last_data_ts TEXT,
    duration_s  REAL,
    message     TEXT
);

CREATE TABLE IF NOT EXISTS data_quality_issue (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      INTEGER REFERENCES collection_run(id),
    instrument_id INTEGER,
    ts          TEXT,
    check_name  TEXT NOT NULL,
    severity    TEXT NOT NULL,              -- warning | error
    detail      TEXT,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS model_run (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    model        TEXT NOT NULL,
    version      TEXT NOT NULL,
    target       TEXT NOT NULL,
    instrument_id INTEGER,
    params_json  TEXT NOT NULL,
    train_start  TEXT, train_end TEXT,
    test_start   TEXT, test_end  TEXT,
    metrics_json TEXT NOT NULL,
    data_hash    TEXT,
    code_version TEXT,
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS signal (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy       TEXT NOT NULL,
    strategy_version TEXT NOT NULL,
    instrument_id  INTEGER NOT NULL,
    ts             TEXT NOT NULL,              -- moment où le signal est émis (info disponible)
    direction      INTEGER NOT NULL,           -- 1 long, 0 neutre, -1 short
    target_weight  REAL,
    horizon        TEXT,
    model_version  TEXT,
    inputs_json    TEXT,
    justification  TEXT,
    risk_check     TEXT,
    universe       TEXT NOT NULL CHECK (universe IN ('paper','backtest')),
    status         TEXT NOT NULL,              -- simulé | paper | expiré | invalidé
    created_at     TEXT NOT NULL,
    UNIQUE (strategy, strategy_version, instrument_id, ts, universe)
);

CREATE TABLE IF NOT EXISTS backtest_run (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy        TEXT NOT NULL,
    strategy_version TEXT NOT NULL,
    instrument_id   INTEGER,
    period_start    TEXT NOT NULL,
    period_end      TEXT NOT NULL,
    assumptions_json TEXT NOT NULL,
    metrics_json    TEXT NOT NULL,
    benchmark_metrics_json TEXT,
    equity_json     TEXT,
    data_hash       TEXT,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS backtest_trade (
    run_id     INTEGER NOT NULL REFERENCES backtest_run(id) ON DELETE CASCADE,
    ts         TEXT NOT NULL,
    side       TEXT NOT NULL,
    quantity   REAL NOT NULL,
    price      REAL NOT NULL,
    fees       REAL NOT NULL,
    slippage   REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_trade (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy    TEXT NOT NULL,
    instrument_id INTEGER NOT NULL,
    signal_id   INTEGER REFERENCES signal(id),
    ts          TEXT NOT NULL,
    side        TEXT NOT NULL,
    quantity    REAL NOT NULL,
    price       REAL NOT NULL,
    fees        REAL NOT NULL,
    cash_after  REAL NOT NULL,
    position_after REAL NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_book (
    strategy    TEXT NOT NULL,
    instrument_id INTEGER NOT NULL,
    cash        REAL NOT NULL,
    quantity    REAL NOT NULL,
    initial_capital REAL NOT NULL,
    started_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (strategy, instrument_id)
);

CREATE TABLE IF NOT EXISTS backup_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    path        TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    size_bytes  INTEGER,
    encrypted   INTEGER NOT NULL,
    sha256      TEXT,
    restore_tested_at TEXT,
    restore_ok  INTEGER
);
