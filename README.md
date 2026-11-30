# Quant Research Engine (QRE)

A personal quantitative research and portfolio analytics platform covering crypto, equities and ETFs:
data collection with quality checks, transaction ledger, performance attribution, statistical testing,
volatility forecasting, risk management, backtesting and paper trading — with a Streamlit dashboard.

> The system measures and explains. It never places real orders and is not financial advice.

## Features

| Module | What it does |
|---|---|
| **Data engine** | Binance, Yahoo Finance and ECB FX adapters with retries and rate-limit handling; OHLCV validation (OHLC consistency, gaps by market calendar, duplicates, in-progress candles, provider corrections); idempotent storage with full provenance |
| **Portfolio engine** | Event-sourced ledger (buys, sells, deposits, dividends, interest, fees, splits, transfers); **FIFO and average-cost** realized P&L; multi-currency cash; valuation in reporting currency with FX effect |
| **Performance** | Time-weighted return (TWR) and money-weighted return (IRR/XIRR), period returns, drawdowns, benchmark comparison |
| **Statistics** | Descriptive stats, normality tests (Shapiro–Wilk, Jarque–Bera), t-tests, Ljung–Box, ADF, HAC regressions, Student-t fits — each with H0 and a cautious interpretation |
| **Prediction** | Leak-free feature construction, walk-forward validation, baselines first; AR, ridge, logistic, EWMA, **GARCH(1,1)** (own MLE) and **HAR-RV** volatility models; skill vs baseline, calibration |
| **Risk** | VaR / Expected Shortfall (historical, Gaussian, Student-t, Cornish–Fisher), Kupiec backtest, concentration (HHI), correlations, stress scenarios |
| **Backtesting** | Decision at close *t*, execution at open *t+1*, fees and slippage, benchmark, in/out-of-sample split, cost sensitivity |
| **Paper trading** | Append-only prospective signal journal and simulated fills |
| **Ops** | Structured JSON logs with secret redaction, encrypted backups with tested restore, CLI and Windows scripts |

Real, backtest and paper results are kept in separate universes, enforced at the database level.

## Quick start
```bash
pip install -r requirements.txt && pip install -e . --no-deps
QRE_DB_PATH=data/demo.db python -m qre.cli demo        # synthetic demo data
QRE_DB_PATH=data/demo.db python -m qre.cli dashboard   # http://127.0.0.1:8501
python -m qre.cli collect                              # real prices + FX
python -m qre.cli backtest BTCUSDT --strategy vol_target --sensitivity
python -m qre.cli models BTCUSDT --target variance     # walk-forward model comparison
python -m pytest                                       # 43 tests
```
Windows: `scripts/setup_windows.bat`, then `scripts/demo.bat`.

## Testing
43 tests: unit tests on recorded API responses, OHLCV validation, ledger arithmetic (FIFO vs average
cost), TWR on a textbook example, XIRR, VaR/ES against analytical values, GARCH parameter recovery,
**no look-ahead** in features and backtests, portfolio reconciliation, backup/restore, and secret hygiene.
Verified on Python 3.10 (pandas 2) and 3.13 (pandas 3).

## Documentation (French)
[Architecture & requirement traceability](docs/ARCHITECTURE.md) ·
[Design decisions](docs/DECISIONS.md) · [User guide](docs/GUIDE_UTILISATEUR.md) ·
[Audit & roadmap](docs/AUDIT.md) · [README FR](docs/README_FR.md)

## Stack
Python · pandas · NumPy · SciPy · statsmodels · scikit-learn · SQLite · Streamlit · Plotly · pytest
