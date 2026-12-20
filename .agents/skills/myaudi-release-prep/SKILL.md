---
name: myaudi-release-prep
description: Préparer une version myAudi sans la publier.
---

Respecte AGENTS.md. Utilise uniquement des simulations locales et masque toute donnée personnelle. Tests locaux uniquement via `python -I -S scripts/offline/run.py target` ou `full` dans le venv du projet (docs/codex.md). Si le contrôle échoue, arrêter sans lancer pytest directement.

Vérifie git status --short, git log origin/main..HEAD --oneline et git diff origin/main...HEAD --stat. Signale une référence absente ou potentiellement ancienne. Réutilise les résultats du même état du code et du venv ou fais exécuter full une fois par la session principale. Ensuite, si disponible, python -m ruff check audi_connect server.py main.py ha_sensor.py. Vérifie Dockerfile, dépendances, CI, README, AGENTS.md et changements des interfaces. Propose une entrée de CHANGELOG et liste les blocages. Ne crée ni commit ni tag et ne déclenche aucun déploiement.
