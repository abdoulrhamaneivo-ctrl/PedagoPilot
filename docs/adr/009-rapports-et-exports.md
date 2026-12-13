# ADR-009 — Rapports et exports privés

- **Statut** : implémentation EP-9 en attente de validation humaine.
- **Date** : 26 novembre 2026.
- **Contexte** : le §9.4 prévoit sept familles de rapports, plusieurs formats, un journal de signatures en lecture seule et des exports asynchrones au-delà de 2 000 lignes (RG-28, RG-30, RG-44).

## Décisions

1. `POST /api/v1/reports/` accepte un type, un format, des paramètres stricts et un `Idempotency-Key` UUID. La même clé avec le même contenu retourne la demande existante; un contenu différent produit un conflit.
2. Le Directeur génère les rapports de son périmètre. Le Délégué peut générer ceux de sa classe. L'Admin et les autres rôles n'y ont pas accès.
3. Les filtres communs reprennent le contrat du dashboard. Les rapports hebdomadaires exigent la classe, l'année académique et `ProgrammationHebdo.numero_semaine`; aucune semaine ISO n'est déduite. Les deux versions d'une comparaison sont limitées à une seule classe.
4. Les demandes de 2 000 lignes ou moins sont rendues dans la requête; les demandes plus grandes sont mises en file Celery. `GET /api/v1/reports/{id}/` retourne l'état de traitement ou, si prêt, transmet le fichier privé après réévaluation complète du périmètre courant.
5. Les fichiers sont écrits sous `REPORTS_ROOT`, un répertoire absolu qui doit rester hors des racines applicative et web. Le nom est généré par l'application; le client ne fournit jamais de chemin. Les réponses de téléchargement sont `private, no-store` et en pièce jointe.
6. PDF, XLSX et CSV incluent la date de génération, l'auteur, les filtres, la version applicative et la mention « signé électroniquement par confirmation authentifiée ». Les cellules textuelles XLSX/CSV neutralisent les préfixes de formule.
7. Le journal des déclarations signées lit les déclarations et leurs empreintes sans les modifier. Les données de signature sont générées dans le périmètre autorisé.
8. `REPORTS_RETENTION_DAYS` reste vide; la tâche de purge n'est pas utilisée. D8 est décidé : les rapports sont archivés après trois mois et conservés sans limite. Le mécanisme d'archivage, son stockage et ses accès restent à implémenter.

## Conséquences et limites

- D8 fixe l'archivage des rapports après trois mois, sans suppression. Le chiffrement et les accès au volume privé de production ainsi que la politique de sauvegarde restent à définir avant pilote (S10, D10).
- Chaque rapport est privé à son créateur. Une révocation partielle de ses classes bloque le téléchargement si l'export couvre encore une classe hors périmètre.
- Les fichiers ne sont pas exposés par une URL statique ou publique. Le client doit être authentifié pour lire l'état et télécharger.
