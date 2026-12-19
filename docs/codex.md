# myaudi-api avec Codex

Ouvre la racine du dépôt dans VS Code, puis démarre une nouvelle session avec Codex et ton compte ChatGPT. Pour travailler sur les fichiers locaux, sélectionne la branche courante. Une nouvelle copie de travail Git ne contiendra les fichiers de configuration qu'après leur commit sur la branche de départ.

## Première demande

> Demande à architect et à audi_expert de retracer en parallèle le chemin de GET /status jusqu'au cache et aux appels HTTP. Fais vérifier les scénarios couverts par tester. Réponds avec les fichiers et les tests pertinents, sans modification ni accès au véhicule.

Les rôles de [.codex/agents](../.codex/agents) sont des sous-agents que Codex peut appeler sur demande. Ils ne nécessitent pas huit sessions ouvertes. Utilise backend pour le code, security pour les données sensibles, reviewer pour le diff, documentation pour les guides et devops pour la CI. Le modèle dépend de la session.

## Procédures à invoquer dans le chat

| Exemple | Résultat attendu |
| --- | --- |
| `$myaudi-test tests/test_vehicle.py` | Tests ciblés |
| `$myaudi-coverage` | Lignes sans couverture et suggestions de tests |
| `$myaudi-explain-oauth` | Parcours de connexion et renouvellement |
| `$myaudi-audit-ratelimits` | Estimation des appels par heure |
| `$myaudi-security-check` | Revue défensive du diff |
| `$myaudi-release-prep` | Vérifications avant publication |

## Tests locaux sous PowerShell

Avec Python 3.12 et le lanceur Windows disponibles, depuis la racine du dépôt, crée l'environnement une fois puis sélectionne son interpréteur dans VS Code.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install pytest pytest-asyncio aioresponses httpx pytest-cov
.\.venv\Scripts\python.exe -m pytest tests/ -q --tb=short
```

Les consignes de [AGENTS.md](../AGENTS.md) guident les agents. Elles ne bloquent pas techniquement l'accès aux fichiers privés ou au réseau. Vérifie les permissions de la session et utilise un environnement sans identifiants réels pour les tests. La publication sur main déclenche la CI.
