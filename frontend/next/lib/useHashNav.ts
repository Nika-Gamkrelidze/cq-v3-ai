'use client';
import { useEffect, useRef } from 'react';

/* `/console#users`, `/usage#prices`, `/noc#history`: a tab of a page, as an address.
   =========================================================================
   The sidebar links to a tab on ANOTHER page this way (`hrefOf` in lib/nav.ts), and so can a
   bookmark or a link in a message. The page reads the fragment when it opens and whenever it
   changes, and `take` answers whether it was one of the page's own: only then is it removed
   from the address bar, so a fragment that means something else to the page (the usage
   page's `#<workspace id>`) is left for whoever owns it.

   Removed once honoured, because the page does not write the fragment back when a person
   switches tabs: left in place it would name a tab they are no longer on, and a reload would
   quietly take them back there.

   The workspace page does not use this. Its fragments are followed by links inside its own
   panels, which it intercepts itself (see `onAppClick` there). */
export function useHashNav(take: (fragment: string) => boolean): void {
  const ref = useRef(take);
  ref.current = take;
  useEffect(() => {
    const read = () => {
      const fragment = decodeURIComponent(window.location.hash.slice(1));
      if (fragment && ref.current(fragment)) {
        history.replaceState(null, '', window.location.pathname + window.location.search);
      }
    };
    read();
    window.addEventListener('hashchange', read);
    return () => window.removeEventListener('hashchange', read);
  }, []);
}
