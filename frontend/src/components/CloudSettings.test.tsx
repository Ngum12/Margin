import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import i18n from "../i18n";
import en from "../i18n/locales/en.json";
import fr from "../i18n/locales/fr.json";
import { fakeApi, type FakeApi, me } from "../test/fakeApi";
import { renderApp } from "../test/render";
import type { CloudInfo } from "./CloudSettings";

function info(over: Partial<CloudInfo> = {}): CloudInfo {
  return {
    provider: "openai",
    model: "gpt-6-luna",
    state: "not_authorised",
    key_configured: true,
    simulated: false,
    paused: false,
    price_input: 0.125,
    price_output: 0.5,
    request_ceiling: 0.006024,
    limit: 0,
    spent: 0,
    pending: 0,
    unconfirmed: 0,
    unconfirmed_requests: 0,
    remaining: 0,
    requests: 0,
    waiting_jobs: 0,
    last_problem: null,
    last_problem_at: null,
    history: [],
    ...over,
  };
}

function open(data: CloudInfo, language: "en" | "fr" = "en", role: "admin" | "teacher" = "admin") {
  const api: FakeApi = fakeApi();
  api.on("GET /api/auth/me", [200, me(role, language)]);
  api.on("GET /api/cloud", [200, data]);
  renderApp("/settings");
  return api;
}

const panel = async (title: string) =>
  within(await screen.findByRole("region", { name: title }, { timeout: 5000 }));

const sent = (api: FakeApi, method: string, path: string) =>
  api.calls.filter((c) => c.method === method && c.path === path);

beforeEach(async () => {
  await i18n.changeLanguage("en");
});

describe("AI Model & Spending", () => {
  it("shows a locked cloud and never asks for the key", async () => {
    open(info());
    const cloud = await panel(en.cloud.title);
    expect(await cloud.findByText(en.cloud.state.not_authorised)).toBeInTheDocument();
    expect(cloud.getByText(en.cloud.keyYes)).toBeInTheDocument();
    expect(cloud.getByText(en.cloud.disclaimer)).toBeInTheDocument();
    expect(cloud.getAllByRole("textbox")).toHaveLength(1); // the amount, nothing else
    expect(cloud.getByRole("button", { name: en.cloud.testFree })).toBeDisabled();
    expect(cloud.getByRole("button", { name: en.cloud.testPaid })).toBeDisabled();
  });

  it("raises the amount only after a confirmation of that exact amount", async () => {
    const api = open(info());
    const cloud = await panel(en.cloud.title);
    const user = userEvent.setup();
    const amount = await cloud.findByLabelText(new RegExp("New authorised total"));
    await user.type(amount, "5");
    const button = cloud.getByRole("button", { name: /^Authorise USD\s5\.00$/ });
    expect(button).toBeDisabled();
    const confirm = cloud.getByRole("checkbox", { name: /up to USD\s5\.00 in total/ });
    await user.click(confirm);
    expect(button).toBeEnabled();
    await user.type(amount, "0"); // 50: the earlier confirmation no longer counts
    expect(cloud.getByRole("button", { name: /^Authorise USD\s50\.00$/ })).toBeDisabled();
    await user.click(cloud.getByRole("checkbox", { name: /up to USD\s50\.00 in total/ }));
    api.on("PUT /api/cloud/budget", [200, info({ state: "ready", limit: 50, remaining: 50 })]);
    await user.click(cloud.getByRole("button", { name: /^Authorise USD\s50\.00$/ }));
    expect(await cloud.findByText(en.cloud.saved)).toBeInTheDocument();
    expect(cloud.getByText(en.cloud.state.ready)).toBeInTheDocument();
    expect(sent(api, "PUT", "/api/cloud/budget")[0]?.body).toEqual({
      limit_usd: "50.00",
      expected_usd: "0.00",
      confirm: true,
    });
  });

  it("reduces without a confirmation and explains a conflicting change", async () => {
    const api = open(info({ state: "ready", limit: 5, remaining: 5 }));
    const cloud = await panel(en.cloud.title);
    const user = userEvent.setup();
    await user.type(await cloud.findByLabelText(new RegExp("New authorised total")), "2,5");
    expect(cloud.queryByRole("checkbox", { name: /in total/ })).not.toBeInTheDocument();
    api.on("PUT /api/cloud/budget", [409, { code: "cloud.budget_changed" }]);
    await user.click(cloud.getByRole("button", { name: /^Reduce to USD\s2\.50$/ }));
    expect(await cloud.findByText(en.errors.cloud.budget_changed)).toBeInTheDocument();
  });

  it("pauses, resumes and reports waiting papers", async () => {
    const api = open(info({ state: "ready", limit: 5, remaining: 5 }));
    const cloud = await panel(en.cloud.title);
    const user = userEvent.setup();
    api.on("PUT /api/cloud/pause", [
      200,
      info({ state: "cloud_paused", paused: true, waiting_jobs: 2 }),
    ]);
    await user.click(await cloud.findByRole("button", { name: en.cloud.pause }));
    expect(await cloud.findByText(en.cloud.pausedNow)).toBeInTheDocument();
    expect(cloud.getByText(/^2 papers are waiting/)).toBeInTheDocument();
    api.on("PUT /api/cloud/pause", [200, info({ state: "ready", limit: 5 })]);
    await user.click(cloud.getByRole("button", { name: en.cloud.resume }));
    await waitFor(() => {
      expect(sent(api, "PUT", "/api/cloud/pause").map((c) => c.body)).toEqual([
        { paused: true },
        { paused: false },
      ]);
    });
  });

  it("sends a paid test only after its cost is approved, and explains a refusal", async () => {
    const api = open(info({ state: "ready", limit: 5, remaining: 5 }));
    const cloud = await panel(en.cloud.title);
    const user = userEvent.setup();
    const paid = await cloud.findByRole("button", { name: en.cloud.testPaid });
    expect(paid).toBeDisabled();
    await user.click(cloud.getByRole("checkbox", { name: /at most USD\s0\.0061/ }));
    api.on("POST /api/cloud/test", [200, { ok: false, problem: "credentials", cost: null }]);
    await user.click(paid);
    expect(await cloud.findByText(en.cloud.problem.credentials)).toBeInTheDocument();
    expect(sent(api, "POST", "/api/cloud/test")[0]?.body).toEqual({
      paid: true,
      approve_usd: "0.006024",
    });
    await waitFor(() => {
      expect(paid).toBeDisabled(); // one approval, one request
    });
  });

  it("works in French, with the history of changes", async () => {
    open(
      info({
        state: "budget_exhausted",
        limit: 5,
        spent: 4.9,
        history: [
          {
            at: "2026-12-25T10:00:00Z",
            by: "Alice",
            action: "budget_increased",
            old: { limit_usd: "0.00" },
            new: { limit_usd: "5.00" },
          },
        ],
      }),
      "fr",
    );
    const cloud = await panel(fr.cloud.title);
    expect(await cloud.findByText(fr.cloud.state.budget_exhausted)).toBeInTheDocument();
    expect(cloud.getByText(/Total autorisé augmenté de 0,00\sUSD à 5,00\sUSD/)).toBeInTheDocument();
    expect(cloud.getByRole("button", { name: fr.cloud.pause })).toBeInTheDocument();
  });

  it("is not shown to a teacher", async () => {
    const api = open(info(), "en", "teacher");
    expect(await screen.findByText(en.settings.languageHelp)).toBeInTheDocument();
    expect(screen.queryByText(en.cloud.title)).not.toBeInTheDocument();
    expect(sent(api, "GET", "/api/cloud")).toHaveLength(0);
  });

  it("has a text for every state, problem and action in both languages", () => {
    for (const locale of [en, fr]) {
      expect([...Object.keys(locale.cloud.hold), "ready"]).toEqual(Object.keys(locale.cloud.state));
      for (const group of ["state", "problem", "action", "providers"] as const)
        for (const text of Object.values(locale.cloud[group])) expect(text).not.toBe("");
    }
  });
});
