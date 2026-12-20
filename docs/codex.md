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

## Reprendre une session

Commencer par [l’état du projet](project-status.md). Dans PowerShell :

```powershell
git status --short --branch
git worktree list
git stash list --format="%h %gd"
git branch -avv --format="%(refname:short) %(objectname:short) %(upstream:track)"
git fetch origin
git rev-list --left-right --count main...origin/main
git rev-parse --git-common-dir
```

Les deux nombres comptent les commits propres à main puis à origin/main. Vérifier le distant sans exposer d’identifiants. Le répertoire commun Git peut contenir une note privée locale nommée `myaudi-private.md` : jamais dans un patch, une image ou un rapport public. Elle ne suit pas un nouveau clone. Ne pas confondre historique et autorisation.

| Rôle exact | Responsabilité |
| --- | --- |
| architect | Dépendances et plan en lecture seule |
| audi_expert | Variantes véhicule, régions, OAuth et Auth0 |
| backend | Python, asyncio, CLI et FastAPI |
| security | Confidentialité, journaux et commandes |
| tester | Régressions sur simulations |
| reviewer | Diff complet, risques et verdict |
| documentation | Guides, exemples et changelog |
| devops | Images, CI, promotion GitOps, Kubernetes et Argo CD |

Sur demande de délégation, répartir les fichiers sans chevauchement, rappeler les restrictions Audi et travailler par vagues selon les places disponibles. Les rôles ne sont pas un pare-feu.

## Tests locaux sous PowerShell

Utiliser Python 3.12. La [CI](../.github/workflows/ci.yml) prépare les dépendances sans code applicatif, installe le verrou Linux avec hachages puis contraint les outils de développement. Sur Windows, utiliser [requirements-dev.txt](../requirements-dev.txt) pour un environnement dédié déjà préparé ; le verrou de production ne décrit pas tout l’environnement de test.

Avant toute collecte, vérifier l’isolation du processus (sorties interdites, boucle locale seule) ou du conteneur (`--network none`, sans montage privé). Utiliser une copie propre, un HOME temporaire vide, aucune variable réelle, aucun cache partagé et uniquement des simulations. [conftest.py](../tests/conftest.py) neutralise dotenv, les variables AUDI_*, le DNS et les connexions non locales ; ce filet Python ne remplace pas l’isolation externe. Sans preuve, ne pas lancer pytest.

Dans l’environnement isolé activé, depuis la racine :

```powershell
python --version
python -m pip check
python -m pytest tests/test_auth0_session.py tests/test_browser_login.py -q --tb=short
python -m pytest tests/ -q --tb=short
python -m ruff check --no-cache --select E9,F63,F7,F82 audi_connect main.py server.py ha_sensor.py scripts tests
git diff --check
git status --short
```

Adapter les tests ciblés au changement. Pour la couverture CI, inclure audi_connect, main et server (seuil 90 %). Examiner aussi les fichiers non suivis, absents du diff. Distinguer contrôles locaux exécutés, résultats GitHub et vérifications non faites.
