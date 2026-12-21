import { Station } from "../components/Station";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { request } from "../api/client";
import type { Remark } from "../api/student";
import { Icon } from "../components/Icon";
import { ScanInbox } from "../components/ScanInbox";
import { useLoad } from "../components/useLoad";
import { ExamDesk } from "../exam/ExamDesk";

export default function Home() {
  const { t, i18n } = useTranslation();
  const remarks = useLoad(() => request<Remark[]>("GET", "/api/remarks"), [], 30000);
  const today = new Intl.DateTimeFormat(i18n.language, {
    weekday: "long",
    day: "numeric",
    month: "long",
  }).format(new Date());
  return (
    <section className="dashboard">
      <header className="ledger-welcome">
        <div>
          <p className="eyebrow">
            <time>{today}</time>
          </p>
          <h1>{t("home.title")}</h1>
        </div>
        <div className="ledger-actions">
          <Link viewTransition className="button button-secondary" to="/capture">
            <Icon name="upload" />
            {t("capture.title")}
          </Link>
          <Link viewTransition className="button" to="/exams/new">
            <Icon name="plus" />
            {t("home.newExam")}
          </Link>
        </div>
      </header>
      <Station />
      <nav className="ledger-tools" aria-label={t("desk.tools")}>
        <Link viewTransition to="/registers">
          <Icon name="classes" />
          {t("register.title")}
        </Link>
        <Link viewTransition to="/student-access">
          <Icon name="print" />
          {t("portal.access")}
        </Link>
        <Link viewTransition to="/remarks">
          <Icon name="pen" />
          {t("portal.remarks")}
          {remarks.state.status === "ready" && (
            <span className="badge">
              {remarks.state.data.filter((r) => r.status !== "answered").length}
            </span>
          )}
          {remarks.state.status === "error" && (
            <Icon name="alert" label={t("desk.countUnavailable")} />
          )}
        </Link>
      </nav>
      <ScanInbox />
      <ExamDesk />
    </section>
  );
}
