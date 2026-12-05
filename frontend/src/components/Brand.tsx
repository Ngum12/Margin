/** The Margin mark: a ruled sheet whose red margin holds a tick, the place a teacher writes
 * the mark. Drawn for Margin; the red is the margin line of an exercise book. */
export function Brand() {
  return (
    <span className="brand-lockup">
      <svg viewBox="0 0 32 32" fill="none" aria-hidden="true" className="brand-symbol">
        <rect
          x="4.5"
          y="3.5"
          width="23"
          height="25"
          rx="1.5"
          stroke="currentColor"
          strokeWidth="2"
        />
        <path d="M11.5 3.5v25" className="brand-margin-line" strokeWidth="1.6" />
        <path d="M15 11h9M15 16h9M15 21h6" stroke="currentColor" strokeWidth="1.6" />
        <path d="m5.8 15.6 1.7 1.9 3-4.4" className="brand-tick" strokeWidth="1.8" />
      </svg>
      <span className="brand-word">Margin</span>
    </span>
  );
}
