import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { api } from "../api/endpoints";
import type { ExamSummary } from "../api/types";
import { Icon } from "../components/Icon";
import { ErrorMessage, Loading, StatusBadge } from "../components/ui";
import { useLoad } from "../components/useLoad";
import { useSubjectName } from "./subjects";
import "../styles/desk.css";

const stages = ["all", "review", "waiting", "setup", "scan", "results"] as const;
type Filter = (typeof stages)[number];
type Step = Exclude<Filter, "all">;
const paths = {
  review: "/queue",
  waiting: "/queue",
  setup: "",
  scan: "/scans",
  results: "/results",
};
const icons = {
  all: "exams",
  review: "pen",
  waiting: "pending",
  setup: "classes",
  scan: "upload",
  results: "check",
} as const;

function nextStep(exam: ExamSummary): Step {
  if (exam.status === "draft") return "setup";
  if (exam.scripts.ai_marked) return "review";
  if (exam.scripts.waiting) return "waiting";
  return exam.scripts.confirmed || exam.status === "completed" ? "results" : "scan";
}

function matches(exam: ExamSummary, filter: Filter) {
  if (filter === "all") return true;
  if (filter === "results") return exam.scripts.confirmed > 0 || exam.status === "completed";
  if (filter === "waiting") return exam.scripts.waiting > 0;
  return nextStep(exam) === filter;
}

function searchable(text: string) {
  return text.toLowerCase().normalize("NFD").replace(/\p{M}/gu, "");
}

/** Each exam appears once. A class may still have papers waiting while others are confirmed. */
export function ExamDesk({ queueOnly = false }: { queueOnly?: boolean }) {
  const { t, i18n } = useTranslation();
  const { state, reload } = useLoad(() => api.exams(), [], 10000);
  const subjectName = useSubjectName();
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<Filter>("all");

  if (state.status === "loading") return <Loading />;
  if (state.status === "error")
    return (
      <div className="panel">
        <ErrorMessage error={state.error} />
        <button onClick={reload}>{t("desk.retry")}</button>
      </div>
    );
  const exams = state.data.filter((e) => !queueOnly || ["waiting", "review"].includes(nextStep(e)));
  if (!exams.length && !query && filter === "all")
    return (
      <p className="panel empty-state">{t(queueOnly ? "markingQueue.empty" : "home.empty")}</p>
    );
  const needle = searchable(query.trim());
  const found = exams.filter((e) =>
    searchable(
      [e.title, e.class_name, subjectName(e.subject_code), e.subject_code].join(" "),
    ).includes(needle),
  );
  const visible = found
    .filter((e) => matches(e, filter))
    .sort(
      (a, b) =>
        stages.indexOf(nextStep(a)) - stages.indexOf(nextStep(b)) ||
        b.scripts.ai_marked - a.scripts.ai_marked,
    );
  const dates = new Intl.DateTimeFormat(i18n.language, {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
  return (
    <section className="exam-desk" aria-label={t("home.examsTitle")}>
      <div className="ledger-heading">
        <h2>
          {t(queueOnly ? "desk.active" : "home.examsTitle")}{" "}
          <span aria-live="polite">{visible.length}</span>
        </h2>
        <input
          type="search"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
          }}
          placeholder={t("desk.search")}
          aria-label={t("desk.search")}
        />
      </div>
      <div className="ledger-filters" role="group" aria-label={t("home.workLabel")}>
        {stages
          .filter((stage) => !queueOnly || ["all", "review", "waiting"].includes(stage))
          .map((stage) => (
            <button
              type="button"
              key={stage}
              aria-label={
                t(`desk.filter.${stage}`) +
                " " +
                String(found.filter((e) => matches(e, stage)).length)
              }
              aria-pressed={filter === stage}
              onClick={() => {
                setFilter(stage);
              }}
            >
              <Icon name={icons[stage]} size={16} />
              <span>{t(`desk.filter.${stage}`)}</span>
              <strong>{found.filter((e) => matches(e, stage)).length}</strong>
            </button>
          ))}
      </div>
      {visible.length === 0 && (
        <div className="empty-state">
          <p>{t("desk.noMatches")}</p>
          <button
            className="button-secondary"
            onClick={() => {
              setFilter("all");
              setQuery("");
            }}
          >
            {t("desk.reset")}
          </button>
        </div>
      )}
      {visible.map((exam) => {
        const step = filter === "results" ? "results" : nextStep(exam);
        const base = `/exams/${String(exam.id)}`;
        const { confirmed, waiting, ai_marked: review } = exam.scripts;
        const total = confirmed + waiting + review;
        const action = t(`desk.action.${step}`, { count: review });
        const progress = t("desk.progress", { confirmed, total });
        return (
          <article className="ledger-row" key={exam.id} aria-label={exam.title}>
            <div className="ledger-identity">
              <div className="ledger-meta">
                <strong>{exam.class_name}</strong>
                <span>{subjectName(exam.subject_code)}</span>
              </div>
              <h3>
                <Link viewTransition to={base}>
                  {exam.title}
                </Link>
              </h3>
              <div className="ledger-meta">
                <StatusBadge status={exam.status} />
                {exam.status !== "draft" && <Link to={base + "/scans"}>{t("stack.title")}</Link>}
                {exam.exam_date && (
                  <time dateTime={exam.exam_date}>{dates.format(new Date(exam.exam_date))}</time>
                )}
                {exam.total_marks > 0 && (
                  <span>{t("desk.marks", { count: exam.total_marks })}</span>
                )}
              </div>
            </div>
            <div className="ledger-progress">
              {total > 0 ? (
                <>
                  {confirmed > 0 && step !== "results" ? (
                    <Link viewTransition to={base + "/results"}>
                      {progress}
                    </Link>
                  ) : (
                    <strong>{progress}</strong>
                  )}
                  <Progress exam={exam} />
                  <div className="ledger-meta">
                    {review > 0 && (
                      <span className="count-pencil">
                        {t("home.scriptsToReview", { count: review })}
                      </span>
                    )}
                    {waiting > 0 && <span>{t("desk.pending", { count: waiting })}</span>}
                  </div>
                </>
              ) : (
                <span className="muted">
                  {t(step === "setup" ? "desk.scheme" : "desk.noScripts")}
                </span>
              )}
            </div>
            <Link
              viewTransition
              className={step === "review" ? "button" : "button button-secondary"}
              to={base + paths[step]}
              aria-label={action + " · " + exam.title}
            >
              {action}
              <Icon name="next" size={16} />
            </Link>
          </article>
        );
      })}
    </section>
  );
}

/** A tally strip of the class pile: confirmed in ink, AI-marked in pencil, the rest waiting. */
function Progress({ exam }: { exam: ExamSummary }) {
  const { t } = useTranslation();
  const total = exam.scripts.waiting + exam.scripts.ai_marked + exam.scripts.confirmed;
  const share = (n: number) => (total === 0 ? 0 : (n / total) * 100);
  return (
    <span
      className="tally"
      role="img"
      aria-label={t("studio.progressLabel", {
        confirmed: exam.scripts.confirmed,
        marked: exam.scripts.ai_marked,
        waiting: exam.scripts.waiting,
      })}
    >
      <span
        className="tally-confirmed"
        style={{ inlineSize: `${String(share(exam.scripts.confirmed))}%` }}
      />
      <span
        className="tally-pencil"
        style={{ inlineSize: `${String(share(exam.scripts.ai_marked))}%` }}
      />
    </span>
  );
}
