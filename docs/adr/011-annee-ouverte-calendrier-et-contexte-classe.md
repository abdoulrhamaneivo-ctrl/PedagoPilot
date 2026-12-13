# ADR-011 — Année ouverte, clôture manuelle des semestres et classe active

- **État :** adopté pour le pilote
- **Date :** 2026-12-03
- **Source métier :** décision du propriétaire du pilote dans la conversation de recette

## Décisions

- Une année académique peut rester ouverte sans date de fin tant que l’EMSP ne la connaît pas. La date de début reste obligatoire et une date de fin fournie doit être postérieure ou égale au début.
- Le calendrier d’un semestre est ouvert à sa création. L’Admin fournit la classe, le numéro de semestre et la date de début connue; il ne saisit pas de date de fin anticipée.
- La clôture du semestre est une action explicite de l’Admin. Le backend enregistre la date métier du jour et une entrée d’audit. Un calendrier clôturé est immuable; toute correction doit passer par une évolution tracée.
- Les dates des semaines et leurs numéros viennent des plannings importés. Le système ne calcule pas de semaine ISO et ne fabrique pas de fin d’année.
- Les jours fériés et les journées sans cours propres à une classe sont deux listes séparées. Une journée sans cours peut représenter une conférence, une sortie ou une fermeture. Un cours encore présent dans le PDF à une telle date déclenche V12 et exige une revue humaine.
- Le changement de classe dans l’application doit remplacer le contexte sur les écrans et repartir sur une nouvelle conversation d’assistant. Une conversation créée avec `classe_id` est bornée côté serveur à cette classe, y compris pour les outils et les rapports.

## Contrat API concerné

- `POST /api/v1/admin/annees-academiques/` accepte `date_fin` absent ou `null`.
- `POST /api/v1/admin/calendrier/` accepte `classe_id`, `semestre`, `date_debut`, `jours_feries` et `jours_sans_cours`; `date_fin` est refusée.
- `PATCH /api/v1/admin/calendrier/{id}/` permet d’ajuster les paramètres d’un calendrier encore ouvert, mais ne permet pas de changer la date de fin.
- `POST /api/v1/admin/calendrier/{id}/cloture/` clôture le calendrier ouvert à la date locale métier et journalise l’action.
- `POST /api/v1/assistant/conversations/` accepte `classe_id` optionnel pour conserver la compatibilité des clients existants. Le frontend le fournit toujours.

## Limites

- Une date « sans cours » n’efface pas une occurrence de planning déjà publiée; l’import signale ce conflit. L’Admin doit corriger ou réviser explicitement le planning selon EP-4.
- Les nouveaux champs de calendrier sont utilisés par le contrôle d’import et les calculs de capacité/rappels. Les règles d’absence de cours doivent être vérifiées dans les scénarios de recette avant d’utiliser la démonstration avec des données réelles.
- L’adaptateur DeepSeek direct pour l’extraction PDF est installé; l’environnement local sélectionne `deepseek-flash`. Un appel réel sur le seul PDF GOLDEN-01 a réussi avec 20 cours/35 heures et un JSON canonique valide; les 21 mentions possibles de noms ne sont pas masquées. L’interface signale le transfert et la facturation par jeton. La revue humaine reste obligatoire.
