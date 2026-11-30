# Quant Research Engine (QRE)

Plateforme **personnelle** de recherche quantitative, d'analyse de portefeuille et de suivi de stratégies
(crypto, actions, ETF), construite d'après le *Dossier professionnel* et la *Documentation technique et
pédagogique* v1.0 du 27/11/2026.

> Le système mesure, explique et compare. Il ne promet aucun rendement, ne transforme jamais une prévision
> en certitude et **n'envoie aucun ordre réel**. Ce n'est ni un conseil financier, ni un calculateur fiscal.

## Démarrage rapide (Windows)

1. Installer **Python 3.10 à 3.13** depuis python.org (cocher *Add python.exe to PATH*).
2. Double-cliquer `scripts\setup_windows.bat` : crée `.venv`, installe les dépendances, crée `.env`,
   initialise la base `data\qre.db` et lance les tests.
3. Essayer avec des **données synthétiques** (base séparée `data\demo.db`) : `scripts\demo.bat`
   → le dashboard s'ouvre sur http://127.0.0.1:8501.
4. Passer au réel :
   - `scripts\collect.bat` collecte les prix (Binance pour la crypto, Yahoo pour actions/ETF) et les taux BCE ;
   - importer vos transactions : page **Transactions** du dashboard, ou
     `python -m qre.cli import-tx mes_transactions.csv` (modèle : `data\samples\transactions_template.csv`) ;
   - `scripts\dashboard.bat` pour ouvrir le dashboard.
5. Automatiser : `scripts\schedule_task.bat` planifie la routine quotidienne (collecte, paper trading,
   sauvegarde + test de restauration).

Installation manuelle équivalente :

```bat
py -3 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
pip install -e . --no-deps
copy .env.example .env
python -m qre.cli init
python -m pytest
```

## Commandes

| Commande | Rôle |
|---|---|
| `python -m qre.cli init` | Crée la base et enregistre l'univers de `config/settings.yaml` |
| `python -m qre.cli collect` | Collecte prix + FX (incrémentale, recouvrement de 3 jours pour détecter les corrections) |
| `python -m qre.cli import-tx fichier.csv` | Importe des transactions (idempotent : relancer n'ajoute aucun doublon) |
| `python -m qre.cli import-prices fichier.csv SYMBOLE --asset-class etf --currency EUR` | Import de prix CSV (repli si une API est indisponible) |
| `python -m qre.cli portfolio` | Valorisation, P&L réalisé/latent, revenus, apports nets |
| `python -m qre.cli stats BTCUSDT CW8.PA` | Rapport statistique interprété → `reports/` |
| `python -m qre.cli models BTCUSDT --target variance` | Évaluation walk-forward des modèles (return / direction / variance) |
| `python -m qre.cli backtest BTCUSDT --strategy sma_crossover --params "{\"fast\":20,\"slow\":100}" --sensitivity` | Backtest avec coûts, benchmark, hors échantillon |
| `python -m qre.cli paper` | Avance le paper trading d'un pas (stratégies de `settings.yaml`) |
| `python -m qre.cli backup` / `restore-test` | Sauvegarde (chiffrée si `QRE_BACKUP_KEY`) et restauration testée |
| `python -m qre.cli gen-backup-key` | Génère une clé de chiffrement des sauvegardes |
| `python -m qre.cli status` | Fraîcheur des données, derniers jobs, dernière sauvegarde |
| `python -m qre.cli dashboard` | Dashboard Streamlit sur 127.0.0.1 |

## Dashboard

Vue d'ensemble · Patrimoine · Transactions (import CSV) · Revenus · Performance (TWR/MWR, benchmark,
drawdown, heatmap mensuelle) · Stratégies (backtests et paper trading séparés) · Risque (VaR/ES 4 méthodes,
backtest de VaR, concentration, corrélations, stress tests) · Modèles · Données & système (fraîcheur, jobs,
anomalies, sauvegardes). Chaque chiffre clé indique sa **devise, sa date, sa source et son statut**
(réel / importé / estimé / simulé / paper / périmé / dégradé). Les données de démonstration sont signalées
par un bandeau.

## Arborescence

```
quant-engine/
├── config/settings.yaml        # configuration non secrète (univers, seuils, coûts, paper)
├── data/raw/                   # réponses brutes de collecte (audit, non versionnées)
├── data/samples/               # modèle CSV de transactions
├── src/qre/
│   ├── common/                 # config, logs JSON, énumérations, sauvegardes
│   ├── database/               # schéma SQLite + accès
│   ├── data_engine/            # adaptateurs Binance/Yahoo/BCE/CSV, validation, pipeline, démo
│   ├── portfolio_engine/       # import, ledger FIFO/coût moyen, FX, valorisation, TWR/MWR
│   ├── statistical_engine/     # rendements, tests, régressions, rapport
│   ├── prediction_engine/      # datasets sans look-ahead, baselines, GARCH, HAR-RV, walk-forward
│   ├── strategy_engine/        # stratégies explicables + contrôle de risque
│   ├── risk_engine/            # drawdown, VaR, ES, concentration, stress tests
│   ├── backtesting/            # moteur t → t+1 open, frais, slippage, métriques
│   └── paper/                  # paper trading prospectif append-only
├── dashboard/app.py
├── tests/                      # 43 tests (unitaires, intégration, qualité, réconciliation, sécurité)
├── scripts/                    # .bat Windows
└── docs/                       # audit, décisions, guide, architecture
```

## Documentation

- [docs/GUIDE_UTILISATEUR.md](GUIDE_UTILISATEUR.md) — format CSV, routine, lecture des indicateurs
- [docs/DECISIONS.md](DECISIONS.md) — choix par défaut sur les points « à décider » du cahier des charges
- [docs/ARCHITECTURE.md](ARCHITECTURE.md) — exigences → modules, formules, conventions
- [docs/AUDIT.md](AUDIT.md) — phase 0 et état de la roadmap
