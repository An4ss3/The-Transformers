"use client";

import Image from "next/image";
import { useState } from "react";
import type { Evidence, ImagePreview } from "@/lib/contracts";
import { label } from "@/lib/presentation";
import { Empty, Tag } from "./ui";

export function ImagePreviews({ base, images, evidence }: {
  base: string; images: ImagePreview[]; evidence: Evidence[];
}) {
  const [selected, setSelected] = useState(images[0]?.attachment_id);
  const [original, setOriginal] = useState(false);
  const preview = images.find((item) => item.attachment_id === selected);
  if (!preview) return <Empty title="Aucun aperçu disponible">Cette analyse ne contient pas d’image consultable.</Empty>;

  const observations = evidence.filter((item) =>
    item.attachment_id === preview.attachment_id && item.field === "damage_observation"
  );
  const boxes = observations.flatMap((item) => {
    const box = item.bbox;
    const size = item.model_input_size;
    if (!box || box.coordinate_system !== "normalized_xyxy_model_input" ||
      ![box.x_min, box.x_max, box.y_min, box.y_max].every((value) => Number.isFinite(value) && value >= 0 && value <= 1) ||
      box.x_min >= box.x_max || box.y_min >= box.y_max ||
      (size && (size[0] !== preview.width || size[1] !== preview.height))) return [];
    return [{
      left: box.x_min * 100, top: box.y_min * 100,
      width: (box.x_max - box.x_min) * 100, height: (box.y_max - box.y_min) * 100,
      id: item.evidence_id, simulated: item.simulated, visible: item.observation_status === "damage_visible",
    }];
  });
  const showOriginal = preview.has_original && original;
  const variant = showOriginal ? "original" : "inference";
  const source = `/gateway/${base}/images/${encodeURIComponent(preview.attachment_id)}/${variant}`;
  return <>
    <div className="section-head"><div><h2>Aperçus des pièces</h2><p>Les cadres utilisent les coordonnées de l’image préparée pour l’analyse.</p></div></div>
    <div className="image-controls">
      <label>Pièce <select value={selected} onChange={(event) => { setSelected(event.target.value); setOriginal(false); }}>
        {images.map((item) => <option value={item.attachment_id} key={item.attachment_id}>{item.file_name}</option>)}
      </select></label>
      {preview.has_original && <div className="segmented" role="group" aria-label="Version de l’image">
        <button type="button" aria-pressed={!showOriginal} onClick={() => setOriginal(false)}>Lecture modèle</button>
        <button type="button" aria-pressed={showOriginal} onClick={() => setOriginal(true)}>Référence</button>
      </div>}
    </div>
    <div className="preview-frame">
      <div className="preview-image">
        <Image src={source} alt={`${showOriginal ? "Image de référence" : "Image préparée"} : ${preview.file_name}`}
          width={preview.width} height={preview.height} unoptimized />
        {!showOriginal && boxes.map(({ id, simulated, visible, ...bounds }, index) => (
          <div className={`preview-box ${visible ? "damage" : ""} ${simulated ? "simulated" : ""}`}
            key={id} title={id} aria-label={id}
            style={{ left: `${bounds.left}%`, top: `${bounds.top}%`, width: `${bounds.width}%`, height: `${bounds.height}%` }}>
            <span>{index + 1}</span>
          </div>
        ))}
      </div>
    </div>
    <p className="muted preview-caption">
      {showOriginal ? "La référence conserve les annotations du fichier. Aucun cadre du modèle n’y est projeté."
        : boxes.length ? "Les cadres pointillés signalent des observations simulées."
          : "Aucune localisation exploitable pour cette image."}
    </p>
    {observations.map((item) => <article className="proof" key={item.evidence_id}>
      <div><span className="mono">{item.evidence_id}</span><p>{item.claim}</p></div>
      <div className="proof-tags"><Tag value={item.simulated ? "SIMULATED" : undefined}>
        {item.simulated ? "Simulé" : label(item.observation_status)}</Tag>
        {item.simulated && <Tag>{label(item.observation_status)}</Tag>}
      </div>
    </article>)}
  </>;
}
