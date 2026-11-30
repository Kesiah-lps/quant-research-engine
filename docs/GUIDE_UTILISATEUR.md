# Guide utilisateur

## 1. Format CSV des transactions

Une ligne par événement. Séparateur virgule ou point-virgule (détecté), décimales `.` ou `,`.
Modèle prêt à copier : `data/samples/transactions_template.csv`.

| Colonne | Obligatoire | Description |
|---|---|---|
| `date` | oui | `AAAA-MM-JJ` ou `AAAA-MM-JJTHH:MM:SS` (UTC conseillé) |
| `account` | oui | Nom libre du compte (ex. `Boursorama-CTO`, `Binance`) |
| `type` | oui | `BUY`, `SELL`, `DEPOSIT`, `WITHDRAWAL`, `DIVIDEND`, `INTEREST`, `DISTRIBUTION`, `FEE`, `SPLIT`, `TRANSFER_IN`, `TRANSFER_OUT`, `CORRECTION` |
| `symbol` | selon type | Symbole de l'actif (même convention que `settings.yaml` : `BTCUSDT`, `CW8.PA`, `AAPL`) |
| `quantity` | BUY/SELL/TRANSFER | Quantité > 0 |
| `price` | BUY/SELL | Prix unitaire dans la devise de la transaction |
| `amount` | flux | Montant > 0 pour DEPOSIT, WITHDRAWAL, DIVIDEND, INTEREST, DISTRIBUTION, FEE ; signé pour CORRECTION. **Brut** pour les revenus |
| `fees` | non | Frais de transaction (≥ 0) |
| `currency` | oui | Devise de la transaction (EUR, USD, USDT…) |
| `tax_withheld` | non | Retenue à la source sur un revenu (le net = amount − tax_withheld) |
| `split_ratio` | SPLIT | Ex. `4` pour 1 action → 4 actions |
| `reference` | non | Identifiant de l'opération chez le courtier ; sinon une empreinte est calculée |
| `description` | non | Texte libre |

Règles :
- Un import est **tout ou rien** : une seule ligne invalide → rien n'est écrit, la liste des erreurs s'affiche.
- Un import est **idempotent** : réimporter le même fichier n'ajoute aucun doublon.
- Le cash est suivi **par compte et par devise**. Si tu convertis des EUR en USDT sur un exchange,
  enregistre un `WITHDRAWAL` EUR et un `DEPOSIT` USDT (ou un `DEPOSIT` USDT directement si l'argent
  arrive déjà converti). Un cash négatif déclenche un avertissement visible.
- Les transferts de titres entre tes propres comptes : `TRANSFER_OUT` sur l'un et `TRANSFER_IN`
  (avec `price` = coût unitaire d'origine) sur l'autre.

## 2. Routine conseillée

| Fréquence | Action |
|---|---|
| Quotidienne (automatique) | `scripts\collect.bat` : collecte, paper trading, sauvegarde, test de restauration |
| Après chaque opération | Import CSV (page Transactions) |
| Hebdomadaire | Page **Données & système** : fraîcheur, anomalies, sauvegardes |
| Mensuelle | `python -m qre.cli stats` et page Performance |

## 3. Lire les indicateurs sans se tromper

- **Valeur totale** = Σ quantité × dernier prix de clôture + cash, convertis en EUR.
- **Apports nets** = dépôts − retraits externes. *Ce n'est pas un gain.*
- **P&L global** = valeur − apports nets. Il inclut P&L réalisé, latent, revenus, frais et effet de change.
- **P&L réalisé** : résultat des ventes selon la méthode de coût (FIFO par défaut).
- **P&L latent** : valeur des positions ouvertes − coût restant (coût converti au taux du jour d'achat).
- **Revenus encaissés** : uniquement les montants effectivement reçus. Un gain latent ou le résultat
  d'une stratégie simulée n'est **jamais** un revenu.
- **TWR** : performance de tes choix d'investissement, indépendante du moment de tes apports.
- **MWR / IRR** : ta performance personnelle, qui dépend aussi de *quand* tu as investi.
- **VaR 95 % 1 j** : selon le modèle, environ 95 % des journées font une perte inférieure ;
  **ES** : perte moyenne les 5 % de pires jours. Ce ne sont pas des pertes maximales.
- **Backtest** = simulation historique ; **paper** = fictif prospectif ; **réel** = tes comptes.
  Ces trois univers ne sont jamais mélangés.

## 4. Statuts affichés

| Statut | Signification |
|---|---|
| réel | prix récent et taux de change du jour |
| importé | issu de ton import CSV |
| estimé | conversion avec le dernier taux BCE connu (week-end, férié) |
| périmé | dernier prix plus ancien que le seuil configuré |
| dégradé | aucun prix disponible : position non valorisée (jamais valorisée à 0 en silence) |
| simulé | données de démonstration ou résultat de backtest |
| paper trading | opération fictive prospective |

## 5. Accès à distance (plus tard)

Ne publie jamais le dashboard sur une URL publique. Si tu en as besoin : définis
`QRE_DASHBOARD_PASSWORD` dans `.env`, et passe par un **VPN / réseau privé** (ex. Tailscale) plutôt que
d'ouvrir un port. Ne jamais exposer `data/qre.db`.

## 6. Clés API

Aucune clé n'est nécessaire en V1. Si tu en ajoutes : clé dédiée, **lecture seule, sans permission de
retrait**, uniquement dans `.env`. Toute clé exposée (capture, dépôt, notebook partagé) doit être révoquée.
