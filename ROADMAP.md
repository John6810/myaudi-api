# Feuille de route myAudi

[Audit historique](docs/AUDIT.md) · Cocher après validation des critères hors ligne. Les tests utilisent uniquement des simulations et des données fictives.

## P0 — Critique

- [x] **P0.1 — Ciblage CLI.** Sur six commandes, zéro envoi et erreur si cible ambiguë ou inconnue ; un seul envoi si véhicule unique, cible explicite ou défaut valide. Lectures multi-véhicules conservées.
- [x] **P0.2 — Répétition des commandes.** Simuler un timeout après émission : un seul POST non idempotent, au plus trois tentatives idempotentes ; aucun rejeu sur 403, 429 ou annulation. Vérifier les GET. Les envois REST opposés sont sérialisés par véhicule et domaine pendant les reprises, sans bloquer la confirmation ou les autres véhicules (6 cas de concurrence).
- [x] **P0.3 — Confirmation sans preuve.** Sur les six actions, confirmer uniquement une observation fraîche et concordante ; distinguer état contraire, absent, périmé et panne. Aucune confirmation positive par défaut.

Validation Windows hors ligne (Python 3.12.10) : 270 tests avant, 384 après. Couverture des lignes sur `audi_connect`, `server` et `main` : 68,84 % → 75,02 %. Les données de chauffage et de climatisation sont vérifiées séparément. Sans télémétrie exploitable, la commande reste non confirmée.

Suivi des avertissements de test : le mock de résolution régionale respecte les méthodes synchrones et asynchrones du client (5 tests avec avertissements bloquants). Starlette utilise désormais httpx2 en local et dans les dépendances de test CI ; 24 tests REST et régionaux passent avec `-W error`.

## P1 — Priorité élevée

- [x] **P1.1 — Double lecture du watcher.** Compter une actualisation par véhicule et cycle REST ou CLI, y compris avec une lecture concurrente. Test de comptage : 1 statut, 1 position et 2 trajets par cycle, contre 8 lectures au total auparavant côté REST.
- [x] **P1.2 — Fraîcheur du cache.** Horloge simulée : invalider après succès et reconnexion ; un échec partiel ne rajeunit pas les données en échec. TTL monotone par véhicule, reprise après 15 min sur échec du statut et mutualisation des lectures concurrentes. Une confirmation ne recharge que sa cible. Une réponse perdue ou une annulation invalide aussi la cible, y compris si la session a changé. Une invalidation en file n’est pas assimilée à une lecture terminée.

  En cas de panne partielle, les réponses de flotte conservent les véhicules disponibles et listent les autres dans `unavailable`. Sans résultat utilisable, la lecture renvoie 503. Une position valide reste accessible même si le statut échoue. Une cible en cache n’attend pas une mise à jour sans rapport.

  Validation Windows hors ligne : 384 → 415 tests réussis, dont 31 nouveaux cas (6 concurrence, 2 surveillance, 23 cache), aucun avertissement avec `-W error`. Couverture sur le même périmètre : 75,02 % → 77,67 % ; serveur : 69,48 % → 81,21 %. À 4 cycles/h, le watcher REST passe de 32 à 16 lectures théoriques par véhicule et par heure, hors authentification, découverte régionale, commandes et reprises.

- [x] **P1.3 — Position indisponible.** Simuler absence normale, 401, 503 et timeout jusqu’au résumé ; seules les absences attendues indiquent un déplacement. 404 seul assimilé à un déplacement ; sans lecture ou en panne, position inconnue. 424 tests validés avec `-W error`.
- [x] **P1.4 — Session OAuth.** Conserver le cache fictif sur timeout, 429 et 503 ; le supprimer sur révocation explicite. Seul un rejet explicite du renouvellement relance la connexion. 464 tests validés avec `-W error`.
- [x] **P1.5 — Confidentialité et webhooks.** Vérifier les logs formatés, la signature sur les octets transmis, le mode sans secret et zéro transfert sur 307/308. Redirections désactivées et diagnostics minimisés. 490 tests validés avec `-W error`.
- [x] **P1.6 — Région MBB.** Deux lectures concurrentes partagent une découverte ; après échec, un nouvel essai peut remplacer le repli. Découverte mutualisée par véhicule, y compris si un lecteur annule. 498 tests validés avec `-W error`.
- [x] **P1.7 — Réponses partielles.** Avec sections et statuts nuls, préserver les mesures valides et laisser les autres inconnues. Mesures partielles préservées, accès structuré inconnu sans confirmation, trajets sélectionnés en temps linéaire. 522 tests validés avec `-W error`.
- [x] **P1.8 — Home Assistant.** Inverser la flotte simulée ; respecter le véhicule configuré et ne pas annoncer un verrouillage si coffre déverrouillé ou état inconnu. Sélection configurée, sortie JSON seule et états à trois valeurs, doublons compris. 541 tests validés avec `-W error`.
- [ ] **P1.9 — Docker et publication.** Tester l’import et la persistance fictive sous l’UID de production ; aucune promotion hors branche autorisée, une seule réplique.

  Migration DEV/PROD (PR #64) : contrôles Python hors réseau, audit du verrou et image sans publication sur PR. Candidat DEV réservé aux pushes sur main avec activation explicite ; proposition GitOps séparée sur approbation manuelle. Publication DEV et promotion PROD désactivées. [Contrôles obligatoires proposés](docs/dependabot-pr64.md) à confirmer sur GitHub. Validation Linux de la nouvelle image, isolation effective et vérification du stockage toujours requises. [Procédure et limites](docs/homelab-p19.md).

## P2 — Améliorations

- [x] **P2.1 — Lectures sélectives.** Compter les appels selon le besoin : position seule, résumé sans trajets, statut complet ; limiter les refus répétés par véhicule. Lectures à froid : GPS 1, résumé 2, tableau complet 4. Refus 403 limité par véhicule et type pendant 24 h. 544 tests validés avec `-W error`. Après revue finale, une panne ou annulation des trajets préserve le résumé ; le test concurrent couvre aussi l’invalidation pendant la panne (605 tests).
- [x] **P2.2 — Persistance atomique.** Dans un répertoire temporaire, vérifier les permissions initiales et la survie du cache précédent après échec. Fichier temporaire privé voisin, synchronisation et remplacement atomique ; contrôle du mode POSIX prévu sous Linux. 548 tests validés avec `-W error`.
- [x] **P2.3 — Expiration OAuth.** Aucun appel après expiration pendant l’attente, même après slow_down. Échéance monotone avant notification, attente bornée et interrogation sans rejeu. 555 tests validés avec `-W error`.
- [x] **P2.4 — Température décimale.** Tester 21,5 °C sur les deux formats : transmettre la précision supportée ou refuser explicitement. CARIAD conserve les décimales ; MBB rejette une précision supérieure au dixième avant envoi. 565 tests validés avec `-W error`.
- [x] **P2.5 — Validation de l’image.** Construire sans publication sur PR, vérifier l’import hors ligne et la reproductibilité des dépendances. Workflow PR en lecture seule et sans publication, 34 paquets Linux vérifiés par empreinte. Import Windows hors réseau validé ; exécution effective du conteneur à confirmer en CI. 567 tests validés avec `-W error`.
- [x] **P2.6 — Arrêt asynchrone.** Simuler un arrêt en cours de connexion et de surveillance ; aucune tâche restante ni accès après fermeture. Connexion, surveillance et dernière découverte MBB annulées et attendues avant fermeture. 572 tests validés avec `-W error`.
- [x] **P2.7 — Documentation.** Vérifier injection de configuration, approbation EU, cache disque de 30 jours, invalidation et sémantique des confirmations contre le code. Exemples REST vérifiés en mémoire, parcours régionaux simulés et garanties de cache précisées. 584 tests validés avec `-W error`.
- [x] **P2.8 — Coordonnées nulles au sens numérique.** Accepter chaque coordonnée à zéro dans les sorties position, résumé et dernier stationnement ; distinguer les valeurs absentes. Zéro accepté sur les deux axes ; aucun lien pour une paire incomplète. 599 tests validés avec `-W error`.
