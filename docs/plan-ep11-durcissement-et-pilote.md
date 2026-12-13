# EP-11 — Durcissement et pilote (tranche backend)

## Autorisation et périmètre

EP-10 a été validé humainement le 28 novembre 2026. Le cahier (§19) définit EP-11 comme « Durcissement et pilote » : tests E2E, sécurité, sauvegardes, PWA, formation et recette. Le brief de travail limite le dépôt à l’API/backend.

Cette tranche livre des parcours E2E backend, le durcissement démontrable de l’image d’exécution et une procédure de sauvegarde/restauration qui pourra être vérifiée sur des données synthétiques isolées. Elle ne déploie pas l’application, ne traite aucune donnée de production et n’active aucun fournisseur IA.

PWA/frontend, formation, recette avec le Directeur et le Délégué, choix d’hébergement et mise en service relèvent de validations distinctes.

## Plan de travail

1. **E2E backend** : s’appuyer sur les tests de service existants pour import→programmation; ajouter un parcours API PostgreSQL/Redis avec utilisateurs de test, faux client IA et données de démonstration, de la déclaration signée à la progression, au rapport privé et à la consultation Assistant.
2. **Durcissement de l’image et du proxy** : exécuter Gunicorn, Celery worker et beat sous un utilisateur non privilégié; exclure les outils de compilation de l’image runtime; filtrer `X-Forwarded-Proto` selon les adresses IP explicitement autorisées; laisser HSTS configurable jusqu’à la décision de domaine; vérifier la construction et l’identité effective du processus dans CI.
3. **Sauvegarde/restauration** : documenter et tester uniquement un exercice isolé à données synthétiques. La sauvegarde de production reste désactivée tant que destination, chiffrement et clés, fréquence, rétention, RPO/RTO et traitement des fichiers privés ne sont pas décidés.
4. **Sécurité et préparation pilote** : traiter les constats de code démontrables, réexécuter les portes CI, puis consigner séparément les prérequis de configuration et de validation humaine.

## Critères de sortie de la tranche backend

- Parcours E2E déterministes exécutés sur PostgreSQL/Redis, sans fournisseur externe réel.
- Image runtime construite et vérifiée non-root; aucune dépendance de compilation inutile dans l’image finale.
- Exercice de restauration réussi dans une base de données et un répertoire privés jetables, alimentés uniquement par des données synthétiques.
- Suite complète, analyse statique, dépendances, migrations vierges, OpenAPI et revue sécurité exécutées; les écarts de l’environnement local sont consignés.
- Préparation pilote remise aux responsables humains, sans prétendre que les décisions non prises sont satisfaites.

## Préconditions encore ouvertes

- **D8 — décidé** : toutes les catégories de données sont archivées après 3 mois et conservées sans limite, sans suppression. Le stockage d’archive, son contrôle d’accès et l’alignement avec les sauvegardes restent à implémenter.
- **D9 — décision précisée le 2026-12-03** : EP10 reste limité aux essais OpenRouter sur données fictives. Pour EP3, l’utilisateur a demandé un essai réel du seul PDF GOLDEN-01 via l’API DeepSeek directe (`deepseek-flash`), sans OpenRouter. La clé est configurée localement; un appel réel a réussi et est résumé dans le rapport de reprise. Le coût est facturé par jeton et les données dérivées du PDF, rendus de pages inclus, ont été envoyées à DeepSeek. Aucun autre PDF réel n’est autorisé par cette demande.
- **D10 — choix utilisateur pour démo/tests gratuits** : Vercel pour le front, Render pour l’API Django et Neon pour PostgreSQL; Francfort pour Render et Neon. Utiliser cette pile uniquement avec des données fictives : Render Free n’est pas destiné à la production et n’a pas de disque persistant; Neon Free a des limites de calcul/stockage et aucune région africaine listée; Vercel Hobby est réservé à l’usage personnel/non commercial. Le déploiement du pilote réel reste à décider; il faudra ensuite choisir domaine, reverse proxy et chaîne de confiance TLS.
- **Sauvegardes de production** : destination, chiffrement/gestion des clés, fréquence, rétention, restauration, RPO/RTO et sauvegarde cohérente des volumes privés.
- **Sécurité pilote** : enrôlement/récupération MFA et approbation des paramètres opérationnels existants.
- **Hébergement** : choisir le reverse proxy et renseigner `SECURE_TRUSTED_PROXY_IPS` avec ses adresses IP directes. Le proxy doit écraser `X-Forwarded-Proto` avec son propre protocole; l’API supprime cet en-tête pour tout pair absent de la liste. HSTS reste désactivé par défaut; les valeurs `SECURE_HSTS_SECONDS`, `SECURE_HSTS_INCLUDE_SUBDOMAINS` et `SECURE_HSTS_PRELOAD` sont à activer après validation du domaine (D10).
- **Recette métier** : calendrier et jours fériés à saisir par l’Admin avant la recette (D12), puis présence du Directeur et du Délégué. La classe pilote est choisie : L3 DSER 3 S5 (D1).

Ces points ne sont pas inventés dans le code. Ils doivent être décidés avant d’autoriser un pilote réel.

## État de livraison technique — 28 novembre 2026

La tranche backend a été validée humainement le 28 novembre 2026. Cette validation couvre les livrables techniques EP-11; elle n’autorise pas un pilote réel.

- 629 tests passent sur Python 3.14.8; couverture des services/domaines : **90,14 %** (seuil 90 %). Le parcours E2E a aussi été relancé seul sur PostgreSQL 16 et Redis réel : 1 test passé.
- Ruff, Mypy (134 modules `apps` et vérification ciblée `api/config`), Bandit (aucun finding) et `pip-audit` (aucune vulnérabilité connue) passent. Le snapshot OpenAPI est identique au schéma validé; `makemigrations --check` ne trouve aucune migration manquante.
- L’image Docker a été construite; elle s’exécute en `10001:10001` et ne contient pas `gcc`.
- L’exercice de dump/restauration PostgreSQL et d’archive privée synthétique passe. Il vérifie une base CI dédiée et un fichier temporaire; aucune sauvegarde de production n’est activée.
- `check --deploy` ne rapporte aucune erreur bloquante. Il conserve quatre avertissements : trois collisions de noms d’énumération OpenAPI et l’avertissement HSTS attendu puisque HSTS reste désactivé jusqu’au choix du domaine.

La livraison technique backend est validée humainement. L’autorisation D9 pour des données réelles, l’hébergement d’un pilote réel D10, la mise en œuvre de l’archivage D8, la politique de sauvegarde, la configuration MFA, le calendrier à saisir (D12), PWA, formation et recette métier restent à traiter avant un pilote réel. La classe pilote L3 DSER 3 S5 (D1) est choisie.
