# P1.9 dans VS Code

Ouvrir le dossier du worktree `myaudi-api-p19` sur la branche `migration/codex-dev-prod-p19` (PR #64). Vérifier les changements locaux avant tout rendu. Ne pas réappliquer le stash. Garder les accès SSH et Kubernetes hors du dépôt et du chat.

## Préparation locale uniquement

Depuis PowerShell à la racine du worktree, ces commandes utilisent le venv du dépôt voisin. Elles ne contactent pas Kubernetes.

```powershell
$python = '..\myaudi-api\.venv\Scripts\python.exe'
& $python scripts/prepare_homelab.py
& $python scripts/prepare_homelab.py --check
& $python -m pytest -p no:cacheprovider -W error -q tests/test_homelab.py tests/test_runtime.py tests/test_publication.py
```

Le générateur écrit `build/homelab-p19.yaml`, ignoré par Git. Il affiche le tag local à utiliser. Le suffixe identifie les fichiers sources, pas le digest de l’image construite. Régénérer après modification. Garder le YAML hors du dépôt GitOps.

Le rendu combiné inclut les deux politiques et sert uniquement à la relecture locale. **Ne jamais le soumettre** car chaque étape exige une vérification avant la suivante. Le générateur produit trois lots séparés pour le [namespace](../build/p19-namespace.yaml), [l’isolation et la sonde](../build/p19-isolation.yaml) et le [Job](../build/p19-job.yaml). Ils sont ignorés par Git. Le mode `--check` vérifie les quatre fichiers sans les réécrire. Un écart bloque la suite.

## Option GitHub Actions pour la construction

Après autorisation, utiliser un dépôt privé isolé avec le seul workflow [p19-build-offline.yml](../.github/workflows/p19-build-offline.yml) sur sa branche par défaut. Inclure les sources de construction ci-dessous, `scripts/prepare_homelab.py`, `scripts/validate_image.py` et `tests/smoke_runtime.py`. Ne fournir aucun secret. Le déclenchement est manuel. Le runner peut télécharger les outils, l’image de base et les dépendances. Les deux conteneurs de vérification ont le réseau désactivé.

Télécharger et extraire l’artefact dans un dossier vide sous 24 h. Comparer le tag du résumé à celui du manifeste local régénéré. Comparer le SHA-256 du **tar** à la fois au résumé du run et à la somme fournie. Sous Linux, exécuter `sha256sum -c myaudi-p19.tar.sha256`. Sous PowerShell, utiliser `Get-FileHash .\myaudi-p19.tar -Algorithm SHA256`. En cas d’écart, arrêter. Pour l’étape 2, utiliser `myaudi-p19.tar` à la place de `p19.tar`. Le téléchargement ne donne aucune autorisation de transfert ou d’import.

## Exécution ultérieure après autorisation

Aucune étape distante ci-dessous n’est autorisée par le simple rendu. Aucun appel à Audi, VW, MBB ou CARIAD, même pour diagnostiquer une erreur. Ne jamais utiliser un cache de production. Il faut un accord pour le transfert, l’import, les créations, l’annotation et le nettoyage.

1. **Construire hors cluster.** Sur un moteur Docker/BuildKit Linux existant et isolé, utiliser linux/amd64, le tag exact du rendu et uniquement le contexte autorisé : Dockerfile, .dockerignore, requirements.lock, server.py et les modules Python de premier niveau de audi_connect. Ne pas copier le worktree entier. Transmettre séparément le validateur et la sonde, sans identifiant. Préférer les couches et dépendances en cache ; toute récupération doit rester limitée aux sources nécessaires à la construction. Aucun registre de publication. Exemple : `docker build --platform linux/amd64 -t "$IMAGE" .`, puis `python3 scripts/validate_image.py "$IMAGE"` (deux conteneurs sans réseau, sans démarrage du service), puis `docker save -o p19.tar "$IMAGE"`. Vérifier architecture, utilisateur numérique 1000, HOME=/data, absence de configuration Audi, empreinte de configuration et unique tag dans l’archive.
2. **Importer uniquement sur kame02.** Vérifier l’espace disponible et l’absence du tag dans l’inventaire réel, pas seulement le résumé kubelet. Comparer les SHA-256 avant et après transfert dans un répertoire neuf privé. Avec un administrateur autorisé, utiliser `/snap/k8s/current/bin/ctr --address /run/containerd/containerd.sock --namespace k8s.io images import --platform linux/amd64 p19.tar`. Vérifier la référence, le digest du manifeste et l’identifiant de configuration auprès du runtime ; ne pas confondre ces empreintes avec celle de l’archive. Ne pas modifier les droits du socket, ni ajouter d’utilisateur au groupe root.
3. **Préconditions Kubernetes.** Vérifier contexte, hostname unique kame02, Linux amd64, nœud prêt, marge CPU/mémoire/disque, absence de priorité négative susceptible de préemption et absence de classe par défaut modifiant la priorité. Vérifier la disponibilité de Cilium et des règles de refus, les droits d’inspection et l’absence d’injection automatique. Arrêter si le namespace existe. Créer avec `create` et non `apply`, noter l’UID de chaque objet créé. Namespace seul, puis les deux politiques et la ConfigMap immuable. Vérifier leurs valeurs réelles et l’absence d’autres politiques permissives, de secrets injectés ou de synchronisation GitOps. Vérifier l’admission du Job et de son modèle de Pod par dry-run serveur avant création.
4. **Preuve réseau avant le test.** Ne pas inférer l’isolation de la seule présence des objets. Vérifier la prise en charge effective des politiques dans l’agent Cilium de kame02, la révision appliquée, les deux directions en mode contraignant et non audit. Ne créer le Job que si les préconditions sont établies. Sa première étape est une attente inerte, Python isolé sans import applicatif ni socket. Contrôler le Pod admis : nœud, image locale et identité, commandes, aucune injection, aucun montage supplémentaire, aucun jeton, aucun privilège. Inspecter l’endpoint Cilium de ce Pod, sa politique réalisée et les cartes BPF avec les droits de lecture nécessaires. Confirmer le refus dans les deux sens, y compris vers hôte, autres pods, DNS et extérieur, sans émettre de trafic vers une cible réelle. Vérifier aussi les familles IP actives. En cas de doute, **ne pas approuver**. Ne jamais assouplir les protections.
5. **Déverrouillage ciblé.** Seulement après preuve et accord, poser sur le Pod du Job, pas sur le modèle, l’annotation `p19.local/approved-uid` égale à son propre UID Kubernetes, avec précondition sur sa version et vérification de son propriétaire. Le [verrou](../scripts/lab_gate.py) lit uniquement la projection locale de métadonnées. Prévoir le délai de mise à jour kubelet. Il expire après 480 s ; délai global 600 s, zéro relance. Un autre UID ne passe pas. Refuser toute annotation préexistante. Vérifier les codes de sortie 0 de prepare, save et load, l’identité de l’image dans les trois étapes et l’état final Complete. Consigner seulement les preuves non sensibles. Vérifier l’absence de changement du placement et des compteurs de redémarrage de production par métadonnées uniquement, sans requête applicative.

## Nettoyage après accord

Comparer les UID aux objets créés et vérifier l’absence de ressources étrangères. Supprimer le Job et attendre la disparition de son Pod avant de retirer la ConfigMap et les politiques. Le TTL de 1 800 s peut déjà avoir supprimé le Job. Supprimer le namespace uniquement s’il est celui créé pour ce test et ne contient rien d’étranger. Ne jamais forcer les finalizers. Sur kame02 retirer uniquement le tag créé si le digest correspond toujours et qu’il n’est plus utilisé, puis l’archive identifiée. Nettoyer les seuls artefacts temporaires de construction créés pour cette session. Ni purge générale, ni suppression par préfixe, ni intervention sur le stockage existant.

## Portée

Le Job remplace la commande de démarrage de l’image. Il n’expose aucun service, ne monte ni PVC ni répertoire hôte et ne reçoit ni secret ni jeton de compte Kubernetes. Le réseau est interdit en entrée et en sortie. Un dossier privé est créé dans un volume mémoire neuf. Le test vérifie l’UID 1000 fourni par l’image, HOME=/data, le mode 0700 du dossier, le mode 0600 du fichier et la relecture d’une session fictive. Le fichier habituel des jetons reste inutilisé.

Ce volume disparaît avec le pod. Ce test ne certifie ni les droits du PVC existant ni la persistance après recréation du pod. Pour tester ces propriétés sur OpenEBS, prévoir ultérieurement un PVC jetable distinct dans un environnement autorisé. Aucune migration des données en production n’est prévue.
