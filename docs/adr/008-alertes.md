# ADR-008 — Alertes et notifications

- **État :** EP-8 livré; seuils et horaires décidés. Pour la démo gratuite, les alertes restent in-app et aucun transport e-mail n’est activé. Restent à configurer ou implémenter : calendrier, édition Admin des seuils et archivage
- **Date :** 2026-11-26
- **Source métier :** `Documentation/PEDAGO_PILOT_Cahier_des_charges_v2_1.md`, §§9.3, 12, 13, 14, 19 et 20; RG-30 à RG-47 applicables

## Contexte

EP-6 a livré des alertes in-app idempotentes pour le volume atteint, le dépassement, la fin signalée et la réouverture. `GET /api/v1/alertes` et `PATCH /api/v1/alertes/{id}/lue` filtrent déjà par destinataire. EP-8 complète les déclencheurs du §9.3 et les tâches d'évaluation périodique.

## Décisions d'architecture

- Les changements d'état immédiats sont notifiés dans la transaction du service métier qui les produit. La création d'une alerte est idempotente et sa clé décrit type, événement source et destinataire. Les tâches périodiques utilisent une clé stable par événement/seuil afin que deux exécutions ne créent pas deux notifications identiques.
- Une alerte in-app garde un destinataire unique. Son sujet métier est une référence FK explicite; la notification de « semaine sans programmation » se rattache à la classe. Aucun identifiant choisi par l'utilisateur ou par un modèle IA ne détermine l'accès aux données.
- Le payload ne contient que des résumés nécessaires et des compteurs/minutes. Il exclut les observations, motifs, contenu d'import, adresse e-mail, nom et autres données utilisateur.
- Les e-mails sont des livraisons d'outbox distinctes mais rattachées à l'alerte. L'envoi s'exécute après validation de la transaction métier par Celery. Aucun e-mail n'est envoyé dans la transaction. L'adresse est lue depuis le compte destinataire au moment de la livraison; elle n'est pas recopiée dans l'outbox.
- L'email backend est configurable avec les paramètres Django. La livraison reste désactivée par défaut jusqu'à la configuration du transport; aucun fournisseur ou serveur SMTP n'est présumé. Les messages restent génériques et ne recopient pas de données de séance/import.
- Celery Beat évalue les échéances périodiques dans `Africa/Abidjan`; les horodatages persistés restent en UTC. Les nombres de semaine ne sont jamais déduits d'ISO. La détection de semaine sans programmation utilise les dates explicites du calendrier et de programmation lorsqu'elles existent; aucune alerte n'est émise si le calendrier de référence manque.
- **EP8-Q1 est décidée :** le rappel de fin de journée part à 18 h, heure d’Abidjan, seulement les jours où la classe a des séances officielles et si aucune déclaration n’a été faite ce jour-là.

## Déclencheurs EP-8

Les notifications sont produites aux transitions import `NEEDS_REVIEW`/`BLOCKED`, à la création officielle d'une semaine et à la soumission d'une version `A_VALIDER`; à la demande de rectification; au marqueur « fin » d'une occurrence officielle; et, par tâche périodique, pour les séances échues sans déclaration (>48 h), les séances du jour en attente, les reports sans rattrapage (>7 jours), les modules répondant aux critères de surveillance du §9.1 et les classes sans programmation officielle à l'échéance prévue. Les destinataires et canaux suivent le tableau §9.3.

## Actions restantes avant le pilote

- Implémenter l’API Admin auditée pour modifier les seuils D4; seul l’Admin y aura accès.
- Faire saisir par l’Admin le calendrier et les jours fériés avant la recette. Sans ces valeurs, les contrôles dépendants du calendrier restent indisponibles et ne génèrent pas de faux signal.
- Mettre en œuvre l’archivage après trois mois et les droits d’accès décidés via D8/EP2-Q7; aucune purge n’est permise.
- Les e-mails restent hors de la démo gratuite. Un transport, expéditeur et politique de relance ne seront configurés que si un besoin de livraison e-mail est retenu pour un environnement ultérieur.

## Résultat de livraison EP-8

- Les alertes immédiates du §9.3 sont raccordées aux transactions import, programmation, suivi et progression. Celery Beat évalue les retards, reports, modules à surveiller et semaines sans programmation à partir des dates et calendriers explicites. Les clés stables rendent les relances périodiques idempotentes.
- Le schéma PostgreSQL protège les sujets/types et les payloads JSON minimisés; le numéro de semaine est limité à un entier de 1 à 53 côté service et en base. L'outbox email est persistée, envoyée après commit et désactivée tant que SMTP n'est pas configuré.
- **Tests :** 31 cas ciblés EP-8 passent, dont accès croisé, retries et contrainte DB; couverture `alerts.services` 97 %, `alerts.domain` 100 %. La suite complète passe avec 460 tests et une couverture globale de 91,07 %. Ruff, mypy sur 113 sources, Bandit, pip-audit, contrôles Django, migrations PostgreSQL vierges, seed idempotent et snapshot OpenAPI passent.
- **Portes sécurité :** S1–S9 PASS après correction de la contrainte semaine. S10 PARTIEL : l'archivage permanent des alertes et de l'outbox décidé par D8 reste à mettre en œuvre et à protéger par des droits d'accès. Le fournisseur SMTP réel n'est pas configuré; un arrêt du worker après acceptation SMTP peut exceptionnellement produire un doublon lors de la reprise.


