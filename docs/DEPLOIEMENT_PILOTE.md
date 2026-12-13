# Préparation du déploiement — PÉDAGO PILOT

Mis à jour le 6 décembre 2026. Ce document décrit l’état du dépôt après la
correction du flux d’import et la recette locale. Il ne signifie pas que
l’application est prête à recevoir des données réelles ni qu’un déploiement a
été fait.

## Cible envisagée

La cible évoquée pour le pilote est Vercel pour le front, Render pour l’API et
les tâches Celery, et Neon pour PostgreSQL. Garder le front et l’API sur une
même origine navigateur (réécriture `/api/*` par le front ou domaine commun) afin
que les sessions et le jeton CSRF fonctionnent avec les navigateurs mobiles.
Ne pas exposer PostgreSQL, Redis, les fichiers privés ou l’API de scan antivirus
sur Internet.

## État de préparation

Les contrôles de code ci-dessous sont des prérequis, pas une autorisation de mise
en ligne :

- `infra/docker-compose.yml` est réservé au développement local. Il lance
  `config.settings.dev` et `runserver`; ne pas le déployer tel quel.
- `backend/config/settings/prod.py` existe et exige une clé Django longue, mais
  les domaines, l’origine publique, le proxy HTTPS et les variables de base de
  données doivent encore être configurés pour les comptes Render, Neon et Vercel
  du pilote.
- Les imports et rapports utilisent `PRIVATE_IMPORT_ROOT` et `REPORTS_ROOT`.
  L’API et le worker doivent lire/écrire le même stockage privé persistant; le
  stockage éphémère d’un conteneur ne convient pas.
- Les tâches asynchrones nécessitent un worker Celery, Redis et un processus
  Celery Beat. Il faut confirmer leur disponibilité et leur comportement de
  redémarrage sur l’offre d’hébergement choisie.
- Les contrôles de scan PDF refusent l’upload si ClamAV n’est pas joignable.
  Le rapport local précédent indique que les signatures ClamAV dataient du
  5 septembre 2026; les actualiser et vérifier `PING`/`VERSION` avant recette.
- L’analyse PDF et l’assistant envoient des extraits et rendus du document au
  fournisseur IA activé. Avant d’utiliser des documents d’étudiants ou
  d’enseignants, valider les conditions de traitement, la région, la rétention,
  le budget et les limites du compte fournisseur. Garder la clé exclusivement
  côté serveur et définir un plafond d’usage.
- Les archives doivent rester conservées selon la décision D8. Définir et tester
  une sauvegarde chiffrée, sa rétention et une restauration réelle avant d’y
  placer des données du pilote. Le contrôle CI de restauration utilise des
  données synthétiques et ne remplace pas ce contrôle hébergé.
- Provisionner le premier Admin par une procédure opérateur documentée; aucune
  identité ou aucun mot de passe par défaut ne doit être activé en production.
- Les certificats TLS, les domaines, les origines CORS/CSRF, les cookies HTTPS,
  le comportement `X-Forwarded-Proto` du proxy et les limites d’import doivent
  être vérifiés depuis un vrai navigateur mobile avant ouverture aux utilisateurs.

### Recette locale du 6 décembre 2026

- 664 tests backend sur PostgreSQL et 97 tests ciblés après les derniers
  ajustements; après le nettoyage UI, 8 tests front et 5 tests d’intégration
  assistant backend passent, puis build TypeScript/Vite réussi.
- Ruff, mypy (142 fichiers), Bandit et `pip-audit` passent. Le snapshot OpenAPI
  est valide et synchronisé; la migration `alerts.0005` a été appliquée à la
  base locale sans effacer ses données.
- L’API répond sur `/health/`; une requête DeepSeek minimale, sans document,
  répond `OK`. Front et API restent démarrés en local.
- `check --deploy` ne remonte pas d’erreur bloquante, mais signale HSTS non
  configuré et trois avertissements OpenAPI de nommage. HSTS doit être réglé
  après fixation et validation du domaine TLS.
- La connexion LAN a été contrôlée sur `192.168.1.3:4173`, avec validation CSRF
  acceptée; cette IP dépend du DHCP et devra être actualisée si elle change.
- L’assistant est directement accessible sur mobile et ordinateur pour les
  Directeurs et Délégués. L’aperçu de démonstration n’est plus proposé sur la
  page de connexion; la réponse UI consomme le flux SSE réel du backend.

Ces contrôles démontrent le fonctionnement local. Ils ne remplacent pas la
configuration ni la recette dans les services d’hébergement.

## Secrets et configuration

- Générer une nouvelle `SECRET_KEY` de production, unique à l’environnement et
  longue d’au moins 50 caractères. Ne jamais réutiliser la valeur locale.
- Utiliser les secrets du fournisseur d’hébergement pour la base PostgreSQL, la
  clé DeepSeek et les identifiants de stockage. Ne pas les déposer dans Git,
  dans Vercel côté navigateur (`VITE_*`) ou dans un rapport.
- Remplacer `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` et, si nécessaire,
  `CORS_ALLOWED_ORIGINS` par les seuls domaines effectivement utilisés.
- Maintenir `DEBUG=false`, les cookies sécurisés et les migrations explicites.
  Ne pas activer HSTS preload avant validation durable du domaine et du HTTPS.
- Le `.env` local est ignoré par Git. `.env.example` ne contient que des valeurs
  indicatives; ses placeholders ne sont pas des secrets valides.

## Séquence de mise en ligne à suivre

1. Valider les domaines publics et la topologie même origine pour `/api`.
2. Configurer les secrets, PostgreSQL, Redis, stockage privé partagé, worker,
   Beat, fournisseur IA et ClamAV dans les services d’hébergement.
3. Déployer une révision avec `DEBUG=false`; exécuter `manage.py check --deploy`,
   `migrate --noinput`, puis vérifier `/health/` et les journaux sans secrets.
4. Créer l’Admin par la procédure opérateur; vérifier connexion, changement de
   mot de passe, expiration de session et accès refusé hors périmètre.
5. Faire une recette avec PDF fictif : upload, antivirus, analyse réelle si
   autorisée, création/rattachement des modules, enseignants, sauvegarde de
   revue, confirmation, progression, rapport, archivage et restauration.
6. Vérifier les sauvegardes de PostgreSQL et du stockage privé ensemble, puis
   effectuer une restauration dans un environnement isolé.
7. N’ouvrir le pilote qu’après validation de ces portes par l’équipe EMSP.

## Contrôles de code ajoutés pendant la reprise

- Les paramètres `dev` refusent maintenant de démarrer sans `SECRET_KEY`; ils
  n’acceptent plus une clé de secours connue.
- Le build Vite n’émet plus les fichiers source maps vers les assets servis.
- Git ignore `node_modules`, les sorties `dist` et les fichiers TypeScript
  incrémentaux.
- Une porte CI front exécute `npm ci`, les tests Vitest et le build de production.

## Décision

**Pas encore prêt pour un déploiement réel.** Le code peut passer ses portes
locales, mais il reste à configurer et valider les services hébergés, le stockage
privé partagé, la chaîne HTTPS/session, les signatures antivirus et les
sauvegardes/restaurations. Aucun déploiement ni changement de données de pilote
n’a été réalisé pendant cette reprise.
