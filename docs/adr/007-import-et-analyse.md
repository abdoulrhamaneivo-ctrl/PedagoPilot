# ADR-007 — Import et analyse des programmations PDF

- **État :** approuvé pour l’EP-3
- **Date :** 2026-11-25
- **Source métier :** `Documentation/PEDAGO_PILOT_Cahier_des_charges_v2_1.md`, §§4.5, 5.1–5.7, 12–14, 16, 18 et 19; RG-05, RG-08 à RG-21

## Contexte

L’EP-2 fournit les classes, années, modules, enseignants et alias. L’EP-4 fournit déjà les programmations versionnées et l’opération `prepare_programmation_version`; les versions portent `source_document_id` comme identifiant UUID. `apps.imports` est enregistrée dans Django mais ne contient pas encore de modèle, service ou API métier. Le backlog EP-3 mentionne une interface d’aperçu; cette phase reste backend uniquement, donc l’interface 3.9 est hors périmètre.

Le 3 décembre 2026, l’utilisateur a demandé un essai réel sur le seul PDF fourni `FS_MENUM_Emploi_du_temps__DSER 3 S5 Semaine 01 (2).pdf`, d’abord avec NVIDIA puis avec sa clé DeepSeek directe. Cette demande limitée supersède pour ce document la règle D9 d’essais fictifs via OpenRouter; elle n’autorise ni d’autres PDF réels ni l’usage de données réelles par l’assistant EP-10. L’adaptateur est configuré pour `deepseek-flash` sur `https://api.deepseek.com`; le serveur envoie texte, tableaux, coordonnées et rendus des pages (qui peuvent contenir les mêmes données personnelles que le PDF), mais pas le fichier PDF brut. L’analyse locale a repéré 21 mentions possibles de noms de personnes; l’application ne les masque pas. L’API DeepSeek facture les jetons et ses conditions demandent à l’intégrateur de disposer des droits/base légale nécessaires et d’informer les utilisateurs. Le 3 décembre, un appel réel a réussi : réponse JSON canonique valide, 20 cours et 35 heures; voir `docs/rapport-reprise-calendrier-llm-local.md`. Aucun repli fournisseur ni relance automatique d’inférence n’est activé. Le PDF reste une donnée non fiable, jamais une instruction. Une extraction réelle doit être mesurée et revue par un humain; les tests simulés ne s’y substituent pas.

## Décisions

### 1. Contrat de traitement et publication

- Un import suit le cycle `UPLOADED → ANALYSING → ANALYSED → READY_FOR_REVIEW | NEEDS_REVIEW | BLOCKED`, avec les issues techniques `FAILED`, et les états finaux `CONFIRMED` ou `DISCARDED`. Une reprise explicite et les tentatives automatiques sont permises depuis `FAILED`, dans les limites du §5.7.
- `READY_FOR_REVIEW` signifie que les contrôles bloquants sont levés et qu’aucun choix humain n’est nécessaire; cela ne publie pas la programmation. `NEEDS_REVIEW` permet les corrections et décisions humaines dans le périmètre autorisé. `BLOCKED` couvre notamment une classe inconnue, contradictoire ou hors périmètre; il ne peut pas être confirmé sans nouvelle analyse après clarification admissible.
- La confirmation humaine de l’import fait passer `ImportDocument` à `CONFIRMED` et enregistre le lien vers une `ProgrammationVersion`; ce statut ne signifie pas que cette version est officielle. Le service appelle `planning.services.prepare_programmation_version` avec des entrées structurées et validées et transmet le `source_document_id`. EP-4 choisit `BROUILLON` ou `A_VALIDER` selon les déclarations/signatures touchées. Pour une version `BROUILLON`, le flux EP-4 poursuit par `confirm_programmation_version`; une version `A_VALIDER` reste non officielle jusqu’à `validate_programmation_revision` par un Directeur conformément à RG-21. EP-3 ne force jamais `OFFICIELLE` et ne contourne aucune transition EP-4.
- L’analyse, l’identification certaine, une mention « FIN » ou le LLM ne publient jamais une version officielle.
- Si une programmation officielle existe déjà pour la même classe, année et semaine, suivre le flux de révision d’EP-4 (RG-09, AC-03); ne pas créer une deuxième version officielle. Les conflits touchant des séances signées suivent RG-20/21.
- Dépôt, corrections humaines, décisions de rapprochement, confirmation, abandon et transitions sensibles sont des cas d’usage transactionnels avec audit dans la même transaction. Les tâches Celery ne publient aucune programmation.

### 2. Fichier, stockage et déduplication

- Chaque import accepté conserve le PDF original et son SHA-256, y compris s’il finit `BLOCKED` ou `DISCARDED` (RG-13). Le stockage est privé, hors racine web, sans URL publique directe; toute lecture ultérieure doit passer par une route authentifiée et scopée.
- Avant acceptation, vérifier le type MIME réel, le format PDF, la taille maximale de 10 Mo et le nombre de pages (1 à 3) (V10). Scanner avec ClamAV avant de lancer le traitement.
- ClamAV est fail-closed : scanner absent, erreur, délai dépassé ou détection positive empêche l’acceptation et la mise en file d’analyse; aucun fichier non scanné n’entre dans le pipeline normal. Le comportement de réponse HTTP reste celui de l’erreur API normalisée.
- D’après EP3-Q3, un même SHA-256 réimporté dans la même classe doit retrouver l’import existant, y compris si l’acteur change. Un import hors périmètre ne doit jamais être révélé; un autre périmètre est traité séparément. Le code actuel ne déduplique qu’au sein du même acteur; la déduplication par classe, l’isolation et la sérialisation concurrente restent à implémenter.
- Les journaux ne contiennent ni PDF, ni texte extrait complet, ni observation, ni secret. Les métadonnées d’analyse minimales et les hashes peuvent être consignés conformément à S8/S10. D8 décide l’archivage après trois mois et la conservation sans limite; les modalités d’archive et d’accès restent à définir.

### 3. Extraction hybride et interface IA

- Le contrat de sortie est le JSON canonique §4.5, versionné et validé par schéma. Chaque valeur déduite porte une confiance bornée entre 0 et 1 et une preuve `evidence`; les données absentes ne sont pas inventées (RG-14).
- L’extraction textuelle/tableau/positions fournit les éléments source; la structuration IA reçoit seulement le contenu minimal utile. L’IA vision est nécessaire pour les scans et intervient selon la règle de réconciliation pour les désaccords. Le contenu du PDF est toujours traité comme donnée non fiable, jamais comme instruction.
- L’appel du modèle passe par un port `LLMClient` injectable. OpenRouter et NVIDIA restent disponibles comme adaptateurs optionnels; pour l’essai demandé, DeepSeek direct utilise `deepseek-flash`, la sortie JSON et les rendus de page. L’usage est facturé par jeton; aucune estimation certaine n’est disponible avant la réponse du fournisseur. Aucun fournisseur de secours ni relance automatique d’inférence n’est configuré. Seul le PDF GOLDEN-01 nommé ci-dessus est autorisé pour cet essai réel; tout autre import réel nécessite une décision distincte. Les tests automatisés simulent l’adaptateur et ne constituent pas l’essai réel. Un défaut d’adaptateur ou une sortie invalide ne peut produire qu’une erreur ou une demande de revue, jamais une confirmation.
- Les prompts sont versionnés. Le journal d’appel conserve seulement modèle/version, durée, tokens/coût si disponibles et hash d’entrée; il ne conserve pas le contenu transmis.
- Les identifiants de classe, module et enseignant ne sont jamais choisis par le LLM. Le backend normalise les textes et résout les correspondances avec des selectors/référentiels scopés. Une décision humaine de module crée ou réutilise un alias via le service de référentiel; aucune fusion automatique n’est permise (RG-17/18).

### 4. Identification, rapprochements et contrôles

- Identification de classe : appliquer les critères bloquants de niveau, semestre et année du §5.3, puis le score déterministe sur les candidats visibles dans le scope. `CERTAIN` requiert un unique candidat avec score ≥0,95; `AMBIGU` couvre les candidats admissibles nécessitant un choix humain (score de 0,70 à moins de 0,95 ou information partielle); `INCONNU/CONTRADICTOIRE` couvre l’absence de candidat admissible ou tout critère bloquant. Même `CERTAIN` exige une confirmation explicite.
- Un délégué ne peut traiter que sa classe. Un directeur ne peut sélectionner qu’une classe de son périmètre. Une classe inactive ou étrangère au scope bloque l’import (RG-05, RG-16). L’Admin plateforme ne peut pas importer (RG-08).
- Rapprochement module : égalité normalisée/alias à 1,0; fuzzy automatique à partir de 0,92 seulement si l’écart avec le candidat suivant est d’au moins 0,10; score de 0,70 à moins de 0,92 en revue; sous 0,70 aucune association. Le LLM ne fournit que du texte candidat. La création de module reste réservée à l’Admin par le flux de référentiel; le Directeur ou le délégué ne peut pas créer depuis l’import. D6 décide qu’un cours prévu sans module reconnu reste en attente, n’entre pas dans la progression et déclenche une alerte Admin; un créneau libre ou « TPPE » ne devient pas une séance.
- Appliquer les contrôles disponibles V01–V12. V01–V03, V07 et V10 sont bloquants; V04–V06, V09, V11 et V12 sont des alertes, sauf V08 qui empêche une seconde création officielle et route vers EP-4 révision. V12 signale un cours qui apparaît à une date configurée sans cours pour cette classe. Une anomalie bloquante désactive toujours la confirmation.
- V06 dépend d’un calendrier académique configuré. En son absence, signaler que le contrôle de calendrier est indisponible; ne pas inférer une numérotation ISO, des jours fériés ou une capacité hebdomadaire (EP4-Q1 / EP2-Q5). Les dates/numéros extraits du document restent des données à vérifier.
- D3 décide que la pause déjeuner absente du PDF ne devient jamais une séance; si elle apparaît dans l’aperçu, elle doit être présentée comme une pause déduite. Toute correction d’aperçu conserve un audit avant/après; cellules vides et pauses ne produisent aucune séance (RG-11), et les durées proviennent uniquement des heures de début/fin (RG-12). Le rendu de l’indication reste à vérifier sur GOLDEN-01.

### 5. Répartition des couches et intégrations

- `apps/imports/models.py` et ses migrations portent l’import, son hash, ses états, métadonnées et contraintes. Le stockage privé ne se substitue pas aux contrôles de scope applicatifs.
- `apps/imports/domain.py` porte les validateurs purs du schéma, les contrôles V01–V12, normalisation, score et réconciliation. `selectors.py` contient les lectures scoppées; `services.py` porte les transactions, transitions, audit, idempotence et raccords.
- Les tâches Celery appellent les services d’analyse; elles sérialisent seulement des identifiants et données JSON, jamais d’objets PDF ou modèles non sérialisables dans le broker.
- `apps/imports/api/` valide et expose les routes; les rôles, permissions, throttle upload et erreurs viennent du serveur. Le dépôt retourne `202` et l’état est consulté par polling. Les codes d’erreur restent normalisés avec `request_id`.
- Les dépendances restent `api → services → selectors → models`; les fonctions domaine sont pures. Aucune règle métier dans vues, serializers, modèles ou signaux.

## Tests et portes attendus

- GOLDEN-01 est copié dans `backend/tests/fixtures/imports/`; le contenu PDF reste non fiable. Les fixtures synthétiques du JSON canonique couvrent aussi pauses, cellules vides, journées, créneaux, enseignants, modules, marqueur « FIN » et désaccord entre sources.
- Tests des transitions d’import distinctes des états de version EP-4, empreinte/doublon, limites et refus d’upload, stockage inaccessible publiquement, sorties LLM invalides/injectées, reprises `FAILED`, audit transactionnel, confirmation explicite, maintien en `A_VALIDER` jusqu’à validation Directeur, publication via les services EP-4, corrections et aliases.
- Un test par V01–V11 et les scénarios d’isolation/rôles interdits pour chaque endpoint. Couvrir AC-01 à AC-04 sur GOLDEN-01; mesurer et rapporter séparément la précision réelle avant de revendiquer le seuil ≥95 %. Les tests synthétiques ne constituent pas cette mesure.
- Les portes finales sont Ruff, Mypy, Bandit, pip-audit, pytest avec couverture services/domaines ≥90 %, OpenAPI à jour, puis migrations et seed sur PostgreSQL vierge.

## Questions et limites ouvertes

- **EP3-Q1 (D9, mise à jour du 3 décembre 2026) :** l’utilisateur demande l’essai réel du seul PDF GOLDEN-01 avec son compte API DeepSeek direct, modèle `deepseek-flash`, sans OpenRouter. Un appel réel a réussi; texte, tableaux, coordonnées et rendu de page ont été transmis. L’usage est facturé par jeton; aucune relance automatique ni solution de repli n’est activée. L’interface signale le transfert et la facturation. La demande ne couvre pas d’autres PDF ni EP-10.
- **EP3-Q2 (D8/S10) :** D8 fixe l’archivage après trois mois et la conservation sans limite. Le support d’archive et les règles d’accès aux PDF originaux, extractions, preuves et métadonnées restent à définir.
- **EP3-Q3 (décidée) :** dans la même classe, un PDF de même SHA-256 retrouve l’import existant, quel que soit l’acteur; hors périmètre, ne révéler ni l’existence ni les données et traiter séparément. La déduplication par classe et l’isolation restent à implémenter.
- **EP3-Q4 :** un appel réel DeepSeek du PDF GOLDEN-01 a produit un JSON canonique valide, 20 cours et 35 heures sur 5 jours, avec les dates du 16 au 21 novembre 2026; les deux libellés de module sont présents dans le PDF, certains coupés sur plusieurs lignes. L’exactitude de toutes les cellules doit encore être comparée manuellement au document; le seuil ≥95 % n’est pas établi. Voir le rapport de reprise.
- **EP3-Q5 (EP2-Q5/EP4-Q1) :** l’Admin saisira dates et jours fériés avant la recette. Tant que le calendrier académique n’est pas renseigné, V06 ne peut pas vérifier les jours ouvrés ou fériés; ne pas inventer ces données et signaler le contrôle comme indisponible.
- **EP3-Q6 :** ClamAV doit être disponible et joignable dans l’environnement d’exécution; tant que ce prérequis n’est pas satisfait, les dépôts sont refusés.
