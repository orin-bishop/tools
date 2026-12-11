Teams support triage: manual setup
Dec 10, 2026 · @Orin Bishop
Purpose
The support rotation checks two places each morning instead of about 15 Teams channels. Nothing here uses Copilot or any other AI: it uses features already in Teams and Power Automate, plus small changes to how alerting tools post.
Approved tools: Teams and Power Automate, including the Workflows app in Teams. Copilot features inside them are out of scope: no AI actions, Prompt Copilot steps, AI workflow templates or the Workflows agent. Every flow here is built by hand from standard triggers and actions.
Today, staying current means opening the Sev1, Harness, AMI pipeline, PR failures and deploy channels, plus about ten team and vendor channels. Important events, such as a Sev1 or a pipeline failing on main two days running, sit next to routine noise and are easy to miss.
This setup gives the rotation:
• A personal Support section in the Teams sidebar that shows only channels with unread posts.
• A shared platform-signals channel that receives only events needing action, posted by the tools that create them.
• Written routing rules so everyone agrees what counts as a signal.
• A morning check and handoff routine so nothing depends on one person's memory.
How it fits together
Alerting tools post events that need action straight to platform-signals. The personal Support section covers everything else in the source channels. Keyword flows are an optional extra for a few channels where people post announcements by hand.
Layer 1: Personal Support section
Each person on the rotation sets this up once in their own Teams client. It needs no admin rights and no approvals, and it changes nothing for anyone else.
Build the section
1.  Open Chat. At the top of the list, select More options (...) > Customize view and choose Combined.
2.  Select New items > New section and name it Support.
3.  For each support channel, hover it and select More options (...) > Move to > Support. Dragging it into the section also works.
4.  Open the Support section's sort options and choose Unread only. Read items stay one click away under the section.
5.  Drag the Support section to the top of the list.
A section holds up to 50 chats or channels, so all of the support channels fit. With Unread only on, a channel shows up in the section only when it has something new.
Set notifications by tier
For each channel, hover it and select More options (...) > Channel notifications.
Tier
Example channels
Setting
What you get
Interrupt me
Sev1, platform-signals
All activity, Banner and feed
Desktop banner and an Activity entry for every post
Feed only
Harness, AMI pipeline, deploys
All activity, Only show in feed
An Activity entry, no pop-up
Section only
All other support channels
Mentions & replies
Bold in the Support section; notified only when mentioned
Teams has no built-in keyword alerts, so this layer shows where there is activity, not what it says. Layer 2 handles the events that matter.
Layer 2: Shared platform-signals channel
One standard channel receives only events that need action, posted directly by the tools that create them. The whole rotation watches the same feed, and nobody copies or scrapes messages by hand.
Create the channel
1.  In the platform team, add a standard channel named platform-signals.
2.  Pin a post stating the rule: automated signals and Sev declarations only. Discussion stays in the source channel or the incident thread.
3.  Optional: in Manage channel > Moderation, let only owners start posts and allow bots to post, so the channel stays clean.
4.  Everyone on the rotation sets this channel to the Interrupt me tier (Layer 1).
Feed it from the source tools
Microsoft retired Office 365 Connectors in May 2026. Tool notifications in Teams now arrive through Workflows webhooks or the tool's own Teams app, so adding a second destination is a small change. Pick one option per source:
• Option A: in the source tool. Create a Workflows webhook for platform-signals (the template that posts to a channel when a webhook request is received). Paste its URL as a second Teams destination in the tool's notification rule, filtered to the events in the routing rules below.
• Option B: in the existing Workflow. Open the Workflow that already receives the tool's webhook. Add a condition (for example, branch is main or master and status is failed) and a second Post card in a chat or channel action that targets platform-signals. This is one more step in a flow that already exists, not a new flow.
Use option A when the tool can filter events itself. Use option B when it can't.
What every signal post carries
• The source tool and pipeline or service name
• What happened (failed, published, deployed, declared)
• Branch or environment
• A link to the run, release or incident
Workflows webhooks post as the Workflows bot, not under each tool's own name, so the tool name belongs in the card text.
Routing rules
A post goes to platform-signals only if someone on support should act on it or know about it today. Everything else stays in its source channel. The technical lead and the customer agree this table before any source is wired up.
Source
Sends to platform-signals
Stays in its own channel
Urgency
Sev1 / incidents
Sev1 or Sev2 declared; Sev resolved
Incident discussion and updates
Real time
CI and PR pipelines
Any failure on main or master, sample apps included
PR-branch failures, passing runs
Real time
AMI pipeline
New AMI published, with name and version
Build logs, retries
Morning check
Deploys
Production deploys, succeeded or failed
Dev and test deploys
Morning check
Harness and vendor channels
Deprecations, breaking changes, maintenance windows
General discussion
Morning check
Other support channels
To fill in per channel
To fill in
 
Rules that apply to every source:
• Repeat failures on main. If the same pipeline shows a failure on main in platform-signals on two mornings running, support opens a ticket with the owning team and records it in the handoff.
• Every signal links to its source. A post without a link to the run, release or incident gets fixed at the source.
• Signals stay quiet. If platform-signals gets more than people can read in the morning check, tighten the filter at the source rather than adding another channel.
• Changes go through the table. Anyone can propose a new signal; it is added here first, then wired up.
Layer 3 (optional): Keyword forwarding
Use this only for two or three channels where important news arrives as messages people type, such as vendor or Harness announcements. Teams has no built-in keyword alerts, so this needs a small Workflows (Power Automate) flow. Power Automate is approved, so this is ready to build by hand; leave out any AI or Copilot steps.
Build one flow per channel
1.  Open the Workflows app in Teams (or Power Automate) and create a flow from blank.
2.  Trigger: the Microsoft Teams trigger for a new message in a channel. Pick the team and the channel.
3.  Condition: the lowercased message text contains any of sev1, outage, deprecat, breaking change, maintenance window, end of life.
4.  If yes: post a message in platform-signals as the Workflows bot, with the source channel name, the first line of the message and a link to it.
5.  Add the technical lead as co-owner of the flow.
Costs to accept
• One flow per channel. Power Automate can't watch every channel in a team from one flow.
• Bot posts don't forward well. Card posts from bots often arrive with an empty message body, so keep bot-fed channels on Layer 2.
• Thread replies. The trigger fires on new posts. Test whether replies inside a thread trigger it before relying on it for incident updates.
• Ownership. A flow runs under the account that built it. If that person leaves or loses access, the flow stops, so the co-owner matters.
Daily support check
The person on support works through this list each morning, top to bottom. Real-time signals during the day are handled as they arrive.
1.  platform-signals. Read everything since the last check. For each signal, confirm someone owns it or open a ticket.
2.  Repeat failures. Look for the same pipeline failing on main on consecutive days. Raise it with the owning team.
3.  Support section. Open each bold channel, skim it, and let it drop out of the unread view.
4.  Activity feed. Clear @mentions and followed threads.
5.  Handoff note. Record anything still open: active Sevs, repeat failures, items waiting on another team.
Handoff between rotations
Keep one pinned Support handoff post per week in the team's support channel, not in platform-signals. The outgoing person replies with open items at the end of their shift or rotation. The incoming person reads that thread first, then starts the morning check.
Ownership and upkeep
Item
Owner
Upkeep
Support section and notification tiers
Each person on the rotation
One-time setup; update when a channel is added or retired
platform-signals channel and routing rules
Technical lead
Review the routing table monthly
Source notification rules and Workflows
Admin of each tool
Add a rule when a new pipeline or service goes live
Keyword flows, if built
Flow builder, with the technical lead as co-owner
Fix failed runs; reassign when someone leaves
Limits
• No summaries. This cuts down where people look, not what they read. Each signal and each bold channel still needs a human skim.
• Personal views don't transfer. Every person on the rotation builds their own Support section.
• Signals are only as good as the source rules. A new pipeline without a notification rule never reaches platform-signals.
Next steps
[ ] Name the technical lead who owns platform-signals, the routing rules and flow co-ownership.
[ ] List every support channel and fill in the routing table.
[ ] Create platform-signals and set moderation.
[ ] Wire up the first two sources, failures on main and Sev1 declarations, and run them for two weeks before adding more.
[ ] Each person on the rotation builds their Support section.
[ ] If AI is approved later, a scheduled Copilot workflow can summarize the same channels into platform-signals without changing the rest of this setup.
Sources
• Retirement of Office 365 connectors within Microsoft Teams (Microsoft 365 Developer Blog)
• Teams new chat and channels user guide (custom sections, Unread only, 50 sections of 50 conversations)
• Explore the new chat and channels experience in Microsoft Teams
• Power Automate: one flow per channel (Microsoft Q&A)


---

I'll check what Microsoft currently offers natively for this, and whether Claude can connect to your Teams directly, then lay out the options.

Microsoft now has this built in, and it isn't a new tool to maintain. It's one Copilot prompt that runs on a schedule. I'd still split the work in two, because your channels carry two kinds of content.

The Microsoft option: AI workflows in Teams

The Workflows app in Teams now has AI workflows, which run a Copilot prompt on a schedule and do something with the answer. For instance, a user could have Copilot generate a daily briefing each morning and automatically email it at 7:30 am or post it in a Teams channel. That's very close to what you described. The catch is licensing: users will need both the Workflows app in Teams and an active Microsoft 365 Copilot license, and the feature is off by default and requires enabling the Workflows app in Teams, so your Teams admin may need to turn it on.
windowsreport
mc.merill.net

There are two related options:

Scheduled tasks in Copilot Chat (they used to be called scheduled prompts). Same idea, but the answer only goes to you: after a scheduled prompt has run, you'll see chat responses on the left side of the Copilot window, in the Chats section. That's fine if this is just for you. It's not good for a support rotation.
support.microsoft.com
Workflows agent (Frontier) in Copilot. You describe the flow in plain English and it builds it. It supports Recurrence, AI actions, and Prompt Copilot along with Teams, so it's another way to build the same scheduled digest.
support.microsoft.com

One thing that won't work: building a custom Copilot Studio agent and running it on a schedule. The Scheduled Prompt feature in Microsoft 365 Copilot Chat and Teams Workflows can execute on a schedule, but they do not programmatically invoke a Copilot Studio conversational agent.
learn.microsoft.com

How I'd set it up

1. A morning digest written by Copilot. This covers the human conversation: Sev1 threads, Harness announcements, upcoming changes. Set up one AI workflow that runs on weekdays at 7:30 and posts to a "Support Digest" channel in your team. Then whoever is on support reads the same post, and nobody keeps a personal copy running. All the rules live in the prompt, so changing a rule means editing text, not a flow.

2. A real-time path with no AI in it. Sev1s and failures on main shouldn't wait until 7:30, and they shouldn't depend on a summary happening to mention them. Turn notifications to "All activity" for the two or three channels that really matter. Or, if Harness and your CI can send the same alert to a second channel, point that copy at the digest channel. This is where your "one stream channel" idea fits, but only for the important alerts. If you copy everything into it, you've just moved the noise of 15 channels into one.

Starter prompt
Review all posts and replies from the last 24 hours (on Mondays, since Friday 8am)
in these Teams channels: [Team > Channel, Team > Channel, ...], plus the
"Support Digest" channel itself for yesterday's digest.

Write a digest with these sections, in this order:

1. NEEDS ATTENTION
   - Any Sev1/Sev2 that is active or not clearly resolved.
   - Any pipeline on main/master that failed in this window AND was also listed
     as failing in yesterday's digest. Name the pipeline, how many days it's
     been failing, and the latest status. Include sample/demo apps.
   - Any question aimed at platform engineering or support with no reply.
2. SHIPPED: deployments, releases, new AMIs published (name + version).
3. FAILURES: PR/build failures grouped by repo, with counts. Skip any that
   passed on a later run.
4. HEADS-UP: announcements, upcoming changes, deprecations, maintenance windows.
5. QUIET: channels with no activity.

Rules: link every item to its original message. Do not speculate or infer
status that isn't stated. Write "None" for empty sections. Keep it under
25 bullets total.

Including the digest channel in the list is a deliberate trick. The workflow doesn't remember anything between runs, so reading yesterday's digest is how it can notice that a pipeline has been failing on main for two days, with nothing extra for you to maintain.

What to check in the first week
Bot posts. Pipeline and PR notifications usually arrive as bot cards. Check whether the digest actually picks them up. If it doesn't, send those alerts through the real-time path instead.
Completeness. Copilot searches the channels rather than reading every message, so on busy days it can miss things. For the first few days, compare the digest against the channels before you rely on it.
What it can see. It runs as you, so it only sees channels you belong to. Private channels are out: the Workflows app is currently not supported within private channels.
support.microsoft.com

I also checked whether I could run the digest from here. Your Claude account has no Teams connection, and the Microsoft route fits both your "no more tools" goal and your org's approved-tools policy better anyway.

Do you have Microsoft 365 Copilot licenses? If you do, this is about 20 minutes of setup. If you don't, the fallback is Power Automate calling Azure OpenAI, which is the kind of tool you'd end up maintaining.

hmmm we may not be able to use CoPilot... or any AI... I will ask my customer about that... 

but at least we coudl walk through a manual setup...

maybe setup some rules and at least get a single place to check and get updates ???

thoughts ... is anyone elase doing this ??

You can get most of the way there without any AI. The key change is that you stop reading 15 channels and push the filtering upstream to the systems that post the messages. There are three layers, cheapest first.

Layer 1: Your one place to check (10 minutes, no admin needed)

Teams already does this natively. With custom sections, you can bring all relevant conversations on a project or topic together into one place, be it in chats, channels, meetings, Teams bots or AI agents. With up to 50 sections and 50 items per section, your 15 channels fit easily.
techcommunity.microsoft.com

In Chat, switch to the combined view and create a section called "Support" (New items > New section).
Move your 15 channels into it.
Set the section to Unread only and sort it by Most recent. You can set any section to "unread only" which prioritizes unread chats and channels while giving you a shortcut that lets you view read items.
techcommunity.microsoft.com
For the 2–3 channels that can't wait (Sev1, failures on main), set Channel notifications to All activity. Set the rest to "Only show in feed" or off.

Other people use exactly this setup. One Teams user describes putting the channels they need into a section set to unread-only, so channels with unread messages on top and new items are easy to spot without constant notifications.
techcommunity.microsoft.com

The limit is that it's personal. Each person on the rotation has to set it up, and it shows you where to look, not what happened.

Layer 2: A shared "platform-signals" channel fed at the source

This is your "one stream channel" idea, and the timing is good. Microsoft retired Office 365 Connectors in May 2026, so every bot post you get today (Harness, CI, the AMI pipeline) already comes through either a Workflows webhook or the tool's own Teams integration. Sending the important events to a second channel is one extra step:
techcommunity.microsoft.com

Add a second destination in the source tool's notification settings, or
Add a second "post card" step to the existing Workflow that already receives the webhook. That's one more action in a flow you already have, not a new flow.

The rule that keeps it useful: only events that need action go in. If everything goes in, you've rebuilt 15 channels of noise in one place.

The routing rules

This is the part your customer has to agree on. Something like:

Source	Goes to signals channel	Stays in its own channel
Sev1 channel	Sev declared, Sev resolved	Discussion in the incident thread
CI / pipelines	Failure on main/master, including sample apps	PR-branch failures, passing runs
AMI pipeline	New AMI published (name + version)	Build logs, retries
Deploys	Production deploys	Dev/test deploys
Harness / vendor channels	Deprecations, breaking changes, maintenance windows	General chatter

"Failing on main for 2 days" takes care of itself here. If the same failure card shows up in the signals channel two mornings in a row, you'll notice, with no extra logic to build.

Layer 3 (optional): Keyword forwarding for the human channels

Teams has no built-in keyword alerts like Slack does. People regularly ask how to receive a notification if any of my keywords are mentioned in a channel, and the usual answer is a Power Automate flow: "when a new channel message is added" → if it contains "Sev1" / "outage" / "deprecat" → post a link in the signals channel. Two costs to know about:
learn.microsoft.com

If you want this to apply to all channels, you will need to create separate flows for each channel, as Power Automate currently does not support monitoring all channels in one flow.
learn.microsoft.com
Bot posts don't forward well. One user found that a bot's card posts came through with the message body blank, because the bot does not send the messages as plain text. That's another reason to route bot events at the source (Layer 2) and keep keyword flows for human channels only.
forum.asana.com

I'd use this for at most 2–3 channels, or skip it.

What I'd skip: a rules-based "daily digest" flow that lists everything from the past 24 hours. It's buildable, but tracking failures across days needs somewhere to store state, and then it's a tool you maintain, which is what you're trying to avoid.

Is anyone else doing this?

Yes. Keeping alerts separate from discussion and having one curated channel for things that need action is standard practice on SRE and platform teams. Slack shops get help from built-in keyword alerts and channel sections. Teams shops do what's described above: custom sections for the personal view, and source routing or Power Automate for the shared channel.

I can turn the routing rules into a Sheet you fill in with your real 15 channels (owner, what counts as a signal, where it goes) to bring to the customer. Want me to set that up?

write up how we could do this by hand sinc ecopilot seems to be out of scope form now

I'll write this up as a doc you can share with the customer: the manual setup, the routing rules, and a morning checklist for whoever is on support.

Teams support triage: manual setup
Claude Docs
·Only you

Outline is up: Teams support triage: manual setup. Filling in the purpose section now.

I've written the manual setup as a doc you can share with the customer, and none of it needs Copilot or any AI.

The quickest win needs nobody's approval: each person on the support rotation builds a "Support" section in their Teams Chat sidebar with the support channels in it, set to show only unread ones. That's one place to check instead of 15 channels.

The bigger fix is a shared platform-signals channel. Harness, CI, the AMI pipeline and the incident tool post only the events that need action straight into it: failures on main, Sev declarations, new AMIs, production deploys. The doc also has the routing rules table, a five-step morning check, a handoff routine and who owns what.

Two things are still open:

Workflows (Power Automate): ask the customer whether it's allowed. Part of the signals-channel setup and the optional keyword alerts depend on it.
Owner: I marked "platform team lead?" for the signals channel and its rules as a guess, not a decision.

Edit it directly or leave comments and I'll revise.

power autoate is allowed

just no tthe MS stuff w coipoilot

owner.. yeah , usually a TECHNICAL LEAD

I'll update the doc: Power Automate approved with no Copilot features, and the technical lead as owner.

Teams support triage: manual setup
Claude Docs
·Only you

I've updated Teams support triage: manual setup to match.

Power Automate: a new "Approved tools" note near the top says Power Automate and the Workflows app are in, but none of their Copilot features. That means no AI steps, no AI workflow templates and no Workflows agent, so every flow gets built by hand. The keyword-alerts section no longer says to check with the customer first.
Technical lead: they now own the platform-signals channel and the routing rules, agree the rules table with the customer, and co-own any keyword flows. The first next step is now to name that person.

Since Power Automate is allowed, both ways of feeding the signals channel work: in the tool's own notification settings, or by adding a step to the Power Automate flow that already receives its alerts