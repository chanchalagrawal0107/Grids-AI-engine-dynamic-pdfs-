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
    noKey: "أدخل مفتاح الواجهة للمتابعة",
    badKey: "مفتاح غير صالح",
    library: "المكتبة",
    grade: "الصف",
    gradeN: "الصف {n}",
    unsorted: "غير مصنّف",
    chooseSemester: "اختر الفصل",
    semester1: "الفصل الأول",
    semester1Range: "من بداية السنة إلى الشتاء",
    semester2: "الفصل الثاني",
    semester2Range: "من الشتاء إلى الصيف",
    otherBooks: "كتب أخرى",
    booksN: "{n} كتب",
    upload: "ارفع كتابًا (PDF)",
    uploading: "جارٍ الرفع…",
    duplicate: "هذا الكتاب موجود مسبقًا",
    empty: "لا توجد كتب بعد. ارفع أول كتاب PDF.",
    status_processing: "قيد المعالجة",
    status_ready: "جاهز",
    status_needs_review: "يحتاج مراجعة",
    status_failed: "فشل",
    back: "رجوع",
    pause: "توقف",
    resume: "تابع",
    next: "التالي",
    step_open: "يفتح الكتاب",
    step_read: "يقرأ ويفهم",
    step_segment: "يقسمه إلى دروس",
    replayDone: "إعادة لما فعله المحرك · استغرق فعليًا {d}",
    live: "مباشر · المحرك يعمل الآن",
    pagesEntered: "صفحة دخلت المحرك",
    identified: "عرف وحده",
    subject: "المادة",
    part: "الجزء",
    pageN: "صفحة {n}",
    scannedFlag: "صفحة ممسوحة ضوئيًا بلا نص — تحتاج مراجعة",
    summaryFailed: "تعذّر تلخيص الصفحة — تحتاج مراجعة",
    lessonsInUnits: "{l} درسًا في {u} وحدات",
    boardHint: "كل لون وحدة، وكل صندوق درس واحد يفهمه المحرك وحده.",
    openBook: "افتح الكتاب",
    watchEngine: "شاهد ما فعله المحرك",
    jobFailed: "توقّف المحرك: {e}",
    retry: "أعد المحاولة",
    pages: "صفحات",
    units: "وحدات",
    lessons: "دروس",
    flaggedPages: "صفحات تحتاج مراجعة",
    outlineHeuristic: "تقسيم الدروس من بنية الكتاب (لم يُعتمد اقتراح النموذج)",
    search: "ابحث في الكتاب",
    searchPlaceholder: "مثال: التكبير، الكتل الهوائية",
    noResults: "لا نتائج",
    lessonLabel: "الدرس",
    delete: "احذف الكتاب",
    confirmDelete: "حذف هذا الكتاب نهائيًا؟",
    minutes: "{m} د {s} ث",
    seconds: "{s} ث",
    loading: "جارٍ التحميل…",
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
    noKey: "enter an API key to continue",
    badKey: "invalid key",
    library: "Library",
    grade: "Grade",
    gradeN: "Grade {n}",
    unsorted: "Unsorted",
    chooseSemester: "choose the semester",
    semester1: "Semester 1",
    semester1Range: "From the start of the year to winter",
    semester2: "Semester 2",
    semester2Range: "From winter to summer",
    otherBooks: "Other books",
    booksN: "{n} books",
    upload: "Upload a book (PDF)",
    uploading: "Uploading…",
    duplicate: "This book is already in the library",
    empty: "No books yet. Upload your first PDF.",
    status_processing: "Processing",
    status_ready: "Ready",
    status_needs_review: "Needs review",
    status_failed: "Failed",
    back: "Back",
    pause: "Pause",
    resume: "Resume",
    next: "Next",
    step_open: "Opens the book",
    step_read: "Reads & understands",
    step_segment: "Splits it into lessons",
    replayDone: "Replay of what the engine did · it actually took {d}",
    live: "Live · the engine is working",
    pagesEntered: "pages entered the engine",
    identified: "Identified on its own",
    subject: "Subject",
    part: "Part",
    pageN: "Page {n}",
    scannedFlag: "Scanned page without text — needs review",
    summaryFailed: "Page could not be summarised — needs review",
    lessonsInUnits: "{l} lessons in {u} units",
    boardHint: "Each colour is a unit; each box is one lesson the engine understood on its own.",
    openBook: "Open the book",
    watchEngine: "Watch what the engine did",
    jobFailed: "The engine stopped: {e}",
    retry: "Retry",
    pages: "pages",
    units: "units",
    lessons: "lessons",
    flaggedPages: "Pages needing review",
    outlineHeuristic: "Lessons split from the book's structure (the model's proposal was not accepted)",
    search: "Search the book",
    searchPlaceholder: "e.g. magnification, الكتل الهوائية",
    noResults: "No results",
    lessonLabel: "Lesson",
    delete: "Delete book",
    confirmDelete: "Delete this book permanently?",
    minutes: "{m} min {s} s",
    seconds: "{s} s",
    loading: "Loading…",
  },
} satisfies Record<Lang, Record<string, string>>;

export type MsgKey = keyof typeof dict.ar;

type T = (k: MsgKey, vars?: Record<string, string | number>) => string;
const Ctx = createContext<{ lang: Lang; t: T; toggle: () => void } | null>(null);

function readLang(): Lang {
  const fromUrl = new URLSearchParams(location.search).get("lang");  // shareable links: ?lang=en
  if (fromUrl === "en" || fromUrl === "ar") return fromUrl;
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

  const t: T = (k, vars) => dict[lang][k].replace(/\{(\w+)\}/g, (_, v) => String(vars?.[v] ?? ""));
  return <Ctx.Provider value={{ lang, t, toggle: () => setLang(lang === "ar" ? "en" : "ar") }}>{children}</Ctx.Provider>;
}

export function useI18n() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useI18n outside I18nProvider");
  return v;
}

export function useDuration() {
  const { t } = useI18n();
  return (ms: number) => {
    const s = Math.max(1, Math.round(ms / 1000));
    return s < 60 ? t("seconds", { s }) : t("minutes", { m: Math.floor(s / 60), s: s % 60 });
  };
}
