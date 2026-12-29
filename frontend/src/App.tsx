import { useEffect, useState } from "react";
import { api, ApiError, getKey, setKey, type Health, type Me } from "./api";
import { useI18n } from "./i18n";
import Book from "./pages/Book";
import Explain from "./pages/Explain";
import Files from "./pages/Files";
import FlipBook from "./pages/FlipBook";
import Library from "./pages/Library";
import MindMap from "./pages/MindMap";
import Practice from "./pages/Practice";
import Review from "./pages/Review";
import MediaPage from "./pages/Media";
import Reader from "./pages/Reader";
import Replay from "./pages/Replay";
import StudioReplay from "./pages/StudioReplay";
import "./App.css";

// Dev convenience: open "#key=<api key>[&<route>]" once to store the key (fragments never reach a server).
function takeKeyFromHash() {
  const m = location.hash.match(/^#key=([\w-]+)(?:&\/?(.*))?$/);
  if (m) {
    setKey(m[1]);
    history.replaceState(null, "", location.pathname + location.search + "#/" + (m[2] ?? ""));
  }
}
takeKeyFromHash();

function useRoute(): string[] {
  const read = () => location.hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  const [route, setRoute] = useState(read);
  useEffect(() => {
    const on = () => setRoute(read());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return route;
}

export default function App() {
  const { t, toggle } = useI18n();
  const route = useRoute();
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
  const ready = online && typeof me === "object";

  let page = <Library />;
  if (route[0] === "books" && route[1]) {
    if (route[2] === "replay") page = <Replay docId={route[1]} />;
    else if (route[2] === "flip") page = <FlipBook key={route[1]} docId={route[1]} startPage={route[3] ? Number(route[3]) : undefined} />;
    else if (route[2] === "files") page = <Files key={route[1]} docId={route[1]} />;
    else if (route[2] === "explain") page = <Explain docId={route[1]} unitId={route[3]} />;
    else if (route[2] === "map") page = <MindMap key={route[1]} docId={route[1]} />;
    else if (route[2] === "practice") page = <Practice key={route[1]} docId={route[1]} />;
    else if (route[2] === "review") page = <Review key={route[1]} docId={route[1]} />;
    else if (route[2] === "media" && route[3]) page = route[4] === "replay" ? <StudioReplay key={route[3]} docId={route[1]} mediaId={route[3]} /> : <MediaPage key={route[3]} docId={route[1]} mediaId={route[3]} />;
    else if (route[2] === "read") page = <Reader key={route[1]} docId={route[1]} startPage={route[3] ? Number(route[3]) : undefined} openSection={route[4] === "ask" ? undefined : route[4]} ask={route[4] === "ask" && route[5] ? decodeURIComponent(route[5]) : undefined} />;
    else page = <Book docId={route[1]} />;
  }

  return (
    <div className="shell">
      <header className="topbar">
        <a className="brand" href="#/">
          {t("appName")}
        </a>
        <span className="status-pill" aria-live="polite">
          <span className={`dot ${online ? "ok" : "down"}`} aria-hidden />
          {t("backend")}: {online ? t("online") : t("offline")}
          {typeof me === "object" && <> · {me.name}</>}
          {me === "bad" && <> · {t("badKey")}</>}
        </span>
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
      <main>{ready ? page : <p className="card notice">{online ? t("noKey") : t("offline")}</p>}</main>
    </div>
  );
}
