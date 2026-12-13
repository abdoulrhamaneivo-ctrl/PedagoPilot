# Contrat backend pour le frontend

Le frontend peut démarrer sur le contrat OpenAPI validé dans [`backend/schema/openapi.yaml`](../backend/schema/openapi.yaml). Cette spécification décrit les routes, méthodes, schémas de requête/réponse, paramètres et erreurs connus; elle reste la référence quand ce guide abrégé diverge.

## Connexion depuis une SPA

- Base API : `/api/v1/`.
- Authentification par session Django et cookies. Le client HTTP doit conserver les cookies (`credentials: "include"` ou équivalent).
- Avant le login, appeler `GET /api/v1/auth/csrf/`. Le corps fournit `csrf_token`; envoyer cette valeur dans `X-CSRFToken` pour le login et toutes les requêtes qui modifient des données. Le cookie CSRF est `HttpOnly` : ne pas essayer de le lire depuis JavaScript.
- Connexion : `POST /api/v1/auth/login/`; état de session : `GET /api/v1/me/`; renouvellement d’authentification : `POST /api/v1/auth/reauth/`; déconnexion : `POST /api/v1/auth/logout/`.
- Les réponses d’erreur utilisent le schéma `ErrorEnvelope` du contrat OpenAPI. Traiter séparément `401`, `403`, `404`, `409`, `422` et `429`; ne pas supposer qu’une opération interdite est simplement une liste vide.

## Routes par écran

| Écran / usage | Routes principales |
|---|---|
| Session et profil | `GET auth/csrf/`, `POST auth/login/`, `POST auth/logout/`, `POST auth/reauth/`, `GET me/` |
| Référentiels et comptes (Admin) | `GET/POST admin/utilisateurs/`, `GET/PATCH admin/utilisateurs/{user_id}/`, `GET/POST admin/affectations/`, `POST admin/affectations/{assignment_id}/end/`; routes CRUD listées sous `admin/institutions/`, `admin/filieres/`, `admin/annees-academiques/`, `admin/classes/`, `admin/calendrier/`, `admin/enseignants/`, `admin/modules/`, `admin/module-aliases/` |
| Nouveau module par le Directeur | `GET/POST referentiel/modules/`; création limitée aux classes visibles pour le Directeur et exige le volume officiel `volume_minutes` |
| Sélecteur de classes Directeur / Délégué | `GET referentiel/classes/`; la liste est calculée côté serveur depuis l’affectation active et peut inclure toutes les classes de l’institution affectée |
| Planning | `GET programmations/`, `GET programmations/{programmation_id}/versions/`, `GET programmations/{programmation_id}/diff/`, validation via `POST .../versions/{version_id}/validate/`, `GET seances/`, `GET classes/{classe_id}/jour/{date}/` |
| Import d’emploi du temps | `GET/POST imports/`, `GET imports/{import_id}/`, `GET imports/{import_id}/fichier/`, puis `POST .../review/`, `POST .../confirm/`, `POST .../discard/` ou `POST .../retry/` selon l’état |
| Suivi d’une séance | `POST declarations/lots/`, `GET seances/{seance_id}/historique/`, `POST declarations/{declaration_id}/demande-rectification/`, `POST declarations/{declaration_id}/rectifier/` |
| Progression | `GET modules/`, `GET modules/{module_id}/`, `POST modules/{module_id}/signaler-fin/`, `POST modules/{module_id}/rouvrir/` |
| Tableau de bord | `GET dashboard/kpis/`, `GET dashboard/series/`, `GET dashboard/attention/` |
| Alertes | `GET alertes/`, `PATCH alertes/{alerte_id}/lue/`; seuils globaux `GET/PATCH admin/alertes/seuils/` réservé à l’Admin |
| Résolution de conflit de révision | `GET classes/{classe_id}/conflits-revision/`; `POST seances/{seance_id}/resoudre-conflit-revision/` réservé au Directeur |
| Audit (Admin) | `GET admin/audit/` |
| Rapports et assistant | `POST reports/`, `GET reports/{rapport_id}/`; `POST assistant/conversations/`, puis `POST assistant/conversations/{conversation_id}/messages/` |

Les segments ci-dessus sont relatifs à `/api/v1/`. Pour les paramètres obligatoires, champs de filtre, formats multipart et pagination, consulter OpenAPI au lieu de les déduire du nom de route.

## Règles visibles dans l’interface

- Les rôles effectifs viennent de `GET /api/v1/me/` et des réponses de l’API. Le serveur est l’autorité pour le périmètre de classe et les permissions.
- Le sélecteur de classes ne doit pas dépendre de l’existence d’un planning, d’une séance déclarée ou d’une alerte. Utiliser `GET /api/v1/referentiel/classes/`; l’API applique le périmètre actif et refuse les rôles ou comptes sans affectation.
- Dans « Ma journée », les choix prioritaires sont « Cours effectué » et « Cours non effectué ». Annulé, reporté et partiel restent accessibles sous « Autre situation »; les motifs requis, la réauthentification et la signature groupée restent obligatoires selon le statut.
- Les pages de l’application partagent le rythme `page-flow` : un titre de page séparé, puis des sections alignées à 20 px (16 px sur mobile). La configuration des référentiels suit quatre étapes visibles : établissement/filière, année, classe, calendrier.
- Le rail global conserve une classe active pour planning, modules, imports, séances, rapports et assistant. Au changement de classe, ouvrir une nouvelle conversation IA; le backend lie les échanges à `classe_id` et refuse les outils hors de ce contexte.
- Seul un Admin consulte IP et user-agent dans l’audit. Un Directeur voit le contexte de ses classes; un Délégué voit son propre historique de déclarations. L’interface ne doit pas tenter de reconstruire un historique plus large côté client.
- Un Directeur peut créer un module pour une classe de son périmètre en indiquant son volume officiel. Une fois des déclarations ou un événement de fin présents, la modification de ce volume reste bloquée et passe par une correction tracée.
- Un cours inconnu détecté dans un import reste en revue, ne compte pas dans la progression, alerte l’Admin et ne peut pas être confirmé avant correction du référentiel et nouvelle revue. Les créneaux libres et TPPE ne deviennent pas des séances.
- Les alertes de la démo sont in-app seulement. Les seuils sont modifiables par l’Admin; les rappels Délégué sont évalués à 18 h Abidjan et le résumé Directeur le vendredi à 18 h sur les sept derniers jours.
- Les référentiels archivés disparaissent des nouveaux choix mais restent liés à l’historique. Une année peut rester ouverte sans date de fin. Un semestre commence avec sa date officielle de début; l’Admin le clôture explicitement. Les jours fériés et journées sans cours sont saisis séparément.
- Les numéros de semaine et dates viennent du planning; le front ne calcule pas de semaine ISO.

## État du pilote et limites opérationnelles

Le backend et son schéma peuvent servir au frontend de démonstration. Un appel réel du seul PDF GOLDEN-01 via DeepSeek direct (`deepseek-flash`, sans OpenRouter) a réussi et passé la validation canonique : 20 cours, 35 heures, cinq jours. Le résultat est résumé dans `docs/rapport-reprise-calendrier-llm-local.md`; il n’a pas été persisté comme import applicatif. Pour tester l’interface, connecter un compte Directeur ou Délégué autorisé; l’Admin plateforme n’a pas le droit d’importer. Le répertoire de modules de la classe active est vide actuellement : l’Admin devra enregistrer les modules avant que leur rattachement dans la revue soit reconnu. Le texte, tableaux, coordonnées et rendus de page sont transmis à DeepSeek; 21 mentions possibles de personnes ont été détectées et l’application ne les masque pas. L’API facture par jeton; les conditions DeepSeek demandent à l’intégrateur de disposer d’une base légale/droits et d’informer les utilisateurs. Aucune relance automatique ni solution de repli fournisseur n’est configurée. Aucun environnement Render/Neon/Vercel n’est déployé.

D8 est représenté par un marqueur d’archive logique après trois mois, ajouté par tâche quotidienne sans suppression. Les enregistrements et fichiers restent dans leur base et stockage actuels; aucun stockage froid distinct, politique de sauvegarde ou déploiement durable n’est configuré. La démo gratuite ne constitue donc pas le stockage de production des données réelles.

## Régénérer le contrat

Depuis `backend/` après toute modification d’API :

```sh
.venv/bin/python manage.py spectacular --file schema/openapi.yaml --validate
```
