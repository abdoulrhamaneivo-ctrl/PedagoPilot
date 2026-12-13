# ADR-010 — Assistant IA web

- **Statut** : EP-10 validé humainement le 28 novembre 2026; D8 est décidé mais son archivage reste à implémenter; OpenRouter est choisi pour des essais DeepSeek sur données fictives (D9); la voie de production reste à choisir.
- **Date** : 26 novembre 2026.
- **Contexte** : le §10.1 et RG-39/RG-40 prévoient un assistant web pour Directeur et Délégué, fondé sur des données réelles, qui appelle des outils en lecture seule. L’API §13 exige un flux SSE. WhatsApp est hors du périmètre EP-10 et relève de la phase 2.

## Décisions

1. L’assistant n’expose qu’une allowlist de neuf outils définis au §10.1 : `get_overview`, `list_modules`, `get_module`, `list_sessions`, `get_schedule`, `compare_periods`, `list_attention_modules`, `generate_report` et `list_unreported`. Tout appel est dispatché par le backend vers un service dédié et ses selectors scope-aware.
2. Le périmètre provient exclusivement de l’utilisateur authentifié et actif. Les rôles autorisés sont Directeur et Délégué; l’Admin est refusé. À chaque message et chaque appel d’outil, le service reconstruit le scope et revalide tous les identifiants de classe couverts. Un identifiant hors périmètre est caché selon le contrat d’isolation API.
3. Le modèle ne reçoit ni accès SQL, ni accès ORM, ni moyen de choisir arbitrairement une identité de base de données. Les arguments et résultats d’outils sont validés par schéma strict et bornés. Les observations, intitulés et autres contenus provenant des données sont traités comme des données non fiables, jamais comme des instructions.
4. `generate_report` ne crée un rapport qu’en appelant le service existant des rapports, qui réapplique ses règles d’accès, d’idempotence et de stockage privé. L’assistant ne transmet ni chemin de fichier ni URL publique.
5. Le web utilise `POST /api/v1/assistant/conversations` puis `POST /api/v1/assistant/conversations/{id}/messages` avec réponse SSE. L’authentification, le contrôle de rôle, le throttling et l’isolation sont assurés par l’API backend. La conversation et son transcript sont privés à leur propriétaire et ne sont pas ajoutés aux logs d’infrastructure.
6. La provenance numérique est vérifiée avant émission de la réponse (RG-40) : chaque chiffre présenté doit correspondre à un résultat d’outil de la même conversation. Toute valeur sans provenance est retirée ou entraîne une réponse d’abstention. La réponse indique le périmètre et la période concernés et peut citer les outils/séances sources.
7. Le client LLM reste désactivé par défaut et échoue de façon fermée. OpenRouter est choisi pour des essais manuels DeepSeek avec données fictives seulement; aucun appel ni secret n’est configuré. Pour toute donnée réelle, il faut d’abord valider le modèle, le fournisseur amont qui reçoit les requêtes, sa région et ses conditions de traitement. L’interface client est injectable pour utiliser un faux client en test. Aucune clé n’est exposée au navigateur.
8. L’interface ne signe pas, ne rectifie pas, ne signale pas de fin de module, ne rouvre pas, n’importe pas et ne modifie aucune donnée. WhatsApp et tout autre canal externe restent hors de l’EP-10.
9. Les conversations et transcripts restent restreints à leur propriétaire et les accès sont limités au besoin fonctionnel. D8 est décidé : après trois mois, les conversations sont archivées et conservées sans limite, sans suppression. Le mécanisme d’archivage et son contrôle d’accès restent à implémenter avant pilote.

## Conséquences et limites

- La politique de conservation des conversations est fixée par D8; son archivage technique doit être livré avant mise en production. Le modèle précis, le fournisseur amont, la région et toute autorisation pour des données réelles restent à décider (D9). Le défaut sans LLM opérationnel est une abstention ou une erreur contrôlée, jamais une réponse chiffrée inventée.
- Le contrôle de provenance doit traiter les nombres formatés, unités, dates, pourcentages et traductions de minutes/heures sans accepter d’arrondi ou de valeur qui n’existe pas dans les résultats sources. Une provenance ambiguë entraîne l’abstention.
- Les autorisations d’accès au transcript et au résultat de chaque outil sont recalculées au fil de la conversation; l’historique ne conserve pas de droit plus large que le scope courant.

## Validation de livraison

- L’utilisateur a validé EP-10 le 28 novembre 2026 et autorisé la poursuite vers EP-11.
- La suite PostgreSQL complète passe avec 626 tests et 90,09 % de couverture globale. Ruff, mypy, Bandit, pip-audit, le contrôle de lock, le contrôle de migrations et le diff OpenAPI passent localement sur Python 3.14.8.
- Aucun appel OpenRouter n’est configuré. Les essais DeepSeek sont autorisés uniquement avec des données fictives; tout usage de données réelles reste bloqué jusqu’aux validations D9. L’archivage D8 reste à implémenter; aucun usage pilote avec des données réelles n’est autorisé par cette validation technique.
- Le backlog EP-11 est défini au §19 du cahier. Son cadrage backend est suivi dans `docs/plan-ep11-durcissement-et-pilote.md`; PWA, formation et recette terrain restent à organiser avec les personnes concernées.
