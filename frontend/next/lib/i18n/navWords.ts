/* What is ON each screen, for the sidebar's search box (`navk.` + the node's id).
   =========================================================================
   Never shown. `searchNav` (lib/nav.ts) matches these beside a screen's name, so typing
   "kill switch" finds Bot control and "IP" finds Visitors & limits, although neither word is
   in a tab's name.

   One comma-separated line per screen, per language. Write what a person would TYPE to find
   the screen: the things on it, by the names the screen itself uses, and the everyday word
   when the screen uses a technical one. All three languages are searched whatever the
   language on screen (the one on screen counts for more), so a product name such as PDF or
   Excel is listed once, in English.

   When a screen gains a feature worth finding, add its word here. When a screen is added to
   `lib/nav.ts`, `lib/__tests__/nav.test.mts` fails until it has a line in all three. */

import type { Dict } from './index';

export const en: Dict = {
  'navk.workspace.kb.documents': 'document list, edit a document, share with the bot, visibility, tags, delete, bulk actions, documents, knowledge, KB, policies, facts, overview, statistics, numbers, embedding, settings in use',
  'navk.workspace.kb.import': 'upload, add a document, PDF, Word, DOCX, Excel, XLSX, CSV, paste text, sample files, scan before import, AI restructure',
  'navk.workspace.kb.chunks': 'pieces, passages, edit a piece',
  'navk.workspace.kb.retrieval': 'playground, try a question, search test, match score',
  'navk.workspace.kb.ask': 'operator answers, access key, API key, unanswered questions, AI summary',
  'navk.workspace.kb.maint': 'export, download, JSON, CSV, re-embed, rebuild the index, duplicates, activity, same document twice, exact copy, similar documents, log, audit, imports, who changed what',
  'navk.workspace.analyze': 'upload a recording, audio, transcript, fact-check, tone, summary, score, scorecard, CRM form, all at once',
  'navk.workspace.bulk': 'many calls, batch, economy, half price, runs, how long audio is kept',
  'navk.workspace.rubric': 'scoring, dimensions, weights, guidance, scorecard',
  'navk.workspace.crm': 'form fields, options, import, export, Excel, primary form',
  'navk.workspace.sentiment': 'tone, politeness, voice tone, guidance',
  'navk.workspace.transcription': 'speech to text, key terms, audio format, language',
  'navk.workspace.ai': 'provider key, own key, model, connection',
  'navk.workspace.health': 'knowledge base suggestions, proposals, accept, decline, curation',
  'navk.workspace.bot': 'chat bot, autopilot, greeting, refusal, hand over to a person, opening hours, answer policy, off-topic, answer engine, Briano, test chat, copilot',
  'navk.workspace.history': 'past recordings, summaries, results, open a call',

  'navk.account.analyse': 'upload a recording, transcript, summary',
  'navk.account.tts': 'speech, voice, generate audio',
  'navk.account.convert': 'audio format, MP3, WAV, FLAC',
  'navk.account.history': 'past recordings, results',
  'navk.account.rubric': 'scoring, dimensions, weights',
  'navk.account.profile': 'password, e-mail, name, my limits',

  'navk.console.tenants': 'workspaces, customers, create a workspace, API key, rotate key, workspace users, open report, superadmin, operator, platform settings',
  'navk.console.users': 'registered accounts, sign-in history, IP address, limits, reset password, tokens, cost',
  'navk.console.anon': 'visitors, IP address, block an address, daily limit, quota, spend cap, speech limits, characters, recording length, minutes, rules',
  'navk.console.defrubric': 'default scoring, dimensions, weights',
  'navk.console.defcrm': 'default form, fields',
  'navk.console.defbot': 'default greeting, refusal, chat model, rate limits, AI notice',
  'navk.console.ai': 'connections, Anthropic, OpenAI, Gemini, ElevenLabs, API key, test connection, default model, voices, embeddings, text to speech voices, voice list, listen to a voice, embedding model, dimension, provider',
  'navk.console.analysis': 'storage, integrations, transcription defaults, analysis instructions, test connection, retention, how long audio is kept, delete recordings',
  'navk.console.bot': 'kill switch, emergency stop, stop the bot, autopilot, chat connections, integration key, scopes',

  'navk.usage.overview': 'by workspace, by model, by provider, by IP address, cost per day, chart, tokens, cost, billing, spend, dollars',
  'navk.usage.features': 'cost by feature, what each feature costs, cost per call, cost per recording, cost per audio minute, share of cost, most expensive, ranking, runs, bulk run, intake day, source, origin, export, CSV, price making, unit cost',
  'navk.usage.calls': 'call log, every AI call, IP address, failed calls, recordings, tokens per recording, cost per recording, analysers, chat bot, conversations, questions, chat bot cost',
  'navk.usage.prices': 'price list, markup, official prices, USD, margin, models with no price',
  'navk.aicfg': 'provider per workspace, model per workspace, speech to text, text to speech, assign a connection',
  'navk.noc.live': 'now, board, monitoring, status, AI providers, network, packet loss, worker, certificate',
  'navk.noc.trends': 'health, server health, server, CPU, memory, disk, load, load per workspace',
  'navk.noc.history': 'past days, incidents, timeline',

  'navk.home': 'public page, try it',
  'navk.home.tts': 'voice, generate speech, read text aloud',
  'navk.home.stt': 'transcribe, upload audio, transcript',
  'navk.home.sentiment': 'tone, emotions',
  'navk.home.convert': 'audio format, MP3, WAV, FLAC',
  'navk.editor': 'cut, trim, waveform, record, export audio',
};

export const ka: Dict = {
  'navk.workspace.kb.documents': 'დოკუმენტების სია, დოკუმენტის შეცვლა, ბოტთან გაზიარება, ხილვადობა, თეგები, წაშლა, დოკუმენტები, ცოდნა, წესები, ფაქტები, მიმოხილვა, სტატისტიკა, რიცხვები, მოქმედი პარამეტრები',
  'navk.workspace.kb.import': 'ატვირთვა, დოკუმენტის დამატება, ტექსტის ჩასმა, ნიმუში ფაილები, შემოწმება იმპორტამდე, AI დალაგება',
  'navk.workspace.kb.chunks': 'ნაწილები, ფრაგმენტები, ნაწილის შეცვლა',
  'navk.workspace.kb.retrieval': 'კითხვის ცდა, ძებნის შემოწმება, დამთხვევის ქულა',
  'navk.workspace.kb.ask': 'ოპერატორის პასუხები, წვდომის გასაღები, უპასუხო კითხვები, AI შეჯამება',
  'navk.workspace.kb.maint': 'ექსპორტი, ჩამოტვირთვა, ინდექსის თავიდან აგება, დუბლიკატები, აქტივობა, ერთი დოკუმენტი ორჯერ, ზუსტი ასლი, მსგავსი დოკუმენტები, ჟურნალი, იმპორტები, ვინ რა შეცვალა',
  'navk.workspace.analyze': 'ჩანაწერის ატვირთვა, აუდიო, ტრანსკრიპტი, ფაქტების შემოწმება, ტონი, შეჯამება, შეფასება, CRM ფორმა, ყველაფერი ერთად',
  'navk.workspace.bulk': 'ბევრი ზარი, პაკეტი, ეკონომიური რეჟიმი, ნახევარი ფასი, გაშვებები, აუდიოს შენახვის ვადა',
  'navk.workspace.rubric': 'შეფასება, კრიტერიუმები, წონები, მითითებები, ქულები',
  'navk.workspace.crm': 'ფორმის ველები, ვარიანტები, იმპორტი, ექსპორტი, მთავარი ფორმა',
  'navk.workspace.sentiment': 'ტონი, თავაზიანობა, ხმის ტონი, მითითებები',
  'navk.workspace.transcription': 'ხმის ტექსტად გადაყვანა, საკვანძო სიტყვები, აუდიოს ფორმატი, ენა',
  'navk.workspace.ai': 'პროვაიდერის გასაღები, საკუთარი გასაღები, მოდელი, კავშირი',
  'navk.workspace.health': 'ცოდნის ბაზის შეთავაზებები, დამტკიცება, უარყოფა',
  'navk.workspace.bot': 'ჩატბოტი, ავტოპილოტი, მისალმება, უარი, ადამიანზე გადაცემა, სამუშაო საათები, პასუხის წესი, სხვა თემა, საცდელი ჩატი',
  'navk.workspace.history': 'ძველი ჩანაწერები, შეჯამებები, შედეგები, ზარის გახსნა',

  'navk.account.analyse': 'ჩანაწერის ატვირთვა, ტრანსკრიპტი, შეჯამება',
  'navk.account.tts': 'მეტყველება, ხმა, აუდიოს გენერაცია',
  'navk.account.convert': 'აუდიოს ფორმატი',
  'navk.account.history': 'ძველი ჩანაწერები, შედეგები',
  'navk.account.rubric': 'შეფასება, კრიტერიუმები, წონები',
  'navk.account.profile': 'პაროლი, ელფოსტა, სახელი, ჩემი ლიმიტები',

  'navk.console.tenants': 'სამუშაო სივრცეები, კლიენტები, ახალი სივრცე, API გასაღები, გასაღების შეცვლა, სივრცის მომხმარებლები, ანგარიშის გახსნა, სუპერადმინი, ოპერატორი, პლატფორმის პარამეტრები',
  'navk.console.users': 'რეგისტრირებული ანგარიშები, შესვლების ისტორია, IP მისამართი, ლიმიტები, პაროლის განულება, ტოკენები, ხარჯი',
  'navk.console.anon': 'ვიზიტორები, IP მისამართი, მისამართის დაბლოკვა, დღიური ლიმიტი, ხარჯის ზღვარი, ხმის გენერაციის ლიმიტები, სიმბოლოები, ჩანაწერის ხანგრძლივობა, წუთები, წესები',
  'navk.console.defrubric': 'ნაგულისხმევი შეფასება, კრიტერიუმები, წონები',
  'navk.console.defcrm': 'ნაგულისხმევი ფორმა, ველები',
  'navk.console.defbot': 'ნაგულისხმევი მისალმება, უარი, ჩატის მოდელი, სიხშირის ლიმიტები, AI შეტყობინება',
  'navk.console.ai': 'კავშირები, API გასაღები, კავშირის შემოწმება, ნაგულისხმევი მოდელი, ხმები, ემბედინგები, ხმების სია, ხმის მოსმენა, ემბედინგის მოდელი, განზომილება, პროვაიდერი',
  'navk.console.analysis': 'შენახვა, ინტეგრაციები, ტრანსკრიფციის ნაგულისხმევი პარამეტრები, ანალიზის ინსტრუქციები, კავშირის შემოწმება, შენახვის ვადა, რამდენ ხანს ინახება აუდიო, ჩანაწერების წაშლა',
  'navk.console.bot': 'გადაუდებელი გაჩერება, ბოტის გაჩერება, ავტოპილოტი, ჩატის კავშირები, ინტეგრაციის გასაღები',

  'navk.usage.overview': 'სივრცეების მიხედვით, მოდელების მიხედვით, პროვაიდერების მიხედვით, IP მისამართების მიხედვით, დღიური ხარჯი, გრაფიკი, ტოკენები, ხარჯი, ბილინგი, დოლარი',
  'navk.usage.features': 'ხარჯი ფუნქციების მიხედვით, რა ღირს თითოეული ფუნქცია, ხარჯი ერთ მოთხოვნაზე, ხარჯი ჩანაწერზე, ხარჯი აუდიოს წუთზე, წილი, ყველაზე ძვირი, გაშვებები, ჯგუფური გაშვება, წყარო, ექსპორტი, CSV, ფასის დადგენა',
  'navk.usage.calls': 'ჟურნალი, ყველა AI მოთხოვნა, IP მისამართი, წარუმატებელი მოთხოვნები, ჩანაწერები, ტოკენები ჩანაწერზე, ჩანაწერის ფასი, ანალიზატორები, ჩატ-ბოტი, საუბრები, კითხვები, ჩატბოტის ხარჯი',
  'navk.usage.prices': 'ფასების სია, ფასნამატი, ოფიციალური ფასები, მოგება, მოდელები ფასის გარეშე',
  'navk.aicfg': 'პროვაიდერი სივრცისთვის, მოდელი სივრცისთვის, კავშირის მინიჭება',
  'navk.noc.live': 'ახლა, დაფა, მონიტორინგი, სტატუსი, AI პროვაიდერები, ქსელი, პაკეტების დანაკარგი, სერტიფიკატი',
  'navk.noc.trends': 'მდგომარეობა, სერვერის მდგომარეობა, სერვერი, მეხსიერება, დისკი, დატვირთვა, დატვირთვა სივრცეების მიხედვით',
  'navk.noc.history': 'წინა დღეები, ინციდენტები, დროის ხაზი',

  'navk.home': 'საჯარო გვერდი, სცადეთ',
  'navk.home.tts': 'ხმა, მეტყველების გენერაცია, ტექსტის წაკითხვა',
  'navk.home.stt': 'ტრანსკრიფცია, აუდიოს ატვირთვა, ტრანსკრიპტი',
  'navk.home.sentiment': 'ტონი, ემოციები',
  'navk.home.convert': 'აუდიოს ფორმატი',
  'navk.editor': 'მოჭრა, ტალღა, ჩაწერა, აუდიოს ექსპორტი',
};

export const ru: Dict = {
  'navk.workspace.kb.documents': 'список документов, изменить документ, показать боту, видимость, теги, удалить, документы, знания, правила, факты, обзор, статистика, цифры, действующие параметры',
  'navk.workspace.kb.import': 'загрузка, добавить документ, вставить текст, примеры файлов, проверка перед импортом, упорядочить с ИИ',
  'navk.workspace.kb.chunks': 'части, фрагменты, изменить часть',
  'navk.workspace.kb.retrieval': 'пробный вопрос, проверка поиска, оценка совпадения',
  'navk.workspace.kb.ask': 'ответы оператору, ключ доступа, вопросы без ответа, сводка ИИ',
  'navk.workspace.kb.maint': 'экспорт, скачать, пересоздать индекс, дубликаты, активность, один документ дважды, точная копия, похожие документы, журнал, импорты, кто что изменил',
  'navk.workspace.analyze': 'загрузить запись, аудио, расшифровка, проверка фактов, тон, сводка, оценка, форма CRM, всё сразу',
  'navk.workspace.bulk': 'много звонков, пакет, экономный режим, полцены, запуски, срок хранения аудио',
  'navk.workspace.rubric': 'оценка, критерии, веса, указания, баллы',
  'navk.workspace.crm': 'поля формы, варианты, импорт, экспорт, основная форма',
  'navk.workspace.sentiment': 'тон, вежливость, тон голоса, указания',
  'navk.workspace.transcription': 'распознавание речи, ключевые слова, формат аудио, язык',
  'navk.workspace.ai': 'ключ провайдера, свой ключ, модель, подключение',
  'navk.workspace.health': 'предложения для базы знаний, принять, отклонить',
  'navk.workspace.bot': 'чат-бот, автопилот, приветствие, отказ, передать человеку, часы работы, правило ответа, посторонние темы, пробный чат',
  'navk.workspace.history': 'прошлые записи, сводки, результаты, открыть звонок',

  'navk.account.analyse': 'загрузить запись, расшифровка, сводка',
  'navk.account.tts': 'речь, голос, создать аудио',
  'navk.account.convert': 'формат аудио',
  'navk.account.history': 'прошлые записи, результаты',
  'navk.account.rubric': 'оценка, критерии, веса',
  'navk.account.profile': 'пароль, почта, имя, мои лимиты',

  'navk.console.tenants': 'организации, клиенты, создать организацию, ключ API, сменить ключ, пользователи организации, открыть отчёт, суперадмин, оператор, настройки платформы',
  'navk.console.users': 'зарегистрированные аккаунты, история входов, IP-адрес, лимиты, сброс пароля, токены, стоимость',
  'navk.console.anon': 'посетители, IP-адрес, заблокировать адрес, дневной лимит, предел расходов, лимиты озвучки, символы, длина записи, минуты, правила',
  'navk.console.defrubric': 'оценка по умолчанию, критерии, веса',
  'navk.console.defcrm': 'форма по умолчанию, поля',
  'navk.console.defbot': 'приветствие по умолчанию, отказ, модель чата, ограничения частоты, уведомление об ИИ',
  'navk.console.ai': 'подключения, ключ API, проверка подключения, модель по умолчанию, голоса, эмбеддинги, список голосов, прослушать голос, модель эмбеддингов, размерность, провайдер',
  'navk.console.analysis': 'хранение, интеграции, транскрипция по умолчанию, инструкции анализа, проверка подключения, срок хранения, сколько хранится аудио, удаление записей',
  'navk.console.bot': 'аварийная остановка, остановить бота, автопилот, подключения чата, ключ интеграции',

  'navk.usage.overview': 'по организациям, по моделям, по провайдерам, по IP-адресам, расходы по дням, график, токены, стоимость, биллинг, расходы, доллары',
  'navk.usage.features': 'расходы по функциям, сколько стоит каждая функция, стоимость вызова, стоимость записи, стоимость минуты аудио, доля расходов, самое дорогое, запуски, массовый запуск, источник, экспорт, CSV, расчёт цен',
  'navk.usage.calls': 'журнал, каждый вызов ИИ, IP-адрес, неудачные вызовы, записи, токены на запись, стоимость записи, анализаторы, чат-бот, диалоги, вопросы, расходы чат-бота',
  'navk.usage.prices': 'прайс-лист, наценка, официальные цены, маржа, модели без цены',
  'navk.aicfg': 'провайдер для организации, модель для организации, назначить подключение',
  'navk.noc.live': 'сейчас, табло, мониторинг, статус, провайдеры ИИ, сеть, потери пакетов, сертификат',
  'navk.noc.trends': 'состояние, состояние сервера, сервер, память, диск, нагрузка, нагрузка по организациям',
  'navk.noc.history': 'прошлые дни, инциденты, шкала времени',

  'navk.home': 'публичная страница, попробовать',
  'navk.home.tts': 'голос, озвучить текст, синтез речи',
  'navk.home.stt': 'расшифровать, загрузить аудио, расшифровка',
  'navk.home.sentiment': 'тон, эмоции',
  'navk.home.convert': 'формат аудио',
  'navk.editor': 'обрезать, волна, записать, экспорт аудио',
};
