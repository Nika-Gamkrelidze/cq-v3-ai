---
name: georgian-tone-words
description: Nika's Georgian words for the tone scale — impolite is უხეში, never უზრდელი or არათავაზიანი
metadata:
  type: feedback
---
The Georgian label for the "impolite" tone is **უხეში** (Nika, 2026-12-09). „უზრდელი“ reads as ill-bred/swearing and was rejected; „არათავაზიანი“ (my first replacement, e10b452) was replaced by Nika's own choice. Because "rude" had been უხეში too, it became **ძალიან უხეში** (my proposal, commit 97b12a2, awaiting his OK) so the six levels stay distinct: თავაზიანი, ნეიტრალური, მშრალი, უხეში, ძალიან უხეში, აგრესიული — in both `rep.tone.*` and `wb.tone.*`.

**Why:** he reads the embedded report as a native speaker; a word with the wrong register is a defect to him.
**How to apply:** any new Georgian UI text about tone uses these words. A fix in a local commit is invisible to him until pushed and deployed — when he reports "still the old word", check `git log origin/main..HEAD` first and say the push is waiting. See [[no-push-without-nika]], [[call-reports]].
