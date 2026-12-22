import type { RedPen } from "../api/types";

const DISAGREE = new Set([
  "single_read",
  "read_off_text",
  "read_between_words",
  "read_overlap",
  "rows_disagree",
  "reads_split_words",
  "phrase_too_long",
  "pixels_disagree",
]);

/** The translation key explaining where the virtual pen put this point's sign, if anywhere. */
export function penReason(layout: RedPen | null, pointId: number): string | null {
  const mark = layout?.pages
    .flatMap((page) => (page.placed ? page.marks : []))
    .find((m) => m.point_id === pointId && (m.kind === "tick" || m.kind === "cross"));
  if (!mark?.placement || !mark.reason) return null;
  if (mark.placement === "detail") {
    if (mark.reason === "agreed_word") return "verify.penWord";
    if (mark.reason === "agreed_phrase") return "verify.penPhrase";
    return "verify.penDetail";
  }
  if (mark.reason === "no_location") return "verify.penAbsent";
  if (mark.reason === "stale_crop") return "verify.penStale";
  if (mark.reason === "no_clear_space") return "verify.penSpace";
  if (DISAGREE.has(mark.reason)) return "verify.penDisagree";
  return "verify.penMargin";
}
