/* The registered-account page (ac.*) — `account.html` → `/account`.

   Everything on that page that is not shared chrome, the workbench or the TTS panel: the
   sign-in and sign-up forms, the recordings list, per-account limits and the account's own
   settings. The page also reads `tts.*`, `wb.*` and `f.*`, which live in their own modules
   because `index.html` and the workbench read them too. */

import type { Dict } from '../index';

export const en: Dict = {
  'ac.gate.heading': 'Your CommuniQ account',
  'ac.gate.signin': 'Sign in',
  'ac.gate.register': 'Create account',
  'ac.gate.istenant': 'Workspace account — opening your portal…',
  'ac.gate.isadmin': 'Operator account — opening the console…',

  'ac.f.email': 'Email',
  'ac.f.signinid': 'Email or username',
  'ac.f.name': 'Display name',
  'ac.f.name.hint': 'Optional — the name shown in the header.',
  'ac.f.curpw': 'Current password',
  'ac.f.newpw': 'New password',
  'ac.f.pw2': 'Repeat the new password',

  'ac.reg.pwhint': 'At least 8 characters.',
  'ac.reg.bademail': 'Enter a valid email address.',
  'ac.reg.shortpw': 'The password must be at least 8 characters.',
  'ac.reg.closed': 'New sign-ups are closed at the moment.',
  'ac.reg.dup': 'An account with this email already exists.',
  'ac.reg.done': 'Account created.',

  'ac.disabled': 'This account has been switched off. Nothing can be run until an operator turns it back on.',

  'ac.tab.profile': 'Profile',

  'ac.hist.recordings': 'Recordings',
  'ac.hist.summaries': 'Summaries',
  'ac.hist.tts': 'Speech clips',
  'ac.hist.conversions': 'Conversions',
  'ac.hist.none.rec': 'No recordings yet.',
  'ac.hist.none.tts': 'No speech clips yet.',
  'ac.hist.none.conv': 'No conversions yet.',
  'ac.hist.play': 'Play',
  'ac.hist.gone': 'No longer stored',
  'ac.hist.expired': 'Expired',
  'ac.hist.left.d': '{n} day(s) left',
  'ac.hist.left.h': '{n} hour(s) left',
  'ac.hist.left.m': '{n} minute(s) left',
  'ac.hist.noanalyse': 'Analysis is switched off for this account.',

  'ac.th.files': 'Files',
  'ac.th.expires': 'Expires',

  'ac.rub.default': 'You are looking at the default rubric. Saving it creates your own copy, which you can then change freely.',
  'ac.rub.defaultver': 'Default rubric',

  'ac.pf.heading': 'Profile',
  'ac.pf.saved': 'Profile saved.',
  'ac.pf.pw': 'Change password',
  'ac.pf.pw.change': 'Change password',
  'ac.pf.pw.needcur': 'Enter your current password.',
  'ac.pf.pw.mismatch': 'The two new passwords do not match.',
  'ac.pf.pw.badcur': 'The current password is incorrect.',
  'ac.pf.pw.done': 'Password changed.',
  'ac.pf.usage': 'Today',
  'ac.pf.of': '{used} of {max}',
  'ac.pf.nolimit': 'no limit',
  'ac.pf.maxupload': 'Largest upload',
  'ac.pf.features': 'Available on this account',

  'ac.cv.expires': 'Download available — {when}.',
};

export const ka: Dict = {
  'ac.gate.heading': 'თქვენი CommuniQ ანგარიში',
  'ac.gate.signin': 'შესვლა',
  'ac.gate.register': 'ანგარიშის შექმნა',
  'ac.gate.istenant': 'სამუშაო სივრცის ანგარიში — იხსნება თქვენი პორტალი…',
  'ac.gate.isadmin': 'ოპერატორის ანგარიში — იხსნება კონსოლი…',

  'ac.f.email': 'ელფოსტა',
  'ac.f.signinid': 'ელფოსტა ან მომხმარებელი',
  'ac.f.name': 'საჩვენებელი სახელი',
  'ac.f.name.hint': 'არასავალდებულო — სახელი, რომელიც თავსართში გამოჩნდება.',
  'ac.f.curpw': 'მიმდინარე პაროლი',
  'ac.f.newpw': 'ახალი პაროლი',
  'ac.f.pw2': 'გაიმეორეთ ახალი პაროლი',

  'ac.reg.pwhint': 'სულ მცირე 8 სიმბოლო.',
  'ac.reg.bademail': 'შეიყვანეთ სწორი ელფოსტის მისამართი.',
  'ac.reg.shortpw': 'პაროლი უნდა შეიცავდეს სულ მცირე 8 სიმბოლოს.',
  'ac.reg.closed': 'ახალი რეგისტრაცია ამჟამად დახურულია.',
  'ac.reg.dup': 'ამ ელფოსტით ანგარიში უკვე არსებობს.',
  'ac.reg.done': 'ანგარიში შეიქმნა.',

  'ac.disabled': 'ეს ანგარიში გამორთულია. ვერაფერს გაუშვებთ, სანამ ოპერატორი ხელახლა არ ჩართავს.',

  'ac.tab.profile': 'პროფილი',

  'ac.hist.recordings': 'ჩანაწერები',
  'ac.hist.summaries': 'შეჯამებები',
  'ac.hist.tts': 'გახმოვანებული კლიპები',
  'ac.hist.conversions': 'კონვერტაციები',
  'ac.hist.none.rec': 'ჯერ არ არის ჩანაწერი.',
  'ac.hist.none.tts': 'ჯერ არ არის გახმოვანებული კლიპი.',
  'ac.hist.none.conv': 'ჯერ არ არის კონვერტაცია.',
  'ac.hist.play': 'დაკვრა',
  'ac.hist.gone': 'აღარ ინახება',
  'ac.hist.expired': 'ვადა ამოიწურა',
  'ac.hist.left.d': 'დარჩა {n} დღე',
  'ac.hist.left.h': 'დარჩა {n} საათი',
  'ac.hist.left.m': 'დარჩა {n} წუთი',
  'ac.hist.noanalyse': 'ამ ანგარიშისთვის ანალიზი გამორთულია.',

  'ac.th.files': 'ფაილები',
  'ac.th.expires': 'ვადა',

  'ac.rub.default': 'ხედავთ ნაგულისხმევ რუბრიკას. შენახვისას შეიქმნება თქვენი საკუთარი ასლი, რომლის შეცვლაც თავისუფლად შეგიძლიათ.',
  'ac.rub.defaultver': 'ნაგულისხმევი რუბრიკა',

  'ac.pf.heading': 'პროფილი',
  'ac.pf.saved': 'პროფილი შენახულია.',
  'ac.pf.pw': 'პაროლის შეცვლა',
  'ac.pf.pw.change': 'პაროლის შეცვლა',
  'ac.pf.pw.needcur': 'შეიყვანეთ მიმდინარე პაროლი.',
  'ac.pf.pw.mismatch': 'ახალი პაროლები ერთმანეთს არ ემთხვევა.',
  'ac.pf.pw.badcur': 'მიმდინარე პაროლი არასწორია.',
  'ac.pf.pw.done': 'პაროლი შეიცვალა.',
  'ac.pf.usage': 'დღეს',
  'ac.pf.of': '{used} / {max}',
  'ac.pf.nolimit': 'ლიმიტის გარეშე',
  'ac.pf.maxupload': 'ატვირთვის მაქსიმალური ზომა',
  'ac.pf.features': 'ხელმისაწვდომია ამ ანგარიშზე',

  'ac.cv.expires': 'ჩამოტვირთვა ხელმისაწვდომია — {when}.',
};

export const ru: Dict = {
  'ac.gate.heading': 'Ваш аккаунт CommuniQ',
  'ac.gate.signin': 'Вход',
  'ac.gate.register': 'Создать аккаунт',
  'ac.gate.istenant': 'Рабочее пространство — открываем ваш портал…',
  'ac.gate.isadmin': 'Учётная запись оператора — открываем консоль…',

  'ac.f.email': 'Электронная почта',
  'ac.f.signinid': 'Эл. почта или имя пользователя',
  'ac.f.name': 'Отображаемое имя',
  'ac.f.name.hint': 'Необязательно — имя, которое видно в шапке.',
  'ac.f.curpw': 'Текущий пароль',
  'ac.f.newpw': 'Новый пароль',
  'ac.f.pw2': 'Повторите новый пароль',

  'ac.reg.pwhint': 'Не менее 8 символов.',
  'ac.reg.bademail': 'Введите корректный адрес электронной почты.',
  'ac.reg.shortpw': 'Пароль должен содержать не менее 8 символов.',
  'ac.reg.closed': 'Регистрация сейчас закрыта.',
  'ac.reg.dup': 'Аккаунт с такой почтой уже существует.',
  'ac.reg.done': 'Аккаунт создан.',

  'ac.disabled': 'Этот аккаунт отключён. Ничего запустить не получится, пока оператор не включит его снова.',

  'ac.tab.profile': 'Профиль',

  'ac.hist.recordings': 'Записи',
  'ac.hist.summaries': 'Сводки',
  'ac.hist.tts': 'Озвученные фрагменты',
  'ac.hist.conversions': 'Конвертации',
  'ac.hist.none.rec': 'Записей пока нет.',
  'ac.hist.none.tts': 'Озвученных фрагментов пока нет.',
  'ac.hist.none.conv': 'Конвертаций пока нет.',
  'ac.hist.play': 'Воспроизвести',
  'ac.hist.gone': 'Больше не хранится',
  'ac.hist.expired': 'Срок истёк',
  'ac.hist.left.d': 'Осталось {n} дн.',
  'ac.hist.left.h': 'Осталось {n} ч.',
  'ac.hist.left.m': 'Осталось {n} мин.',
  'ac.hist.noanalyse': 'Анализ для этого аккаунта отключён.',

  'ac.th.files': 'Файлы',
  'ac.th.expires': 'Срок',

  'ac.rub.default': 'Вы смотрите рубрику по умолчанию. При сохранении создастся ваша собственная копия, которую можно менять как угодно.',
  'ac.rub.defaultver': 'Рубрика по умолчанию',

  'ac.pf.heading': 'Профиль',
  'ac.pf.saved': 'Профиль сохранён.',
  'ac.pf.pw': 'Смена пароля',
  'ac.pf.pw.change': 'Сменить пароль',
  'ac.pf.pw.needcur': 'Введите текущий пароль.',
  'ac.pf.pw.mismatch': 'Новые пароли не совпадают.',
  'ac.pf.pw.badcur': 'Текущий пароль неверен.',
  'ac.pf.pw.done': 'Пароль изменён.',
  'ac.pf.usage': 'Сегодня',
  'ac.pf.of': '{used} из {max}',
  'ac.pf.nolimit': 'без лимита',
  'ac.pf.maxupload': 'Максимальный размер загрузки',
  'ac.pf.features': 'Доступно в этом аккаунте',

  'ac.cv.expires': 'Ссылка на скачивание — {when}.',
};
