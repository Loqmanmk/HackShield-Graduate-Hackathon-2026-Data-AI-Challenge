# VeriClaim Hackathon

VeriClaim est un prototype de tri et d'arbitrage de sinistres d'assurance. Le systeme recoit un dossier de sinistre automobile et produit une decision traceable, un score de risque de fraude et un projet de lettre.

Ce depot est le kit de depart des equipes. Il contient le sujet, le perimetre recommande, les contrats d'echange, un dossier de demonstration et la grille d'evaluation.

## Demarrage rapide

1. Lire [BRIEF.md](BRIEF.md), puis choisir un niveau d'ambition.
2. Prendre connaissance du contrat [contracts/evidence-store.schema.json](contracts/evidence-store.schema.json).
3. Executer la chaine sur [data/sample-claim](data/sample-claim/).
4. Mesurer le resultat avec [EVALUATION.md](EVALUATION.md).
5. Pour noter les equipes, suivre [EVALUATOR_GUIDE.md](EVALUATOR_GUIDE.md).
6. Completer [SUBMISSION.md](SUBMISSION.md) avant la soutenance.
7. Pour le workflow des branches et les acces directs, suivre [COLLABORATION.md](COLLABORATION.md).
8. Pour les resultats et metriques a fournir, suivre [RESULTS_EXPECTATIONS.md](RESULTS_EXPECTATIONS.md).

## Installation (equipe)

```bash
python -m venv .venv && .venv\Scripts\activate   # Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"                          # pdfplumber est une dependance de base
pytest -q
```

## Executer VeriClaim (hors ligne, sans cle API)

```bash
python -m vericlaim batch data/synthetic-dataset/claims.json --out results/   # 4 cas publics
python -m vericlaim run data/synthetic-dataset/claims.json --index 2           # un seul dossier
python -m eval.retrieval_eval                                                 # recall@k des clauses
python -m eval.make_holdout --out eval/holdout --seed 2026                    # validation (60 cas)
python -m eval.make_holdout --out eval/holdout_test --seed 2027 --role test   # test (60 cas, jamais utilise pour regler)
python -m vericlaim batch eval/holdout/claims.json --out results/holdout/     # executer le holdout
pip install -e ".[eval]"                                                      # matplotlib (graphiques)
python -m vericlaim eval --out results/metrics.json                          # metriques validation + test + publics
```

`eval` ecrit `results/metrics.json`, `results/metrics.md` (tableaux, matrices de confusion,
balayage du seuil fraude, exemples corrects / erreurs / faux positifs / faux negatifs avec leur
raison) et `results/plots/*.png`, et met a jour le bloc genere de `docs/report-notes.md`.
Definitions des metriques : `docs/decisions/0007-evaluation-protocol.md`. Le seuil de revue
fraude (0.25) est choisi sur la validation (seed 2026) ; les chiffres finaux sont ceux du
test (seed 2027) : `docs/decisions/0008-fraud-threshold-selection.md`.

`batch` ecrit `results/<claim_id>.json` (decision + trace par etape, EvidenceStore, projet de
lettre), `results/example-decision.json` et affiche un tableau recapitulatif. Les polices et le
contrat sont lus a cote du fichier de dossiers (`policies.json`, `contracts/*.md`), sinon
`--policies` / `--contract`. Regles de l'arbitre : `docs/decisions/0004-arbiter-rules-and-confidence.md`.

### Agent image (vision sur les pixels)

Par defaut, le backend `heuristic` tourne hors ligne. Il est volontairement faible et
etiquete `weak`. Les textes `<title>/<desc>/<text>` des SVG sont retires avant le rendu et ne
servent jamais de prediction. Pour le modele YOLO-seg entraine sur VehiDE :

1. Ouvrir `training/vehide_train.ipynb` dans Google Colab (GPU T4). Ajouter les secrets Colab
   `KAGGLE_USERNAME` et `KAGGLE_KEY`, puis `Run all` (~2-2.5 h pour 40 epoques).
2. Placer `vehide-best.pt` dans `models/` (ignore par git) et `vision_metrics.json` dans `results/`.
3. `pip install -e ".[vision]"`, puis lancer avec `VERICLAIM_IMAGE_BACKEND=yolo`.
   Sans poids, l'agent retombe sur l'heuristique et l'indique dans chaque preuve
   (`fallback_reason`). Choix et limites : `docs/decisions/0005-image-agent.md`.

`data/sample-claim/repair-estimate.pdf` est un PDF **synthetique** genere a partir de
`repair-estimate.txt` : `python -m eval.synth_pdf data/sample-claim/repair-estimate.txt data/sample-claim/repair-estimate.pdf`.

## Travail demande aux equipes

Construire un prototype qui transforme un dossier de sinistre automobile en decision exploitable et verifiable.

Le prototype doit au minimum :

- recevoir et valider un dossier de sinistre ;
- analyser au moins deux modalites, par exemple formulaire + image ou formulaire + document ;
- produire des conclusions structurees dans l'EvidenceStore ;
- rechercher les clauses pertinentes du contrat et citer les preuves utilisees ;
- calculer un score de risque de fraude avec des signaux explicables ;
- prendre une decision ou orienter le dossier vers une revue humaine ;
- gerer au moins un fichier manquant, une information contradictoire ou une sortie invalide ;
- fournir une demonstration, des tests et des mesures ;
- documenter les choix techniques, les limites, la latence et le cout estime.

Les equipes peuvent choisir le niveau de base, intermediaire ou avance decrit dans [BRIEF.md](BRIEF.md). Elles doivent privilegier une chaine complete et mesuree plutot qu'une couverture superficielle de toutes les modalites.

## Dataset principal recommande

Le projet recommande **VehiDE** pour l'analyse des dommages automobiles. Il contient environ 13 945 photos haute resolution et plus de 32 000 instances annotees. La page du dataset indique une licence Apache 2.0. Les instructions de telechargement reproductibles sont dans [data/vehide/README.md](data/vehide/README.md).

Les images ne sont pas incluses dans GitHub en raison de leur taille ; chaque equipe les telecharge localement.

Le pack de cas synthetiques inclut aussi des declarations, polices, clauses de contrat et resultats attendus pour tester le flux complet : [data/synthetic-dataset/README.md](data/synthetic-dataset/README.md).



## Principes non negociables

- Les donnees de demonstration sont synthetiques : ne jamais deposer de donnees personnelles reelles.
- L'arbitre ne lit que l'EvidenceStore, jamais les pieces brutes.
- Toute affirmation de decision doit citer un `evidence_id` existant.
- Une sortie invalide doit etre rejetee explicitement et rester observable.
- Les secrets restent dans un fichier `.env` local et ne sont jamais commites.

## Structure

```text
BRIEF.md                 Sujet et objectifs
ARCHITECTURE.md          Architecture cible et flux de demo
DATASETS.md              Donnees autorisees et regles de confidentialite
EVALUATION.md            Mesures et grille de notation
SUBMISSION.md            Checklist de rendu des equipes
EVALUATOR_GUIDE.md       Procedure de notation commune
contracts/               Contrats JSON de l'interface entre agents
data/sample-claim/       Dossier synthetique de demonstration
data/synthetic-dataset/  Cas, polices et contrat synthetiques
data/vehide/             Instructions pour le dataset image principal
```

## Services optionnels

Une implementation locale est acceptable. Les services suivants sont facultatifs : un fournisseur LLM, Supabase pour la persistance et Langfuse pour la tracabilite. Les equipes doivent documenter leurs choix et les limites de leur prototype.

## Licence des donnees

Chaque equipe doit verifier la licence des jeux de donnees externes utilises et l'indiquer dans sa presentation. Le dossier `data/sample-claim` est synthetique et fourni uniquement pour la demonstration.