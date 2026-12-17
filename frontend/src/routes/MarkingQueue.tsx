import { useTranslation } from "react-i18next";

import { ExamDesk } from "../exam/ExamDesk";

export default function MarkingQueue() {
  const { t } = useTranslation();
  return (
    <section>
      <header className="page-header">
        <div>
          <h1>{t("markingQueue.title")}</h1>
          <p className="page-lede">{t("markingQueue.lede")}</p>
        </div>
      </header>
      <ExamDesk queueOnly />
    </section>
  );
}
