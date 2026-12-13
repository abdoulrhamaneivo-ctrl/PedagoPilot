# Reprise du scanner PDF

Mise à jour : 2 décembre 2026

## Symptôme

L’écran d’import affiche « The PDF scanner is unavailable; the upload was refused. »
L’API refuse volontairement l’import lorsque ClamAV n’est pas configuré ou
injoignable. Ne pas contourner ce contrôle : le refus est le comportement sûr.

## État vérifié

- La pile Docker `pedago-local` redémarre avec `docker compose -p pedago-local
  --env-file .env -f infra/docker-compose.yml up -d`. API, worker, beat, PostgreSQL
  et Redis sont démarrés; `/health/` répond HTTP 200.
- `.env` local configure `CLAMAV_HOST=host.docker.internal`; Compose ajoute le nom
  `host.docker.internal` vers la passerelle de l’hôte pour l’API et le worker.
- Un démon ClamAV installé sur l’hôte doit écouter sur cette adresse et le port
  `3310`. Les scripts `infra/start-local-clamav.sh` et
  `infra/stop-local-clamav.sh` démarrent/arrêtent ce démon de développement. Le
  démarrage reste attaché au terminal; garder ce terminal ouvert pendant le test.
- Le raccord depuis le conteneur API a été vérifié avec `scan_with_clamav` : un
  faux PDF propre est accepté et l’échantillon de test EICAR est rejeté avec
  `PDF_MALWARE_DETECTED`.
- Le PDF fourni (`FS_MENUM_Emploi_du_temps__DSER 3 S5 Semaine 01 (2).pdf`,
  778 627 octets) a été envoyé en flux au scanner et a reçu `stream: OK`.
- La commande `infra/stop-local-clamav.sh`, puis le démarrage attaché de
  `infra/start-local-clamav.sh`, ont été vérifiés.
- Le serveur Vite est actif sur `http://localhost:4173`; `/` répond HTTP 200.
  Son proxy `/health/` répond aussi HTTP 200. Démarrage manuel si nécessaire :
  `cd frontend && npm run dev -- --host 0.0.0.0 --port 4173`.

## Partage sur le réseau local

L’adresse LAN de la machine qui héberge le front est `192.168.107.30`; le client
`192.168.107.106` doit ouvrir `http://192.168.107.30:4173`. `.106` est l’adresse
du visiteur, pas une adresse à mettre dans les hôtes autorisés de Django.

Le journal API a confirmé un rejet CSRF de l’origine `http://192.168.107.30:4173`.
Le `.env` local autorise maintenant cette origine et l’hôte `192.168.107.30`.
Le contrôle CSRF Django avec cette origine passe désormais; un POST de connexion
vide atteint le validateur et répond 400 au lieu du 403 CSRF antérieur.

Vite écoute sur `0.0.0.0:4173`; Django est publié seulement sur `127.0.0.1:8000`
et Vite relaie `/api` et `/health` vers lui. Les contrôles HTTP à l’adresse LAN du
serveur répondent 200. Le test depuis le second appareil `192.168.107.106` reste à
faire, car cet appareil n’est pas joignable depuis l’environnement de travail.
Chaque visiteur doit aussi utiliser un compte PÉDAGO PILOT actif avec les droits
de son rôle; l’adresse IP ne crée pas d’autorisation dans l’application.

Pour l’écran blanc signalé, Vite a été redémarré. La page `/connexion`, le module
React, le client Vite et le proxy API répondent tous HTTP 200; `npm run build`
réussit et les 4 tests frontend passent, dont le rendu de la page de connexion
après un 401 de session. L’écran blanc n’a pas pu être reproduit visuellement
depuis cet environnement (accès navigateur désactivé). Si le client voit encore
un écran blanc, faire un rechargement forcé puis relever l’erreur de la console
du navigateur et les requêtes rouges de l’onglet Réseau.

## Limitation importante des signatures

La base locale `daily.cvd` date du 5 septembre 2026 (version 28114). Le serveur
ClamAV annonce la version 28199 au 2 décembre 2026. `freshclam` n’a pas pu
télécharger les correctifs : la connexion TLS vers `database.clamav.net` se ferme
avant la fin de la négociation (`unexpected eof while reading`). La version du
programme local est 1.4.6; le service DNS recommande 1.4.7.

Le scanner peut donc être utilisé pour vérifier le raccord technique en local,
mais cette base ancienne n’est pas acceptable pour une recette de sécurité finale
ni pour l’hébergement. Il faut d’abord rétablir la sortie HTTPS du poste ou
actualiser ClamAV/signatures depuis un réseau autorisé, puis vérifier la date et
la version de `daily.cvd` avant le go-live.

## À terminer avant la recette officielle et l’hébergement

1. Actualiser ClamAV et ses signatures depuis un réseau autorisé. La tentative
   actuelle de `freshclam` échoue pendant la négociation TLS; ne pas considérer
   l’ancienne base comme suffisante pour valider la sécurité.
2. Avec les signatures à jour, refaire les scans propre/EICAR et le scan du PDF.
3. Depuis l’appareil `.106`, ouvrir `http://192.168.107.30:4173`, puis se connecter
   avec un compte de test actif. Si la page charge mais que l’application affiche
   encore une permission refusée, vérifier l’affectation du compte et son rôle.
4. Dans Imports, renvoyer le PDF et vérifier `202` puis l’état asynchrone. Cette
   action écrit un import dans la base; elle reste à faire par le testeur.
5. Arrêter le scanner local avec `infra/stop-local-clamav.sh` quand il n’est plus
   nécessaire. Après un redémarrage, relancer `infra/start-local-clamav.sh` dans
   un terminal et le laisser ouvert.

L’import réel via l’interface n’a pas été créé pendant cette reprise : il écrit
un enregistrement et démarre le traitement asynchrone. Le Directeur de test peut
maintenant le faire depuis l’écran Imports.

## Fichiers concernés

- `infra/docker-compose.yml` : routage Docker vers le scanner local; port API
  limité à `127.0.0.1` pour le partage via Vite.
- `.env` (local, non versionné) : origine LAN autorisée et
  `CLAMAV_HOST=host.docker.internal`.
- `infra/start-local-clamav.sh` / `infra/stop-local-clamav.sh` : cycle de vie du
  scanner local; aucun port n’est publié sur l’interface réseau publique.
- `backend/apps/imports/services.py` : protocole `INSTREAM` et refus fermé en cas
  d’échec. Le code de sécurité n’a pas été modifié.

## Note de dépôt

Dans cet environnement, `PedaGog` n’a pas de répertoire `.git` propre : Git
remonte à `/home/abdoulivo/Bureau` et voit le dossier `PedaGog` comme non suivi.
Ne pas supposer qu’un `git diff` dans le projet couvrira les changements locaux;
clarifier le dépôt/branche avant de préparer un commit.
