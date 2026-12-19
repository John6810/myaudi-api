---
name: myaudi-test
description: Exécuter les tests myAudi hors ligne et analyser les échecs.
---

Respecte AGENTS.md. Utilise uniquement des simulations locales et masque toute donnée personnelle.

Dans le venv du projet, lance python -m pytest tests/ -v --tb=short. Si la demande cible un test, remplace tests/ par son chemin ou son identifiant pytest. Résume les résultats et le premier échec pertinent. Ne retransmets pas de paramètres shell arbitraires.
