# Note de reprise — calendrier, navigation par classe et essais LLM

État au 3 décembre 2026. Cette note sert à reprendre le travail sans relire les échanges précédents.

## Changements réalisés

- Année académique et semestre peuvent rester ouverts sans date de fin. La date de fin du semestre est fixée par l’action Admin « Clôturer » et l’action est auditée.
- Le formulaire de calendrier sépare les jours fériés des journées de classe sans cours (conférence, sortie, fermeture). Les bornes de date se calent sur l’année académique de la classe sélectionnée.
- Les semaines restent attachées aux dates et numéros présents dans les plannings; aucune date de fin d’année ni semaine ISO n’est générée.
- L’import reçoit les jours sans cours; une séance qui apparaît ce jour-là déclenche l’anomalie V12 pour revue humaine.
- Le frontend garde une classe active dans le rail de navigation; les requêtes des écrans de classe sont filtrées par ce contexte. L’assistant ouvre une conversation rattachée à la classe choisie et la réinitialise au changement de classe.
- Le backend refuse les outils de l’assistant qui demandent des classes hors de la classe liée à la conversation; les rapports générés reçoivent aussi le filtre de classe.
- L’adaptateur direct DeepSeek de l’import utilise `deepseek-flash` avec texte, tableaux, coordonnées et rendus de pages extraits localement. La sortie reste une proposition soumise aux validateurs et à la revue humaine. L’usage est facturé par jeton; la page d’import indique les contenus transférés.

## Démarrage local observé

Le projet Compose actif porte le nom `pedago-local`. Le volume PostgreSQL existant a été conservé; aucune remise à zéro n’a été exécutée dans ce tour. Pour le relancer :

```sh
docker compose --project-name pedago-local --env-file .env -f infra/docker-compose.yml up -d --build
docker compose --project-name pedago-local --env-file .env -f infra/docker-compose.yml exec -T api python manage.py migrate --noinput
```

Le frontend Vite est actuellement servi sur le port 4173, accessible sur le réseau local via l’adresse LAN de la machine. ClamAV est lancé depuis `infra/start-local-clamav.sh` et écoute sur l’interface passerelle Docker au port 3310; laisser ce processus actif pendant les essais PDF.

## DeepSeek direct — analyse réelle du PDF fourni

Le `.env` local est réglé sur `IMPORT_LLM_PROVIDER=deepseek`, `IMPORT_LLM_MODEL=deepseek-flash`; la présence de `DEEPSEEK_API_KEY` a été confirmée sans afficher sa valeur. L’API et le worker ont été reconstruits avec ce réglage. Les erreurs d’appel ne relancent pas automatiquement une inférence; un nouvel essai manuel crée une nouvelle requête. Aucun repli fournisseur n’est configuré.

L’utilisateur demande l’essai réel de son seul PDF fourni (`FS_MENUM_Emploi_du_temps__DSER 3 S5 Semaine 01 (2).pdf`) via l’API DeepSeek directe. Le PDF a une couche texte; l’inspection locale a trouvé 1 page, 1 221 caractères, 70 fragments tabulaires et un rendu de 107 Ko. Le modèle a reçu le texte, les tableaux, les coordonnées et l’image rendue de la page; le PDF original n’a pas été envoyé. L’analyse locale repère 21 mentions possibles de noms; elles ne sont pas masquées. DeepSeek facture les jetons et ses conditions demandent à l’intégrateur de disposer des droits/base légale nécessaires et d’informer les utilisateurs. L’appel réel a réussi; aucun repli ni retry automatique n’est configuré.

Le test direct modèle n’a pas créé d’import dans la base. Pour tester le parcours d’import UI, se connecter avec un compte Directeur ou Délégué autorisé, puis téléverser le même fichier. L’Admin plateforme ne peut pas importer. La classe active est visible dans le scope Directeur, mais son catalogue contient actuellement zéro module; préparer les deux modules du PDF dans le référentiel avant d’attendre un rattachement reconnu. La sortie IA ne publie jamais le planning. L’exactitude détaillée reste à vérifier humainement; ne pas généraliser l’autorisation à d’autres fichiers.

## Vérifications exécutées / à reprendre

- Front : `cd frontend && npm run build` — réussi après le changement de fournisseur et de l’avertissement d’import; `/app/imports` répond 200 sur le serveur local.
- Django : `manage.py check` et `makemigrations --check --dry-run` — réussis après migration.
- Migration `referentiel.0006_remove_anneeacademique_annee_academique_date_range_valid_and_more` — appliquée à la base active.
- OpenAPI : généré avec validation; 0 erreur, 3 avertissements de nommage d’enums existants.
- L’API et le worker ont été reconstruits avec l’adaptateur DeepSeek; le conteneur PostgreSQL et son volume n’ont pas été modifiés. `/health/` répond 200, `manage.py check` ne signale aucun problème, et ClamAV est actif et joignable depuis l’API.
- Un appel réel unique à l’API DeepSeek a réussi sur le PDF fourni : modèle `deepseek-flash`, 9 871 ms, 8 936 jetons d’entrée et 2 695 de sortie. La réponse est passée dans `validate_canonical_result` après remplacement serveur du SHA-256.
- Résumé canonique : L3 DSER 3, semestre 5, année 2026–2027, semaine 1, dates du 16 au 21 novembre 2026; 20 cours totalisant 35 h, du lundi au vendredi; deux modules extraits, sans anomalie LLM. Le PDF présente les libellés sur plusieurs lignes/cellules (`GESTION DE` / `PROJET EN` / `MARKETING` et `DROIT DU` / `NUMERIQUE`); le test local confirme leur présence dans le tableau.
- Ce test a appelé le vrai fournisseur, mais n’a pas créé de document d’import ni de séance en base. La revue de chaque cellule et la précision ≥95 % restent à mesurer. Le catalogue de modules de la classe active est vide; le référentiel doit être complété pour reconnaître les modules lors du flux applicatif.
- Coût indicatif à partir des jetons retournés et des tarifs publics actuels, sans remise cache : environ 0,003 USD en heures creuses ou 0,006 USD en heures pleines. Vérifier le montant exact dans la console DeepSeek.
- Ruff sur les modules concernés : à relancer après l’ajout de l’adaptateur DeepSeek.
- La suite antérieure a réussi 229 tests backend; ces tests simulent le fournisseur et ne remplacent pas l’appel réel au PDF fourni.
- Vérifier l’API avec `curl http://127.0.0.1:8000/health/` (la route publique est `/health/`, pas `/api/v1/health/`).

## Portes restantes

1. Relancer Ruff et les tests ciblés listés dans `backend/apps/imports/tests`, `backend/tests/test_referentiel_ep2.py` et `backend/apps/assistant/tests`.
2. Dans le référentiel, enregistrer les deux modules détectés avec leurs volumes officiels, puis ouvrir l’application à `http://192.168.101.30:4173/connexion` et se connecter en Directeur ou Délégué.
3. Téléverser le PDF via Imports et examiner le résultat persistant, chaque séance, les enseignants, les anomalies et le rattachement des modules. L’Admin ne peut pas utiliser cette route.
4. Comparer toutes les cellules à l’original pour établir la précision réelle. La revue complète et la mesure ≥95 % restent à faire.

## Correctif assistant — négociation SSE/JSON

État au 3 décembre 2026. La page Assistant affichait `L'en-tête « Accept » n'a pas pu être satisfaite` après l’envoi d’un message. Le client frontend ne proposait que `Accept: text/event-stream`, alors que DRF négocie le renderer JSON avant d’entrer dans la vue; la requête était donc rejetée en 406 avant tout appel au modèle. `frontend/src/lib/api-client.ts` accepte maintenant `text/event-stream, application/json` : la réponse réussie reste SSE et les erreurs API restent JSON.

Vérifications : test backend ciblé avec fournisseur simulé réussi (1 test), Ruff sur le fichier de test réussi, `npm run build` réussi. Le serveur Vite actif sert la route `/app/assistant` en 200 et le module client compilé contient le nouvel en-tête. Le message rejeté n’a pas atteint le fournisseur. Pour confirmer le parcours réel de bout en bout, l’utilisateur doit renvoyer manuellement son message depuis l’interface; aucun message n’a été renvoyé pendant ce correctif.

## Correctif import — enseignants extraits du PDF

État au 3 décembre 2026. La revue d’import affichait une anomalie enseignant pour chaque séance et ne proposait au Directeur que des fiches déjà liées à un module. Le flux est maintenant cohérent avec le contenu du planning : le Directeur peut rapprocher un enseignant à partir du répertoire EMSP complet; sans correspondance, le nom/titre extraits sont créés idempotemment comme fiche `A_CONFIRMER` lors de la confirmation du planning et rattachés à chaque séance. Si le module est reconnu, une relation ModuleEnseignant est également créée. La création et les relations sont dans la transaction de confirmation et auditées. Les fiches non confirmées restent à valider par l’Admin. Le Délégué conserve la liste limitée aux enseignants visibles par classe/semestre.

La confirmation reste une étape explicite après vérification humaine. Les modules inconnus ne sont pas créés automatiquement, car leur volume horaire officiel doit être fourni; les séances conservent néanmoins le professeur extrait. L’écran d’import explique la création différée et le rapprochement facultatif avec une fiche existante.

Vérifications : 4 tests ciblés réussis (création de fiche, séances, association module et contrats existants), Ruff réussi sur les fichiers modifiés, `npm run build` réussi. API et worker reconstruits; `/health/` répond 200 et `manage.py check` passe. La page Vite de l’import répond 200. Aucun PDF réel n’a été reconfirmé et aucune fiche n’a été ajoutée aux données existantes pendant ce correctif.

## Correctif import — créer un module manquant avec son volume

État au 3 décembre 2026. Le bouton de confirmation était activable alors que le backend refuse une programmation avec un module officiel non rapproché. La revue désactive maintenant la confirmation tant que l’anomalie `V05_UNMATCHED_MODULE` reste présente. Pour un Directeur, chaque intitulé extrait peut être créé depuis la revue avec son volume horaire officiel; la création utilise l’API référentiel déjà existante et respecte le périmètre classe/semestre. Le nouveau module est sélectionné automatiquement, puis le Directeur enregistre la revue avant de confirmer. Aucun volume n’est déduit des heures de la semaine PDF. Le Délégué continue à choisir un module existant.

Vérification : `npm run build` réussi et `/health/` via le proxy Vite répond 200. Aucune donnée du PDF existant n’a été créée ou confirmée automatiquement. Dans la page ouverte, créer les deux modules, saisir leurs volumes officiels, cliquer « Enregistrer la revue », traiter les autres anomalies bloquantes puis confirmer.
