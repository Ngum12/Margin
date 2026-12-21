import { useRef } from "react";
import { useTranslation } from "react-i18next";

/** Buttons that type the paper notation (backend app/papers/notation.py) at the cursor: what
 * a teacher types is what is printed, typeset, on the question paper. */
const SYMBOLS: { insert: string; show: string; key: string }[] = [
  { insert: "_2", show: "x₂", key: "subscript" },
  { insert: "^2", show: "x²", key: "superscript" },
  { insert: "{a/b}", show: "a⁄b", key: "fraction" },
  { insert: "sqrt()", show: "√", key: "root" },
  { insert: "->", show: "→", key: "arrow" },
  { insert: "<=>", show: "⇌", key: "equilibrium" },
  { insert: "\\deg", show: "°", key: "degree" },
  { insert: "\\times", show: "×", key: "times" },
  { insert: "\\div", show: "÷", key: "divide" },
  { insert: "+-", show: "±", key: "plusMinus" },
  { insert: "<=", show: "≤", key: "lessEqual" },
  { insert: ">=", show: "≥", key: "greaterEqual" },
  { insert: "\\Delta", show: "Δ", key: "delta" },
  { insert: "\\pi", show: "π", key: "pi" },
  { insert: "\\theta", show: "θ", key: "theta" },
  { insert: "\\mu", show: "μ", key: "mu" },
];

export function NotationTextarea({
  value,
  onChange,
  label,
  rows = 3,
  className,
  maxLength = 5000,
}: {
  value: string;
  onChange: (value: string) => void;
  label: string;
  rows?: number;
  className?: string;
  maxLength?: number;
}) {
  const { t } = useTranslation();
  const ref = useRef<HTMLTextAreaElement>(null);

  function insert(text: string) {
    const area = ref.current;
    const start = area?.selectionStart ?? value.length;
    const end = area?.selectionEnd ?? value.length;
    // sqrt() and {a/b} wrap a selection when there is one.
    const selected = value.slice(start, end);
    let piece = text;
    let caret = text.length;
    if (text === "sqrt()") {
      piece = `sqrt(${selected})`;
      caret = selected ? piece.length : 5;
    } else if (text === "{a/b}" && selected) {
      piece = `{${selected}/}`;
      caret = piece.length - 1;
    }
    const next = value.slice(0, start) + piece + value.slice(end);
    onChange(next.slice(0, maxLength));
    requestAnimationFrame(() => {
      if (!area) return;
      area.focus();
      area.setSelectionRange(start + caret, start + caret);
    });
  }

  return (
    <div className="notation-field">
      <div className="symbol-bar" role="toolbar" aria-label={t("paper.symbols.label")}>
        {SYMBOLS.map((s) => (
          <button
            key={s.key}
            type="button"
            className="symbol-button"
            title={`${t(`paper.symbols.${s.key}`)}: ${s.insert}`}
            aria-label={t(`paper.symbols.${s.key}`)}
            onClick={() => {
              insert(s.insert);
            }}
          >
            {s.show}
          </button>
        ))}
      </div>
      <textarea
        ref={ref}
        className={className}
        rows={rows}
        aria-label={label}
        value={value}
        maxLength={maxLength}
        onChange={(e) => {
          onChange(e.target.value);
        }}
      />
    </div>
  );
}
