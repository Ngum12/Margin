import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { api } from "../api/endpoints";
import type { ExamDetail, MarkSchemeInput } from "../api/types";
import { ErrorMessage } from "../components/ui";
import { MarkSchemeEditor } from "./MarkSchemeEditor";
import { fromExam, fromScheme, toScheme, validateDraft } from "./markScheme";
import type { DraftQuestion } from "./markScheme";

/**
 * The teacher's explicit approval of one exact guide revision (v10). The server sends the
 * digest of what is shown here; approving sends it back, so a guide changed in another tab is
 * refused instead of approved. Nothing else on this page approves a guide.
 */
export function GuideApproval({
  exam,
  dirty,
  ready,
  onChanged,
}: {
  exam: ExamDetail;
  dirty: boolean;
  ready: boolean;
  onChanged: (exam: ExamDetail) => void;
}) {
  const { t, i18n } = useTranslation();
  const guide = exam.guide;
  const [reviewed, setReviewed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [proposing, setProposing] = useState<DraftQuestion[] | null>(null);
  const [accepted, setAccepted] = useState<number[]>([]);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await action();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  const approving =
    guide.next_action === "approve" || guide.next_action === "approve_clarification";
  const blockedReason = dirty ? t("guide.saveFirst") : !ready ? t("guide.fixFirst") : null;
  const revision = guide.approved;
  const proposal = proposing ? validateDraft(proposing) : null;

  return (
    <section className="panel guide-approval" aria-labelledby="guide-approval-title">
      <h2 id="guide-approval-title">{t("guide.title")}</h2>
      <p role="status" className={guide.state === "approved" ? "success" : "warning"}>
        {t(`guide.state.${guide.state}`)}
      </p>
      {revision && (
        <p className="muted">
          {t("guide.revision", { number: revision.number, digest: revision.digest.slice(0, 12) })}
          {revision.approved_by && revision.approved_at && (
            <>
              {" · "}
              {t("guide.approvedBy", {
                name: revision.approved_by,
                date: new Date(revision.approved_at).toLocaleString(i18n.language),
              })}
            </>
          )}
        </p>
      )}

      {guide.pending && guide.pending_scheme && (
        <PendingClarification
          number={guide.pending.number}
          scheme={guide.pending_scheme}
          exam={exam}
        />
      )}

      {approving && (
        <>
          <p className="field-hint">{t("guide.neverApproves")}</p>
          <label className="checkbox">
            <input
              type="checkbox"
              checked={reviewed}
              onChange={(e) => {
                setReviewed(e.target.checked);
              }}
            />
            {t("guide.reviewed")}
          </label>
          {guide.next_action === "approve" && blockedReason && (
            <p className="muted">{blockedReason}</p>
          )}
          <div className="actions">
            <button
              type="button"
              disabled={
                busy || !reviewed || (guide.next_action === "approve" && blockedReason !== null)
              }
              onClick={() =>
                void run(async () => {
                  const result = await api.approveGuide(exam.id, guide.digest);
                  setReviewed(false);
                  onChanged(result.exam);
                  setMessage(
                    result.remarked_script_ids.length > 0
                      ? t("guide.remarked", { count: result.remarked_script_ids.length })
                      : t("guide.approved"),
                  );
                })
              }
            >
              {guide.next_action === "approve_clarification"
                ? t("guide.approveClarification")
                : t("guide.approve")}
            </button>
            {guide.next_action === "approve_clarification" && (
              <button
                type="button"
                className="button-secondary"
                disabled={busy}
                onClick={() =>
                  void run(async () => {
                    onChanged(await api.withdrawClarification(exam.id));
                  })
                }
              >
                {t("guide.withdraw")}
              </button>
            )}
          </div>
        </>
      )}

      {guide.state === "approved" && exam.status !== "draft" && proposing === null && (
        <button
          type="button"
          className="button-secondary"
          onClick={() => {
            setProposing(fromExam(exam));
          }}
        >
          {t("guide.propose")}
        </button>
      )}
      {proposing !== null && proposal && (
        <div className="guide-clarification">
          <p className="field-hint">{t("guide.proposeHelp")}</p>
          <MarkSchemeEditor
            examId={exam.id}
            questions={proposing}
            issues={[...proposal.blocking, ...proposal.readiness, ...proposal.notices]}
            onChange={setProposing}
          />
          <div className="actions">
            <button
              type="button"
              disabled={busy || proposal.blocking.length + proposal.readiness.length > 0}
              onClick={() =>
                void run(async () => {
                  onChanged(await api.proposeClarification(exam.id, toScheme(proposing)));
                  setProposing(null);
                })
              }
            >
              {t("guide.submitClarification")}
            </button>
            <button
              type="button"
              className="button-quiet"
              onClick={() => {
                setProposing(null);
              }}
            >
              {t("guide.cancel")}
            </button>
          </div>
        </div>
      )}

      {guide.follow_up_script_ids.length > 0 && (
        <div className="guide-follow-up">
          <h3>{t("guide.followUpTitle")}</h3>
          <p className="field-hint">{t("guide.followUpHelp")}</p>
          <ul>
            {guide.follow_up_script_ids.map((id) => (
              <li key={id}>
                <Link to={`/exams/${String(exam.id)}/review/${String(id)}`}>
                  {t("guide.open", { id })}
                </Link>{" "}
                {accepted.includes(id) ? (
                  <span role="status">{t("guide.accepted")}</span>
                ) : (
                  <button
                    type="button"
                    className="button-secondary"
                    disabled={busy}
                    onClick={() =>
                      void run(async () => {
                        await api.acceptGuideFollowUp(id);
                        setAccepted([...accepted, id]);
                        onChanged(await api.exam(exam.id));
                      })
                    }
                  >
                    {t("guide.accept")}
                  </button>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
      <ErrorMessage error={error} />
      {message && (
        <p className="success" role="status">
          {message}
        </p>
      )}
    </section>
  );
}

/** The proposed rules beside the approved ones, changed criteria marked in words, not colour. */
function PendingClarification({
  number,
  scheme,
  exam,
}: {
  number: number;
  scheme: MarkSchemeInput;
  exam: ExamDetail;
}) {
  const { t } = useTranslation();
  const proposed = fromScheme(scheme);
  return (
    <div className="guide-pending">
      <h3>{t("guide.pendingTitle", { number })}</h3>
      {proposed.map((q, qi) => {
        const before = exam.questions[qi];
        return (
          <div key={q.key} className="readonly-question">
            <h4>
              {q.label} · {t("editor.marksCount", { count: Number(q.max_marks) })}
            </h4>
            <ul className="scheme-points">
              {q.points.map((p, pi) => {
                const old = before?.points[pi];
                const changed =
                  !old ||
                  old.description !== p.description ||
                  String(old.marks) !== p.marks ||
                  old.alternatives.join("\n") !== p.alternatives.trim();
                return (
                  <li key={p.key}>
                    <span>
                      {changed && <strong>{t("guide.changedPoint")}: </strong>}
                      {p.description}
                      {p.alternatives.trim() && (
                        <span className="muted">
                          {" "}
                          · {t("editor.alsoAccept")}: {p.alternatives.split("\n").join("; ")}
                        </span>
                      )}
                    </span>
                    <span className="scheme-point-marks">{p.marks}</span>
                  </li>
                );
              })}
            </ul>
          </div>
        );
      })}
    </div>
  );
}
