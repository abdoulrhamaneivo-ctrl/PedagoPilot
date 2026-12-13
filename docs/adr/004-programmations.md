# ADR-004 — Programmations hebdomadaires et révisions

- **État :** proposé pour l’EP-4, avant intégration de l’EP-3
- **Date :** 2026-11-25
- **Source métier :** `Documentation/PEDAGO_PILOT_Cahier_des_charges_v2_1.md`, §§6, 12, 13 et RG-09 à RG-22

## Contexte et ordre d’exécution

Le brief backend impose l’ordre EP-0, EP-1, EP-2, EP-4, EP-5, EP-6, puis EP-3. Le backlog §19 du cahier place au contraire EP-3 avant EP-4. Pour respecter l’ordre explicitement demandé, EP-4 livre son modèle, son domaine, ses services et ses lectures API indépendamment du parseur PDF. La frontière accepte une programmation structurée provenant plus tard de l’import EP-3. Elle ne crée pas d’endpoint public de création manuelle qui n’est pas spécifié au §13. L’intégration avec `POST /imports/{id}/confirm` reste un raccord EP-3.

## Décisions

### 1. Programmation, version et séance stable

- `ProgrammationHebdo` porte la classe, l’année académique, le numéro de semaine et les bornes de dates. La base garantit l’unicité `(classe, annee_academique, numero_semaine)` (RG-09).
- `ProgrammationVersion` porte le numéro, l’état, l’acteur de création/validation, le diff et la provenance. Une contrainte unique partielle garantit au plus une version `OFFICIELLE` par programmation. Les versions et occurrences passées restent consultables (RG-19, RG-22).
- Pour que l’identifiant reste stable entre versions et puisse être référencé par EP-5, séparer `Seance` (identité logique UUID, classe stable) de `SeanceVersion` (occurrence par version). Une occurrence porte les champs de séance du §12, dont date, horaires, durée, module, enseignant, métadonnées de rapprochement, type, provenance d’origine, `conflit_revision` et état de suivi dénormalisé. Une contrainte unique `(version_id, seance_id)` empêche deux occurrences de la même identité dans une version.
- Une séance peut réutiliser son identité dans une nouvelle version uniquement si la clé de diff est identique `(date, heure_debut, heure_fin, module_id)`. Une séance modifiée/supprimée crée ou retire une occurrence de la nouvelle version; l’ancienne occurrence ne change pas. Si l’ancienne identité a une déclaration signée, son ancienne occurrence reste présente et reçoit seulement `conflit_revision=true` (RG-20). La déclaration EP-5 référence l’identité stable et n’est jamais déplacée par EP-4.
- Les états de cycle de vie des versions peuvent changer selon le processus prévu (`BROUILLON`, `A_VALIDER`, `OFFICIELLE`, `REMPLACEE`, `ANNULEE`); les champs de snapshot restent immuables. L’identité `Seance` ne peut être modifiée ni supprimée. Une occurrence `SeanceVersion` ne peut être modifiée ni supprimée, sauf la mise à jour du cache dénormalisé `statut_suivi` et le passage unidirectionnel `conflit_revision=false→true` (RG-20). Des triggers PostgreSQL appliquent ces règles et contrôlent à la fin de la transaction que le marqueur de conflit concerne une occurrence d’une version remplacée et qui n’est plus courante.

### 2. Import structuré, confirmation et révision

- Le service accepte un objet structuré d’entrée (classe, année, semaine, bornes, séances et provenance) que le futur adaptateur EP-3 construira à partir de l’aperçu vérifié. `source_document_id` est un UUID nullable sans FK en EP-4; EP-3 ajoutera la FK et la migration de raccord quand `ImportDocument` existera.
- Aucune programmation n’est officielle avant une action de confirmation explicite (RG-10). La première version et les révisions sans déclaration touchée passent à `OFFICIELLE` via le service de confirmation; un brouillon reste hors des calculs et des lectures ordinaires. Aucun endpoint de création/confirmation manuelle n’est ajouté.
- Une révision compare la version courante et l’entrée normalisée par la clé `(date, heure_debut, heure_fin, module_id)`. Elle produit de manière déterministe les ajouts, suppressions et changements de créneau, de jour, de module ou d’enseignant prévus au §6.2. Une modification de la clé se représente comme suppression + ajout, tout en permettant la réutilisation d’identité lorsque la clé est identique.
- Le service dépend d’un port `DeclaredSessionChecker` qui indique si une identité possède une déclaration signée. Les services verrouillent d’abord les identités `Seance` touchées, puis appellent ce port dans la même transaction. L’écriture de déclaration de l’EP-5 devra prendre le même verrou d’identité avant d’ajouter une déclaration ou de mettre à jour le cache de suivi; l’ordre est classe → programme/version → identité → occurrence. Tant que ce raccord n’existe pas, le résultat est « inconnu » et la publication d’une révision est bloquée en `A_VALIDER` (fail-closed); le système ne conclut jamais qu’une séance est non déclarée par absence du module EP-5. La confirmation recontrôle aussi les identités touchées sous verrou afin d’éviter une déclaration intervenue depuis la préparation.
- Si une occurrence déclarée est touchée, la nouvelle version reste `A_VALIDER` et seul un Directeur autorisé peut la valider (RG-21). Lors de cette validation, l’ancienne occurrence signée est conservée et signalée en conflit (RG-20); si le port de déclaration est encore absent, toutes les occurrences touchées sont traitées comme potentiellement déclarées. La notification du délégué relève du raccord alertes EP-8. La validation, le marqueur de conflit et l’audit sont dans la même transaction.
- Le service refuse la programmation d’une classe inactive (RG-05). Les cellules vides et pauses sont écartées avant création; la durée en minutes entières est toujours `heure_fin - heure_debut` et strictement positive (RG-11, RG-12).

### 3. Semaine et bornes calendaires

Décision EP4-Q1 : le numéro vient du planning; `numero_semaine`, `date_debut` et `date_fin` sont fournis explicitement. Le système ne calcule pas le numéro à partir des dates et ne suppose pas la convention ISO. La validation technique reste `1..53`, sans relation ISO entre numéro et dates. Les bornes doivent être ordonnées, dans l’année académique rattachée, et contenir toutes les occurrences de la programmation.

### 4. Non-chevauchement PostgreSQL

Installer l’extension PostgreSQL `btree_gist` dans une migration réversible, puis poser sur `SeanceVersion` une contrainte d’exclusion `(version_id WITH =, plage_locale WITH &&)`. `plage_locale` est l’expression `tsrange(date + heure_debut, date + heure_fin, '[)')`, en heure murale du fuseau métier `Africa/Abidjan`; la borne finale est exclusive, donc deux cours qui se suivent sont autorisés. L’égalité de version isole les occurrences de chaque instantané; les anciennes versions peuvent garder leurs séances aux mêmes horaires. Ajouter aussi `CHECK (heure_fin > heure_debut)`, un contrôle de durée positive et la cohérence validateur/date de validation pour une version officielle. La durée entière est calculée côté domaine. La contrainte protège également les brouillons, ce qui évite de publier des chevauchements préparés.

### 5. Couches et handoff de fichiers

- `backend/apps/planning/models.py`, `migrations/` : modèles, unicités, états et contrainte PostgreSQL; `apps.planning.apps.PlanningConfig` reste l’application déjà inscrite dans `backend/config/settings/base.py`.
- `backend/apps/planning/domain.py` : normalisation de la semaine/séances et diff pur et déterministe.
- `backend/apps/planning/selectors.py` : requêtes scopées, versions et occurrences visibles, lecture de l’historique sans effet de bord. Les fonctions `lock_*` vérifient d’abord la portée avec `.for_scope(scope)`, puis verrouillent uniquement les identifiants visibles par le manager interne non scopé; cela évite le `FOR UPDATE` PostgreSQL sur les requêtes `DISTINCT`.
- `backend/apps/planning/services.py` : création de brouillon/version, confirmation, validation Directeur, transitions atomiques/idempotentes et audit; injection du port de déclarations.
- `backend/apps/accounts/scope.py` : étendre `Scope.filter_queryset` aux modèles planning à travers leur classe, en respectant les rôles et le périmètre serveur. Chaque selector doit appeler `.for_scope(scope)`; aucun accès client ne choisit son scope.
- `backend/apps/planning/api/` et `backend/apps/planning/api/urls.py` : `GET /programmations`, `GET /programmations/{id}/versions`, `GET /programmations/{id}/diff?a=&b=`, `GET /seances`, `GET /classes/{id}/jour/{date}` (délégué uniquement) et `POST /programmations/{id}/versions/{v}/validate` (directeur uniquement). Les versions exposent le diff public sans le hash d’idempotence ni les identifiants de travail internes; les lectures ordinaires de séances ne renvoient que la version officielle courante. Pas de création manuelle ni de route d’import dans EP-4. Enregistrement des URLs de l’app dans `backend/api/urls.py`.
- `backend/tests/test_planning_ep4.py` : RG-05, RG-09 à RG-12, RG-19 à RG-22, atomicité/audit, diff, contraintes de chevauchement et tests d’accès croisé/rôles interdits pour chaque route.

Les dépendances restent orientées `api → services → selectors → models`; les règles pures restent dans `domain.py`. Aucune règle métier dans les serializers, vues, modèles ou signaux.

## Questions restantes et risques

- **EP4-Q1 (décidée) :** le numéro vient du planning et les dates sont saisies explicitement; aucune conversion ISO n’est faite. La validation technique reste bornée à 1–53 et l’année académique configurée.
- **EP4-Q2 (décidée) :** après correction ou rattachement d’une séance signée, le Directeur clôt le conflit par une action explicite et auditée; le Délégué est informé. EP-4 ne l’efface jamais automatiquement.
- **EP4-Q4 (confirmée) :** EP-5 verrouille la même identité stable `Seance` avant d’écrire une déclaration ou son cache, selon l’ordre de verrous établi.
- **EP4-Q3 est décidée :** suivre le backlog §19 et réaliser l’import EP-3 avant son intégration à EP-4. Le cœur EP-4 conserve une entrée structurée, et son raccord à `ImportDocument` intervient après l’import.
- Le format exact de l’objet structuré sera défini dans le contrat d’intégration EP-3 sans étendre l’API publique de programmation.
- Le parseur, la reconnaissance des pauses et l’acceptation du jeu GOLDEN-01 restent en dehors d’EP-4 et ne peuvent être déclarés validés ici.
