# Notebooks d'exploration

Les notebooks servent à explorer ; les fonctions validées vont dans `src/qre/` pour être testées et réutilisées.
Ne jamais y coller de clé API. Exemple de démarrage :

```python
from qre.database import db
from qre.statistical_engine import stats as st

with db.open_db() as c:               # base définie par QRE_DB_PATH (.env)
    px = db.load_prices(c, "BTCUSDT")
r = st.log_returns(px["close"])
st.describe(r)
```

`pip install jupyter` puis `jupyter lab` depuis l'environnement virtuel.
