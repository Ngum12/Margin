import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import "./stack.css";
type Point = [number, number];
type Ink = {
  criterion?: number;
  placement?: string;
  label: string;
  kind: string;
  text: string;
  lines: Point[][];
};
type Sheet = { id: number; rotation: number; sha: string; items: Ink[] };
type SlipNote = { question: number; label: string; source: string; text: string };
export type Plan = {
  total: string;
  omitted: number;
  pages: Sheet[];
  // v10 plan contract: notes with no blank space beside the answer, printed once on a slip.
  comments?: { mode: string; slip: SlipNote[] };
  // v10.1: a plan from simulated model replies is labelled on the player itself.
  simulated?: boolean;
};

export function PenPlayer({
  code,
  plan,
  next,
  onNext,
  sample,
}: {
  code: string;
  plan: Plan;
  next?: number | undefined;
  onNext?: (id: string) => void;
  sample?: string;
}) {
  const { t } = useTranslation();
  const [page, setPage] = useState(0);
  const [cycle, setCycle] = useState(0);
  const [stop, setStop] = useState(false);
  const [finish, setFinish] = useState(false);
  const [failed, setFailed] = useState(false);
  const [complete, setComplete] = useState(false);
  const [label, setLabel] = useState("");
  const paused = useRef(false);
  const canvas = useRef<HTMLCanvasElement>(null);

  const sheet = plan.pages[page];
  const details = sheet?.items.filter((item) => item.placement === "detail").length ?? 0;
  const margins = sheet?.items.filter((item) => item.placement === "margin").length ?? 0;
  useEffect(() => {
    const target = canvas.current;
    const ctx = target?.getContext("2d");
    if (!ctx || !sheet) return;
    const abort = new AbortController();
    let frame = 0;
    let timer = 0;
    async function run(c: CanvasRenderingContext2D, p: Sheet, pages: number) {
      let data: Blob;
      if (sample) {
        const prefix = "data:image/png;base64,";
        if (!sample.startsWith(prefix)) throw new Error();
        data = new Blob(
          [Uint8Array.from(atob(sample.slice(prefix.length)), (ch) => ch.charCodeAt(0))],
          { type: "image/png" },
        );
      } else {
        const res = await fetch(`/api/pages/${String(p.id)}/image?size=full`, {
          cache: "no-store",
          signal: abort.signal,
        });
        if (!res.ok) throw new Error();
        data = await res.blob();
      }
      if (window.isSecureContext) {
        const hash = await crypto.subtle.digest("SHA-256", await data.arrayBuffer());
        if (
          Array.from(new Uint8Array(hash), (n) => n.toString(16).padStart(2, "0")).join("") !==
          p.sha
        )
          throw new Error();
      }
      const img = await createImageBitmap(data);
      if (abort.signal.aborted) {
        img.close();
        return;
      }
      const layer = document.createElement("canvas");
      layer.width = 1260;
      layer.height = 1782;
      const a = layer.getContext("2d");
      if (!a) {
        img.close();
        throw new Error();
      }
      a.save();
      a.translate(630, 891);
      a.rotate((p.rotation * Math.PI) / 180);
      const [w, h] = p.rotation % 180 ? ([1782, 1260] as const) : ([1260, 1782] as const);
      a.drawImage(img, -w / 2, -h / 2, w, h);
      a.restore();
      img.close();
      a.scale(6, 6);
      a.strokeStyle = "#c3152e";
      a.lineWidth = 0.62;
      a.lineCap = "round";
      a.lineJoin = "round";
      c.resetTransform();
      c.drawImage(layer, 0, 0);
      const steps: { from: Point; to: Point; down: boolean; label: string; duration: number }[] =
        [];
      let pos: Point = [7, 42];
      for (const item of p.items)
        for (const line of item.lines) {
          for (const [i, to] of line.entries()) {
            const length = Math.hypot(pos[0] - to[0], pos[1] - to[1]);
            steps.push({
              from: pos,
              to,
              down: i > 0,
              label: item.criterion
                ? item.label + " · #" + String(item.criterion)
                : item.label || "Σ",
              duration: i ? length * 42 : Math.min(550, 100 + length * 3),
            });
            pos = to;
          }
        }
      let last = 0,
        index = 0,
        time = 0,
        prev = "";
      function draw(now: number) {
        if (!paused.current || finish) {
          time += finish ? 1e8 : Math.min(now - last, 60);
          while (index < steps.length) {
            const s = steps[index];
            if (!s) break;
            if (s.label !== prev) {
              prev = s.label;
              setLabel(s.label);
            }
            const f = Math.min(1, time / Math.max(0.01, s.duration));
            const x = s.from[0] + (s.to[0] - s.from[0]) * f,
              y = s.from[1] + (s.to[1] - s.from[1]) * f;
            if (s.down) {
              a?.beginPath();
              a?.moveTo(...s.from);
              a?.lineTo(x, y);
              a?.stroke();
            }
            if (f < 1) {
              c.drawImage(layer, 0, 0);
              c.save();
              c.scale(6, 6);
              c.fillStyle = s.down ? "#c3152e" : "#183f35";
              c.beginPath();
              c.arc(x, y, 1.1, 0, Math.PI * 2);
              c.fill();
              c.lineWidth = 0.4;
              c.strokeStyle = c.fillStyle;
              c.beginPath();
              c.arc(x, y, 2.4, 0, Math.PI * 2);
              c.stroke();
              c.restore();
              break;
            }
            time -= s.duration;
            index++;
          }
        }
        last = now;
        if (index === steps.length) {
          c.drawImage(layer, 0, 0);
          if (!finish && page + 1 < pages) {
            const advance = () => {
              if (paused.current) timer = window.setTimeout(advance, 250);
              else setPage(page + 1);
            };
            timer = window.setTimeout(advance, 1600);
          } else setComplete(true);
        } else frame = requestAnimationFrame(draw);
      }
      frame = requestAnimationFrame(draw);
    }
    void run(ctx, sheet, plan.pages.length).catch(() => {
      if (!abort.signal.aborted) setFailed(true);
    });
    return () => {
      abort.abort();
      cancelAnimationFrame(frame);
      clearTimeout(timer);
    };
  }, [sheet, page, plan, finish, cycle, sample]);
  useEffect(() => {
    if (!complete || finish || next === undefined || !onNext) return;
    const handle = window.setTimeout(() => {
      onNext(String(next));
    }, 2600);
    return () => {
      window.clearTimeout(handle);
    };
  }, [complete, finish, next, onNext]);

  if (failed) return <p role="alert">{t("stack.pen.error")}</p>;
  if (!sheet) return <progress />;
  function restart(index: number, show: boolean) {
    setPage(index);
    setFinish(show);
    setComplete(false);
    setLabel("");
    setStop(false);
    paused.current = false;
    setCycle((x) => x + 1);
  }
  return (
    <div className="pen-view">
      <canvas key={page} width="1260" height="1782" aria-label={t("stack.pen.alt")} ref={canvas} />
      <div className="pen-tools">
        <b>
          {code} · {plan.total}
        </b>
        {plan.simulated && (
          <span className="badge badge-test-model" role="note">
            {t("simulated.pen")}
          </span>
        )}
        <span>{t("stack.pen.page", { page: page + 1, total: plan.pages.length })}</span>
        <strong>
          {complete ? t("stack.pen.complete") : label === "Σ" ? t("stack.pen.total") : label || "…"}
        </strong>
        <div>
          {plan.pages.map((p, i) => (
            <button
              type="button"
              key={p.id}
              aria-pressed={i === page}
              onClick={() => {
                restart(i, true);
              }}
            >
              {i + 1}
            </button>
          ))}
        </div>
        {!complete && (
          <button
            type="button"
            onClick={() => {
              paused.current = !stop;
              setStop(!stop);
            }}
          >
            {t(stop ? "stack.pen.resume" : "stack.pen.pause")}
          </button>
        )}
        <button
          type="button"
          onClick={() => {
            restart(0, false);
          }}
        >
          {t("stack.pen.replay")}
        </button>
        {!complete && (
          <button
            type="button"
            onClick={() => {
              restart(page, true);
            }}
          >
            {t("stack.pen.finish")}
          </button>
        )}
        {details + margins > 0 && <small>{t("stack.pen.positions", { details, margins })}</small>}
        {plan.omitted > 0 && <small>{t("stack.pen.omitted", { number: plan.omitted })}</small>}
      </div>
      {plan.comments && plan.comments.slip.length > 0 && (
        <section className="pen-slip" aria-label={t("stack.pen.slip")}>
          <h4>{t("stack.pen.slip")}</h4>
          <ul>
            {plan.comments.slip.map((note) => (
              <li key={note.question}>
                <strong>{note.label}</strong> {note.text}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
