# myaudi-api avec Codex

Ouvre la racine du dépôt dans VS Code, puis démarre une nouvelle session avec Codex et ton compte ChatGPT. Pour travailler sur les fichiers locaux, sélectionne la branche courante. Une nouvelle copie de travail Git ne contiendra les fichiers de configuration qu'après leur commit sur la branche de départ.

## Travail autonome

Indiquer le résultat voulu dès le départ. La [procédure GitHub](../.agents/skills/myaudi-github/SKILL.md) permet à la session principale de traiter les contrôles et les corrections sans attendre une réponse à chaque étape. Les agents agissent pendant la session. Cette configuration ne crée pas de service de surveillance.

| Demande | Point d’arrêt |
| --- | --- |
| « Analyse les erreurs de CI en lecture seule » | Diagnostic sans modification |
| « Corrige et teste localement » | Changements locaux et tests hors ligne |
| « Corrige et ouvre une PR » | PR ouverte, contrôles vérifiés |
| « Corrige et livre en DEV » | Fusion protégée et vérification du pipeline DEV si tous les contrôles passent |

Après fusion, GitHub supprime automatiquement la branche source éligible. Pendant une livraison, la session principale revient sur main en avance rapide et retire la branche locale temporaire selon les [contrôles de nettoyage](../.agents/skills/myaudi-github/SKILL.md#nettoyage-après-fusion). Une fusion effectuée ailleurs ne lance aucun processus sur le PC. En présence de travail local ou d’un doute sur le commit intégré, la session conserve la branche et explique pourquoi.

L’accès au compte Audi et les opérations de production restent des décisions séparées.

## Sélection des rôles

La session principale applique [les règles de sélection](../AGENTS.md#sélection-automatique-des-spécialistes) selon le risque et les tâches indépendantes. Les huit [profils](../.codex/agents) partagent les consignes du dépôt. Les restrictions de rôle restent des instructions. Les permissions effectives dépendent de la session.

| Demande | Répartition possible |
| --- | --- |
| Corriger une faute dans le README | Session principale seule |
| Expliquer un modèle Home Assistant | Compétence Home Assistant, analyse locale |
| Corriger les voyants dans plusieurs formats Audi | audi_expert pour les variantes, tester pour le cas simulé, session principale pour le code |
| Examiner une modification OAuth sensible | security et audi_expert en lecture seule, synthèse par la session principale |
| Diagnostiquer un échec Docker | devops si une analyse séparée est utile |

La session principale conserve Git et GitHub, vérifie le diff et mutualise les tests. Les spécialistes communiquent les chemins, les résultats et les risques, sans recopier les sources.

## Procédures à invoquer dans le chat

| Exemple | Résultat attendu |
| --- | --- |
| `$myaudi-home-assistant` | Capteurs et voyants sur données fictives sans connexion |
| `$myaudi-github` | Développement, PR, vérification CI et livraison DEV selon la demande |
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
| reviewer | Diff complet, risques et corrections |
| documentation | Guides, exemples et changelog |
| devops | Images, CI, promotion GitOps, Kubernetes et Argo CD |

Lors de la délégation automatique ou demandée, répartir les fichiers sans chevauchement, rappeler les restrictions Audi et travailler par vagues selon les places disponibles. Les rôles ne sont pas un pare-feu.

## Tests locaux sous PowerShell

Utiliser Python 3.12. La [CI](../.github/workflows/ci.yml) prépare les dépendances sans code applicatif, installe le verrou Linux avec hachages puis contraint les outils de développement. Sur Windows, utiliser [requirements-dev.txt](../requirements-dev.txt) pour un environnement dédié déjà préparé ; le verrou de production ne décrit pas tout l’environnement de test.

Utiliser le dossier principal et son propre `.venv`. Changer de branche dans ce dossier pour les PR. Depuis la racine, après activation du venv, exécuter le [lanceur](../scripts/offline/run.py) avec des simulations et des jetons fictifs uniquement.

```powershell
python -I -S scripts/offline/run.py check
python -I -S scripts/offline/run.py target tests/test_vehicle.py
python -I -S scripts/offline/run.py full
```

- `check` vérifie le blocage Python dans le processus de contrôle et un enfant. Chaque exécution répète ces contrôles avant la collecte. En cas d’échec, arrêter et signaler le problème. Ne pas contourner le lanceur.
- `target` accepte les fichiers `tests/test_*.py` et leurs classes ou fonctions séparées par `::`. Sans cible, il vérifie Auth0, le navigateur simulé, la publication, le runtime et le laboratoire. Aucune option pytest libre.
- `full` mesure la couverture de audi_connect, main et server avec un seuil de 90 %. Les sorties sont limitées aux résultats, aux lignes manquantes et aux noms des tests en échec.
- Dans VS Code, configurer les tâches locales de type `process` avec `${workspaceFolder}/.venv/Scripts/python.exe` et les arguments `["-I", "-S", "${workspaceFolder}/scripts/offline/run.py", "full"]` ou remplacer `full` par `target`. Désactiver la découverte automatique des tests.

Le lanceur copie les sources nécessaires dans un répertoire temporaire, utilise un HOME vide, désactive dotenv et le chargement automatique des extensions pytest. Le [processus de test](../scripts/offline/worker.py) applique les contrôles avant les imports du projet, y compris pour les deux scénarios autorisés en sous-processus. La paire de sockets locale nécessaire à asyncio reste disponible.

Ces contrôles Python protègent contre les accès accidentels de code de confiance. Ils ne constituent pas un pare-feu, notamment pour le code natif. Pour du code non vérifié, se limiter à la revue statique ou utiliser un environnement isolé au niveau système sans secrets ni volumes privés. La CI conserve son conteneur avec `--network none`.
