---
name: myaudi-test
description: Exécuter les tests myAudi hors ligne et analyser les échecs.
---

Respecte AGENTS.md. Utilise uniquement des simulations locales et masque toute donnée personnelle. Tests locaux uniquement via `python -I -S scripts/offline/run.py target` ou `full` dans le venv du projet (docs/codex.md). Si le contrôle échoue, arrêter sans lancer pytest directement.

Pour un test précis, ajoute à target un chemin comme `tests/test_vehicle.py` ou un identifiant `tests/test_fichier.py::test_nom`. Sans cible précise, le spécialiste utilise target. La session principale réserve full à la suite finale et réutilise tout résultat encore valide. Résume les résultats et le premier échec pertinent. Ne retransmets pas de paramètres shell arbitraires.
