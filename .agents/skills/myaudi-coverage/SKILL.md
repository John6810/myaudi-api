---
name: myaudi-coverage
description: Mesurer la couverture pytest de myAudi et repérer les scénarios manquants.
---

Respecte AGENTS.md. Utilise uniquement des simulations locales et masque toute donnée personnelle. Avant pytest, vérifie le blocage réseau sortant et l’absence de secrets, volumes et caches réels selon docs/codex.md. Sans isolation vérifiée, limite-toi à la revue statique et signale les tests non exécutés.

Vérifie la présence de pytest-cov dans le venv. Si absent, indique python -m pip install pytest-cov. Lance python -m pytest tests/ --cov=audi_connect --cov=server --cov-report=term-missing -q. Signale les branches fonctionnelles importantes sans test et propose des cas simulés.
