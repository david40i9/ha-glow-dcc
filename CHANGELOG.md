# Changelog

## 0.6.3

Smaller fixes from the same audit.

- The page's charts stop splitting use into off-peak and peak from the day
  you move to a single-rate tariff. Costs were already right.
- The "cost doesn't match" warning goes away when you remove your tariff,
  without waiting for a restart.
- **Configure** waits until the integration is running (for example, not
  while it is retrying after Bright couldn't be reached). Before, a tariff
  saved then was never applied to past days.
- If Glowmarkt stops sending hours it sent before, they keep their stored
  values, so the running total no longer steps down.
- Re-entering your Bright password no longer logs a Home Assistant
  deprecation warning, and still restarts the integration.
- **Check now** (and the Re-check older gaps action) waits for a check that
  is already running, and says so if Glowmarkt fails, instead of saying
  "Done".

## 0.6.2

Fixes for tariff changes and cost history, found in an audit. Until this
release, avoid tariff changes and **Rebuild all**.

- **Only from now on** now really leaves the past alone. Before, the next
  check priced the last 7 days again with the new tariff (and further back if
  re-checking older gaps is on), and the running total could fall. Days
  before today now keep their prices, including readings for them that arrive
  late.
- Days before your first tariff period keep Glowmarkt's standing charge.
  Before, entering a first tariff took the standing charge off every earlier
  day.
- Choosing **My tariff** for a meter whose first period starts later no longer
  clears its cost history: Glowmarkt's cost is used until your period starts.
- If Glowmarkt's tariff request fails during an import, no cost is written
  until it works, so days are never saved without their standing charge.
- **Rebuild all** (and any change that needs a rebuild) keeps the old cost
  history until the new readings are in. A meter Glowmarkt refuses keeps its
  costs, and is rebuilt once Glowmarkt shares its data again.

## 0.6.1

- Ready for Home Assistant 2027.1, which changes how the Energy dashboard
  stores its settings. Without this, **Add to the Energy dashboard** would
  always say it couldn't add anything (it never overwrote anything). It now
  works on 2027.1 and on earlier versions, and still only adds to a dashboard
  with no grid or gas source yet.

## 0.6.0

- New: a **Settings** tab on the UK Smart meter page, for administrators. It
  has everything under Configure, and lets you edit a tariff period instead of
  adding it again. As you type prices it shows what your last 30 days would
  have cost, next to the recorded cost. You can also enter a meter reading,
  check for late readings straight away, and change your Bright login.
- The page's activity log no longer loses its newest lines when you change a
  setting.
- Fixed: if a meter sent nothing for more than 400 days and then started
  again, its running total started again from 0, which showed as a big
  drop in the Energy dashboard. It now carries on from the last total,
  however long the gap.

## 0.5.0

- Now in the Marketplace and HACS default catalog: the README's install steps lead with searching for it, with the custom repository step as a fallback.
- Setup now asks whether to add the **UK Smart meter** page to the sidebar
  (ticked by default), on the same last step as the Energy dashboard
  question. You can still change it later under **Configure → Sidebar page**.
- Sidebar page: chart axis labels show enough decimal places for small
  values. An export chart with 0.005 kWh steps read 0, 0.01, 0.01, 0.02;
  it now reads 0.000, 0.005, 0.010, 0.015.
- The "No new data" Repairs warning now waits four days instead of one,
  because Glowmarkt can run several days behind when it is busy and fills
  the data in later. The "no new data" sensor still turns on after a day.
  The warning's text now says Glowmarkt delays are the usual cause, and how
  to tell those apart from a meter that has stopped sending.
- README: "Before you start: get a Bright account" now comes before "Your first
  10 minutes", so the steps read in the order you do them.

## 0.4.2

- The **UK Smart meter** sidebar page has moved to a new address,
  `/uk-smart-meter` (it was `/smart-meter`). If you bookmarked the page,
  update the bookmark. The sidebar link updates by itself.
- Fixed: if you had made your own dashboard at `/smart-meter`, the
  integration could take it out of the sidebar when it reloaded, for example
  after you saved its options. It now only ever removes its own page. If
  something else is already using its address, it leaves that alone and
  doesn't add the page.

## 0.4.1

The first public release.

- The repository is public: install it from the Marketplace (Home Assistant
  2026.11 or later) or HACS with the button in the README, or add it as a
  custom repository.
- Needs **Home Assistant 2026.10 or later** (was 2026.9). The tests run
  against 2026.10, so 2026.9 was never checked.
- `hacs.json` says it's for Great Britain (`"country": "GB"`), which the
  Marketplace catalog asks for, and drops `render_readme`, which is no longer
  used.
- The README leads with screenshots, explains why another Glow integration
  exists, walks through adding it to the Energy dashboard, sets out how far
  back it looks for late readings and how it's tested, and links its credits.

## 0.4.0

- The sidebar page is now called **UK Smart meter** and has been redesigned.
  It draws its own charts, so there are no chart cards to install, and it
  follows your light or dark theme.
  - **History** (opens first): daily use split into off-peak and peak from
    your two-rate tariff, daily cost, and the newest 48 hours of hourly
    readings that have arrived (not the 48 hours up to now, which is often
    empty when data is late), for 7, 30 or 90 days. Hover or tab onto a bar
    for its value, or switch any chart to a table.
  - **Overview:** yesterday's energy cost as the headline (the newest full day
    while readings are late), then each meter's day compared with the 7 days
    before, today so far and the rate in pence. A meter that has gone quiet
    says so in one line.
  - **Link to Bright**, on the Overview: whether the link to Glowmarkt works,
    when it last checked and checks next, consent dates, how fresh each
    meter's data is, and a plain-English **activity log** kept across
    restarts. It opens and closes and shows 50 lines, with "Show all".
  - Each meter keeps one colour and icon everywhere: import blue, export
    aqua, gas orange. Import's off-peak and peak are two shades of its blue.
- Fixed: a meter that went quiet before your tariff began (so its cost can
  never be priced) fetched its whole history again after every restart. It
  now only re-reads the last week, like any other meter.
- The README has screenshots of the page and a table of what each activity
  line means.

## 0.3.0

- New **Smart meter** page in the sidebar. For each property and meter it shows
  today and yesterday (usage and cost), the rates, the last half hour, the
  estimated meter reading and the "no new data" warning, with bar charts of the
  last 2 and 30 days. It uses Home Assistant's built-in cards only. Hide it
  under **Configure → Sidebar page**.
- Fixed: with more than one property on the account, the "cost doesn't match
  your tariff" warning could vanish. Each property now has its own warning, so
  a property whose cost agrees no longer clears another property's warning.
  Diagnostics list the daily cost checks per property too (without the
  property IDs).
- Glowmarkt replies such as "too many requests" (429) or "not found" (404) are
  no longer retried straight away. Retrying at once doesn't help, and after a
  429 it makes the rate limit worse. The meter is simply tried again on the next
  poll. Timeouts and server errors (5xx) are still retried twice, as before.
- The README and the "Add a tariff period" form now say that a tariff you
  enter applies to that meter at every property on your Bright account.
- Ready for Home Assistant's Marketplace: the integration has its own icon (a
  meter with an electricity bolt and a gas flame), shown in Home Assistant and
  the Marketplace. Its manifest says what it is for (energy meters and
  monitoring) and how it connects (the cloud), so it can be found by category
  and connectivity. The README's install steps show on GitHub but not in the
  Marketplace, which has its own Install button.

## 0.2.1

- The today and yesterday sensors (usage and cost) have a new `complete`
  attribute. Smart meter data arrives a day or more late, so "yesterday" is
  often a part day; `complete` stays `false` until every hour of the day is in.

## 0.2.0

- Fixed: Home Assistant 2026.11 logged two deprecation warnings when removing an
  ignored property's device (they would stop working in 2027.8 and 2027.10).
- Diagnostics no longer include the IDs of properties you chose to ignore.
- The "Re-check older gaps" action now says so, instead of quietly doing
  nothing, when the option is turned off.
- Fixed: choosing a tariff change while an import was running could leave cost
  history missing, because the running import wrote its last days back after the
  history was cleared. The change now waits for the import, and a reload stops a
  running import.
- Fixed: a cost that stays empty (for example a tariff that starts next month)
  made every poll download the whole history again.
- Setup now asks whether to add your statistics to the Energy dashboard (default
  No), and there is a matching entry under Configure. It only adds a grid and gas
  source when the dashboard has neither, and falls back to written steps if
  Home Assistant's energy settings look unfamiliar.
- New **Re-check older gaps** option (Configure): once a day, look back 30, 90 or
  365 days and fill in readings Glowmarkt has received late. On by default for
  new installs. An action of the same name runs it immediately.
- A new install now shows a short "next steps" note after setup (history, Energy
  dashboard, tariff, Repairs), once. The README has a matching "first 10 minutes".
- New **Ignore a property** option under Configure, for an address you have moved
  from. It removes that property's devices and warnings and stops importing it.
- **Renamed to "UK Smart Meter Statistics".** The internal name changed from
  `ha_glow_dcc` to `uk_smart_meter_statistics`, so Home Assistant treats this as
  a new integration. Remove the old "Glow DCC" entry, replace the
  `custom_components/ha_glow_dcc` folder with `custom_components/uk_smart_meter_statistics`,
  restart, and add the integration again. Cost and usage history are
  fetched again under the new statistic names; history written under the old
  names stays where it is and is no longer updated.
- **Clearer names.** Devices are now called "Smart meter - *property*" and
  statistics "Smart meter electricity import (*property*)" and so on, instead
  of the bare Bright property name and "Glow ...". Entity IDs start with
  `smart_meter_`, so they no longer look like those of other Glow
  integrations ("dcc_sourced_...").
- The README now says it works for smart meters in Great Britain on the DCC
  (not Northern Ireland), and explains how to get a Bright account.

## 0.1.7

- Changing your tariff or cost source no longer wipes the cost history. Only
  the days from the first one that is priced differently are priced again, and
  earlier days are kept. A price change that starts in the future changes
  nothing in the past. If a change would affect past days, the settings form
  asks: re-price from the first affected day (default), only from now on, or
  rebuild all cost history (for a wrongly entered price). A re-price that is
  interrupted by a restart carries on afterwards.

## 0.1.6

- Fixed: entering a new password when Glowmarkt asks you to log in again no
  longer clears and rebuilds your cost history. Only changing your tariff or
  cost source does that now. (The password change counted as a settings
  change, so it wiped the cost statistics and re-fetched them from the start,
  and reloaded the integration a second time.) Usage history was never
  affected.

## 0.1.5

- The last 7 days are now re-read on every poll (it was 3), so readings that
  arrive very late are still filled in. This needs no extra requests.
- A meter whose data Glowmarkt refuses is tried again once a day. After you
  renew consent in the Bright app it comes back by itself, with no reload.
- The "latest data" sensor has two new attributes: `missing_half_hours` (how
  many of the 24 hours before the newest reading haven't arrived) and
  `first_missing` (when the first gap is).

## 0.1.4

From a review of the whole integration. No new features.

- Less database work: a poll that brings no new readings no longer rewrites
  the last few days of statistics.
- If one meter's request to Glowmarkt fails, the other meters are still
  imported. Before, one failure stopped the whole pass.
- "Today" and "yesterday" sensors now roll over at midnight, not at the first
  import after it.
- A meter that has gone quiet is no longer re-fetched from its last reading
  when only half of the next hour has arrived.

## 0.1.3

- On each half hour the integration now asks Glowmarkt to fetch the newest
  readings from the DCC (Glowmarkt's "catch up" request), at a random moment
  in the first two minutes as Glowmarkt's guide asks. The poll a few minutes
  later then picks up anything new. A failed request is ignored.

## 0.1.2

- New sensor for each meter, "last half hour": the newest half hour's kWh,
  with the last 24 hours of half-hourly readings in a `readings` attribute
  for chart cards such as ApexCharts. The attribute isn't stored by the
  recorder. The README has an example card.

## 0.1.1

- A Glowmarkt request that times out or gets a server error is now tried
  again (after 2 and then 5 seconds) instead of abandoning the whole import
  until the next poll. On a first install this could stop the history
  back-fill from ever finishing when Glowmarkt was slow.

## 0.1.0 (first release)

First release of Glow DCC, a Home Assistant integration for smart meter data
from the Hildebrand Glowmarkt (Bright) API. It runs alongside the existing
`hildebrandglow_dcc` integration and doesn't change it.

- **Setup from the UI** with your Bright email and password, re-login when
  the password changes, and one device per property.
- **Hourly statistics for the Energy dashboard**: electricity import, export
  (if your account has it) and gas in kWh, with cost in £. Each hour is
  recorded at the time the energy was used, and the last 3 days are re-read
  on every poll so data that arrives hours late is filled in. History is
  back-filled to the first reading Glowmarkt holds.
- **Cost** from Glowmarkt plus the daily standing charge, or from your own
  tariff (dated periods, one or two rates, clock times follow GMT/BST). A
  warning in Repairs when Glowmarkt's cost and your tariff disagree.
- **Sensors**: usage and cost today and yesterday, unit rate, standing
  charge, latest data, a "no new data" sensor, and an estimated electricity
  meter reading from a reading you enter.
- **Warnings in Repairs** when data stops arriving, Glowmarkt refuses a
  property's data, or its permission to read a meter ends within 30 days.
- **Diagnostics** with your login, meter numbers and IDs left out.

Needs Home Assistant 2026.9 or later.
