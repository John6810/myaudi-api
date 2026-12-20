---
name: myaudi-explain-oauth
description: Expliquer le cycle de session Audi et diagnostiquer les erreurs avec des données fictives.
---

Respecte AGENTS.md. Utilise uniquement des simulations locales et masque toute donnée personnelle. Tests locaux uniquement via `python -I -S scripts/offline/run.py target` ou `full` dans le venv du projet (docs/codex.md). Si le contrôle échoue, arrêter sans lancer pytest directement.

Lis auth0.py, browser_login.py, oauth.py, oauth_state.py, auth.py et token_store.py dans audi_connect. Distingue le login navigateur explicite, la restauration stricte sans repli et les parcours historiques. Vérifie la persistance avant inventaire et le blocage après échec dans server.py. Trace le choix régional, le consentement, la création de session et le renouvellement. Distingue les erreurs de configuration, expiration et réseau. Cite les tests de tests/test_auth0_session.py, tests/test_browser_login.py, tests/test_oauth_device.py et tests/test_auth.py pertinents. Ne demande aucun secret.
