---
name: myaudi-coverage
description: Mesurer la couverture pytest de myAudi et repérer les scénarios manquants.
---

Respecte AGENTS.md. Utilise uniquement des simulations locales et masque toute donnée personnelle.

Vérifie la présence de pytest-cov dans le venv. Si absent, indique python -m pip install pytest-cov. Lance python -m pytest tests/ --cov=audi_connect --cov=server --cov-report=term-missing -q. Signale les branches fonctionnelles importantes sans test et propose des cas simulés.
