---
name: myaudi-security-check
description: Vérifier la protection des données et des commandes dans un changement myAudi.
---

Respecte AGENTS.md. Utilise uniquement des simulations locales et masque toute donnée personnelle.

Examine le diff et les tests en lecture seule. Vérifie require_api_key, les refus 401/503, les exceptions publiques, le masquage des logs, les permissions du cache de jetons, les signatures webhook et la protection du S-PIN. Contrôle les limites et les tentatives répétées des actions physiques. Rapporte les écarts avec fichier, ligne, impact et test proposé.
