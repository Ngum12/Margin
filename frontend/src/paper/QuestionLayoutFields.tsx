import { useState } from "react";
import { useTranslation } from "react-i18next";

import { api } from "../api/endpoints";
import type { AnswerSpace } from "../api/types";
import { ErrorMessage, Field } from "../components/ui";
import type { QuestionLayout } from "../exam/markScheme";

const SPACES: AnswerSpace[] = ["lines", "working", "drawing", "none"];

/** Where and how much the student writes, and an optional figure: how this question is printed
 * on the question paper. Drawn answers are always marked by the teacher. */
export function QuestionLayoutFields({
  examId,
  layout,
  onChange,
}: {
  examId: number;
  layout: QuestionLayout;
  onChange: (layout: QuestionLayout) => void;
}) {
  const { t } = useTranslation();
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function upload(file: File) {
    setBusy(true);
    setError(null);
    try {
      const added = await api.addFigure(examId, file);
      onChange({ ...layout, figure: added.figure });
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="paper-layout-fields">
      <Field label={t("paper.section")} hint={t("common.optional")}>
        <input
          className="in-place"
          value={layout.section}
          maxLength={200}
          placeholder={t("paper.sectionHint")}
          onChange={(e) => {
            onChange({ ...layout, section: e.target.value });
          }}
        />
      </Field>
      <Field label={t("paper.answerSpace")}>
        <select
          value={layout.answer_space}
          onChange={(e) => {
            onChange({ ...layout, answer_space: e.target.value as AnswerSpace });
          }}
        >
          {SPACES.map((space) => (
            <option key={space} value={space}>
              {t(`paper.space.${space}`)}
            </option>
          ))}
        </select>
      </Field>
      {layout.answer_space !== "none" && (
        <Field label={t("paper.answerLines")}>
          <input
            className="input-short in-place"
            type="number"
            min={1}
            max={60}
            value={layout.answer_lines}
            onChange={(e) => {
              const lines = Math.max(1, Math.min(60, Number(e.target.value) || 1));
              onChange({ ...layout, answer_lines: lines });
            }}
          />
        </Field>
      )}
      <Field label={t("paper.figure")} hint={t("common.optional")}>
        {layout.figure ? (
          <span className="figure-chip">
            <img src={api.figureUrl(examId, layout.figure)} alt={t("paper.figureAlt")} />
            <button
              type="button"
              className="button-secondary"
              onClick={() => {
                onChange({ ...layout, figure: null });
              }}
            >
              {t("paper.removeFigure")}
            </button>
          </span>
        ) : (
          <input
            type="file"
            accept="image/png,image/jpeg"
            disabled={busy}
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) void upload(file);
            }}
          />
        )}
      </Field>
      {layout.answer_space === "drawing" && <p className="muted">{t("paper.drawingTeacher")}</p>}
      <ErrorMessage error={error} />
    </div>
  );
}
