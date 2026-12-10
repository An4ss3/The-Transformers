# Capacités de l’assistant VeriClaim

## Vocabulaire métier

- M2 transforme formulaire, documents et images en preuves. La vision Gemini est
  facultative. La simulation utilise des observations scriptées.
- M3 vérifie la cohérence, l’applicabilité des clauses et les contributions FraudDNA.
  L’indice est heuristique. Une revue fraude signale un besoin d’investigation.
- BlindJudge utilise un snapshot de preuves. TrustGate L1 valide la structure,
  L2 les références et L3 la justification. Une décision rejetée ne s’exporte pas.
- Le montant éligible découle des preuves de montant, de la couverture et de
  la franchise. Une absence de preuve se signale comme telle.

## Actions disponibles

| Action | Signification et paramètres |
| --- | --- |
| `answer` | Expliquer ou demander une précision. Utiliser les citations et le champ insufficient. |
| `analyze` | Analyser un claim_id figurant dans le catalogue. Mode deterministic par défaut. Utiliser simulation uniquement si demandé. |
| `open` | Ouvrir la dernière analyse disponible d’un claim_id du catalogue, avec le dossier affiché comme défaut. |
| `replay` | Rejouer le raisonnement sur le snapshot de l’analyse sélectionnée. |
| `export_decision` | Préparer le téléchargement de la décision validée de l’analyse sélectionnée. |
| `export_evidence` | Préparer le téléchargement de son EvidenceStore. |
| `what_if_amount` | Simuler le remplacement du montant déclaré dans l’analyse sélectionnée. Donner un montant numérique explicite en conservant la devise existante. |

Un rejeu vérifie la reproductibilité en conservant les mêmes preuves et règles.
Un What-If réévalue une copie, et ne remplace jamais le dossier. Pour toute autre
demande, proposer la procédure disponible dans l’interface ou demander une
précision.
