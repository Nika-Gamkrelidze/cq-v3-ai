'use client';
import { useEffect, useRef } from 'react';

/* `/console#users`, `/usage#prices`, `/noc#history`: a tab of a page, as an address.
   =========================================================================
   The sidebar links to a tab on ANOTHER page this way (`hrefOf` in lib/nav.ts), and so can a
   bookmark or a link in a message. The page reads the fragment when it opens and whenever it
   changes, and `take` shows that screen if the fragment is one of the page's own. A fragment
   that means something else to the page (the usage page's `#<workspace id>`) is not a screen
   and `take` leaves it alone.

   THE FRAGMENT STAYS. It used to be removed once honoured, because nothing wrote it back when
   a person switched tabs and a stale one would have taken a reload to the wrong screen. Now
   the frame keeps the address in step with the screen (`components/Shell.tsx`, `urlSteps` in
   lib/nav.ts), so the fragment is always the screen that is showing: a reload opens it, and
   Back and Forward arrive here as `hashchange` and switch the screen without loading anything.

   The workspace page does not use this hook. It has its own listener, because links inside
   its panels point at fragments too and it intercepts those itself (see `onAppClick` there). */
export function useHashNav(take: (fragment: string) => boolean | void): void {
  const ref = useRef(take);
  ref.current = take;
  useEffect(() => {
    const read = () => {
      let fragment = window.location.hash.slice(1);
      try { fragment = decodeURIComponent(fragment); } catch { /* a mangled fragment is nobody's screen */ }
      if (fragment) ref.current(fragment);
    };
    read();
    window.addEventListener('hashchange', read);
    return () => window.removeEventListener('hashchange', read);
  }, []);
}

/* A PERSON'S MOVE, OR THE PAGE'S OWN
   The frame writes the address whenever a page's screen changes, and has to choose between a
   new history entry and rewriting the current one. A person picking a screen gets an entry,
   so Back returns to where they were. The page choosing for itself (the tab it remembered
   from last time, a switched-off tab falling back to another) must not, or Back would step
   through screens nobody chose.

   The frame cannot tell the two apart from the outside: both arrive as "the page says it is
   somewhere else now". So whoever handles the click says so first, with `userMove()`, and the
   frame asks once with `takeUserMove()` when the screen changes. The mark is good for a
   moment only: a click that changed nothing (the row already showing, a tab that needs a
   session) must not turn the page's NEXT own change into a history entry. */
let movedAt = 0;
const MOVE_FRESH_MS = 1500;

/** Call in the click handler, before the page's state is set. */
export function userMove(): void { movedAt = Date.now(); }

/** Was the change of screen now being written asked for by a person? Answers once. */
export function takeUserMove(): boolean {
  const fresh = movedAt > 0 && Date.now() - movedAt < MOVE_FRESH_MS;
  movedAt = 0;
  return fresh;
}
