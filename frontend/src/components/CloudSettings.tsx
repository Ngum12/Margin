import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { request } from "../api/client";
import { ErrorMessage, Field, Loading } from "./ui";
import { useLoad } from "./useLoad";

export interface CloudInfo {
  provider: string;
  model: string;
  state: string;
  key_configured: boolean;
  simulated: boolean;
  paused: boolean;
  price_input: number | null;
  price_output: number | null;
  request_ceiling: number | null;
  limit: number;
  spent: number;
  pending: number;
  unconfirmed: number;
  unconfirmed_requests: number;
  remaining: number;
  requests: number;
  waiting_jobs: number;
  last_problem: string | null;
  last_problem_at: string | null;
  history: {
    at: string;
    by: string | null;
    action: string;
    old: { limit_usd?: string } | null;
    new: { limit_usd?: string } | null;
  }[];
}

interface TestResult {
  ok: boolean;
  problem: string | null;
  cost: number | null;
}

// Shown as an example only. The page never asks for the key and never receives it.
const ENV_LINES = [
  "MARGIN_AI_BACKEND=ollama",
  "MARGIN_MARKING_PROVIDER=openai",
  "MARGIN_OPENAI_API_KEY=",
  "MARGIN_OPENAI_PRICE_INPUT_USD_PER_MTOK=",
  "MARGIN_OPENAI_PRICE_OUTPUT_USD_PER_MTOK=",
].join("\n");

/** Administrators only: what cloud marking may spend, and whether it may run. */
export function CloudSettings() {
  const { t } = useTranslation();
  const { state, reload, set } = useLoad(() => request<CloudInfo>("GET", "/api/cloud"), [], 10000);
  return (
    <section className="panel" aria-labelledby="cloud-heading" id="cloud">
      <h2 id="cloud-heading">{t("cloud.title")}</h2>
      <p>{t("cloud.intro")}</p>
      {state.status === "loading" && <Loading />}
      {state.status === "error" && <ErrorMessage error={state.error} />}
      {state.status === "ready" && <CloudPanel info={state.data} set={set} reload={reload} />}
    </section>
  );
}

function CloudPanel({
  info,
  set,
  reload,
}: {
  info: CloudInfo;
  set: (info: CloudInfo) => void;
  reload: () => void;
}) {
  const { t, i18n } = useTranslation();
  const [amount, setAmount] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [testApproved, setTestApproved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [message, setMessage] = useState("");
  const usd = (value: number) =>
    new Intl.NumberFormat(i18n.language, {
      style: "currency",
      currency: "USD",
      currencyDisplay: "code",
      maximumFractionDigits: 4,
    }).format(value);
  // "At most" must never be rounded down.
  const atMost = (value: number) => usd(Math.ceil(value * 10_000 - 1e-6) / 10_000);
  const when = (value: string) =>
    new Intl.DateTimeFormat(i18n.language, { dateStyle: "medium", timeStyle: "short" }).format(
      new Date(value),
    );

  const next = /^\d{1,6}([.,]\d{1,2})?$/.test(amount.trim())
    ? Number(amount.trim().replace(",", "."))
    : null;
  // The same amount again approves a changed model or price.
  const approves = next !== null && next > 0 && next >= info.limit;
  const locked = info.state !== "ready" && info.state !== "budget_exhausted";

  async function run(action: () => Promise<string>) {
    setBusy(true);
    setError(null);
    setMessage("");
    try {
      setMessage(await action());
    } catch (e) {
      setError(e);
      reload();
    } finally {
      setBusy(false);
    }
  }

  const facts: [string, ReactNode][] = [
    ["provider", t(`cloud.providers.${info.provider}`)],
    ["model", <span className="code">{info.model}</span>],
    ["credentials", t(info.key_configured ? "cloud.keyYes" : "cloud.keyNo")],
    [
      "prices",
      info.price_input !== null && info.price_output !== null
        ? t("cloud.priceLine", {
            input: usd(info.price_input),
            output: usd(info.price_output),
          })
        : t("cloud.priceNo"),
    ],
    ["limit", usd(info.limit)],
    ["spent", usd(info.spent)],
    ...(info.pending > 0 ? [["pending", usd(info.pending)] as [string, ReactNode]] : []),
    ...(info.unconfirmed > 0
      ? [["unconfirmed", usd(info.unconfirmed)] as [string, ReactNode]]
      : []),
    ["remaining", <strong>{usd(info.remaining)}</strong>],
    ["requests", info.requests],
  ];

  return (
    <>
      <p
        role="status"
        className={
          info.state === "ready" || info.state === "off" ? "notice" : "notice notice-warning"
        }
      >
        {t(`cloud.state.${info.state}`)}
      </p>
      {info.simulated && <p className="notice notice-warning">{t("cloud.simulated")}</p>}
      {info.waiting_jobs > 0 && <p>{t("cloud.heldJobs", { count: info.waiting_jobs })}</p>}
      <dl className="facts">
        {facts.map(([key, value]) => (
          <div key={key} style={{ display: "contents" }}>
            <dt>{t(`cloud.${key}`)}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      {info.unconfirmed_requests > 0 && (
        <p className="muted small">
          {t("cloud.unconfirmedHelp", { count: info.unconfirmed_requests })}
        </p>
      )}
      {info.last_problem && (
        <p className="warning-text">
          {t("cloud.lastProblem")}
          {info.last_problem_at ? ` (${when(info.last_problem_at)})` : ""}:{" "}
          {t(`cloud.problem.${info.last_problem}`)}
        </p>
      )}
      <details open={!info.key_configured && info.provider === "openai"}>
        <summary>{t("cloud.setupTitle")}</summary>
        <ol>
          <li>{t("cloud.setup1")}</li>
          <li>
            {t("cloud.setup2")}
            <pre className="table-wrap">{ENV_LINES}</pre>
          </li>
          <li>{t("cloud.setup3")}</li>
        </ol>
      </details>

      <h3>{t("cloud.budgetTitle")}</h3>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (next === null) return;
          void run(async () => {
            set(
              await request<CloudInfo>("PUT", "/api/cloud/budget", {
                json: {
                  limit_usd: next.toFixed(2),
                  expected_usd: info.limit.toFixed(2),
                  confirm: approves && confirmed,
                },
              }),
            );
            setAmount("");
            setConfirmed(false);
            return t("cloud.saved");
          });
        }}
      >
        <Field
          label={t("cloud.newLimit")}
          hint={t("cloud.newLimitHelp", { used: usd(info.spent + info.unconfirmed) })}
        >
          <input
            inputMode="decimal"
            value={amount}
            onChange={(e) => {
              setAmount(e.target.value);
              // A confirmation is for one amount only.
              setConfirmed(false);
            }}
          />
        </Field>
        {info.request_ceiling !== null && (
          <p className="muted small">
            {t("cloud.ceiling", { amount: atMost(info.request_ceiling) })}
          </p>
        )}
        {approves && (
          <label className="checkbox">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(e) => {
                setConfirmed(e.target.checked);
              }}
            />{" "}
            {t("cloud.confirm", { amount: usd(next), model: info.model })}
          </label>
        )}
        <div className="actions">
          {" "}
          <button type="submit" disabled={busy || next === null || (approves && !confirmed)}>
            {t(next !== null && !approves ? "cloud.reduce" : "cloud.authorise", {
              amount: usd(next ?? 0),
            })}
          </button>
        </div>
      </form>
      <p className="notice">{t("cloud.disclaimer")}</p>

      <button
        type="button"
        className="button-secondary"
        disabled={busy}
        onClick={() => {
          void run(async () => {
            const result = await request<CloudInfo>("PUT", "/api/cloud/pause", {
              json: { paused: !info.paused },
            });
            set(result);
            return t(result.paused ? "cloud.pausedNow" : "cloud.resumedNow");
          });
        }}
      >
        {t(info.paused ? "cloud.resume" : "cloud.pause")}
      </button>
      <p className="muted small">{t("cloud.pauseHelp")}</p>

      <h3>{t("cloud.testTitle")}</h3>
      {locked && <p>{t("cloud.testNeedsBudget")}</p>}
      <ul className="muted small">
        <li>
          <strong>{t("cloud.testFree")}</strong>: {t("cloud.testFreeHelp")}
        </li>
        <li>
          <strong>{t("cloud.testPaid")}</strong>: {t("cloud.testPaidHelp")}
        </li>
      </ul>
      {info.request_ceiling !== null && (
        <label className="checkbox">
          <input
            type="checkbox"
            checked={testApproved}
            disabled={locked}
            onChange={(e) => {
              setTestApproved(e.target.checked);
            }}
          />{" "}
          {t("cloud.testConfirm", { amount: atMost(info.request_ceiling) })}
        </label>
      )}
      <div className="actions">
        {[false, true].map((paid) => (
          <button
            key={String(paid)}
            type="button"
            className="button-secondary"
            disabled={busy || locked || (paid && !testApproved)}
            onClick={() => {
              void run(async () => {
                const result = await request<TestResult>("POST", "/api/cloud/test", {
                  json: { paid, approve_usd: paid ? String(info.request_ceiling ?? 0) : "0" },
                });
                setTestApproved(false);
                reload();
                if (!result.ok) return t(`cloud.problem.${result.problem ?? "reply"}`);
                return (
                  t("cloud.testOk") +
                  (result.cost === null
                    ? ""
                    : " " + t("cloud.testCost", { amount: usd(result.cost) }))
                );
              });
            }}
          >
            {t(paid ? "cloud.testPaid" : "cloud.testFree")}
          </button>
        ))}
      </div>
      {message && <p role="status">{message}</p>}
      <ErrorMessage error={error} />

      <details>
        <summary>{t("cloud.historyTitle")}</summary>
        {info.history.length === 0 ? (
          <p className="muted">{t("cloud.historyEmpty")}</p>
        ) : (
          <ul className="plain-list">
            {info.history.map((item, index) => (
              <li key={`${item.at}-${String(index)}`}>
                {t(`cloud.action.${item.action}`, {
                  old: usd(Number(item.old?.limit_usd ?? 0)),
                  new: usd(Number(item.new?.limit_usd ?? 0)),
                })}{" "}
                <span className="muted">
                  {t("cloud.historyBy", {
                    name: item.by ?? t("cloud.system"),
                    date: when(item.at),
                  })}
                </span>
              </li>
            ))}
          </ul>
        )}
      </details>
    </>
  );
}

/** For any teacher: why cloud marking waits. No amounts. */
export function CloudHold({
  state,
  held = 0,
}: {
  state: string | undefined;
  held?: number | undefined;
}) {
  const { t } = useTranslation();
  const blocked = Boolean(state) && state !== "ready" && state !== "off";
  if (!blocked && held === 0) return null;
  return (
    <p role="status" className="notice notice-warning">
      {blocked && t(`cloud.hold.${state ?? ""}`)} {held > 0 && t("cloud.heldJobs", { count: held })}{" "}
      <Link to="/settings#cloud">{t("cloud.openSettings")}</Link>
    </p>
  );
}
