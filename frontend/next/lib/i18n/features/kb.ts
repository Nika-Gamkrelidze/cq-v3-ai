/* The knowledge base — importing it, browsing it, and sharing it with the bot.

   Five prefixes, one vocabulary, because they are five views of the same objects and the
   words have to agree across them:
     kb.*    the import surface (file / paste / CSV) and its progress
     tkb.*   the tenant-facing document list
     kba.*   the operator's KB console — stats, chunk editing, duplicates, the retrieval
             playground — which since the act-as-tenant work lives inside `tenant.html`
             rather than in a console of its own
     vis.*   the per-document 'share with the bot' state; `internal` is the default and the
             public bot reads ONLY documents flipped to public, so these labels are the whole
             UI for a safety property
     bulk.*  the results line for a bulk action over selected documents
     imp.*   the three import method names

   `kb.nomatch` and `kba.edit` are already read by `admin.html` as well as `tenant.html`,
   which is the argument against splitting this per page. */

import type { Dict } from '../index';

export const en: Dict = {
  'kb.import': 'Import knowledge',

  'imp.file': 'Upload file',
  'imp.paste': 'Paste text',
  'imp.csv': 'CSV (Q&A / key-value)',

  'kb.filelabel': 'Files (PDF / DOCX / XLSX / CSV / TXT / MD — several at once is fine)',
  'kb.csvlabel': 'CSV file (first row = header)',
  'kb.searchlabel': 'Search knowledge base',
  'kb.search_ph': 'Ask a question…',
  'kb.documents': 'Documents',
  'kb.none': 'No documents yet. Import some knowledge above.',
  'kb.processing': 'processing…',
  'kb.nomatch': 'No matches.',

  'kba.title': 'Knowledge Base Management',
  'kba.tenant': 'Tenant',
  'kba.selecttenant': 'Select a tenant to manage its knowledge base.',

  'kba.tab.overview': 'Overview',
  'kba.tab.documents': 'Documents',
  'kba.tab.import': 'Import',
  'kba.tab.playground': 'Playground',
  'kba.tab.duplicates': 'Duplicates',
  'kba.tab.activity': 'Activity',

  'kba.stat.documents': 'Documents',
  'kba.stat.chunks': 'Chunks',
  'kba.stat.coverage': 'Embedding coverage',
  'kba.stat.failed': 'Failed imports',
  'kba.stat.tokens': 'Approx. tokens',
  'kba.stat.lastupd': 'Last updated',
  'kba.stat.inprogress': 'In progress',

  'kba.params': 'Active configuration',
  'kba.export': 'Export',
  'kba.exportcsv': 'Export CSV',
  'kba.reembedall': 'Rebuild search index',
  'kba.refresh': 'Refresh',

  'kba.f.status': 'Status',
  'kba.f.type': 'Type',
  'kba.f.tag': 'Tag',
  'kba.f.search': 'Search title/content',
  'kba.f.all': 'All',

  'kba.selected': 'selected',

  'kba.bulk.delete': 'Delete',
  'kba.bulk.reembed': 'Rebuild search',
  'kba.bulk.retag': 'Retag',

  'kba.selectall': 'Select all',
  'kba.edit': 'Edit',
  'kba.chunks': 'Chunks',
  'kba.reembed': 'Re-embed',
  'kba.delete': 'Delete',
  'kba.save': 'Save',
  'kba.nodocs': 'No documents. Import some below.',

  'kba.doc.title': 'Title',
  'kba.doc.type': 'Category',
  'kba.doc.tags': 'Tags',
  'kba.doc.meta': 'Metadata (JSON, optional)',
  'kba.doc.content': 'Content (editing re-chunks & re-embeds)',

  'kba.pg.query': 'Query (any language)',
  'kba.pg.topk': 'Results to return',
  'kba.pg.threshold': 'Minimum match score (0–1)',
  'kba.pg.run': 'Run retrieval',
  'kba.pg.method': 'method',
  'kba.pg.nohits': 'No chunks retrieved.',

  'kba.dup.exact': 'Exact duplicates',
  'kba.dup.near': 'Near-duplicates',
  'kba.dup.none': 'No duplicates found.',
  'kba.dup.sim': 'similarity',

  'kba.act.none': 'No activity yet.',

  'kba.chunk.edit': 'Edit chunk',
  'kba.chunk.delete': 'Delete chunk',

  'kba.warn.mismatch': 'Embedding dimension mismatch — re-embed required',

  'kba.tab.scoring': 'Scoring',

  'vis.col': 'Visibility',
  'vis.all': 'All',
  'vis.public': 'Shared with bot',
  'vis.internal': 'Internal',
  'vis.publish': 'Share with bot',
  'vis.unpublish': 'Stop sharing',

  'vis.bulk.publish': 'Share selected with bot',
  'vis.bulk.unpublish': 'Stop sharing selected',

  'vis.stat.public': 'Shared with bot',

  'vis.confirm.publish': 'Share {n} document(s) with your bot? The bot may quote shared documents word for word to your customers. Nothing is made public on the internet — your data stays inside your workspace.',
  'vis.confirm.unpublish': 'Stop sharing {n} document(s)? The bot will no longer use them.',
  'vis.confirm.publish.one': 'Share “{title}” with your bot? The bot may quote it word for word to your customers. Nothing is made public on the internet.',
  'vis.confirm.unpublish.one': 'Stop sharing “{title}”? The bot will no longer use it.',

  'vis.done.publish': 'Shared with bot',
  'vis.done.unpublish': 'Sharing stopped',

  'tkb.tab.maint': 'Maintenance',

  'tkb.overview.heading': 'Knowledge base health',

  'tkb.params.hint': 'The settings retrieval actually runs with. If the configured dimension and the stored column disagree, new embeddings are failing and search has quietly stopped working.',
  'tkb.params.columndim': 'Dimension (stored)',
  'tkb.params.chunk': 'Chunk size / overlap',
  'tkb.params.threshold': 'Retrieval threshold',
  'tkb.params.topk': 'Default top-k',
  'tkb.params.metric': 'Distance metric',
  'tkb.params.index': 'Index type',
  'tkb.params.noembed': 'Chunks without an embedding',

  'tkb.loadfail': 'Could not load the knowledge base.',

  'tkb.th.source': 'Source',

  'tkb.docs.none': 'No documents here yet — add some under Import.',

  'tkb.del.confirm': 'Delete “{title}”? Its chunks disappear from every answer immediately, and this cannot be undone.',

  'tkb.bulk.delete.confirm': 'Delete {n} document(s)? Their chunks disappear from every answer immediately, and this cannot be undone.',
  'tkb.bulk.reembed.confirm': 'Re-embed {n} document(s) now? This runs immediately and briefly competes with live search.',

  'tkb.edit.warn': 'Saving new text re-chunks and re-embeds this document. Retrieval switches to the new text as soon as that finishes; if it fails the document is marked with an error rather than left half-updated.',

  'tkb.badjson': 'Metadata must be valid JSON.',

  'tkb.reembed.done': 'Search rebuilt for {n} chunks',

  'tkb.chunks.pick': 'Document',
  'tkb.chunks.none': 'This document has no chunks yet.',
  'tkb.chunks.pickone': 'Choose a document to see its chunks.',
  'tkb.chunks.hint': 'Chunks — not documents — are what retrieval matches against. Editing one re-embeds that chunk on the spot; deleting one removes it from every answer.',

  'tkb.chunk.noembed': 'no embedding',
  'tkb.chunk.del.confirm': 'Delete this chunk? It disappears from every answer immediately.',
  'tkb.chunk.edit.hint': 'Saving re-embeds this chunk immediately. The rest of the document is untouched.',

  'tkb.pg.heading': 'Test what search finds',

  'tkb.dup.identical': 'documents with identical content',
  'tkb.dup.keep': 'keeping',
  'tkb.dup.skipped': 'Near-duplicate scan skipped — this knowledge base has too many chunks to compare every pair.',

  'tkb.act.filter': 'Action',
  'tkb.act.filter.ph': 'import, edit, delete, reembed…',
  'tkb.act.method': 'Method',
  'tkb.act.detail': 'Detail',
  'tkb.act.actor': 'Who',

  'tkb.exp.hint': 'Downloads every document in this knowledge base, including the internal ones. The export itself is recorded in the activity log.',

  'tkb.reembed.heading': 'Rebuild the search index',
  'tkb.reembed.desc': 'Rebuilds the search data for every chunk — needed after the embedding model or its dimension changes. Runs in the background worker at a limited rate, so a large knowledge base can take a while; search keeps working the whole time. Only one rebuild runs at a time.',
  'tkb.reembed.start': 'Queue rebuild',
  'tkb.reembed.confirm': 'Queue a full search-index rebuild? It runs in the background and can take a while. A new one cannot start until it finishes.',
  'tkb.reembed.queued': 'Search rebuild queued',
  'tkb.reembed.busy': 'A rebuild is already queued or running.',
  'tkb.reembed.none': 'No rebuild has run yet.',
  'tkb.reembed.progress': '{done} of {total} documents',
  'tkb.reembed.failed': '{n} failed',
  'tkb.reembed.state.queued': 'Queued',
  'tkb.reembed.state.running': 'Running',
  'tkb.reembed.state.done': 'Finished',
  'tkb.reembed.state.error': 'Failed',
  'tkb.reembed.state.cancelled': 'Cancelled',

  'bulk.done.delete': 'Deleted {n} documents',
  'bulk.done.reembed': 'Rebuilding search for {n} documents',
  'bulk.done.retag': 'Updated tags on {n} documents',
  'bulk.done.publish': 'Shared {n} documents with the bot',
  'bulk.done.unpublish': 'Stopped sharing {n} documents',

  'kb.csvhint': 'First row must be column headers. A two-column file is imported as question & answer (or key & value) pairs; files with more columns are imported one entry per row.',
  'kb.needfile': 'Choose a file first.',

  'kba.notenants': 'No organizations yet — create one in the Console.',

  'kb.restr': 'My file does not follow the template — restructure it with AI',
  'kb.restr.done': 'AI restructuring finished — the document is ready.',
  'kb.restr.fail': 'AI restructuring failed.',

  'kb.files.progress': 'Importing file {done} of {total}…',
  'kb.files.done': '{n} file(s) imported.',
  'kb.files.failed': 'Failed:',

  'kb.restr.hint': 'During import, Claude reads the document and rewrites it as clean, self-contained entries — every amount, term and number is kept exactly as written. The import takes a little longer.',
  'kb.ask.tab': 'Unanswered questions',
  'kb.ask.lead': 'Questions operators asked with Ask the KB in the last {days} days that the knowledge base could not answer, where documents disagreed, or that got a 👎. Add the missing answers to the knowledge base.',
  'kb.ask.stats': '{total} questions asked · {answered} answered · {downvoted} voted down',
  'kb.ask.empty': 'No unanswered questions in this period.',
  'kb.ask.col.question': 'Question',
  'kb.ask.col.asked': 'Asked',
  'kb.ask.col.why': 'Why',
  'kb.ask.col.last': 'Last asked',
  'kb.ask.why.not_found': 'not found ×{n}',
  'kb.ask.why.conflict': 'documents disagree ×{n}',
  'kb.ask.why.down': '👎 ×{n}',
  'kb.ask.why.other': 'answer cut off or failed',
  'kb.ask.add': 'Add to KB',
  'kb.scan.title': 'Check before importing',
  'kb.scan.lead': 'We checked “{file}” and found problems that could mislead the knowledge base. Nothing has been imported yet.',
  'kb.scan.stop': 'Needs your decision',
  'kb.scan.notes': 'Fixed automatically / for your information',
  'kb.scan.pages': 'Pages: {pages}',
  'kb.scan.howto': 'How to fix:',
  'kb.scan.example': 'Example:',
  'kb.scan.fixbox': 'Remove these pages automatically',
  'kb.scan.cancel': 'Cancel — I will fix the file',
  'kb.scan.anyway': 'Import anyway',
  'kb.scan.fiximport': 'Remove and import',
  'kb.scan.skipped': '{file} — not imported (cancelled)',
  'kb.scan.cleaned': '{file}: cleaned automatically.',
  'kb.issue.scanned_pages': 'Pages without text',
  'kb.issue.scanned_pages.b': 'Pages {pages} are images. Their content will be missing from the knowledge base.',
  'kb.issue.scanned_pages.f': 'Run text recognition (OCR) or save the file as a text PDF, then upload it again.',
  'kb.issue.garbled_text': 'Unreadable characters',
  'kb.issue.garbled_text.b': '{count} characters could not be read (broken font). Parts of the text will be nonsense.',
  'kb.issue.garbled_text.f': 'Save or export the file again from the original document, then upload it.',
  'kb.issue.legacy_font': 'Old Georgian font',
  'kb.issue.legacy_font.b': 'The file uses {fonts}. Its Georgian text is stored as Latin letters and would import as gibberish.',
  'kb.issue.legacy_font.f': 'Change the font to a Unicode font (for example Sylfaen) and export the file again.',
  'kb.issue.control_pages': 'Version-history or approval pages',
  'kb.issue.control_pages.b': 'Pages {pages} hold employee names, dates and signatures, not answers. They would come up in searches.',
  'kb.issue.control_pages.f': 'Remove those pages, or tick the box below to remove them automatically.',
  'kb.issue.confidential': 'Marked confidential',
  'kb.issue.confidential.b': 'The document says it is confidential. It will be imported as internal: staff and operator drafts can use it. Never share it with the public bot.',
  'kb.issue.confidential.ai': 'AI restructuring will send its text to the AI provider.',
  'kb.issue.confidential.f': 'If that is fine, import anyway. Otherwise upload a version without internal details.',
  'kb.issue.personal_data': 'Personal data',
  'kb.issue.personal_data.b': 'Found {ids} personal ID number(s), {cards} card number(s) and {ibans} IBAN(s). Everyone who searches the knowledge base would see them.',
  'kb.issue.personal_data.f': 'Remove customers’ numbers and upload the file again. A company’s own payment account is fine: import anyway.',
  'kb.issue.duplicate': 'Already imported',
  'kb.issue.duplicate.b': 'The same text is already in the knowledge base as “{title}”.',
  'kb.issue.duplicate.f': 'Update or delete the existing document instead of importing a copy.',
  'kb.issue.cleaned': 'Cleaned automatically',
  'kb.issue.cleaned.b': 'Removed {lines} repeated header, footer or page-number lines and joined {joined} sentences that were cut at a page end.',
  'kb.issue.control_removed': 'Pages removed',
  'kb.issue.control_removed.b': 'Removed the version-history and approval pages: {pages}.',
  'kb.issue.internal_refs': 'Internal file paths',
  'kb.issue.internal_refs.b': '{count} internal file path(s) found. Fine for staff; do not share this document with the bot.',
  'kb.issue.short': 'Very little text',
  'kb.issue.short.b': 'The document has only {chars} characters of text.',

  'kb.fmt.title': 'Sample files — one for every format',
  'kb.fmt.lead': 'The same content in each format. Every sample imports as it is, without the AI option, so you can see the pattern we cut by: a file becomes pieces of about 1,000 characters, split at blank lines in TXT and MD, at line breaks in PDF, DOCX and Excel, and one entry per row in CSV. A short file is only one or two pieces.',
  'kb.fmt.pdf': 'A text PDF, not a scan. It is read line by line, so start every paragraph with what it is about.',
  'kb.fmt.docx': 'Paragraphs and tables in order; a table row becomes “cell | cell”. Start every paragraph with its topic.',
  'kb.fmt.xlsx': 'Every sheet, row by row, as “cell | cell”; the sheet name is kept when there are several. Repeat the subject in each row (the plan name in every plan row) and avoid merged cells.',
  'kb.fmt.txt': 'A blank line ends a topic. Put a heading directly above its text, with no blank line between them.',
  'kb.fmt.md': 'Like TXT: a blank line ends a topic; keep each “## heading” directly above its text.',
  'kb.fmt.csv': 'First row = column headers. Every other row becomes one entry, one “header: value” line per column. Best for questions and answers.',
  'kb.fmt.csv2': 'More than two columns work the same way: one entry per row, so each row must make sense on its own.',
  'kb.fmt.get': 'Download',
  'kb.fmt.csv2.label': 'CSV (table)',
  'kb.fmt.ru': 'The samples are in English and Georgian; Russian text imports exactly the same way.',
};

export const ka: Dict = {
  'kb.import': 'ცოდნის იმპორტი',

  'imp.file': 'ფაილის ატვირთვა',
  'imp.paste': 'ტექსტის ჩასმა',
  'imp.csv': 'CSV (კითხვა-პასუხი / გასაღები-მნიშვნელობა)',

  'kb.filelabel': 'ფაილები (PDF / DOCX / XLSX / CSV / TXT / MD — შეგიძლიათ რამდენიმეც ერთად)',
  'kb.csvlabel': 'CSV ფაილი (პირველი სტრიქონი = სათაურები)',
  'kb.searchlabel': 'ცოდნის ბაზაში ძებნა',
  'kb.search_ph': 'დასვით კითხვა…',
  'kb.documents': 'დოკუმენტები',
  'kb.none': 'დოკუმენტები ჯერ არ არის. დაამატეთ ცოდნა ზემოთ.',
  'kb.processing': 'მუშავდება…',
  'kb.nomatch': 'შედეგი ვერ მოიძებნა.',

  'kba.title': 'ცოდნის ბაზის მართვა',
  'kba.tenant': 'ორგანიზაცია',
  'kba.selecttenant': 'აირჩიეთ ორგანიზაცია მისი ცოდნის ბაზის სამართავად.',

  'kba.tab.overview': 'მიმოხილვა',
  'kba.tab.documents': 'დოკუმენტები',
  'kba.tab.import': 'იმპორტი',
  'kba.tab.playground': 'ტესტირება',
  'kba.tab.duplicates': 'დუბლიკატები',
  'kba.tab.activity': 'აქტივობა',

  'kba.stat.documents': 'დოკუმენტები',
  'kba.stat.chunks': 'ფრაგმენტები',
  'kba.stat.coverage': 'ემბედინგებით დაფარვა',
  'kba.stat.failed': 'წარუმატებელი იმპორტები',
  'kba.stat.tokens': 'დაახლ. ტოკენები',
  'kba.stat.lastupd': 'ბოლო განახლება',
  'kba.stat.inprogress': 'მიმდინარე',

  'kba.params': 'აქტიური კონფიგურაცია',
  'kba.export': 'ექსპორტი',
  'kba.exportcsv': 'CSV ექსპორტი',
  'kba.reembedall': 'ძიების ინდექსის განახლება',
  'kba.refresh': 'განახლება',

  'kba.f.status': 'სტატუსი',
  'kba.f.type': 'ტიპი',
  'kba.f.tag': 'ტეგი',
  'kba.f.search': 'ძებნა სათაურში/კონტენტში',
  'kba.f.all': 'ყველა',

  'kba.selected': 'მონიშნული',

  'kba.bulk.delete': 'წაშლა',
  'kba.bulk.reembed': 'ძიების განახლება',
  'kba.bulk.retag': 'ტეგების შეცვლა',

  'kba.selectall': 'ყველას მონიშვნა',
  'kba.edit': 'რედაქტირება',
  'kba.chunks': 'ფრაგმენტები',
  'kba.reembed': 'ხელახალი ემბედინგი',
  'kba.delete': 'წაშლა',
  'kba.save': 'შენახვა',
  'kba.nodocs': 'დოკუმენტები არ არის. დაამატეთ ქვემოთ.',

  'kba.doc.title': 'სათაური',
  'kba.doc.type': 'კატეგორია',
  'kba.doc.tags': 'ტეგები',
  'kba.doc.meta': 'მეტამონაცემები (JSON, არასავალდებულო)',
  'kba.doc.content': 'კონტენტი (რედაქტირებისას ფრაგმენტები და ემბედინგები ხელახლა შეიქმნება)',

  'kba.pg.query': 'მოთხოვნა (ნებისმიერ ენაზე)',
  'kba.pg.topk': 'შედეგების რაოდენობა',
  'kba.pg.threshold': 'დამთხვევის მინიმალური ქულა (0–1)',
  'kba.pg.run': 'მოძიების გაშვება',
  'kba.pg.method': 'მეთოდი',
  'kba.pg.nohits': 'ფრაგმენტები ვერ მოიძებნა.',

  'kba.dup.exact': 'ზუსტი დუბლიკატები',
  'kba.dup.near': 'მსგავსი დუბლიკატები',
  'kba.dup.none': 'დუბლიკატები არ მოიძებნა.',
  'kba.dup.sim': 'მსგავსება',

  'kba.act.none': 'აქტივობა ჯერ არ არის.',

  'kba.chunk.edit': 'ფრაგმენტის რედაქტირება',
  'kba.chunk.delete': 'ფრაგმენტის წაშლა',

  'kba.warn.mismatch': 'ემბედინგის განზომილება არ ემთხვევა — საჭიროა ხელახალი ემბედინგი',

  'kba.tab.scoring': 'შეფასება',

  'vis.col': 'ხილვადობა',
  'vis.all': 'ყველა',
  'vis.public': 'ბოტისთვის დაშვებული',
  'vis.internal': 'შიდა',
  'vis.publish': 'ბოტისთვის დაშვება',
  'vis.unpublish': 'დაშვების მოხსნა',

  'vis.bulk.publish': 'მონიშნულის დაშვება ბოტისთვის',
  'vis.bulk.unpublish': 'მონიშნულისთვის დაშვების მოხსნა',

  'vis.stat.public': 'ბოტისთვის დაშვებული',

  'vis.confirm.publish': 'დაეშვას {n} დოკუმენტი ბოტისთვის? ბოტი დაშვებულ დოკუმენტებს თქვენს კლიენტებთან სიტყვასიტყვით ციტირებს. ინტერნეტში არაფერი ქვეყნდება — მონაცემები თქვენს სამუშაო სივრცეში რჩება.',
  'vis.confirm.unpublish': 'მოეხსნას დაშვება {n} დოკუმენტს? ბოტი მათ აღარ გამოიყენებს.',
  'vis.confirm.publish.one': 'დაეშვას „{title}“ ბოტისთვის? ბოტი მას თქვენს კლიენტებთან სიტყვასიტყვით ციტირებს. ინტერნეტში არაფერი ქვეყნდება.',
  'vis.confirm.unpublish.one': 'მოეხსნას დაშვება „{title}“-ს? ბოტი მას აღარ გამოიყენებს.',

  'vis.done.publish': 'დაშვებულია ბოტისთვის',
  'vis.done.unpublish': 'დაშვება მოხსნილია',

  'tkb.tab.maint': 'მოვლა',

  'tkb.overview.heading': 'ცოდნის ბაზის მდგომარეობა',

  'tkb.params.hint': 'პარამეტრები, რომლებითაც მოძიება რეალურად მუშაობს. თუ კონფიგურაციის განზომილება და ბაზაში შენახული ერთმანეთს არ ემთხვევა, ახალი ემბედინგები ვერ იქმნება და მოძიება უხმაუროდ აღარ მუშაობს.',
  'tkb.params.columndim': 'განზომილება (შენახული)',
  'tkb.params.chunk': 'ფრაგმენტის ზომა / გადაფარვა',
  'tkb.params.threshold': 'მოძიების ზღვარი',
  'tkb.params.topk': 'ნაგულისხმევი top-k',
  'tkb.params.metric': 'მანძილის მეტრიკა',
  'tkb.params.index': 'ინდექსის ტიპი',
  'tkb.params.noembed': 'ფრაგმენტები ემბედინგის გარეშე',

  'tkb.loadfail': 'ცოდნის ბაზა ვერ ჩაიტვირთა.',

  'tkb.th.source': 'წყარო',

  'tkb.docs.none': 'დოკუმენტები ჯერ არ არის — დაამატეთ „იმპორტის“ ჩანართში.',

  'tkb.del.confirm': 'წაიშალოს „{title}“? მისი ფრაგმენტები მაშინვე გაქრება ყველა პასუხიდან და მოქმედება შეუქცევადია.',

  'tkb.bulk.delete.confirm': 'წაიშალოს {n} დოკუმენტი? მათი ფრაგმენტები მაშინვე გაქრება ყველა პასუხიდან და მოქმედება შეუქცევადია.',
  'tkb.bulk.reembed.confirm': 'გაუკეთდეს {n} დოკუმენტს ხელახალი ემბედინგი ახლავე? პროცესი მაშინვე შესრულდება და მცირე ხნით რესურსებს გაინაწილებს მიმდინარე მოძიებასთან.',

  'tkb.edit.warn': 'ახალი ტექსტის შენახვისას ეს დოკუმენტი ხელახლა დანაწევრდება და მისი ემბედინგები განახლდება. მოძიება ახალ ტექსტზე დასრულებისთანავე გადავა; თუ პროცესი ვერ შესრულდა, დოკუმენტი შეცდომის სტატუსით მოინიშნება და ნახევრად განახლებული არ დარჩება.',

  'tkb.badjson': 'მეტამონაცემები უნდა იყოს ვალიდური JSON.',

  'tkb.reembed.done': '{n} ფრაგმენტის საძიებო მონაცემები განახლდა',

  'tkb.chunks.pick': 'დოკუმენტი',
  'tkb.chunks.none': 'ამ დოკუმენტს ფრაგმენტები ჯერ არ აქვს.',
  'tkb.chunks.pickone': 'აირჩიეთ დოკუმენტი ფრაგმენტების სანახავად.',
  'tkb.chunks.hint': 'მოძიება ფრაგმენტებს ადარებს და არა დოკუმენტებს. ფრაგმენტის რედაქტირებისას მისი ემბედინგი მაშინვე განახლდება; წაშლა კი მას ყველა პასუხიდან შლის.',

  'tkb.chunk.noembed': 'ემბედინგი არ აქვს',
  'tkb.chunk.del.confirm': 'წაიშალოს ეს ფრაგმენტი? ის მაშინვე გაქრება ყველა პასუხიდან.',
  'tkb.chunk.edit.hint': 'შენახვისას ამ ფრაგმენტის ემბედინგი მაშინვე განახლდება. დოკუმენტის დანარჩენი ნაწილი უცვლელი რჩება.',

  'tkb.pg.heading': 'შეამოწმეთ, რას პოულობს ძიება',

  'tkb.dup.identical': 'დოკუმენტს იდენტური შიგთავსი აქვს',
  'tkb.dup.keep': 'რჩება',
  'tkb.dup.skipped': 'მსგავსი დუბლიკატების სკანირება გამოტოვებულია — ამ ცოდნის ბაზაში ძალიან ბევრი ფრაგმენტია ყველა წყვილის შესადარებლად.',

  'tkb.act.filter': 'მოქმედება',
  'tkb.act.filter.ph': 'იმპორტი, რედაქტირება, წაშლა, ემბედინგი…',
  'tkb.act.method': 'მეთოდი',
  'tkb.act.detail': 'დეტალი',
  'tkb.act.actor': 'ვინ',

  'tkb.exp.hint': 'ჩამოტვირთავს ამ ცოდნის ბაზის ყველა დოკუმენტს, შიდას ჩათვლით. თავად ექსპორტი აქტივობის ჟურნალში ფიქსირდება.',

  'tkb.reembed.heading': 'ძიების ინდექსის განახლება',
  'tkb.reembed.desc': 'ხელახლა აგებს საძიებო მონაცემებს ყოველი ფრაგმენტისთვის — საჭიროა ემბედინგის მოდელის ან განზომილების შეცვლის შემდეგ. ეშვება ფონურად, შეზღუდული სიჩქარით, ამიტომ დიდ ბაზაზე შეიძლება დიდხანს გაგრძელდეს; ძიება მთელი ამ დროის განმავლობაში მუშაობს. ერთდროულად მხოლოდ ერთი განახლება მიმდინარეობს.',
  'tkb.reembed.start': 'განახლების დაწყება',
  'tkb.reembed.confirm': 'დადგეს რიგში ძიების ინდექსის სრული განახლება? შესრულდება ფონურად და შეიძლება დიდხანს გაგრძელდეს. დასრულებამდე ახლის დაწყება ვერ მოხერხდება.',
  'tkb.reembed.queued': 'ძიების ინდექსის განახლება რიგში დადგა',
  'tkb.reembed.busy': 'განახლება უკვე რიგშია ან მიმდინარეობს.',
  'tkb.reembed.none': 'განახლება ჯერ არ გაშვებულა.',
  'tkb.reembed.progress': '{done} / {total} დოკუმენტი',
  'tkb.reembed.failed': '{n} ჩავარდა',
  'tkb.reembed.state.queued': 'რიგში',
  'tkb.reembed.state.running': 'მიმდინარეობს',
  'tkb.reembed.state.done': 'დასრულდა',
  'tkb.reembed.state.error': 'ჩავარდა',
  'tkb.reembed.state.cancelled': 'გაუქმდა',

  'bulk.done.delete': 'წაიშალა {n} დოკუმენტი',
  'bulk.done.reembed': '{n} დოკუმენტის საძიებო მონაცემები ახლდება',
  'bulk.done.retag': 'ტეგები განახლდა {n} დოკუმენტზე',
  'bulk.done.publish': '{n} დოკუმენტი დაეშვა ბოტისთვის',
  'bulk.done.unpublish': '{n} დოკუმენტს დაშვება მოეხსნა',

  'kb.csvhint': 'პირველი რიგი სვეტების სათაურები უნდა იყოს. ორსვეტიანი ფაილი შემოდის კითხვა-პასუხის (ან გასაღები-მნიშვნელობის) წყვილებად; მეტსვეტიანი ფაილიდან თითო რიგი თითო ჩანაწერად შემოდის.',
  'kb.needfile': 'ჯერ აირჩიეთ ფაილი.',

  'kba.notenants': 'ორგანიზაციები ჯერ არ არის — შექმენით კონსოლში.',

  'kb.restr': 'ფაილი შაბლონს არ მიჰყვება — AI-მ გადააწყოს იმპორტისას',
  'kb.restr.done': 'AI-გადაწყობა დასრულდა — დოკუმენტი მზადაა.',
  'kb.restr.fail': 'AI-გადაწყობა ვერ შესრულდა.',

  'kb.files.progress': 'იმპორტდება ფაილი {done} / {total}…',
  'kb.files.done': 'დაიმპორტდა {n} ფაილი.',
  'kb.files.failed': 'ვერ დაიმპორტდა:',

  'kb.restr.hint': 'იმპორტისას Claude წაიკითხავს დოკუმენტს და გადააწყობს მას მკაფიო, დამოუკიდებელ ჩანაწერებად — ყველა თანხა, ვადა და რიცხვი ზუსტად ისე რჩება, როგორც წერია. იმპორტს ცოტა მეტი დრო სჭირდება.',
  'kb.ask.tab': 'უპასუხო კითხვები',
  'kb.ask.lead': 'კითხვები, რომლებიც ოპერატორებმა ბოლო {days} დღეში „ჰკითხე ცოდნის ბაზას“-ით დასვეს და ცოდნის ბაზამ ვერ უპასუხა, დოკუმენტები ერთმანეთს ეწინააღმდეგებოდა ან მიიღო 👎. დაამატეთ გამოტოვებული პასუხები ცოდნის ბაზაში.',
  'kb.ask.stats': 'დაისვა {total} კითხვა · პასუხი მიიღო {answered} · 👎 — {downvoted}',
  'kb.ask.empty': 'ამ პერიოდში უპასუხო კითხვები არ არის.',
  'kb.ask.col.question': 'კითხვა',
  'kb.ask.col.asked': 'დაისვა',
  'kb.ask.col.why': 'მიზეზი',
  'kb.ask.col.last': 'ბოლოს დაისვა',
  'kb.ask.why.not_found': 'ვერ მოიძებნა ×{n}',
  'kb.ask.why.conflict': 'დოკუმენტები ეწინააღმდეგება ×{n}',
  'kb.ask.why.down': '👎 ×{n}',
  'kb.ask.why.other': 'პასუხი შეწყდა ან ვერ შედგა',
  'kb.ask.add': 'ცოდნის ბაზაში დამატება',
  'kb.scan.title': 'შემოწმება იმპორტამდე',
  'kb.scan.lead': '„{file}“ შევამოწმეთ და ვიპოვეთ პრობლემები, რომლებმაც შეიძლება ცოდნის ბაზა შეცდომაში შეიყვანოს. ჯერ არაფერი დაიმპორტებულა.',
  'kb.scan.stop': 'საჭიროებს თქვენს გადაწყვეტილებას',
  'kb.scan.notes': 'ავტომატურად გასწორდა / ინფორმაციისთვის',
  'kb.scan.pages': 'გვერდები: {pages}',
  'kb.scan.howto': 'როგორ გავასწოროთ:',
  'kb.scan.example': 'მაგალითი:',
  'kb.scan.fixbox': 'ეს გვერდები ავტომატურად წაიშალოს',
  'kb.scan.cancel': 'გაუქმება — ფაილს გავასწორებ',
  'kb.scan.anyway': 'მაინც დაიმპორტოს',
  'kb.scan.fiximport': 'წაშლა და იმპორტი',
  'kb.scan.skipped': '{file} — არ დაიმპორტდა (გაუქმდა)',
  'kb.scan.cleaned': '{file}: ავტომატურად გასუფთავდა.',
  'kb.issue.scanned_pages': 'გვერდები ტექსტის გარეშე',
  'kb.issue.scanned_pages.b': 'გვერდები {pages} სურათებია. მათი შინაარსი ცოდნის ბაზაში არ მოხვდება.',
  'kb.issue.scanned_pages.f': 'გაუშვით ტექსტის ამოცნობა (OCR) ან შეინახეთ ფაილი ტექსტურ PDF-ად და ატვირთეთ ხელახლა.',
  'kb.issue.garbled_text': 'წაუკითხავი სიმბოლოები',
  'kb.issue.garbled_text.b': '{count} სიმბოლო ვერ წაიკითხა (დაზიანებული შრიფტი). ტექსტის ნაწილი გაუგებარი იქნება.',
  'kb.issue.garbled_text.f': 'ხელახლა შეინახეთ ან დააექსპორტეთ ფაილი ორიგინალი დოკუმენტიდან და ატვირთეთ.',
  'kb.issue.legacy_font': 'ძველი ქართული შრიფტი',
  'kb.issue.legacy_font.b': 'ფაილში გამოყენებულია {fonts}. ქართული ტექსტი ლათინური ასოებით ინახება და იმპორტის შემდეგ გაუგებარი იქნება.',
  'kb.issue.legacy_font.f': 'შეცვალეთ შრიფტი Unicode შრიფტით (მაგალითად, Sylfaen) და ხელახლა დააექსპორტეთ ფაილი.',
  'kb.issue.control_pages': 'ვერსიების ისტორიის ან დამტკიცების გვერდები',
  'kb.issue.control_pages.b': 'გვერდებზე {pages} თანამშრომლების სახელები, თარიღები და ხელმოწერებია და არა პასუხები. ისინი ძიებაში გამოჩნდება.',
  'kb.issue.control_pages.f': 'წაშალეთ ეს გვერდები ან მონიშნეთ ქვემოთ ველი, რომ ავტომატურად წაიშალოს.',
  'kb.issue.confidential': 'მონიშნულია, როგორც კონფიდენციალური',
  'kb.issue.confidential.b': 'დოკუმენტში წერია, რომ ის კონფიდენციალურია. ის შიდა დოკუმენტად დაიმპორტდება: მისი გამოყენება შეუძლიათ თანამშრომლებს და ოპერატორის მონახაზებს. არასდროს გაუზიაროთ ის საჯარო ბოტს.',
  'kb.issue.confidential.ai': 'AI-გადაწყობა მის ტექსტს AI პროვაიდერს გაუგზავნის.',
  'kb.issue.confidential.f': 'თუ ეს მისაღებია, დააიმპორტეთ მაინც. სხვა შემთხვევაში ატვირთეთ ვერსია შიდა დეტალების გარეშე.',
  'kb.issue.personal_data': 'პერსონალური მონაცემები',
  'kb.issue.personal_data.b': 'ნაპოვნია: პირადი ნომერი — {ids}, ბარათის ნომერი — {cards}, IBAN — {ibans}. მათ დაინახავს ყველა, ვინც ცოდნის ბაზაში ეძებს.',
  'kb.issue.personal_data.f': 'წაშალეთ მომხმარებლების ნომრები და ატვირთეთ ფაილი ხელახლა. კომპანიის საკუთარი საგადახდო ანგარიში პრობლემა არ არის — დააიმპორტეთ მაინც.',
  'kb.issue.duplicate': 'უკვე დაიმპორტებულია',
  'kb.issue.duplicate.b': 'იგივე ტექსტი ცოდნის ბაზაში უკვე არის სახელით „{title}“.',
  'kb.issue.duplicate.f': 'ასლის იმპორტის ნაცვლად განაახლეთ ან წაშალეთ არსებული დოკუმენტი.',
  'kb.issue.cleaned': 'ავტომატურად გასუფთავდა',
  'kb.issue.cleaned.b': 'წაიშალა {lines} განმეორებადი სათაურის, ქვედა ზოლის ან გვერდის ნომრის ხაზი და შეერთდა {joined} წინადადება, რომელიც გვერდის ბოლოს იყო გაწყვეტილი.',
  'kb.issue.control_removed': 'გვერდები წაიშალა',
  'kb.issue.control_removed.b': 'წაიშალა ვერსიების ისტორიისა და დამტკიცების გვერდები: {pages}.',
  'kb.issue.internal_refs': 'შიდა ფაილების მისამართები',
  'kb.issue.internal_refs.b': 'ნაპოვნია შიდა ფაილის მისამართი — {count}. თანამშრომლებისთვის ეს ნორმალურია; ეს დოკუმენტი ბოტს არ გაუზიაროთ.',
  'kb.issue.short': 'ძალიან ცოტა ტექსტი',
  'kb.issue.short.b': 'დოკუმენტში მხოლოდ {chars} სიმბოლოა.',

  'kb.fmt.title': 'ნიმუშის ფაილები — თითო ყველა ფორმატისთვის',
  'kb.fmt.lead': 'ერთი და იგივე შინაარსი ყველა ფორმატში. ყველა ნიმუში AI-ს გარეშე, როგორც არის, შემოდის — ასე ხედავთ, რა წესით ვჭრით: ფაილი იყოფა დაახლოებით 1000 სიმბოლოიან ნაწილებად — TXT-სა და MD-ში ცარიელი სტრიქონის მიხედვით, PDF-ში, DOCX-სა და Excel-ში — სტრიქონის გასწვრივ, CSV-ში კი ერთი რიგი ერთი ჩანაწერია. მოკლე ფაილი მხოლოდ ერთი-ორი ნაწილია.',
  'kb.fmt.pdf': 'ტექსტური PDF და არა სკანი. იკითხება სტრიქონ-სტრიქონ, ამიტომ ყოველი აბზაცი დაიწყეთ იმით, რაზეცაა.',
  'kb.fmt.docx': 'აბზაცები და ცხრილები თანმიმდევრობით; ცხრილის რიგი „უჯრა | უჯრა“ ხდება. ყოველი აბზაცი თემით დაიწყეთ.',
  'kb.fmt.xlsx': 'ყოველი ფურცელი რიგ-რიგობით, როგორც „უჯრა | უჯრა“; რამდენიმე ფურცლის შემთხვევაში ფურცლის სახელი ინახება. ყოველ რიგში გაიმეორეთ საგანი (გეგმის სახელი თითოეულ გეგმის რიგში) და ერიდეთ გაერთიანებულ უჯრებს.',
  'kb.fmt.txt': 'ცარიელი სტრიქონი თემას ამთავრებს. სათაური პირდაპირ ტექსტის ზემოთ დაწერეთ, მათ შორის ცარიელი სტრიქონის გარეშე.',
  'kb.fmt.md': 'როგორც TXT-ში: ცარიელი სტრიქონი თემას ამთავრებს; ყოველი „## სათაური“ პირდაპირ თავის ტექსტზე მაღლა იყოს.',
  'kb.fmt.csv': 'პირველი რიგი = სვეტების სათაურები. დანარჩენი რიგებიდან თითო ჩანაწერი ხდება, ყოველი სვეტი — ერთი „სათაური: მნიშვნელობა“ სტრიქონი. საუკეთესოა კითხვა-პასუხისთვის.',
  'kb.fmt.csv2': 'ორზე მეტი სვეტიც ასევე მუშაობს: თითო რიგი — თითო ჩანაწერი, ამიტომ ყოველი რიგი თავისთავად გასაგები უნდა იყოს.',
  'kb.fmt.get': 'ჩამოტვირთვა',
  'kb.fmt.csv2.label': 'CSV (ცხრილი)',
  'kb.fmt.ru': 'ნიმუშები ინგლისურ და ქართულ ენაზეა; რუსული ტექსტი ზუსტად ასევე შემოდის.',
};

export const ru: Dict = {
  'kb.import': 'Импорт знаний',

  'imp.file': 'Загрузить файл',
  'imp.paste': 'Вставить текст',
  'imp.csv': 'CSV (вопрос-ответ)',

  'kb.filelabel': 'Файлы (PDF / DOCX / XLSX / CSV / TXT / MD — можно несколько сразу)',
  'kb.csvlabel': 'CSV-файл (первая строка = заголовок)',
  'kb.searchlabel': 'Поиск по базе знаний',
  'kb.search_ph': 'Задайте вопрос…',
  'kb.documents': 'Документы',
  'kb.none': 'Документов пока нет. Импортируйте знания выше.',
  'kb.processing': 'обработка…',
  'kb.nomatch': 'Совпадений нет.',

  'kba.title': 'Управление базой знаний',
  'kba.tenant': 'Организация',
  'kba.selecttenant': 'Выберите организацию, чтобы управлять её базой знаний.',

  'kba.tab.overview': 'Обзор',
  'kba.tab.documents': 'Документы',
  'kba.tab.import': 'Импорт',
  'kba.tab.playground': 'Песочница',
  'kba.tab.duplicates': 'Дубликаты',
  'kba.tab.activity': 'Активность',

  'kba.stat.documents': 'Документы',
  'kba.stat.chunks': 'Фрагменты',
  'kba.stat.coverage': 'Покрытие эмбеддингами',
  'kba.stat.failed': 'Ошибки импорта',
  'kba.stat.tokens': 'Прибл. токены',
  'kba.stat.lastupd': 'Обновлено',
  'kba.stat.inprogress': 'В процессе',

  'kba.params': 'Активная конфигурация',
  'kba.export': 'Экспорт',
  'kba.exportcsv': 'Экспорт CSV',
  'kba.reembedall': 'Перестроить поисковый индекс',
  'kba.refresh': 'Обновить',

  'kba.f.status': 'Статус',
  'kba.f.type': 'Тип',
  'kba.f.tag': 'Тег',
  'kba.f.search': 'Поиск по заголовку/тексту',
  'kba.f.all': 'Все',

  'kba.selected': 'выбрано',

  'kba.bulk.delete': 'Удалить',
  'kba.bulk.reembed': 'Перестроить поиск',
  'kba.bulk.retag': 'Изменить теги',

  'kba.selectall': 'Выбрать все',
  'kba.edit': 'Редактировать',
  'kba.chunks': 'Фрагменты',
  'kba.reembed': 'Переэмбеддинг',
  'kba.delete': 'Удалить',
  'kba.save': 'Сохранить',
  'kba.nodocs': 'Нет документов. Импортируйте ниже.',

  'kba.doc.title': 'Заголовок',
  'kba.doc.type': 'Категория',
  'kba.doc.tags': 'Теги',
  'kba.doc.meta': 'Метаданные (JSON, необязательно)',
  'kba.doc.content': 'Текст (при редактировании документ заново разбивается и переэмбеддится)',

  'kba.pg.query': 'Запрос (на любом языке)',
  'kba.pg.topk': 'Количество результатов',
  'kba.pg.threshold': 'Минимальный балл совпадения (0–1)',
  'kba.pg.run': 'Выполнить поиск',
  'kba.pg.method': 'метод',
  'kba.pg.nohits': 'Фрагменты не найдены.',

  'kba.dup.exact': 'Точные дубликаты',
  'kba.dup.near': 'Похожие дубликаты',
  'kba.dup.none': 'Дубликаты не найдены.',
  'kba.dup.sim': 'сходство',

  'kba.act.none': 'Активности пока нет.',

  'kba.chunk.edit': 'Редактировать фрагмент',
  'kba.chunk.delete': 'Удалить фрагмент',

  'kba.warn.mismatch': 'Несовпадение размерности эмбеддинга — требуется переэмбеддинг',

  'kba.tab.scoring': 'Оценка',

  'vis.col': 'Видимость',
  'vis.all': 'Все',
  'vis.public': 'Доступен боту',
  'vis.internal': 'Внутренний',
  'vis.publish': 'Открыть боту',
  'vis.unpublish': 'Закрыть от бота',

  'vis.bulk.publish': 'Открыть боту выбранные',
  'vis.bulk.unpublish': 'Закрыть от бота выбранные',

  'vis.stat.public': 'Доступны боту',

  'vis.confirm.publish': 'Открыть боту {n} документ(ов)? Бот может дословно цитировать доступные документы вашим клиентам. В интернете ничего не публикуется — данные остаются в вашем рабочем пространстве.',
  'vis.confirm.unpublish': 'Закрыть от бота {n} документ(ов)? Бот перестанет их использовать.',
  'vis.confirm.publish.one': 'Открыть боту «{title}»? Бот может дословно цитировать его вашим клиентам. В интернете ничего не публикуется.',
  'vis.confirm.unpublish.one': 'Закрыть от бота «{title}»? Бот перестанет его использовать.',

  'vis.done.publish': 'Доступен боту',
  'vis.done.unpublish': 'Закрыт от бота',

  'tkb.tab.maint': 'Обслуживание',

  'tkb.overview.heading': 'Состояние базы знаний',

  'tkb.params.hint': 'Настройки, с которыми поиск работает на самом деле. Если заданная размерность и размерность в базе не совпадают, новые эмбеддинги не создаются и поиск тихо перестал работать.',
  'tkb.params.columndim': 'Размерность (в базе)',
  'tkb.params.chunk': 'Размер фрагмента / перекрытие',
  'tkb.params.threshold': 'Порог поиска',
  'tkb.params.topk': 'Top-k по умолчанию',
  'tkb.params.metric': 'Метрика расстояния',
  'tkb.params.index': 'Тип индекса',
  'tkb.params.noembed': 'Фрагменты без эмбеддинга',

  'tkb.loadfail': 'Не удалось загрузить базу знаний.',

  'tkb.th.source': 'Источник',

  'tkb.docs.none': 'Документов пока нет — добавьте их во вкладке «Импорт».',

  'tkb.del.confirm': 'Удалить «{title}»? Его фрагменты сразу исчезнут из всех ответов, и отменить это нельзя.',

  'tkb.bulk.delete.confirm': 'Удалить {n} документ(ов)? Их фрагменты сразу исчезнут из всех ответов, и отменить это нельзя.',
  'tkb.bulk.reembed.confirm': 'Переэмбеддить {n} документ(ов) сейчас? Это выполнится немедленно и ненадолго займёт ресурсы живого поиска.',

  'tkb.edit.warn': 'Сохранение нового текста заново разобьёт документ на фрагменты и переэмбеддит его. Поиск перейдёт на новый текст сразу после этого; при ошибке документ помечается как ошибочный, а не остаётся наполовину обновлённым.',

  'tkb.badjson': 'Метаданные должны быть корректным JSON.',

  'tkb.reembed.done': 'Поисковые данные обновлены для {n} фрагментов',

  'tkb.chunks.pick': 'Документ',
  'tkb.chunks.none': 'У этого документа пока нет фрагментов.',
  'tkb.chunks.pickone': 'Выберите документ, чтобы увидеть его фрагменты.',
  'tkb.chunks.hint': 'Поиск сопоставляет фрагменты, а не документы. Правка фрагмента сразу его переэмбеддит; удаление убирает его из всех ответов.',

  'tkb.chunk.noembed': 'нет эмбеддинга',
  'tkb.chunk.del.confirm': 'Удалить этот фрагмент? Он сразу исчезнет из всех ответов.',
  'tkb.chunk.edit.hint': 'Сохранение сразу переэмбеддит этот фрагмент. Остальной документ не затрагивается.',

  'tkb.pg.heading': 'Проверьте, что находит поиск',

  'tkb.dup.identical': 'документ(ов) с одинаковым содержимым',
  'tkb.dup.keep': 'оставляем',
  'tkb.dup.skipped': 'Поиск похожих дубликатов пропущен — в этой базе знаний слишком много фрагментов, чтобы сравнить все пары.',

  'tkb.act.filter': 'Действие',
  'tkb.act.filter.ph': 'импорт, правка, удаление, переэмбеддинг…',
  'tkb.act.method': 'Метод',
  'tkb.act.detail': 'Детали',
  'tkb.act.actor': 'Кто',

  'tkb.exp.hint': 'Скачивает все документы этой базы знаний, включая внутренние. Сам экспорт записывается в журнал активности.',

  'tkb.reembed.heading': 'Перестроить поисковый индекс',
  'tkb.reembed.desc': 'Заново строит поисковые данные для каждого фрагмента — нужно после смены модели эмбеддингов или её размерности. Выполняется в фоне с ограниченной скоростью, поэтому на большой базе может занять время; поиск всё это время работает. Одновременно выполняется только одно перестроение.',
  'tkb.reembed.start': 'Запустить перестроение',
  'tkb.reembed.confirm': 'Поставить в очередь полное перестроение поискового индекса? Выполнится в фоне и может занять время. До завершения новое запустить нельзя.',
  'tkb.reembed.queued': 'Перестроение поискового индекса поставлено в очередь',
  'tkb.reembed.busy': 'Перестроение уже в очереди или выполняется.',
  'tkb.reembed.none': 'Перестроение ещё не запускалось.',
  'tkb.reembed.progress': '{done} из {total} документов',
  'tkb.reembed.failed': 'с ошибкой: {n}',
  'tkb.reembed.state.queued': 'В очереди',
  'tkb.reembed.state.running': 'Выполняется',
  'tkb.reembed.state.done': 'Завершён',
  'tkb.reembed.state.error': 'Ошибка',
  'tkb.reembed.state.cancelled': 'Отменён',

  'bulk.done.delete': 'Удалено документов: {n}',
  'bulk.done.reembed': 'Перестраивается поиск для {n} документов',
  'bulk.done.retag': 'Теги обновлены у {n} документов',
  'bulk.done.publish': 'Открыто боту документов: {n}',
  'bulk.done.unpublish': 'Закрыто от бота документов: {n}',

  'kb.csvhint': 'Первая строка — заголовки столбцов. Файл с двумя столбцами импортируется как пары вопрос-ответ (или ключ-значение); файлы с большим числом столбцов — по одной записи на строку.',
  'kb.needfile': 'Сначала выберите файл.',

  'kba.notenants': 'Организаций пока нет — создайте в Консоли.',

  'kb.restr': 'Файл не соответствует шаблону — переструктурировать с помощью ИИ',
  'kb.restr.done': 'ИИ-переструктурирование завершено — документ готов.',
  'kb.restr.fail': 'Не удалось переструктурировать документ с помощью ИИ.',

  'kb.files.progress': 'Импорт файла {done} из {total}…',
  'kb.files.done': 'Импортировано файлов: {n}.',
  'kb.files.failed': 'Не удалось:',

  'kb.restr.hint': 'При импорте Claude читает документ и переписывает его в виде отдельных, понятных записей — все суммы, сроки и числа сохраняются ровно как написано. Импорт занимает немного больше времени.',
  'kb.ask.tab': 'Вопросы без ответа',
  'kb.ask.lead': 'Вопросы, которые операторы задали через «Спросить базу знаний» за последние {days} дней и на которые база знаний не ответила, где документы противоречат друг другу или которые получили 👎. Добавьте недостающие ответы в базу знаний.',
  'kb.ask.stats': 'Задано вопросов: {total} · с ответом: {answered} · 👎: {downvoted}',
  'kb.ask.empty': 'За этот период вопросов без ответа нет.',
  'kb.ask.col.question': 'Вопрос',
  'kb.ask.col.asked': 'Задан',
  'kb.ask.col.why': 'Причина',
  'kb.ask.col.last': 'Последний раз',
  'kb.ask.why.not_found': 'не найдено ×{n}',
  'kb.ask.why.conflict': 'документы противоречат ×{n}',
  'kb.ask.why.down': '👎 ×{n}',
  'kb.ask.why.other': 'ответ оборван или не получен',
  'kb.ask.add': 'Добавить в базу знаний',
  'kb.scan.title': 'Проверка перед импортом',
  'kb.scan.lead': 'Мы проверили «{file}» и нашли проблемы, которые могут ввести базу знаний в заблуждение. Пока ничего не импортировано.',
  'kb.scan.stop': 'Нужно ваше решение',
  'kb.scan.notes': 'Исправлено автоматически / для информации',
  'kb.scan.pages': 'Страницы: {pages}',
  'kb.scan.howto': 'Как исправить:',
  'kb.scan.example': 'Пример:',
  'kb.scan.fixbox': 'Удалить эти страницы автоматически',
  'kb.scan.cancel': 'Отмена — исправлю файл',
  'kb.scan.anyway': 'Всё равно импортировать',
  'kb.scan.fiximport': 'Удалить и импортировать',
  'kb.scan.skipped': '{file} — не импортирован (отменено)',
  'kb.scan.cleaned': '{file}: очищено автоматически.',
  'kb.issue.scanned_pages': 'Страницы без текста',
  'kb.issue.scanned_pages.b': 'Страницы {pages} — это изображения. Их содержание не попадёт в базу знаний.',
  'kb.issue.scanned_pages.f': 'Распознайте текст (OCR) или сохраните файл как текстовый PDF и загрузите снова.',
  'kb.issue.garbled_text': 'Нечитаемые символы',
  'kb.issue.garbled_text.b': 'Не удалось прочитать символов: {count} (повреждённый шрифт). Часть текста будет бессмысленной.',
  'kb.issue.garbled_text.f': 'Сохраните или экспортируйте файл заново из исходного документа и загрузите его.',
  'kb.issue.legacy_font': 'Старый грузинский шрифт',
  'kb.issue.legacy_font.b': 'В файле используется {fonts}. Грузинский текст хранится латинскими буквами и после импорта будет нечитаемым.',
  'kb.issue.legacy_font.f': 'Замените шрифт на Unicode-шрифт (например, Sylfaen) и экспортируйте файл заново.',
  'kb.issue.control_pages': 'Страницы истории версий или утверждения',
  'kb.issue.control_pages.b': 'На страницах {pages} — имена сотрудников, даты и подписи, а не ответы. Они будут появляться в поиске.',
  'kb.issue.control_pages.f': 'Удалите эти страницы или отметьте флажок ниже, чтобы удалить их автоматически.',
  'kb.issue.confidential': 'Помечен как конфиденциальный',
  'kb.issue.confidential.b': 'В документе сказано, что он конфиденциальный. Он будет импортирован как внутренний: им могут пользоваться сотрудники и черновики оператора. Никогда не открывайте его для публичного бота.',
  'kb.issue.confidential.ai': 'ИИ-переструктурирование отправит его текст провайдеру ИИ.',
  'kb.issue.confidential.f': 'Если это допустимо, импортируйте всё равно. Иначе загрузите версию без внутренних деталей.',
  'kb.issue.personal_data': 'Персональные данные',
  'kb.issue.personal_data.b': 'Найдено: персональных номеров — {ids}, номеров карт — {cards}, IBAN — {ibans}. Их увидит каждый, кто ищет в базе знаний.',
  'kb.issue.personal_data.f': 'Удалите номера клиентов и загрузите файл снова. Собственный платёжный счёт компании — это нормально: импортируйте всё равно.',
  'kb.issue.duplicate': 'Уже импортирован',
  'kb.issue.duplicate.b': 'Такой же текст уже есть в базе знаний под названием «{title}».',
  'kb.issue.duplicate.f': 'Обновите или удалите существующий документ вместо импорта копии.',
  'kb.issue.cleaned': 'Очищено автоматически',
  'kb.issue.cleaned.b': 'Удалено повторяющихся строк колонтитулов и номеров страниц: {lines}. Соединено предложений, разорванных на границе страниц: {joined}.',
  'kb.issue.control_removed': 'Страницы удалены',
  'kb.issue.control_removed.b': 'Удалены страницы истории версий и утверждения: {pages}.',
  'kb.issue.internal_refs': 'Внутренние пути к файлам',
  'kb.issue.internal_refs.b': 'Найдено внутренних путей к файлам: {count}. Для сотрудников это нормально; не открывайте этот документ боту.',
  'kb.issue.short': 'Очень мало текста',
  'kb.issue.short.b': 'В документе всего {chars} символов.',

  'kb.fmt.title': 'Файлы-образцы — по одному для каждого формата',
  'kb.fmt.lead': 'Одно и то же содержимое в каждом формате. Каждый образец импортируется как есть, без опции ИИ, — так видно, по какому принципу мы режем файл: на части примерно по 1000 символов, по пустым строкам в TXT и MD, по переносам строк в PDF, DOCX и Excel, а в CSV одна строка — одна запись. Короткий файл — это всего одна-две части.',
  'kb.fmt.pdf': 'Текстовый PDF, а не скан. Читается построчно, поэтому начинайте каждый абзац с того, о чём он.',
  'kb.fmt.docx': 'Абзацы и таблицы по порядку; строка таблицы превращается в «ячейка | ячейка». Начинайте каждый абзац с его темы.',
  'kb.fmt.xlsx': 'Каждый лист построчно, как «ячейка | ячейка»; название листа сохраняется, если листов несколько. Повторяйте предмет в каждой строке (название тарифа в каждой строке тарифа) и избегайте объединённых ячеек.',
  'kb.fmt.txt': 'Пустая строка завершает тему. Заголовок пишите прямо над его текстом, без пустой строки между ними.',
  'kb.fmt.md': 'Как в TXT: пустая строка завершает тему; каждый «## заголовок» должен стоять прямо над своим текстом.',
  'kb.fmt.csv': 'Первая строка — заголовки столбцов. Каждая следующая строка становится одной записью, по строке «заголовок: значение» на столбец. Лучше всего для вопросов и ответов.',
  'kb.fmt.csv2': 'Больше двух столбцов работает так же: одна запись на строку, поэтому каждая строка должна быть понятна сама по себе.',
  'kb.fmt.get': 'Скачать',
  'kb.fmt.csv2.label': 'CSV (таблица)',
  'kb.fmt.ru': 'Образцы на английском и грузинском языках; русский текст импортируется точно так же.',
};
