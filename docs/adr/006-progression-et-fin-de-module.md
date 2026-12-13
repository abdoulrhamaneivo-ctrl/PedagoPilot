# ADR-006 — Progression et fin de module

- **État :** plan d’architecture approuvé pour l’EP-6; questions métier restantes listées ci-dessous
- **Date :** 2026-11-25
- **Source métier :** `Documentation/PEDAGO_PILOT_Cahier_des_charges_v2_1.md`, §§8, 9.3, 12, 13, 14, 16, 18, 19 et 20; RG-25 à RG-37, RG-38, RG-46 et RG-47

## Contexte

EP-5 fournit les déclarations courantes et leur historique immuable. `referentiel.Module` porte déjà le volume officiel, le statut et une date de clôture; `planning.SeanceVersion` porte les durées, le module, le type de séance, l’origine du rattrapage et l’indice `fin_module_annoncee`. Les apps Django `progression` et `alerts` sont enregistrées mais ne contiennent encore aucun modèle métier.

L’EP-6 consomme les séances de la version officielle courante et les déclarations courantes EP-5. Les métriques restent recalculables depuis ces sources; aucun agrégat métier n’est une source de vérité persistante.

## Décisions

### 1. Calculs et statuts

- Les règles de calcul restent dans `apps/progression/domain.py`, en minutes entières. L’agrégation SQL et le calcul indépendant du domaine doivent suivre les mêmes règles.
- Calculer E à partir des occurrences de la programmation officielle courante dont la déclaration courante est `EFFECTUE`. Un statut `PARTIEL`, `NON_EFFECTUE`, `ANNULE` ou `REPORTE` rapporte zéro heure effectuée pour la séance d’origine (RG-25 à RG-28). Seule une occurrence `RATTRAPAGE` déclarée `EFFECTUE` compte ses propres minutes; l’origine reportée ne compte jamais deux fois (RG-27).
- Les métriques exposées comprennent V, E, R=max(0,V−E), D=max(0,E−V), taux E/V, heures non dispensées par statut, heures programmées échues, écart E moins heures échues et capacité future des occurrences officielles actuellement connues. Une occurrence sans module est exclue des agrégats de module (EP6-Q2 / D6).
- Une séance future n’est ni non effectuée ni échue; une séance sans déclaration contribue aux alertes de retard selon les seuils configurés mais pas aux heures effectuées.
- Statuts métriques hors garde après réouverture : `NON_COMMENCE` quand aucune séance n’est `EFFECTUE`; `EN_COURS` quand 0<E<V; `VOLUME_ATTEINT` quand E≥V sans nouvelle fin signalée. Après le dernier événement `REOUVERTURE` ou `REOUVERTURE_AUTO` (RG-36, RG-47), une garde maintient toutefois le statut à `EN_COURS`, même si E=0, jusqu’à ce que E dépasse le snapshot E de cette réouverture d’au moins une minute. Ce seuil d’une minute `EFFECTUE` est décidé par l’utilisateur (EP6-Q5). Une fois la garde levée, le statut métrique est `EN_COURS` si E<V ou `VOLUME_ATTEINT` si E≥V. `TERMINE` et `CLOTURE_EXCEPTIONNEL` ne surviennent qu’après l’acte du délégué. Ni E≥V ni `fin_module_annoncee` ne termine automatiquement le module (RG-34, RG-46).
- Les métriques sont dérivées à la lecture/recalcul. Seuls les champs de statut/date de clôture de `Module` constituent un cache dérivé; le service de progression les met à jour dans la même transaction que l’événement de fin/réouverture, la mise à jour du cache et l’audit. Un cache peut être reconstruit depuis les déclarations, occurrences et événements.
- En l’absence de calendrier de semestre configuré, la capacité future ne couvre que les séances officielles actuellement programmées; elle ne prétend pas mesurer le risque sur tout le semestre (EP6-Q3).

### 2. Registre append-only des fins et réouvertures

- `apps/progression/models.py` ajoute `FinModule`, journal immuable des événements `FIN_NORMALE`, `FIN_ANTICIPEE`, `REOUVERTURE` et `REOUVERTURE_AUTO`. Il conserve le module, le type, l’acteur ou le système, l’instant, le snapshot E/R en minutes, la justification/observation, et le hash de signature lorsqu’il s’applique.
- PostgreSQL interdit UPDATE, DELETE et TRUNCATE sur `fin_module`. Les contraintes protègent les valeurs/relations d’événement et les champs requis. L’historique des fins n’est jamais remplacé par le statut courant du module.
- Fin normale : le délégué de la classe, après ré-authentification, ne peut signaler la fin que si E≥V; le service ajoute `FIN_NORMALE` et passe le cache de module à `TERMINE`.
- Fin anticipée : si E<V, le délégué doit fournir une observation non blanche; le service ajoute `FIN_ANTICIPEE` et passe le cache à `CLOTURE_EXCEPTIONNEL`. Le snapshot conserve les heures restantes de la clôture; les heures enregistrées ne sont pas supprimées (RG-35).
- Réouverture manuelle : le directeur du périmètre fournit une justification et une ré-authentification; le service ajoute `REOUVERTURE` et passe le cache à `EN_COURS`. Les fermetures antérieures restent consultables (RG-36).
- La date de clôture sur `Module` est un cache de la clôture courante: elle est mise à jour par un événement de fin et effacée par une réouverture; l’historique faisant foi reste dans `FinModule`.
- Les appels POST utilisent une clé `Idempotency-Key` UUID limitée à l’acteur : même clé et même contenu rendent le même événement; même clé avec un autre contenu renvoie un conflit. La ré-authentification réutilise le jeton EP-1 lié à l’acteur/session et valide au maximum 300 secondes; le jeton n’est jamais persisté. La clé d’idempotence protège le rejeu de l’action.

### 3. Réouverture automatique et intégration EP-4/EP-5

- Une réouverture automatique est créée uniquement quand une ou plusieurs nouvelles occurrences liées à un module `TERMINE` ou `CLOTURE_EXCEPTIONNEL` entrent dans la version officielle courante. Les séances de versions brouillon, annulées ou remplacées ne déclenchent rien (RG-47).
- L’EP-4 appelle le cas d’usage de progression dans la transaction de confirmation/validation de la programmation officielle, avec les IDs de modules ajoutés par le diff. La mise à jour du module, `REOUVERTURE_AUTO`, l’audit et les alertes sont atomiques avec la publication de la version. Aucune logique n’est ajoutée à un signal Django.
- Après une signature ou rectification EP-5, le service de suivi demande le recalcul des modules affectés dans la transaction de déclaration. Les identifiants de module sont traités dans l’ordre UUID stable.
- Toutes les écritures sensibles verrouillent la classe en premier. Les use cases qui manipulent aussi le planning conservent ensuite l’ordre EP-4/EP-5 classe → année → programmations/versions → identités de séance → occurrences/déclarations; les modules sont verrouillés par identifiant trié avant leur mutation. Aucune voie ne prend le verrou classe après un verrou module.
- La réouverture automatique ajoute l’acteur `SYSTEME`, passe le cache à `EN_COURS`, conserve les snapshots antérieurs et crée des alertes in-app pour le délégué et le directeur concernés. Après le dernier événement de réouverture, le cache reste `EN_COURS` jusqu’à ce que E dépasse le snapshot E de réouverture d’au moins une minute; ce seuil d’une minute `EFFECTUE` est décidé par l’utilisateur (EP6-Q5). Ensuite, le statut métrique normal s’applique. Une nouvelle fin ne peut être signalée qu’après cette condition de nouvelle activité.

### 4. Alertes EP-6 et raccord EP-8

- `apps/alerts/models.py` ajoute le minimum d’alerte in-app attendu par le schéma : destinataire, type, payload JSON minimal, canal in-app, création, lecture éventuelle et clé de déduplication unique.
- EP-6 crée des alertes idempotentes pour volume atteint/dépassement (directeur), fin à signaler (délégué), fin signalée (directeur) et module rouvert (délégué et directeur). Les payloads contiennent l’identifiant/résumé nécessaire, sans données de déclaration ou PII superflues.
- `GET /alertes` ne retourne que les alertes du destinataire authentifié; `PATCH /alertes/{id}/lue` ne peut marquer comme lue qu’une alerte appartenant à ce destinataire. Ces lectures/modifications restent scopées et ont des tests d’accès croisé.
- La planification périodique, les alertes de retard/report, les canaux e-mail et les tâches de livraison sont raccordés à EP-8. Les règles de progression EP-6 ne supposent pas qu’un e-mail a été envoyé.

### 5. Contrat API, scope et répartition des couches

- `GET /modules?classe=&statut=` et `GET /modules/{id}` exposent les métriques recalculables dans le scope du Directeur, du Délégué de sa classe ou de l’Admin.
- `POST /modules/{id}/signaler-fin` est réservé au délégué affecté; `POST /modules/{id}/rouvrir` au directeur affecté. Les rôles interdits sont refusés et un module hors périmètre renvoie 404. Les actions de clôture/réouverture demandent `reauth_token` et `Idempotency-Key`.
- Les contraintes/scopes du registre appartiennent à `progression/models.py` et ses migrations; les calculs purs à `progression/domain.py`; les lectures et verrouillages à `progression/selectors.py`; les transactions, ré-authentifications, audit, idempotence, événements et caches à `progression/services.py`; les validateurs REST, permissions et OpenAPI à `progression/api/`.
- Les alertes appartiennent à `alerts/models.py`, `selectors.py`, `services.py` et `api/`. `Scope.filter_queryset` doit être étendu au modèle `progression.FinModule`; les alertes sont limitées au destinataire. Les routes sont ajoutées dans `backend/api/urls.py`.
- Le service de progression peut lire les selectors `planning` et `suivi`; les services EP-4/EP-5 lui transmettent les modules à recalculer/réouvrir. Aucune règle métier ne réside dans les vues, serializers, modèles ou signaux.

### 6. Portes de test

- Tests purs des métriques et statuts, avec propriétés Hypothesis sur les minutes entières et le non-double-comptage des rattrapages.
- Test d’intégration d’équivalence entre agrégat SQL et recalcul indépendant Python sur 1 000 séances générées (AC-15, RG-32, RG-37).
- Tests PostgreSQL directs : immuabilité UPDATE/DELETE/TRUNCATE de `FinModule`, cohérence des snapshots/justifications et maintien atomique du cache Module.
- Tests d’API couvrant AC-11, AC-12 et AC-16; seuils, double envoi/idempotence, re-auth expirée, directeur interdit de signaler la fin, délégué interdit de rouvrir, accès croisé sur modules/alertes, audit dans la même transaction.
- D4 décide des seuils (>48 h sans déclaration, écart ≤−4 h, report >7 jours) et réserve leur modification à l’Admin. Les valeurs sont configurables par environnement; une API Admin auditée pour les modifier reste à concevoir avant exposition.

## Questions et risques à valider avant le pilote

- **EP6-Q1 (D12) :** calendrier semestre et jours fériés absents du seed; la capacité est limitée aux occurrences officielles connues et ne donne pas un risque complet sur le semestre.
- **EP6-Q2 (D6) :** décision utilisateur : les créneaux sans cours/TPPE ne créent aucune séance; un cours prévu sans module reconnu reste en attente, est exclu du calcul et déclenche une alerte Admin. L’exclusion métrique est livrée; le statut d’attente et l’alerte restent à implémenter/raccorder.
- **EP6-Q3 (D4) :** valeurs décidées : >48 h sans déclaration, écart ≤−4 h et report >7 j; Admin seul peut les modifier. La modification via paramètres d’environnement existe, mais aucun endpoint Admin n’est livré; son contrat et son audit restent à définir.
- **EP6-Q4 (D13) :** décision utilisateur : le Délégué utilise une action explicite « Signaler la fin du module »; le Directeur est informé; aucune approbation préalable avant `TERMINE`. Aucun marqueur de fin dans l’emploi du temps n’est requis.
- **EP6-Q5 (décidée) :** après réouverture manuelle ou automatique, le statut reste `EN_COURS` jusqu’à ce que E dépasse le snapshot E du dernier événement de réouverture d’au moins une minute `EFFECTUE`. Ensuite, le statut métrique `EN_COURS` ou `VOLUME_ATTEINT` s’applique selon E et V.
- **EP6-Q8 (décidée) :** bloquer la modification directe de `volume_minutes` dès qu’une séance est déclarée ou qu’un événement de fin/réouverture existe. Une correction passe par une nouvelle version ou un flux de correction tracé; elle ne réécrit ni déclarations ni snapshots append-only. Le flux de correction reste à définir et implémenter.
- Les destinataires précis d’alertes par rôle/périmètre et la cadence du résumé restent à confirmer avant la livraison complète EP-8. Les seuils D4 sont décidés et leur administration est réservée à l’Admin.

## Complément — examens et exports de pilotage

Les examens sont des événements d’évaluation distincts des séances de cours et des événements de fin de module. Seul le Directeur du périmètre peut programmer, annuler ou confirmer qu’un examen a été composé; chaque action exige une ré-authentification et une clé d’idempotence. La programmation est refusée pour un module qui n’est pas normalement `TERMINE`, pour un créneau passé, en conflit avec un examen actif ou avec une séance officielle, ou hors de l’année académique de la classe.

Chaque changement d’examen ajoute une ligne à `ExamenEvenement`. PostgreSQL interdit UPDATE, DELETE et TRUNCATE. `PROGRAMME`, `COMPOSE` et `ANNULE` décrivent l’état du dernier événement d’examen, sans changer le statut du module, ses heures, les déclarations ou le planning publié. La signature reste une preuve interne d’audit et n’est jamais rendue par l’API. Le calendrier affiche l’examen en rouge; seul un module terminé normalement et sans examen actif/déjà composé est proposé. L’action « composé » n’est disponible qu’après la fin prévue de l’examen.

Le Directeur peut demander un bilan de période pour une classe ou pour toutes ses classes autorisées. En format XLSX, l’export contient une synthèse globale puis un onglet par classe; chaque onglet présente les volumes officiels, effectués et restants, le statut, les enseignants et l’état de l’examen. Le PDF conserve les noms de classe sur chaque ligne. Les fichiers embarquent le logo PÉDAGO PILOT et demeurent privés, scopés et accessibles uniquement au propriétaire autorisé.

La navigation du calendrier vers les déclarations transporte la date choisie; cette date est préremplie, mais les règles d’accès, de séance officielle, d’heure de début et de signature demeurent contrôlées par l’API. L’assistant peut rapporter séparément l’état du module et le dernier état d’examen; ses chiffres proviennent toujours des outils serveur, jamais d’une supposition du modèle.
