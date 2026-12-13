# Notes de reprise — assistant pédagogique

## Suivi de bilan hebdomadaire — 13 décembre 2026

- Le résumé « semaine » est maintenant présenté en synthèse quotidienne, regroupée par module,
  enseignant et statut, avec les durées en heures. Le total inclut aussi les séances partielles,
  annulées et reportées; les lignes ne sont plus répétées une par une quand la demande est un bilan.
- Une relance telle que « les ont tous été effectués ? » après un bilan hebdomadaire est reconnue
  comme une question sur les séances du bilan précédent. Le backend relit les déclarations de la
  même période avec `list_sessions`, puis répond depuis les statuts frais et le périmètre autorisé.
  Il distingue les séances effectuées, non effectuées, non renseignées, annulées, reportées et
  partielles. Une séance sans déclaration n’est jamais décrite comme effectuée.
- Lorsqu’une date ou période est explicitement donnée dans la question de statut, l’assistant
  consulte cette période au lieu de reprendre le bilan précédent. Les demandes générales restent
  transmises à DeepSeek; le correctif cible l’intention de suivi et ne remplace pas le modèle.
- Changements : `backend/apps/assistant/services.py`. Ruff et `py_compile` passent; `manage.py
  check` passe; `/health/` répond `status: ok`. L’image `api` a été reconstruite et redémarrée;
  la base et ses volumes ont été préservés. Aucun test automatisé n’a été lancé.

## État actuel

L’assistant utilise DeepSeek pour interpréter la demande et les outils serveur en lecture seule
pour les faits du périmètre autorisé. Les outils restent la source de vérité pour les modules,
les séances, les plannings et les indicateurs. Une relance sur le résultat immédiatement précédent
peut réutiliser ses faits; une nouvelle classe ou période doit déclencher une consultation adaptée.

## Correctif du bilan de semaine — 13 décembre 2026

- `services.py` route désormais une demande telle que « fais-moi un résumé de la semaine » vers
  `get_schedule` pour la semaine courante, et les références « semaine 4 » vers le numéro officiel
  du planning de l’année académique de la classe. Les demandes avec date, semaine précédente ou
  semaine prochaine gardent leur période explicite.
- Après récupération du planning, le bilan hebdomadaire est assemblé directement à partir des
  séances officielles et de leur statut de déclaration. Il donne la période, le volume prévu en
  heures, les comptes effectué/non effectué/sans déclaration, puis les cours groupés par jour.
  Cela évite que la reformulation du LLM fasse échouer le garde-fou numérique et affiche le refus
  générique alors que les séances existent. Le LLM reste utilisé pour les autres demandes.
- `domain.py` normalise aussi les quantités françaises écrites en toutes lettres (0 à 99) en
  chiffres avant le contrôle d’étayage; celles-ci sont vérifiées contre les mêmes faits d’outils.
- `llm.py` rappelle le traitement des bilans hebdomadaires et incrémente la version du prompt.
- Ruff, compilation Python, `manage.py check` et `/health/` ont réussi après reconstruction et
  redémarrage du conteneur API. Aucun test automatisé n’a été lancé pour ce correctif.
- Environnement local relancé pour la recette : API sur `127.0.0.1:8000`, frontend Next.js sur
  `127.0.0.1:3000`; `/pedago/connexion` redirige vers `/auth/split/login` et aboutit en HTTP 200.

## Réponses générales et données pédagogiques — 13 décembre 2026

- L'orchestration ne traite plus seulement le résumé hebdomadaire. Les questions évidentes sur les
  modules/progression, les alertes, les séances sans déclaration et le bilan de classe sont routées
  vers les outils de consultation adaptés. Les dates relatives de semaine et les jours nommés
  utilisent les dates civiles d'Abidjan et le calendrier officiel.
- Si DeepSeek renvoie une formule générique après que les outils ont fourni des faits, le serveur
  compose une réponse lisible à partir de ces résultats, avec les durées en heures et sans inventer
  de valeur. Une courte demande de reformulation (« en heures ? ») peut réutiliser les faits du tour
  précédent uniquement pour ce changement de présentation. Les synthèses restent limitées au
  périmètre de classe autorisé.
- Si le modèle renvoie un refus générique sans résultat d'outil, l'orchestrateur lui demande une
  seule reformulation interne orientée vers l'intention et l'historique. S'il échoue encore, le
  chat demande une précision courte au lieu d'afficher « je ne peux pas confirmer ce chiffre ».
  Les questions ordinaires et d'aide produit restent traitées par DeepSeek.
- `llm.py` utilise `assistant-v14-general-chat`; `services.py` contient le routage et les
  réponses de secours factuelles. Il faut reconstruire l'image Docker `api` après toute modification
  de ces fichiers pour charger le code dans l'environnement local.
- Ruff et la compilation Python passent sur les trois fichiers assistant modifiés. Le contrôle
  Django passe et `/health/` répond OK après reconstruction de l'API. La vérification mypy ciblée
  complète remonte des erreurs de typage existantes dans plusieurs apps Django et quelques attributs
  de clés étrangères dans `services.py`; aucun test automatisé n'a été lancé pour ce correctif.

## Changements récents

- `api/urls.py` expose maintenant la liste privée `GET assistant/conversations/?classe_id=<uuid>` et la lecture `GET assistant/conversations/<uuid>/`. `services.lister_conversations` limite les résultats à 30, filtre le propriétaire et la classe, et masque les conversations dont l’un des périmètres historiques a été révoqué. `services.lire_conversation` renvoie au plus les 200 derniers messages.
- Les serializers de lecture omettent les messages outil et les arguments/contenus bruts; seul le rôle, le texte utilisateur/final, l’horodatage et les noms des outils utilisés comme provenance sont exposés au propriétaire. La route de détail réutilise la validation d’accès de `_get_conversation`.

- `llm.py` explicite les statuts de module et l’usage du dernier résultat pour les suivis courts.
- `tools.py` ajoute une synthèse des modules ouverts et des clôtures exceptionnelles, avec le cumul
  d’heures restantes calculé côté serveur. `TERMINE` et `CLOTURE_EXCEPTIONNEL` sont clos; seule
  une clôture normale compte comme module terminé au volume.
- `services.py` donne au contrôle des nombres les faits de la question actuelle ou, si elle n’a pas
  consulté d’outil, ceux du dernier tour utile. Un premier texte rejeté est soumis une fois à DeepSeek
  pour reformulation avant de montrer le message de secours. La source du tour précédent est conservée
  pour qu’un suivi fondé sur ces faits affiche toujours sa provenance. Les questions de catalogue
  évidentes (« quel classe fait le UML ? », module, cours, matière, programme) consultent maintenant
  `list_modules` de la classe de la conversation avant de demander à DeepSeek de rédiger; les demandes
  avec date ou période continuent vers les outils de planning.
- Les faits numériques du tour précédent ne sont réutilisés que pour une reformulation d’unité courte
  (« en heures ? », « en terme d’heure ? »). Une nouvelle question sur l’état actuel doit appeler les
  outils à nouveau; cela évite qu’un chiffre ancien soit présenté comme actuel.
- `llm.py` utilise le prompt `assistant-v10-chat-grounded` (27 caractères), qui distingue le
  catalogue des séances datées et ajoute un contexte d'aide produit pour les salutations et questions
  d'usage. Les chiffres de classe restent vérifiés par les outils; `domain.py` laisse passer les
  nombres servant seulement à structurer une explication (« de deux façons »).
- `domain.py` normalise les nombres des dates ISO et horaires, traite « un/une » comme article dans
  une phrase ordinaire et accepte les conversions exactes minutes/heures.
- `frontend/src/features/modules/ModulesPage.tsx` consomme `taux_effectue` comme un pourcentage déjà
  exprimé entre 0 et 100. La barre conserve maintenant sa largeur décimale et l’écran explique les
  heures planifiées déjà écoulées et les heures futures déjà inscrites.
- `frontend/src/features/dashboard/DelegateDashboardPage.tsx` empêche la préparation et la signature
  d’une séance avant son heure de début à Abidjan; les séances futures restent visibles avec leur
  heure de disponibilité. L’API garde le contrôle final et renvoie un message français.

## Vérification faite

- `python3 -m py_compile` sur `services.py`, `llm.py` et `test_services_ep10.py` : réussi.
- Ruff a validé les fichiers assistant modifiés.
- Les tests ciblés de routage UML, reformulation d’unité et non-réutilisation d’un chiffre ancien :
  3 réussis.
- La question exacte « quel classe fais le uml » a été exécutée avec DeepSeek et l’outil `list_modules`;
  la réponse a correctement identifié UML comme module de la classe sélectionnée. La conversation de
  vérification a été annulée dans une transaction : aucun message de test n’a été conservé.
- `/health/` répond `status: ok`; le frontend local répond HTTP 200.
- Des échanges DeepSeek réels avaient aussi vérifié la progression, le suivi « en heures » et le
  planning à venir, avec annulation des conversations de diagnostic. La suite complète n’a pas été
  relancée pour cette correction.
- Pour la révision conversationnelle v10, le test de salutation, le garde-fou numérique et les
  rendus PDF ciblés passent (9 tests). Un essai DeepSeek direct sur « salut » répond sans appel
  d'outil et passe `reponse_numerique_etayee`.

## Routage des périodes naturelles — 12 décembre 2026

- `services.py` reconnaît les périodes courantes et relatives (« semaine à venir », « semaine
  dernière », « cette semaine », « demain », date ISO et date française) et résout les bornes à
  partir de `timezone.localdate()`. Il interroge le planning officiel par date explicite, sans
  calculer un numéro de semaine ISO. Une précision de numéro donnée après la clarification d’une
  période hebdomadaire est reliée à la classe déjà autorisée de la conversation.
- Les questions de catalogue telles que « quel module fait l’UML » appellent l’outil de modules;
  les questions sur le programme daté déclenchent l’outil de planning. Le modèle formule ensuite
  une réponse naturelle à partir des données consultées. Les chiffres métier restent contrôlés par
  le garde-fou et les outils; les réponses d’erreur provider ne remplacent plus inutilement une
  reformulation de nombre qui n’a pas pu être vérifiée.
- Vérification ciblée finale : 117 tests réussis dans les parcours assistant, import, progression,
  examens et rapports. Un test de bout en bout DeepSeek emploie uniquement une question naturelle
  et un planning factice; il confirme le choix de `get_schedule` puis une réponse exacte de la
  semaine, du cours, du jour et des heures. Ne pas transmettre de PDF ni de données réelles à un
  fournisseur pour ces contrôles.

## Repères pour la suite

- Les garde-fous et le contexte métier se trouvent dans `domain.py`, `services.py`, `llm.py` et
  `tools.py`.
- `AssistantPage.tsx` crée une conversation avec la seule classe active. Une question catalogue
  répond donc pour cette classe; une recherche comparant plusieurs classes doit d’abord étendre
  explicitement le périmètre autorisé de la conversation et l’interface.
- Conserver la vérification des quantités métier avec des faits issus des outils. Ne pas assimiler
  une formulation structurelle (« de deux façons ») à un chiffre de progression.
- Lors d’un changement du prompt, garder `PROMPT_VERSION` à 32 caractères maximum : la colonne
  `message_ia.version_prompt` est limitée à cette taille.
