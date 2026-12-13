# Déploiement de démonstration sans budget

Cette configuration prépare le dépôt privé `abdoulrhamaneivo-ctrl/PedoProject` pour :

- **Neon** pour PostgreSQL ;
- **Render** pour Django, Celery et Celery Beat ;
- **Vercel** pour Next.js, dans le dossier `dropx-admin-v1.0.0`.

Elle ne copie pas la base PostgreSQL locale. Au premier démarrage, Django applique seulement les migrations à la base Neon et peut créer le premier administrateur à partir de secrets définis chez Render.

## Avant de connecter Neon

Le mot de passe qui figurait dans l’URL Neon communiquée pour préparer ce déploiement doit être renouvelé dans Neon. Ne le mettez ni dans Git, ni dans Vercel, ni dans un message. Le nouveau `DATABASE_URL` ne doit être saisi que dans le champ secret de Render.

L’URL reçue correspond à **AWS us-east-2 (Ohio)**. Le blueprint place donc Render dans l’Ohio pour rapprocher l’API de Neon. Cela remplace le choix antérieur de Francfort. Si Francfort reste nécessaire, créez un projet Neon dans cette région avant d’effectuer le déploiement.

## Étapes de mise en ligne

1. Dans Render, reconnectez GitHub puis créez un **Blueprint** depuis le dépôt privé. Render lit `render.yaml` et crée le service web et la file Key Value gratuits.
2. Dans les champs secrets demandés par le Blueprint, saisissez le nouveau `DATABASE_URL`, la clé DeepSeek si elle est financée, les trois valeurs du premier administrateur et l’origine Vercel exacte. Les trois variables du premier administrateur doivent être renseignées ensemble ou laissées vides pour ne pas créer de compte.
3. Le premier démarrage applique les migrations. Le compte initial créé par `BOOTSTRAP_ADMIN_*` est administrateur de plateforme et doit changer son mot de passe à la première connexion. Après sa création, supprimez le secret `BOOTSTRAP_ADMIN_PASSWORD` dans Render ; la commande ne modifie jamais un compte existant.
4. Dans Vercel, importez le même dépôt privé et définissez **Root Directory** sur `dropx-admin-v1.0.0`. Laissez le framework Next.js détecté automatiquement.
5. Dans Vercel, définissez `BACKEND_URL` sur l’URL HTTPS Render, par exemple `https://pedoproject-api-abdoulivo.onrender.com` (sans `/api`). Redéployez le front.
6. Dans Render, définissez `CORS_ALLOWED_ORIGINS` et `CSRF_TRUSTED_ORIGINS` avec l’origine de production Vercel exacte, puis redéployez l’API. Si Vercel a attribué un autre domaine, utilisez celui affiché par Vercel.
7. Vérifiez d’abord `/health/`, puis la connexion, les rôles, un calendrier et une requête de chat avec des données de démonstration.

## Ce que le niveau gratuit implique

- Neon Free inclut actuellement 100 heures de calcul mensuelles et 1 Go de stockage par projet. Le calcul s’arrête après une période d’inactivité ; la connexion fournie utilise un endpoint groupé. Le code désactive les prepared statements du pilote pour cette connexion.
- Render Free arrête le service web après 15 minutes sans trafic ; le prochain démarrage peut prendre environ une minute. Le service gratuit peut redémarrer et son disque local est éphémère.
- Pour permettre une file Celery sans worker payant, l’API, un worker à concurrence 1 et Beat partagent le même service Render gratuit. La file gratuite est volatile et les tâches planifiées ne tournent pas lorsque le service dort. Ce montage est destiné aux essais, pas à un service opérationnel.
- **Le contrôle antivirus des imports est temporairement désactivé sur Render** (`IMPORT_ANTIVIRUS_ENABLED=false`) à la demande du propriétaire du pilote. Le backend continue de vérifier le type, la taille et la lisibilité du PDF, mais ne détecte plus les fichiers malveillants. Réactivez ce réglage dès qu’un scanner ClamAV fiable est disponible. Les PDF sources et les fichiers de rapports stockés sur le disque Render gratuit ne survivent pas à un redémarrage.
- L’API DeepSeek est facturée séparément selon le compte et l’usage ; l’hébergement gratuit ne couvre pas ces appels.
- Vercel Hobby est réservé par ses conditions à un usage personnel/non commercial. Vérifiez que l’usage de démonstration de l’EMSP correspond à ces conditions avant de l’utiliser pour l’établissement.

Ne versez pas de données réelles d’étudiants ou de documents institutionnels dans cette démonstration gratuite. Pour passer en exploitation, il faudra au minimum un worker et un stockage de fichiers durables, ainsi qu’un emplacement de données approuvé.
