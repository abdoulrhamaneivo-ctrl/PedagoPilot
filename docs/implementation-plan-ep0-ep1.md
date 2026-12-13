# Plan backend — EP-0, EP-1 et EP-2

## État de départ

Le dépôt fourni contient le cahier sous `Documentation/PEDAGO_PILOT_Cahier_des_charges_v2_1.md`, un PDF associé et des fichiers de démonstration frontend, mais aucun backend ni manifeste de dépendances. Le brief cite `docs/` comme emplacement du cahier; le fichier réel reste la source de vérité et ne sera pas déplacé ou dupliqué. Phase backend uniquement; aucun frontend ni WhatsApp.

## EP-0 — Socle

1. Fixer la structure `backend/config`, `backend/apps/*`, `backend/tests`, `infra/` et les contrats de dépendance selon §11.2–11.3.
2. Ajouter le projet Django/DRF, paramètres base/dev/prod, intégration Celery, PostgreSQL 16 et Redis via Compose, `.env.example` sans secrets, et dépendances épinglées.
3. Créer l'app `audit`: modèle append-only, service transactionnel et migration avec triggers PostgreSQL interdisant UPDATE/DELETE.
4. Ajouter erreurs normalisées, `request_id`, health et documentation de démarrage. Le seed métier attend les modèles d'EP-1/EP-2; ne pas ajouter de commande de seed vide ou fictive.
5. Ajouter CI GitHub Actions pour ruff, mypy (services), bandit, pip-audit, pytest et portes de couverture pertinentes.
6. QA: tests du health, du request_id, du format d'erreur et de l'immutabilité PostgreSQL. Revue en lecture seule S1–S10 avant bilan.

### Critères de sortie EP-0

- Migrations du socle applicables sur base PostgreSQL vierge; trigger d'audit démontré contre UPDATE et DELETE.
- Health répond avec un `request_id`; erreurs API au format convenu.
- Compose, configuration et CI sont documentés; le seed métier est explicitement différé; aucune donnée secrète n'est versionnée.
- Exécution réelle des portes rapportée. Les portes métier encore dépendantes d'EP-1+ restent explicitement non évaluables, jamais déclarées vertes.

## EP-1 — Comptes et permissions

Le périmètre EP-1 est validé. Il inclut une tranche minimale de `referentiel` afin que les affectations disposent de vraies clés étrangères. Cette tranche n'ajoute aucun workflow d'administration du référentiel; EP-2 les complétera.

1. **Architecte** : confirmer les contrats de scope, de `ScopedManager`, des erreurs 401/403/404 et l'ordre des migrations.
2. **db-engineer** : créer `accounts.Utilisateur` avec UUID, email unique, nom, téléphone, rôle, actif/MFA et dernier login, plus `Affectation` avec FK vers les scopes. Dans `referentiel`, créer seulement `Institution`, `Filiere`, `AnneeAcademique` et `Classe` avec les champs définis au §12 nécessaires aux relations et à l'activation. Ajouter les contraintes, dont `DELEGUE => classe_id` et l'unicité partielle d'un délégué actif par classe.
3. **domain-engineer** : écrire les politiques pures de rôle/scope et les services transactionnels de création/désactivation des comptes et affectations. Chaque écriture sensible écrit l'audit dans la même transaction; les instantanés d'audit ne contiennent pas de PII non nécessaire. La désactivation ferme également les affectations actives avec audit, afin de libérer l'unicité d'un délégué par classe.
4. **auth-security** : configurer Argon2, sessions, verrouillage progressif, login/logout/ré-authentification avec jeton vérifiable d'une durée maximale de 300 secondes, `HasScopePermission` unique, refus par défaut et throttling sensible. `AUTH_USER_MODEL = "accounts.Utilisateur"` est posé avant la migration initiale.
5. **api-engineer** : ajouter `/auth/login`, `/auth/logout`, `/auth/reauth`, `/me` et les routes d'administration prévues au §13, avec serializers, permissions, OpenAPI et erreurs normalisées. Toute lecture d'un objet par identifiant commence par un selector filtré par scope.
6. **qa-engineer** : tester contraintes et politiques, les parcours d'authentification, la durée/session du jeton de ré-auth, le refus par rôle et les accès croisés (404); marquer les tests avec les RG applicables. Chaque endpoint protégé reçoit un test d'isolation et un test de rôle interdit.
7. **security-reviewer** : revue en lecture seule des portes S1–S10 applicables à EP-1; renvoyer chaque blocage à l'étape propriétaire.
8. **Porte finale** : Ruff, mypy strict sur services, Bandit, pip-audit, pytest/couverture, OpenAPI à jour, migrations sur base PostgreSQL vierge. Aucune migration de bascule en place du modèle utilisateur par défaut n'est incluse.

### Tranche référentiel minimale d'EP-1

- `Institution`, `Filiere`, `AnneeAcademique` et `Classe` correspondent aux entités et champs du §12; ils existent pour fournir les FK d'`Affectation` et le scope requis par les permissions.
- EP-1 ne livre ni CRUD référentiel complet, ni calendrier, enseignants, modules, alias, activation administrative ou seed métier. Ces fonctions restent EP-2.
- Le seed complet du §17.5 est reporté après les modèles/workflows d'EP-2, selon la validation humaine donnée après EP-0.

### Résultat de livraison EP-1

- **Modèles et isolation** : modèle utilisateur personnalisé et référentiel minimal livrés; affectations, périmètres de rôle et dates sont contraints en base. Les cinq modèles scopés exigent `.for_scope(scope)`; les selectors construisent le périmètre uniquement depuis les affectations propres à l'acteur. Les accès croisés par ID et les permissions d'objet sans scope ou avec scope vide répondent 404.
- **Authentification et API** : Argon2, login protégé contre CSRF, réponses d'identifiants génériques, verrouillage progressif configurable, sessions 30 min d'inactivité / 8 h absolues, ré-authentification liée à l'acteur et à la session (max 300 s), throttling, `/me` et routes administratives comptes/affectations sont présents. Un mot de passe correct reste refusé pendant un verrou actif. OpenAPI expose le cookie de session et l'exigence `X-CSRFToken`.
- **Audit** : création/désactivation de compte et affectations sont atomiques avec leurs entrées d'audit; les instantanés excluent email, nom, téléphone et secrets. Les succès/échecs d'authentification, indisponibilités d'authentification, ré-authentifications et throttles sont journalisés sans identifiants en clair. Désactiver un compte clôt ses affectations ouvertes.
- **Validation locale** : Python 3.14.8, PostgreSQL 16 et Redis; 32 tests passent, couverture des services 97,99 %, Ruff, mypy (`apps`, 48 fichiers), Bandit, `pip-audit` (aucune vulnérabilité connue), vérification Django de production, cohérence de migrations, snapshot OpenAPI et configuration Compose validés. Les migrations ont été appliquées à la base EP-1 dédiée et au schéma de test vierge créé par pytest; `uv.lock` est cohérent. Le workflow GitHub Actions n'a pas été lancé; le workspace est un sous-dossier non suivi par le dépôt Git parent, donc son contrôle OpenAPI exigeant un snapshot suivi reste à valider dans le dépôt du projet.
- **Limites avant pilote** : EP1-Q1 à Q3 sont décidés; les changements Q1/Q3 restent à appliquer. EP1-Q4 est décidé : affectation immédiate, une seule active par classe. Les règles de verrouillage choisies sont toujours à surveiller contre les abus. Le flux d'enrôlement/récupération MFA n'est pas livré (seul le champ `mfa_active` existe et reste faux à la création); pas de migration des bases EP-0 déjà peuplées. L'exécution CI Python 3.12 n'a pas été faite dans cet environnement Python 3.14.8.
- **Prochaine étape** : après validation humaine d'EP-1, l'utilisateur a autorisé EP-2. Le seed §17.5 a été ajouté après les modèles/workflows référentiel; le pilote reste à valider.

## Répartition EP-0

| Rôle | Fichiers principaux | Limites |
|---|---|---|
| architect | `backend/config/`, `infra/`, CI, documentation d'architecture | Aucun modèle d'audit, endpoint métier ni test QA |
| db-engineer | `backend/apps/audit/` | Audit et migration/triggers seulement; pas de modèles accounts/référentiel anticipés |
| api-engineer | middleware, erreurs, health | Socle uniquement; pas de métier |
| qa-engineer | `backend/tests/` | Tests/config de test seulement; pas de code métier |
| security-reviewer | lecture du dépôt entier | Lecture seule, checklist fondée sur preuve |
| orchestrateur | contrats, documentation, intégration et portes | Valide chaque lot avant intégration |

## Répartition EP-1

| Rôle | Fichiers principaux | Limites |
|---|---|---|
| architect | contrats/ADR et revue d'architecture | Lecture/plan avant lots; pas de chevauchement de code sans brief |
| db-engineer | `backend/apps/accounts/models.py`, `backend/apps/accounts/migrations/**`, `backend/apps/referentiel/models.py`, `backend/apps/referentiel/migrations/**` | Modèles et migrations seulement; la tranche référentiel est limitée aux scopes §12 |
| domain-engineer | `backend/apps/accounts/domain/**`, `backend/apps/accounts/services/{assignments,users}.py` | Politiques pures et services de gestion des comptes/affectations; audit dans transaction |
| auth-security | `backend/config/settings/base.py`, services d'authentification dédiés, `backend/apps/accounts/api/permissions.py` | Authn, ré-auth, verrouillage, scopes, throttling; aucun serializer/vue métier |
| api-engineer | `backend/apps/accounts/api/serializers.py`, `views.py`, `urls.py`, `backend/config/urls.py` | Contrats HTTP/OpenAPI uniquement; pas de logique métier |
| qa-engineer | `backend/tests/**` | Tests seulement; aucune écriture de code métier |
| security-reviewer | lecture seule | Checklist adversariale S1–S10 et constats avec preuves |
| orchestrateur | `docs/**`, contrats, intégration et portes | Valide les plans/lots et rend le bilan |

## Risques et dépendances

- Le seed de démonstration complet requiert comptes, référentiels, modules et fixture GOLDEN-01 (§17.5); il ne peut être honnêtement livré en EP-0 avant EP-1/EP-2 et présence du PDF fixture.
- EP-1 doit déclarer le modèle utilisateur personnalisé avant sa migration initiale. Les bases locales EP-0 ont déjà `auth_user`; exécuter EP-1 dans une base PostgreSQL neuve et ne pas basculer un environnement persistant sans migration de données dédiée.
- La seule unicité partielle définie dans le cahier ne précise pas le traitement d'une affectation de délégué future. Choisir le prédicat en respectant les dates, sans dépendre de `CURRENT_DATE` dans un index partiel.
- Les paramètres EP1-Q1 à Q3 sont décidés et leurs écarts d’implémentation sont consignés dans `docs/questions.md`. EP1-Q4 est décidé : affectation immédiate, une seule active par classe.
- Le choix de classe pilote est ouvert (L2 annoncée, PDF GOLDEN-01 en L3); garder les deux classes de seed telles que décrites et ne pas inférer la décision de pilote.
- Le dossier est un sous-dossier non suivi par le dépôt Git parent observé à l'initialisation; aucune opération Git destructive ni commit automatique.

## EP-2 — Référentiels (validé humainement le 25 novembre 2026)

EP-2 complète les modèles de référence existants, sans démarrer import, programmation, suivi ou progression.

1. Ajouter calendrier par classe/semestre, enseignants, modules, alias de modules et associations module-enseignant; appliquer les contraintes §12, dont volumes positifs en minutes et unicités de module.
2. Compléter les selectors et services pour listes, lectures par identifiant, écritures transactionnelles/auditées, normalisation, activation/désactivation de classe et création d'enseignant à confirmer.
3. Ajouter les endpoints `/api/v1/admin` avec `HasScopePermission`, plus l'exception limitée de création d'enseignant candidat par un Directeur décrite §5.4.
4. Ajouter un seed de démonstration idempotent avec comptes L2/L3, référentiels et modules explicitement marqués DEMO; ne pas choisir la classe pilote et ne pas créer de dates de calendrier non validées.
5. Couvrir contraintes, normalisation, activation, audit, refus de rôle et isolation; appliquer les migrations sur PostgreSQL vierge et lancer les portes de sortie EP-2.

Les suppressions physiques de référentiels restent absentes, en attendant la définition du cycle d'archivage. Le PDF GOLDEN-01 de l'emploi du temps n'est pas présent dans les fichiers fournis; sa fixture ne sera pas fabriquée.

### Résultat de livraison EP-2

- **Données** : modèles, migration et contraintes PostgreSQL ajoutés pour calendrier semestriel, enseignant, module, alias et association module-enseignant. `ScopedManager` protège les lectures de calendrier, module et alias. Les dépendances référentielles utilisent `PROTECT`; aucune route DELETE n'est exposée.
- **Services/API** : création, consultation, modification et activation explicite des références passent par selectors et services transactionnels audités. Les routes d'administration sont réservées à `ADMIN_PLATEFORME`; le Directeur peut uniquement créer un enseignant candidat `A_CONFIRMER`. Les erreurs de référence hors périmètre sont cachées comme introuvables.
- **Seed** : commande idempotente et limitée à DEBUG, sans secrets intégrés. Les mots de passe des comptes à créer et les bornes de l'année sont fournies à l'exécution. L2/L3 restent inactives; les modules fictifs sont marqués `DEMO-`; aucun calendrier ni fixture GOLDEN-01 n'est inventé.
- **Portes sécurité S1–S10** : revue adversariale EP-2 en lecture seule effectuée. S1 PASS par réutilisation d'EP-1 (parcours d'enrôlement/récupération MFA reste une lacune antérieure); S2 PASS après suppression de la sonde du catalogue enseignant et réponse 202 uniforme; S3 PASS (audit transactionnel + triggers append-only); S4 PASS (serializers stricts et unicité DB des noms normalisés); S5 PASS (contrôle de production); S6 PASS (limites dédiées par utilisateur et IP); S7 N/A (aucune fonction IA/import); S8 PASS (acteur, action, entité, snapshots minimisés, IP et request ID; aucun endpoint de lecture d'audit); S9 PASS (Bandit, lock et pip-audit); S10 PARTIEL : les noms/titres/alias d'enseignant sont exclus des snapshots, mais l'IP reste conservée selon S8. La durée est couverte par D8 (archivage après trois mois, conservation sans limite); l'accès opérationnel et les protections de l'IP restent à définir, voir EP2-Q7.
- **Validation locale** : Python 3.14.8, PostgreSQL 16 et Redis; conteneur/CI ciblent Python 3.12. Les 60 tests passent (96,38 % de couverture globale; `referentiel.services` 95 %, `referentiel.domain` 98 %; 24 tests EP-2 dans `test_referentiel_ep2.py`, marqués RG-01/02/03/04/05/17/31/38). Ruff, mypy (58 fichiers), Bandit, `pip-audit` (« No known vulnerabilities found ») et `uv lock --check --offline` passent. `makemigrations --check --dry-run` indique « No changes detected »; migrations EP-2 appliquées au PostgreSQL local. `check --deploy`, Compose `config --quiet`, validation OpenAPI et diff déterministe du snapshot passent. Le workflow GitHub Actions n'a pas été lancé dans ce workspace imbriqué.
- **Risques/décisions** : D1 (L2 ou L3 comme pilote), D12/EP2-Q5 (dates et jours fériés), EP2-Q1 (unicité de l'année courante), EP2-Q2 (archivage), EP2-Q3/Q4 (portée du catalogue enseignant) et EP2-Q6 (dates de l'année) restent ouverts. MFA ne dispose toujours pas de parcours d'enrôlement/récupération. Les classes seedées restent inactives en attendant un choix métier.
- **Validation humaine** : l'utilisateur a validé EP-2 le 25 novembre 2026. D8 fixe désormais l'archivage sans limite après trois mois; EP2-Q7 reste ouvert pour les rôles d'accès aux archives et les protections de l'IP d'audit et du texte source.
- **Prochaine étape** : arrêt après EP-2. EP-3 n'est pas commencé.

