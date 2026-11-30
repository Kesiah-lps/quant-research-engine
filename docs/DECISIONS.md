# Décisions par défaut (dossier pro §14 / doc. technique §16)

Le cahier des charges laisse plusieurs décisions à l'utilisateur. Pour livrer un système fonctionnel,
des choix **prudents et réversibles** ont été faits. Chacun se modifie dans `config/settings.yaml`
ou en ajoutant un adaptateur, sans toucher au reste du code.

| Décision | Choix par défaut | Raison | Comment changer |
|---|---|---|---|
| Fournisseur crypto | **Binance**, endpoint public `/api/v3/klines` (sans clé) | Gratuit, historique long, bougies `is_final` détectables | `provider:` dans `universe.crypto` |
| Fournisseur actions/ETF | **Yahoo Finance chart v8** (sans clé, non officiel) | Gratuit, close + adj_close + dividendes/splits | Repli : `qre import-prices` (CSV), ou nouvel adaptateur dans `data_engine/adapters/` |
| Fréquence | Bougies **journalières**, collecte quotidienne planifiée (`refresh_minutes: 60` si lancée plus souvent) | Suffisant pour un suivi personnel ; respecte les limites d'API | `collection.interval` (`1h` possible en crypto) |
| Comptes | **Import CSV** d'abord, aucune connexion API aux comptes | Aucun identifiant à transmettre ; sécurité maximale | Une API lecture seule pourra être ajoutée plus tard (sans permission de retrait) |
| Méthode de coût | **FIFO** (coût moyen disponible) | Lisible et auditable ; les deux sont implémentées et testées | `cost_method: AVERAGE` |
| Source FX | **Taux de référence BCE** via Frankfurter (sans clé) | Source officielle, gratuite | `fx.provider` |
| Règles de conversion | Devise de reporting **EUR** ; jour sans taux BCE → dernier taux connu (statut « estimé ») ; **USDT/USDC = USD** | Hypothèses explicites et affichées | `fx.stablecoin_as_usd`, `reporting_currency` |
| Coût en EUR | Converti au taux **du jour de l'achat** ; le P&L latent en EUR inclut donc l'effet de change | Reflète la réalité économique d'un investisseur en EUR | — |
| Univers initial | BTC, ETH, SOL ; MSCI World (CW8.PA), Apple, SPY | Exemple représentatif des 3 classes | `universe:` |
| Benchmarks | CW8.PA (global), BTCUSDT (crypto) | MSCI World pour un investisseur européen | `benchmarks:` |
| Horizons | Prévisions à 1 jour par défaut (option `--horizon`) | Baselines comparables | CLI / dashboard |
| Seuils d'alerte | Poids > 40 %, drawdown < −20 %, données crypto > 26 h, actions > 96 h | Valeurs prudentes de départ | `risk:`, `collection.max_staleness_hours` |
| Coûts de backtest | 10 bps de frais + 5 bps de slippage, sensibilité 0–50 bps | Conservateur pour un particulier | `backtest:` |
| Conservation | 14 sauvegardes, rotation automatique | Deux semaines d'historique quotidien | `backup.keep_last` |
| Convention TWR | Flux externe disponible en **début de journée** : r_t = V_t / (V_{t−1} + F_t) − 1 | Reproduit l'exemple du cahier (1 000 → +200 → 1 230 = 2,5 %) | `portfolio_engine/performance.py` |
| Exécution simulée | Décision à la clôture t, exécution à l'**ouverture t+1** | Évite le look-ahead et l'exécution idéale | `backtesting/engine.py` |

## Indicateurs prioritaires de la V1

Valeur totale, apports nets, P&L global/réalisé/latent, revenus encaissés nets, TWR, MWR, volatilité,
drawdown, concentration, fraîcheur des données.

## Points à valider par toi

1. **Tes comptes réels** : courtier(s) et exchange(s), pour adapter le format CSV de leurs exports
   (un convertisseur par plateforme peut être ajouté dans `portfolio_engine/`).
2. **Univers d'actifs** réellement suivi et benchmarks préférés.
3. **FIFO ou coût moyen** : en France, le PRU (coût moyen pondéré) est la règle fiscale courante pour les
   titres ; pour les crypto-actifs, la règle fiscale est spécifique (prix total d'acquisition du
   portefeuille). Le moteur reste un outil de suivi : vérifie les règles fiscales applicables.
