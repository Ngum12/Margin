import type { RedPenMark } from "../api/types";

/** What is drawn over a page image on the marking desk:
 * - a thin mark-red margin line just left of the page, like an exercise book's;
 * - rule-blue bands across the lines that hold the selected point's evidence;
 * - the red pen (owner, 2026-10-15): the same layout as the marked PDF.
 *
 * The overlay sits on the stored image and turns with it, so everything is drawn in the upright
 * page's frame (fractions from the server) and turned back to the stored frame here. Marks
 * still based on the AI's proposal (no teacher decision yet) are drawn lighter. Colours come
 * from the CSS tokens (`currentColor` is the marking red). */
export function PageOverlay({
  marks,
  evidence,
  onSelect,
  width,
  height,
  rotation,
}: {
  marks: RedPenMark[] | undefined;
  evidence: RedPenMark[];
  onSelect?: ((mark: RedPenMark) => void) | undefined;
  width: number; // stored image size in pixels
  height: number;
  rotation: number; // clockwise degrees applied to show the page upright
}) {
  const sideways = rotation % 180 !== 0;
  const uprightW = sideways ? height : width;
  const uprightH = sideways ? width : height;
  const turnBack = `translate(${String(width / 2)} ${String(height / 2)}) rotate(${String(-rotation)}) translate(${String(-uprightW / 2)} ${String(-uprightH / 2)})`;
  const marginX = -uprightW * 0.012;

  return (
    <svg
      className="red-pen"
      viewBox={`0 0 ${String(width)} ${String(height)}`}
      preserveAspectRatio="none"
      aria-hidden="true"
      data-testid="page-overlay"
    >
      <g transform={turnBack}>
        <line
          className="margin-line"
          x1={marginX}
          y1={0}
          x2={marginX}
          y2={uprightH}
          strokeWidth={Math.max(2, uprightW * 0.0018)}
        />
        <g data-testid="evidence-bands">
          {evidence.map((mark, index) => (
            <rect
              key={index}
              className="evidence-band"
              x={0}
              y={(mark.y - mark.size * 0.75) * uprightH}
              width={uprightW}
              height={mark.size * 1.5 * uprightH}
            />
          ))}
        </g>
        {marks && marks.length > 0 && (
          <g data-testid="red-pen">
            {marks.map((mark, index) => (
              // Undecided AI proposals are drawn in pencil; the teacher's decisions in red pen.
              <g
                key={`${mark.kind}-${String(index)}`}
                className={mark.pending ? "pen-pencil" : undefined}
                style={
                  onSelect && mark.question_id != null
                    ? { pointerEvents: "all", cursor: "pointer" }
                    : undefined
                }
                onPointerDown={(event) => {
                  if (onSelect && mark.question_id != null) event.stopPropagation();
                }}
                onClick={() => {
                  if (mark.question_id != null) onSelect?.(mark);
                }}
              >
                {onSelect && mark.point_id != null && (
                  <rect
                    x={mark.x * uprightW - mark.size * uprightH * 0.1}
                    y={(mark.y - mark.size * 0.68) * uprightH}
                    width={mark.size * uprightH * 1.1}
                    height={mark.size * uprightH * 1.2}
                    fill="transparent"
                  />
                )}
                <RedPenShape mark={mark} w={uprightW} h={uprightH} />
              </g>
            ))}
          </g>
        )}
      </g>
    </svg>
  );
}

function RedPenShape({ mark, w, h }: { mark: RedPenMark; w: number; h: number }) {
  const x = mark.x * w;
  const y = mark.y * h;
  const s = mark.size * h;
  const opacity = mark.pending ? 0.85 : 1;
  const stroke = {
    stroke: "currentColor",
    strokeWidth: Math.max(2, s * 0.085),
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    fill: "none",
    opacity,
  };
  const tick = mark.placement
    ? `M ${String(x)} ${String(y)} l ${String((1.4 * w) / 210)} ${String((1.55 * h) / 297)} l ${String((3.2 * w) / 210)} ${String((-3.75 * h) / 297)}`
    : `M ${String(x)} ${String(y - s * 0.05)} L ${String(x + s * 0.28)} ${String(y + s * 0.35)} L ${String(x + s * 0.95)} ${String(y - s * 0.62)}`;
  switch (mark.kind) {
    case "tick":
      return <path d={tick} {...stroke} data-kind="tick" />;
    case "partial":
      return (
        <g data-kind="partial" opacity={opacity}>
          <path d={tick} {...stroke} opacity={1} />
          <text
            x={x + s * 1.03}
            y={y + s * 0.1}
            className="red-pen-text"
            fontSize={s * 0.55}
            fill="currentColor"
          >
            {mark.text}
          </text>
        </g>
      );
    case "cross":
      return (
        <g data-kind="cross">
          <line
            x1={x}
            y1={y + s * 0.3}
            x2={x + (mark.placement ? (3.6 * w) / 210 : s * 0.6)}
            y2={y - s * 0.3}
            {...stroke}
          />
          <line
            x1={x}
            y1={y - s * 0.3}
            x2={x + (mark.placement ? (3.6 * w) / 210 : s * 0.6)}
            y2={y + s * 0.3}
            {...stroke}
          />
        </g>
      );
    case "score":
      return (
        <text
          x={x}
          y={y + s * 0.3}
          textAnchor="end"
          className="red-pen-text"
          fontSize={s * 0.95}
          fill="currentColor"
          opacity={opacity}
          data-kind="score"
        >
          {mark.text}
        </text>
      );
    case "total":
      return (
        <g data-kind="total" opacity={opacity}>
          <ellipse
            cx={x + s * 1.1}
            cy={y}
            rx={s * 1.55}
            ry={s * 0.6}
            {...stroke}
            strokeWidth={Math.max(2, s * 0.06)}
            opacity={1}
          />
          <text
            x={x}
            y={y + s * 0.3}
            className="red-pen-text"
            fontSize={s * 0.95}
            fill="currentColor"
          >
            {mark.text}
          </text>
        </g>
      );
    case "comment":
      return (
        <foreignObject x={x} y={y} width={mark.width * w} height={s * 3.6} data-kind="comment">
          <div className="red-pen-comment" style={{ fontSize: `${String(s * 1.0)}px` }}>
            {mark.text}
          </div>
        </foreignObject>
      );
  }
}
