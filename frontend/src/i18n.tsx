import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

export type Lang = "ar" | "en";

const dict = {
  ar: {
    appName: "محرك جريدز للتعلّم",
    switchLang: "English",
    apiKey: "مفتاح الواجهة",
    save: "حفظ",
    backend: "الخادم",
    online: "متصل",
    offline: "غير متصل",
    tenant: "الجهة",
    noKey: "أدخل مفتاح الواجهة",
    badKey: "مفتاح غير صالح",
  },
  en: {
    appName: "Grids Learning Engine",
    switchLang: "العربية",
    apiKey: "API key",
    save: "Save",
    backend: "Backend",
    online: "online",
    offline: "offline",
    tenant: "Tenant",
    noKey: "enter an API key",
    badKey: "invalid key",
  },
} satisfies Record<Lang, Record<string, string>>;

export type MsgKey = keyof typeof dict.ar;

const Ctx = createContext<{ lang: Lang; t: (k: MsgKey) => string; toggle: () => void } | null>(null);

function readLang(): Lang {
  try {
    return localStorage.getItem("lang") === "en" ? "en" : "ar";
  } catch {
    return "ar";
  }
}

export function I18nProvider({ children }: { children: ReactNode }) {
  const [lang, setLang] = useState<Lang>(readLang);

  useEffect(() => {
    document.documentElement.lang = lang;
    document.documentElement.dir = lang === "ar" ? "rtl" : "ltr";
    try {
      localStorage.setItem("lang", lang);
    } catch {
      /* storage unavailable: language just isn't remembered */
    }
  }, [lang]);

  const value = { lang, t: (k: MsgKey) => dict[lang][k], toggle: () => setLang(lang === "ar" ? "en" : "ar") };
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useI18n() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useI18n outside I18nProvider");
  return v;
}
