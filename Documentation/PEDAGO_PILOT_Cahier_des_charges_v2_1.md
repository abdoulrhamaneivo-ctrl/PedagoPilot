# PÉDAGO PILOT — Cahier des charges fonctionnel et technique v2.1

**Établissement pilote :** École Multinationale Supérieure des Postes d'Abidjan (EMSP) · **Filière :** Digitalisation des services · **Année académique :** 2026-2027 · **Date :** 24 novembre 2026

> Document de référence destiné à un agent de développement IA (Claude Code ou équivalent) et à l'équipe projet.


# Comment lire ce document

Ce document remplace et complète le cahier des charges v1.0 (consolidé) et la proposition d'architecture multicanale WhatsApp. Il intègre aussi l'analyse du **format réel d'un emploi du temps de l'EMSP** (exemple : semaine n° 01, Licence 3 – Semestre 5, Digitalisation des services 3). Il est écrit pour être consommé par un agent de développement : chaque règle a un identifiant, chaque entité un schéma, chaque fonctionnalité des critères d'acceptation.


| Ce qui est repris | Ce qui est amélioré / ajouté dans la v2.0 |
|---|---|
| Contexte, objectifs, rôles Directeur / Délégué, déploiement en 3 phases, règle d'unicité, règle binaire des cours partiels, signature du seul délégué, fin de module (**modifiée en v2.1 : signalée par le délégué**, le directeur gérant réouvertures et rattrapages). | Analyse du PDF réel et format canonique d'extraction ; pipeline d'import IA complet (hybride déterministe + LLM) ; modèle de données SQL ; API REST ; machine à états ; catalogue de 47 règles métier ; scénarios d'acceptation ; backlog ordonné ; consignes à l'agent ; points à trancher. |
| Partie « suivi journalier » du v1.0, interrompue au §31. | Complétée : interface de déclaration, lot signé quotidien, rattrapages, alertes, rapports, exports. |
| Assistant IA et idée WhatsApp. | Assistant conçu par outils en lecture seule (aucun SQL libre) ; architecture multicanale détaillée ; sécurité WhatsApp ; roadmap. |


> **À RETENIR** — **Convention de lecture.** **DOIT** = obligatoire pour la v1 ; **DEVRAIT** = fortement recommandé ; **PEUT** = optionnel / phase ultérieure. Les identifiants **RG-xx** (règles métier), **EP-x** (epics), **AC-xx** (critères d'acceptation) sont stables et à citer dans les commits et tests.


**Points d'attention relevés à la lecture du matériel fourni** (détaillés au chapitre 20) :


- Le PDF d'exemple concerne la **Licence 3** (« Digitalisation des services 3 », Semestre 5) alors que le pilote annoncé est la **Licence 2**. Le comportement attendu est le blocage (cf. §9 du v1.0) : le PDF d'exemple devient donc un excellent *cas de test négatif* pour la L2, ou impose de piloter sur la L3.
- Le v1.0 s'arrêtait au §31 : les chapitres sur le suivi journalier, les alertes, les rapports et les exigences non fonctionnelles sont rédigés ici.
- Le logo du PDF indique « École Multinationale Supérieure des Postes **d'Abidjan** » ; le cahier parle de « EMSP ». Le référentiel doit gérer des **alias** d'établissement.


# Sommaire


---


# 1. Vision, contexte et objectifs

## 1.1 Vision produit

PÉDAGO PILOT est une application web qui donne au Directeur de la formation, **en quelques secondes et à partir de données vérifiables**, l'état exact de l'avancement pédagogique : quels cours étaient programmés, lesquels ont réellement eu lieu, combien d'heures restent à effectuer pour chaque module et où se situent les retards. La source des faits est le **délégué de classe**, qui déclare et signe chaque jour ; la source de la programmation est l'**emploi du temps PDF** hebdomadaire, analysé par IA puis confirmé par un humain.


## 1.2 Problème à résoudre

- Les emplois du temps changent chaque semaine et ne sont pas historisés.
- Les cours effectivement dispensés ne sont pas centralisés ; les heures restantes sont recalculées à la main.
- Les annulations, reports et séances non tenues sont difficiles à distinguer et à justifier.
- Les bilans pédagogiques sont longs à produire et peu fiables.


## 1.3 Objectifs mesurables

| Objectif | Indicateur de réussite (pilote) |
|---|---|
| **Fiabilité de l'extraction IA** | ≥ 95 % des séances d'un PDF correctement extraites sans correction ; 100 % des erreurs visibles dans l'écran de vérification avant publication. |
| **Rapidité de déclaration** | Un délégué déclare et signe une journée de 4 créneaux en moins de 60 secondes (mobile). |
| **Exactitude des calculs** | 0 écart entre les heures affichées et un recalcul indépendant (tests automatisés). |
| **Traçabilité** | 100 % des actions sensibles (import, signature, rectification, clôture) présentes dans le journal d'audit. |
| **Gain de temps du directeur** | Bilan hebdomadaire disponible en un clic ou une question à l'assistant. |


## 1.4 Hors périmètre de la v1

- Gestion des notes, absences des étudiants, paie des enseignants.
- Signature électronique qualifiée (la signature v1 est une **signature simple authentifiée**, voir RG-30).
- Application mobile native (la v1 est une web-app responsive, installable en PWA).
- Interactions WhatsApp (prévues architecturalement, développées en phase ultérieure).



---


# 2. Acteurs, rôles et permissions

## 2.1 Rôles

| Rôle | Description | Périmètre |
|---|---|---|
| **DIRECTEUR** | Directeur de formation. Pilote, consulte, importe, reprogramme les rattrapages, rouvre un module, génère les rapports, utilise l'assistant IA. | Classes de son périmètre (filière / promotion / classe). |
| **DELEGUE** | Responsable du suivi journalier d'**une** classe. Seul habilité à confirmer et signer les déclarations **et à signaler la fin d'un module**. | Sa classe uniquement. |
| **ADMIN_PLATEFORME *(ajout v2.0)*** | Compte technique de l'EMSP : crée les comptes, les classes, les référentiels (modules, enseignants, calendrier), active les classes. N'a **aucun** droit de déclaration ni de clôture. | Institution. Nécessaire dès la phase 1 pour amorcer le référentiel ; le v1.0 ne le nommait pas. |
| **SYSTEME** | Tâches automatiques (analyse IA, alertes). Ses actions sont journalisées avec acteur = SYSTEME. | Interne. |


## 2.2 Matrice des droits

| Action | Directeur | Délégué | Admin |
|---|---|---|---|
| **Consulter l'emploi du temps d'une classe** | Oui (périmètre) | Oui (sa classe) | Oui |
| **Importer un PDF d'emploi du temps** | Oui | Oui (sa classe, si semaine non déjà officielle) | Non |
| **Confirmer l'import (publier la programmation)** | Oui | Oui (sa classe) | Non |
| **Valider une révision touchant des séances déjà signées** | Oui | Non (informé) | Non |
| **Déclarer un statut de séance** | Non | Oui (sa classe) | Non |
| **Confirmer + signer une déclaration** | Non | Oui (sa classe) | Non |
| **Rectifier une déclaration signée** | Non (peut demander) | Oui, avec motif | Non |
| **Signaler la fin d'un module (module Terminé)** | Non (notifié) | Oui (sa classe), signature | Non |
| **Rouvrir un module / reprogrammer un rattrapage** | Oui, avec justification | Non (notifié) | Non |
| **Consulter modules, progression, historiques** | Oui | Oui (sa classe) | Oui |
| **Tableau de bord complet + filtres avancés** | Oui | Non (vue délégué) | Non |
| **Rapports et exports** | Oui | Rapports de sa classe | Non |
| **Assistant IA** | Oui | Oui (sa classe) | Non |
| **Créer comptes / classes / modules / enseignants** | Non | Non | Oui |
| **Activer / désactiver une classe** | Non | Non | Oui |


> **RÈGLE CRITIQUE** — Les permissions sont **appliquées côté serveur** sur chaque endpoint, via une couche unique (classe DRF `HasScopePermission` + queryset filtré par périmètre). Un identifiant de classe, de séance ou de module d'un autre périmètre doit renvoyer **404** (et non 403, pour ne pas révéler l'existence). Chaque endpoint a un test négatif (RG-04).



---


# 3. Déploiement progressif

| Phase | Périmètre | Fonctionnalités activées | Condition de sortie |
|---|---|---|---|
| **1 – Pilote** | EMSP, filière Digitalisation des services, **une classe**, un délégué, un directeur. | Import PDF, analyse IA, programmation hebdomadaire, suivi journalier, signature, modules, tableau de bord, rapports, assistant IA web. | 4 semaines consécutives sans écart de calcul ; extraction ≥ 95 % ; directeur satisfait. |
| **2 – Promotion** | Toutes les classes de la promotion. | Un délégué par classe, programmations indépendantes, tableau de bord consolidé, comparaison entre classes, assistant WhatsApp en lecture. | Pas d'incident d'isolation entre classes. |
| **3 – EMSP** | Plusieurs filières, niveaux, promotions. | Administration centralisée, tableaux de bord institutionnels, comparaisons filières / promotions, alertes et rapports WhatsApp. | Validation institutionnelle. |


> **À RETENIR** — **Architecture multi-classes dès la v1** : toutes les tables portent `classe_id` (ou en dérivent) et toutes les requêtes sont filtrées par périmètre. Une classe avec `is_active = false` refuse toute déclaration (RG-05) ; un import pour une classe inactive est bloqué.



---


# 4. Analyse du format réel de l'emploi du temps

Document de référence : « FS MENUM – Emploi du temps – DSER 3 – S5 – Semaine 01 ». Page unique, PDF **numérique avec texte sélectionnable** (pas un scan), tableau à 7 colonnes, en-tête institutionnel, pied de page signé.


## 4.1 Anatomie du document

| Zone | Contenu observé | Donnée à extraire |
|---|---|---|
| **Logo / bandeau gauche** | Logo EMSP « École Multinationale Supérieure des Postes d'Abidjan » ; « DIRECTION DES ETUDES » | établissement, direction émettrice |
| **Titre centre-haut** | « FS MENUM LICENCE 3 - SEMESTRE 5 » | code filière/faculté (**FS MENUM**), niveau (**L3**), semestre (**5**) |
| **Sous-titre** | « DIGITALISATION DES SERVICES 3 » | nom de classe (le **3** final = niveau) |
| **Encadré droit** | « SEMAINE N° 01 – Du lundi 16/11/26 au samedi 21/11/26 – Année académique : 2026-2027 » | numéro de semaine (1), date début (2026-11-16), date fin (2026-11-21), année (2026-2027) |
| **Tableau** | Colonne « HORAIRES » + 6 colonnes jours (Lundi 16 Novembre … Samedi 21 Novembre) | créneaux × jours |
| **Lignes du tableau** | 4 créneaux de cours + 3 lignes de pause grisées | créneaux, pauses (exclues) |
| **Cellule de cours** | Intitulé du module (2 à 3 lignes), puis enseignant en gras italique (« Dr N'DRI », « M. SISSOKO O. ») | module (texte source) + enseignant (titre + nom) |
| **Pied de page** | « LE RESPONSABLE DE LA FORMATION PAR INTERIM – Dr Rémy DAGO » + signature manuscrite (image) | signataire (métadonnée, optionnel) ; l'image est ignorée |


## 4.2 Grille horaire observée

| Horaires | Lun 16/11 | Mar 17/11 | Mer 18/11 | Jeu 19/11 | Ven 20/11 | Sam 21/11 |
|---|---|---|---|---|---|---|
| **08 h 00 – 10 h 00 (2 h)** | Gestion de projet en marketing<br>Dr N'DRI | Droit du numérique<br>M. SISSOKO O. | Gestion de projet en marketing<br>Dr N'DRI | Droit du numérique<br>M. SISSOKO O. | Gestion de projet en marketing<br>Dr N'DRI | — |
| **Pause 10 h 00 – 10 h 15** | pause | pause | pause | pause | pause |  |
| **10 h 15 – 12 h 15 (2 h)** | Gestion de projet en marketing<br>Dr N'DRI | Droit du numérique<br>M. SISSOKO O. | Gestion de projet en marketing<br>Dr N'DRI | Droit du numérique<br>M. SISSOKO O. | Gestion de projet en marketing<br>Dr N'DRI | — |
| **Pause-déjeuner (12 h 15 – 13 h 15 implicite)** | pause | pause | pause | pause | pause |  |
| **13 h 15 – 15 h 15 (2 h)** | Gestion de projet en marketing<br>Dr N'DRI | Droit du numérique<br>M. SISSOKO O. | Gestion de projet en marketing<br>Dr N'DRI | Droit du numérique<br>M. SISSOKO O. | Gestion de projet en marketing<br>Dr N'DRI | — |
| **Pause 15 h 15 – 15 h 30** | pause | pause | pause | pause | pause |  |
| **15 h 30 – 16 h 30 (**1 h**)** | Gestion de projet en marketing<br>Dr N'DRI | Droit du numérique<br>M. SISSOKO O. | Gestion de projet en marketing<br>Dr N'DRI | Droit du numérique<br>M. SISSOKO O. | Gestion de projet en marketing<br>Dr N'DRI | — |


## 4.3 Constats qui conditionnent la conception

| # | Constat | Conséquence de conception |
|---|---|---|
| C1 | Les durées **ne sont pas uniformes** : 2 h, 2 h, 2 h puis 1 h (15 h 30 – 16 h 30). | La durée d'une séance est **calculée** à partir de heure_fin − heure_debut, jamais supposée. Stockage en minutes. |
| C2 | Les pauses (« Pause 10 h 00 – 10 h 15 », « Pause-Déjeuner », « Pause 15 h 15 – 15 h 30 ») sont des lignes à part entière, avec des cellules grisées vides. | Ligne détectée comme pause si libellé contient « pause » : aucune séance, jamais comptée (RG-11). |
| C3 | La pause déjeuner n'a **pas d'horaire écrit** ; il se déduit (12 h 15 → 13 h 15). | Ne pas inventer : stocker la pause avec heures nulles ou « déduites » flaguées *inferred*. Aucune incidence sur les heures. |
| C4 | Un même module occupe **plusieurs créneaux successifs** dans une journée (4 cellules identiques), sans fusion de cellules. | 1 cellule = 1 séance (4 séances/jour). L'interface délégué regroupe visuellement les séances contiguës du même module et propose « appliquer à toutes » (RG-24). |
| C5 | Le samedi est présent mais **vide**. | Cellule vide ⇒ aucune séance, pas d'anomalie. Un jour entièrement vide est normal. |
| C6 | L'intitulé source est en MAJUSCULES, découpé sur 3 lignes (« GESTION DE / PROJET EN / MARKETING »). | Normalisation : recoller les lignes, casse, accents, apostrophes (N'DRI / N’DRI), espaces. Conserver le texte brut d'origine. |
| C7 | L'enseignant est précédé d'un titre (« Dr », « M. ») et le nom peut être abrégé (« SISSOKO O. »). | Séparer titre / nom ; rapprochement avec le référentiel enseignants par nom normalisé + initiale ; validation humaine si ambigu. |
| C8 | Les dates sont en en-tête de colonne (« Lundi 16 Novembre ») **sans année** ; l'année est dans l'encadré (« 16/11/26 »). | Reconstituer la date complète à partir de l'encadré ; contrôler la cohérence jour de semaine ↔ date (16/11/2026 = lundi ✓). |
| C9 | Le titre mélange filière, niveau, semestre : « FS MENUM LICENCE 3 - SEMESTRE 5 ». | Découpage par règles + LLM, puis **rapprochement déterministe** avec le référentiel (jamais d'identifiant choisi par le LLM). |
| C10 | Le « 3 » de « DIGITALISATION DES SERVICES 3 » correspond au niveau Licence 3. | Contrôle de cohérence croisé (nom de classe ↔ niveau ↔ semestre : S5/S6 ⇒ L3). Une contradiction bloque. |
| C11 | La mise en page « enseignant en gras italique » peut varier d'une semaine à l'autre. | L'extraction ne doit pas dépendre de la police ; tests sur plusieurs mises en page (§7.6). |
| C12 | Sur certains emplois du temps, une cellule porte une **mention de fin de module** (type « FIN »). Le PDF fourni n'en contient pas : le libellé exact est à confirmer (D13). | Détecter les variantes (« FIN », « Fin du module », « (fin) ») et poser `end_marker = true`. C'est un **indice** qui déclenche une alerte au délégué, jamais une clôture automatique (RG-46). |


## 4.4 Résultat attendu pour ce document (jeu de test de référence « GOLDEN-01 »)

| Élément | Valeur attendue |
|---|---|
| **Établissement / direction** | EMSP (alias : École Multinationale Supérieure des Postes d'Abidjan) / Direction des Études |
| **Faculté-filière / niveau / semestre** | FS MENUM / Licence 3 / 5 |
| **Classe détectée** | Digitalisation des services 3 (L3) – année 2026-2027 |
| **Semaine** | n° 1 – du 2026-11-16 au 2026-11-21 |
| **Séances** | **20** séances (5 jours × 4 créneaux), 0 le samedi, 3 pauses ignorées |
| **Durée par jour** | 2 h + 2 h + 2 h + 1 h = **7 h** ; total semaine = **35 h** |
| **Gestion de projet en marketing – Dr N'DRI** | Lun, Mer, Ven → 12 séances → **21 h** |
| **Droit du numérique – M. SISSOKO O.** | Mar, Jeu → 8 séances → **14 h** |
| **Signataire** | Dr Rémy DAGO – Responsable de la formation par intérim |
| **Import par le délégué de la L2** | **BLOQUÉ** : classe détectée ≠ classe du délégué (L3 vs L2) |


## 4.5 Format canonique JSON (sortie unique de l'extraction)

Quelle que soit la méthode d'extraction (texte, tableau, vision), le résultat est normalisé dans ce schéma. C'est le **contrat** entre le module IA et le reste de l'application. Les champs `confidence` (0 à 1) et `evidence` (texte source) sont obligatoires pour chaque valeur déduite.


```
{
  "schema_version": "1.0",
  "document": {"pages": 1, "text_layer": true, "source_sha256": "…"},
  "header": {
    "institution_raw": "Ecole Multinationale Supérieure des Postes d'Abidjan",
    "direction_raw": "DIRECTION DES ETUDES",
    "faculty_code_raw": "FS MENUM",
    "level_raw": "LICENCE 3", "level": "L3",
    "semester": 5,
    "class_name_raw": "DIGITALISATION DES SERVICES 3",
    "academic_year": "2026-2027",
    "week_number": 1,
    "date_start": "2026-11-16", "date_end": "2026-11-21",
    "signatory_raw": "Dr Rémy DAGO", "signatory_role_raw": "RESPONSABLE DE LA FORMATION PAR INTERIM",
    "confidence": {"level": 0.99, "semester": 0.99, "class_name": 0.98, "week": 0.99, "dates": 0.99}
  },
  "slots": [
    {"slot_id": "S1", "start": "08:00", "end": "10:00", "kind": "COURSE"},
    {"slot_id": "P1", "start": "10:00", "end": "10:15", "kind": "BREAK", "label_raw": "Pause 10 h 00 – 10 h 15"},
    {"slot_id": "S2", "start": "10:15", "end": "12:15", "kind": "COURSE"},
    {"slot_id": "P2", "start": null,    "end": null,    "kind": "BREAK", "label_raw": "Pause-Déjeuner", "inferred": "12:15-13:15"},
    {"slot_id": "S3", "start": "13:15", "end": "15:15", "kind": "COURSE"},
    {"slot_id": "P3", "start": "15:15", "end": "15:30", "kind": "BREAK"},
    {"slot_id": "S4", "start": "15:30", "end": "16:30", "kind": "COURSE"}
  ],
  "cells": [
    {"date": "2026-11-16", "weekday": "MONDAY", "slot_id": "S1",
     "module_raw": "GESTION DE PROJET EN MARKETING",
     "teacher_raw": "Dr N'DRI", "teacher_title": "Dr", "teacher_name": "N'DRI",
     "confidence": 0.99, "evidence": "page1 r2c1", "end_marker": false, "flags": []},
    {"date": "2026-11-21", "weekday": "SATURDAY", "slot_id": "S1", "empty": true}
  ],
  "anomalies": [],
  "extractor": {"method": "pdf_text+table+llm", "llm_model": "…", "prompt_version": "ex-1.0"}
}
```



---


# 5. Pipeline d'import et d'analyse IA

## 5.1 Principe : extraction hybride, décision déterministe

L'IA **propose**, le code **décide**, l'humain **valide**. Le LLM ne choisit jamais un identifiant de base de données et n'invente jamais une information absente du document (RG-14). Le pipeline combine trois sources indépendantes dont les résultats sont comparés :


| Étape | Méthode | Rôle |
|---|---|---|
| **A. Extraction brute** | pdfplumber / PyMuPDF : texte, positions, lignes de tableau (PDF numérique). | Source de vérité pour le texte exact. |
| **B. Structuration** | LLM (sortie JSON contrainte par schéma, §4.5) sur le texte + positions. | Comprendre la mise en page, grouper les lignes, séparer module / enseignant. |
| **C. Vérification visuelle** | Rendu image de la page + LLM vision (obligatoire si pas de couche texte, sinon échantillon / en cas de désaccord). | Détecter cellules mal lues ; traiter les scans. |
| **D. Réconciliation** | Comparer A, B, C ; tout désaccord ⇒ anomalie signalée. | Éviter les erreurs silencieuses. |
| **E. Contrôles métier** | Cohérences de dates, horaires, niveau/semestre, chevauchements. | Bloquer ou alerter. |
| **F. Rapprochements** | Classe, modules, enseignants avec le référentiel (§5.3, §5.4). | Associer sans fusionner. |
| **G. Aperçu et confirmation** | Écran de vérification humain. | Publication officielle. |


## 5.2 Machine à états d'un import

```
UPLOADED -> ANALYSING -> ANALYSED --(classe certaine, aucune anomalie bloquante)--> READY_FOR_REVIEW
                      |                 |--(ambiguïté)------------------------------> NEEDS_REVIEW
                      |                 |--(classe inconnue / contradictoire)--------> BLOCKED
                      +--> FAILED (erreur technique, relançable)
READY_FOR_REVIEW | NEEDS_REVIEW --(confirmation par utilisateur autorisé)--> CONFIRMED -> programmation OFFICIELLE
BLOCKED --(clarification : correction du référentiel ou nouveau PDF)--> ANALYSING
READY_FOR_REVIEW | NEEDS_REVIEW | BLOCKED --(abandon)--> DISCARDED
```


- Le fichier original est **toujours conservé** (hash SHA-256, immuable), y compris en BLOCKED / DISCARDED.
- L'analyse est **asynchrone** (tâche Celery) : l'interface interroge le statut (polling ou SSE) et affiche une progression.
- Une programmation n'est officielle qu'au passage en CONFIRMED (RG-10).


## 5.3 Identification de la classe

Entrées : `faculty_code_raw`, `level`, `semester`, `class_name_raw`, `academic_year`. Le backend normalise (minuscules, sans accents, sans ponctuation) puis calcule un score par classe candidate du référentiel.


| Critère | Poids | Remarque |
|---|---|---|
| Année académique identique | bloquant | Une année différente de l'année active = ambigu ou bloqué selon le cas. |
| Niveau identique | bloquant | L3 ≠ L2 ⇒ incompatibilité. |
| Semestre compatible avec le niveau (S1-2 = L1, S3-4 = L2, S5-6 = L3, S7-8 = M1, S9-10 = M2) | bloquant | S5 avec L2 = contradiction. |
| Nom de classe (similarité normalisée, alias connus) | 0,5 | « Digitalisation des services 3 ». |
| Code faculté / filière | 0,3 | « FS MENUM » mappé à la filière via alias. |
| Établissement (alias) | 0,2 | Via table d'alias. |


| Résultat | Condition | Comportement |
|---|---|---|
| **CERTAIN** | Une seule classe, score ≥ 0,95, aucun critère bloquant violé, classe active. | Proposition d'affectation automatique ; l'utilisateur confirme tout de même la publication. |
| **AMBIGU** | Plusieurs candidats ou score entre 0,70 et 0,95, ou information partielle. | Validation humaine : l'utilisateur choisit la classe parmi celles de son périmètre ; décision journalisée. |
| **INCONNU / CONTRADICTOIRE** | Aucun candidat ≥ 0,70, ou critère bloquant violé, ou classe inactive, ou classe hors du périmètre de l'utilisateur. | Import BLOQUÉ avec message explicite (ex. « Ce document concerne la Licence 3 – Digitalisation des services 3, vous êtes délégué de la Licence 2 »). |


> **RÈGLE CRITIQUE** — Un délégué ne peut jamais forcer l'affectation à une autre classe que la sienne. Un directeur peut choisir parmi les classes de son périmètre, jamais créer une classe depuis l'écran d'import (c'est un acte d'administration).


## 5.4 Rapprochement des modules et des enseignants

Pour chaque intitulé distinct extrait, le système cherche dans le référentiel des modules **de la classe et du semestre** (jamais dans toute la base).


| Cas | Seuil / règle | Action |
|---|---|---|
| Égalité après normalisation, ou alias validé précédemment | score = 1,0 | Association automatique (méthode = EXACT / ALIAS). |
| Très forte similarité, un seul candidat, écart ≥ 0,10 avec le suivant | score ≥ 0,92 | Association automatique (méthode = FUZZY), confiance enregistrée. |
| Deux candidats proches ou score moyen | 0,70 ≤ score < 0,92 | Validation humaine obligatoire (liste de candidats triés). |
| Aucun candidat | score < 0,70 | Proposition « créer le module » **réservée à l'Admin** ; la séance reste en attente de module. |


- Conservés pour chaque séance : intitulé source (`intitule_source`), module associé, méthode (EXACT, ALIAS, FUZZY, HUMAN), confiance, décideur humain éventuel.
- Une décision humaine crée un **alias** (`module_alias`) réutilisable : la fois suivante, l'association est automatique (RG-17).
- Jamais de fusion automatique de deux modules (RG-18).
- Enseignants : même logique (nom normalisé + initiale). Un enseignant inconnu est créé en statut « à confirmer » par l'Admin ou le Directeur ; il ne bloque pas la publication mais est signalé.


## 5.5 Contrôles de cohérence avant aperçu

| Code | Contrôle | Gravité |
|---|---|---|
| **V01** | Le jour de la semaine de chaque colonne correspond à la date reconstituée. | Bloquante |
| **V02** | date_debut = lundi (ou premier jour ouvré) et date_fin ≥ date_debut, durée ≤ 7 jours. | Bloquante |
| **V03** | Les créneaux de cours ne se chevauchent pas et sont ordonnés ; heure_fin > heure_debut. | Bloquante |
| **V04** | Aucune cellule de pause n'a de module ; aucune cellule de cours n'est vide hors samedi/jour libre déclaré. | Alerte |
| **V05** | Chaque cellule non vide possède un module ; un enseignant manquant est une alerte (pas un blocage). | Alerte |
| **V06** | Le numéro de semaine ne dépasse pas la numérotation du calendrier académique ; pas de trou injustifié. | Alerte |
| **V07** | Le semestre est compatible avec le niveau et avec les modules de la classe. | Bloquante |
| **V08** | Aucune programmation officielle n'existe déjà pour (classe, année, semaine) — sinon route « révision ». | Bloquante pour la création |
| **V09** | Les dates sont dans l'année académique active. | Alerte |
| **V11** | Mention de fin de module détectée (end_marker) : vérifier que le module existe et signaler les heures restantes au regard du volume officiel. | Alerte |
| **V10** | Le PDF est lisible : couche texte ou résolution suffisante ; taille ≤ 10 Mo ; 1 à 3 pages ; type MIME réel application/pdf. | Bloquante |


## 5.6 Écran de vérification (aperçu)

- À gauche : le PDF (visionneuse) ; à droite : la grille extraite, éditable avant confirmation.
- Cellules ambiguës **surlignées en ambre**, bloquantes en **rouge**, avec l'extrait source (evidence) et la confiance.
- Bandeau d'identification de la classe : détectée, score, classe attendue, état (CERTAIN / AMBIGU / BLOQUÉ).
- Récapitulatif chiffré : nombre de séances, heures par module, pauses ignorées (ex. GOLDEN-01 : 20 séances, 35 h).
- Bouton « Confirmer l'import » désactivé tant qu'une anomalie bloquante ou un choix humain manque.
- Toute correction manuelle dans l'aperçu est journalisée (avant / après) et marquée *corrigé par l'utilisateur*.


## 5.7 Gestion des erreurs et de la confidentialité de l'IA

- Le fournisseur IA ne reçoit que le contenu du PDF (pas de données personnelles inutiles) ; clés API côté serveur uniquement.
- Délai maximal d'analyse (ex. 90 s) puis état FAILED avec possibilité de relance ; 3 tentatives automatiques avec backoff.
- Journal de chaque appel IA : modèle, version du prompt, durée, tokens, coût estimé, hash d'entrée (pas le contenu complet).
- Prompts versionnés dans le dépôt (`backend/ai/prompts/`) ; changement de prompt = rejouer la suite de tests dorés.
- Modèles recommandés (à valider dans la documentation Anthropic au moment du développement) : un modèle rapide pour la normalisation, un modèle plus capable pour l'extraction ambiguë et la vision, un modèle conversationnel pour l'assistant.



---


# 6. Programmations hebdomadaires, versions et révisions

## 6.1 Unicité et versions

La règle d'unicité est portée par la base : `UNIQUE (classe_id, annee_academique_id, numero_semaine)` sur `programmation_hebdo`. Une programmation possède N **versions**, une seule est **courante** (OFFICIELLE). Les séances appartiennent à une version ; seules celles de la version courante comptent dans les calculs.


| Statut de version | Signification |
|---|---|
| **BROUILLON** | Issu d'un import non confirmé ; invisible des calculs. |
| **A_VALIDER** | Révision en attente de validation du Directeur (car elle touche des séances déjà déclarées). |
| **OFFICIELLE** | Version courante ; ses séances alimentent le suivi. |
| **REMPLACEE** | Ancienne version ; consultable en lecture seule. |
| **ANNULEE** | Révision refusée. |


## 6.2 Processus de révision

Une deuxième importation pour la même (classe, année, semaine) **n'est jamais refusée à tort** : elle est **détournée** vers le mécanisme de révision. Étapes :


- 1. L'utilisateur importe le nouveau PDF ; l'analyse produit une version BROUILLON.
- 2. Le moteur de **diff** compare avec la version courante, séance par séance, selon la clé (date, heure_debut, heure_fin, module).
- 3. Une synthèse est présentée : séances **ajoutées**, **supprimées**, **changement d'horaire**, **changement de jour**, **changement de module**, **changement d'enseignant**.
- 4. Si aucune séance déjà déclarée n'est touchée : confirmation par l'importateur. Sinon : statut A_VALIDER, validation du Directeur (RG-21), délégué notifié.
- 5. À la validation, la nouvelle version devient OFFICIELLE, l'ancienne REMPLACEE.


> **RÈGLE CRITIQUE** — Les séances déjà déclarées et signées ne sont **jamais supprimées automatiquement** (RG-20). Si le diff les supprime ou les déplace, elles sont conservées avec le marqueur `conflit_revision = true` et apparaissent dans une file « à vérifier » ; une action explicite (rattacher à une nouvelle séance, ou rectifier) est exigée, avec motif et traçabilité.


## 6.3 Génération des séances

À la confirmation, une séance est créée par cellule de cours non vide. Les pauses et cellules vides ne génèrent rien (RG-11).


| Champ | Type | Règle |
|---|---|---|
| id | UUID | Identifiant stable (conservé entre versions lorsque la clé de diff est identique). |
| classe_id, programmation_id, version_id | FK | Portée et rattachement. |
| date, jour | date, enum | Reconstitués depuis l'encadré de dates. |
| heure_debut, heure_fin, duree_minutes | time, int | duree = fin − début ; contrainte CHECK > 0. |
| module_id, intitule_source, match_method, match_confidence | FK + méta | §5.4. |
| enseignant_id, enseignant_source | FK + texte | Conserver le texte source. |
| statut_suivi | enum | Par défaut NON_RENSEIGNE (dérivé de la dernière déclaration courante). |
| type_seance | enum | REGULIERE \| RATTRAPAGE (issue d'un report). |
| origine_seance_id | FK nullable | Séance d'origine en cas de report (RG-27). |
| fin_module_annoncee | bool | Mention « fin » lue sur l'emploi du temps ; simple indice (RG-46). |



---


# 7. Suivi journalier, statuts et signature

## 7.1 Statuts et effet sur les heures

| Statut | Code | Heures effectuées | Catégorie d'heures non dispensées |
|---|---|---|---|
| **Effectué** | EFFECTUE | Durée entière | — |
| **Non effectué** | NON_EFFECTUE | 0 | NON_EFFECTUE |
| **Annulé** | ANNULE | 0 | ANNULE |
| **Reporté** | REPORTE | 0 à la date initiale | REPORTE (en attente de rattrapage) |
| **Partiellement effectué** | PARTIEL | **0** (règle binaire, RG-25) | PARTIEL |
| **Non renseigné** | NON_RENSEIGNE | Non comptabilisées | Hors calcul tant que la séance n'est pas échue |


> **ATTENTION** — **Séances futures :** une séance dont l'heure de début n'est pas passée n'est **jamais** comptée comme non effectuée (RG-23). Une séance passée sans déclaration est « non renseignée en retard » : elle alimente les alertes mais pas les heures effectuées.


## 7.2 Parcours du délégué

- 1. Accueil : jour courant, séances du jour regroupées par module quand elles sont contiguës.
- 2. Pour chaque séance : choix du statut (boutons larges, un tap), observation facultative (obligatoire pour PARTIEL, ANNULE, REPORTE : au moins un motif court — *DEVRAIT*, configurable).
- 3. Action rapide « Appliquer à toutes les séances de ce module aujourd'hui » (RG-24).
- 4. Écran de récapitulatif de la journée : statuts, heures qui seront comptabilisées, observations.
- 5. **Confirmation + signature** : saisie du mot de passe ou code OTP, case « Je certifie l'exactitude de ces déclarations » ; un seul geste signe le **lot journalier** mais génère un enregistrement de signature **par séance**.
- 6. Confirmation affichée avec horodatage ; la déclaration passe en lecture seule.


- Le délégué ne peut déclarer que les séances dont l'heure de début est passée.
- Déclaration tardive autorisée (jamais bloquée) mais marquée `tardive = true` si faite plus de 24 h après la fin de séance (seuil configurable).
- Interface **mobile-first**, utilisable à une main, tolérante aux coupures réseau (brouillon local, envoi différé).


## 7.3 Signature électronique

Signature **simple authentifiée** par le délégué. Données enregistrées à chaque signature :


| Donnée | Détail |
|---|---|
| **Identité** | user_id du délégué, nom, classe. |
| **Séance** | seance_id, module, date, créneau. |
| **Contenu signé** | statut déclaré, observation, numéro de version de la déclaration. |
| **Moment** | signed_at (UTC + fuseau Africa/Abidjan), IP, user-agent. |
| **Authentification** | méthode utilisée à l'instant de la signature (mot de passe / OTP), identifiant de session. |
| **Intégrité** | signature_hash = SHA-256 de la forme canonique JSON (clés triées) des champs ci-dessus + sel serveur versionné. |


> **RÈGLE CRITIQUE** — L'interface et les exports parlent de « **déclaration signée électroniquement par confirmation authentifiée** ». Les termes « signature qualifiée », « certifiée » ou « valeur légale garantie » sont **interdits** sans dispositif de certification (RG-30).


## 7.4 Rectification d'une déclaration signée

- Aucune modification silencieuse : la déclaration initiale reste intacte (table append-only, trigger SQL interdisant UPDATE/DELETE sur le contenu signé).
- Rectification = **nouvelle déclaration** liée (`rectifie_declaration_id`) avec auteur, date, **motif obligatoire** et nouvelle signature du délégué.
- Le Directeur ne rectifie pas ; il peut **demander** une rectification (notification au délégué, tracée).
- Seule la dernière déclaration courante alimente les calculs ; l'historique complet reste consultable dans la fiche de la séance.


## 7.5 Reports et rattrapages

| Notion | Règle |
|---|---|
| **Séance d'origine** | Statut REPORTE, 0 h comptées à la date initiale, conservée pour l'historique. |
| **Date effective du report** | Saisie par le délégué (date + créneau) dans la déclaration, ou ultérieurement. |
| **Séance de rattrapage** | Nouvelle séance (type RATTRAPAGE, origine_seance_id → séance d'origine), durée par défaut = durée d'origine, statut NON_RENSEIGNE jusqu'à sa déclaration. **Elle seule** compte des heures lorsqu'elle est EFFECTUEE (aucun double comptage, RG-27). |
| **Report sans nouvelle date** | Indicateur « heures reportées en attente de date » et alerte au directeur. |
| **Rattrapage programmé par le directeur** | Le directeur reprogramme via une révision d'emploi du temps (§6.2) ou l'ajout d'une séance de rattrapage. Si le module était TERMINE, il **repasse automatiquement EN_COURS** (RG-47) et le délégué est notifié. |
| **Rapports** | Annulé, reporté, non effectué et partiel sont **quatre catégories distinctes** (RG-28). |


## 7.6 Tests de l'extraction à prévoir (jeux dorés)

| Jeu | Variation testée | Résultat attendu |
|---|---|---|
| **GOLDEN-01** | PDF fourni (L3 S5, semaine 01). | 20 séances / 35 h / classe DS3 L3. |
| **GOLDEN-02** | Même contenu, polices et espacements différents. | Résultat identique. |
| **GOLDEN-03** | Journée avec cours différents le matin et l'après-midi. | Modules distincts correctement séparés. |
| **GOLDEN-04** | Créneau absent / jour libre (ex. férié). | Aucune séance ; pas d'anomalie bloquante. |
| **GOLDEN-05** | Scan photographié (sans couche texte). | Extraction par vision + confiance abaissée + validation humaine. |
| **GOLDEN-06** | PDF d'une autre classe / autre niveau. | Import BLOQUÉ. |
| **GOLDEN-07** | Intitulé légèrement différent (« Gestion de Projets Marketing »). | FUZZY ou validation humaine, jamais fusion. |
| **GOLDEN-09** | Cellule portant la mention « FIN » sur le dernier cours d'un module. | end_marker = true ; alerte au délégué ; aucune clôture automatique. |
| **GOLDEN-08** | Même semaine ré-importée avec un créneau déplacé. | Route révision + diff « changement d'horaire ». |



---


# 8. Modules, volumes horaires et clôture

## 8.1 Référentiel des modules

| Champ | Description |
|---|---|
| **code** | Code éventuel (unique par classe et semestre s'il est présent). |
| **intitule_officiel** | Libellé officiel ; sert de référence aux rapprochements. |
| **filière, niveau, promotion, semestre, classe(s)** | Périmètre d'application. |
| **volume_horaire_minutes** | **Volume officiel** saisi dans le référentiel (jamais déduit des emplois du temps, RG-31). Stocké en minutes. |
| **enseignants** | Un ou plusieurs enseignants associés. |
| **statut** | NON_COMMENCE, EN_COURS, VOLUME_ATTEINT, TERMINE, CLOTURE_EXCEPTIONNEL. |
| **date_debut, date_cloture** | Dates éventuelles (début = première séance effectuée ; clôture = acte du directeur). |
| **aliases** | Intitulés source rapprochés par décision humaine. |


## 8.2 Formules de progression

| Indicateur | Formule (en minutes, affichage en heures) |
|---|---|
| **Heures effectuées (E)** | Σ duree_minutes des séances de la version courante dont la déclaration courante = EFFECTUE. |
| **Heures restantes (R)** | max(0, V − E) avec V = volume officiel. |
| **Dépassement (D)** | max(0, E − V). Signalé, conservé, n'écrase jamais E. |
| **Heures non dispensées** | Σ durées par catégorie : NON_EFFECTUE, ANNULE, REPORTE, PARTIEL (séances échues et déclarées). |
| **Taux d'avancement** | E / V × 100 (valeur non plafonnée ; l'affichage de la jauge est plafonné à 100 %, le dépassement est indiqué à part). |
| **Heures programmées échues** | Σ durées des séances dont l'heure de fin est passée. |
| **Écart au calendrier** | E − heures programmées échues du module (négatif = retard). |
| **Capacité résiduelle programmée** | Σ durées des séances futures programmées du module ; si R > capacité résiduelle ⇒ risque de non-achèvement. |


- Contraintes anti-incohérence : V > 0 ; E ≥ 0 ; heures calculées en entiers (minutes) pour éviter les erreurs d'arrondi ; totaux recalculables à tout moment depuis les déclarations (les agrégats stockés ne sont qu'un cache, RG-32).


## 8.3 Statuts du module

| Statut | Condition | Posé par |
|---|---|---|
| **NON_COMMENCE** | E = 0 et aucune séance EFFECTUE. | Système |
| **EN_COURS** | E > 0 et E < V. | Système |
| **VOLUME_ATTEINT** | E ≥ V, fin pas encore signalée. Le système notifie le délégué (RG-34). | Système |
| **TERMINE** | Fin signalée par le délégué lorsque E ≥ V (cas courant). | Délégué |
| **CLOTURE_EXCEPTIONNEL** | Fin signalée par le délégué alors qu'il reste des heures (R > 0) : fin anticipée, observation obligatoire. | Délégué |


## 8.4 Fin de module, signalée par le délégué

Dans la pratique, **le module est considéré comme terminé lorsque les heures assignées sont effectuées**, et c'est le **délégué** qui le signale. Le directeur n'a pas à valider cette fin ; il en est notifié et garde la main sur les rattrapages et les réouvertures.


- **Déclencheur** : E ≥ V (statut VOLUME_ATTEINT) *ou* mention « fin » lue sur l'emploi du temps (end_marker). Dans les deux cas, le délégué reçoit une alerte « fin de module à signaler ».
- **Fin normale** : le délégué ouvre la fiche du module, vérifie heures effectuées / volume, puis clique « Signaler la fin du module » avec ré-authentification (même mécanisme que RG-29/30). Statut → TERMINE, événement horodaté et signé, directeur notifié.
- **Fin anticipée** (R > 0, par exemple mention « fin » alors qu'il reste des heures) : même geste, mais **observation obligatoire** ; statut → CLOTURE_EXCEPTIONNEL ; les heures restantes sont **figées et jamais effacées** ; le directeur est alerté en priorité.
- **Rattrapage** : le directeur peut reprogrammer des séances (révision d'emploi du temps ou ajout de rattrapage). Un module TERMINE ou CLOTURE_EXCEPTIONNEL qui reçoit une nouvelle séance repasse automatiquement EN_COURS (événement REOUVERTURE_AUTO, RG-47) ; une fois les heures refaites, le délégué signale à nouveau la fin.
- **Réouverture manuelle** : par le directeur, avec justification obligatoire (module resigné ensuite par le délégué) ; historique complet des fins / réouvertures conservé.
- **Indice, pas automatisme** : une mention « fin » ou E ≥ V ne clôt jamais un module sans l'action du délégué (RG-46).


> **ATTENTION** — Changement par rapport au v1.0 : la clôture par le seul directeur est remplacée par une **fin signalée par le délégué**, avec contrôle a posteriori du directeur (notification, réouverture, rattrapage). Si l'EMSP souhaite une validation du directeur avant le statut TERMINE, c'est un simple interrupteur de configuration (D13).



---


# 9. Tableaux de bord, alertes, rapports et exports

## 9.1 Tableau de bord du Directeur

| Indicateur | Définition |
|---|---|
| **Volume horaire officiel** | Σ V des modules du périmètre filtré. |
| **Heures effectuées / restantes / non effectuées** | Formules §8.2, agrégées ; non effectuées ventilées en 4 catégories. |
| **Modules (total, terminés, en cours, volume atteint, non commencés, clôturés exceptionnellement)** | Comptage par statut. |
| **Séances programmées / effectuées / non renseignées** | Séances de la version courante ; « non renseignées » = échues sans déclaration. |
| **Taux de déclaration** | Séances échues déclarées / séances échues. |
| **Modules à surveiller** | Écart au calendrier ≤ −4 h (seuil configurable), ou risque de non-achèvement, ou ≥ 1 séance non renseignée depuis plus de 48 h. |


**Filtres combinables** (chaque changement met à jour *simultanément* indicateurs, tableaux et graphiques — RG-42) :


| Famille | Filtres |
|---|---|
| **Temporels** | Année académique, semestre, mois, semaine, plage de dates. |
| **Pédagogiques** | Filière, promotion, classe, module, enseignant. |
| **Suivi** | Effectué, non effectué, annulé, reporté, partiellement effectué, non renseigné. |
| **Progression** | Non commencé, en cours, volume atteint, terminé, clôturé exceptionnellement. |
| **Recherche** | Barre unique : module, enseignant, semaine, classe, date. |


- Les filtres sont stockés dans l'URL (partageables, rechargeables) et validés côté serveur.
- Visualisations : courbe des heures effectuées, répartition des statuts, progression par module, prévu vs effectué, répartition des heures non dispensées, évolution hebdomadaire, liste « modules nécessitant une attention ». Les graphiques respectent les filtres actifs.
- Espace « Emplois du temps » : navigation semaine passée / actuelle / future, recherche, versions, comparaison de deux versions (diff §6.2) ; consultation en **lecture seule** (RG-22).


## 9.2 Tableau de bord du Délégué

- Accueil : jour courant, semaine active, cours programmés, déclarés, en attente, heures effectuées, alertes.
- Calendrier : jour / semaine / mois ; chaque séance affiche module, enseignant, horaire, statut.
- Progression des modules de sa classe (heures effectuées / volume, jauge).
- Historique de ses déclarations, avec rectifications éventuelles.


## 9.3 Alertes

| Alerte | Déclencheur | Destinataire | Canal v1 |
|---|---|---|---|
| **Import à vérifier / bloqué** | Import en NEEDS_REVIEW ou BLOCKED. | Importateur | In-app, e-mail |
| **Nouvelle semaine importée** | Programmation officielle créée. | Directeur / délégué | In-app |
| **Révision à valider** | Version A_VALIDER. | Directeur | In-app, e-mail |
| **Séance(s) du jour non déclarées** | Fin de journée + délai configurable. | Délégué | In-app, e-mail |
| **Déclaration en retard** | Séance échue non déclarée > 48 h. | Délégué, Directeur | In-app |
| **Module à surveiller** | Critères §9.1. | Directeur | In-app, résumé hebdomadaire |
| **Volume horaire atteint** | E ≥ V. | Directeur | In-app |
| **Dépassement de volume** | D > 0. | Directeur | In-app |
| **Fin de module à signaler** | E ≥ V ou mention « fin » sur l'emploi du temps. | Délégué | In-app, e-mail |
| **Fin de module signalée** | Le délégué signale la fin (normale ou anticipée). | Directeur | In-app |
| **Module rouvert (rattrapage)** | Séance ajoutée à un module terminé. | Délégué, directeur | In-app |
| **Report sans nouvelle date** | REPORTE sans rattrapage depuis > 7 j. | Directeur, délégué | In-app |
| **Demande de rectification** | Directeur demande une rectification. | Délégué | In-app |
| **Semaine sans programmation** | Semaine courante sans programmation officielle le lundi 10 h. | Directeur, délégué | In-app |


## 9.4 Rapports et exports

| Rapport | Contenu | Formats |
|---|---|---|
| **Bilan hebdomadaire** | Séances programmées / effectuées / annulées / reportées / non effectuées / non renseignées, heures, observations, modules à surveiller. | PDF, XLSX |
| **Bilan mensuel / de période** | Évolution, comparaison avec la période précédente, progression des modules. | PDF, XLSX |
| **Fiche module** | Volume, effectuées, restantes, dépassement, historique des séances, clôtures / réouvertures. | PDF, XLSX |
| **Rapport enseignant** | Séances et heures par enseignant, avec motifs de non-tenue. | PDF, XLSX |
| **Rapport des heures non dispensées** | Ventilation annulé / reporté / non effectué / partiel. | PDF, XLSX, CSV |
| **Journal de déclarations signées** | Liste des signatures, hash, rectifications (pour audit). | PDF, CSV |
| **Comparaison de deux semaines / versions** | Diff + indicateurs. | PDF |


- Tout export respecte le périmètre de l'utilisateur et les filtres actifs (RG-44), inclut date de génération, auteur, filtres, version de l'application ; génération asynchrone au-delà de 2 000 lignes.
- Les exports mentionnent « signé électroniquement par confirmation authentifiée » (RG-30).



---


# 10. Assistant IA et architecture multicanale

## 10.1 Assistant du Directeur (web, v1)

L'assistant répond en langage naturel à partir des **données réelles**. Il n'a **aucun accès SQL** : il appelle des **outils (fonctions) en lecture seule**, exposés par le backend, dont le périmètre est imposé par l'utilisateur authentifié et non par le modèle (RG-39).


| Outil | Paramètres | Retour |
|---|---|---|
| **get_overview** | classe_ids?, période? | Indicateurs globaux (§9.1). |
| **list_modules** | classe_id, statut?, tri? | Modules avec E, R, D, taux, statut. |
| **get_module** | module_id | Fiche module + séances + clôtures. |
| **list_sessions** | classe_id, dates, statut?, module?, enseignant? | Séances filtrées. |
| **get_schedule** | classe_id, date \| semaine | Programmation du jour / de la semaine. |
| **compare_periods** | classe_id, période A, période B | Écarts d'indicateurs. |
| **list_attention_modules** | classe_id | Modules à surveiller avec raison. |
| **generate_report** | type, paramètres | Lien du rapport (génération asynchrone). |
| **list_unreported** | classe_id, période? | Séances non renseignées. |


- **Aucun chiffre sans outil** : toute valeur numérique de la réponse provient d'un retour d'outil de la même conversation (RG-40) ; sinon l'assistant dit qu'il ne sait pas.
- Chaque réponse indique la période et le périmètre pris en compte et peut citer les séances sources.
- L'assistant ne peut **pas** signer, rectifier, signaler une fin de module, rouvrir, importer ni modifier : il oriente vers l'écran concerné.
- Contenu importé (observations, intitulés) traité comme **données, jamais comme instructions** (protection contre l'injection de prompt).
- Historique des conversations journalisé (question, outils appelés, réponse) avec durée de conservation définie (ex. 12 mois).
- Exemples : « Quels modules accusent le plus de retard ? », « Heures restantes en Droit du numérique ? », « Compare les deux dernières semaines », « Génère le bilan de novembre ».


## 10.2 Architecture multicanale – WhatsApp en canal supplémentaire

> **À RETENIR** — **Décision d'architecture :** un seul moteur intelligent, plusieurs canaux. WhatsApp n'est pas une seconde application : c'est un adaptateur d'entrée / sortie vers la même API centrale, les mêmes permissions et le même moteur IA.


```
  Canaux          Application web (React)         WhatsApp Business Cloud API
                          |                                 | webhook signé (HTTPS)
                          v                                 v
  Adaptateurs     /api/v1/assistant/*          /api/v1/channels/whatsapp/webhook
                          \_______________  ________________/
                                          \/
  API centrale (Django REST) : authentification · permissions · périmètre · journal
                                          |
  Moteur IA central : orchestrateur d'outils en lecture seule · rapports
                                          |
  Données : PostgreSQL (classes, programmations, séances, déclarations, modules, audit)
```


| Phase | Fonctionnalité WhatsApp | Prérequis |
|---|---|---|
| **P1 (v1)** | Aucune intégration ; **préparer** : abstraction `Channel`, table `channel_identity`, journal de messages. | — |
| **P2** | Assistant en lecture / consultation (bilan, état des modules, heures restantes, emploi du temps de demain). | Numéro vérifié par OTP ; compte Meta Business ; modèles de messages approuvés. |
| **P3** | Alertes automatiques (messages « template » initiés par l'application). | Opt-in explicite ; fenêtre de 24 h / templates. |
| **P4** | Génération et transmission de rapports (lien sécurisé à durée limitée, pas de pièce jointe sensible par défaut). | Politique de conservation. |
| **P5** | Interactions avancées avec confirmation sécurisée (ex. demander une rectification). | Revue de sécurité ; ré-authentification hors WhatsApp pour tout acte sensible. |


| Règle de sécurité WhatsApp | Détail |
|---|---|
| **RG-41a** | Le numéro WhatsApp doit être associé à un compte préalablement vérifié (OTP envoyé sur le numéro + connexion web). |
| **RG-41b** | Le directeur ne consulte que les classes de son périmètre ; le délégué que sa classe (même moteur de permissions). |
| **RG-41c** | Aucune donnée sensible dans un groupe WhatsApp : le webhook ignore les messages de groupe. |
| **RG-41d** | Signature, rectification, fin de module, réouverture, import : **jamais** réalisables par simple conversation. |
| **RG-41e** | Vérification de la signature du webhook (en-tête de signature Meta), anti-rejeu, limitation de débit, liste d'autorisation des numéros. |
| **RG-41f** | Conversations journalisées selon une politique de conservation ; possibilité de retirer le consentement (« STOP »). |


*Les conditions tarifaires et techniques de WhatsApp Business Platform évoluent : les vérifier dans la documentation officielle de Meta avant la phase P2.*



---


# 11. Architecture technique

## 11.1 Stack recommandée

| Couche | Choix | Justification |
|---|---|---|
| **Backend** | Python 3.12, Django 5, Django REST Framework, drf-spectacular (OpenAPI) | Cohérent avec le cahier (DRF) ; ORM, admin, migrations. |
| **Base de données** | PostgreSQL 16 | Contraintes UNIQUE / CHECK / EXCLUDE, JSONB, triggers pour l'immuabilité. |
| **Tâches asynchrones** | Celery + Redis | Analyse IA, exports, alertes. |
| **Stockage fichiers** | S3-compatible (MinIO en auto-hébergé) ou volume chiffré | PDF originaux immuables, rapports générés. |
| **Frontend** | React + TypeScript (Next.js ou Vite), Tailwind, TanStack Query, Recharts | Responsive mobile-first, PWA. |
| **PDF / Excel** | pdfplumber + PyMuPDF (lecture) ; WeasyPrint ou ReportLab (génération) ; openpyxl | Extraction et rapports. |
| **IA** | API Anthropic (Claude) derrière une interface `LLMClient` remplaçable | Sorties JSON contraintes, vision, appel d'outils. |
| **Authentification** | Sessions sécurisées ou JWT court + refresh ; MFA recommandé pour le Directeur | Signature = ré-authentification. |
| **Conteneurs / CI** | Docker Compose, GitHub Actions, pytest, ruff, mypy, Playwright | Reproductibilité et qualité. |
| **Observabilité** | Logs JSON, Sentry, métriques Prometheus (optionnel) | Exploitation. |


## 11.2 Structure du dépôt

```
pedago-pilot/
  AGENTS.md                      # consignes à l'agent (chap. 17)
  docs/                          # ce cahier des charges, ADR, jeux de test
  backend/
    manage.py
    config/                      # settings (base/dev/prod), urls, celery
    apps/
      accounts/                  # User, rôles, affectations, MFA, channel_identity
      referentiel/               # Institution, Filière, Classe, AnneeAcademique, Enseignant, Module, Alias, Calendrier
      imports/                   # ImportDocument, pipeline IA, états, anomalies
      planning/                  # ProgrammationHebdo, Version, Séance, diff/révisions
      suivi/                     # Déclaration, Lot, Signature, Rectification, Rattrapage
      progression/               # calculs heures/statuts modules, clôtures
      dashboard/                 # agrégats, filtres
      alerts/                    # règles, notifications, canaux
      reports/                   # rapports, exports
      assistant/                 # orchestrateur, outils, journal
      channels/                  # whatsapp (adaptateur, webhook) – activé en phase 2
      audit/                     # AuditLog append-only
    ai/
      client.py  prompts/  schemas/  matching/  evals/   # evals = jeux dorés
    tests/
  frontend/
    src/ (features/{import,planning,declaration,modules,dashboard,assistant}/, components/, api/)
  infra/ (docker-compose.yml, Dockerfiles, nginx, ci)
```


## 11.3 Principes d'implémentation

- **Logique métier dans des services** (`services.py`), pas dans les vues ni les sérialiseurs ; fonctions pures testables pour tous les calculs.
- **Permissions** : une classe de base unique + mixin de queryset filtré par périmètre ; interdiction d'utiliser `Model.objects` directement dans les vues.
- **Temps** : stockage UTC, affichage et règles « jour » en `Africa/Abidjan` (UTC+0, sans changement d'heure) ; locale fr-CI.
- **Durées** en minutes entières ; conversion en heures uniquement à l'affichage (« 7 h 30 »).
- **Immuabilité** : déclarations et audit protégés par triggers SQL (pas seulement par le code).
- **Idempotence** : import par hash de fichier ; signatures avec clé d'idempotence pour éviter les doublons en cas de coupure réseau.
- **Versioning API** : préfixe `/api/v1/` ; erreurs normalisées (code, message, détails, request_id).



---


# 12. Modèle de données (PostgreSQL)

Conventions : clés `uuid`, colonnes `created_at, updated_at` partout, noms en snake_case français pour les concepts métier (cohérent avec le cahier), suppression logique sauf tables append-only. **PK** = clé primaire, **FK** = clé étrangère, **UQ** = unicité, **CK** = contrainte CHECK.


| Table | Colonnes et contraintes |
|---|---|
| **institution / filiere / annee_academique** | institution(id, nom, code, aliases[]) · filiere(id, institution_id, nom, code_faculte, aliases[]) · annee_academique(id, libelle UQ « 2026-2027 », date_debut, date_fin, est_courante) |
| **classe** | id, filiere_id, niveau (L1..M2), promotion, nom, annee_academique_id, est_active, active_depuis. UQ(filiere, niveau, nom, annee). Alias de nom pour le rapprochement. |
| **calendrier_semestre** | id, classe_id, semestre (1-10), date_debut, date_fin, jours_feries[] — sert au risque de non-achèvement (§8.2). |
| **utilisateur** | id, email UQ, nom, telephone, role (DIRECTEUR\|DELEGUE\|ADMIN_PLATEFORME), est_actif, mfa_active, dernier_login. |
| **affectation** | id, utilisateur_id, role, classe_id? / filiere_id? / institution_id?, date_debut, date_fin. CK : DELEGUE ⇒ classe_id non nul ; un seul délégué actif par classe (UQ partiel). |
| **enseignant** | id, titre, nom_complet, nom_normalise, aliases[], statut (CONFIRME\|A_CONFIRMER). |
| **module** | id, classe_id, semestre, code?, intitule_officiel, intitule_normalise, volume_minutes CK(>0), statut, date_debut?, date_fin?. UQ(classe_id, semestre, intitule_normalise). |
| **module_alias** | id, module_id, texte_normalise UQ(module_id, texte), cree_par, cree_le. |
| **module_enseignant** | module_id, enseignant_id (PK composite). |
| **import_document** | id, classe_detectee_id?, classe_cible_id?, fichier_chemin, sha256, importe_par, etat (§5.2), resultat_json (§4.5), identification (CERTAIN\|AMBIGU\|INCONNU), score, anomalies_json, modele_llm, version_prompt, cout_estime, cree_le. Index sha256. |
| **programmation_hebdo** | id, classe_id, annee_academique_id, numero_semaine, date_debut, date_fin, version_courante_id. **UQ(classe_id, annee_academique_id, numero_semaine)**. |
| **programmation_version** | id, programmation_id, numero_version, import_document_id, statut (BROUILLON\|A_VALIDER\|OFFICIELLE\|REMPLACEE\|ANNULEE), diff_json, cree_par, valide_par?, valide_le?, motif_revision?. UQ(programmation_id, numero_version) ; UQ partiel : une seule OFFICIELLE par programmation. |
| **seance** | id, version_id, classe_id, date, heure_debut, heure_fin, duree_minutes, module_id?, intitule_source, match_methode, match_confiance, enseignant_id?, enseignant_source, type_seance (REGULIERE\|RATTRAPAGE), origine_seance_id?, conflit_revision bool, statut_suivi (dénormalisé). CK(heure_fin > heure_debut). EXCLUDE : pas de chevauchement de séances de même classe dans la version officielle. |
| **declaration_lot** | id, classe_id, date, delegue_id, signe_le, methode_auth, ip, user_agent, cle_idempotence UQ. |
| **declaration** | id, seance_id, lot_id, statut, observation, report_date?, report_creneau?, version INT, est_courante bool, tardive bool, rectifie_declaration_id?, motif_rectification?, signature_hash, declare_par, declare_le. **Append-only** (trigger). UQ partiel (seance_id) WHERE est_courante. |
| **fin_module (ex cloture_module)** | id, module_id, type (FIN_NORMALE\|FIN_ANTICIPEE\|REOUVERTURE\|REOUVERTURE_AUTO), observation_ou_justification, heures_effectuees_min, heures_restantes_min, par_utilisateur (délégué, directeur ou SYSTEME), signature_hash?, le. Append-only. |
| **alerte** | id, destinataire_id, type, payload JSONB, canal, cree_le, lue_le?, cle_dedup. |
| **rapport** | id, type, parametres JSONB, fichier_chemin, genere_par, genere_le, statut. |
| **conversation_ia / message_ia** | conversation(id, utilisateur_id, canal) · message(id, conversation_id, role, contenu, outils_appeles JSONB, tokens, cree_le). |
| **channel_identity** | id, utilisateur_id, canal (WHATSAPP), identifiant (E.164), verifie_le?, consentement_le?, retire_le?. UQ(canal, identifiant). |
| **audit_log** | id, acteur_id\|SYSTEME, action, entite, entite_id, avant JSONB, apres JSONB, ip, request_id, cree_le. Append-only, index (entite, entite_id). |


## 12.1 Calcul de progression (requête de référence)

```
-- Heures effectuées par module (minutes), version courante uniquement
SELECT m.id,
       m.volume_minutes,
       COALESCE(SUM(s.duree_minutes) FILTER (WHERE d.statut = 'EFFECTUE'), 0)          AS effectuees,
       GREATEST(m.volume_minutes - COALESCE(SUM(s.duree_minutes)
                FILTER (WHERE d.statut = 'EFFECTUE'), 0), 0)                          AS restantes,
       GREATEST(COALESCE(SUM(s.duree_minutes) FILTER (WHERE d.statut = 'EFFECTUE'), 0)
                - m.volume_minutes, 0)                                                AS depassement,
       COALESCE(SUM(s.duree_minutes) FILTER (WHERE d.statut = 'ANNULE'), 0)            AS annulees,
       COALESCE(SUM(s.duree_minutes) FILTER (WHERE d.statut = 'REPORTE'), 0)           AS reportees,
       COALESCE(SUM(s.duree_minutes) FILTER (WHERE d.statut = 'NON_EFFECTUE'), 0)      AS non_effectuees,
       COALESCE(SUM(s.duree_minutes) FILTER (WHERE d.statut = 'PARTIEL'), 0)           AS partielles
FROM module m
JOIN seance s ON s.module_id = m.id
JOIN programmation_version v ON v.id = s.version_id AND v.statut = 'OFFICIELLE'
LEFT JOIN declaration d ON d.seance_id = s.id AND d.est_courante
GROUP BY m.id;
```



---


# 13. API REST (/api/v1)

Authentification requise partout sauf login. Réponses paginées (`page`, `page_size`), filtres par query string, erreurs `{code, message, details, request_id}`. Spécification OpenAPI générée et versionnée.


| Méthode | Route | Rôle |
|---|---|---|
| **POST** | /auth/login · /auth/logout · /auth/reauth | Connexion ; **reauth** renvoie un jeton court pour signer. |
| **GET** | /me | Profil, rôle, périmètre. |
| **POST** | /imports | Dépôt du PDF (multipart) ⇒ 202 + id ; déclenche l'analyse. |
| **GET** | /imports/{id} | État, résultat d'analyse, anomalies, identification de la classe. |
| **PATCH** | /imports/{id}/review | Corrections humaines (cellules, classe, modules) avant confirmation. |
| **POST** | /imports/{id}/confirm | Publication (ou version en révision). Erreurs : IMPORT_BLOCKED, WEEK_ALREADY_OFFICIAL → route révision. |
| **POST** | /imports/{id}/discard | Abandon. |
| **GET** | /programmations?classe=&annee=&semaine= | Liste ; filtres. |
| **GET** | /programmations/{id}/versions · /diff?a=&b= | Versions et comparaison. |
| **POST** | /programmations/{id}/versions/{v}/validate | Directeur : valide une révision A_VALIDER. |
| **GET** | /seances?classe=&date=&du=&au=&statut=&module=&enseignant= | Séances filtrées. |
| **GET** | /classes/{id}/jour/{date} | Vue délégué : séances du jour avec statut courant. |
| **POST** | /declarations/lots | Délégué : corps = déclarations d'un jour + jeton reauth + clé d'idempotence ⇒ signature du lot. |
| **POST** | /declarations/{id}/rectifier | Délégué : rectification avec motif + signature. |
| **POST** | /declarations/{id}/demande-rectification | Directeur : demande tracée. |
| **GET** | /seances/{id}/historique | Déclarations successives, rectifications, signatures. |
| **GET** | /modules?classe=&statut= | Modules avec indicateurs. |
| **GET** | /modules/{id} | Fiche module, séances, clôtures. |
| **POST** | /modules/{id}/signaler-fin | Délégué : { observation } + jeton reauth ; observation obligatoire si heures restantes. |
| **POST** | /modules/{id}/rouvrir | Directeur : { justification }. |
| **GET** | /dashboard/kpis · /dashboard/series · /dashboard/attention | Mêmes filtres que §9.1. |
| **POST** | /reports · GET /reports/{id} | Génération asynchrone et téléchargement. |
| **GET** | /alertes · PATCH /alertes/{id}/lue | Notifications. |
| **POST** | /assistant/conversations · /{id}/messages | Assistant (flux SSE). |
| **POST** | /channels/whatsapp/webhook | Phase 2 ; vérification de signature ; GET = vérification de jeton Meta. |
| **CRUD** | /admin/classes · /modules · /enseignants · /utilisateurs · /affectations · /calendrier | ADMIN_PLATEFORME uniquement. |


## 13.1 Codes d'erreur métier

| Code | HTTP | Cas |
|---|---|---|
| **IMPORT_BLOCKED_CLASS_MISMATCH** | 422 | Classe détectée ≠ classe autorisée (RG-16). |
| **IMPORT_NEEDS_HUMAN_REVIEW** | 409 | Confirmation tentée avec ambiguïtés non résolues. |
| **WEEK_ALREADY_OFFICIAL** | 409 | Unicité (RG-09) ; renvoie le lien vers le flux de révision. |
| **CLASS_NOT_ACTIVE** | 403 | RG-05. |
| **SESSION_IN_FUTURE** | 422 | Déclaration d'une séance non commencée (RG-23). |
| **DECLARATION_IMMUTABLE** | 409 | Tentative de modification d'une déclaration signée (RG-29). |
| **JUSTIFICATION_REQUIRED** | 422 | Fin anticipée / réouverture / rectification (RG-35, 36, 29). |
| **REAUTH_REQUIRED** | 401 | Signature sans ré-authentification récente (≤ 5 min). |



---


# 14. Sécurité, conformité et audit

- **Isolation** : périmètre appliqué à chaque requête ; tests automatisés d'accès croisé (délégué A → classe B) sur chaque endpoint.
- **Authentification** : mots de passe robustes (Argon2), verrouillage progressif, MFA recommandé pour le Directeur, expiration de session, ré-authentification pour signer et pour les actes de clôture.
- **Journal d'audit** immuable (RG-38) consultable par le Directeur dans son périmètre.
- **Téléversements** : validation du type réel, taille, analyse antivirus (ClamAV), stockage hors racine web, URL signées de courte durée.
- **Transport et secrets** : HTTPS obligatoire (HSTS), cookies Secure/HttpOnly/SameSite, secrets hors dépôt, rotation des clés API.
- **Protection applicative** : CSRF, limitation de débit, validation stricte des entrées, en-têtes CSP, requêtes paramétrées uniquement.
- **IA** : minimisation des données envoyées, pas de clé côté navigateur, journalisation des appels, défense contre l'injection de prompt (contenu = donnée).
- **Données personnelles** (noms, e-mails, téléphones, déclarations nominatives) : finalité limitée, durées de conservation définies, droits d'accès / rectification. Vérifier les obligations applicables en Côte d'Ivoire (loi relative à la protection des données à caractère personnel, autorité de régulation ARTCI) et la politique interne de l'EMSP avant la mise en production.
- **Sauvegardes** : quotidiennes chiffrées, test de restauration trimestriel ; RPO ≤ 24 h, RTO ≤ 4 h pour le pilote.



---


# 15. Exigences non fonctionnelles

| Domaine | Exigence |
|---|---|
| **Performance** | Pages courantes < 2 s (p95) avec 50 000 séances ; analyse d'un PDF d'une page < 60 s (p95) ; export 5 000 lignes < 30 s. |
| **Disponibilité** | ≥ 99 % en heures de cours (07 h – 19 h, lun–sam) ; maintenance planifiée hors de ces plages. |
| **Ergonomie** | Mobile-first (320 px), cibles tactiles ≥ 44 px, parcours de déclaration en ≤ 4 écrans, français par défaut (i18n prête). |
| **Accessibilité** | Contraste AA, navigation clavier, libellés d'état non basés sur la seule couleur. |
| **Réseau** | Tolérance aux connexions instables : brouillon local, reprise, requêtes idempotentes ; poids des pages réduit. |
| **Qualité** | Couverture ≥ 85 % sur services de calcul et permissions ; tests de bout en bout des parcours critiques ; lint/typage en CI. |
| **Observabilité** | Logs structurés avec request_id, alertes d'erreurs, suivi des coûts IA. |
| **Évolutivité** | Multi-classes / multi-filières sans changement de schéma ; ajout d'un canal sans modifier le moteur. |
| **Maintenabilité** | ADR pour chaque décision structurante ; OpenAPI à jour ; migrations réversibles. |



---


# 16. Catalogue des règles métier

Source d'autorité unique : en cas de conflit entre une description narrative et une règle, la règle prime. Chaque règle doit être couverte par au moins un test automatisé référençant son identifiant (`@pytest.mark.rule('RG-25')`).


| ID | Thème | Règle |
|---|---|---|
| **RG-01** | Permissions | Toute permission est contrôlée côté serveur ; l'interface n'est jamais l'unique protection. |
| **RG-02** | Permissions | Un délégué n'accède qu'à sa classe, en lecture comme en écriture. |
| **RG-03** | Permissions | Un directeur n'accède qu'aux classes de son périmètre d'affectation. |
| **RG-04** | Permissions | Un identifiant hors périmètre renvoie 404 ; chaque endpoint a un test négatif d'isolation. |
| **RG-05** | Déploiement | Une classe non activée ne peut recevoir ni import ni déclaration. |
| **RG-06** | Signature | Seul le délégué de la classe confirme et signe les déclarations journalières. |
| **RG-07** | Clôture | Seul le délégué de la classe signale la fin d'un module (normale ou anticipée) ; seul le directeur rouvre manuellement un module et reprogramme les rattrapages. |
| **RG-08** | Import | Le directeur et le délégué (sa classe) peuvent importer ; l'admin ne le peut pas. |
| **RG-09** | Import | UNIQUE(classe, année_académique, numéro_semaine) : une seule programmation officielle ; toute nouvelle importation passe par la révision. |
| **RG-10** | Import | Une programmation n'est officielle qu'après vérification et confirmation explicite. |
| **RG-11** | Séances | Pauses et cellules vides ne génèrent aucune séance et ne comptent jamais comme heures de cours. |
| **RG-12** | Séances | La durée d'une séance est calculée (fin − début), jamais supposée ; > 0. |
| **RG-13** | Import | Le PDF original est conservé, haché (SHA-256) et immuable. |
| **RG-14** | IA | L'IA n'invente jamais une classe, promotion, module, enseignant, date ou horaire absent du document ; l'inconnu est signalé. |
| **RG-15** | IA | Identification de classe en 3 états : CERTAIN (proposition), AMBIGU (validation humaine), INCONNU/CONTRADICTOIRE (blocage). |
| **RG-16** | IA | Un PDF d'une autre classe / niveau que celle de l'utilisateur est bloqué (ex. L3 importé par le délégué L2). |
| **RG-17** | Modules | Une décision humaine de rapprochement crée un alias réutilisé automatiquement ensuite. |
| **RG-18** | Modules | Aucune fusion automatique de deux modules différents. |
| **RG-19** | Révision | Toutes les versions d'une programmation restent consultables. |
| **RG-20** | Révision | Une séance déclarée et signée n'est jamais supprimée automatiquement ; elle est marquée en conflit. |
| **RG-21** | Révision | Une révision touchant une séance déjà déclarée exige la validation du directeur et est tracée. |
| **RG-22** | Consultation | Consulter l'historique ne modifie aucune déclaration. |
| **RG-23** | Statuts | Une séance future n'est jamais non effectuée ; elle reste NON_RENSEIGNE et hors calcul. |
| **RG-24** | Suivi | Le délégué peut appliquer un statut à toutes les séances contiguës du même module d'un jour, avec relecture avant signature. |
| **RG-25** | Heures | PARTIEL = 0 heure effectuée (règle binaire : durée entière ou zéro) ; statut et observation conservés. |
| **RG-26** | Heures | NON_EFFECTUE, ANNULE, REPORTE (date initiale) = 0 heure effectuée. |
| **RG-27** | Heures | Un report n'est jamais compté deux fois : l'origine vaut 0, seule la séance de rattrapage effectuée compte. |
| **RG-28** | Rapports | Annulé, reporté, non effectué, partiel sont distingués dans tous les rapports et indicateurs. |
| **RG-29** | Signature | Une déclaration signée est immuable ; toute correction = rectification liée avec auteur, date, motif et nouvelle signature. |
| **RG-30** | Signature | Signature simple authentifiée ; jamais présentée comme qualifiée ou juridiquement certifiée. |
| **RG-31** | Modules | Le volume horaire officiel vient du référentiel pédagogique, jamais des emplois du temps. |
| **RG-32** | Calcul | Les agrégats sont recalculables depuis les déclarations ; tout cache est reconstructible. |
| **RG-33** | Calcul | Un dépassement de volume est signalé et conservé, sans écraser les heures enregistrées. |
| **RG-34** | Modules | VOLUME_ATTEINT n'est pas la fin du module : celle-ci n'existe qu'une fois signalée par le délégué. |
| **RG-35** | Clôture | Fin anticipée (R > 0) : avertissement + observation obligatoire ; heures restantes jamais effacées ; directeur alerté. |
| **RG-36** | Clôture | Réouverture manuelle par le directeur : justification obligatoire ; historique fins / réouvertures conservé. |
| **RG-37** | Calcul | Durées stockées et calculées en minutes entières. |
| **RG-38** | Audit | Journal d'audit append-only de toutes les actions sensibles (acteur, action, entité, avant / après, IP, date). |
| **RG-39** | Assistant | L'assistant n'utilise que des outils en lecture seule dont le périmètre dépend de l'utilisateur authentifié. |
| **RG-40** | Assistant | Aucun chiffre dans une réponse de l'assistant sans retour d'outil correspondant. |
| **RG-41** | WhatsApp | Règles RG-41a à RG-41f (§10.2) : numéro vérifié, périmètre, pas de groupe, pas d'actes sensibles, webhook signé, journalisation. |
| **RG-42** | Dashboard | Les filtres sont combinables et actualisent simultanément indicateurs, tableaux et graphiques. |
| **RG-43** | Temps | Fuseau de référence Africa/Abidjan ; stockage UTC. |
| **RG-44** | Export | Exports soumis au périmètre et aux filtres actifs ; en-tête de traçabilité. |
| **RG-46** | Modules | Une mention « fin » de l'emploi du temps ou E ≥ V est un indice qui alerte le délégué ; jamais de passage automatique à TERMINE. |
| **RG-47** | Modules | Une séance ajoutée à un module TERMINE / CLOTURE_EXCEPTIONNEL le rouvre automatiquement (EN_COURS) et notifie délégué et directeur. |
| **RG-45** | Données | Le directeur ne peut pas modifier silencieusement une déclaration signée ; il peut seulement demander une rectification. |



---


# 17. Consignes à l'agent de développement

Cette section est le contenu recommandé du fichier `AGENTS.md` (ou `CLAUDE.md`) à la racine du dépôt.


## 17.1 Mission

Construire PÉDAGO PILOT conformément à ce document. En cas de doute métier, appliquer la règle RG correspondante ; si aucune règle ne couvre le cas, **ne pas inventer** : consigner la question dans `docs/questions.md` et choisir l'option la plus prudente (blocage plutôt que supposition).


## 17.2 Règles d'or

- Respecter RG-01 à RG-47 ; chaque fonctionnalité livre ses tests référencés.
- Toute écriture sensible (import confirmé, signature, rectification, clôture, réouverture) crée une ligne d'audit **dans la même transaction**.
- Aucun calcul d'heures dans le frontend : il affiche ce que l'API renvoie.
- Aucune clé API, aucun secret en clair ; fichier `.env.example` fourni.
- Aucune requête sans filtre de périmètre ; interdiction de `.all()` sur les modèles scopés dans les vues.
- Les prompts IA et schémas JSON sont versionnés ; tout changement relance la suite d'évaluation (GOLDEN-01 à 08).
- Migrations petites et réversibles ; jamais de modification manuelle de la base.
- Commits atomiques, messages référençant EP-x et RG-xx ; une PR par tâche du backlog.


## 17.3 À ne jamais faire

- Laisser le LLM choisir un identifiant de base de données ou exécuter du SQL.
- Modifier ou supprimer une déclaration signée, une ligne d'audit ou un événement de fin de module.
- Déduire le volume horaire d'un module à partir des emplois du temps.
- Compter une pause, une cellule vide ou une séance future dans les heures.
- Qualifier la signature de « qualifiée », « certifiée » ou « légale ».
- Fusionner automatiquement deux modules, créer une classe depuis l'écran d'import, ou passer un module à TERMINE sans l'action du délégué.
- Exposer des données hors du périmètre dans un export, un log ou une réponse de l'assistant.


## 17.4 Définition de « terminé » (DoD) pour chaque tâche

- Code + tests unitaires et d'intégration verts ; test négatif d'isolation pour tout endpoint ajouté.
- Règles RG concernées citées dans les tests ; OpenAPI à jour ; migration appliquée sur base vierge et sur jeu de données de démonstration.
- Lint et typage sans erreur ; aucune régression sur la suite des jeux dorés ; journal d'audit vérifié pour les actions sensibles.
- Documentation courte (README du module) et, si décision structurante, un ADR.


## 17.5 Données de démonstration (seed)

- Institution EMSP ; filière Digitalisation des services ; année 2026-2027 ; classes L2 et L3 (DS3 : « Digitalisation des services 3 »).
- Modules S5 de la L3 (au minimum) : Gestion de projet en marketing, Droit du numérique — volumes fictifs clairement marqués « DEMO ».
- Enseignants : Dr N'DRI, M. SISSOKO O. ; comptes : 1 admin, 1 directeur, 1 délégué par classe.
- Jeu GOLDEN-01 (le PDF fourni) comme fixture d'import ; résultat attendu : 20 séances, 35 h (§4.4).



---


# 18. Critères d'acceptation (scénarios clés)

| ID | Scénario | Critère (Étant donné / Quand / Alors) |
|---|---|---|
| **AC-01** | Import nominal | Étant donné un délégué L3 DS3 connecté, quand il importe GOLDEN-01, alors l'identification est CERTAIN, l'aperçu montre 20 séances / 35 h, et après confirmation la programmation semaine 1 est OFFICIELLE (RG-10). |
| **AC-02** | Import bloqué | Étant donné un délégué L2, quand il importe GOLDEN-01, alors l'import est BLOQUÉ avec IMPORT_BLOCKED_CLASS_MISMATCH et aucune séance n'est créée (RG-16). |
| **AC-03** | Unicité | Étant donné une semaine 1 déjà OFFICIELLE pour la classe, quand le directeur ré-importe le même PDF modifié, alors la création est refusée (WEEK_ALREADY_OFFICIAL) et le flux de révision est proposé (RG-09). |
| **AC-04** | Révision avec séances signées | Étant donné un mardi 17/11 signé, quand une révision déplace Droit du numérique, alors la version passe A_VALIDER, le directeur valide, les séances signées sont conservées avec conflit_revision (RG-20, 21). |
| **AC-05** | Cours partiel | Quand le délégué déclare PARTIEL une séance de 2 h, alors heures effectuées = 0, statut et observation conservés (RG-25). |
| **AC-06** | Séance future | Quand le délégué tente de déclarer une séance de demain, alors SESSION_IN_FUTURE ; la séance reste hors calcul (RG-23). |
| **AC-07** | Report sans double comptage | Étant donné une séance de 2 h REPORTEE rattrapée puis EFFECTUEE, alors le module compte 2 h au total, pas 4 h (RG-27). |
| **AC-08** | Signature | Quand le délégué signe le lot du jour après ré-authentification, alors une signature par séance est créée avec hash, IP, horodatage ; un second envoi identique est idempotent. |
| **AC-09** | Immuabilité | Quand quiconque (y compris directeur ou admin SQL via l'application) tente de modifier une déclaration signée, alors refus DECLARATION_IMMUTABLE ; une rectification crée une nouvelle ligne liée. |
| **AC-10** | Isolation | Étant donné deux délégués A et B, quand A requête une séance de B par identifiant, alors 404 et une ligne d'audit « accès refusé » (RG-04). |
| **AC-11** | Dépassement | Étant donné V = 20 h et E = 22 h, alors restantes = 0, dépassement = 2 h, taux = 110 % (jauge plafonnée à 100 %), alerte au directeur (RG-33). |
| **AC-12** | Fin de module | Étant donné E ≥ V, le délégué reçoit l'alerte ; après « Signaler la fin » avec ré-authentification, statut TERMINE et directeur notifié ; le directeur ne peut pas signaler la fin (RG-07). Étant donné R = 6 h, sans observation : JUSTIFICATION_REQUIRED ; avec observation, CLOTURE_EXCEPTIONNEL et 6 h conservées (RG-35). |
| **AC-16** | Mention « fin » et rattrapage | Une cellule marquée « FIN » pose end_marker et alerte le délégué sans changer le statut (RG-46) ; si le directeur ajoute ensuite un rattrapage, le module TERMINE repasse EN_COURS (RG-47). |
| **AC-13** | Assistant | Quand le directeur demande « heures restantes en Droit du numérique ? », alors la réponse reprend exactement la valeur de get_module ; hors périmètre, l'assistant refuse (RG-39, 40). |
| **AC-14** | Filtres | Quand le directeur filtre module = Droit du numérique et statut = annulé, alors indicateurs, tableau et graphiques reflètent ce filtre simultanément (RG-42). |
| **AC-15** | Calcul indépendant | Sur 1 000 séances aléatoires générées, les agrégats SQL égalent un recalcul Python indépendant (RG-32, 37). |



---


# 19. Backlog ordonné (epics et tâches)

Ordre d'exécution recommandé : chaque epic est livrable et testable ; les dépendances sont indiquées.


| Epic | Contenu principal | Dépend de |
|---|---|---|
| **EP-0 Socle** | Dépôt, Docker Compose, CI, config Django, PostgreSQL, Celery, journal d'audit append-only, gestion d'erreurs, seed. | — |
| **EP-1 Comptes et permissions** | Utilisateurs, rôles, affectations, login, ré-authentification, couche de permissions + tests d'isolation. | EP-0 |
| **EP-2 Référentiels** | Institution, filière, classe (activation), année, calendrier, enseignants, modules (volumes), alias ; écrans Admin. | EP-1 |
| **EP-3 Import et analyse IA** | Dépôt PDF, extraction A→G (§5.1), identification de classe, rapprochements, contrôles V01–V10, aperçu éditable, suite GOLDEN. | EP-2 |
| **EP-4 Programmation** | Programmation, versions, génération des séances, unicité, diff et révisions, consultation historique. | EP-3 |
| **EP-5 Suivi et signature** | Vue du jour, statuts, lots, signature, rectification, rattrapages, déclarations tardives. | EP-4 |
| **EP-6 Progression et modules** | Calculs d'heures, statuts modules, fin de module signalée par le délégué, réouvertures (manuelle et auto), dépassements. | EP-5 |
| **EP-7 Tableaux de bord** | Dashboard directeur (KPI, filtres, graphiques), dashboard délégué, calendrier. | EP-6 |
| **EP-8 Alertes** | Règles, planification, notifications in-app et e-mail. | EP-5, EP-6 |
| **EP-9 Rapports et exports** | PDF / XLSX / CSV, génération asynchrone, journal des signatures. | EP-6, EP-7 |
| **EP-10 Assistant IA web** | Orchestrateur d'outils, outils en lecture seule, journal, évaluation de fiabilité. | EP-6, EP-7 |
| **EP-11 Durcissement et pilote** | Tests E2E, sécurité, sauvegardes, PWA, formation, recette avec le directeur et le délégué. | EP-1…10 |
| **EP-12 Multicanal (phase 2)** | Abstraction Channel, channel_identity, webhook WhatsApp, lecture seule, puis alertes. | EP-10 |


## 19.1 Découpage détaillé de l'epic critique EP-3

| # | Tâche | Sortie vérifiable |
|---|---|---|
| **3.1** | Modèle ImportDocument + stockage immuable + hash + machine à états. | Transitions testées ; PDF dupliqué détecté. |
| **3.2** | Extracteur PDF (texte + tableau + positions) et rendu image. | GOLDEN-01 : 20 cellules de cours détectées. |
| **3.3** | Prompt de structuration + schéma JSON §4.5 + client LLM. | Sortie valide au schéma ; confiances renseignées. |
| **3.4** | Réconciliation A/B/C et génération d'anomalies. | Cas de désaccord simulé ⇒ anomalie. |
| **3.5** | Identification de classe (§5.3) + tests des 3 états. | AC-01, AC-02. |
| **3.6** | Rapprochement modules / enseignants + alias (§5.4). | GOLDEN-07 ; création d'alias. |
| **3.7** | Contrôles V01–V10. | Un test par contrôle. |
| **3.8** | API /imports + tâche Celery + polling. | Contrat OpenAPI ; relance FAILED. |
| **3.9** | Écran d'aperçu (PDF + grille éditable + surlignage). | Parcours E2E GOLDEN-01. |
| **3.10** | Suite d'évaluation GOLDEN-01…08 en CI (appel LLM simulé + exécution réelle manuelle). | Rapport de précision ≥ 95 %. |



---


# 20. Points à trancher avant le développement

| # | Question | Option recommandée |
|---|---|---|
| **D1** | Classe pilote : L2 (cahier) ou L3 (PDF d'exemple, DS3 S5) ? | Piloter sur la classe du PDF réellement disponible (L3 DS3) **ou** obtenir un PDF L2 ; conserver le PDF L3 comme test négatif. |
| **D2** | Qui valide une révision touchant des séances déjà déclarées ? | Directeur obligatoire (RG-21) ; le délégué est informé. À confirmer. |
| **D3** | Heures de la pause déjeuner non écrites sur le PDF. | Ne pas les stocker comme données ; indiquer « déduite » si affichée. |
| **D4** | Seuils d'alerte (retard 48 h, écart −4 h, report > 7 j). | Valeurs par défaut du chapitre 9, paramétrables par l'admin. |
| **D5** | Motif obligatoire pour ANNULE / REPORTE / PARTIEL ? | Oui, motif court (liste + texte libre) ; facultatif pour les autres. |
| **D6** | Statut des séances hors module du référentiel. | Séance en attente de module, exclue des calculs, alerte à l'admin. |
| **D7** | Plage de jours : le samedi est-il toujours possible ? | Oui, générique ; jours vides acceptés. |
| **D8** | Durée de conservation (PDF, conversations IA, journaux). | À fixer avec l'EMSP (ex. 5 ans PDF et déclarations, 12 mois conversations). |
| **D9** | Fournisseur IA et hébergement des données. | API Anthropic derrière une interface ; vérifier les conditions de traitement des données. |
| **D10** | Hébergement (cloud / serveur EMSP) et latence depuis Abidjan. | Région proche ; PWA + cache pour tolérer les coupures. |
| **D11** | Identité visuelle (logo EMSP, couleurs). | Récupérer les ressources officielles ; sinon thème neutre. |
| **D13** | Libellé exact de la mention de fin sur les emplois du temps, et validation éventuelle du directeur avant TERMINE. | Fournir 2-3 PDF avec la mention ; par défaut : pas de validation du directeur, notification seulement (interrupteur de configuration). |
| **D12** | Calendrier académique (début/fin de semestre, jours fériés). | Requis pour le risque de non-achèvement ; saisi par l'admin. |



---


# Annexe A – Glossaire

| Terme | Définition |
|---|---|
| **Séance** | Un créneau de cours d'un module pour une classe, à une date et une heure précises (1 cellule de cours du tableau). |
| **Créneau** | Plage horaire du tableau (ex. 08 h 00 – 10 h 00). |
| **Programmation hebdomadaire** | Emploi du temps officiel d'une classe pour une semaine ; porte N versions. |
| **Déclaration** | Statut + observation attribués par le délégué à une séance. |
| **Lot journalier** | Ensemble des déclarations d'une journée signées en une seule confirmation. |
| **Rectification** | Nouvelle déclaration liée qui corrige une déclaration signée, avec motif. |
| **Rattrapage** | Séance programmée pour remplacer une séance reportée. |
| **Volume officiel** | Nombre d'heures prévu pour le module dans le référentiel pédagogique. |
| **Volume atteint** | Heures effectuées ≥ volume officiel (sans clôture officielle). |
| **Périmètre** | Ensemble de classes auxquelles un utilisateur a accès. |
| **Jeu doré (GOLDEN)** | PDF de référence avec résultat attendu, utilisé pour évaluer l'extraction IA. |
| **FS MENUM** | Code de faculté/filière figurant dans l'en-tête des emplois du temps (à mapper dans le référentiel). |

