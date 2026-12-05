import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { api } from "../api/endpoints";
import type { ExamStatus, Paper, PaperPreview, PaperSettings } from "../api/types";
import { ErrorMessage, Field, Loading } from "../components/ui";
import { NotationTextarea } from "./NotationTextarea";

function requestKey(): string {
  const bytes = new Uint8Array(12);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

/** The question paper: its settings beside the real printed pages (rendered by the server
 * from the same PDF that is printed), then issuing, printing and how scanned pages matched. */
export function QuestionPaper({ examId, status }: { examId: number; status: ExamStatus }) {
  const { t } = useTranslation();
  const [paper, setPaper] = useState<Paper | null>(null);
  const [draft, setDraft] = useState<PaperSettings | null>(null);
  const [preview, setPreview] = useState<PaperPreview | null>(null);
  const [matching, setMatching] = useState<{ matched: number; need_you: number } | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const refreshPreview = useCallback(async () => {
    try {
      setPreview(await api.paperPreview(examId));
    } catch (err) {
      setError(err);
    }
  }, [examId]);

  useEffect(() => {
    let live = true;
    api
      .paper(examId)
      .then((loaded) => {
        if (!live) return;
        setPaper(loaded);
        setDraft(loaded.settings);
        if (loaded.issued) {
          void api
            .paperMatching(examId)
            .then((m) => {
              if (live) setMatching(m);
            })
            .catch(() => undefined);
        }
      })
      .catch((err: unknown) => {
        if (live) setError(err);
      });
    api
      .paperPreview(examId)
      .then((p) => {
        if (live) setPreview(p);
      })
      .catch((err: unknown) => {
        if (live) setError(err);
      });
    return () => {
      live = false;
    };
  }, [examId]);

  async function run(action: () => Promise<void>, done?: string) {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await action();
      if (done) setMessage(done);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  if (!paper || !draft) return error ? <ErrorMessage error={error} /> : <Loading />;
  const changed = JSON.stringify(draft) !== JSON.stringify(paper.settings);
  const canIssue = status !== "draft" && status !== "completed";

  function update(patch: Partial<PaperSettings>) {
    setDraft((current) => (current ? { ...current, ...patch } : current));
  }

  return (
    <section className="panel question-paper" aria-labelledby="paper-title">
      <div className="section-header">
        <h2 id="paper-title">{t("paper.title")}</h2>
        <span className="muted">
          {t("paper.pageCount", { count: paper.pages })}
          {paper.issued && ` · ${t(`paper.issuedAs.${paper.issued_mode ?? "master"}`)}`}
        </span>
      </div>
      <p className="muted">{t("paper.help")}</p>
      <div className="paper-workspace">
        <form
          className="form paper-settings"
          onSubmit={(e) => {
            e.preventDefault();
            void run(async () => {
              const saved = await api.savePaper(examId, draft);
              setPaper(saved);
              setDraft(saved.settings);
              await refreshPreview();
            }, t("paper.saved"));
          }}
        >
          <fieldset className="paper-mode">
            <legend>{t("paper.mode")}</legend>
            {(["master", "named"] as const).map((mode) => (
              <label key={mode} className="choice">
                <input
                  type="radio"
                  name="paper-mode"
                  checked={draft.mode === mode}
                  onChange={() => {
                    update({ mode });
                  }}
                />
                <span>
                  <strong>{t(`paper.modes.${mode}`)}</strong>
                  <span className="muted"> {t(`paper.modes.${mode}Help`)}</span>
                </span>
              </label>
            ))}
          </fieldset>
          <Field label={t("paper.heading")} hint={t("common.optional")}>
            <input
              value={draft.heading}
              maxLength={200}
              placeholder={t("paper.headingHint")}
              onChange={(e) => {
                update({ heading: e.target.value });
              }}
            />
          </Field>
          <Field label={t("paper.instructions")} hint={t("common.optional")}>
            <NotationTextarea
              label={t("paper.instructions")}
              rows={3}
              value={draft.instructions}
              onChange={(instructions) => {
                update({ instructions });
              }}
            />
          </Field>
          <div className="row-actions">
            <Field label={t("paper.duration")} hint={t("common.optional")}>
              <input
                className="input-short"
                type="number"
                min={1}
                max={600}
                value={draft.duration_minutes ?? ""}
                onChange={(e) => {
                  update({ duration_minutes: e.target.value ? Number(e.target.value) : null });
                }}
              />
            </Field>
            {draft.mode === "named" && (
              <Field label={t("paper.continuation")}>
                <input
                  className="input-short"
                  type="number"
                  min={0}
                  max={50}
                  value={draft.continuation_sheets}
                  onChange={(e) => {
                    update({ continuation_sheets: Number(e.target.value) || 0 });
                  }}
                />
              </Field>
            )}
          </div>
          <label className="choice">
            <input
              type="checkbox"
              checked={draft.show_marks}
              onChange={(e) => {
                update({ show_marks: e.target.checked });
              }}
            />
            <span>{t("paper.showMarks")}</span>
          </label>
          <div className="actions">
            <button type="submit" disabled={busy || !changed || !paper.editable}>
              {t("paper.save")}
            </button>
            <a className="button button-secondary" href={api.paperPreviewPdfUrl(examId)}>
              {t("paper.previewPdf")}
            </a>
          </div>

          <h3>{t("paper.issueTitle")}</h3>
          {status === "draft" ? (
            <p className="muted">
              {t("paper.issueNeedsReady")}{" "}
              <Link to={`/exams/${String(examId)}`}>{t("paper.editQuestions")}</Link>
            </p>
          ) : (
            <p className="muted">{t(`paper.issueHelp.${draft.mode}`)}</p>
          )}
          <div className="actions">
            <button
              type="button"
              disabled={busy || !canIssue || changed}
              title={changed ? t("paper.saveFirst") : undefined}
              onClick={() =>
                void run(async () => {
                  setPaper(await api.issuePaper(examId));
                  setMatching(await api.paperMatching(examId));
                }, t("paper.issued"))
              }
            >
              {paper.issued ? t("paper.reissue") : t("paper.issue")}
            </button>
            {paper.issued && (
              <>
                <a className="button button-secondary" href={api.paperPdfUrl(examId)}>
                  {t("paper.download")}
                </a>
                <button
                  type="button"
                  className="button-secondary"
                  disabled={busy}
                  onClick={() =>
                    void run(async () => {
                      await api.printPaper(examId, requestKey());
                    }, t("paper.sentToPrinter"))
                  }
                >
                  {t("paper.print")}
                </button>
              </>
            )}
          </div>
          {paper.issued && matching && (
            <p className="paper-matching" role="status">
              {t("paper.matching", { matched: matching.matched, needYou: matching.need_you })}{" "}
              {matching.need_you > 0 && (
                <Link to={`/exams/${String(examId)}/scans`}>{t("paper.openTray")}</Link>
              )}
            </p>
          )}
          {paper.issued && (
            <p className="muted small">
              <a href={api.paperBoxesUrl(examId)}>{t("paper.boxesFile")}</a>
            </p>
          )}
          <ErrorMessage error={error} />
          {message && (
            <p className="success" role="status">
              {message}
            </p>
          )}
        </form>
        <div className="paper-preview" aria-label={t("paper.previewLabel")}>
          <div className="row-actions">
            <span className="muted">
              {t(paper.issued ? "paper.previewIssued" : "paper.previewNote")}
            </span>
            <button
              type="button"
              className="button-secondary"
              onClick={() => void refreshPreview()}
            >
              {t("paper.refresh")}
            </button>
          </div>
          {preview === null ? (
            <Loading />
          ) : (
            <ol className="paper-pages">
              {preview.pages.map((url, index) => (
                <li key={url}>
                  <img
                    src={url}
                    alt={t("paper.previewPage", { number: index + 1 })}
                    loading="lazy"
                  />
                </li>
              ))}
            </ol>
          )}
        </div>
      </div>
    </section>
  );
}
