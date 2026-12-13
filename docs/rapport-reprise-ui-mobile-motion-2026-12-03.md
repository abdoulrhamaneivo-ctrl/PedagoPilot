# PÉDAGO PILOT — Rapport de reprise UI mobile, motion et IA

Rapport initial : 3 décembre 2026; dernière mise à jour : 6 décembre 2026  
Périmètre : front mobile, backend local, parcours pédagogiques, fournisseur DeepSeek et préparation au pilote.

## État de la stack locale

- Front Vite lancé avec écoute LAN sur `0.0.0.0:4173`.
- API Django, PostgreSQL, Redis, Celery worker et Celery beat lancés via le projet Compose `pedago-local`.
- Le volume de données `pedago-local_postgres_data` a été réutilisé; aucune suppression ni remise à zéro n’a été effectuée pendant cette reprise.
- Contrôle `/health/` : HTTP 200 sur l’API et via le proxy Vite.
- L’IP Wi-Fi actuelle est `192.168.1.3`. `ALLOWED_HOSTS` et `CSRF_TRUSTED_ORIGINS` du `.env` local ont été ramenés à cette IP et aux origines localhost; une nouvelle adresse DHCP devra être ajoutée si elle change.
- La clé DeepSeek reste seulement dans `.env`; ne pas l’imprimer, l’ajouter à Git ou l’exposer au navigateur.
- GET `/models` DeepSeek : HTTP 200; modèle `deepseek-flash` présent.
- Appel réel de contrôle à DeepSeek Chat Completions : réponse reçue. Le contrôle n’a transmis aucune donnée de cours ou d’enseignant.
- Appel réel de contrôle fonctionnel : DeepSeek a renvoyé un appel d’outil `get_overview`; le contrôle ne contenait aucun identifiant ou résultat réel.
- ClamAV est lancé sur le pont Docker `172.17.0.1:3310`; `PING` renvoie `PONG` depuis l’API. La base antivirus active est ancienne (`28114`, 5 septembre 2026). `sudo freshclam` n’a pas pu être exécuté sans mot de passe sudo; le miroir officiel a également expiré lors d’une tentative non privilégiée. Le scanner répond, mais sa base doit être actualisée avant de compter sur sa détection antivirus.

## Adaptation de l’assistant DeepSeek

Avant la reprise, `backend/apps/assistant/llm.py` refusait tout fournisseur. L’assistant consomme désormais, côté serveur, les mêmes paramètres DeepSeek que l’analyse PDF (`IMPORT_LLM_PROVIDER`, `DEEPSEEK_API_KEY`, `IMPORT_LLM_MODEL`, délai). L’API du navigateur, les schémas de requête, les permissions et les outils métier restent inchangés.

L’adaptateur traduit les traces d’outils enregistrées en séquence `tool_calls` compatible avec l’API DeepSeek, puis reconstitue les résultats liés par identifiant d’appel. Les outils sont toujours limités au registre fermé et leurs arguments restent vérifiés par la couche métier. Toute réponse fournisseur invalide ou tout dépassement de quota produit un message générique, sans exposer la clé ou le détail technique au chat.

## Améliorations mobiles et micro-interactions

- La barre mobile garde des cibles tactiles d’au moins 48 px, tient compte des encoches et zones système iOS, et garde le contenu visible au-dessus de la navigation basse.
- Le changement de classe et le choix des jours utilisent des rails horizontaux à défilement tactile et arrêt doux (`scroll-snap`), sans défilement automatique.
- Les contrôles et suggestions du chat passent en une colonne sur petit écran; les conversations restent lisibles et défilables.
- Les animations déclenchées par survol sont réservées aux périphériques avec pointeur précis. Les boutons et sélections donnent un retour de pression court; `prefers-reduced-motion` reste appliqué.
- L’identité EMSP reste fondée sur le vert institutionnel et les accents jaune EMSP existants, avec des surfaces claires et des contrastes de statut; aucune palette concurrente ni photo décorative n’a été ajoutée.
- Aucun carrousel automatique ni son n’est ajouté : les rails tactiles sont pilotés par l’utilisateur et ne masquent pas les données.

| Composant / état | Retour visuel et timing | Easing | Son | Message communiqué |
|---|---|---|---|---|
| Bouton de soumission — idle | Couleur institutionnelle, libellé et icône stables | — | Aucun | Action disponible |
| Hover | Légère élévation et ombre, 140 ms; uniquement souris/pointeur fin | `--ease-out` | Aucun | Action interactive |
| Pressed | Retour à la base avec réduction à 98 %, 110 ms | `--ease-standard` | Aucun | Appui reçu |
| Loading | Bouton désactivé, spinner; texte d’état annoncé par `role=status`; pas de pourcentage inventé | Rotation discrète | Aucun | Traitement en cours |
| Success | Toast de succès uniquement après réponse positive du serveur, entrée 220 ms | `--ease-out` | Aucun | Modifications réellement enregistrées |
| Error | Toast/alerte avec bord rouge, formulation actionnable, entrée 220 ms | `--ease-out` | Aucun | Échec réel; aucune confirmation n’est suggérée |
| Toggle de navigation / jour | Fond actif et texte s’interpolent en 180 ms; défilement horizontal contrôlé | `--ease-out` | Aucun | Contexte sélectionné |
| Notification | Apparition en fondu et translation de 8 px, 220 ms; sortie 120 ms; statut annoncé | `--ease-out` | Aucun | Résultat de l’action et gravité |
| Like / favori | Aucun composant social « like » dans le produit. Si un favori métier est ajouté, utiliser une bascule pressée/retenue avec libellé et état ARIA, 180 ms | `--ease-out` | Aucun | Préférence personnelle, distincte d’un état métier |

Principes Disney utilisés avec retenue : anticipation via l’état de chargement avant le résultat; timing lisible; staging par une hiérarchie visuelle claire; squash-and-stretch réduit à une pression à 98 %; follow-through limité au toast après confirmation serveur. Pas de mouvement décoratif, de rebond spectaculaire ou de boucle permanente.

## Passe UI « CALM, FLUID & HUMAN » du 3 décembre

Références utilisées : les captures Linear, Minimal Dashboard et LoopAI fournies par Abdoulivo, plus leurs pages d’origine. Seuls leur hiérarchie, leur respiration, leurs séparateurs fins et leurs surfaces pastel ont été retenus; aucun écran ni jeu de données n’a été copié.

- Les KPI sont maintenant séparés par des filets discrets plutôt que des bordures répétées. Sur téléphone, ils passent en grille compacte à deux colonnes pour garder les chiffres visibles sans allonger inutilement la page.
- Les états « effectué » et « non effectué » des séances utilisent des fonds unis légèrement teintés. L’état sélectionné conserve un contraste marqué et un libellé; la couleur seule ne porte pas l’information.
- Les effets hover des cartes, choix de séance, filtres et liens ne s’activent que sur un pointeur précis. Les écrans tactiles ne gardent donc pas une apparence de survol après un appui.
- Les champs et choix Radix atteignent 44 px sur les appareils à pointeur tactile; les petites commandes internes du champ (effacement/reveal) ont aussi une cible agrandie.
- Les dialogues utilisent la hauteur dynamique de fenêtre et leur pied de page respecte la zone système basse; le dock de signature du délégué tient compte de la navigation mobile et des safe areas.
- Sur petit écran, les cellules de revue d’import ne créent plus un second panneau de défilement vertical; les actions de chargement et de revue prennent toute la largeur.
- Les faits de progression des modules restent regroupés sur trois colonnes sur téléphone, tandis que les filtres des modules et des déclarations s’empilent pour éviter les champs trop étroits.
- Les suggestions IA et liens contextuels gardent une cible tactile de 44 px; leur survol ne s’accroche pas sur tactile et le fil de discussion contient son propre overscroll.
- Les barres du graphique entrent en 460 ms avec une courbe « ease-out ». La préférence système de réduction du mouvement est lue et suivie pendant la session.
- Aucun carrousel, son, dépendance Motion, donnée fictive supplémentaire ou animation décorative permanente n’a été ajouté. Les transitions existantes restent en CSS. Le seul « like » n’existant pas dans le produit reste traité dans les principes généraux ci-dessus, pas ajouté au produit.

### Note de compatibilité Recharts pour la reprise

La documentation Recharts actuelle accepte `isAnimationActive="auto"` et indique que ce mode désactive l’animation avec la préférence système de réduction du mouvement. Le projet verrouille Recharts 2.15.3, dont les types locaux acceptent seulement un booléen. Pour conserver la compatibilité du projet et le comportement accessible, `HoursChart.tsx` emploie un petit hook `matchMedia` qui transmet un booléen et suit les changements de préférence. Ne remplacer ce hook par `"auto"` qu’après mise à niveau de Recharts et vérification des types réellement installés.

## Design émotionnel (Don Norman)

- **Viscéral** : première impression claire et institutionnelle; vert EMSP, surfaces chaudes très légèrement teintées, jaune réservé aux repères, typographie et espaces lisibles sur petit écran.
- **Comportemental** : une action principale visible, navigation basse pour les sections fréquentes, classe et jour changeables en un geste, suggestions IA tactiles, états loading/success/error fiables et messages concrets.
- **Réflexif** : chaque état « enregistré » repose sur une confirmation serveur; historique et périmètre restent visibles; l’identité EMSP rend le suivi appropriable par les directeurs et délégués sans transformer l’interface en tableau de bord générique.

## Passe supplémentaire — transitions visibles et conversation IA

### Ce qui change visiblement dans le front

- Chaque navigation entre pages utilise maintenant une seule entrée de 300 ms (fondu et déplacement vertical court). J’ai retiré l’ancienne animation en cascade des sections afin de ne pas superposer deux entrées sur chaque page.
- L’en-tête de chaque page ressort maintenant comme une surface blanche bordée, avec un repère vertical vert EMSP. La page Assistant a en plus une bordure supérieure verte, un encart jaune de contexte et une hiérarchie de conversation plus nette.
- La navigation latérale anime son repère de sélection et donne un retour de pression. Les effets de survol restent réservés à une souris; les liens d’alerte suivent la même règle.
- Les messages utilisateur et assistant arrivent de côtés opposés. Pendant une vraie requête, l’indicateur animé « DeepSeek consulte les données autorisées… » reste limité à l’état de chargement. `prefers-reduced-motion` désactive les mouvements non essentiels.
- Les menus utilisateur et les dialogues ont une entrée courte qui part de l’ancrage Radix du menu, avec un retour de pression sur les commandes de fermeture ([documentation Dropdown Menu Radix](https://www.radix-ui.com/primitives/docs/components/dropdown-menu)).
- Le navigateur local a montré `/app/assistant` avec ce nouveau cadrage et le contexte de classe. L’aperçu vérifié était le mode hors ligne; aucune question ni action métier n’a été envoyée depuis le navigateur durant cette vérification.

La tentative d’ajout de `motion` n’a pas abouti à cause du `ECONNRESET` du registre npm déjà observé. Aucun paquet n’a été ajouté; les transitions sont faites en CSS natif. Il n’y a ni carrousel automatique, ni animation décorative permanente, ni son.

### Cause exacte du message IA de la capture

La conversation concernée avait déjà une classe autorisée sauvegardée. Pourtant, le message système envoyé au modèle ne contenait pas ce périmètre. Après que l’utilisateur a répété le nom de la classe, le garde-fou numérique traitait les chiffres d’un niveau ou d’un intitulé de classe comme des chiffres statistiques, puis remplaçait la réponse par « Je ne peux pas confirmer ce chiffre… ».

Le correctif est limité à l’assistant web :

- Le traitement récupère la conversation et son périmètre autorisé actuel, puis transmet au modèle les noms de classe, filière, niveau et année connus du serveur, plus l’identifiant d’année requis pour `get_schedule`. Le client ne peut pas élargir ce contexte.
- Le prompt demande de réutiliser la classe unique déjà sélectionnée; si la période manque, il demande seulement le numéro du planning ou des dates explicites, sans calcul ISO.
- Le garde-fou laisse passer ces libellés exacts comme noms propres, mais continue à exiger des faits d’outil pour tout chiffre de progression.
- L’interface rappelle que la classe est déjà sélectionnée et indique directement quelle période fournir.

Une régression couvre ce scénario et vérifie qu’un chiffre statistique sans preuve reste bloqué. Le fil existant n’est pas réécrit automatiquement; une nouvelle réponse est produite au prochain message.

Le backend n’ayant pas de montage de code dans Compose, le conteneur API tournait encore avec l’ancienne image. Après les tests, l’image a été reconstruite et seul le conteneur API recréé; DB, volumes et données sont restés en place. Le code de l’image contient maintenant le contexte de classe et l’identifiant d’année.

## Vérifications

- `npm run typecheck` : réussite après la passe UI.
- `npm test` : 4/4 réussis au passage final. Un lancement isolé a ponctuellement dépassé le timeout de 5 s du smoke test de navigation; le rerun seul a passé en 3,9 s. Le premier passage de cette reprise avait aussi révélé des accolades CSS surnuméraires et l’incompatibilité de type Recharts; les deux ont été corrigées avant le build final.
- `npm run build` : réussite après la passe UI, 2 286 modules transformés.
- Vérification navigateur locale : passage en aperçu hors-ligne, puis chargement du tableau de bord Directeur, de ses KPI, graphique, journées et séances de démo. Aucune signature, déclaration ou mutation métier n’a été envoyée.
- Vérification responsive visuelle : aperçu local en largeur téléphone avec navigation basse visible; aucun débordement horizontal apparent. Capture avant/après exportable non créée.
- Suite pytest assistant : 101/101 réussis avec `IMPORT_LLM_PROVIDER=disabled` pour les tests qui vérifient le comportement par défaut.
- `manage.py check` : réussite dans le conteneur API.
- Tests ciblés de l’adaptateur DeepSeek : 5 réussis.
- Ruff sur l’adaptateur et ses tests : réussite.
- `npm install motion` de la passe précédente : connexion au registre npm réinitialisée (`ECONNRESET`). Aucune dépendance n’a été ajoutée; les améliorations de cette passe restent en CSS et API navigateur.
- Passe supplémentaire : `npm run typecheck` réussi; dernier `npm run build` réussi (2 286 modules transformés). Le premier `npm test` a eu un délai dépassé à 5 s dans le smoke test du tableau de bord; le relancement complet au repos a réussi, 4/4.
- Backend : `test_services_ep10.py` et `test_domain_ep10.py` réussis, 37/37; cela inclut le scénario de classe déjà connue et les règles de preuve des chiffres. `manage.py check` dans l’API : aucun problème. Le test a utilisé une base temporaire PostgreSQL reliée au service local; les données pilote n’ont pas été réinitialisées.
- La suite backend a été lancée depuis `backend/.venv` (Python 3.14) en passant les paramètres de connexion nécessaires au processus de test. Ni clé DeepSeek ni mot de passe n’ont été affichés dans la sortie.
- Ruff : contrôle et format des fichiers backend de l’assistant réussis après correction du branchement du contexte.
- La validation finale DeepSeek figure dans la section « Correctifs IA et validation réelle » ci-dessous; elle remplace cette note initiale, rédigée avant l’essai de bout en bout.
- Configuration API après reconstruction : fournisseur `deepseek`, modèle `deepseek-flash`, clé présente (valeur non affichée). Contrôle HTTP local : front `/app/assistant` HTTP 200; API `/health/` HTTP 200.

## Correctifs IA et validation réelle

Le test de la conversation a révélé trois causes cumulées : le modèle redemandait une classe déjà fixée dans la conversation; les appels `get_overview` comparaient des UUID reçus en texte à des UUID Python et refusaient donc la classe pourtant autorisée; enfin, le garde-fou rejetait certains totaux valides à zéro quand l’unité était séparée par la ponctuation ou précédait le nombre.

- Si les deux derniers messages utilisateur forment une demande hebdomadaire sans dates ni numéro officiel et que la conversation porte exactement sur une classe autorisée, le serveur demande directement la période attendue. Il ne rappelle pas le modèle pour cette simple clarification. Une question générale sur les séances ne déclenche pas cette demande.
- `get_overview` convertit les identifiants validés en UUID avant de comparer le périmètre verrouillé. La correction accepte la classe épinglée et n’élargit pas le périmètre.
- Le prompt v4 impose les chiffres arabes et les unités directement après les valeurs; il demande de ne pas écrire « zéro », « nul » ou d’inventer pourquoi une période ne contient pas de données. Le validateur reconnaît aussi une unité immédiatement avant la valeur ou après une ponctuation de liste; tout chiffre sans preuve reste refusé.
- Un véritable appel DeepSeek a ensuite traversé le service complet avec la période du PDF du 16 au 21 novembre 2026. Résultat : état `termine`, source `get_overview`, réponse chiffrée fondée sur les indicateurs retournés. Les indicateurs de cette classe pour cette période sont à zéro dans les données actuellement publiées; le modèle précise que les données ne permettent pas d’en déduire la cause.
- La conversation et ses journaux temporaires ont été créés dans une transaction de test puis annulés; aucune donnée de test n’a été conservée.
- Vérifications finales : 49 tests ciblés assistant/outils réussis; Ruff réussi; `manage.py check` sans erreur; API et front HTTP 200; configuration chargée `deepseek` / `deepseek-flash`, clé présente sans l’afficher.
- Le navigateur local confirme une animation de navigation de 300 ms et montre le nouveau bandeau qui indique que la classe est déjà sélectionnée et qu’il faut seulement préciser la période. La capture statique ne montre pas la transition elle-même.

## Suite / limites connues

- Le navigateur de contrôle a utilisé l’aperçu hors-ligne prévu par le produit. Il n’a pas tenté de connexion ni d’écriture vers le backend pour cette vérification visuelle.
- L’adresse LAN actuelle est `192.168.1.3`; elle peut changer par DHCP. Depuis un autre appareil du même réseau, l’interface est disponible sur `http://192.168.1.3:4173`. Le test CSRF via cette origine atteint la validation du formulaire (HTTP 400 attendu pour un corps vide), sans rejet d’origine.
- Le `.env` local contient les variables nécessaires à Compose; leur présence a été vérifiée par le démarrage/recréation de l’API sans afficher ni copier leur contenu. Ces secrets locaux ne doivent pas être réutilisés en production.
- La base ClamAV indiquée dans l’état de stack plus haut est datée du 5 septembre 2026. Actualiser les signatures avant de compter sur un scan antivirus pour une recette officielle.
- Les captures de référence servent à la direction visuelle, mais aucun fichier de capture locale avant/après n’a été généré pour cette passe.

## Fichiers de cette reprise

- `backend/apps/assistant/domain.py`
- `backend/apps/assistant/services.py`
- `backend/apps/assistant/tests/test_domain_ep10.py`
- `backend/apps/assistant/tests/test_services_ep10.py`
- `backend/apps/assistant/tests/test_llm_deepseek.py`
- `frontend/index.html`
- `frontend/src/styles/tokens.css`
- `frontend/src/layouts/AppShell.module.css`
- `frontend/src/components/navigation/AppSidebar.module.css`
- `frontend/src/components/navigation/MobileNavigation.module.css`
- `frontend/src/components/navigation/ClassQuickNav.module.css`
- `frontend/src/components/ui/Button.module.css`
- `frontend/src/components/ui/Card.module.css`
- `frontend/src/components/ui/IconButton.module.css`
- `frontend/src/components/forms/FormField.module.css`
- `frontend/src/components/overlays/Overlay.module.css`
- `frontend/src/components/data-display/MetricDisplay.module.css`
- `frontend/src/components/charts/HoursChart.tsx`
- `frontend/src/features/dashboard/DirectorDashboardPage.module.css`
- `frontend/src/features/dashboard/DelegateDashboardPage.module.css`
- `frontend/src/features/imports/ImportsPage.module.css`
- `frontend/src/features/planning/PlanningPage.module.css`
- `frontend/src/features/modules/ModulesPage.module.css`
- `frontend/src/features/declarations/Declarations.module.css`
- `frontend/src/features/assistant/AssistantPage.module.css`
- `frontend/src/components/navigation/AppHeader.module.css`
- `frontend/src/components/navigation/Breadcrumbs.module.css`
- `frontend/src/components/navigation/PageHeader.module.css`
- `frontend/src/components/navigation/UserMenu.module.css`
- `frontend/src/components/data-display/MetricDisplay.tsx`
- `frontend/src/layouts/AppShell.tsx`
- `frontend/src/styles/globals.css`
- `frontend/src/components/feedback/Alert.module.css`
- `frontend/src/components/data-display/DataTable.module.css`
- `frontend/src/features/administration/Administration.module.css`
- `frontend/src/features/reports/ReportsPage.module.css`
- `frontend/src/components/data-display/WeekDayStrip.module.css`
- `frontend/src/app/providers/ToastProvider.module.css`
- `frontend/src/features/assistant/AssistantPage.tsx`
- `.env.example`
- `.env` (configuration locale : ajout de l’IP LAN courante aux hôtes et origines CSRF de confiance; secrets inchangés)

Références : [DeepSeek Chat Completions API](https://api-docs.deepseek.com/api/create-chat-completion/), [W3C — Animation from Interactions](https://www.w3.org/WAI/WCAG22/Understanding/animation-from-interactions), [Motion — React accessibility](https://motion.dev/docs/react-accessibility).

## Correction « Créer et rattacher » et préparation au déploiement — 3 décembre

### Cause et correction

La création d’un module est permise au Directeur dans le périmètre de sa classe.
Le service verrouillait cependant les lignes à travers un queryset scindé par
les jointures de périmètre. PostgreSQL refuse `SELECT FOR UPDATE` sur ce type de
requête avec `DISTINCT`, ce qui retournait l’erreur serveur générique visible
dans la capture. Le service verrouille maintenant la ligne de classe non
archivée, vérifie ensuite que la classe appartient toujours au périmètre du
Directeur et utilise ce verrou de classe pour sérialiser les créations et
préserver l’idempotence. La saisie « 30 heures » est envoyée comme `1800`
minutes, l’unité persistée par l’API.

Un test de régression appelle l’endpoint Directeur, vérifie le volume en minutes,
renvoie la même requête et confirme que le module et son audit ne sont créés
qu’une seule fois; il vérifie aussi qu’une classe hors périmètre reste masquée en
404. La première exécution locale du test a également mis en évidence une
dépendance Redis inaccessible depuis le processus de test (erreur pendant le
throttling, avant l’action métier). Avec Redis local configuré sur le port
Compose actif, le test API réussit.

Fichiers concernés : `backend/apps/referentiel/services.py` et
`backend/tests/test_referentiel_ep2.py`.

### Nettoyage de préparation

- Le mode Django `dev` ne démarre plus avec une clé secrète de secours connue; il
  exige `SECRET_KEY` explicite.
- Vite n’émet plus de source maps dans les assets du build.
- `.gitignore` ignore les dépendances Node, le build front et les fichiers
  TypeScript incrémentaux.
- `.github/workflows/frontend.yml` exécute `npm ci`, Vitest et le build sur les
  changements front.
- L’audit de ce qui manque encore avant hébergement est dans
  `docs/DEPLOIEMENT_PILOTE.md`. Le Compose existant est explicitement local et
  démarre Django avec `runserver`; il n’a pas servi à un déploiement.

## Reprise backend et recette locale — 6 décembre 2026

### Corrections et parcours validés

- La création d’un module par le Directeur conserve le verrouillage de classe
  corrigé le 3 décembre. Un nouveau test intégré suit maintenant le parcours
  API : création à `1800` minutes, rattachement à la détection d’import, revue
  humaine, confirmation de programmation, création de la fiche enseignant et
  association du professeur aux séances et au module.
- Après chaque lot de séances signé, le Directeur actif de la classe reçoit une
  alerte **dans l’application** avec la date et le nombre de séances. La clé
  stable évite les doublons lors d’un renvoi idempotent. L’alerte n’inclut ni
  noms, ni observations, ni IP; son action ouvre le suivi de la classe.
- Le rappel de 18 h dépend maintenant de la présence d’une séance dans le
  planning officiel pour cette date. Le moteur ne déduit plus les jours de
  cours du seul jour de semaine; une journée officiellement planifiée le
  week-end est traitée, et aucune alerte n’est émise sans séance.
- Les appels sortants des fournisseurs IA exigent HTTPS et un hôte autorisé; les
  redirections hors de ces hôtes sont refusées. Le chemin OpenRouter ne tente
  plus d’appeler la méthode de suivi réservée à NVIDIA sur une réponse 202.
  Un vrai appel DeepSeek minimal via l’API locale a répondu `OK` avec le modèle
  `deepseek-flash`, sans document ni donnée d’étudiant.
- Les règles déjà actées pour classe(s) multiples, années académiques ouvertes,
  dates explicites de semaine, jours sans cours, fermeture manuelle du semestre,
  déclaration signée, fin/réouverture de module et révision de planning sont
  couvertes par les tests métier et d’intégration existants.

### Résultats vérifiés

- Backend PostgreSQL : **664 tests passés** en 345,87 s. Après les derniers
  ajustements de typage et de contrôles, **97 tests ciblés passés** en 128,01 s.
- Front : **4 tests passés**; `tsc -b && vite build` réussi, sans source maps.
- Qualité backend : `ruff check .`, `mypy apps` (142 fichiers) et Bandit passent;
  `pip-audit` n’a trouvé aucune vulnérabilité connue.
- `makemigrations --check --dry-run` ne trouve aucun changement manquant;
  l’OpenAPI est valide (0 erreur) et le fichier correspond au snapshot.
- `manage.py check` est propre. `check --deploy` termine sans erreur mais garde
  un avertissement HSTS à traiter après validation du domaine HTTPS et trois
  avertissements de nommage d’énumérations OpenAPI.
- La migration additive des alertes est appliquée sur la base locale; la liste
  `alerts.0001` à `alerts.0005` est cochée. PostgreSQL utilise toujours le volume
  `pedago-local_postgres_data`; aucune donnée ni volume n’a été effacé.
- Front et API répondent HTTP 200. API, PostgreSQL, Redis, worker et beat sont
  actifs. L’API reste publiée seulement sur localhost; l’accès d’un téléphone
  passe par le proxy Vite sur le LAN.

### Limites avant hébergement

Le pilote n’est pas déployé. Il reste à valider le domaine HTTPS, HSTS et les
cookies de production, le stockage privé partagé et persistant, les services
Render/Neon/Vercel, la politique de traitement/région/rétention DeepSeek,
l’actualisation des signatures ClamAV et une sauvegarde/restauration réelle des
données avec les fichiers privés. Les tests de restauration synthétiques n’ont
pas été exécutés sur la base locale pour préserver son état.

## Assistant IA et nettoyage de l’aperçu — 6 décembre 2026

- L’assistant est atteignable depuis le bouton du bandeau sur grand écran et
  depuis la navigation basse sur téléphone, pour les rôles Directeur et
  Délégué. L’Admin reste exclu comme dans la règle API.
- L’écran montre trois questions courtes, le nom de la classe active et des
  sources reformulées. Les notes de développement, l’identifiant technique de
  conversation et le contenu brut des outils ne sont plus montrés.
- Le flux de réponse vérifie le type SSE, gère les retours CRLF et la dernière
  trame du flux, et refuse un flux sans réponse ou sans événement de fin. Une
  erreur transitoire propose de réessayer avec la même clé d’idempotence pour
  éviter une seconde question enregistrée.
- L’entrée d’aperçu hors ligne, le sélecteur de rôle de démonstration et les
  bannières correspondantes ont été retirés du parcours visible. La connexion
  utilise uniquement le serveur et les réponses ne proviennent pas des fixtures
  d’aperçu.
- Validation de cette reprise : **8 tests front** et **5 tests d’intégration
  assistant backend** passent; `npm run build` réussit.

L’application n’a pas été connectée à une session utilisateur dans le
navigateur pendant cette reprise. Le contrat SSE et le parcours d’interface ont
été testés avec des données de test; le fournisseur DeepSeek doit rester
configuré côté serveur avant une recette réelle. Aucune clé ni donnée de classe
n’a été utilisée pour ces tests.
