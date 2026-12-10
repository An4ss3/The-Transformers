export const incidentLabels: Record<string, string> = {
  collision: "Collision", mechanical_failure: "Panne mécanique", theft: "Vol",
  glass_breakage: "Bris de glace", other: "Autre incident",
};

export const statusLabels: Record<string, string> = {
  covered: "Couvert", not_covered: "Non couvert", undetermined: "Indéterminé",
  automatic: "Automatique", human_review: "Revue humaine", fraud_review: "Revue fraude",
  low: "Faible", high: "Élevé", unknown: "Inconnu", L3: "Validé L3",
  DETERMINISTIC: "Déterministe", SIMULATED: "Simulé",
  LIVE: "Gemini", "LIVE-NO-CALL": "Sans inférence", "LIVE-PARTIAL": "Gemini partiel",
  "LIVE-DEGRADED": "Gemini dégradé",
  form: "Formulaire", pdf: "Document", image: "Image", contract: "Contrat", vision: "Vision",
  document: "Document", audio: "Audio", CONTRADICTS: "Contredit", SUPPORTS: "Confirme",
  DERIVED_FROM: "Dérive de", GOVERNED_BY: "Régi par",
  applicable: "Applicable", not_applicable: "Non applicable", ambiguous: "Ambiguë",
  missing_information: "Information manquante", success: "Terminé", skipped: "Ignoré",
  unavailable: "Indisponible", failed: "Échec", rejected: "Rejeté", decided: "Décidé",
};

export function label(key: string | null | undefined) {
  return key ? statusLabels[key] ?? key.replaceAll("_", " ") : "—";
}

export function euros(value: number | null | undefined) {
  return value == null ? "—" : new Intl.NumberFormat("fr-FR", {
    style: "currency", currency: "EUR", maximumFractionDigits: 2,
  }).format(value);
}

export function score(value: number | null | undefined) {
  return value == null ? "Inconnu" : new Intl.NumberFormat("fr-FR", {
    minimumFractionDigits: 2, maximumFractionDigits: 2,
  }).format(value);
}

export function date(value: string | null | undefined) {
  if (!value) return "—";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? "—" : new Intl.DateTimeFormat("fr-FR", {
    day: "numeric", month: "short", year: "numeric", timeZone: "UTC",
  }).format(parsed);
}
