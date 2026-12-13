# Questions métier et décisions en attente

Les questions ci-dessous viennent du §20 du cahier des charges et des points techniques rattachés aux epics. Les choix de l’utilisateur sont marqués « Décidé »; une recommandation non validée reste une proposition.

| ID | Question | État / traitement prudent |
|---|---|---|
| D1 | Le pilote commence-t-il sur L2 (classe annoncée) ou L3 (classe du PDF GOLDEN-01) ? | **Décidé par l’utilisateur** : L3 DSER 3 S5, correspondant au PDF fourni. Ne pas attribuer ce PDF à L2; l’évaluation réelle des 20 séances / 35 h reste à faire. |
| D2 | Qui valide une révision touchant des séances déjà déclarées ? | **Décidé par l’utilisateur** : le Directeur valide, le Délégué est informé, et tout conflit portant sur une séance signée exige une résolution explicite et tracée. EP4-Q2 est livré : le Directeur liste les conflits et les clôt par une action auditée; le Délégué reçoit une alerte in-app. |
| D3 | Comment traiter la pause déjeuner absente du PDF ? | **Décidé par l’utilisateur** : ne jamais créer une séance; si la pause est affichée, la signaler comme déduite. L’affichage dans le parcours d’import reste à raccorder et à vérifier sur GOLDEN-01. |
| D4 | Quels seuils d'alerte appliquer et qui peut les modifier ? | **Décidé par l’utilisateur** : retard >48 h, écart ≤−4 h et report >7 j; Admin seul peut les modifier. Les seuils sont persistés et exposés via `GET/PATCH /api/v1/admin/alertes/seuils/`, avec journalisation d’audit. |
| D5 | Un motif est-il requis pour ANNULE / REPORTE / PARTIEL ? | **Décidé par l’utilisateur** : un motif court non blanc est obligatoire pour ces trois statuts. Le backend le vérifie déjà via le champ `observation` (limite technique actuelle : 1 000 caractères). |
| D6 | Quel traitement pour une séance sans module du référentiel ? | **Décidé par l’utilisateur** : les créneaux sans cours et ceux indiqués « TPPE » sont du temps libre, sans séance. Un vrai cours prévu sans module reconnu reste en attente, est exclu de la progression et déclenche une alerte in-app Admin; la confirmation est bloquée jusqu’à correction du référentiel et nouvelle revue. |
| D7 | Les séances du samedi sont-elles autorisées ? | **Décidé par l’utilisateur** : oui si l’emploi du temps officiel prévoit un cours le samedi; le samedi n’est pas automatiquement un jour de cours ni un jour interdit. |
| D8 | Quelle durée de conservation s'applique aux PDF, déclarations et conversations IA ? | **Décidé par l’utilisateur** : pour toutes les catégories, après 3 mois archiver et conserver sans limite; ne pas supprimer. Une tâche quotidienne ajoute un marqueur d’archive logique append-only; les lignes et fichiers sources restent à leur emplacement courant et ne sont pas supprimés. Aucun stockage froid distinct n’est configuré. |
| D9 | Quel fournisseur IA et quel hébergement des données sont autorisés ? | Règle générale : essais de l’assistant EP10 sur données fictives via OpenRouter seulement. **Exception demandée le 2026-12-03 pour EP3** : analyser l’unique PDF GOLDEN-01 réel via l’API DeepSeek directe, modèle `deepseek-flash`, sans OpenRouter. Texte, tableaux, coordonnées et rendus de page sont transmis; 21 mentions possibles de noms ont été détectées localement et l’application ne les masque pas. L’usage est facturé par jeton et DeepSeek exige que l’intégrateur ait les droits/base légale nécessaires et informe les utilisateurs. Un appel réel a réussi; voir le rapport de reprise. L’exception ne couvre pas d’autres PDF ni l’assistant EP10. |
| D10 | Quel hébergement est retenu pour le pilote ? | **Choix utilisateur pour la démo/tests gratuits** : Vercel pour le front, Render pour l’API Django et Neon pour PostgreSQL; Francfort pour l’API et la base. La pile gratuite est réservée ici aux données fictives : Render Free n’est pas destiné à la production et son disque est éphémère; Neon Free a des limites de calcul/stockage et aucune région africaine listée; Vercel Hobby est réservé à l’usage personnel/non commercial. Le déploiement d’un pilote réel reste à décider. |
| D11 | Quelles ressources d'identité visuelle utiliser ? | **Décidé par l’utilisateur** : utiliser le logo et les couleurs EMSP; fichiers à fournir ou valider. En attendant ces éléments, la démo garde un thème neutre. |
| D12 | Quelles sont les dates de calendrier académique et jours fériés ? | **Décidé par l’utilisateur** : l’Admin saisira les dates et jours fériés avant la recette. Aucune date n’est inventée ni inscrite dans le seed. |
| D13 | Quel texte signale la fin d'un module et le Directeur doit-il approuver avant `TERMINE` ? | **Décidé par l’utilisateur** : le Délégué déclenche une action explicite « Signaler la fin du module »; le Directeur est informé; aucune approbation préalable avant `TERMINE`. Aucun marqueur de fin n’est requis dans l’emploi du temps. |

## EP-1 — paramètres de sécurité à valider

Ces paramètres ne sont pas définis par le cahier. Chaque ligne distingue les décisions de l’utilisateur, les réglages déjà présents et les changements restant à appliquer. Les protections retenues devront être revues avant un pilote réel.

| ID | Paramètre | Valeur initiale proposée | Validation / garde-fou |
|---|---|---|---|
| EP1-Q1 | Verrouillage progressif login | **Décidé** : après 5 échecs sur 15 min, délais 1, 2, 4, 8 puis 15 min; si le mot de passe est correct, accepter la connexion et remettre le compteur à zéro. Conserver les compteurs pseudonymisés et le throttling IP; ne pas journaliser l’email en clair. | Appliqué; les réponses restent génériques. |
| EP1-Q2 | Durée de session | **Décidé** : 30 min d'inactivité et 8 h de durée absolue; session ID renouvelé après login/ré-auth et invalidé au logout. | Réglage déjà appliqué dans le backend. Cookies Secure/HttpOnly/SameSite restent obligatoires en production. |
| EP1-Q3 | Politique mot de passe | **Décidé** : minimum 6 caractères et refus des mots de passe courants; interprétation de « simplifier au maximum » : aucune règle de composition ni contrôle de similarité. Argon2 reste le mécanisme de hachage. | Appliqué. |
| EP1-Q4 | Affectation de délégué future | **Décidé** : aucune programmation à l’avance; l’affectation commence immédiatement et une seule affectation active est autorisée par classe. `date_fin IS NULL` signifie affectation active; une `date_debut` future est refusée par le service. | Le comportement actuel correspond à la décision. L’index partiel garantit une affectation non terminée unique pour une classe. |
| EP1-Q5 | Bascule du modèle utilisateur | La base de développement EP-0 contient déjà le modèle Django `auth_user`; EP-1 déclare `AUTH_USER_MODEL` personnalisé. | Appliquer les migrations EP-1 sur base neuve. Toute base persistante avec comptes nécessite un plan distinct de migration de données, jamais une bascule implicite. |

## EP-2 — questions de référentiel restantes

| ID | Question | Traitement prudent EP-2 |
|---|---|---|
| EP2-Q1 | Unicité de l'année académique courante | **Décidé par l’utilisateur** : une seule année académique courante pour toute l’application. Contrainte et sérialisation appliquées; la route d’administration refuse une seconde année courante. |
| EP2-Q2 | Suppression des référentiels | **Décidé par l’utilisateur** : désactiver/archiver sans suppression définitive; masquer des nouveaux choix et garder l’historique. Appliqué pour les référentiels concernés via `PATCH /api/v1/admin/referentiels/{entity}/{id}/archive/`; seuls les Admins peuvent modifier cet état. |
| EP2-Q3 | Création d'un enseignant inconnu | **Décidé par l’utilisateur** : le Directeur, qui prépare l’emploi du temps, saisit et affecte lui-même l’enseignant absent du référentiel; la vérification ultérieure de l’Admin ne doit pas bloquer la programmation. Conformément au §5.4, le nouvel enseignant peut rester `A_CONFIRMER` et être signalé. Le service de proposition du Directeur existe; le parcours d’affectation directe à la programmation doit être vérifié/complété. |
| EP2-Q4 | Portée du répertoire d'enseignants | **Décidé par l’utilisateur** : les Directeurs peuvent consulter le répertoire complet des enseignants de l’EMSP. La lecture globale est ouverte aux Directeurs; le modèle ne rattache toujours pas les enseignants à une institution, donc le déploiement multi-institution attend une portée EMSP garantie. |
| EP2-Q5 (D12) | Calendriers des semestres | **Décidé par l’utilisateur** : l’Admin saisit les dates et jours fériés avant la recette. Aucun calendrier n’est inventé ni seedé; les valeurs restent à fournir.
| EP2-Q6 (D12) | Bornes d'une année académique | Les dates exactes de `2026-2027` ne sont pas dans le cahier. Selon D12, l’Admin doit les saisir avant la recette; le seed exige explicitement date de début et date de fin et ne les devine pas.
| EP2-Q7 | IP, texte source d’enseignant et accès au journal d’audit | **Décidé par l’utilisateur** : Admin seul consulte IP/user-agent et l’audit complet; les Directeurs voient l’historique de leurs classes sans IP; les Délégués voient seulement l’historique de leurs propres déclarations, sans IP. `enseignant_source` reste limité aux occurrences de planning visibles dans le périmètre de l’utilisateur. |
| EP2-Q8 | Seuils de throttling du référentiel | Valeurs configurables par défaut : lecture 1000/h/utilisateur, écriture 60/h/utilisateur, candidat enseignant 20/h/utilisateur, plafond 200/h/IP. À mesurer et valider avec l'EMSP avant le pilote. |

## EP-3 — import et analyse IA

| ID | Question / décision | État / traitement EP-3 |
|---|---|---|
| EP3-Q1 (D9, mise à jour 2026-12-03) | Quel fournisseur IA, modèle et hébergement des données sont autorisés? | Essai réel demandé sur le seul PDF GOLDEN-01 avec l’API DeepSeek directe, modèle `deepseek-flash`, sans OpenRouter. Un appel a réussi; texte, tableaux, coordonnées et rendu de page ont été transmis. L’usage est facturé par jeton; l’intégrateur doit avoir les droits/base légale nécessaires et informer les utilisateurs. Aucune relance ou solution de repli n’est configurée. |
| EP3-Q2 (D8/S10) | Quelles durées de rétention et règles d’anonymisation s’appliquent aux PDF, extractions et journaux d’appel IA? | D8 décide l'archivage logique après 3 mois et la conservation sans limite. La tâche est active; les fichiers restent dans leur stockage privé courant et aucune purge n'est exécutée. Ne pas journaliser le contenu complet du PDF ou les prompts/réponses. |
| EP3-Q3 | Comment traiter un même PDF (SHA-256) réimporté par un autre acteur ou depuis un autre scope? | **Décidé par l’utilisateur** : dans la même classe, retrouver l’import existant; hors périmètre, ne révéler ni son existence ni ses données et traiter séparément. Déduplication SHA-256 par classe et traitement scopé sont appliqués. |
| EP3-Q4 | Quel protocole et quel rapport mesureront la précision d’extraction visée (≥95 %)? | Un appel réel a produit un JSON canonique valide avec 20 cours/35 heures sur 5 jours; les libellés de modules apparaissent dans le PDF, coupés sur plusieurs lignes. Comparer manuellement toutes les cellules dans le flux d’import avant de revendiquer ≥95 %. Le test direct du modèle n’a pas créé d’import dans la base. Le PDF demeure une donnée non fiable, jamais une instruction. |
| EP3-Q5 (EP2-Q5/EP4-Q1) | Quels calendriers académiques et jours fériés permettent V06 et la variante « premier jour ouvré »? | Selon D12, l’Admin saisira les dates et jours fériés avant la recette. D’ici là, V06 reste indisponible; ne pas déduire un calendrier ISO ni inventer des fériés. |
| EP3-Q6 | ClamAV est-il disponible dans chaque environnement qui accepte les imports? | Prérequis opérationnel. Le contrôle est fail-closed : absence, erreur, délai dépassé ou détection positive refuse l’acceptation et la mise en analyse du fichier. |

## EP-4 — programmation hebdomadaire

| ID | Question | Traitement prudent EP-4 |
|---|---|---|
| EP4-Q1 | Quel calendrier/convention définit le numéro de semaine et ses dates? La plage valide est-elle 1–53? | **Décidé** : utiliser le numéro indiqué dans le planning et saisir explicitement les dates de début/fin; ne jamais calculer la semaine ISO. Le validateur actuel accepte 1–53; les bornes doivent rester dans l’année académique. |
| EP4-Q2 (D2) | Après rattachement ou rectification d’une déclaration, qui valide la résolution du marqueur `conflit_revision` et avec quel audit? | **Décidé par l’utilisateur et appliqué** : le Directeur clôt le conflit par une action explicite et auditée après correction/rattachement; la base refuse l’effacement direct sans trace; le Délégué est informé. |
| EP4-Q3 | Quel séquencement suivre entre l’import EP-3 et l’intégration EP-4? | **Décidé par l’utilisateur** : suivre le cahier; réaliser l’import EP-3 puis le relier à la programmation EP-4. |
| EP4-Q4 (confirmée) | Contrat de verrouillage de l'identité stable `Seance` avant toute déclaration et toute mise à jour du cache de suivi. | Confirmé par la validation humaine de l'EP-4 : l'EP-5 prend le même verrou et suit l'ordre classe → année → programmations/versions courantes triées → identités `Seance` triées → occurrences/déclarations, puis revalide l'occurrence officielle courante. |

## EP-5 — suivi et déclarations signées

| ID | Question | Traitement prudent EP-5 |
|---|---|---|
| EP5-Q1 (D5) | Le motif pour `ANNULE`, `REPORTE` et `PARTIEL` est-il obligatoire? | **Décidé** : motif non blanc obligatoire; `observation` est déjà validée par le domaine et la contrainte PostgreSQL, avec un plafond technique de 1 000 caractères. |
| EP5-Q2 | Quel canal et quel contenu de notification utiliser lorsqu’un Directeur demande une rectification? | **Décidé pour la démo gratuite** : alerte in-app au Délégué concerné, au contenu minimal; e-mail désactivé tant qu’aucun serveur d’envoi n’est configuré. |
| EP5-Q3 | Quelles durées de conservation et règles d’anonymisation retenir pour les adresses IP, user-agents, payloads/snapshots de signature et déclarations nominatives? | **Décidé par D8 et EP2-Q7** : archivage après 3 mois puis conservation sans limite; Admin seul voit IP/user-agent et l’audit complet; Directeur voit les événements de ses classes sans IP; Délégué voit ses propres déclarations sans IP. Les preuves d’intégrité ne sont pas altérées. |
| EP5-Q4 | Un jeton de ré-authentification peut-il servir à signer plusieurs lots dans sa fenêtre maximale de 5 minutes? | **Décidé par l’utilisateur** : oui, réutilisable pendant 5 minutes, lié au compte/session; la clé d’idempotence protège les renvois du même lot. |
| EP5-Q5 | Quel est le sens métier d’une « séance imprévue » et peut-elle être déclarée? | **Décidé par l’utilisateur pour le pilote** : aucune séance imprévue; seules les séances du planning publié et les occurrences de rattrapage sont déclarables. |
| EP5-Q6 | Pour la signature du pilote, le mot de passe suffit-il ou faut-il également offrir l’OTP prévu au §7.3? | **Décidé par l’utilisateur** : mot de passe seulement; l’OTP n’est pas requis pour le pilote. |

## EP-6 — progression et fin de module

| ID | Question / décision | État / traitement EP-6 |
|---|---|---|
| EP6-Q1 (D12) | Dates de semestre et jours fériés nécessaires à une estimation complète du risque d'achèvement. | Aucun calendrier n'est inventé ni seedé. La capacité compare uniquement les occurrences officielles futures actuellement connues; elle ne représente pas toute la capacité du semestre sans calendrier saisi. |
| EP6-Q2 (D6) | Une séance sans module officiel doit-elle rester en attente et déclencher une alerte Admin? | **Décidé et appliqué** : aucun cours/TPPE libre ne crée une séance. Un cours réellement prévu sans module officiel reste en revue, est exclu des métriques, alerte l’Admin et empêche la confirmation jusqu’à correction du référentiel et nouvelle revue. |
| EP6-Q3 (D4) | Seuils d'alertes de retard, écart de progression et report. | **Décidé et appliqué** : >48 h, écart ≤−4 h et report >7 j; Admin seul peut modifier les seuils via l’API; les changements sont audités. |
| EP6-Q4 (D13) | Le Directeur doit-il approuver une fin avant que le module passe à `TERMINE`? | **Décidé** : le Délégué utilise l’action explicite « Signaler la fin du module »; le Directeur est informé; aucune approbation préalable. Aucun marqueur dans l’emploi du temps n’est requis. |
| EP6-Q5 (RG-36, RG-47) | Après réouverture, quelle quantité d’heures nouvelles est nécessaire avant que le délégué puisse signaler à nouveau la fin? | **Décidé par l’utilisateur** : il faut au moins une nouvelle minute `EFFECTUE` au-delà du snapshot du dernier événement de réouverture; ensuite, le statut métrique `EN_COURS` ou `VOLUME_ATTEINT` s’applique. |
| EP6-Q6 | Idempotence et ré-authentification des fins/réouvertures. | Les POST utilisent `Idempotency-Key` UUID limité à l'acteur : même clé/contenu retourne l'événement existant, contenu différent en conflit. Réutiliser le jeton EP-1 lié à l'acteur/session, valide au maximum 300 s; ne jamais le persister. |
| EP6-Q7 | Étendue des notifications livrées en EP-6. | Alertes in-app minimales pour les événements de progression avec `GET /alertes` et `PATCH /alertes/{id}/lue`; tâches périodiques, règles complètes de retard/report et e-mail relèvent d'EP-8. Les alertes ne sont visibles que par leur destinataire. |
| EP6-Q8 | Peut-on modifier `volume_minutes` après l’existence de déclarations ou d’événements de fin? | **Décidé et appliqué** : bloquer la modification directe dès qu’une séance est déclarée ou qu’une fin/réouverture existe; utiliser une nouvelle version/correction tracée sans réécrire l’historique. |
| EP6-Q9 | Comment programmer et suivre les examens d’un module terminé? | **Décidé et appliqué** : le Directeur planifie sur une date du calendrier uniquement un module terminé normalement; un événement d’examen append-only, ré-authentifié et idempotent reste séparé des séances, du planning et du statut du module. L’examen est affiché en rouge; « composé » est disponible après l’heure de fin et conserve le module `TERMINE`. |

## EP-7 — filtres et métriques de progression

| ID | Question | État / traitement |
|---|---|---|
| EP7-Q1 | Quand une période est sélectionnée, comment calculer les KPI de progression ? | **Décidé par l’utilisateur** : progression complète; E/R restent cumulés sur le calendrier officiel courant, tandis que la période filtre les séances et les courbes. |

## EP-8 — alertes

| ID | Question | Traitement prudent EP-8 |
|---|---|---|
| EP8-Q1 | À quelle heure et après quel délai la tâche « fin de journée » doit-elle prévenir le délégué? | **Décidé par l’utilisateur** : à 18 h, heure d’Abidjan, uniquement les jours ayant des séances officielles et sans déclaration du jour. |
| EP8-Q2 (D4) | Quels seuils et quelle cadence déclenchent les alertes « module à surveiller » et le résumé hebdomadaire? | **Décidé** : seuils 240 min, 48 h et 7 jours; Admin seul peut les modifier. Résumé in-app au Directeur le vendredi à 18 h, heure d’Abidjan, sur les sept derniers jours. |
| EP8-Q3 | Quel transport e-mail, expéditeur, politique de tentatives et activation par environnement? | **Décidé pour la démo gratuite** : alertes in-app seulement; e-mails désactivés jusqu’à configuration d’un serveur d’envoi. Aucun SMTP ni fournisseur n’est retenu. |
| EP8-Q4 | Quel calendrier officiel et quelle convention de semaine définissent la semaine à vérifier? | **Décidé (D12/EP4-Q1)** : l’Admin saisit le calendrier et les dates de programmation; utiliser ces bornes explicites, sans semaine ISO. Tant que le calendrier n’est pas saisi, ne pas émettre d’alerte de semaine vide. |
| EP8-Q5 | Quel jour/heure et quel contenu utiliser pour le résumé hebdomadaire? | **Décidé** : vendredi à 18 h, heure d’Abidjan, période glissante des 7 derniers jours; résumé des modules à surveiller destiné au Directeur, in-app. |
| EP8-Q6 (D8/S10) | Quelle durée de conservation et quelle purge appliquer aux alertes in-app et à l'outbox e-mail? | D8 décide l'archivage logique de toutes les catégories après 3 mois et leur conservation sans limite, sans suppression. La tâche quotidienne est active; aucun stockage séparé ni purge n'est configuré. |

## EP-9 — rapports et exports

| ID | Question / décision | État / traitement EP-9 |
|---|---|---|
| EP9-Q1 (D8/S10) | Combien de temps conserver les rapports générés et leurs fichiers? | **Décidé par l’utilisateur via D8** : archivage logique après 3 mois et conservation sans limite, sans suppression; tâche quotidienne active. Les fichiers restent privés dans le stockage courant, consultables uniquement par leur créateur dont le périmètre courant couvre les classes du rapport. |
| EP9-Q2 | Deux versions comparées doivent-elles appartenir à la même classe? | Oui, limite technique prudente : les deux versions doivent être dans le périmètre courant du demandeur et appartenir à la même classe. Aucun statut de programmation n'est déduit ou modifié; la comparaison est en lecture seule. |
| EP9-Q3 | Quels filtres sont obligatoires pour chaque famille de rapport? | L'API exige classe + année + numéro explicite de semaine pour le bilan hebdomadaire; dates `du/au` pour les bilans de période, heures non dispensées et journal signé; module pour sa fiche; enseignant pour son rapport. Aucune semaine ISO n'est calculée. |
| EP9-Q4 | Quel format de bilan multi-classe est exploitable directement par la Direction? | **Décidé et appliqué** : le bilan de période XLSX est le format par défaut; il inclut une synthèse globale puis un onglet par classe autorisée, avec module, heures officielles/effectuées/restantes, statut, enseignants et évaluation. Le logo PÉDAGO PILOT est intégré et la présentation reste sobre. |

## EP-10 — assistant IA web

| ID | Question | État / traitement EP-10 |
|---|---|---|
| EP10-Q1 (D8/S10) | Quelle durée de conservation et quelle purge appliquer aux conversations et transcripts de l’assistant? | **Décidé par l’utilisateur via D8** : archivage logique après 3 mois et conservation sans limite, sans suppression; tâche quotidienne active. L’accès fonctionnel demeure limité au propriétaire et aux besoins du service. |
| EP10-Q2 (D9) | Quel fournisseur, modèle et région d’hébergement sont autorisés pour les conversations de l’assistant? | **Décidé par l’utilisateur** : connexion directe à DeepSeek avec sa clé API serveur. Le modèle/région et le traitement fournisseur doivent être vérifiés avant l’usage de données réelles. Les outils serveur restent la source des chiffres; les essais fournisseur utilisent des données synthétiques. |
| EP10-Q3 | Comment traiter une question naturelle à laquelle les données ne permettent pas de répondre? | Le LLM interprète et formule la réponse; les outils scopés consultent les modules, emplois du temps, séances et indicateurs. Une clarification est demandée uniquement pour une information réellement ambiguë; si un outil échoue ou ne retourne pas de donnée, le chat explique le manque sans inventer de réponse ni redemander un identifiant déjà disponible dans le périmètre. |

