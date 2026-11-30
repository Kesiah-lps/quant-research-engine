# Architecture et traçabilité des exigences

## Flux

```
sources (Binance, Yahoo, BCE, CSV)
   → adaptateurs (data_engine/adapters)       schéma OHLCV stable, ts UTC
   → validation (data_engine/validation.py)   rejets + avertissements journalisés
   → stockage SQLite (database/)              provenance, collected_at, is_final, schema_version
   → services métier                          portfolio / stats / risk / prediction / strategy / backtest / paper
   → dashboard (dashboard/app.py)             présentation uniquement
```

Les calculs financiers sont indépendants de l'interface : le dashboard n'appelle que des fonctions des
services, testées séparément.

## Exigences → implémentation

| Exigence (cahier des charges) | Implémentation | Test |
|---|---|---|
| Clé unique instrument + intervalle + timestamp | `price_bar` PRIMARY KEY, upsert | `test_store_is_idempotent_and_final_not_overwritten` |
| High ≥ max(O,C,L), Low ≤ min(O,C,H), volume ≥ 0, prix > 0 | `validate_ohlcv` | `test_high_below_low_rejected`, `test_negative_volume…` |
| Bougie en formation | `is_final=0`, exclue des analyses | `test_future_timestamp_rejected_and_in_progress_not_final` |
| Marché fermé ≠ panne | calendrier `24/7` vs `exchange` | `test_weekend_not_a_gap…` |
| Corrections fournisseur | recouvrement 3 jours + `compare_overlap` | `test_provider_correction_detected` |
| Réponse API → schéma interne | parseurs + réponses enregistrées | `test_binance_parser_recorded_response`, `test_yahoo…` |
| Journal = source de vérité | `portfolio_engine/ledger.py` | `test_fifo_realized_and_positions` |
| FIFO / coût moyen | `replay(method=…)` | `test_average_cost_differs_from_fifo` |
| Dépôt ≠ performance | flux externes séparés, TWR | `test_twr_cahier_des_charges_example`, `test_twr_neutral_to_deposits` |
| MWR / IRR | `performance.xirr` | `test_xirr_known_value` |
| Réconciliation | valeur = positions + cash ; historique = snapshot | `test_demo_reconciliation` |
| Σ g_t = ln(P_T/P_0), σ×√N | `statistical_engine/stats.py` | `test_returns_known_series`, `test_annualized_vol_convention` |
| p-value correctement interprétée | `TestResult.reading` + `caveat` | `test_normality_rejected_for_student_t` |
| DD_t = V_t / M_t − 1 | `risk.drawdown_series` | `test_drawdown_known` |
| VaR / ES avec niveau, horizon, méthode, échantillon | `risk.var_es` (4 méthodes) + Kupiec | `test_var_es_historical_and_parametric` |
| Pas de look-ahead dans les variables | `datasets.features` | `test_features_have_no_lookahead` |
| Validation chronologique | `walk_forward` (expanding/rolling, purge) | `test_walk_forward_trains_only_on_past` |
| Baselines avant modèles complexes | `skill_vs_baseline` | `test_evaluate_all_variance_runs` |
| GARCH | MV gaussienne, α+β<1 | `test_garch_recovers_parameters` |
| Backtest : aucun signal ne lit le futur | décision t, exécution open t+1 | `test_backtest_does_not_use_future_prices` |
| Frais et slippage appliqués | `run_backtest` | `test_execution_happens_next_open_and_costs_applied` |
| Paper trading sans ordre réel, auditable | `paper_engine.step`, journal append-only | `test_paper_trading_append_only` |
| Sauvegarde + restauration testée, chiffrement | `common/backup.py` | `test_backup_and_restore`, `test_backup_encrypted` |
| Secrets hors code, logs sans secrets | `.env`, `.gitignore`, filtre `_Redact` | `test_secrets_not_in_code…`, `test_log_redaction` |

## Modèle de données

Tables : `instrument`, `price_bar`, `fx_rate`, `account`, `transactions`, `valuation`, `collection_run`,
`data_quality_issue`, `model_run`, `signal`, `backtest_run`, `backtest_trade`, `paper_trade`,
`paper_book`, `backup_log`, `schema_version` — voir `src/qre/database/schema.sql`.
Les univers `real` / `paper` / `backtest` sont contraints par des `CHECK` SQL.

## Modèles disponibles

| Cible | Baseline | Modèles |
|---|---|---|
| Rendement log J+h | rendement nul | moyenne historique, AR(p), Ridge (variables standardisées sur le train seulement) |
| Probabilité de hausse | taux de base | régression logistique (log loss, Brier, calibration) |
| Variance J+h | variance glissante 22 j | EWMA RiskMetrics, GARCH(1,1), HAR-RV (QLIKE) |

## Stratégies disponibles

`buy_and_hold` (benchmark), `sma_crossover`, `ts_momentum` (avec plafond de volatilité),
`vol_target` (exposition = vol cible / vol EWMA). Long uniquement, sans levier, exposition ≤ 100 %.
Chaque décision porte une justification, un snapshot des entrées et un contrôle de risque.
Version = `version+empreinte des paramètres` : deux paramétrages ne se confondent jamais.

## Évolutions prévues (hors V1)

PostgreSQL si accès concurrent ; Docker + hébergement privé ; adaptateurs d'export par courtier ;
API de comptes en lecture seule ; backtest multi-actifs ; univers historique (survivorship).
