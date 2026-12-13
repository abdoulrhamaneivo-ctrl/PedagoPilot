# PÉDAGO PILOT — Vue d’architecture

> Document de présentation de l’architecture cible et des responsabilités. Il ne remplace pas les contrats API ni les décisions techniques détaillées du dépôt.

## 1. Vue logique

```mermaid
flowchart LR
    U["Délégué / Directeur"] --> WEB["Interface web<br/>Next.js"]
    WEB --> API["API Django<br/>Django REST Framework"]
    API --> DB[("PostgreSQL<br/>source de vérité")]
    WEB -->|PDF emploi du temps| API
    API --> ORCH["n8n<br/>orchestration extraction"]
    ORCH --> PARSE["Extraction texte / positions<br/>PyMuPDF ou pdfplumber"]
    ORCH --> OCR["OCR / vision<br/>si document numérisé"]
    PARSE --> AI["Analyse et structuration<br/>JSON canonique proposé"]
    OCR --> AI
    AI --> CHECK["Contrôles et anomalies"]
    CHECK --> API
    API --> REVIEW["Validation humaine<br/>délégué autorisé"]
    REVIEW -->|confirmation| DB
    DB --> REPORT["Tableaux de bord<br/>rapports pédagogiques"]
    REPORT --> U
```

## 2. Responsabilités

| Composant | Responsabilité |
|---|---|
| Interface web | Import, consultation, saisie quotidienne et validation explicite |
| Django / DRF | Authentification, autorisations, règles métier, validation des données et API |
| PostgreSQL | Stockage officiel des classes, modules, séances, statuts et historiques |
| n8n | Orchestration des étapes d’extraction, reprises et transmission des résultats |
| Extraction PDF | Lecture du texte et de la géométrie ; branche OCR/vision pour les scans |
| Analyse IA | Proposer une structure et signaler les ambiguïtés, sans décider des identifiants métier |
| Tableau de bord | Calculer et présenter les volumes réalisés, restants et non effectués |

## 3. Flux d’import d’un emploi du temps

1. Un utilisateur autorisé sélectionne le document et la période concernée.
2. Django vérifie l’identité, le rôle, le périmètre de classe et les règles d’import.
3. Le document est transmis au traitement orchestré.
4. Le pipeline détermine s’il s’agit d’un PDF numérique ou d’un document scanné.
5. Le traitement extrait les séances candidates dans le schéma JSON attendu.
6. Les contrôles détectent les champs absents, incohérences et correspondances incertaines.
7. Django reçoit le résultat, applique ses propres validations et conserve les anomalies.
8. Le délégué examine puis confirme la publication. Sans confirmation, aucune séance proposée ne devient officielle.

## 4. Règles de confiance

- **L’IA propose, le code décide.**
- L’IA ne choisit pas les identifiants de classe, module ou utilisateur.
- Django reste l’unique autorité pour les permissions et les écritures métier.
- Une proposition ambiguë doit être soumise à validation humaine.
- Les durées partielles suivent la règle métier documentée : durée complète ou zéro.
- Les actions officielles doivent être traçables.

## 5. Périmètre du pilote

Le pilote est limité à la classe **L2 Digitalisation des services**. Le modèle doit toutefois permettre d’étendre la plateforme à d’autres classes et promotions sans les activer prématurément.

## 6. Démonstration recommandée

1. Présenter le problème de suivi des heures et des séances.
2. Montrer l’import d’un emploi du temps de démonstration.
3. Expliquer les propositions d’extraction et les anomalies.
4. Montrer la validation par le délégué.
5. Montrer la consultation des séances et les indicateurs de suivi.
6. Terminer par les limites connues et les prochaines étapes.

N’utiliser que des captures d’écran réelles de l’application et des données fictives ou anonymisées.
