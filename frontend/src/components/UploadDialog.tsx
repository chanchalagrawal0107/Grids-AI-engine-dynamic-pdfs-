import { useEffect, useState } from "react";
import { ApiError, estimateDocument, uploadWithOptions, type Audience, type Estimate, type OutputName } from "../api";
import { useI18n, type MsgKey } from "../i18n";

const AUDIENCES: Audience[] = ["child", "student", "general", "professional"];
const DEFAULTS: Record<Audience, OutputName[]> = {  // children's books: the interactive book; documents for adults: Matn's outputs
  child: ["activities", "knowledge"], student: ["activities", "knowledge"], general: ["knowledge", "dialogues"], professional: ["knowledge"],
};

// Recording 3: "upload any PDF … choose what to add … see the cost before you start".
export default function UploadDialog({ file, onClose }: { file: File; onClose: () => void }) {
  const { t } = useI18n();
  const [est, setEst] = useState<Estimate | null>(null);
  const [audience, setAudience] = useState<Audience>("student");
  const [chosen, setChosen] = useState<OutputName[]>(DEFAULTS.student);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    estimateDocument(file).then(setEst, (e) => setError(e instanceof ApiError ? e.message : String(e)));
  }, [file]);

  const pick = (a: Audience) => (setAudience(a), setChosen(DEFAULTS[a]));
  const toggle = (o: OutputName) => setChosen(chosen.includes(o) ? chosen.filter((x) => x !== o) : [...chosen, o]);
  const items = est?.items.filter((i) => i.required || chosen.includes(i.output as OutputName)) ?? [];
  const minutes = items.reduce((n, i) => n + i.minutes, 0);
  const priced = items.every((i) => i.cost_usd != null);
  const cost = items.reduce((n, i) => n + (i.cost_usd ?? 0), 0);
  const money = (v: number | null) => (v == null ? t("noPrice") : `$${v.toFixed(v < 1 ? 3 : 2)}`);

  async function start() {
    setBusy(true);
    try {
      const r = await uploadWithOptions(file, audience, chosen);
      location.hash = r.duplicate ? `#/books/${r.document.id}` : `#/books/${r.document.id}/replay`;
      onClose();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
      setBusy(false);
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label={t("chooseOutputs")}>
      <div className="card modal upload-dialog">
        <div className="row">
          <h2 className="grow" dir="auto">{file.name}</h2>
          <button className="round-btn" onClick={onClose} aria-label={t("back")}>×</button>
        </div>
        {error && <p className="notice error">{error}</p>}
        {!est ? (
          !error && <p>{t("estimating")}</p>
        ) : (
          <>
            <p className="muted">{t("pagesAndChars", { p: est.pages, c: est.chars.toLocaleString() })}</p>
            <h3>{t("whoFor")}</h3>
            <p className="chips">
              {AUDIENCES.map((a) => <button key={a} className={`chip ${audience === a ? "on" : ""}`} onClick={() => pick(a)}>{t(`aud_${a}` as MsgKey)}</button>)}
            </p>
            <h3>{t("chooseOutputs")}</h3>
            <ul className="estimate-list">
              {est.items.map((i) => (
                <li key={i.output}>
                  <label>
                    <input type="checkbox" checked={i.required || chosen.includes(i.output as OutputName)} disabled={i.required} onChange={() => toggle(i.output as OutputName)} />
                    <b>{t(`out_${i.output}` as MsgKey)}</b>
                  </label>
                  <span className="muted small">{t("callsN", { n: i.model_calls })}{i.tts_chars ? ` · ${t("voiceChars", { n: i.tts_chars.toLocaleString() })}` : ""}</span>
                  <span>~{i.minutes} {t("min")}</span>
                  <span>{money(i.cost_usd)}</span>
                </li>
              ))}
            </ul>
            <p className="estimate-total">
              {t("estimateTotal", { m: Math.round(minutes) || 1 })} · <b>{priced ? money(cost) : t("noPrice")}</b>
            </p>
            <p className="muted small">{priced ? t("estimateNote") : t("localNote", { m: est.models.chat ?? "—" })}</p>
            <button className="btn primary" onClick={start} disabled={busy}>{busy ? t("uploading") : t("startProcessing")}</button>
          </>
        )}
      </div>
    </div>
  );
}
