import { useState } from "react";
import { useTranslation } from "react-i18next";
import { PenPlayer, type Plan } from "./PenPlayer";
import { request } from "../api/client";
import { useLoad } from "../components/useLoad";

export type PenRow = { id: number; state: string; code: string; revision: string };
export function PenConsole({ rows }: { rows: PenRow[] }) {
  const { t } = useTranslation();
  const [chosen, setChosen] = useState("");
  const done = rows.filter((row) => row.state === "done");
  const queued = rows.filter((row) => row.state === "queued").length;
  const active = done.find((row) => String(row.id) === chosen) ?? done[0];
  const next = active ? done[done.indexOf(active) + 1] : undefined;
  return (
    <section className="pen-console" aria-label={t("stack.pen.title")}>
      <div className="stack-line">
        <strong>{t("stack.pen.title")}</strong>
        <span role="status">
          {t("stack.pen.summary", {
            done: done.length,
            queued,
            held: rows.length - done.length - queued,
          })}
        </span>
      </div>
      <p>{t("stack.pen.notice")}</p>
      {active ? (
        <>
          <label>
            {t("stack.pen.watch")}{" "}
            <select
              value={active.id}
              onChange={(e) => {
                setChosen(e.target.value);
              }}
            >
              {done.map((row) => (
                <option key={row.id} value={row.id}>
                  {row.code}
                </option>
              ))}
            </select>
          </label>
          <Playback
            key={String(active.id) + active.revision}
            row={active}
            next={next?.id}
            onNext={setChosen}
          />
        </>
      ) : (
        !rows.length && <span>{t("stack.pen.wait")}</span>
      )}
    </section>
  );
}

function Playback({
  row,
  next,
  onNext,
}: {
  row: PenRow;
  next: number | undefined;
  onNext: (id: string) => void;
}) {
  const { t } = useTranslation();
  const { state } = useLoad(
    () => request<Plan>("GET", `/api/scripts/${String(row.id)}/f100c1`),
    [row.id],
  );
  if (state.status === "error") return <p role="alert">{t("stack.pen.error")}</p>;
  if (state.status !== "ready") return <progress />;
  return <PenPlayer code={row.code} plan={state.data} next={next} onNext={onNext} />;
}
