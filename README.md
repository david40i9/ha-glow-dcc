# UK Smart Meter Statistics for Home Assistant

**Your smart meter's electricity and gas, hour by hour, with the cost: in
Home Assistant's Energy dashboard and on a page of its own.**

![The UK Smart meter page on a computer and a phone: electricity import per day split into off-peak and peak, cost per day and the newest hourly readings, beside the Overview with yesterday's cost and a card per meter](docs/images/hero.png)

<table>
  <tr>
    <td width="33%" align="center" valign="top">
      <a href="docs/images/history.png"><img src="docs/images/thumb-history.png" alt="History tab: use per day by rate, cost per day and the newest hourly readings, for each meter"></a><br>
      <sub><b>History</b>: off-peak and peak, cost, the newest hourly readings</sub>
    </td>
    <td width="33%" align="center" valign="top">
      <a href="docs/images/overview.png"><img src="docs/images/thumb-overview.png" alt="Overview tab: yesterday's cost, a card per meter, and the link to Bright with its activity log"></a><br>
      <sub><b>Overview</b>: yesterday at a glance, and the link to Bright</sub>
    </td>
    <td width="33%" align="center" valign="top">
      <a href="docs/images/phones.png"><img src="docs/images/thumb-phones.png" alt="The page on a phone, in Home Assistant's light and dark themes"></a><br>
      <sub><b>On your phone</b>, light or dark</sub>
    </td>
  </tr>
</table>

<sub>Screenshots use sample data. Click any picture for full size.</sub>

Half-hourly electricity and gas usage and cost from your smart meter, via the
Hildebrand Glowmarkt API (the service behind the **Bright** app), imported into
Home Assistant's Energy dashboard at the time the energy was actually used,
even when Glowmarkt receives the data hours late.

**Works for smart meters in Great Britain** (England, Scotland and Wales) that
send their data over the DCC, the national smart meter network. **Northern
Ireland isn't covered**, because its meters aren't on the DCC.

## Before you start: get a Bright account

This integration reads your data from Bright (Hildebrand's free app), so you
need a Bright account that is connected to your smart meter first.

1. **Create an account** in the Bright app (iPhone or Android), or on the web at
   [glowforhomes.com/register/personal](https://glowforhomes.com/register/personal).
   The same email and password work in both. Only the person who pays the
   energy bill can sign up.
2. **Connect your meter.** On first sign-in Bright prompts you to "Set up Smart
   Meter". It then asks you to confirm you may give consent for your meter's
   data, using details such as the identifier of your current in-home display,
   a recent bill or a payment card (the options vary, so follow what the app
   asks for).
3. **Wait.** Bright says it aims to start collecting your half-hourly data
   within 48 hours. The newest day or two can show sooner, and older history
   fills in over the following days. Wait until the Bright app shows your
   usage before setting this integration up.
4. Use **the same email and password** when this integration asks for them.

Smart meters of the second generation (SMETS2), and first-generation (SMETS1)
meters that have been moved onto the DCC, are the ones that work. If you're not
sure, ask your energy supplier.

**Browser note:** the Bright website has been reported not to work in
**Firefox**. Use the phone app, or Chrome, Edge or Safari, to register and to
check your data.

## Your first 10 minutes

Once your Bright app shows your usage:

1. **Install and restart** (see [Installing](#installing) below), then go to **Settings →
   Devices & services → Add integration → UK Smart Meter Statistics** and sign
   in with your Bright email and password.
2. **Wait a few minutes.** History is fetched in the background, so a long
   history takes longer. The newest day can look incomplete at first because
   Glowmarkt gets meter data hours late.
3. **Add it to the Energy dashboard.** Setup asks whether to do this for you
   (default No). It only adds anything if your dashboard has no grid or gas
   source yet, and never changes one you already have. You can also do it
   later under Configure, or by hand: see
   [Adding it to the Energy dashboard](#adding-it-to-the-energy-dashboard).
   Setup also asks whether to add the **UK Smart meter** page to the sidebar
   (default Yes); you can change this later under Configure.
4. **Enter your tariff** (optional but recommended) under the integration's
   **Configure** button, so cost includes your standing charge.
5. **Check Settings → Repairs** now and then. Data that stops arriving, or
   permission to read your meter running out, shows up there.

## Why another Glow integration?

Yes, there are already several Home Assistant integrations for Glow and
Bright, and some of them paved the way for this one (see [Credits](#credits)).
This one was built because the same problems kept coming up with many of them:

| The problem | What this integration does instead |
|---|---|
| **Late data is lost.** DCC smart meter data reaches Glowmarkt 2 to 8 hours late, often in batches. A sensor that asks for "today so far" and moves on records those readings as zero, or never, so overnight use (cheap-rate charging, heating, batteries) goes missing or lands in the wrong hour. | Writes **long-term statistics stamped with the hour the energy was used**, re-reads the last 7 days on every check so late readings slot in and the totals after them are corrected, and once a day looks further back (30 days by default, up to a year) for readings that arrived very late. |
| **The cost is wrong.** Glowmarkt's half-hourly cost leaves out the standing charge, is often priced from the wrong tariff (a two-rate tariff at one flat rate), and its time-of-use windows run on UTC, an hour out all summer. | Adds the **standing charge**, prices from **your own tariff** if you enter it (one or two rates, dated price changes, off-peak on your clock), and **checks Glowmarkt's cost against your tariff every day**, with a warning if they disagree. |
| **No history.** You start with an empty Energy dashboard. | **Back-fills everything Glowmarkt holds**, back to its first reading, on the first run. |
| **It fails silently.** When a meter stops sending data, or Glowmarkt's permission to read it runs out, the numbers just freeze and nothing tells you. | Raises **warnings in Settings → Repairs**, and the **Link to Bright** section shows whether the connection works, how fresh each meter's data is, when consents run out, and a plain-English **activity log**. |
| **You get sensors, then you're on your own.** You have to build a dashboard, often with chart cards from elsewhere. | Adds a **ready-made page to the sidebar** (pictures at the top), drawn by the integration itself, so there's nothing else to install. |
| **It isn't kept up.** Some are no longer maintained, or never left pre-release, and break as Home Assistant changes. | Actively maintained, with **150+ automated tests**, type checks and Home Assistant's own validation on every change. |

It uses its own domain (`uk_smart_meter_statistics`), so it **runs side by
side** with any other Glow integration and never touches it. That makes it
easy to try alongside what you have and compare. If you want *live*,
second-by-second power, a Glow display (IHD or CAD) with a local MQTT
integration is the better tool, and it can run alongside this one too.

## What it does

- **Energy dashboard history:** half-hourly electricity import, electricity
  export (if your account has an export feed) and gas, written as hourly
  statistics, back-filled to the first reading Glowmarkt holds.
- **Late data filled in:** the last 7 days are re-read every half hour.
- **Cost in £**, including the daily standing charge, from Glowmarkt or from
  your own tariff (one rate or two rates, with dated price changes).
- **Sensors:** today and yesterday (usage and cost), unit rate, standing
  charge, the newest half hour with the last 24 hours for charts, when data
  last arrived, and an estimated meter reading.
- **A "UK Smart meter" page in the sidebar:** charts of each meter's history
  (off-peak and peak, cost, the newest hourly readings), yesterday at a
  glance, and the state of the link to Bright with a plain-English activity
  log. Nothing to set up, nothing else to install.
- **Warnings** in **Settings → Repairs** when data stops arriving, Glowmarkt
  refuses a meter's data, or permission to read your meter is about to run out.

## What it doesn't do

- **No live power.** DCC data is half-hourly and hours late.
- **No real meter reading.** For DCC meters Glowmarkt can't read the number on
  the display, so the meter reading sensor is an estimate from a reading you
  enter (electricity only).
- **No export earnings.** Export cost isn't imported. The Energy dashboard can
  work out earnings itself from your export sensor and your export price.
- **No Agile or other half-hourly-priced tariffs.**
- **One tariff per meter type for the whole account.** A tariff you enter
  applies to that meter (electricity or gas) at every property on your Bright
  account. If two properties are on different tariffs, enter neither, or ignore
  the one you don't need.
- **Can't fill gaps Glowmarkt never receives**, and only re-reads the last 7
  days every poll. History Glowmarkt fills in later than that is picked up by
  the daily re-check of older gaps, within the period you choose (see
  [How far back it looks](#how-far-back-it-looks)).
- **Read-only.** Apart from asking Glowmarkt to fetch new data from the DCC
  each half hour, it never changes your tariff, account or Bright settings.
- **No prepayment balance or top-ups.**

## Constraints

- **Cloud only**, using your Bright app email and password. If Glowmarkt is
  down or slow, imports wait and the next poll tries again.
- **Great Britain smart meters reached through the DCC**, set up in the Bright
  app. Costs are in pounds.
- **Data is hours late**, so "today" starts low and catches up. The "latest
  data" sensor says how far behind it is.
- **Export only if your supplier sends it.** Many accounts have none, and
  others receive it late or in lumps.
- **Hourly history only.** Home Assistant keeps imported history by the hour.
  The "last half hour" sensor carries the last 24 hours of half hours.
- **Permission runs out.** Renew it in the Bright app when Repairs warns you.
- **Glowmarkt's own cost can be wrong** (no standing charge, wrong tariff,
  two-rate times applied on UTC so an hour out in summer). Enter your tariff
  and choose it as the cost source if that matters.
- **First import takes a while:** about 20 seconds per data stream (usage or
  cost) for six months.
- **Home Assistant 2026.10 or later.**

## Terms and fair use

This is an unofficial, free, personal-use tool. It uses your own Bright account
to read your own data through the Glow service, which Hildebrand's terms of use
allow for Glow-compatible apps. Please:

- **Keep it personal.** Hildebrand's terms don't allow commercial use or resale
  of the service. Don't use this for a business or resell its data.
- **Be gentle.** It asks for half-hourly readings every 30 minutes and pauses
  between requests on long history fetches. A longer "Re-check older gaps"
  period means more requests, so leave it short unless you need it.
- **Expect change.** Hildebrand may change limits or block accounts, and the
  integration may stop working. Read their current terms yourself.
- **Revoke consent when you move out.** Their terms ask you to revoke your
  smart meter data consent as soon as possible after moving, in the Bright app
  (or by emailing Hildebrand). "Ignore a property" only stops this integration
  reading it; it does not revoke anything.

## Installing

<!-- ha-marketplace:exclude-start -->
[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=david40i9&repository=ha-glow-dcc&category=integration)

**With the Marketplace (Home Assistant 2026.11 or later) or HACS
(recommended):** search for **UK Smart Meter Statistics**, or use the button
above. Install it and restart Home Assistant. If your HACS doesn't list it yet,
add `https://github.com/david40i9/ha-glow-dcc` as a **custom repository** of
type *Integration* first.

**By hand:** download the newest release from the
[Releases page](https://github.com/david40i9/ha-glow-dcc/releases) (Source code
zip), and copy its `custom_components/uk_smart_meter_statistics` folder into your Home
Assistant `config/custom_components/` folder, so you end up with
`config/custom_components/uk_smart_meter_statistics/manifest.json`. Restart Home Assistant.
<!-- ha-marketplace:exclude-end -->

Then go to **Settings → Devices & services → Add integration**, search for
**UK Smart Meter Statistics** and enter your Bright app email and password. A device appears
for each property. The first import runs in the background, so allow a few
minutes before looking at the statistics.

**Updating:** update in the Marketplace (or HACS), or replace the folder, and
restart. Settings,
tariff and meter readings are kept.

**Coming from Glow DCC 0.1.x:** 0.2.0 has a new internal name
(`uk_smart_meter_statistics`, was `ha_glow_dcc`), so it can't update in place
and nothing carries over. Remove the "Glow DCC" entry, replace the
`custom_components/ha_glow_dcc` folder with this one, restart and add the
integration again. Then:

- History is fetched again under the new statistic names. The old statistics
  stay in your history but stop updating, so switch your Energy dashboard
  sources to the new "Smart meter" ones.
- Entity IDs now start with `smart_meter_`, so update any cards and
  automations that used the old sensors.
- Enter your tariff and meter reading again.

**Removing:** delete the entry under
**Settings → Devices & services**, then the folder (or uninstall in HACS) and
restart. The statistics it wrote stay in your history, and your other Glow
integration is never affected.

## Comparing it with another Glow integration

If you already use one, you can run both and compare:

1. Open **Developer tools → Statistics** and search for "Smart meter".
2. Add a **Statistics graph** card (period **Day**, stat type **Change**) and
   compare each day with your bill, your supplier's app or your other
   integration's sensors. Check the
   days after a night of heavy use.
3. When happy, switch the Energy dashboard source. Old history stays where it
   was.

## Statistics it writes

For each property, one statistic per data stream, updated a few minutes after
every half hour (:07 and :37):

| Statistic | Unit | How often it is updated |
|---|---|---|
| Smart meter electricity import | kWh | Every half hour, at :07 and :37 past |
| Smart meter electricity import cost | GBP | Every half hour, at :07 and :37 past |
| Smart meter electricity export (only if your account has an export feed) | kWh | Every half hour, at :07 and :37 past |
| Smart meter gas | kWh | Every half hour, at :07 and :37 past |
| Smart meter gas cost | GBP | Every half hour, at :07 and :37 past |

Home Assistant stores them as one row per hour. New data only appears when
Glowmarkt has it, which is usually 2 to 8 hours after the energy was used, so
"updated every half hour" means the integration checks that often.

Each hour is written when both of its half hours have arrived, at the hour the
energy was used. The last 7 days are re-read on every poll, so data that turns
up late is slotted in and the running totals after it are corrected.

### How far back it looks

Smart meter readings can turn up late, sometimes weeks late. This is when the
integration goes back for them:

| When | How far back | How often |
|---|---|---|
| Every check | The last 7 days, from midnight (so up to 8 days) | Every half hour |
| **Re-check older gaps** (Configure) | 30, 90 or 365 days, or Off | Once a day per meter, and straight after a restart |
| **Re-check older gaps** action (Developer tools → Actions) | The period chosen under Configure | Straight away |
| First install, or after a statistic is deleted | Everything Glowmarkt holds, back to its first reading | Once |
| You change your tariff for days already gone | Back to the first day the change affects | Once |

**A meter that has gone quiet** (no new data for over a week) isn't re-read
every time. Each check just asks Glowmarkt for that meter's newest reading,
and nothing more is fetched while there's nothing new. When it starts sending
again, everything from its last stored reading is filled in, however long ago
that was.

**The limit:** a gap older than your re-check period isn't looked at. If
Glowmarkt fills in readings from two months ago and your period is 30 days,
set it to 90 days or a year, then run the action to do it straight away. You
can set it back afterwards: a longer period means more requests to Glowmarkt
every day, so 30 days is the default for new installs.

On each half hour (at a random moment in the first two minutes, as Glowmarkt
asks) the integration also sends Glowmarkt a "catch up" request for each
meter. That asks Glowmarkt to fetch the newest readings from the DCC, so they
are more likely to be there when the next poll reads them. It can't make the
meter send data any sooner, so readings can still be hours late.

To look at them without touching your Energy dashboard: **Developer tools →
Statistics**, search for "Smart meter". To use them, see
[Adding it to the Energy dashboard](#adding-it-to-the-energy-dashboard).

The first import after setup fetches all history in 10-day chunks, about 20
seconds per stream for six months of data. If Glowmarkt refuses data for a
meter (for example an old property whose consent has expired), that meter is
skipped and a warning appears in Repairs.

## Adding it to the Energy dashboard

Home Assistant's Energy dashboard reads the **statistics** this integration
writes ("Smart meter electricity import", "Smart meter gas" and their cost
statistics). They're stamped with the hour the energy was actually used, so
late readings land in the right place. In the pickers they show your property
in brackets, for example *Smart meter electricity import (DCC Sourced)*.

### The easy way: let the integration do it

Say **Yes** when setup asks, or later go to **Settings → Devices & services →
UK Smart Meter Statistics → Configure → Add to the Energy dashboard**. It adds:

- electricity import as a **grid connection** (with export, if your account
  has an export feed) and its cost statistic;
- gas as a **gas source** and its cost statistic.

It only does this when your Energy dashboard has **no grid and no gas source
yet**. It never changes or replaces a source you already have: if you have
one, it says so, and you can follow the steps below instead.

### By hand

Go to **Settings → Dashboards → Energy**.

**Electricity:** on the **Electricity** tab, under *Electricity grid*,
select **Add grid connection**. In *Configure grid connection*:

| Field | Choose |
|---|---|
| Energy imported from grid | **Smart meter electricity import** (your property) |
| Energy exported to grid | **Smart meter electricity export**, if you export (solar, battery). Otherwise leave it empty |
| Display name | Anything, for example *Grid* |
| Cost tracking | **Use an entity tracking the total costs**, then **Smart meter electricity import cost** |
| Type of power measurement | **No power sensor**, unless you have a local one (Glowmarkt has no live power) |

Export earnings aren't imported. If you export and want the dashboard to show
what you earn, enter your export rate as a static price in the same dialog.

**Gas:** on the **Gas** tab, select **Add gas source**. In *Configure gas
consumption*:

| Field | Choose |
|---|---|
| Gas consumption | **Smart meter gas** (your property) |
| Cost tracking | **Use an entity tracking the total costs**, then **Smart meter gas cost** |

Gas is in **kWh** (energy, as on your bill), not m³. Home Assistant won't mix
the two, so don't add a gas volume sensor as well.

**Save.** Past days show straight away, because the history was back-filled.
Today fills in over the next few hours as Glowmarkt receives readings, and
yesterday is usually complete by the morning (the
[Overview](#overview) says when a day is complete).

### Mistakes to avoid

- **Picking a sensor instead of a statistic.** Anything ending in *today*,
  *yesterday* or *last half hour* is a sensor for cards. It starts again each
  day and its readings arrive late, so the Energy dashboard puts use in the
  wrong hour or misses it. Pick the ones named **Smart meter …** that don't
  end that way.
- **Counting the same meter twice.** One meter, one source. If another Glow
  integration, or a local meter (inverter, CT clamp, Glow display), already
  feeds your grid connection, don't add this one's import as well.
  *Tip:* keep the local meter for energy, it's live, and pick **Smart meter
  electricity import cost** under *Cost tracking*. You get live readings and
  this integration's accurate cost, standing charge included.
- **Pricing with "Use an entity with current price" and the unit rate
  sensor.** It works, but leaves out the standing charge and prices late
  readings at the rate when they arrive, not when the energy was used. Use
  **an entity tracking the total costs** instead.
- **Expecting today's bars straight away.** Readings are hours late; see
  above.

Already using another Glow integration? You can run both and compare before
you switch: see
[Comparing it with another Glow integration](#comparing-it-with-another-glow-integration).

## Your tariff and cost

Glowmarkt's half-hourly cost leaves out the standing charge, and on many DCC
accounts it is priced from the wrong tariff (for example a two-rate tariff
priced at one flat rate). On the UK Smart meter page's [Settings](#settings) tab, or under
**Settings → Devices & services → UK Smart Meter Statistics → Configure**, you can:

- **Add a tariff period** for electricity or gas: start date, standing charge
  (p/day), unit rate (p/kWh) and, for a two-rate tariff, the off-peak rate and
  its clock times (for example 23:00 to 06:00). Add a new period ahead of a
  price change; history is priced by the period each day falls in. The
  tariff applies to that meter at every property on the account.
- **Choose where cost comes from** for each meter: Glowmarkt's cost (the
  default) or your tariff. Days before your first tariff period keep
  Glowmarkt's cost, so you can choose your tariff before it starts.
- **Add to the Energy dashboard:** adds your electricity (and gas) as the
  grid and gas sources, but only if the dashboard has neither yet.
- **Re-check older gaps:** once a day, go back over the last 30 days (or 90
  days, or a year) and fill in anything Glowmarkt received late. It is on
  (30 days) for new installs and off for existing ones. A longer period means
  more requests to Glowmarkt. The **Re-check older gaps** action in Developer
  tools → Actions runs it straight away.
- **Ignore a property** you no longer live at. Its devices and sensors go, no
  data is imported for it, and the "Glowmarkt refuses data" warning stops.
  Statistics already imported are kept, and you can untick it later.
- **Sidebar page:** show or hide the "UK Smart meter" page (see below).

Without a tariff entered, the daily standing charge is taken from
Glowmarkt's own tariff history (its earliest entry is also used for days
before it). With a tariff entered, your standing charge is added once per day (in the hour
starting at local midnight), and Glowmarkt's is still used for days before
your first period. Every complete day Glowmarkt's cost is
compared with your usage × your tariff. If they differ by more than 5% (or
10p), a warning appears in **Settings → Repairs**. When a change would alter days that have already happened,
you are asked what to do: **from the first day affected** (the default:
only those days and later are priced again, earlier days are kept), **only from
now on** (days before today keep their prices, even for readings that arrive
late), or **rebuild all cost history** (for when a
price was entered wrongly). A price change that starts in the future never
touches the past. If Home Assistant restarts part-way through a re-price it
carries on. A rebuild replaces the old cost history only once the new
readings are in, so if Glowmarkt is refusing a meter's data, its costs are
kept until the data comes back.

## The UK Smart meter page

A **UK Smart meter** item appears in the sidebar once the integration is set
up, unless you untick it during setup. Nothing to configure and nothing else to install: it draws its own charts
from the same statistics as the Energy dashboard.

Each meter keeps one colour and icon everywhere on the page, so they never
blur together:

| Meter | Colour | Icon |
|---|---|---|
| Electricity import, bought from the grid | blue | ↓ pylon |
| Electricity export, sold to the grid | aqua | ↑ pylon |
| Gas | orange | flame |

The pictures below use sample data.

### History (opens first)

![History tab: electricity import used per day split into off-peak and peak, cost per day, the newest 48 hours of hourly readings by rate, export per day and per hour, and a note that gas has gone quiet](docs/images/history.png)

- **Used per day**, split into **off-peak** (light blue) and **peak** (dark
  blue) when you've entered a two-rate tariff, so you can see how much of your
  use lands on the cheap rate.
- **Cost per day**, including the standing charge.
- **Per hour, newest readings:** the latest 48 hours that have *arrived*, not
  the 48 hours up to now. Smart meter data is often hours or days late, so a
  chart of "the last 48 hours" would usually be empty.
- **7, 30 or 90 days** at the top, for every chart.
- Hover over (or tab onto) a bar for its exact value, or press **Table** on
  any chart to see its numbers.

### Overview

![Overview tab: yesterday's energy cost as a headline, a card per meter with yesterday's use compared with the week before, today so far and the rate in pence, then the link to Bright with its connection status, the meters' freshness and the activity log](docs/images/overview.png)

- **Yesterday's energy cost** as the headline, marked *Complete* or *Still
  arriving*. While yesterday's readings are late, it shows the newest full day
  instead and says so.
- **One card per meter:** what it used or exported yesterday, compared with
  the 7 days before (▲ or ▼), today so far, the rate now in pence and the
  standing charge, a 14-day sparkline and the estimated meter reading.
- **A meter that has gone quiet** for 3 days shows one clear note instead of
  empty numbers.

**Link to Bright**, at the bottom of the Overview, is the first place to look
when something seems wrong:

- **Connection to Glowmarkt:** whether the last check worked, when it was,
  when the next one is, how long the sign-in lasts (it renews by itself), and
  until when Glowmarkt has permission to read each meter.
- **Meters:** each meter's newest reading, how many half hours are missing
  from its last 24 hours, and whether data is arriving.
- **Activity:** a plain-English log of what happened. It opens and closes,
  shows the newest 50 lines (or all of them), and is kept across restarts. A
  line that repeats is counted instead of repeated ("18 times, last 18:33").

| Activity line | What it means | What to do |
|---|---|---|
| New readings saved, up to … | Fresh data arrived and is in your statistics. | Nothing. |
| Checked Glowmarkt: nothing new … | Glowmarkt had nothing newer. Common: data arrives in batches. | Nothing, unless it lasts more than a day. |
| Couldn't get data from Glowmarkt (…) | Glowmarkt was down or slow. | Nothing: it tries again at the next check. |
| No new … data since … | A meter has sent nothing for over a day. | If it lasts, check the Bright app; if Bright shows nothing either, ask Hildebrand. |
| Glowmarkt refuses … data | Permission to read that meter has probably run out. | Renew it in the Bright app. |
| Glowmarkt's permission … ends on … | Permission runs out within 30 days. | Renew it in the Bright app. |
| Bright rejected the saved email or password | The password changed. | Sign in again when Home Assistant asks. |
| Fetching all history … / Re-checked … | Back-filling, or the daily look for late readings. | Nothing. |

### Settings

![Settings tab: the tariff for electricity as dated periods with a bar showing the off-peak hours, one of them open for editing with an estimate of the last 30 days at those prices, then late readings, the meter reading, the Energy dashboard, properties and the Bright login](docs/images/settings.png)

Everything under **Configure**, on one page, for administrators only:

- **Your tariff:** past, current and coming prices for each meter, which you
  can add, edit and remove. While you type, it works out what your last 30 full
  days would have cost at those prices, next to the cost recorded for them, so
  a mistyped price stands out and you can try out a new tariff before you
  switch. (The estimate uses hourly readings, so it is approximate if off-peak
  starts or ends on a half hour.)
- **Start from Glowmarkt's** fills in the rate and standing charge Glowmarkt
  has for you, to check against your bill. It is offered when you have no
  tariff yet and Glowmarkt has a single rate.
- **Late readings:** how far back to look each day, and **Check now**.
- **Meter reading:** type in what your meter shows (see
  [Estimated meter reading](#estimated-meter-reading)).
- **Energy dashboard**, **this page** and **properties**, as under Configure.
- **Bright login:** enter a new password or email address. It is checked with
  Bright before it is saved.

Each choice is saved as you make it. Saving restarts the integration, which
usually takes a few seconds, or a few minutes if an import is running.

### On your phone

![The page on a phone: History in Home Assistant's light theme and Overview in its dark theme](docs/images/phones.png)

It follows your Home Assistant theme, light or dark, and fits a phone.

To hide the page, use its Settings tab. To bring it back (or add it, if you
said no during setup), go to **Configure → Sidebar page**. Everyone who uses
this Home Assistant sees it, but only administrators see the Settings tab. If it says it couldn't be loaded after an update,
refresh the browser (in the phone app, pull down to refresh).

## Sensors

Statistics (above) and sensors (below) come from the same Glowmarkt data, but
do different jobs: **statistics hold the full hourly history** and are what the
Energy dashboard reads, while **sensors show the latest values** for cards and
automations.

| Data | Statistic | Sensors |
|---|---|---|
| Electricity usage | Smart meter electricity import | Electricity import today, yesterday, last half hour, latest data, meter reading |
| Electricity cost | Smart meter electricity import cost | Electricity import cost today and yesterday, unit rate, standing charge |
| Electricity export | Smart meter electricity export | Electricity export today, yesterday, last half hour, latest data, meter reading |
| Gas usage | Smart meter gas | Gas today, yesterday, last half hour, latest data |
| Gas cost | Smart meter gas cost | Gas cost today and yesterday, unit rate, standing charge |

Each property on your Bright account becomes a device called "Smart meter -
*property*" (for example "Smart meter - DCC Sourced"), so entity IDs look like
`sensor.smart_meter_dcc_sourced_electricity_import_today`. Other Glow
integrations name things after the property alone ("DCC Sourced ..."), so the
two never get mixed up if you run both.

Each property's device has, for each meter:

| Sensor | Shows |
|---|---|
| *Meter* today | kWh so far today, as far as Glowmarkt has it |
| *Meter* yesterday | kWh for yesterday, as far as Glowmarkt has it |
| *Meter* cost today / cost yesterday | £, including the standing charge |
| *Meter* unit rate | £/kWh now: your tariff if entered, otherwise Glowmarkt's |
| *Meter* standing charge | £ per day |
| *Meter* last half hour | kWh in the newest half hour, with the last 24 hours of half hours as a `readings` attribute for charts |
| *Meter* latest data | When the newest half hour Glowmarkt holds ended. Its attributes say how many half hours in the 24 hours before that are still missing, and when the first gap is |
| *Meter* no new data | On when the newest data is more than a day old |
| *Meter* meter reading (estimated) | Electricity import and export only, not gas: a reading you enter plus the usage since |

The today and yesterday sensors have a `complete` attribute. Data usually
arrives a day or more late, so "yesterday" is often still a part day: it is
`false` until every hour of the day is in. An automation or template that
needs a day's final figure should check it, or use the statistics instead.

Gas has no meter reading, and export has no cost, unit rate or standing
charge. That makes about 10 sensors for import, 9 for gas and 6 for export.
Smart meter data is
hours late, so "today" starts low and catches up. Use these for cards and automations, not
for the Energy dashboard: use the statistics above there. The unit rate can
also be used as the Energy dashboard's "entity with the current price".

### Half-hourly chart

Home Assistant only keeps imported history by the hour, so the Energy
dashboard can't show half hours. The "last half hour" sensor carries the
last 24 hours of half-hourly readings instead (up to the newest one
Glowmarkt has, so usually a few hours behind). With the
[ApexCharts card](https://github.com/RomRider/apexcharts-card) installed
from the Marketplace, this card draws them as bars (change the entity to
yours):

```yaml
type: custom:apexcharts-card
header:
  show: true
  title: Electricity, half-hourly
graph_span: 30h
series:
  - entity: sensor.smart_meter_your_property_electricity_import_last_half_hour
    name: Import
    type: column
    unit: kWh
    data_generator: |
      return entity.attributes.readings.map(r => [new Date(r.start).getTime(), r.kwh]);
```

### Estimated meter reading

Glowmarkt can't give the number on your meter's display, so this sensor
estimates it. Read your meter, then go to **Developer tools → Actions**, pick
**UK Smart Meter Statistics: Set meter reading**, choose the "meter reading (estimated)"
sensor and enter the number in kWh (and, if it wasn't just now, when you read
it). From then on the sensor shows your reading plus the usage Glowmarkt
reports after it. Readings are matched to the nearest hour, and any half
hours Glowmarkt never receives make it drift low, so enter a fresh reading
now and then. Gas is left out because gas meters read in cubic metres.

## Warnings

These appear in **Settings → Repairs** and clear themselves:

- **No new data**: a meter's newest reading is more than four days old.
  Glowmarkt is often hours behind and can be days behind when it is busy;
  the "no new data" sensor turns on after a day.
- **Glowmarkt refuses data**: usually expired permission or an old address.
- **Access ends soon**: Glowmarkt's permission to read a meter runs out in
  the next 30 days. Renew it in the Bright app.
- **Cost doesn't match your tariff**: see above. One warning per property
  and meter.

## If something looks wrong

- **UK Smart meter → Overview → Link to Bright** shows whether the link
  works, how fresh each meter's data is, and an activity log of what
  happened (see the table [above](#overview)).
- **Settings → Repairs** shows what the integration has noticed.
- **Settings → Devices & services → UK Smart Meter Statistics → ⋮ → Download diagnostics**
  gives a file that is safe to share in an issue: your email, password,
  meter numbers and IDs are left out.
- For more detail in the log, add this to `configuration.yaml` and restart:

  ```yaml
  logger:
    logs:
      custom_components.uk_smart_meter_statistics: debug
  ```

## Development

Tests use recorded, anonymised Glowmarkt responses in `tests/fixtures/`. No
test talks to the real API. You need Python 3.14 on Linux or macOS (on
Windows, use WSL): Home Assistant's test tools don't run on Windows itself.

```bash
python3.14 -m venv .venv
. .venv/bin/activate
pip install -r requirements_test.txt
ruff format --check . && ruff check .
mypy
pytest
```

Every pull request runs the same checks on GitHub, plus Home Assistant's
`hassfest` and the HACS validator.

Please never commit real API responses, meter numbers (MPAN/MPRN), serial
numbers, addresses or credentials.

## How it's tested, and your feedback

**How it's tested:**

- **150+ automated tests run on every change.** They cover late and missing
  readings, the clock changes, back-filling, re-pricing when your tariff
  changes, warnings with more than one property, Glowmarkt being down or
  refusing a meter's data, and what the page is sent. They use recorded,
  anonymised Glowmarkt responses, so no test talks to the real API.
- **Style, strict type checks, Home Assistant's own `hassfest` and the HACS
  validator** run on every pull request too. Nothing is merged unless they
  pass.
- **It runs every day on the author's own Home Assistant**, against a real
  Bright account, and bigger changes are tried there before they're merged.
- **The page is checked in a browser**, in light and dark, on a computer and a
  phone.
- **The whole code base has been audited** with
  [ponytail](https://github.com/DietrichGebert/ponytail), a code-review plugin
  for Claude Code, looking for bugs, risks and code that shouldn't be there.
  What it found was fixed in 0.3.0.

**What that doesn't cover:** real life beyond one account, one property and
one two-rate tariff. Other setups (several properties, export without solar,
SMETS1 meters moved to the DCC, other suppliers' quirks) haven't been seen for
real yet; of those, only several properties is covered by the tests.

**Your feedback is welcome, all of it.** It's tested, but it isn't finished
and it won't be perfect. Bug reports, ideas, questions, "this is confusing",
and challenges are all welcome: if you think something here is wrong, the
approach included, please say so in an
[issue](https://github.com/david40i9/ha-glow-dcc/issues). That includes the
[comparison with other Glow integrations](#why-another-glow-integration): if
you maintain one and think it's unfair or out of date, open an issue and it
will be corrected. Pull requests are welcome too (see
[Development](#development)).

## Reporting problems

Open an [issue](https://github.com/david40i9/ha-glow-dcc/issues) with your Home
Assistant version, the integration version and what you expected. Attach
**Download diagnostics** (see above), which leaves out your email, password, meter
numbers and IDs. Please check anything else you paste for personal details.

## Credits

Thanks to:

- [HandyHat](https://github.com/HandyHat) for the original Glow integration for
  Home Assistant, [ha-hildebrandglow-dcc](https://github.com/HandyHat/ha-hildebrandglow-dcc);
- [jonandel](https://github.com/jonandel) for keeping it going in a
  [fork](https://github.com/jonandel/ha-hildebrandglow-dcc);
- the authors of the [other forks](https://github.com/HandyHat/ha-hildebrandglow-dcc/forks),
  whose endpoint lists helped as a starting point;
- [Pietro Falcone](https://github.com/pietrouk), whose
  [Glow Statistics](https://github.com/pietrouk/ha-glow-statistics) gave us the
  idea of putting the settings on the page;
- [Hildebrand](https://www.hildebrand.co.uk/) for the
  [Glowmarkt API](https://api.glowmarkt.com/api-docs/v0-1/resourcesys/) and the
  Bright app;
- [Claude](https://www.anthropic.com/claude), Anthropic's AI, which wrote
  this integration with the author through
  [Claude Code](https://claude.com/claude-code): the code, the tests, the
  page and these docs. Without it, this integration wouldn't be available.

This project was written from scratch and shares no code with them. It is not
affiliated with or endorsed by Hildebrand, Glowmarkt or the DCC. "Bright" and
"Glow" belong to their owners.

## Licence

MIT. See [LICENSE](LICENSE).
