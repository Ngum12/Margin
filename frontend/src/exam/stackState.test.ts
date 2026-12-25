import { describe, expect, it } from "vitest";
import en from "../i18n/locales/en.json";
import fr from "../i18n/locales/fr.json";
import { type StackStateInput, stackState, stackStates } from "./stackState";

function board(over: Partial<StackStateInput> = {}): StackStateInput {
  return {
    counts: { received: 4, processing: 0, ready: 4, failed: 0 },
    mode: "review",
    flags: [],
    inbox: 0,
    unplaced: 0,
    ...over,
  };
}

describe("stackState (v10.2)", () => {
  it("names each of the dashboard states", () => {
    const cases: [StackStateInput, string][] = [
      [board({ counts: { received: 0, processing: 0, ready: 0, failed: 0 } }), "empty"],
      [board({ counts: { received: 4, processing: 2, ready: 2, failed: 0 } }), "processing"],
      [
        board({
          counts: { received: 4, processing: 0, ready: 3, failed: 0 },
          flags: [{ reason: "continuation" }],
        }),
        "evidence",
      ],
      [
        board({
          counts: { received: 4, processing: 0, ready: 3, failed: 0 },
          flags: [{ reason: "evidence" }],
        }),
        "action",
      ],
      [
        board({
          counts: { received: 4, processing: 2, ready: 2, failed: 0 },
          cloud_held: 2,
        }),
        "cloudHold",
      ],
      [board(), "complete"],
      [
        board({ mode: "f100c1", pen: [1, 2, 3, 4].map(() => ({ state: "done" })) }),
        "virtualReturned",
      ],
      [
        board({
          mode: "f100c1",
          pen: [{ state: "done" }, { state: "penSpace" }, { state: "done" }, { state: "done" }],
          flags: [{ reason: "penSpace" }],
        }),
        "penBlocked",
      ],
      [
        board({
          counts: { received: 4, processing: 0, ready: 3, failed: 1 },
          flags: [{ reason: "failed" }],
        }),
        "failure",
      ],
    ];
    for (const [input, expected] of cases) expect(stackState(input)).toBe(expected);
  });

  it("puts the most urgent state first", () => {
    const all = board({
      counts: { received: 6, processing: 1, ready: 3, failed: 1 },
      mode: "f100c1",
      flags: [{ reason: "failed" }, { reason: "zero" }, { reason: "penSpace" }],
    });
    expect(stackState(all)).toBe("failure");
    expect(
      stackState({ ...all, counts: { ...all.counts, failed: 0 }, flags: all.flags.slice(1) }),
    ).toBe("action");
    expect(
      stackState({
        ...all,
        counts: { ...all.counts, failed: 0 },
        flags: [{ reason: "penSpace" }, { reason: "continuation" }],
      }),
    ).toBe("penBlocked");
  });

  it("asks the teacher to act on pages to place, guide waits and clarifications", () => {
    expect(stackState(board({ inbox: 1 }))).toBe("action");
    expect(stackState(board({ unplaced: 2 }))).toBe("action");
    expect(stackState(board({ reverse_checks: 1 }))).toBe("action");
    expect(stackState(board({ guide: { scripts: [3] } }))).toBe("action");
    expect(stackState(board({ clarify: [{ scripts: [3, 4] }] }))).toBe("action");
    expect(stackState(board({ clarify: [{ scripts: [] }], guide: { scripts: [] } }))).toBe(
      "complete",
    );
  });

  it("never reports a virtual return while a pen plan is still queued", () => {
    const pen = [{ state: "done" }, { state: "queued" }, { state: "done" }, { state: "done" }];
    expect(stackState(board({ mode: "f100c1", pen }))).toBe("processing");
    expect(stackState(board({ mode: "f100c1", pen: pen.slice(0, 2) }))).toBe("processing");
  });

  it("has English and French wording for every state", () => {
    for (const state of stackStates) {
      const english = en.stack.state[state];
      const french = fr.stack.state[state];
      expect(english).toBeTruthy();
      expect(french).toBeTruthy();
      expect(french).not.toBe(english);
    }
    expect(Object.keys(fr.stack.state).sort()).toEqual(Object.keys(en.stack.state).sort());
    expect(en.stack.state.virtualReturned).toMatch(/Simulation only, no ink/);
    expect(fr.stack.state.virtualReturned).toMatch(/Simulation uniquement, sans encre/);
  });
});
