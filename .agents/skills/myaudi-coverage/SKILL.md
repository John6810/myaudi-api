---
name: myaudi-coverage
description: Mesurer la couverture pytest de myAudi et repérer les scénarios manquants.
---

Respecte AGENTS.md. Utilise uniquement des simulations locales et masque toute donnée personnelle. Tests locaux uniquement via `python -I -S scripts/offline/run.py target` ou `full` dans le venv du projet (docs/codex.md). Si le contrôle échoue, arrêter sans lancer pytest directement.

Utilise le mode full (audi_connect, main et server, seuil de 90 %). Signale les branches fonctionnelles importantes sans test et propose des cas simulés.
