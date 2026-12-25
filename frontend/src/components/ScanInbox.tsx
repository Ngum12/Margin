import { useState } from "react";
import { useTranslation } from "react-i18next";
import { request } from "../api/client";
import { useLoad } from "./useLoad";
import { ConfirmButton } from "../review/ModelLabel";
import { ErrorMessage, Loading } from "./ui";

interface Intake {
  batches: { id: number; status: string }[];
  pages: {
    id: number;
    page: number;
    batch_id: number;
    reason: string;
    exam_id: number | null;
    suggested_student_id?: number | null;
    identification_note?: string | null;
    answer_sheet_id?: number | null;
    // v10.1 (G-D02-2): the issued face this one is the back of.
    reverse_of?: number | null;
  }[];
  quarantine: { id: number; error_code: string }[];
}
interface ExamChoice {
  id: number;
  title: string;
  class_name: string;
  status: string;
  class_id: number;
}
interface StudentChoice {
  id: number;
  code: string;
  display_name: string | null;
}

export function ScanInbox() {
  const { t } = useTranslation();
  const { state, reload } = useLoad(() => request<Intake>("GET", "/api/intake"), [], 10000);
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function act(send: () => Promise<unknown>) {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await send();
      setSelected(null);
      reload();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  if (state.status === "loading") return null;
  if (state.status === "error")
    return (
      <section className="panel">
        <strong>{t("desk.inboxError")}</strong>
        <ErrorMessage error={state.error} />
        <button className="button-secondary" onClick={reload}>
          {t("desk.retry")}
        </button>
      </section>
    );
  const { pages, quarantine, batches } = state.data;
  const count = pages.length + quarantine.length;
  if (!count && !batches.length) return null;
  return (
    <section className="panel">
      <button
        className="button-secondary"
        onClick={() => {
          setOpen(!open);
        }}
        aria-expanded={open}
      >
        {count ? t("hardware.attention", { count }) : t("desk.batches")}
      </button>
      {open && (
        <>
          {pages.length > 0 && <p>{t("hardware.attentionHelp")}</p>}
          {error != null && <ErrorMessage error={error} />}
          {pages.map((page) => (
            <div className="intake-item" key={page.id}>
              <button
                className="button-secondary"
                disabled={busy}
                aria-expanded={selected === page.id}
                onClick={() => {
                  setSelected(selected === page.id ? null : page.id);
                  setError(null);
                }}
              >
                {t("desk.match", { page: page.page, batch: page.batch_id })}
              </button>
              {selected === page.id && (
                <MatchPage
                  page={page}
                  busy={busy}
                  onAction={(send) => {
                    void act(send);
                  }}
                />
              )}
            </div>
          ))}
          {quarantine.map((batch) => (
            <p key={batch.id}>
              #{batch.id}: {t(`errors.${batch.error_code}`)}
            </p>
          ))}
          {batches.map((batch) => (
            <p key={batch.id}>
              #{batch.id}{" "}
              <ConfirmButton
                disabled={busy}
                label={t("hardware.removeBatch")}
                question={t("desk.remove", { id: batch.id })}
                onConfirm={() => {
                  void act(() => request("DELETE", `/api/scan-batches/${String(batch.id)}`));
                }}
              />
            </p>
          ))}
        </>
      )}
    </section>
  );
}

function MatchPage({
  page,
  busy,
  onAction,
}: {
  page: Intake["pages"][number];
  busy: boolean;
  onAction: (send: () => Promise<unknown>) => void;
}) {
  const { t } = useTranslation();
  const [examId, setExamId] = useState(page.exam_id ?? 0);
  const master = page.reason === "candidate" && page.answer_sheet_id != null;
  const [pageNumber, setPageNumber] = useState("1");
  const exams = useLoad(() => request<ExamChoice[]>("GET", "/api/exams"), []);
  const choices =
    exams.state.status === "ready" ? exams.state.data.filter((e) => e.status !== "draft") : [];
  const exam = choices.find((e) => e.id === examId);
  return (
    <article className="panel">
      <a href={`/api/intake/${String(page.id)}/image`} target="_blank" rel="noreferrer">
        {t("hardware.openPage", { page: page.page })}
      </a>
      {page.identification_note ? (
        <p className="notice pencil-suggestion">
          {t(`paper.note.${page.identification_note}`, {
            defaultValue: t("paper.note.unreadable"),
          })}
        </p>
      ) : (
        <p>{t(`hardware.reason.${page.reason}`)}</p>
      )}
      {master ? (
        <p className="muted">{t("desk.masterPage")}</p>
      ) : (
        <label className="field">
          {t("answerSheets.pageNumber")}
          <input
            type="number"
            min="1"
            max="1000"
            disabled={busy}
            value={pageNumber}
            onChange={(e) => {
              setPageNumber(e.target.value);
            }}
          />
        </label>
      )}
      {exams.state.status === "error" ? (
        <>
          <ErrorMessage error={exams.state.error} />
          <button onClick={exams.reload}>{t("desk.retry")}</button>
        </>
      ) : (
        <label className="field">
          {t("hardware.exam")}
          <select
            value={exam?.id ?? 0}
            disabled={busy || master || exams.state.status === "loading"}
            onChange={(e) => {
              setExamId(Number(e.target.value));
            }}
          >
            <option value="0">—</option>
            {choices.map((e) => (
              <option value={e.id} key={e.id}>
                {e.class_name} · {e.title}
              </option>
            ))}
          </select>
        </label>
      )}
      {exam && (
        <MatchStudent
          key={[exam.id, page.suggested_student_id, page.identification_note].join("-")}
          exam={exam}
          page={page}
          pageNumber={master ? null : Number(pageNumber)}
          busy={busy}
          onAction={onAction}
        />
      )}
      {page.reason === "reverse_check" && page.reverse_of != null && (
        <ConfirmButton
          disabled={busy}
          label={t("hardware.blankBack")}
          question={t("hardware.blankBackAsk", { page: page.page })}
          onConfirm={() => {
            onAction(() =>
              request("POST", `/api/intake/${String(page.id)}/blank`, { json: { blank: true } }),
            );
          }}
        />
      )}
      <ConfirmButton
        disabled={busy}
        label={t("hardware.discardPage")}
        question={t("desk.discard", { page: page.page, batch: page.batch_id })}
        onConfirm={() => {
          onAction(() => request("POST", `/api/intake/${String(page.id)}/discard`));
        }}
      />
    </article>
  );
}

function MatchStudent({
  exam,
  page,
  pageNumber,
  busy,
  onAction,
}: {
  exam: ExamChoice;
  page: Intake["pages"][number];
  pageNumber: number | null;
  busy: boolean;
  onAction: (send: () => Promise<unknown>) => void;
}) {
  const { t } = useTranslation();
  const [chosen, setChosen] = useState(0);
  const { state, reload } = useLoad(
    () => request<StudentChoice[]>("GET", `/api/classes/${String(exam.class_id)}/students`),
    [exam.class_id],
  );
  if (state.status === "loading") return <Loading />;
  if (state.status === "error")
    return (
      <>
        <ErrorMessage error={state.error} />
        <button onClick={reload}>{t("desk.retry")}</button>
      </>
    );
  const suggestion =
    exam.id === page.exam_id && state.data.find((s) => s.id === page.suggested_student_id);
  const student = state.data.find((s) => s.id === chosen);
  return (
    <>
      {suggestion && (
        <p>
          {t("answerSheets.verifySuggestion")}{" "}
          <strong>
            {suggestion.display_name} · {suggestion.code}
          </strong>
        </p>
      )}
      <label className="field">
        {t("hardware.student")}
        <select
          disabled={busy}
          value={chosen}
          onChange={(e) => {
            setChosen(Number(e.target.value));
          }}
        >
          <option value="0">—</option>
          {state.data.map((s) => (
            <option value={s.id} key={s.id}>
              {s.display_name ? s.display_name + " · " : ""}
              {s.code}
            </option>
          ))}
        </select>
      </label>
      <ConfirmButton
        key={String(chosen) + "-" + String(pageNumber)}
        label={t("automaticMarking.addAndRemark")}
        disabled={
          busy ||
          !student ||
          (pageNumber !== null &&
            (!Number.isInteger(pageNumber) || pageNumber < 1 || pageNumber > 1000))
        }
        question={
          pageNumber === null
            ? t("desk.verifyMaster", {
                page: page.page,
                batch: page.batch_id,
                exam: exam.title,
                student: student?.code,
              })
            : t("desk.verify", { page: pageNumber, exam: exam.title, student: student?.code })
        }
        onConfirm={() => {
          if (student)
            onAction(() =>
              request("POST", `/api/intake/${String(page.id)}/assign`, {
                json: {
                  exam_id: exam.id,
                  student_id: student.id,
                  page_number: pageNumber,
                  re_mark: true,
                },
              }),
            );
        }}
      />
    </>
  );
}
