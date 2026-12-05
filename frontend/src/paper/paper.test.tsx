import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import type { Paper, PaperSettings } from "../api/types";
import en from "../i18n/locales/en.json";
import { fakeApi } from "../test/fakeApi";
import { NotationTextarea } from "./NotationTextarea";
import { QuestionPaper } from "./QuestionPaper";

const SETTINGS: PaperSettings = {
  mode: "master",
  heading: "",
  instructions: "",
  duration_minutes: null,
  show_marks: true,
  continuation_sheets: 2,
};

function paper(patch: Partial<Paper> = {}): Paper {
  return {
    settings: SETTINGS,
    pages: 2,
    issued: false,
    issued_mode: null,
    editable: true,
    boxes: 0,
    ...patch,
  };
}

function Notation() {
  const [value, setValue] = useState("H2O");
  return <NotationTextarea value={value} onChange={setValue} label="Question" />;
}

describe("notation field", () => {
  it("inserts a symbol at the caret", async () => {
    const user = userEvent.setup();
    render(<Notation />);
    const area = screen.getByLabelText("Question");
    await user.click(area);
    await user.click(screen.getByRole("button", { name: en.paper.symbols.arrow }));
    expect(area).toHaveValue("H2O->");
  });
});

describe("question paper", () => {
  it("previews pages and issues the paper", async () => {
    const api = fakeApi();
    api.on("GET /api/exams/7/paper", [200, paper()]);
    api.on("GET /api/exams/7/paper/preview", [
      200,
      { version: "abc", pages: ["/p/1.png", "/p/2.png"] },
    ]);
    api.on("POST /api/exams/7/paper/issue", [200, paper({ issued: true, issued_mode: "master" })]);
    api.on("GET /api/exams/7/paper/matching", [200, { matched: 3, need_you: 1 }]);
    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <QuestionPaper examId={7} status="ready" />
      </MemoryRouter>,
    );

    expect(await screen.findByAltText("Page 2")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: en.paper.issue }));
    expect(
      await screen.findByText("3 pages placed by candidate number, 1 need you.", { exact: false }),
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(api.calls.some((c) => c.path === "/api/exams/7/paper/issue")).toBe(true);
    });
  });

  it("asks for a ready exam before issuing", async () => {
    const api = fakeApi();
    api.on("GET /api/exams/7/paper", [200, paper()]);
    api.on("GET /api/exams/7/paper/preview", [200, { version: "abc", pages: [] }]);
    render(
      <MemoryRouter>
        <QuestionPaper examId={7} status="draft" />
      </MemoryRouter>,
    );
    expect(await screen.findByText(en.paper.issueNeedsReady, { exact: false })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: en.paper.issue })).toBeDisabled();
  });
});
