---
name: myaudi-home-assistant
description: Diagnostiquer hors ligne l’intégration Home Assistant de myAudi, les capteurs command_line ou REST, les attributs JSON, les voyants et les modèles YAML/Jinja associés. Utiliser pour les demandes HA liées au véhicule.
---

Respecte AGENTS.md. Travaille sur le code local, les exemples expurgés et des données fictives. Ne lance jamais ha_sensor.py directement, il se connecte au véhicule via les services Audi. Aucun appel réseau, serveur, watcher, webhook, actualisation HA ou accès à une instance réelle. Ne lis ni .env privé, ni secrets, ni caches. Masque VIN et coordonnées.

## Identifier la source

- Capteur `command_line` → lire `ha_sensor.py` et les tests `tests/test_ha_access.py` et `tests/test_ha_selection.py`. Le JSON est plat. Vérifier la sélection unique par AUDI_DEFAULT_VIN si configuré, le premier véhicule sinon, la flotte vide sans cible (`{}`), le JSON d’erreur générique et le code de sortie 1 en cas d’échec. Préserver les valeurs inconnues de doors_locked et windows_closed. Vérifier les quatre champs plats `warning_lights_available`, `warning_lights_count`, `warning_lights_items` et `warning_lights_captured_at` selon le tableau ci-dessous. Réutiliser le statut existant sans nouvel appel.
- Capteur REST → consulter `docs/api-reference.md`, `server.py` et `tests/test_warning_lights.py`. Sur une réponse fictive de /status, sélectionner le bon élément de `vehicles` avant de lire `warning_lights`. Réutiliser le relevé existant. Ne pas ajouter de requête par voyant, raccourcir le cache ou forcer le rafraîchissement.
- Si la source manque, distinguer les deux possibilités. Demander uniquement un extrait expurgé du modèle ou un exemple fictif si indispensable.

## Vérifier l’interprétation

Comparer le chemin JSON du modèle au contrat et distinguer l’horodatage de capture de l’heure de lecture. Dans un modèle YAML/Jinja, traiter séparément disponibilité et valeur. Ne pas transformer une absence en zéro ou en état sûr.

| Donnée simulée | Résultat attendu |
| --- | --- |
| available vrai, count 1 | Un voyant, seulement les champs publics de items |
| available vrai, count 0 | Aucun voyant signalé dans ce relevé |
| available faux, count null ou rapport absent | Indisponible, aucune conclusion sur le véhicule |
| Champ booléen null | Inconnu, distinct de faux |

Pour une vérification demandée, coordonner une seule exécution ciblée dans le venv du projet. Si l’isolation échoue, rester en analyse statique.

```powershell
python -I -S scripts/offline/run.py target tests/test_ha_access.py tests/test_ha_selection.py tests/test_warning_lights.py
```

Rapporter la source, le champ, le comportement vérifié et les limites. Ces tests vérifient le contrat Python sur simulations. Ils ne valident ni le rendu réel de Home Assistant ni la fraîcheur des données du véhicule.
