# PÉDAGO PILOT — Relève backend et recette locale

**Mis à jour : 6 décembre 2026**  
**État : recette locale réussie; aucun déploiement effectué.**

## But de la reprise

Corriger l’erreur « Créer et rattacher » à l’import, vérifier les parcours
import/revue/confirmation, les signatures et leur visibilité Directeur, les
années/calendriers ouverts et les fins de module, puis laisser le front et l’API
locaux actifs.

## Corrections apportées

- Le verrouillage de classe dans la création de module évite le `SELECT FOR
  UPDATE` PostgreSQL incompatible avec les jointures `DISTINCT` du contrôle de
  périmètre. L’idempotence et le refus hors périmètre restent vérifiés.
- Le parcours d’import est couvert de bout en bout : création du module par
  l’API Directeur, rattachement dans la revue, publication du planning, fiche
  professeur extraite et association aux séances/module.
- Une signature de lot crée une alerte in-app pour le Directeur actuellement
  responsable de la classe. Le contenu se limite à la classe, la date et au
  nombre de séances; le renvoi idempotent ne duplique pas l’alerte.
- Le rappel de 18 h suit les séances du planning officiel et ne déduit plus les
  jours de cours depuis le calendrier hebdomadaire.
- Les requêtes vers DeepSeek, OpenRouter et NVIDIA sont limitées aux hôtes HTTPS
  prévus; les redirections externes sont rejetées. OpenRouter ne réutilise plus
  le suivi de tâche NVIDIA pour une réponse HTTP 202.
- Les erreurs Ruff et mypy découvertes dans les contrôles de déploiement ont été
  corrigées; le typage couvre maintenant 142 fichiers backend.
- Les alertes ont un nouveau type `DECLARATION_LOT_SIGNEE`, la migration
  `alerts.0005` et les libellés/actions de l’interface correspondants.

## Vérifications

- Backend PostgreSQL : **664 tests passés** (suite complète relancée après les
  derniers changements, 274,05 s).
- Après les derniers ajustements : **97 tests ciblés passés** (128,01 s), dont
  assistant/outils, DeepSeek, PDF, alertes, archivage et rétention.
- Front : **4 tests passés**; `tsc -b && vite build` réussi.
- `ruff check .`, `mypy apps`, Bandit : réussis. `pip-audit` : aucune
  vulnérabilité connue.
- `makemigrations --check --dry-run` : aucun changement en attente.
- OpenAPI : 0 erreur; validation réussie et snapshot identique.
- `manage.py check` local : 0 problème. `check --deploy` : pas d’erreur, mais
  HSTS reste à définir après validation HTTPS et trois avertissements de
  nommage d’énumérations OpenAPI restent affichés.
- Une vraie requête DeepSeek sans donnée du produit a répondu `OK` avec
  `deepseek-flash` via l’API locale.
- Front `127.0.0.1:4173`, front LAN `192.168.1.3:4173` et API `/health/` :
  HTTP 200. Un échange CSRF depuis l’origine LAN atteint la validation du
  formulaire sans rejet d’origine.
- Reprise UI Assistant du 6 décembre : **8 tests front**, **5 tests
  d’intégration assistant backend** et build de production passés. L’assistant
  est un accès direct sur mobile/ordinateur; son flux vérifie la réponse SSE et
  propose une reprise idempotente après erreur transitoire.

La suite complète tourne avec `.venv` Python 3.14.8. L’image API locale est
reconstruite sur Python 3.12; elle a passé `manage.py check` et répond HTTP 200.

## État des données et services

- Le volume `pedago-local_postgres_data` est resté en place; les données n’ont
  pas été réinitialisées.
- `alerts.0005` est appliquée sur la base existante; les migrations `alerts`
  0001 à 0005 sont cochées.
- API, PostgreSQL, Redis, Celery worker, Celery beat et Vite sont lancés.
- PostgreSQL et Redis restent liés à localhost. L’API est publiée sur
  `127.0.0.1:8000`; l’accès d’un autre appareil passe par Vite.
- `.env` local contient les secrets nécessaires au Compose. Ne jamais copier ce
  fichier dans Git ni réutiliser ces valeurs sur un hébergement.

## Diagnostic de lenteur locale — 6 décembre 2026

- Mesures depuis l’hôte : `/connexion` répond en 47 ms et `/health/` en 35 ms.
  Le chargement initial du site et la réponse API sont donc rapides pendant ce
  contrôle.
- Le conteneur Celery worker était arrêté (`Exited (1)`). Son journal montre un
  arrêt après un échec de sauvegarde RDB Redis (`No space left on device`, puis
  `MISCONF`). Redis a ensuite réussi une sauvegarde. Le conteneur worker existant
  a été relancé sans toucher à la base; `celery inspect ping` répond `pong` et
  les tâches périodiques reprennent.
- Le scanner ClamAV local a été démarré avec
  `infra/start-local-clamav.sh`. Depuis l’API, les commandes ClamAV répondent
  `PONG` et `stream: OK`. Après la fin de la session interactive, le processus
  temporaire s’est arrêté; le service utilisateur systemd
  `pedago-local-clamav.service` le garde maintenant actif et le redémarre en cas
  d’arrêt. Il est lié à l’interface passerelle Docker, pas au port LAN public.
  Le test confirme le transport du scanner, pas encore l’analyse complète du PDF
  utilisateur. Les signatures sont signalées comme anciennes; les actualiser
  avant le pilote.
- L’erreur `IMPORT_SCANNER_UNAVAILABLE` est maintenant affichée en français.
  Le test ciblé API client passe (2 tests) et le build frontend passe; la
  génération complète a pris 36,49 s.
- Le disque racine ne dispose que d’environ 858 Mo libres (arrondi à 100 %).
  `docker system df` ne trouve que 1,8 Mo de cache de build récupérable; les
  autres éléments récupérables sont des images, conteneurs et volumes. Aucune
  image ni donnée persistante n’a été supprimée. Une nouvelle saturation peut
  interrompre Redis et les traitements asynchrones.

## Suite UX et assistant — 6 décembre 2026

- Les anomalies identiques sont regroupées dans la revue d’import : le directeur
  voit une ligne par cause/intitulé avec le nombre de séances concernées, et un
  lien direct vers les rapprochements de modules. Les contrôles de calendrier
  et d’année renvoient l’Admin aux référentiels.
- Le contexte de conversation interprète un numéro court comme réponse à la
  demande précédente du numéro officiel de semaine. Le prompt serveur précise
  aussi qu’une question sur les modules non terminés ou leur progression n’a
  pas besoin de période sauf demande explicite.
- Les demandes usuelles sur les modules terminés et non terminés avec une seule
  classe visible passent directement par `list_modules`; les statuts viennent
  du serveur. Une ancienne question de semaine ne relance plus sa clarification
  après un changement de sujet. Une réponse par nom de classe continue toutefois
  une clarification de classe si l’assistant l’avait explicitement demandée.
- « Semaine à venir », « semaine prochaine » et « semaine suivante » sélectionnent
  la prochaine programmation officielle par ses dates enregistrées et lisent
  ses séances avec `get_schedule`. Aucun numéro ISO n’est calculé. S’il n’existe
  pas de semaine publiée à venir, l’assistant le dit sans inventer de cours.
  Aucun UUID ni identifiant de base n’est demandé à l’utilisateur.
- La revue des semaines garde la numérotation du planning : une réponse de 1 à
  53 après la question de clarification est transmise à l’assistant comme numéro
  de semaine officiel.
- État vérifié de la base de démonstration : l’année courante `2026-2027` est
  datée du 3 décembre 2026 au 3 février 2027 et aucun calendrier de semestre
  n’est enregistré. Ces paramètres expliquent respectivement l’alerte sur le
  planning officiel du 16 novembre et les avertissements de calendrier. Ne pas
  corriger les bornes à partir d’une supposition; l’Admin doit confirmer la date
  officielle de début et configurer les calendriers avant la recette.
- Compte Admin local actif : `admin@local.pedago-pilot.test`. Le mot de passe
  de test a été validé localement. Ces identifiants ne sont pas des accès de
  production et ne doivent pas être réutilisés après déploiement.
- Vérifications après ces changements : `manage.py check` sans problème, Celery
  worker `pong`, ClamAV `PONG`, build frontend réussi (23,24 s). Aucun envoi de
  PDF à DeepSeek n’a été lancé pendant ces contrôles.

## Limites avant mise en ligne

Le projet n’est pas encore prêt à recevoir les vraies données du pilote. Il
reste à configurer Vercel/Render/Neon, les domaines et cookies HTTPS, le stockage
privé partagé et persistant, les sauvegardes/restaurations réelles avec les
fichiers privés, et à actualiser les signatures ClamAV (base locale constatée
ancienne au 5 septembre 2026). Les conditions de traitement, région, rétention
et budget DeepSeek doivent être validés avant l’envoi de documents réels.

Ne pas réinitialiser la base locale pour rejouer les tests. Le rapport général
et les consignes de préparation sont dans
[`rapport-reprise-ui-mobile-motion-2026-12-03.md`](rapport-reprise-ui-mobile-motion-2026-12-03.md)
et [`DEPLOIEMENT_PILOTE.md`](DEPLOIEMENT_PILOTE.md).

## Modification d’un planning publié — 6 décembre 2026

- Dans `Planning hebdomadaire`, le Directeur voit **Modifier le planning publié**
  sur une semaine qui a une version officielle. Le panneau permet d’ajouter,
  modifier ou retirer des séances et de choisir un module officiel; un motif de
  modification est obligatoire.
- L’API `POST /api/v1/programmations/{id}/revisions/` reçoit un snapshot complet
  et l’identifiant de la version de base. Le serveur refuse une base périmée,
  vérifie les modules/enseignants et conserve l’immutabilité des versions.
  `POST /api/v1/programmations/{id}/versions/{version_id}/confirm/` publie les
  brouillons propres après un clic explicite du Directeur.
- Le contrôle des signatures lit maintenant `Declaration` par identité stable
  de séance. Une séance sans signature reste dans un brouillon révisable; une
  séance signée touchée passe à `A_VALIDER`. Après validation par le Directeur,
  son ancienne occurrence reçoit le marqueur de conflit; la nouvelle occurrence
  ne reçoit jamais la déclaration précédente. La résolution du conflit reste
  une action séparée et auditée.
- Le test de parcours crée de vraies déclarations signées, vérifie qu’une
  déclaration ne peut pas être injectée dans la requête de révision, valide et
  publie la version, puis clôt le conflit par l’API auditée.
- Contrôles exécutés : 4 tests assistant ciblés passent; le test de parcours de
  révision passe; Ruff passe; `manage.py check` passe; la génération OpenAPI
  valide avec 0 erreur et les 3 avertissements d’énumération déjà présents.
  Le build frontend de production passe. Le conteneur API local est reconstruit
  et répond HTTP 200 sur `/health/`; Vite a été relancé sur le port `4173`.
