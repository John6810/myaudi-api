---
name: myaudi-audit-ratelimits
description: Vérifier le budget de requêtes Audi, les caches et les retries.
---

Respecte AGENTS.md. Utilise uniquement des simulations locales et masque toute donnée personnelle. Tests locaux uniquement via `python -I -S scripts/offline/run.py target` ou `full` dans le venv du projet (docs/codex.md). Si le contrôle échoue, arrêter sans lancer pytest directement.

Relève DATA_CACHE_TTL, MIN_WATCH_INTERVAL, TOKEN_REFRESH_INTERVAL, les bornes du watcher et les limites slowapi dans server.py et main.py. Compare aux valeurs de référence 14400 s, 900 s, 2700 s, 30 lectures/min et 5 actions/min. Inspecte retries et requêtes en parallèle dans audi_connect. Distingue appels entrants et appels Audi. Estime le coût horaire avec cache froid puis chaud et watcher actif puis désactivé. Traite 6 requêtes/h comme estimation du projet. Donne les valeurs, écarts et hypothèses.
