import { describe, expect, it } from "vitest";
import type { RedPen, RedPenMark } from "../api/types";
import en from "../i18n/locales/en.json";
import fr from "../i18n/locales/fr.json";
import { penReason } from "./penReason";

function mark(over: Partial<RedPenMark>): RedPenMark {
  return {
    kind: "cross",
    x: 0.3,
    y: 0.4,
    size: 0.02,
    text: "",
    width: 0,
    question_id: 1,
    point_id: 7,
    pending: false,
    ...over,
  };
}

function layout(marks: RedPenMark[], placed = true): RedPen {
  return { total: "1/3", pages: [{ page_id: 1, placed, marks, unplaced_comments: [] }] };
}

describe("penReason", () => {
  it("explains a sign beside an agreed word or phrase", () => {
    expect(penReason(layout([mark({ placement: "detail", reason: "agreed_word" })]), 7)).toBe(
      "verify.penWord",
    );
    expect(penReason(layout([mark({ placement: "detail", reason: "agreed_phrase" })]), 7)).toBe(
      "verify.penPhrase",
    );
    expect(penReason(layout([mark({ placement: "detail", reason: "consensus" })]), 7)).toBe(
      "verify.penDetail",
    );
  });

  it("explains why a sign stayed in the question margin", () => {
    const cases: [string, string][] = [
      ["no_location", "verify.penAbsent"],
      ["stale_crop", "verify.penStale"],
      ["rows_disagree", "verify.penDisagree"],
      ["reads_split_words", "verify.penDisagree"],
      ["no_clear_space", "verify.penSpace"],
      ["something_new", "verify.penMargin"],
    ];
    for (const [reason, key] of cases) {
      expect(penReason(layout([mark({ placement: "margin", reason })]), 7)).toBe(key);
    }
  });

  it("says nothing without a placed sign or a reason", () => {
    expect(penReason(null, 7)).toBeNull();
    expect(penReason(layout([mark({ placement: "detail" })]), 7)).toBeNull();
    expect(
      penReason(layout([mark({ placement: "detail", reason: "agreed_word" })], false), 7),
    ).toBeNull();
    expect(
      penReason(layout([mark({ kind: "score", placement: "detail", reason: "x" })]), 7),
    ).toBeNull();
    expect(penReason(layout([mark({ placement: "detail", reason: "agreed_word" })]), 8)).toBeNull();
  });

  it("has English and French text for every key", () => {
    const keys = [
      "penWord",
      "penPhrase",
      "penDetail",
      "penAbsent",
      "penStale",
      "penDisagree",
      "penSpace",
      "penMargin",
    ];
    for (const key of keys) {
      expect((en.verify as Record<string, string>)[key]).toBeTruthy();
      expect((fr.verify as Record<string, string>)[key]).toBeTruthy();
    }
  });
});
