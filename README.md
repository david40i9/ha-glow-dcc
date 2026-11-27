# Glow DCC for Home Assistant

Half-hourly electricity and gas usage and cost from your smart meter, via the
Hildebrand Glowmarkt API (the service behind the **Bright** app), imported into
Home Assistant's Energy dashboard at the time the energy was actually used,
even when Glowmarkt receives the data hours late.

**Where it works:** smart meters in **Great Britain** (England, Scotland and
Wales) that send their data over the DCC, the national smart meter network.
**Northern Ireland isn't covered**, because its meters aren't on the DCC. You
need a free Bright account first: see [Before you start](#before-you-start-a-bright-account).

> **Status: beta (0.1.x).** It runs daily on the author's own account and has
> a full test suite, but that is one account, one property and one tariff.
> Please install it alongside your current Glow integration at first, and
> [report anything odd](https://github.com/david40i9/ha-glow-dcc/issues).
> Never post passwords, meter numbers (MPAN/MPRN), serials or your address.

## Why this exists

DCC smart-meter data usually reaches Glowmarkt 2 to 8 hours after the half
hour it describes, often in batches. An integration that asks for "today so
far" and moves on records those late readings as zero, or never, and overnight
use (cheap-rate charging, heating, batteries) is the most affected.

This integration writes **long-term statistics** instead, stamped with the
hour the energy was used, and re-reads the last 7 days on every poll so late
data is slotted in and the totals after it are corrected.

It also prices things properly: standing charge per day, two-rate tariffs with
dated price changes, and a daily cross-check of Glowmarkt's own cost against
your tariff (Glowmarkt's half-hourly cost can use the wrong tariff).

### Other Glow integrations

This is not a replacement for anyone's work, and it stands on it. The original
[HandyHat/ha-hildebrandglow-dcc](https://github.com/HandyHat/ha-hildebrandglow-dcc)
and its fork
[jonandel/ha-hildebrandglow-dcc](https://github.com/jonandel/ha-hildebrandglow-dcc)
showed what was possible, and are the right choice if you want a simple
"usage today" sensor or live-style sensors. This integration was written from
scratch, with their projects and Glowmarkt's API documentation as references,
and has a different domain (`ha_glow_dcc`), so it **runs side by side** with
them and never touches them. If you want local, real-time power, a Glow
display (IHD/CAD) with an MQTT integration is the better tool, and it can run
alongside this one.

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
- **Can't fill gaps Glowmarkt never receives**, and only re-reads the last 7
  days, so history Glowmarkt fills in later than that isn't picked up (see [the roadmap](ROADMAP.md)).
- **Read-only.** Apart from asking Glowmarkt to fetch new data from the DCC
  each half hour, it never changes your tariff, account or Bright settings.
- **No prepayment balance or top-ups.**

## Constraints

- **Cloud only**, using your Bright app email and password. If Glowmarkt is
  down or slow, imports wait and the next poll tries again.
- **Great Britain only** (England, Scotland, Wales): smart meters that send
  data over the DCC (SMETS2, or SMETS1 meters that have been moved onto the
  DCC), set up in the Bright app. Not Northern Ireland. Costs are in pounds.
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
- **First import takes a while:** about 20 seconds per meter for six months.
- **Home Assistant 2026.9 or later.**

## Before you start: a Bright account

The integration reads your data from Hildebrand's Glowmarkt service, so you
need a free account with **Bright**, Hildebrand's app. You don't need any Glow
hardware.

1. **Get the Bright app** (iPhone or Android), or use Bright's website on a
   computer.
   > **Firefox:** at the time of writing, Bright's website doesn't work
   > properly in Firefox. Use the app, or another browser such as Chrome, Edge
   > or Safari.
2. **Create an account** with your email address and a password. This is the
   login you'll give Home Assistant later.
3. **Add your home** and follow the steps to find your meters. Keep a recent
   energy bill to hand, as you may be asked for details from it. Give your
   consent for Bright to read your smart meter data.
4. **Wait for data to appear in the Bright app.** Checking your meters and the
   first readings can take anything from a few hours to a few days. Once you
   can see your usage in Bright, carry on below.

Your consent lasts a limited time. When it is about to run out, the
integration warns you in **Settings → Repairs**, and you renew it in Bright.

## Installing

**With HACS / the Marketplace (recommended):** open it, add
`https://github.com/david40i9/ha-glow-dcc` as a **custom repository** of type
*Integration*, install **Glow DCC**, and restart Home Assistant.

**By hand:** download the newest release from the
[Releases page](https://github.com/david40i9/ha-glow-dcc/releases) (Source code
zip), and copy its `custom_components/ha_glow_dcc` folder into your Home
Assistant `config/custom_components/` folder, so you end up with
`config/custom_components/ha_glow_dcc/manifest.json`. Restart Home Assistant.

Then go to **Settings → Devices & services → Add integration**, search for
**Glow DCC** and enter your Bright app email and password. A device appears
for each property. The first import runs in the background, so allow a few
minutes before looking at the statistics.

**Updating:** update in HACS, or replace the folder, and restart. Settings,
tariff and meter readings are kept. **Removing:** delete the entry under
**Settings → Devices & services**, then the folder (or uninstall in HACS) and
restart. The statistics it wrote stay in your history, and your other Glow
integration is never affected.

## Checking the numbers

1. Open **Developer tools → Statistics** and search for "Glow".
2. Add a **Statistics graph** card (period **Day**, stat type **Change**) and
   compare a few days with your bill or your supplier's app. Days after a
   night of heavy use are the best test.
3. If you already have another energy source on the Energy dashboard (another
   integration, an inverter or a clamp meter), compare against that too before
   you switch. Old history stays where it was.

## Statistics it writes

For each property, one statistic per data stream. Each is named after the
property, for example "Glow electricity import (*your property*)".

| Statistic | Unit | Resolution | Updated | When it appears |
|---|---|---|---|---|
| Glow electricity import | kWh | 1 hour | :07 and :37 past each hour | Always, if you have electricity |
| Glow electricity import cost | GBP | 1 hour | :07 and :37 | If Glowmarkt has cost data or you enter a tariff |
| Glow electricity export | kWh | 1 hour | :07 and :37 | Only if your account has an export feed |
| Glow gas | kWh | 1 hour | :07 and :37 | If you have gas |
| Glow gas cost | GBP | 1 hour | :07 and :37 | If Glowmarkt has gas cost data or you enter a gas tariff |

Each statistic gets a new row only once readings for that hour have reached
Glowmarkt, usually 2 to 8 hours after the event. A statistic appears in
Home Assistant only after its first row is written, so a meter with no data yet
has none.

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

Each property's device has these sensors. *Meter* is "Electricity import",
"Electricity export" or "Gas". All of them update after each import, at :07
and :37 past each hour.

| Sensor | Shows | Import | Export | Gas |
|---|---|:-:|:-:|:-:|
| *Meter* today | kWh so far today, as far as Glowmarkt has it | ✓ | ✓ | ✓ |
| *Meter* yesterday | kWh for yesterday | ✓ | ✓ | ✓ |
| *Meter* cost today / cost yesterday | £, including the standing charge | ✓ | | ✓ |
| *Meter* unit rate | £/kWh now: your tariff if entered, otherwise Glowmarkt's | ✓ | | ✓ |
| *Meter* standing charge | £ per day | ✓ | | ✓ |
| *Meter* last half hour | kWh in the newest half hour, with the last 24 hours of half hours as a `readings` attribute for charts | ✓ | ✓ | ✓ |
| *Meter* latest data | When the newest half hour Glowmarkt holds ended. Its attributes say how many half hours in the 24 hours before that are still missing, and when the first gap is | ✓ | ✓ | ✓ |
| *Meter* no new data | On when the newest data is more than a day old | ✓ | ✓ | ✓ |
| *Meter* meter reading (estimated) | A reading you enter plus the usage since | ✓ | ✓ | |

The sensors and the statistics come from the same readings, but they aren't
the same thing. "Today" and "yesterday" are daily totals for cards and
automations. The statistics are hourly history for the Energy dashboard. For
example, "Electricity import today" should equal the day's total of the
"Glow electricity import" statistic once all of that day's data has arrived.
Smart meter data is hours late, so "today" starts low and catches up. Use these for cards and automations, not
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

## Reporting problems

Open an [issue](https://github.com/david40i9/ha-glow-dcc/issues) with your Home
Assistant version, the integration version and what you expected. Attach
**Download diagnostics** (below), which leaves out your email, password, meter
numbers and IDs. Please check anything else you paste for personal details.

## Credits

Thanks to HandyHat and jonandel for the original Glow integration for Home
Assistant, to Hildebrand for the Glowmarkt API, and to the authors of other
Glow forks whose endpoint lists helped as a starting point. This project is
not affiliated with Hildebrand, Glowmarkt or the DCC.

## Licence

MIT. See [LICENSE](LICENSE).
