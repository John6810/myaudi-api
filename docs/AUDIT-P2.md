# Audit de clôture des P2 — myAudi

Revue indépendante : architecture, sécurité et relecture du code, sur la branche locale après les huit P2. Le correctif de cache issu de la revue a été relu séparément. Références : [audit initial](AUDIT.md) et [feuille de route](../ROADMAP.md). Les constats ci-dessous sont des risques identifiés dans le code, pas des incidents observés sur un véhicule.

## Comparaison hors ligne

Python 3.12.10, Windows. Couverture des lignes de `audi_connect`, `server` et `main` ; le capteur est mesuré séparément pour garder la série comparable.

| Étape | Tests réussis | Couverture |
|---|---:|---:|
| Initiale | 270 | 68,84 % |
| P0 | 384 | 75,02 % |
| P1.1–P1.2 et concurrence | 415 | 77,67 % |
| P1.3–P1.8 | 541 | non mesurée séparément |
| Avant isolation de P1.9 | 554 | 87,72 % |
| P2, nettoyage Ruff et correction après revue, sans P1.9 | 605 | 91,12 % (2 216 / 2 432) |

Gain depuis le début : 335 tests et 22,28 points. Les 13 tests supplémentaires de P1.9 ne sont pas perdus : la réintégration temporaire dans une copie indépendante passe **618 tests** avec `-W error` ; sur ce périmètre étendu à `ha_sensor`, couverture de 91,20 % (capteur seul : 97,06 %). Les deux suites n'ont pas été additionnées.

Commande de référence :

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -q --tb=short -W error --cov=audi_connect --cov=server --cov=main --cov-precision=2 --cov-report=term-missing
```

Ruff : 181 → 15 diagnostics sur le code applicatif. Les 15 restants sont des captures larges d’exceptions (`BLE001`) aux frontières des services, de la surveillance et des sorties utilisateur. Les restreindre nécessite de vérifier les exceptions métier et réseau pour ne pas supprimer la dégradation partielle. Les tests ont encore 28 diagnostics distincts (imports, variables et simplifications). Le contrôle des erreurs critiques et `pip check` passent.

## Performances et compatibilité

- À froid : une lecture GPS au lieu de quatre, deux pour le résumé, la surveillance et Home Assistant, quatre pour le tableau complet. Les confirmations REST gardent le tableau complet ; la CLI ne relit que le statut.
- À quatre cycles par heure et par véhicule : watcher REST **32 → 16 → 8** lectures théoriques. Hors connexion, découverte, commandes et reprises. Ce n’est ni une mesure réseau ni une garantie de respect d’un quota global ; les clients CLI, REST et HA ne partagent pas de limiteur amont.
- Les domaines non modifiés restent disponibles pendant une lecture de trajets, même en cas d’annulation ou de panne. Les invalidations restent prioritaires. Le dernier trajet est sélectionné en temps linéaire.
- Les champs historiques REST sont conservés. Une fermeture inconnue n'est pas une preuve de verrouillage ; le capteur HA renvoie une valeur nulle si nécessaire. Voir les [contrats](api-reference.md).

## Risques à traiter en priorité

| Priorité | Constat et impact | Validation proposée |
|---|---|---|
| Haute | [Transport](../audi_connect/api.py) et [invalidation REST](../server.py) : une commande acceptée avec réponse 202 vide, 204 ou corps tronqué peut être présentée comme un échec en conservant le cache précédent. | Simuler les trois réponses, vérifier absence de rejeu, invalidation de la cible et distinction entre envoi et confirmation. |
| Haute | [Résumé historique](../audi_connect/vehicle.py) et [contrôle nocturne](../server.py) : sans données d’accès, le libellé historique peut indiquer un verrouillage et masquer une alerte. | Garder la compatibilité des champs, mais faire reposer les décisions sur les états explicites. Tester un statut ne contenant que l’autonomie. |
| Haute | [Surveillance CLI](../main.py) : la boucle ne renouvelle pas explicitement sa session. Des erreurs absorbées peuvent produire un état trompeur. | Simuler une expiration suivie d’une panne et d’une reprise, conserver le dernier état fiable, éviter les notifications erronées. |
| Haute | [Sonde publique](../server.py) : la réponse de santé inclut des identifiants et noms de véhicules. | Restreindre l’exposition réseau ; préparer une réponse publique minimale avec test sur flotte non vide et vérifier les consommateurs existants. |
| Haute | [Publication](../.github/workflows/build.yml) : sur la branche principale, le lancement manuel reste possible hors branche autorisée tant que P1.9 est isolé. | Ne pas promouvoir avant validation de P1.9. Tester le conteneur sous UID 1000, sa persistance et le mode 0600. |
| Moyenne | [Commandes MBB](../audi_connect/actions.py) : une découverte en échec puis réussie peut changer la région entre le défi et l’envoi. | Simuler le basculement et vérifier une région stable pour la transaction entière. |
| Moyenne | [Confidentialité](../server.py) : approbation UE dans les journaux opérateur et texte brut de certaines erreurs REST authentifiées. | Réserver les invites aux opérateurs et tester les erreurs avec marqueurs fictifs. |
| Moyenne | Le verrou global des lectures à froid peut retarder un véhicule indépendant. | Mesurer avec deux véhicules simulés, dont un lent, avant toute augmentation du parallélisme. |

## Limites de validation

Les 34 distributions Linux verrouillées ont été téléchargées et vérifiées par empreinte. Le [workflow PR](../.github/workflows/image-check.yml) prévoit une construction sans publication et un import sans réseau. Aucun moteur Linux local : ni construction effective, ni exécution sous UID 1000, ni vérification POSIX réelle. L’image de base reste flottante. P1.9 est conservé séparément dans le stash local `473781a` ; aucune modification correspondante n’a été publiée. Aucun accès réel à Audi, commande véhicule, déploiement ou push.
