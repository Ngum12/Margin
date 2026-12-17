# Design: the exercise book

Margin looks like the thing it works on: a teacher's marking desk and a pupil's exercise
book. The identity is not decoration; each element tells the teacher what Margin does.
Decision D-076 replaces the editorial studio of D-067.

## Three rules

1. **The margin holds the navigation.** On large screens the navigation sits in a left
   margin column, divided from the work by the red double margin line of an exercise book.
   On narrow screens the margin folds to the top of the page.
2. **Pencil is the AI; ink is the teacher.** Everything the AI proposed and nobody has
   decided yet is graphite pencil (`--pencil`): proposed red-pen marks on the page, the
   AI's proposal in the checklist, the "AI marked" counts and stage. Marks a teacher has
   decided are the red pen; scripts a teacher confirmed are confirmed green. A teacher
   reads the state of a script from its colour alone, and the words always say it too.
3. **Paper is ruled.** Blue hairline rules (`--rule`), white sheets on a pale desk, small
   square corners, tabular numbers. No gradients, glows or floating cards.

## Visual system

- **Palette** (`frontend/src/styles/tokens.css`): blue-black ink `--ink`, white sheet
  `--surface` on a pale desk `--paper`, blue rules, ballpoint-blue links, graphite pencil,
  buff `--accent` for exam folders, marking red, confirmed green. Problems keep their own
  danger and warning colours, never the marking red.
- **Meaning:** marking red only for marks, annotations and margin lines. Confirmed green
  only for teacher confirmation. Pencil only for undecided AI output.
- **Typography:** one bundled family, Atkinson Hyperlegible Next, at many weights; heavy
  weights for titles, tabular figures for every number. Its slashed zero is kept on purpose:
  a mark of 0 is never mistaken for the letter O. Caveat is the hand: red pen and pencil
  marks only. No remote fonts or assets.
- **Contrast:** `src/styles/tokens.test.ts` checks text/background pairs at 4.5:1 and control
  borders/focus at 3:1. Colour always has a word, icon, border or position alongside it.
- **Brand:** the mark is a ruled sheet with a red margin line and a tick in the margin
  (`src/components/Brand.tsx`), set beside the word "Margin".

## Sign-in: the cover sheet

The sign-in page is a single exam cover sheet on the desk. Its left half is the sheet's
margin and explains the product in three lines: scan the pile, Margin pencils in a mark,
you confirm in ink. A key shows the pencil "2/3" and the circled red "3/3". The right half
is the form. The footer states where the data lives. On phones the form comes first.
There is no animation beyond the sheet settling once when it appears.

## Workspace and dashboard

- The margin column holds the wordmark, Exams, Marking queue, administrator-only Classes and
  Settings, and the school name at its foot. A slim context bar on the sheet holds
  breadcrumbs, language, identity and sign-out; it gains a shadow when the page scrolls.
- The dashboard heading is the date and "Today's marking", ruled off in ink like a page
  heading. Secondary tools are one line of text links beneath it.
- A single searchable exam collection serves both the home screen and the global queue.
  Filters count exams. A mixed class can appear in multiple filters. Individual rows
  count received scripts, so the register still needs checking before release.
- Each row includes a next action and a tally strip with confirmed work in green ink,
  proposals in hatched graphite and waiting work in paper. Text gives the same counts.
  The wide ledger keeps its red margin after the title. Small screens stack the details.
- Once pages have been checked and review can start, the queue puts scripts first.
  Candidate-number discrepancies remain visible in the scan inbox. Teachers choose and
  confirm a student before manually placing a page.
- The dashboard and collection use `styles/desk.css`. The shell, paper builder, marking
  workflow and student portal use `styles/studio.css` and the shared layout rules.

## Platform features (no libraries)

Native browser features only, all supported by the school's Edge: container queries
(dashboard stages), `:has()`, `color-mix()`, `text-wrap: balance | pretty`,
`field-sizing: content` (text areas), `@starting-style` (the cover sheet's entrance),
scroll-driven animation (context bar shadow) and view transitions on navigation links
(react-router `viewTransition`). Reduced-motion preferences turn all motion off.

## The marking desk (review)

- **Top bar:** the student's name, the script's position ("Script 3 of 28"), the
  total so far, the points decided, previous/next, the shortcuts, "Re-run AI marking" and
  "Confirm marks".
- **Left (about 60 %): the page.** The scan is shown large on a plain surface, with zoom, pan and
  rotation. A thin marking-red margin line runs down its left edge. The selected point's evidence
  lines appear as rule-blue bands, positioned from the red-pen layout. The AI's proposed marks are
  written in pencil (graphite Caveat) until the teacher decides them; decided marks are red.
- **Right (about 40 %): the checklist** for the current question. Each point shows:
  - ✓, ✗ or a fraction;
  - the AI's proposal, its reason (category and confidence) and the evidence line numbers
    ("Lines 3–4, page 2");
  - the marks as one-click buttons, plus the category.

  Below the checklist are the comment and the numbered transcription, with the evidence lines
  shaded.
- **Keyboard** (`src/review/keyboard.ts`; `?` lists every key):

  | Key | Action |
  |---|---|
  | J / K | Next / previous script |
  | ← / → | Previous / next question |
  | ↑ / ↓ | Previous / next point |
  | 0–9 | Set the focused point's mark |
  | E | Show or hide the evidence |
  | Enter | Confirm marks (a focused button or link is pressed instead) |
  | T | Edit the transcription |
  | D, A, Shift+A, C, M | Next deduction, accept, accept all, category, comment |
  | [ ], + − F, R / Shift+R | Pages, zoom, rotate |

## Question papers

- The paper builder puts settings beside the real printed pages, rendered from the same PDF
  that is printed, never an HTML imitation.
- Pencil means a model suggestion here too: candidate-number matches waiting in the tray and
  "Assign to ..." buttons are pencil until the teacher confirms.
- Printed papers stay plain black on white for photocopiers: QR codes in two corners, digit
  boxes for the candidate number, a name line and a "do not write here" strip.
- The student portal shows the candidate number large and in monospace, with an optional
  "I've copied my number" reminder.

## Copy

- Plain words and active verbs.
- An action keeps the same name throughout: the button "Confirm marks" leads to "Marks
  confirmed."
- Errors say what happened and how to fix it.
- Empty states tell the teacher the next step.
- French runs about 20 % longer; every screen is checked in French at 1024 px.

## Quality floor

- Visible keyboard focus on everything: a 2 px focus ring, with a lighter ring on the rail.
- A skip link to the main content.
- Screen-reader labels on icon-only buttons.
- Colour is never the only signal.
- A print style for results.
- No UI or animation libraries; images are lazy-loaded.
- Icons: 34 Lucide icons copied as path data into `src/components/icons.ts` (ISC; icons derived
  from Feather are MIT), used sparingly.
