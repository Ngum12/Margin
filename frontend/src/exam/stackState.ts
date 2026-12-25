// v10.2 (D02 R3): one plain headline for the paper stack, derived only from the board the
// server already sends. The most urgent state wins. Counts and holds stay as they are below it.

export const stackStates = [
  "failure",
  "action",
  "penBlocked",
  "evidence",
  "cloudHold",
  "processing",
  "virtualReturned",
  "complete",
  "empty",
] as const;
export type StackState = (typeof stackStates)[number];

// Holds that stop only the virtual pen; the marks themselves are settled.
const penReasons = new Set([
  "penLayout",
  "penChanged",
  "penCheck",
  "penSpace",
  "penComment",
  "penGuide",
]);
// Waiting for a sheet that is still expected: nothing for the teacher to do yet.
const evidenceReasons = new Set(["continuation"]);

export type StackStateInput = {
  counts: { received: number; processing: number; ready: number; failed: number };
  mode: string;
  flags: { reason: string }[];
  pen?: { state: string }[];
  guide?: { scripts: number[] };
  clarify?: { scripts: number[] }[];
  inbox: number;
  unplaced: number;
  reverse_checks?: number;
  cloud_held?: number;
};

export function stackState(board: StackStateInput): StackState {
  const c = board.counts;
  if (c.failed > 0 || board.flags.some((f) => f.reason === "failed" || f.reason === "penFailed"))
    return "failure";
  const teacher =
    board.flags.some((f) => !penReasons.has(f.reason) && !evidenceReasons.has(f.reason)) ||
    (board.guide?.scripts.length ?? 0) > 0 ||
    (board.clarify ?? []).some((g) => g.scripts.length > 0) ||
    board.inbox > 0 ||
    board.unplaced > 0 ||
    (board.reverse_checks ?? 0) > 0;
  if (teacher) return "action";
  if (board.flags.some((f) => penReasons.has(f.reason))) return "penBlocked";
  if (board.flags.some((f) => evidenceReasons.has(f.reason))) return "evidence";
  if (c.received === 0) return "empty";
  // Papers wait for an administrator (cloud amount or pause): nothing for the teacher to do.
  if ((board.cloud_held ?? 0) > 0) return "cloudHold";
  if (c.processing > 0 || c.ready < c.received) return "processing";
  if (board.mode === "f100c1") {
    const pen = board.pen ?? [];
    return pen.length >= c.ready && pen.every((p) => p.state === "done")
      ? "virtualReturned"
      : "processing";
  }
  return "complete";
}
