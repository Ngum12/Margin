import { useState } from "react";
import type { SubmitEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link, Navigate, useLocation, useNavigate } from "react-router";

import { useAuth } from "../auth/useAuth";
import { Brand } from "../components/Brand";
import { Icon } from "../components/Icon";
import { ErrorMessage, Field } from "../components/ui";

export default function SignIn() {
  const { t } = useTranslation();
  const { state, signIn } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const from = (location.state as { from?: string } | null)?.from ?? "/";
  if (state.status === "signed_in") return <Navigate to={from} replace />;

  async function submit(event: SubmitEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await signIn(username, password);
      void navigate(from, { replace: true });
    } catch (err) {
      setError(err);
      setPassword("");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="signin-desk">
      <article className="cover-sheet">
        <header className="cover-head">
          <Brand />
          <p className="cover-kind">{t("studio.staffSignIn")}</p>
        </header>
        <div className="cover-body">
          <section className="cover-margin" aria-labelledby="how-title">
            <p className="cover-tagline">{t("studio.tagline")}</p>
            <h2 id="how-title" className="cover-how">
              {t("studio.howTitle")}
            </h2>
            <ol className="cover-steps">
              <li>
                <span className="cover-step-mark" aria-hidden="true">
                  <Icon name="upload" size={18} />
                </span>
                <span>{t("studio.step1")}</span>
              </li>
              <li>
                <span className="cover-step-mark pencil-mark" aria-hidden="true">
                  2/3
                </span>
                <span>{t("studio.step2")}</span>
              </li>
              <li>
                <span className="cover-step-mark pen-mark" aria-hidden="true">
                  3/3
                </span>
                <span>{t("studio.step3")}</span>
              </li>
            </ol>
            <dl className="cover-key">
              <div>
                <dt className="pencil-mark">2/3</dt>
                <dd>{t("studio.pencilLabel")}</dd>
              </div>
              <div>
                <dt className="pen-mark">3/3</dt>
                <dd>{t("studio.inkLabel")}</dd>
              </div>
            </dl>
          </section>
          <section className="cover-form" aria-labelledby="signin-title">
            <h1 id="signin-title">{t("signIn.title")}</h1>
            <p className="signin-intro">{t("signIn.intro")}</p>
            <form onSubmit={(e) => void submit(e)} className="form">
              <Field label={t("signIn.username")}>
                <input
                  name="username"
                  autoComplete="username"
                  autoCapitalize="none"
                  required
                  value={username}
                  onChange={(e) => {
                    setUsername(e.target.value);
                  }}
                />
              </Field>
              <Field label={t("signIn.password")}>
                <input
                  name="password"
                  type="password"
                  autoComplete="current-password"
                  required
                  value={password}
                  onChange={(e) => {
                    setPassword(e.target.value);
                  }}
                />
              </Field>
              <ErrorMessage error={error} />
              <button type="submit" disabled={busy}>
                {busy ? t("signIn.submitting") : t("signIn.submit")}
                <Icon name="next" size={20} />
              </button>
            </form>
            <a className="student-entry" href="/demo">
              {t("station.demo")} <Icon name="next" />
            </a>
            <p className="signin-help">{t("studio.accessHelp")}</p>
            <Link to="/student" className="student-entry">
              {t("portal.signin")}
            </Link>
          </section>
        </div>
        <footer className="cover-foot">
          <Icon name="school" size={16} />
          <span>
            <strong>{t("studio.localTitle")}</strong> {t("studio.localDescription")}
          </span>
        </footer>
      </article>
    </div>
  );
}
