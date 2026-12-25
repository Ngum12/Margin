import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { request } from "../api/client";
import { CloudHold } from "../components/CloudSettings";
import { ErrorMessage } from "../components/ui";
import { useLoad } from "../components/useLoad";
import { SimulatedBanner } from "../review/ModelLabel";
import { PenConsole, type PenRow } from "./PenConsole";
import { stackState } from "./stackState";
import "./stack.css";

const modes = ["review", "f100c1", "pdf", "full", "feedback"] as const;
type Mode = (typeof modes)[number];
type Board = {
  counts: {
    received: number;
    processing: number;
    ready: number;
    automatic: number;
    printed: number;
    printing: number;
    review: number;
    failed: number;
    returned?: number;
    ready_to_return?: number;
    points_pending?: number;
  };
  pen?: PenRow[];
  mode: Mode;
  flags: { id: number; code: string; label: string; reason: string }[];
  inbox: number;
  unplaced: number;
  local: boolean;
  direct_named?: boolean;
  cloud_model?: string | null;
  parallel_questions?: number;
  verification?: { verified: number; rechecked: number; pending: number };
  attention?: {
    id: number;
    code: string;
    question: number;
    label: string;
    point: number;
    position: number;
    reason: string;
    cause?: string | null;
  }[];
  policy_changed?: boolean;
  // v10: one group for every script that waits on a teacher decision about the guide.
  guide?: { state: string; next_action: string; scripts: number[]; follow_up: number[] };
  // v10.1: one shared guide clarification per question whose method the guide does not cover.
  clarify?: { question: string; scripts: number[] }[];
  simulated?: number;
  reverse_checks?: number;
  cloud_held?: number;
  watching: boolean;
  printer: boolean;
  threshold: number;
};

export function StackBoard({ examId }: { examId: number }) {
  const { t } = useTranslation();
  const base = "/exams/" + String(examId);
  const url = `/api/exams/${String(examId)}/stack` as const;
  const { state, reload, set } = useLoad(() => request<Board>("GET", url), [examId], 5000);
  const [choice, setChoice] = useState<Mode | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState<unknown>(null);
  if (state.status === "loading") return null;
  if (state.status === "error") return <p className="muted">{t("stack.offline")}</p>;
  const board = state.data;
  const c = board.counts;
  const selected = choice ?? board.mode;
  async function run(retry: boolean) {
    setBusy(true);
    setError(null);
    setMessage("");
    try {
      if (retry) {
        const result = await request<{ queued: number }>("POST", `${url}/retry`);
        setMessage(t("stack.retried", { number: result.queued }));
      } else {
        const result = await request<Board>("PUT", url, { json: { mode: selected } });
        set(result);
        setChoice(null);
        setMessage(t("stack.saved"));
      }
      reload();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  const percent = c.received ? Math.round((c.ready * 100) / c.received) : 0;
  const headline = stackState(board);
  return (
    <section className="stack-board" aria-label={t("stack.title")}>
      <div className="stack-top">
        <div>
          <span className="stack-label">
            {board.watching ? t("stack.scanner") : t("stack.upload")}
          </span>
          <h2>{t("stack.title")}</h2>
        </div>
        <div className="stack-mode">{t("stack.modes." + board.mode)}</div>
      </div>
      <p
        role="status"
        aria-label={t("stack.stateLabel")}
        className={"stack-state stack-state-" + headline}
      >
        {t("stack.state." + headline)}
      </p>
      <CloudHold state={undefined} held={board.cloud_held} />
      {board.policy_changed && (
        <p role="status" className="notice notice-warning">
          {t("stack.changed")}
        </p>
      )}
      <h3 className="stack-group">{t("stack.scripts")}</h3>
      <div className="stack-stats" aria-label={t("stack.scripts")}>
        {(
          [
            ["received", c.received],
            ["processing", c.processing],
            ["review", c.review],
            ["readyToReturn", c.ready_to_return ?? c.ready],
            ["returned", c.returned ?? c.printed],
            ["recoverable", c.failed],
          ] as const
        ).map(([k, value]) => (
          <div
            key={k}
            className={(k === "review" || k === "recoverable") && value ? "stack-alert" : ""}
          >
            <strong>{value}</strong>
            <span>{t("stack." + k)}</span>
          </div>
        ))}
      </div>
      <div
        className="stack-progress"
        role="progressbar"
        aria-label={t("stack.ready")}
        aria-valuenow={percent}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <span style={{ width: String(percent) + "%" }} />
      </div>
      <div className="stack-body">
        <div className="stack-line">
          <span>{t("stack.breakdown", { automatic: c.automatic, printing: c.printing })}</span>
          <Link to={base + "/results"}>{t("stack.open")}</Link>
        </div>
        {board.cloud_model && board.verification && (
          <div className="luna-board">
            <div className="stack-line">
              <div>
                <strong>
                  {board.cloud_model === "gpt-6-luna" ? "GPT-6 Luna" : board.cloud_model}
                </strong>
                <span className="luna-limit">
                  {t("verify.parallel", { limit: board.parallel_questions ?? 1 })}
                </span>
              </div>
              <span>
                {t("verify.stats", {
                  verified: board.verification.verified,
                  extra: board.verification.rechecked,
                })}
              </span>
            </div>
            <div className="stack-line">
              <strong>{t("stack.points")}</strong>
              <span>
                {t("stack.pointsLine", {
                  verified: board.verification.verified,
                  pending: board.verification.pending,
                })}
              </span>
            </div>
            {board.attention?.length ? (
              <div className="luna-items">
                <strong>{t("verify.check", { number: board.attention.length })}</strong>
                <div className="luna-links">
                  {board.attention.map((item) => (
                    <Link
                      key={String(item.id) + "-" + String(item.point)}
                      to={
                        base +
                        "/review/" +
                        String(item.id) +
                        "?question=" +
                        String(item.question) +
                        "&point=" +
                        String(item.point)
                      }
                    >
                      <strong>
                        {item.code} · {item.label} ·{" "}
                        {t("verify.point", { number: item.position + 1 })}
                      </strong>
                      <span>
                        {item.cause ? t("holdCause." + item.cause) : t("verify." + item.reason)}
                      </span>
                    </Link>
                  ))}
                </div>
              </div>
            ) : (
              <p>{t("verify.explain")}</p>
            )}
          </div>
        )}
        {board.mode === "f100c1" && <PenConsole key={examId} rows={board.pen ?? []} />}
        <details className="stack-controls">
          <summary>{t("stack.configure")}</summary>
          <p>
            {t(board.cloud_model ? "verify.policy" : "stack.policy", {
              threshold: Math.round(board.threshold * 100),
            })}
          </p>
          {board.cloud_model && (
            <p className="notice">
              {t(board.direct_named ? "ai.cloudDirect" : "ai.cloudHelp", {
                model: board.cloud_model,
              })}
            </p>
          )}
          {!board.local && <p className="notice">{t("stack.demo")}</p>}
          <div className="stack-form">
            <label>
              {t("stack.method")}
              <select
                value={selected}
                disabled={busy}
                onChange={(e) => {
                  setMessage("");
                  setChoice(e.target.value as Mode);
                }}
              >
                {modes.map((m) => (
                  <option
                    key={m}
                    value={m}
                    disabled={
                      m !== "review" &&
                      (!board.local || (m !== "pdf" && m !== "f100c1" && !board.printer))
                    }
                  >
                    {t("stack.modes." + m)}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button"
              disabled={busy || (!board.policy_changed && board.mode === selected)}
              onClick={() => void run(false)}
            >
              {selected === "review" ? t("stack.stop") : t("stack.approve")}
            </button>
          </div>
          {selected === "f100c1" && <p>{t("stack.pen.opt")}</p>}
          <p className="muted">
            {t("stack.pilot")} <Link to="/settings">{t("stack.hardware")}</Link>
          </p>
        </details>
        {(board.inbox > 0 || board.unplaced > 0) && (
          <div className="stack-line">
            {board.inbox > 0 && (
              <Link to="/capture">{t("stack.inbox", { number: board.inbox })}</Link>
            )}
            {board.unplaced > 0 && (
              <Link to={base + "/scans#stack-tray"}>
                {t("stack.tray", { number: board.unplaced })}
              </Link>
            )}
          </div>
        )}
        {board.guide && board.guide.scripts.length > 0 && (
          <div className="stack-guide" role="status">
            <strong>{t("stack.guideGroup", { number: board.guide.scripts.length })}</strong>
            <span>{t("guide.state." + board.guide.state)}</span>
            <Link to={base}>{t("stack.guideOpen")}</Link>
          </div>
        )}
        {(board.simulated ?? 0) > 0 && <SimulatedBanner count={board.simulated ?? 0} />}
        {(board.reverse_checks ?? 0) > 0 && (
          <div className="stack-guide" role="status">
            <strong>{t("stack.reverseChecks", { number: board.reverse_checks })}</strong>
            <Link to={base + "/scans"}>{t("stack.inspect")}</Link>
          </div>
        )}
        {(board.clarify ?? []).map((c) => (
          <div className="stack-guide" role="status" key={c.question}>
            <strong>
              {t("stack.clarifyGroup", { label: c.question, number: c.scripts.length })}
            </strong>
            <Link to={base}>{t("stack.guideOpen")}</Link>
          </div>
        ))}
        {board.flags.length > 0 && (
          <details className="stack-holds" open={board.flags.length <= 4}>
            <summary>{t("stack.holds", { number: board.flags.length })}</summary>
            <ul>
              {board.flags.map((f) => (
                <li key={f.id}>
                  <strong>{f.code}</strong>
                  <span>
                    {t("stack.reasons." + f.reason)} {f.label}
                  </span>
                  {f.reason !== "failed" && (
                    <Link
                      to={
                        f.reason === "printer"
                          ? "/settings"
                          : ["pages", "continuation", "late_continuation"].includes(f.reason)
                            ? base + "/scans"
                            : base + "/review/" + String(f.id)
                      }
                    >
                      {t("stack.inspect")}
                    </Link>
                  )}
                </li>
              ))}
            </ul>
          </details>
        )}
        {c.failed > 0 && (
          <button type="button" disabled={busy} onClick={() => void run(true)}>
            {t("stack.retry", { number: c.failed })}
          </button>
        )}
        <ErrorMessage error={error} />
        {message && <p role="status">{message}</p>}
      </div>
    </section>
  );
}
