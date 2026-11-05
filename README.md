# Glow DCC for Home Assistant

A Home Assistant integration that reads your smart meter data from the
Hildebrand Glowmarkt API (the service behind the **Bright** app) and puts
correct half-hourly electricity and gas usage and cost into the Energy
dashboard, even when the data reaches Glowmarkt hours late.

> **Status: early alpha.** You can add it from the UI and it finds your meters
> (one device per property), but it does not create sensors or statistics yet.
> Those follow in the next releases.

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

## What it will provide

- Electricity import, electricity export (if your account has it) and gas
- Usage in kWh and cost in GBP, as hourly long-term statistics for the Energy
  dashboard, back-filled as far as Glowmarkt holds data
- Sensors for yesterday and today so far, unit rate and standing charge
- Warnings in Repairs when data stops arriving or your data consent is about
  to expire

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
