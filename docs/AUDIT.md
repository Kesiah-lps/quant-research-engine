# Phase 0 — Audit et état d'avancement

## Audit initial (29/11/2026)

- Dossier cible `projet_miami` : **vide** — aucun dépôt, environnement ou base existant à préserver.
  Aucune réinstallation n'écrase donc quoi que ce soit.
- Poste cible : Windows, Python à installer/vérifier par `scripts/setup_windows.bat`.
- Le projet a été développé et testé sous Python 3.13 (pandas 3) puis re-testé sous Python 3.10 (pandas 2.3) :
  43/43 tests passent dans les deux cas.
- Réseau des environnements de développement : les API externes (Binance, Yahoo, Frankfurter) y étaient
  bloquées par un pare-feu. Une collecte réelle a été tentée : chaque source a été marquée « failed » avec
  l'erreur journalisée, aucune donnée inventée (comportement attendu). Les adaptateurs sont testés sur des **réponses enregistrées** (`tests/fixtures/`) ;
  la première collecte réelle se fera sur ton PC (`scripts\collect.bat`). Si un fournisseur change son
  format, l'erreur est journalisée et visible (statut `failed`), sans chiffre inventé.

## Roadmap (dossier pro §12 / doc. technique §14)

| Phase / sprint | Statut | Livrable vérifiable |
|---|---|---|
| 0 — Audit | ✅ | ce document |
| 1 — Collecte | ✅ | adaptateurs Binance / Yahoo / BCE / CSV, retries, rate-limit, données brutes conservées |
| 2 — Stockage | ✅ | schéma SQLite, imports idempotents (testé : pas de doublon à la relance) |
| 3 — Statistiques | ✅ | `qre stats` → rapport Markdown interprété |
| 4 — Transactions | ✅ | import CSV, ledger FIFO / coût moyen, cashflows, frais, revenus, splits |
| 5 — Valorisation | ✅ | prix, FX, coût de revient, réconciliation testée |
| 6 — Dashboard | ✅ | 9 pages Streamlit alimentées par la base |
| 7 — Risque | ✅ | drawdown, VaR/ES (4 méthodes + Kupiec), concentration, corrélations, stress tests |
| 8 — Modèles | ✅ | baselines, AR, Ridge, logistique, EWMA, GARCH(1,1), HAR-RV, walk-forward, ModelRun |
| 9 — Backtest | ✅ | moteur t→t+1, frais, slippage, benchmark, hors échantillon, sensibilité |
| 10 — Paper | ✅ | signaux prospectifs append-only, exécutions fictives, courbes |
| 11 — Exploitation | 🟡 local | tâche planifiée, sauvegardes chiffrables + restauration testée, mot de passe dashboard. Déploiement distant non fait (volontairement : non nécessaire au départ) |

## Prochaines étapes suggérées

1. Lancer `setup_windows.bat` puis `collect.bat` et vérifier la page **Données & système**.
2. Exporter les transactions de tes comptes et les convertir au format du modèle CSV.
3. Ajuster l'univers et les seuils dans `config/settings.yaml`.
