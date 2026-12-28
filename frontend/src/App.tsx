import { useEffect, useState } from "react";
import { api, ApiError, getKey, setKey, type Health, type Me } from "./api";
import { useI18n } from "./i18n";
import "./App.css";

export default function App() {
  const { t, toggle } = useI18n();
  const [health, setHealth] = useState<Health | null | "down">(null);
  const [me, setMe] = useState<Me | "none" | "bad">("none");
  const [draft, setDraft] = useState(getKey);
  const [key, setSavedKey] = useState(getKey);

  useEffect(() => {
    api<Health>("/v1/health").then(setHealth, () => setHealth("down"));
  }, []);

  useEffect(() => {
    if (!key) return setMe("none");
    api<Me>("/v1/me").then(setMe, (e) => setMe(e instanceof ApiError && e.status === 401 ? "bad" : "none"));
  }, [key]);

  const online = health && health !== "down";

  return (
    <div className="shell">
      <header className="topbar">
        <h1>{t("appName")}</h1>
        <form
          className="keyform"
          onSubmit={(e) => {
            e.preventDefault();
            setKey(draft.trim());
            setSavedKey(draft.trim());
          }}
        >
          <label>
            <span className="sr-only">{t("apiKey")}</span>
            <input type="password" placeholder={t("apiKey")} value={draft} onChange={(e) => setDraft(e.target.value)} dir="ltr" />
          </label>
          <button className="btn">{t("save")}</button>
        </form>
        <button className="btn" onClick={toggle}>
          {t("switchLang")}
        </button>
      </header>

      <main>
        <section className="card status" aria-live="polite">
          <p>
            <span className={`dot ${online ? "ok" : "down"}`} aria-hidden />
            {t("backend")}: {online ? `${t("online")} · v${health.version}` : t("offline")}
          </p>
          <p>
            {t("tenant")}: {me === "none" ? t("noKey") : me === "bad" ? t("badKey") : me.name}
          </p>
        </section>
      </main>
    </div>
  );
}
