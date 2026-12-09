/* Why a MEASURED rubric row has the number it has.

   The two measured rows ("Knowledge Base fact check", "Courtesy & empathy") are scored by code
   from the fact-check and the tone analyser (backend `scoring.system_scores`). The server
   stores a reason CODE beside the English rationale; the screen says it in the reader's
   language. "Not run" and "nothing to check" are different facts: a report once told a
   workspace WITH a knowledge base that it had none, when the fact-check had only not been
   chosen for those calls.

   A row without a code (an ordinary dimension, or a scorecard written before 2026-12-09)
   keeps its stored rationale. */

export interface ScoreWhy { code?: string | null; n?: number | null }

export const WHY_CODES = new Set([
  'fc_measured', 'fc_no_claims', 'fc_not_run', 'tone_measured', 'tone_no_agent', 'tone_not_run',
]);

type Translate = (key: string, vars?: Record<string, string | number>) => string;

export function scoreWhy(
  dim: { why?: ScoreWhy | null; rationale?: string | null; score?: number | null },
  t: Translate,
): string {
  const code = dim.why?.code;
  if (code && WHY_CODES.has(code)) {
    return t(`sc.why.${code}`, { n: Number(dim.why?.n ?? 0), score: Number(dim.score ?? 0) });
  }
  return (dim.rationale || '').trim();
}

/** The analyser behind the row has not run on this call (as opposed to: ran, found nothing). */
export function scoreNotRun(dim: { why?: ScoreWhy | null }): boolean {
  return dim.why?.code === 'fc_not_run' || dim.why?.code === 'tone_not_run';
}
