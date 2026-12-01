'use client';
/* The pre-import scan's findings (backend/app/services/kb_scan.py).

   An upload with `check=1` that the scan stops comes back as 409 with
   `detail = {message, code: 'kb_scan_stop', scan: ScanReport}` and NOTHING stored. This dialog
   shows the findings and returns the uploader's decision:

     null              Cancel — fix the file and upload it again (nothing is imported)
     { fix, force }    re-send: `fix` drops the version-history pages the scan found; `force`
                       turns `check` off ("Import anyway"), and the document records which
                       findings were overridden (metadata.import_scan.forced).

   When the ONLY findings are fixable ones and the uploader keeps the box ticked, the re-send
   keeps `check` on — the fix resolves them, so nothing is forced. */

import { useState, type JSX } from 'react';
import { showModal } from '@/components/ui/Modal';
import { useI18n } from '@/lib/useI18n';

export interface ScanIssue {
  code: string;
  severity: 'stop' | 'note';
  message: string;
  fix: string;
  pages: number[];
  samples: string[];
  params: Record<string, unknown>;
  fixable: boolean;
}

export interface ScanReport {
  issues: ScanIssue[];
  stops: number;
  fixable: boolean;
  only_fixable: boolean;
  forced: string[];
  pages: number;
  chars: number;
  pieces: number;
}

export interface ScanDecision { fix: boolean; force: boolean }

/** The 409 body of a stopped upload, or null for any other error. */
export function scanStop(body: unknown): ScanReport | null {
  const b = body as { code?: unknown; scan?: unknown } | null;
  if (!b || b.code !== 'kb_scan_stop' || !b.scan || typeof b.scan !== 'object') return null;
  const scan = b.scan as Partial<ScanReport>;
  return Array.isArray(scan.issues) ? (scan as ScanReport) : null;
}

/** The notes worth a line after a successful import ("cleaned automatically"). */
export function cleanedNotes(report: ScanReport | undefined): boolean {
  return !!report?.issues?.some(i => i.code === 'cleaned' || i.code === 'control_removed');
}

export function askScanDecision(report: ScanReport, file: string, ai: boolean): Promise<ScanDecision | null> {
  return showModal(
    close => <ScanBody report={report} file={file} ai={ai} close={close} />,
    { maxWidth: '640px' },
  ).then(v => (v && typeof v === 'object' ? (v as ScanDecision) : null));
}

function vars(issue: ScanIssue): Record<string, string | number> {
  const out: Record<string, string | number> = { pages: issue.pages.join(', ') };
  for (const [k, v] of Object.entries(issue.params || {})) {
    out[k] = Array.isArray(v) ? v.join(', ') : typeof v === 'number' ? v : String(v ?? '');
  }
  return out;
}

function IssueItem({ issue, ai }: { issue: ScanIssue; ai: boolean }): JSX.Element {
  const { t } = useI18n();
  const key = `kb.issue.${issue.code}`;
  // A code this build has no words for (a newer backend) falls back to the server's sentence.
  const known = t(key) !== key;
  const v = vars(issue);
  const fixKey = `${key}.f`;
  const fix = known ? (t(fixKey) !== fixKey ? t(fixKey) : '') : issue.fix;
  return (
    <li style={{ marginBottom: 12 }}>
      <strong>{known ? t(key) : issue.code}</strong>
      <div>
        {known ? t(`${key}.b`, v) : issue.message}
        {known && issue.code === 'confidential' && (ai || issue.params?.ai) ? ' ' + t('kb.issue.confidential.ai') : ''}
      </div>
      {fix ? <div className="hint"><strong>{t('kb.scan.howto')}</strong> {fix}</div> : null}
      {issue.samples?.length ? (
        <div className="hint">
          {t('kb.scan.example')}{' '}
          {issue.samples.map((s, i) => <code key={i} style={{ marginRight: 6, wordBreak: 'break-all' }}>{s}</code>)}
        </div>
      ) : null}
    </li>
  );
}

function ScanBody(
  { report, file, ai, close }:
  { report: ScanReport; file: string; ai: boolean; close: (value?: unknown) => void },
): JSX.Element {
  const { t } = useI18n();
  const [fix, setFix] = useState(true);
  const stops = report.issues.filter(i => i.severity === 'stop');
  const notes = report.issues.filter(i => i.severity !== 'stop');
  const fixOnly = report.only_fixable && fix;
  return (
    <>
      <h3>{t('kb.scan.title')}</h3>
      <p>{t('kb.scan.lead', { file })}</p>
      <h4>{t('kb.scan.stop')}</h4>
      <ul style={{ paddingLeft: 18 }}>
        {stops.map(i => <IssueItem key={i.code} issue={i} ai={ai} />)}
      </ul>
      {notes.length ? (
        <>
          <h4>{t('kb.scan.notes')}</h4>
          <ul style={{ paddingLeft: 18 }}>
            {notes.map(i => <IssueItem key={i.code} issue={i} ai={ai} />)}
          </ul>
        </>
      ) : null}
      {report.fixable ? (
        <label className="inline" style={{ gap: 8 }}>
          <input type="checkbox" style={{ width: 'auto' }} checked={fix} onChange={e => setFix(e.target.checked)} />
          <span>{t('kb.scan.fixbox')}</span>
        </label>
      ) : null}
      <div className="actions">
        {/* Focus lands on Cancel: Enter on an open warning must not import the document. */}
        <button type="button" className="ghost" data-autofocus onClick={() => close(null)}>{t('kb.scan.cancel')}</button>
        <button
          type="button"
          className={fixOnly ? 'primary' : 'danger'}
          onClick={() => close({ fix: report.fixable && fix, force: !fixOnly } satisfies ScanDecision)}
        >
          {fixOnly ? t('kb.scan.fiximport') : t('kb.scan.anyway')}
        </button>
      </div>
    </>
  );
}
