---
name: myaudi-release-prep
description: Préparer une version myAudi sans la publier.
---

Respecte AGENTS.md. Utilise uniquement des simulations locales et masque toute donnée personnelle. Avant pytest, vérifie le blocage réseau sortant et l’absence de secrets, volumes et caches réels selon docs/codex.md. Sans isolation vérifiée, limite-toi à la revue statique et signale les tests non exécutés.

Vérifie git status --short, git log origin/main..HEAD --oneline et git diff origin/main...HEAD --stat. Signale une référence absente ou potentiellement ancienne. Lance la suite pytest puis, si disponible, python -m ruff check audi_connect server.py main.py ha_sensor.py. Vérifie Dockerfile, dépendances, CI, README, AGENTS.md et changements des interfaces. Propose une entrée de CHANGELOG et liste les blocages. Ne crée ni commit ni tag et ne déclenche aucun déploiement.
