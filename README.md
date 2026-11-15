# Glow DCC for Home Assistant

A Home Assistant integration that reads your smart meter data from the
Hildebrand Glowmarkt API (the service behind the **Bright** app) and puts
correct half-hourly electricity and gas usage and cost into the Energy
dashboard, even when the data reaches Glowmarkt hours late.

> **Status: 0.1.7, early days.** It works on the author's own account and
> is covered by tests, but it is young: run it alongside your current Glow
> integration for a while before you rely on it.

## What it does

- **Energy dashboard history:** half-hourly electricity import, electricity
  export (if your account has an export feed) and gas, written as hourly
  statistics at the hour the energy was used, back-filled to the first
  reading Glowmarkt holds.
- **Late data filled in:** the last 7 days are re-read every half hour, so
  readings that reach Glowmarkt hours late are slotted in and the totals
  corrected.
- **Cost in £:** including the daily standing charge, from Glowmarkt or from
  your own tariff (one rate or two rates, with dated price changes), with a
  daily check that the two agree.
- **Sensors:** today and yesterday (usage and cost), the current unit rate and
  standing charge, the newest half hour with the last 24 hours of half hours
  for charts, when data last arrived, and an estimated meter reading.
- **Warnings** in **Settings → Repairs** when data stops arriving, Glowmarkt
  refuses a meter's data, or its permission to read your meter is about to
  run out.
- **Runs side by side** with the `hildebrandglow_dcc` integration without
  touching it.

## What it doesn't do

- **No live power.** Glowmarkt's DCC data is half-hourly and hours late, so
  there's no "watts right now". That needs a Glow display or CAD and its own
  local (MQTT) integration, which can run alongside this one.
- **No real meter reading.** Glowmarkt can't read the number on your meter's
  display for DCC meters, so the meter reading sensor is an estimate from a
  reading you enter. There's none for gas, because gas meters read in cubic
  metres.
- **No export earnings.** Export cost isn't imported. If you export, the
  Energy dashboard can work out earnings itself: add your export sensor under
  "Return to grid" and enter your export price.
- **No Agile tariffs.** Prices that change every half hour aren't read.
- **Doesn't fill gaps Glowmarkt never receives.** If a half hour never
  reaches Glowmarkt, it is missing here too.
- **Doesn't change anything at Glowmarkt.** It only reads, apart from asking
  Glowmarkt to fetch new data from the DCC each half hour. It never changes
  your tariff, account or Bright app settings.
- **No prepayment balance or top-ups.**

## Constraints

- **Cloud only.** Data comes from Glowmarkt over the internet, using your
  Bright app email and password. If Glowmarkt is down or slow, imports wait
  (failed requests are retried, then the next half-hourly poll tries again).
- **UK smart meters reached through the DCC**, with the property set up in
  the Bright app. Costs are in pounds.
- **Data is hours late.** Readings usually reach Glowmarkt 2 to 8 hours after
  the half hour, sometimes in batches and sometimes later. "Today" starts low
  and catches up, and the "latest data" sensor tells you how far behind it is.
- **Export only if your supplier sends it.** Many accounts have no export
  feed, or an empty one.
- **Hourly history only.** Home Assistant keeps imported long-term history by
  the hour, so the Energy dashboard can't show half hours. The "last half
  hour" sensor carries the last 24 hours of half hours for charts.
- **Permission runs out.** Glowmarkt can read your meter only while your
  consent is valid; renew it in the Bright app when warned. A property whose
  data Glowmarkt refuses (for example an old address) is skipped and tried
  again once a day (or at once if you reload the integration).
- **Glowmarkt's own cost can be wrong.** Its half-hourly cost leaves out the
  standing charge, may use the wrong tariff, and applies two-rate times on
  UTC, so they are an hour out during British Summer Time. Enter your tariff
  and choose it as the cost source if that matters.
- **First import takes a while.** All history is fetched in 10-day chunks,
  about 20 seconds per meter for six months of data.
- **Home Assistant 2026.9 or later**, and while this repository is private it
  is installed by hand, not from the Marketplace (HACS).

## Why another Glow integration?

The existing integrations ask Glowmarkt for "today so far" and never go back.
DCC data often arrives 2 to 8 hours late, so anything that lands after
midnight (which is most overnight off-peak use) is never recorded. This
integration instead imports half-hourly readings as long-term statistics at
the hour they happened, and keeps re-reading the last few days so late data is
filled in.

## Runs alongside the existing integration

The domain is `ha_glow_dcc`. The popular `hildebrandglow_dcc` integration uses
a different domain, so you can install both and compare them. Installing this
one does not change, rename or remove anything from the other.

## Installing

Needs Home Assistant 2026.9 or later.

While this repository is private, the Marketplace (HACS) can't install it, so
copy it in by hand:

1. On GitHub, open **Releases**, pick the newest release and download
   **Source code (zip)**. Unzip it on your computer.
2. Copy the `custom_components/ha_glow_dcc` folder into your Home Assistant
   `config/custom_components/` folder, for example with the Samba share or
   Studio Code Server add-on. You should end up with
   `config/custom_components/ha_glow_dcc/manifest.json`.
3. Restart Home Assistant (**Settings → System → ⋮ → Restart Home
   Assistant**).
4. Go to **Settings → Devices & services → Add integration**, search for
   **Glow DCC** and enter the email and password you use for the Bright app.

A device appears for each property on your Bright account. The first import
runs in the background and fetches all of your history; allow a few minutes
before looking at the statistics.

**Updating:** replace the `ha_glow_dcc` folder with the one from the newer
release and restart Home Assistant. Your settings, tariff and meter readings
are kept.

**Removing:** delete the Glow DCC entry under **Settings → Devices &
services**, delete the `ha_glow_dcc` folder and restart. The statistics it
wrote stay in your history. Your other Glow integration is never affected.

## Comparing it with your current integration

Because nothing is shared, you can run both for a few days:

1. Open **Developer tools → Statistics** and search for "Glow". The new
   statistics are called "Glow electricity import (*property*)" and so on.
2. Add a **Statistics graph** card to any dashboard (Edit dashboard → Add
   card → Statistics graph). Choose the Glow statistic, period **Day** and
   stat type **Change**, then compare each day with your bill, your
   supplier's app or your current sensors. Overnight use is where the old
   approach loses data, so check the days after a night of heavy use.
3. When you are happy, switch the Energy dashboard source (see below). Old
   history from your previous source stays where it was.

## Statistics it writes

For each property, one statistic per data stream, updated a few minutes after
every half hour (:07 and :37):

| Statistic | Unit |
|---|---|
| Glow electricity import | kWh |
| Glow electricity import cost | GBP |
| Glow electricity export (only if your account has an export feed) | kWh |
| Glow gas | kWh |
| Glow gas cost | GBP |

Each hour is written when both of its half hours have arrived, at the hour the
energy was used. The last 7 days are re-read on every poll, so data that turns
up late is slotted in and the running totals after it are corrected.

On each half hour (at a random moment in the first two minutes, as Glowmarkt
asks) the integration also sends Glowmarkt a "catch up" request for each
meter. That asks Glowmarkt to fetch the newest readings from the DCC, so they
are more likely to be there when the next poll reads them. It can't make the
meter send data any sooner, so readings can still be hours late.

To look at them without touching your Energy dashboard: **Developer tools →
Statistics**, search for "Glow". To use them: **Settings → Dashboards →
Energy**, add a grid consumption or gas source and pick the Glow statistic;
for cost, choose "Use an entity tracking the total costs" and pick the
matching cost statistic.

The first import after setup fetches all history in 10-day chunks, about 20
seconds per stream for six months of data. If Glowmarkt refuses data for a
meter (for example an old property whose consent has expired), that meter is
skipped and a warning appears in Repairs.

## Your tariff and cost

Glowmarkt's half-hourly cost leaves out the standing charge, and on many DCC
accounts it is priced from the wrong tariff (for example a two-rate tariff
priced at one flat rate). Under **Settings → Devices & services → Glow DCC →
Configure** you can:

- **Add a tariff period** for electricity or gas: start date, standing charge
  (p/day), unit rate (p/kWh) and, for a two-rate tariff, the off-peak rate and
  its clock times (for example 23:00 to 06:00). Add a new period ahead of a
  price change; history is priced by the period each day falls in.
- **Choose where cost comes from** for each meter: Glowmarkt's cost (the
  default) or your tariff.

Without a tariff entered, the daily standing charge is taken from
Glowmarkt's own tariff history (its earliest entry is also used for days
before it). With a tariff entered, your standing charge is added once per day (in the hour
starting at local midnight), and every complete day Glowmarkt's cost is
compared with your usage × your tariff. If they differ by more than 5% (or
10p), a warning appears in **Settings → Repairs**. When a change would alter days that have already happened,
the settings form asks what to do: **from the first day affected** (the default:
only those days and later are priced again, earlier days are kept), **only from
now on** (nothing in the past changes), or **rebuild all cost history** (for when a
price was entered wrongly). A price change that starts in the future never
touches the past. If Home Assistant restarts part-way through a re-price it carries on.

## Sensors

Each property's device has, for each meter:

| Sensor | Shows |
|---|---|
| *Meter* today | kWh so far today, as far as Glowmarkt has it |
| *Meter* yesterday | kWh for yesterday |
| *Meter* cost today / cost yesterday | £, including the standing charge |
| *Meter* unit rate | £/kWh now: your tariff if entered, otherwise Glowmarkt's |
| *Meter* standing charge | £ per day |
| *Meter* last half hour | kWh in the newest half hour, with the last 24 hours of half hours as a `readings` attribute for charts |
| *Meter* latest data | When the newest half hour Glowmarkt holds ended. Its attributes say how many half hours in the 24 hours before that are still missing, and when the first gap is |
| *Meter* no new data | On when the newest data is more than a day old |
| *Meter* meter reading (estimated) | Electricity only: a reading you enter plus the usage since |

(Export has usage, latest data and meter reading only.) Smart meter data is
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
  - entity: sensor.your_property_electricity_import_last_half_hour
    name: Import
    type: column
    unit: kWh
    data_generator: |
      return entity.attributes.readings.map(r => [new Date(r.start).getTime(), r.kwh]);
```

### Estimated meter reading

Glowmarkt can't give the number on your meter's display, so this sensor
estimates it. Read your meter, then go to **Developer tools → Actions**, pick
**Glow DCC: Set meter reading**, choose the "meter reading (estimated)"
sensor and enter the number in kWh (and, if it wasn't just now, when you read
it). From then on the sensor shows your reading plus the usage Glowmarkt
reports after it. Readings are matched to the nearest hour, and any half
hours Glowmarkt never receives make it drift low, so enter a fresh reading
now and then. Gas is left out because gas meters read in cubic metres.

## Warnings

These appear in **Settings → Repairs** and clear themselves:

- **No new data**: a meter's newest reading is more than a day old.
- **Glowmarkt refuses data**: usually expired permission or an old address.
- **Access ends soon**: Glowmarkt's permission to read a meter runs out in
  the next 30 days. Renew it in the Bright app.
- **Cost doesn't match your tariff**: see above.

## If something looks wrong

- **Settings → Repairs** shows what the integration has noticed.
- **Settings → Devices & services → Glow DCC → ⋮ → Download diagnostics**
  gives a file that is safe to share in an issue: your email, password,
  meter numbers and IDs are left out.
- For more detail in the log, add this to `configuration.yaml` and restart:

  ```yaml
  logger:
    logs:
      custom_components.ha_glow_dcc: debug
  ```

## Known limitations

See [What it doesn't do](#what-it-doesnt-do) and [Constraints](#constraints)
near the top.

## Development

Tests use recorded, anonymised Glowmarkt responses in `tests/fixtures/`. No
test talks to the real API.

```bash
python -m venv .venv
. .venv/bin/activate          # on Windows: .venv\Scripts\activate
pip install -r requirements_test.txt
ruff format --check . && ruff check .
mypy
pytest
```

Every pull request runs the same checks on GitHub, plus Home Assistant's
`hassfest` and the HACS validator.

Please never commit real API responses, meter numbers (MPAN/MPRN), serial
numbers, addresses or credentials.

## Licence

MIT. See [LICENSE](LICENSE).

This project is not affiliated with Hildebrand, Glowmarkt or the DCC.
