# PÉDAGO PILOT

**Plateforme de suivi pédagogique et de pilotage des enseignements de l’EMSP.**

PÉDAGO PILOT vise à donner aux responsables pédagogiques une vision fiable de l’exécution des cours : modules terminés ou en cours, volumes horaires réalisés, heures restantes et séances non effectuées. La plateforme organise la collecte des informations quotidiennes et leur exploitation dans des tableaux de bord et rapports.

## Problématique

Lorsque les emplois du temps évoluent régulièrement, le suivi des enseignements peut reposer sur des échanges dispersés et des consolidations manuelles. PÉDAGO PILOT cherche à structurer ce suivi dans un référentiel commun, traçable et consultable par les acteurs autorisés.

## Périmètre fonctionnel

- Gestion des promotions, classes, modules et périodes pédagogiques.
- Import et exploitation des emplois du temps.
- Proposition d’extraction des séances à partir des documents importés, avec validation humaine avant publication.
- Enregistrement des séances réalisées, annulées ou non effectuées.
- Suivi des volumes horaires par module et par classe.
- Tableaux de bord et rapports destinés au pilotage pédagogique.
- Gestion des rôles et des périmètres d’accès.

**Principe de conception :** l’automatisation peut proposer une interprétation d’un emploi du temps ; les règles métier et les autorisations restent contrôlées par l’application, et les publications officielles nécessitent une confirmation autorisée.

## Architecture du dépôt

| Élément | Responsabilité |
| --- | --- |
| `backend/` | API et logique métier Django |
| `dropx-admin-v1.0.0/` | Interface web Next.js |
| `infra/` | Configuration locale et orchestration |
| `docs/` et `Documentation/` | Documentation fonctionnelle et technique |
| `.env.example` | Modèle de configuration sans secrets |

Le README décrit l’organisation visible du dépôt. Consulter les fichiers de configuration et la documentation du projet pour les versions exactes des dépendances et les commandes propres à chaque environnement.

## Démarrage et déploiement

Le dépôt comprend une configuration de démonstration documentée dans [DEPLOYMENT_GRATUIT.md](DEPLOYMENT_GRATUIT.md).

Avant de démarrer :
1. Installer les prérequis du backend et du frontend.
2. Renseigner les variables d’environnement nécessaires à partir des exemples.
3. Préparer PostgreSQL et appliquer les migrations Django.
4. Démarrer l’API et l’interface selon les scripts du dépôt.

Les secrets de déploiement se configurent dans les panneaux des hébergeurs. Ne commitez jamais de fichier `.env`, d’URL de base de données contenant un mot de passe ou de clé de fournisseur IA.

## Sécurité et données

Les données pédagogiques peuvent contenir des informations personnelles. Utiliser des données fictives dans les démonstrations, limiter les accès selon les rôles, protéger les fichiers importés et conserver une trace des opérations sensibles. Une configuration gratuite de démonstration n’est pas une architecture de production institutionnelle.

## État du projet

Le dépôt évolue. Les fonctionnalités effectivement disponibles, les tests exécutés et les limites de déploiement doivent être vérifiés dans la documentation associée avant toute présentation comme fonctionnalité opérationnelle.

## Auteur

Projet de digitalisation des services développé pour répondre à un besoin de suivi et de pilotage pédagogique à l’EMSP.

**Dépôt :** [abdoulrhamaneivo-ctrl/PedoProject](https://github.com/abdoulrhamaneivo-ctrl/PedoProject)


## Architecture et démonstration

- [Vue d’architecture et guide de démonstration](docs/ARCHITECTURE_OVERVIEW.md)
