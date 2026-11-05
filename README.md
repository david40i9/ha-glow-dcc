# Glow DCC for Home Assistant

A Home Assistant integration that reads your smart meter data from the
Hildebrand Glowmarkt API (the service behind the **Bright** app) and puts
correct half-hourly electricity and gas usage and cost into the Energy
dashboard, even when the data reaches Glowmarkt hours late.

> **Status: early alpha.** You can add it from the UI. It finds your meters
> (one device per property) and imports half-hourly usage and cost into
> long-term statistics for the Energy dashboard, back-filled to the first
> reading Glowmarkt holds. You can enter your tariff to add the standing
> charge and check Glowmarkt's cost. Sensors show today and yesterday, the
> rates, whether data has stopped arriving and an estimated meter reading.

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

## Installing the alpha

Needs Home Assistant 2026.9 or later.

While this repository is private, HACS cannot install it, so copy it by hand:

1. Download the repository (Code → Download ZIP) and unzip it.
2. Copy the `custom_components/ha_glow_dcc` folder into your Home Assistant
   `config/custom_components/` folder (for example with the Samba share or
   Studio Code Server add-on).
3. Restart Home Assistant.
4. Go to **Settings → Devices & services → Add integration**, search for
   **Glow DCC** and enter your Bright email and password.

Your existing Glow integration is not affected. To remove the alpha, delete
the integration entry, then the `ha_glow_dcc` folder, and restart.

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
energy was used. The last 3 days are re-read on every poll, so data that turns
up late is slotted in and the running totals after it are corrected.

To look at them without touching your Energy dashboard: **Developer tools →
Statistics**, search for "Glow". To use them: **Settings → Dashboards →
Energy**, add a grid consumption or gas source and pick the Glow statistic;
for cost, choose "Use an entity tracking the total costs" and pick the
matching cost statistic.

The first import after setup fetches all history in 10-day chunks, about 20
seconds per stream for six months of data. If Glowmarkt refuses data for a
meter (for example an old property whose consent has expired), that meter is
skipped with one warning in the log.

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
10p), a warning appears in **Settings → Repairs**. Saving a change rebuilds the
cost history from the start.

## Sensors

Each property's device has, for each meter:

| Sensor | Shows |
|---|---|
| *Meter* today | kWh so far today, as far as Glowmarkt has it |
| *Meter* yesterday | kWh for yesterday |
| *Meter* cost today / cost yesterday | £, including the standing charge |
| *Meter* unit rate | £/kWh now: your tariff if entered, otherwise Glowmarkt's |
| *Meter* standing charge | £ per day |
| *Meter* latest data | When the newest half hour Glowmarkt holds ended |
| *Meter* no new data | On when the newest data is more than a day old |

| *Meter* meter reading (estimated) | Electricity only: a reading you enter plus the usage since |

(Export has usage, latest data and meter reading only.) Smart meter data is hours late, so
"today" starts low and catches up. Use these for cards and automations, not
for the Energy dashboard: use the statistics above there. The unit rate can
also be used as the Energy dashboard's "entity with the current price".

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

## What it will provide

- Electricity import, electricity export (if your account has it) and gas
- Usage in kWh and cost in GBP, as hourly long-term statistics for the Energy
  dashboard, back-filled as far as Glowmarkt holds data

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
