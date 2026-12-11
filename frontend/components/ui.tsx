import type { ReactNode } from "react";
import { CircleAlert, FolderOpen, LoaderCircle } from "lucide-react";
import { label } from "@/lib/presentation";

const tones: Record<string, string> = {
  SUPPORTS: "mint", CONTRADICTS: "rose", DERIVED_FROM: "blue", GOVERNED_BY: "lavender",
  covered: "mint", automatic: "mint", low: "mint", L3: "mint",
  human_review: "amber", undetermined: "amber", "LIVE-PARTIAL": "amber",
  fraud_review: "rose", high: "rose", not_covered: "rose", "LIVE-DEGRADED": "rose",
  SIMULATED: "lavender", LIVE: "blue", "LIVE-NO-CALL": "blue",
};

export function Tag({ value, children }: { value?: string | null; children?: ReactNode }) {
  return <span className={`tag tag-${(value && tones[value]) || "neutral"}`}>{children ?? label(value)}</span>;
}

export function ErrorMessage({ message }: { message: string }) {
  return <div className="error-message" role="alert"><CircleAlert size={17} /><span>{message}</span></div>;
}

export function Empty({ title, children }: { title: string; children: ReactNode }) {
  return <div className="empty"><FolderOpen size={27} /><strong>{title}</strong><p>{children}</p></div>;
}

export function Loading() {
  return <div className="empty" role="status"><LoaderCircle className="spin" size={25} /><p>Chargement…</p></div>;
}
