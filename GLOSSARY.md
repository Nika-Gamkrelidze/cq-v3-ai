# CQ v3 AI

The words CQ uses for the people, places and AI help around a customer organisation's
contact centre: who asks, who answers, and what the answers are built from.

## People and places

**Workspace**:
One customer organisation's own space in CQ: its knowledge base, rubric, bot settings, users
and usage.
_Avoid_: Tenant (fine in code, not in conversation), client, account

**Operator**:
A person at the customer organisation who talks to customers by chat or phone.
_Avoid_: Agent (in a call recording the operator is the "agent" speaker; keep that word for the
transcript), user, staff member

**Customer**:
The person who contacts the workspace's organisation for help.
_Avoid_: Client, end user, caller (a caller is a customer on the phone)

**Superadmin**:
The CommuniQ person who runs CQ for every workspace.
_Avoid_: Admin, operator (an operator is a workspace's person, never CommuniQ's)

## Knowledge

**Knowledge base**:
The documents a workspace has given CQ, which every AI answer for that workspace is built from.
_Avoid_: KB articles, wiki, FAQ (an FAQ is one kind of document in it)

**Internal document**:
A knowledge-base document that staff and operators may read but the public bot never quotes.
_Avoid_: Private document, hidden document

**Public document**:
A knowledge-base document the workspace has shared with the bot.
_Avoid_: Published article

**Source**:
A passage of a knowledge-base document shown under an answer so the reader can check it.
_Avoid_: Citation, reference, evidence

## AI help

**Bot**:
CQ answering customers directly in a chat, from public documents only.
_Avoid_: Autopilot (the switch that turns the bot on), chatbot, assistant

**Copilot**:
Reply drafts CQ writes for an operator inside a customer chat that the chat system shares with
CQ.
_Avoid_: Suggestions, assistant

**Ask the KB**:
An operator's own question to the knowledge base, typed or pasted, answered from all of the
workspace's documents; no customer conversation is shared with CQ.
_Avoid_: Copilot, KB search, KB chat

**Reply**:
The part of an Ask the KB answer written for the customer: in the customer's language, as long
as the answer needs, ready to paste into a chat or read aloud on a call.
_Avoid_: Draft (drafts belong to the Copilot), response, answer text

**AI summary**:
The Reply and the Operator steps of an Ask the KB answer, written by AI from the passages the
search found. A workspace owner can switch it off; the operator then gets only the found passages,
no AI is called, and nothing an AI wrote can reach a customer.
_Avoid_: Summarisation, answer generation

**Operator steps**:
The part of an Ask the KB answer that tells the operator what to do; never sent to the customer.
_Avoid_: Internal note, instructions

**Unanswered question**:
An Ask the KB question the knowledge base had no answer for; it shows the workspace what is
missing from its documents.
_Avoid_: Failed question, gap, miss

**Chat connection**:
The credential a workspace's chat or contact-centre system uses to reach CQ's AI help, given
to each workspace separately and never able to change the knowledge base.
_Avoid_: Integration key, API key (an API key is a workspace's full-access key)
