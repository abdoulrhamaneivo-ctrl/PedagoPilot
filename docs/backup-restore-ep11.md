# EP-11 — Exercice synthétique de sauvegarde/restauration

## Ce qui est vérifié

`backend/scripts/backup_restore_smoke.py` est exécuté par la CI sur une base dédiée nommée exactement `pedago_ep11_backup_ci`. Il y ajoute une session synthétique, crée un dump PostgreSQL au format custom dans un répertoire temporaire privé, restaure ce dump dans une base distincte, vérifie le journal des migrations et la session de test, puis supprime la base restaurée. Le dump temporaire est supprimé à la fin de l’exercice.

Le même exercice archive un fichier synthétique dans un répertoire privé temporaire, le restaure et vérifie son hash. Il ne lit ni n’écrit les volumes Compose `private_imports` et `private_reports`.

La commande échoue si `EP11_BACKUP_DRILL=1` n’est pas défini ou si `POSTGRES_DB` n’est pas exactement `pedago_ep11_backup_ci`. N’utilisez jamais ce smoke test comme commande de sauvegarde d’une base de production.

Le test exige `pg_dump` et `pg_restore` de la même version majeure que le serveur. La CI épingle PostgreSQL 16 côté service et client; un décalage local est signalé avant toute création de dump ou de base de restauration. Vérification de la tranche EP-11 : exercice réussi le 28 novembre 2026 sur PostgreSQL 16.

## État production

Aucune sauvegarde de production n’est configurée. La politique de données D8 est décidée : toutes les catégories sont archivées après 3 mois et conservées sans limite. L’archive applicative et sa séparation des sauvegardes de reprise restent à concevoir. Il faut encore décider avec l’EMSP :

- destination et région de stockage;
- chiffrement, gestion/rotation des clés et personnes autorisées à restaurer;
- fréquence et durée de conservation des jeux de sauvegarde, alignées sur D8 sans confondre archive et sauvegarde;
- objectifs RPO/RTO, procédure d’alerte et cadence des exercices de restauration;
- capture cohérente de PostgreSQL et des deux volumes privés, avec vérification des hashes et des permissions.

Le smoke test démontre une restauration PostgreSQL et un archivage de fichier synthétique dans la CI. Il ne met pas en œuvre la politique D8 d’archivage permanent des données de production et ne vaut pas décision de protection de clés, d’hébergement ni de plan de reprise métier.
