import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { request } from "../api/client";
import { api } from "../api/endpoints";
import { useLoad } from "./useLoad";
import { CloudHold } from "./CloudSettings";
import { Icon } from "./Icon";
import "./station.css";

type Snapshot = {
  worker: boolean;
  local: boolean;
  inbox: boolean;
  printer: boolean;
  physical_pen: false;
  queues: { exam_id: number; title: string; queued: number; done: number; held: number }[];
};

export function Station() {
  const { t } = useTranslation();
  const { state } = useLoad(() => request<Snapshot>("GET", "/api/station"), [], 15000);
  const model = useLoad(api.systemStatus, [], 45000).state;
  const info = model.status === "ready" ? model.data : null;
  const data = state.status === "ready" ? state.data : null;
  const ready =
    info?.marker_model_installed &&
    (info.direct_named || (info.model_server_reachable && info.reader_model_installed));
  const cloud = info?.ai_backend === "openai";
  const status = cloud
    ? t(ready ? "ai.cloudReady" : "ai.cloudCheck", { model: info.marker_model })
    : !data?.local
      ? t("station.mock")
      : !info
        ? t(model.status === "loading" ? "common.loading" : "station.offline")
        : t(ready ? "station.ok" : "station.check");
  return (
    <section className="station" aria-label={t("station.title")}>
      <div className="station-head">
        <div>
          <h2>
            {t("station.title")} <small>{t("station.only")}</small>
          </h2>
          {data ? (
            <div className="station-facts">
              <span data-ok={data.worker}>
                {t(data.worker ? "station.worker" : "station.stopped")}
              </span>
              <span data-ok={data.local && Boolean(ready)}>{status}</span>
              <span>{t(data.inbox ? "station.inbox" : "station.upload")}</span>
              {data.printer && <span>{t("station.printer")}</span>}
            </div>
          ) : (
            <p>{t(state.status === "loading" ? "common.loading" : "station.offline")}</p>
          )}
        </div>
        <a href="/demo">
          {t("station.demo")} <Icon name="next" size={18} />
        </a>
      </div>
      {info?.marker_shutdown_date && (
        <p role="status" className="notice notice-warning">
          {t("ai.retirement", { model: info.marker_model, date: info.marker_shutdown_date })}
        </p>
      )}
      {cloud && <CloudHold state={info.cloud_state} />}
      {cloud && (
        <p>
          {t(info.direct_named ? "ai.cloudDirect" : "ai.cloudHelp", { model: info.marker_model })}
        </p>
      )}
      {data &&
        (data.queues.length ? (
          <div className="station-jobs">
            {data.queues.map((q) => (
              <Link key={q.exam_id} to={`/exams/${String(q.exam_id)}/queue`}>
                <b>{q.title}</b>
                <span>{t("station.stats", { queued: q.queued, done: q.done, held: q.held })}</span>
                <Icon name="next" size={18} />
              </Link>
            ))}
          </div>
        ) : (
          <p>{t(data.local ? "station.guide" : "station.training")}</p>
        ))}
    </section>
  );
}
