/* Which page the speech form is on, and the one credential that differs by it.
   ==========================================================================
   Pure and tiny, so the rule has a test with its name on it
   (`lib/__tests__/sharedPanels.test.mts`): this is the line a tidy-up would "simplify". The
   whole table of what the two pages do differently is at the top of `./TtsPanel.tsx`. */

export type TtsVariant = 'public' | 'account';

/** Generating a clip carries the registered account's Bearer and nothing else, on BOTH pages
    (`scope: 'user'`): never the tab's admin or workspace token, which would promote an
    operator on the public surface (docs/MIGRATION.md, "Deliberate decisions", first bullet). */
export const GENERATE_SCOPE = 'user' as const;

/** The credential of a SYNTHESISED preview (a voice with no free sample: six characters,
    "Hello.").

    Public page: none, even for a signed-in account. Charging it to the account would file a
    row of "Hello." clips in their history for every voice they auditioned.
    Account page: the account's Bearer, like every request that page makes; it spends one of
    the account's units. */
export const previewScope = (variant: TtsVariant): 'public' | 'user' => (variant === 'account' ? 'user' : 'public');
