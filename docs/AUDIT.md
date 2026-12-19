# Audit de référence — myAudi API

19 décembre 2026 · base Git `afd531e` · état antérieur aux corrections. Pour le suivi, voir la [feuille de route](../ROADMAP.md).

Revue statique hors ligne par huit spécialistes : architecture (concurrence et cache), backend (HTTP), expertise Audi (CARIAD/MBB), tests, sécurité, revue indépendante, DevOps et documentation. Aucun accès Audi, aucune commande réelle. Les références de lignes sont celles de la base auditée.

La séparation des responsabilités, l’indexation des données, les lectures asynchrones, la protection REST par clé et les tests simulés constituent de bonnes bases. Priorité aux commandes physiques avant toute extension fonctionnelle. Pas de réécriture nécessaire.

## 20 constats

- **P0.1 — Ciblage CLI.** Sans cible, la boucle peut déverrouiller toute la flotte ; une cible inconnue ne produit aucune erreur. [main.py:73](../main.py)
- **P0.2 — Répétition des commandes.** Le transport rejoue les POST : jusqu’à 3 tentatives pour un démarrage ou déverrouillage, 9 pour une action idempotente avec reprises métier. [audi_connect/api.py:39](../audi_connect/api.py)
- **P0.3 — Confirmation sans preuve.** Climatisation et chauffage peuvent être confirmés sans comparaison. Une absence de données ou un ancien état peut faire croire au verrouillage. [server.py:795](../server.py)
- **P1.1 — Double lecture du watcher.** Le serveur actualise la flotte, puis le watcher partagé recommence hors verrou. [server.py:440](../server.py)
- **P1.2 — Fraîcheur du cache.** Une action sans confirmation ou une reconnexion peut laisser un cache valide ; une panne peut renouveler le TTL de quatre heures. [server.py:295](../server.py)
- **P1.3 — Position indisponible.** Toute erreur est traduite en absence de position, interprétée comme un déplacement. [audi_connect/client.py:102](../audi_connect/client.py)
- **P1.4 — Session OAuth.** Une panne transitoire au renouvellement peut supprimer la session et imposer une approbation européenne. [audi_connect/auth.py:183](../audi_connect/auth.py)
- **P1.5 — Confidentialité et webhooks.** Les journaux peuvent exposer URL, véhicule et positions ; une redirection peut transférer le corps signé. [server.py:411](../server.py)
- **P1.6 — Région MBB.** La région de repli est publiée avant la fin de la découverte et peut rester en cache après une panne. [audi_connect/endpoints.py:64](../audi_connect/endpoints.py)
- **P1.7 — Réponses partielles.** Un objet intermédiaire ou un statut de porte nul peut interrompre le parsing complet. [audi_connect/models.py:134](../audi_connect/models.py)
- **P1.8 — Home Assistant.** Le capteur prend le premier véhicule et peut annoncer un verrouillage sans information sur le coffre. [ha_sensor.py:33](../ha_sensor.py)
- **P1.9 — Docker et publication.** L’UID numérique risque de ne pas disposer de stockage privé persistant. Un lancement manuel hors branche principale peut promouvoir une image. [.github/workflows/build.yml:36](../.github/workflows/build.yml)
- **P2.1 — Lectures sélectives.** Même une position peut charger deux historiques inutiles, parfois refusés sur les véhicules électriques. [audi_connect/vehicle.py:65](../audi_connect/vehicle.py)
- **P2.2 — Persistance atomique.** Le cache est tronqué avant écriture et ses permissions POSIX ne sont resserrées qu’après coup. [audi_connect/token_store.py:47](../audi_connect/token_store.py)
- **P2.3 — Expiration OAuth.** Le délai est contrôlé avant l’attente, pas juste avant le prochain appel. [audi_connect/oauth.py:425](../audi_connect/oauth.py)
- **P2.4 — Température décimale.** La voie CARIAD tronque les fractions, contrairement à MBB. [audi_connect/actions.py:85](../audi_connect/actions.py)
- **P2.5 — Validation de l’image.** Les PR ne construisent pas l’image et les dépendances ne sont pas verrouillées. [.github/workflows/build.yml:28](../.github/workflows/build.yml)
- **P2.6 — Arrêt asynchrone.** Les tâches sont annulées sans attendre leur terminaison avant fermeture de session. [server.py:480](../server.py)
- **P2.7 — Documentation.** Les exemples REST, la durée de conservation OAuth, le parcours européen et les garanties de confirmation divergent du code. [README.md:133](../README.md)
- **P2.8 — Coordonnées nulles au sens numérique.** Une latitude ou longitude égale à zéro peut être rejetée comme absente. [server.py:679](../server.py)

## Budget de requêtes

Une actualisation lance statut, position et deux trajets. Le [watcher partagé](../audi_connect/watcher.py) refait ces lectures après celles du serveur. À quatre cycles par heure et par véhicule :

| Scénario | Lectures | Dont statut |
|---|---:|---:|
| Première lecture à froid | 4 | 1 |
| Lecture supplémentaire à chaud | 0 | 0 |
| Sans watcher, demandes régulières, moyenne horaire sur 4 h | 1 | 0,25 |
| Watcher REST initial par heure | 32 | 8 |
| Sans doublon par heure | 16 | 4 |
| Statut et position seuls par heure | 8 | 4 |

Gains théoriques de 50 % puis 75 % par rapport à l’initial, hors authentification, actions, découverte régionale et retries. Les ~6 requêtes/h sont une estimation du projet, pas un quota officiel commun à tous les endpoints. Le TTL de 4 h, le minimum de 15 min, le renouvellement à 45 min et les limites entrantes de 30 lectures et 5 actions/min ne garantissent pas le budget amont.

## Validation et plan proposés lors de l’audit

254 fonctions dans 19 fichiers par comptage statique, sans exécution pytest, mesure de couverture, benchmark ni construction Docker à cette date. Les tests isolés ne suffisent pas à vérifier les interactions transport/métier. Estimation de 77 scénarios supplémentaires : CLI 6, transport 8, confirmations 18, états de sécurité 6, cache 8, watcher 5, OAuth 7, webhooks 6, compatibilité 6, Home Assistant 4, Docker 3.

Objectifs indicatifs, non mesurés : 95 % sur les commandes, 90 % sur authentification, cache, watcher, REST et modèles, 85 % globalement. Charge initiale estimée : commandes 2–3 jours, lectures et cache 2–3, OAuth et confidentialité 2–3, compatibilité et capteur 1–2, Docker et CI 1–2, documentation et finitions 1–2, soit 9–15 jours.
