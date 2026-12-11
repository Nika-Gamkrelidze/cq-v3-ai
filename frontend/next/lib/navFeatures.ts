/* Named features INSIDE a screen, for the sidebar's search.

   `lib/nav.ts` lists the screens. This file lists what a person looks for by its own name and
   finds one level deeper: "Kill switch" (on Console > Bot control), "Markup" (on AI usage >
   Prices & markup), "Rules for one address" (on Console > Anonymous limits). A hit shows the
   feature's name with the screen it is on, opens that screen and scrolls to the heading.

   Two rules keep this list honest:

   - `label` is an i18n key that ALREADY EXISTS and is the visible heading or field label of the
     feature on that screen. So the three languages come for free, the name in the search is the
     name on the page, and the frame can find the place to scroll to by its text. Never add a
     key just for this list.
   - `node` is a node id of `lib/nav.ts`. A feature is offered to exactly the sessions that have
     that screen; `operator: true` narrows it to the operator (the superadmin, not signed into a
     workspace) for the few cards only the operator is shown.

   `lib/__tests__/navFeatures.test.mts` checks every row against the map and the dictionaries. */

export type NavFeature = {
  /** The screen it is on: a node id of lib/nav.ts, e.g. `console/bot`. */
  node: string;
  /** An existing i18n key: the feature's visible heading or label on that screen. */
  label: string;
  /** Only the operator is shown this feature. */
  operator?: true;
};

export const NAV_FEATURES: NavFeature[] = [
  /* ---- Workspace > Knowledge Base ---- */

  // Documents: the counts over the table (they were a screen of their own, Overview)
  { node: 'workspace/kb/documents', label: 'tkb.overview.heading' },

  // Documents: who may read a document (the bot or the team only)
  { node: 'workspace/kb/documents', label: 'vis.col' },
  { node: 'workspace/kb/documents', label: 'vis.bulk.publish' },

  // Import: the three ways in, and the sample files
  { node: 'workspace/kb/import', label: 'imp.file' },
  { node: 'workspace/kb/import', label: 'imp.paste' },
  { node: 'workspace/kb/import', label: 'imp.csv' },
  { node: 'workspace/kb/import', label: 'kb.fmt.title' },

  // Test search: the plain keyword search under the playground
  { node: 'workspace/kb/retrieval', label: 'kb.searchlabel' },

  // Maintenance: duplicates and the activity log are its cards now
  { node: 'workspace/kb/maint', label: 'kba.tab.duplicates' },
  { node: 'workspace/kb/maint', label: 'kba.tab.activity' },
  { node: 'workspace/kb/maint', label: 'kba.dup.exact' },
  { node: 'workspace/kb/maint', label: 'kba.dup.near' },

  // Ask the KB: the key is the operator's, the summary switch and the list are the workspace's
  { node: 'workspace/kb/ask', label: 'kb.access.title', operator: true },
  { node: 'workspace/kb/ask', label: 'kb.ask.summary.heading' },
  { node: 'workspace/kb/ask', label: 'kb.ask.tab' },

  // Maintenance
  { node: 'workspace/kb/maint', label: 'kba.exportcsv' },
  { node: 'workspace/kb/maint', label: 'tkb.reembed.heading' },

  /* ---- Workspace, the other tabs ---- */

  // Analyse a call: where the call comes from, then each check
  { node: 'workspace/analyze', label: 'wb.src.audio' },
  { node: 'workspace/analyze', label: 'wb.src.paste' },
  { node: 'workspace/analyze', label: 'wb.tab.factcheck' },
  { node: 'workspace/analyze', label: 'wb.tab.score' },
  { node: 'workspace/analyze', label: 'wb.tab.semantic' },
  { node: 'workspace/analyze', label: 'wb.tab.summarise' },
  { node: 'workspace/analyze', label: 'wb.tab.all' },
  { node: 'workspace/analyze', label: 'crm.tab' },

  // Bulk analysis
  { node: 'workspace/bulk', label: 'bk.new' },
  { node: 'workspace/bulk', label: 'bk.audio.title' },

  // Rubric
  { node: 'workspace/rubric', label: 'sc.import' },
  { node: 'workspace/rubric', label: 'sc.normalize' },
  { node: 'workspace/rubric', label: 'tn.sc.reset' },
  { node: 'workspace/rubric', label: 'tn.bands.heading' },

  // CRM forms
  { node: 'workspace/crm', label: 'crm.new' },
  { node: 'workspace/crm', label: 'crm.import' },
  { node: 'workspace/crm', label: 'crm.test.heading' },

  // Sentiment
  { node: 'workspace/sentiment', label: 'snt.guidance' },
  { node: 'workspace/sentiment', label: 'snt.halves' },

  // Transcription
  { node: 'workspace/transcription', label: 'tr.language' },
  { node: 'workspace/transcription', label: 'tr.diarize' },
  { node: 'workspace/transcription', label: 'tr.keyterms' },
  { node: 'workspace/transcription', label: 'tr.format' },

  // AI providers (the tab itself is the operator's)
  { node: 'workspace/ai', label: 'ai.byo.heading', operator: true },

  // Review queue
  { node: 'workspace/health', label: 'cur.heading' },

  // Bot: the engine card, its test chat and the chat model are the operator's
  { node: 'workspace/bot', label: 'eng.heading', operator: true },
  { node: 'workspace/bot', label: 'eng.try.heading', operator: true },
  { node: 'workspace/bot', label: 'bot.chatmodel', operator: true },
  { node: 'workspace/bot', label: 'bot.greeting' },
  { node: 'workspace/bot', label: 'bot.persona' },
  { node: 'workspace/bot', label: 'bot.languages' },
  { node: 'workspace/bot', label: 'bot.policy' },
  { node: 'workspace/bot', label: 'bot.scope' },
  { node: 'workspace/bot', label: 'bot.hours' },
  { node: 'workspace/bot', label: 'bot.offtopic' },
  { node: 'workspace/bot', label: 'bot.escalation' },
  { node: 'workspace/bot', label: 'bot.retrieval' },
  { node: 'workspace/bot', label: 'bot.caps' },
  { node: 'workspace/bot', label: 'bot.disclosure' },

  // History
  { node: 'workspace/history', label: 'tn.hist.rec' },
  { node: 'workspace/history', label: 'tn.hist.sum' },

  /* ---- My account ---- */

  // Analyse a call (no knowledge base, so no fact-check and no CRM form)
  { node: 'account/analyse', label: 'wb.src.audio' },
  { node: 'account/analyse', label: 'wb.src.paste' },
  { node: 'account/analyse', label: 'wb.tab.score' },
  { node: 'account/analyse', label: 'wb.tab.semantic' },
  { node: 'account/analyse', label: 'wb.tab.summarise' },
  { node: 'account/analyse', label: 'wb.tab.all' },

  // Text to speech
  { node: 'account/tts', label: 'tts.adv' },

  // Audio converter
  { node: 'account/convert', label: 'cv.format' },

  // History
  { node: 'account/history', label: 'ac.hist.recordings' },
  { node: 'account/history', label: 'ac.hist.summaries' },
  { node: 'account/history', label: 'ac.hist.tts' },
  { node: 'account/history', label: 'ac.hist.conversions' },

  // Rubric
  { node: 'account/rubric', label: 'sc.normalize' },
  { node: 'account/rubric', label: 'tn.sc.reset' },

  // Profile
  { node: 'account/profile', label: 'ac.pf.pw' },
  { node: 'account/profile', label: 'ac.pf.features' },

  /* ---- Platform > Console ---- */

  // Tenants: each row's own buttons
  { node: 'console/tenants', label: 'adm.createtenant' },
  { node: 'console/tenants', label: 'btn.apikey' },
  { node: 'console/tenants', label: 'btn.users' },
  { node: 'console/tenants', label: 'adm.openreport' },

  // Monitoring > Server load: the charts, the load table, the sampler's settings
  { node: 'noc/trends', label: 'hl.c.cpu' },
  { node: 'noc/trends', label: 'hl.c.mem' },
  { node: 'noc/trends', label: 'hl.c.net' },
  { node: 'noc/trends', label: 'hl.c.diskio' },
  { node: 'noc/trends', label: 'hl.c.ms' },
  { node: 'noc/trends', label: 'hl.tenants' },
  { node: 'noc/trends', label: 'hl.set.heading' },

  // Users: the registered tier's limits, then the accounts
  { node: 'console/users', label: 'pb.reg.heading' },
  { node: 'console/users', label: 'pb.reg.signups' },
  { node: 'console/users', label: 'adm.features' },
  { node: 'console/users', label: 'pb.users.heading' },
  { node: 'console/users', label: 'pb.act.logins' },
  { node: 'console/users', label: 'pb.act.resetpw' },

  // Anonymous limits: counts, speech, spend, then who came and the rules per address
  { node: 'console/anon', label: 'adm.maxanalyses' },
  { node: 'console/anon', label: 'adm.maxmb' },
  { node: 'console/anon', label: 'adm.maxtts' },
  { node: 'console/anon', label: 'pb.reg.maxconv' },
  { node: 'console/anon', label: 'adm.speech.heading' },
  { node: 'console/anon', label: 'adm.maxttschars' },
  { node: 'console/anon', label: 'adm.maxttsseconds' },
  { node: 'console/anon', label: 'adm.maxttscharsday' },
  { node: 'console/anon', label: 'adm.maxttsminutesday' },
  { node: 'console/anon', label: 'adm.spend.heading' },
  { node: 'console/anon', label: 'adm.maxtokens' },
  { node: 'console/anon', label: 'adm.maxusd' },
  { node: 'console/anon', label: 'adm.maxusdtotal' },
  { node: 'console/anon', label: 'adm.features' },
  { node: 'console/anon', label: 'vst.heading' },
  { node: 'console/anon', label: 'vst.rules.heading' },
  { node: 'console/anon', label: 'adm.sentiment.heading' },

  // Analysis & storage: how long audio is kept
  { node: 'console/analysis', label: 'pb.storage.heading' },
  { node: 'console/analysis', label: 'pb.storage.days' },

  // Default rubric
  { node: 'console/defrubric', label: 'sc.normalize' },

  // Default CRM form
  { node: 'console/defcrm', label: 'crm.import' },
  { node: 'console/defcrm', label: 'crm.export.json' },
  { node: 'console/defcrm', label: 'crm.export.xlsx' },
  { node: 'console/defcrm', label: 'crm.def.reset' },

  // Default bot: what every workspace inherits
  { node: 'console/defbot', label: 'bot.greeting' },
  { node: 'console/defbot', label: 'bot.policy' },
  { node: 'console/defbot', label: 'bot.hours' },
  { node: 'console/defbot', label: 'bot.offtopic' },
  { node: 'console/defbot', label: 'bot.escalation' },
  { node: 'console/defbot', label: 'bot.caps' },
  { node: 'console/defbot', label: 'bot.disclosure' },
  { node: 'console/defbot', label: 'bot.chatmodel' },

  // AI providers
  { node: 'console/ai', label: 'ai.new' },
  { node: 'console/ai', label: 'ai.test' },
  { node: 'console/ai', label: 'ai.setdefault' },

  // Analysis & storage: transcription defaults and the analysis instructions
  { node: 'console/analysis', label: 'tr.heading' },
  { node: 'console/analysis', label: 'adm.instructions' },

  // AI providers: the voices visitors may pick, and the embeddings provider
  { node: 'console/ai', label: 'adm.voicevis' },
  { node: 'console/ai', label: 'adm.embprov' },

  // Bot control: the brake, then the chat service's keys
  { node: 'console/bot', label: 'kill.heading' },
  { node: 'console/bot', label: 'kill.tenants' },
  { node: 'console/bot', label: 'cred.heading' },
  { node: 'console/bot', label: 'cred.new' },
  { node: 'console/bot', label: 'cred.check.heading' },

  /* ---- Platform > AI usage ---- */

  // Overview: money first, then the breakdowns
  { node: 'usage/overview', label: 'um.th.cost' },
  { node: 'usage/overview', label: 'um.th.billed' },
  { node: 'usage/overview', label: 'um.margin' },
  { node: 'usage/overview', label: 'um.permin' },
  { node: 'usage/overview', label: 'um.consumption' },
  { node: 'usage/overview', label: 'usage.bytenant' },
  { node: 'usage/overview', label: 'usage.bygroup' },
  { node: 'usage/overview', label: 'usage.byprovider' },
  { node: 'usage/overview', label: 'usage.bymodel' },
  { node: 'usage/overview', label: 'usage.byfeature' },
  { node: 'usage/overview', label: 'usage.byuser' },
  { node: 'usage/overview', label: 'usage.byip' },

  // All calls: one list, added up two more ways
  { node: 'usage/calls', label: 'ul.view.recording' },
  { node: 'usage/calls', label: 'ul.view.conversation' },

  // Prices & markup
  { node: 'usage/prices', label: 'um.official.open' },
  { node: 'usage/prices', label: 'um.todo.title' },
  { node: 'usage/prices', label: 'um.list.title' },
  { node: 'usage/prices', label: 'um.list.add' },
  { node: 'usage/prices', label: 'um.markup.title' },
  { node: 'usage/prices', label: 'um.markup.add' },

  /* ---- Platform > AI setup ---- */

  { node: 'aicfg', label: 'aicfg.defaults' },
  { node: 'aicfg', label: 'aicfg.assign.heading' },
  { node: 'aicfg', label: 'aicfg.override.heading' },

  /* ---- Platform > NOC ---- */

  // Live: the board's groups
  { node: 'noc/live', label: 'noc.problems' },
  { node: 'noc/live', label: 'noc.g.ai' },
  { node: 'noc/live', label: 'noc.g.network' },
  { node: 'noc/live', label: 'noc.c.rtt' },
  { node: 'noc/live', label: 'noc.g.services' },
  { node: 'noc/live', label: 'noc.g.workers' },
  { node: 'noc/live', label: 'noc.g.host' },
  { node: 'noc/live', label: 'noc.g.workload' },

  // History
  { node: 'noc/history', label: 'noch.days.title' },
  { node: 'noc/history', label: 'noch.tl.title' },
  { node: 'noc/history', label: 'noch.inc.title' },

  /* ---- Tools ---- */

  // Public app
  { node: 'home/tts', label: 'tts.adv' },
  { node: 'home/convert', label: 'cv.format' },

  // Audio editor
  { node: 'editor', label: 'ed.cut' },
  { node: 'editor', label: 'ed.trim' },
  { node: 'editor', label: 'ed.silence' },
  { node: 'editor', label: 'ed.insert' },
  { node: 'editor', label: 'ed.reverse' },
  { node: 'editor', label: 'ed.normalize' },
  { node: 'editor', label: 'ed.fadein' },
  { node: 'editor', label: 'ed.fadeout' },
  { node: 'editor', label: 'ed.g.channels' },
  { node: 'editor', label: 'ed.dl.wav' },
];
