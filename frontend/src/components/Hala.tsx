// Teacher Hala: an original illustration (not the character art from the reference recordings).
export type Mood = "neutral" | "talking" | "happy" | "thinking";

export default function Hala({ mood = "neutral", size = 72 }: { mood?: Mood; size?: number }) {
  const mouth = {
    neutral: <path d="M41 63 Q50 69 59 63" stroke="#7a2e22" strokeWidth="2.6" fill="none" strokeLinecap="round" />,
    talking: <ellipse cx="50" cy="65" rx="6" ry="4.5" fill="#7a2e22" className="hala-talk" />,
    happy: <path d="M39 61 Q50 74 61 61 Z" fill="#7a2e22" />,
    thinking: <path d="M43 65 L57 63" stroke="#7a2e22" strokeWidth="2.6" strokeLinecap="round" />,
  }[mood];
  const eyes =
    mood === "happy" ? (
      <g stroke="#2b1d16" strokeWidth="2.6" fill="none" strokeLinecap="round">
        <path d="M35 48 Q39 44 43 48" />
        <path d="M57 48 Q61 44 65 48" />
      </g>
    ) : (
      <g fill="#2b1d16">
        <ellipse cx="39" cy="48" rx="3.2" ry={mood === "thinking" ? 2.4 : 3.8} />
        <ellipse cx="61" cy="48" rx="3.2" ry={mood === "thinking" ? 2.4 : 3.8} />
      </g>
    );
  return (
    <svg className="hala" width={size} height={size} viewBox="0 0 100 100" role="img" aria-label="Teacher Hala">
      <circle cx="50" cy="50" r="48" fill="#fdf3dc" stroke="#1e1a16" strokeWidth="3" />
      <path d="M50 10 C22 10 14 36 16 60 C18 82 30 96 50 96 C70 96 82 82 84 60 C86 36 78 10 50 10 Z" fill="#9b2c2c" />
      <ellipse cx="50" cy="54" rx="25" ry="28" fill="#f2c9a5" />
      <path d="M26 44 C28 26 72 26 74 44 C66 36 34 36 26 44 Z" fill="#9b2c2c" />
      <path d="M33 41 Q39 38 45 41 M55 41 Q61 38 67 41" stroke="#2b1d16" strokeWidth="2" fill="none" strokeLinecap="round" />
      {eyes}
      <circle cx="33" cy="58" r="4" fill="#f4a3a0" opacity=".55" />
      <circle cx="67" cy="58" r="4" fill="#f4a3a0" opacity=".55" />
      {mouth}
      {mood === "happy" && <path d="M78 78 l6 -10 l3 2 l-2 8 h6 l-2 8 h-11 z" fill="#f2c9a5" stroke="#1e1a16" strokeWidth="1.5" />}
    </svg>
  );
}
