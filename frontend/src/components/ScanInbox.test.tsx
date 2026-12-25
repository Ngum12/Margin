import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { it, expect } from "vitest";
import { fakeApi } from "../test/fakeApi";
import en from "../i18n/locales/en.json";
import { ScanInbox } from "./ScanInbox";

const page = { id: 11, page: 2, batch_id: 5, exam_id: 7, reason: "spare", suggested_student_id: 9 };
const intake = { pages: [page], batches: [], quarantine: [] };

it("distinguishes a failed intake request from an empty inbox and lets the teacher retry", async () => {
  const api = fakeApi();
  api.on("GET /api/intake", [503, { code: "server.error" }]);
  const user = userEvent.setup();
  render(<ScanInbox />);
  expect(await screen.findByText(en.desk.inboxError)).toBeVisible();
  api.on("GET /api/intake", [200, intake]);
  await user.click(screen.getByRole("button", { name: en.desk.retry }));
  expect(await screen.findByText(/1 need attention/)).toBeVisible();
});

it("requires confirmation before removing a batch even when there are no unmatched pages", async () => {
  const api = fakeApi();
  api.on("GET /api/intake", [200, { ...intake, pages: [], batches: [{ id: 5, status: "done" }] }]);
  api.on("DELETE /api/scan-batches/5", [204]);
  const user = userEvent.setup();
  render(<ScanInbox />);
  await user.click(await screen.findByText(en.desk.batches));
  await user.click(screen.getByText(en.hardware.removeBatch));
  await user.click(screen.getByText(en.common.cancel));
  expect(api.calls.some((c) => c.method === "DELETE")).toBe(false);
  await user.click(screen.getByText(en.hardware.removeBatch));
  await user.click(screen.getByText(en.common.yes));
  expect(api.calls.filter((c) => c.method === "DELETE")).toHaveLength(1);
});

it("loads one roster at a time and never assigns a suggestion without a deliberate selection", async () => {
  const api = fakeApi();
  api.on("GET /api/intake", [
    200,
    {
      ...intake,
      pages: Array.from({ length: 100 }, (_, i) => ({ ...page, id: 11 + i, page: i + 1 })),
    },
  ]);
  api.on("GET /api/exams", [
    200,
    [
      { id: 7, class_id: 3, class_name: "Form 3", title: "Test", status: "ready" },
      { id: 8, class_id: 4, class_name: "Form 4", title: "Test", status: "ready" },
    ],
  ]);
  api.on("GET /api/classes/3/students", [200, [{ id: 9, code: "ABCDEF" }]]);
  api.on("GET /api/classes/4/students", [200, [{ id: 10, code: "GHIJKL" }]]);
  api.on("POST /api/intake/11/assign", [204]);
  const user = userEvent.setup();
  render(<ScanInbox />);
  await user.click(await screen.findByText(/100 need attention/));
  expect(api.calls).toHaveLength(1);
  await user.click(screen.getByText(/Match page 1 ·/));
  const assign = await screen.findByText(en.automaticMarking.addAndRemark);
  expect(assign).toBeDisabled();
  expect(api.calls.filter((c) => c.path === "/api/exams")).toHaveLength(1);
  await user.selectOptions(screen.getByLabelText(en.hardware.student), "9");
  await user.selectOptions(screen.getByLabelText(en.hardware.exam), "8");
  await screen.findByText("GHIJKL");
  expect(screen.getByText(en.automaticMarking.addAndRemark)).toBeDisabled();
  await user.selectOptions(screen.getByLabelText(en.hardware.student), "10");
  await user.clear(screen.getByLabelText(en.answerSheets.pageNumber));
  expect(screen.getByText(en.automaticMarking.addAndRemark)).toBeDisabled();
  await user.type(screen.getByLabelText(en.answerSheets.pageNumber), "2");
  await user.click(screen.getByText(en.automaticMarking.addAndRemark));
  expect(api.calls.some((c) => c.method === "POST")).toBe(false);
  await user.click(screen.getByText(en.common.yes));
  await waitFor(() => {
    expect(api.calls.find((c) => c.method === "POST")?.body).toEqual({
      exam_id: 8,
      student_id: 10,
      page_number: 2,
      re_mark: true,
    });
  });
});

it("preserves master page routing and requires a teacher to resolve a candidate mismatch", async () => {
  const api = fakeApi();
  api.on("GET /api/intake", [
    200,
    {
      ...intake,
      pages: [
        { ...page, reason: "candidate", answer_sheet_id: 44, identification_note: "name_mismatch" },
      ],
    },
  ]);
  api.on("GET /api/exams", [
    200,
    [{ id: 7, class_id: 3, class_name: "Form 3", title: "Test", status: "ready" }],
  ]);
  api.on("GET /api/classes/3/students", [200, [{ id: 9, code: "ABCDEF", display_name: "Ada" }]]);
  api.on("POST /api/intake/11/assign", [204]);
  const user = userEvent.setup();
  render(<ScanInbox />);
  await user.click(await screen.findByText(/1 need attention/));
  await user.click(screen.getByText(/Match page 2 ·/));
  expect(await screen.findByText(en.paper.note.name_mismatch)).toBeVisible();
  expect(screen.queryByText(en.hardware.reason.candidate)).not.toBeInTheDocument();
  const assign = await screen.findByText(en.automaticMarking.addAndRemark);
  expect(screen.getByLabelText(en.hardware.exam)).toBeDisabled();
  expect(screen.queryByLabelText(en.answerSheets.pageNumber)).not.toBeInTheDocument();
  expect(assign).toBeDisabled();
  await user.selectOptions(screen.getByLabelText(en.hardware.student), "9");
  await user.click(screen.getByText(en.automaticMarking.addAndRemark));
  expect(api.calls.some((c) => c.method === "POST")).toBe(false);
  await user.click(screen.getByText(en.common.yes));
  await waitFor(() => {
    expect(api.calls.find((c) => c.method === "POST")?.body).toEqual({
      exam_id: 7,
      student_id: 9,
      page_number: null,
      re_mark: true,
    });
  });
});

it("sends the teacher's blank-back decision as the request body, only after confirmation", async () => {
  const api = fakeApi();
  api.on("GET /api/intake", [
    200,
    { ...intake, pages: [{ ...page, reason: "reverse_check", reverse_of: 10 }] },
  ]);
  api.on("GET /api/exams", [
    200,
    [{ id: 7, class_id: 3, class_name: "Form 3", title: "Test", status: "ready" }],
  ]);
  api.on("GET /api/classes/3/students", [200, [{ id: 9, code: "ABCDEF" }]]);
  api.on("POST /api/intake/11/blank", [204]);
  const user = userEvent.setup();
  render(<ScanInbox />);
  await user.click(await screen.findByText(/1 need attention/));
  await user.click(screen.getByText(/Match page 2 ·/));
  await user.click(await screen.findByText(en.hardware.blankBack));
  expect(api.calls.some((c) => c.method === "POST")).toBe(false);
  await user.click(screen.getByText(en.common.yes));
  await waitFor(() => {
    expect(api.calls.find((c) => c.method === "POST")).toMatchObject({
      path: "/api/intake/11/blank",
      body: { blank: true },
    });
  });
});
