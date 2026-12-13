# ADR-005 — Suivi journalier et déclarations signées

- **État :** proposé pour l’EP-5
- **Date :** 2026-11-25
- **Source métier :** `Documentation/PEDAGO_PILOT_Cahier_des_charges_v2_1.md`, §§7, 12, 13, 14, 19 et 20; RG-20, RG-21 et RG-23 à RG-30

## Contexte

EP-4 fournit une identité stable `Seance`, ses occurrences versionnées `SeanceVersion` et le cache `statut_suivi`. Son contrat de révision exige que toute écriture de déclaration et de cache prenne le verrou de la même identité stable avant de relire l’état de déclaration. L’app `apps.suivi` est déjà inscrite dans Django, mais n’a pas encore de modèles ou d’API métier.

L’EP-5 livre la lecture du suivi, la signature par lot, l’historique et la rectification. La fin et la progression de module restent à l’EP-6. Le raccord de notification utilise l’EP-8.

## Décisions

### 1. Lot journalier et déclarations par séance

- Un `DeclarationLot` regroupe les déclarations d’une même classe et d’une même date locale. Il conserve son auteur délégué, l’instant de signature, la méthode d’authentification, l’adresse IP, le user-agent et la clé d’idempotence.
- Une séance du lot produit sa propre `Declaration` et son propre hash de signature. Le lot ne remplace pas l’enregistrement signé par séance requis par le §7.2.
- Une clé d’idempotence rejouée avec le même contenu retourne le lot existant. La même clé associée à un contenu différent produit un conflit. L’empreinte du contenu permet de distinguer ces cas.
- Les déclarations ciblent l’identité stable `Seance`. Le service vérifie que l’occurrence concernée est officielle et courante avant d’accepter la déclaration.

### 2. Ré-authentification, signature et idempotence

- Réutiliser `verify_reauth_token` d’EP-1; le jeton demeure lié à l’utilisateur et à sa session et sa durée de validité ne dépasse pas 300 secondes. Ne jamais persister le jeton dans le lot, la déclaration ou l’audit.
- **EP5-Q6 est décidé :** pour le pilote, la ré-authentification de signature utilise le mot de passe (`MOT_DE_PASSE`) seulement. `sign_declaration_lot` l’enregistre explicitement; l’OTP mentionné au §7.3 n’est pas requis ni exposé comme pris en charge.
- Construire un payload canonique JSON par déclaration, puis son SHA-256 avec le sel serveur versionné. Le payload couvre les éléments du §7.3 : identité et classe, séance et créneau, statut et observation, version de déclaration, instant UTC, IP, user-agent et méthode d’authentification. D8 décide l’archivage de toutes les catégories après trois mois, sans suppression; le mécanisme d’archive et ses contrôles d’accès restent à définir.
- **EP5-Q4 est décidée :** le jeton de ré-authentification lié au compte/session peut être réutilisé pendant sa fenêtre maximale de 5 minutes pour signer plusieurs lots. La clé d’idempotence protège le rejeu du même lot; elle ne limite pas les lots distincts.
- La déclaration est présentée comme « signée électroniquement par confirmation authentifiée »; aucun libellé ne la qualifie de signature certifiée ou juridiquement garantie (RG-30).

### 3. Immuabilité et rectification

- Une rectification crée une nouvelle déclaration liée à la précédente, avec auteur, date, motif et nouveau hash. Le Directeur ne rectifie pas une déclaration; il peut seulement demander une rectification. La demande est tracée dans l’audit.
- Le payload et les champs métier signés d’une déclaration ne sont jamais modifiés ni supprimés. La seule mutation technique de la ligne antérieure est le passage unidirectionnel `est_courante=true` vers `false` lors de la rectification. Un trigger PostgreSQL vérifie l’ancien état et refuse tout autre UPDATE ou DELETE. La nouvelle déclaration est insérée comme courante; une contrainte unique partielle garantit au plus une déclaration courante par identité.
- La mise à jour de `SeanceVersion.statut_suivi` est un cache dérivable de la dernière déclaration courante, et ne remplace pas l’historique append-only.

### 4. Statuts, temps local et rattrapages

- Les règles de statut sont portées par le domaine. `PARTIEL`, `NON_EFFECTUE`, `ANNULE` et `REPORTE` ne génèrent pas d’heures effectuées sur la séance initiale; EP-6 consommera les déclarations pour le calcul de progression (RG-25 à RG-28).
- Une séance ne peut pas être déclarée avant son heure de début dans le fuseau `Africa/Abidjan` (RG-23). Une déclaration faite plus de 24 heures après la fin est autorisée et marquée tardive; le seuil reste configurable comme prévu au §7.2.
- EP-5 enregistre la date et le créneau du report dans la déclaration lorsqu’ils sont fournis. Il ne crée pas directement une nouvelle `Seance`; l’occurrence distincte de rattrapage, liée à la séance d’origine, se raccorde au flux de programmation EP-4. Cela évite un second chemin de création d’occurrence.
- D5 est décidé : un motif court non blanc est obligatoire pour `ANNULE`, `REPORTE` et `PARTIEL`. Le domaine et la contrainte PostgreSQL exigent déjà une `observation` non blanche; le plafond technique courant est de 1 000 caractères.
- **EP5-Q5 est décidé pour le pilote : aucune séance imprévue.** Seules les séances du planning publié et les occurrences de rattrapage sont déclarables. Le flux EP-5 ne crée aucune occurrence hors planning.

### 5. Isolation et ordre des verrous

- Le scope est dérivé de l’utilisateur authentifié. Une ressource hors périmètre retourne 404; un rôle interdit est refusé. Les séances et historiques sont lus avec des selectors scopés.
- Toute écriture suit l’ordre partagé avec EP-4 : classe → année académique → programmations/versions courantes triées → identités `Seance` triées → occurrences et déclarations. Après les verrous d’identité, le service relit et revalide l’occurrence officielle courante avant insertion. Cela sérialise signature et révision et évite qu’une déclaration soit ajoutée à une occurrence devenue historique.
- La signature, la rectification, la demande de rectification, la mise à jour du cache et leurs entrées d’audit s’exécutent dans la même transaction.

### 6. Contrat API et répartition des couches

- `POST /declarations/lots` reçoit les déclarations d’un jour, le jeton de ré-authentification et la clé d’idempotence.
- `POST /declarations/{id}/rectifier` crée une déclaration rectificative avec motif et nouvelle signature.
- `POST /declarations/{id}/demande-rectification` permet au Directeur de tracer une demande sans modifier la déclaration.
- `GET /seances/{id}/historique` retourne les déclarations, rectifications et signatures visibles dans le scope.
- Le lot, les déclarations et leurs contraintes appartiennent à `apps/suivi/models.py` et ses migrations. Les règles pures appartiennent à `domain.py`; les lectures scopées et verrous à `selectors.py`; les opérations atomiques, l’audit et le cache à `services.py`; validation HTTP, permissions et schémas OpenAPI à `api/`.
- La demande de rectification produit une alerte in-app destinée au Délégué concerné; l’e-mail reste désactivé pour la démo gratuite jusqu’à configuration d’un serveur d’envoi (EP5-Q2/EP8-Q3). Le contenu reste minimal et ne recopie pas le motif.

Les dépendances restent `api → services → selectors → models`; le domaine reste pur. Aucune règle métier ne se trouve dans les vues, serializers, modèles ou signaux.

## Tests et portes attendus

Les tests EP-5 portent au minimum les marqueurs RG-23 à RG-30 et couvrent AC-05 à AC-10 : séance future, statuts et observations, lots multi-séances, idempotence et conflit de clé, signature/hachage, déclaration tardive, rectification liée, refus d’UPDATE/DELETE du contenu signé, mise à jour limitée de `est_courante`, refus du Directeur à rectifier, demande tracée, accès croisé et rôles interdits. Les triggers append-only et l’unicité courante sont vérifiés sous PostgreSQL. Les tests de course valident l’ordre de verrouillage partagé avec EP-4.

## Questions restantes et risques

- **EP5-Q1 (D5) :** décision utilisateur appliquée : `observation` non blanche obligatoire pour `ANNULE`, `REPORTE` et `PARTIEL`; limite technique de 1 000 caractères.
- **EP5-Q2 (décidée) :** alerte in-app minimale au Délégué concerné; aucun e-mail pour la démo gratuite.
- **EP5-Q3 (EP2-Q7 décidée) :** après archivage à trois mois, les données sont conservées sans limite. Admin seul voit IP/user-agent et l’audit complet; le Directeur voit les événements dans ses classes sans IP; le Délégué voit ses propres déclarations sans IP. Les données signées et preuves d’intégrité restent immuables; `enseignant_source` est visible uniquement dans les occurrences du périmètre autorisé.
- **EP5-Q4 (décidée) :** le jeton peut être réutilisé pendant 5 minutes pour signer plusieurs lots; le rejeu du même lot est protégé par sa clé d’idempotence.
- **EP5-Q5 (décidée) :** aucune séance imprévue dans le pilote; seules les séances planifiées et les occurrences de rattrapage sont déclarables.
- **EP5-Q6 (décidée) :** la ré-authentification par mot de passe suffit pour le pilote; aucun OTP n’est requis.

