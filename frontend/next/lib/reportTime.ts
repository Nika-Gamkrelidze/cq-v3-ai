/* Times in the embedded call report are Tbilisi time, whatever the browser's clock says.

   The report's call dates come from the server already in Tbilisi time ("…T10:15:00+04:00"),
   but the intake and settings rows (routers/reports.py → services/intake.py) arrive in UTC
   ("…T21:30:00+00:00"). Cutting the text, as the widget first did, showed GPI's 01:30 nightly
   send as "21:30" of the day before. A time with an offset is converted; one without is shown
   as written. */

const TBILISI = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Tbilisi', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});

/** "2026-12-08T21:30:00+00:00" → "2026-12-09 01:30"; "2026-12-07T10:15:00" → "2026-12-07 10:15". */
export function when(iso: string | null | undefined): string {
  const v = (iso || '').trim();
  if (/(?:Z|[+-]\d\d:?\d\d)$/.test(v)) {
    const d = new Date(v);
    if (!Number.isNaN(d.getTime())) {
      const p = Object.fromEntries(TBILISI.formatToParts(d).map(x => [x.type, x.value]));
      return `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}`;
    }
  }
  return v.slice(0, 16).replace('T', ' ');
}
