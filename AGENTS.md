# Instructions pour Codex

## Protection du compte Audi — accord explicite obligatoire

- Aucun agent ni sous-agent ne doit contacter les services réels Audi, myAudi, VW, MBB ou CARIAD, directement ou indirectement, sans accord explicite préalable de l’utilisateur pour l’opération précise. Même une simple lecture peut consommer le quota et bloquer le compte.
- Cela inclut la connexion, la demande de code et le renouvellement OAuth, la découverte des services, la lecture du statut ou de la position et toute commande au véhicule. Ne déclenche pas non plus ces appels via une API locale, Home Assistant, un watcher, une tâche CI, un déploiement ou un redémarrage de pod.
- Une demande de test, de diagnostic, de lecture seule ou de déploiement ne vaut pas accord pour contacter Audi. Si un appel réel est nécessaire ou si son absence est incertaine, arrête cette étape. Indique à l’utilisateur le but, les appels prévus, leur nombre maximal et le risque pour son compte, puis attends son accord. Ne dépasse jamais la portée autorisée, y compris pour les relances automatiques.
- Pour les tests, utilise uniquement des données et jetons fictifs, des appels simulés et un blocage des connexions sortantes du processus ou du conteneur testé. Vérifie l’isolation avant exécution. Ne monte jamais les volumes, secrets ou caches de production. Transmets ces consignes à chaque sous-agent.

Pour P1.9, consulte [le guide du test isolé](docs/homelab-p19.md). Conserve HOME et le montage sur /data. La préparation se limite au rendu local. Aucun transfert, import d’image ou changement du cluster sans demande explicite. Ne réutilise jamais le stockage ou les identifiants de production pour le test.

Réponds en français, sauf demande contraire. Conserve la langue et le style des fichiers modifiés.
Lis les modules concernés et leurs tests avant de modifier le code. Respecte asyncio, les exceptions métier, les limites de requêtes et la compatibilité des véhicules.

## Développement hors ligne

- Utilise uniquement des données fictives et des appels simulés. Ne démarre pas le serveur, le watcher ou la CLI connectée pendant les tests. Aucune action sur un véhicule ni requête Audi réelle pendant le développement.
- Ne lis, ne modifie et ne publie jamais les fichiers .env privés ni les caches de jetons. Utilise .env.example. Masque identifiants, VIN, coordonnées, clés, S-PIN et jetons dans les sorties.
- Une livraison DEV inclut uniquement la publication DEV normale prévue par la CI. Le nettoyage ciblé après fusion décrit ci-dessous fait partie de la livraison. Toute autre opération Git destructive, publication supplémentaire ou intervention de production nécessite une demande explicite distincte. Préparer une version ne permet pas de la déployer.
- Utilise Python 3.12 comme la CI. Tests locaux uniquement via `python -I -S scripts/offline/run.py target` ou `full` dans le venv du projet (docs/codex.md). Si le contrôle échoue, arrêter sans lancer pytest directement. Pour les changements Python, exécute target puis full. Signale les échecs et les vérifications non exécutées. Voir docs/codex.md pour l'installation.

## Sélection automatique des spécialistes

La session principale choisit les rôles sans demander de liste à l’utilisateur. Pour une question simple ou une retouche isolée, travaille seul. Pour une tâche complexe ou à risque, seule la session principale délègue automatiquement les parties indépendantes aux seuls spécialistes pertinents de `.codex/agents`. Si la délégation est indisponible ou exclue, applique leurs vérifications localement sans prétendre les avoir lancés.

- Contrats transversaux → architect. Formats véhicule, OAuth ou quota → audi_expert. Secrets, autorisations ou commandes physiques → security.
- Code Python → backend. Régression à reproduire → tester. CI ou image → devops. Guides à modifier → documentation. Revue indépendante d’un diff substantiel stabilisé → reviewer.
- Pour Home Assistant, utilise [myaudi-home-assistant](.agents/skills/myaudi-home-assistant/SKILL.md) avant de choisir un rôle. Charge seulement les compétences utiles.
- Commence avec un ou deux spécialistes si nécessaire. Définis pour chacun une question, des chemins distincts, les interdictions Audi/PROD et le résultat attendu. Pas de délégation en cascade. Partage les références et les constats plutôt que les journaux ou fichiers entiers.
- Un seul responsable des tests ciblés par changement. La session principale exécute la suite complète une fois sur le diff final si nécessaire. Réutilise les résultats pour le même état des sources et de l’environnement. Après correction, rejoue les contrôles affectés. La CI reste obligatoire pour les PR.

## Autonomie GitHub

Pour une livraison ou une intervention GitHub, la session principale suit la [procédure GitHub](.agents/skills/myaudi-github/SKILL.md) dans le dossier principal. Enchaîner les étapes autorisées sans demander de feu vert intermédiaire. Corriger les erreurs vérifiables et rendre compte du résultat avec les preuves utiles. Poser une question uniquement si un choix indispensable reste ambigu, si un accès manque ou si l’action dépasse le mandat.

- Une demande de lecture ou de préparation locale reste dans cette limite.
- Pour une modification à soumettre, mener le travail jusqu’à la PR et au suivi CI. Une PR seule reste ouverte.
- « Livre en DEV » inclut la PR, la revue, la correction des échecs, la fusion squash sous protections et le contrôle de la publication DEV. Une restriction explicite comme « sans fusion » reste prioritaire.
- Après chaque fusion autorisée dans main, la session principale applique automatiquement la section « Nettoyage après fusion » de myaudi-github, sans nouvelle confirmation. Revenir sur main à jour et retirer uniquement la branche temporaire de la PR fusionnée après vérification. Préserver toute branche modifiée, partagée, protégée ou ambiguë et signaler la raison.
- La session principale coordonne Git et GitHub. Les spécialistes exécutent leurs tâches et restituent leurs constats. Aucun contournement des règles GitHub, aucune action PROD ou Audi implicite.

## Reprise dans VS Code

Voir aussi [l’index technique](docs/README.md) pour les contrats REST et CLI, les tests et l’observabilité, et [la configuration fictive](.env.example).

1. Pour une reprise de contexte, consulter les sections utiles de [l’état du projet](docs/project-status.md) et du [guide Codex](docs/codex.md). Vérifier le dossier, la branche, les changements non suivis, les worktrees et les stashes avant d’écrire. Ne rien nettoyer, écraser ou réaligner implicitement. Privilégier une branche dans le dossier principal. Si main diverge, vérifier la référence distante et préserver le travail local. Ne créer un clone ou worktree supplémentaire que sur demande explicite.
2. Séparer preuves du dépôt, état GitOps souhaité et observations d’exploitation datées. Les notes privées facultatives se trouvent dans le répertoire commun Git, hors des fichiers suivis (voir le guide). Ne jamais y copier de secrets.
3. Distinguer accord Git, accord de déploiement et autorisation Audi. Ne jamais réutiliser un accord d’une autre session. Auth0, callback, device code, relances et actualisations Home Assistant sont concernés. Ne pas déclencher de rafraîchissement forcé, même pour diagnostiquer.

## Invariants applicatifs

- [Architecture](docs/architecture.md) : FastAPI et CLI partagent le client asynchrone. Conserver les variantes CARIAD et MBB. Pas de répétition automatique d’un déverrouillage ou d’un démarrage, ni de renvoi après confirmation ambiguë. Un voyant indisponible ne signifie pas zéro ; aucune requête dédiée.
- [Session](docs/auth-lifecycle.md) : le navigateur Auth0 est réservé au login CLI explicite. En mode serveur AUDI_AUTH0_ONLY=1, restaurer uniquement la session provisionnée. Aucun repli interactif. Ne jamais remplacer une rotation par un ancien jeton.
- [Diagnostic](docs/runbook.md) : privilégier les preuves déjà collectées et expurgées. Le TTL de télémétrie ne détermine pas la durée de session. Les limites REST ne protègent pas à elles seules le quota amont.
- [Livraison](docs/deployment.md) et [retour arrière](docs/rollback.md) : un processus, une réplique, Recreate, stockage privé persistant. Jamais de latest, de modification directe du cluster, de suppression ou recréation du PVC. Une fusion GitOps peut provoquer immédiatement une connexion.
