# Test fixtures

Real Glowmarkt API responses, anonymised before they were added here:

- every ID is replaced with a fake one (`00000000-0000-4000-8000-...`)
- meter point numbers, serials, addresses, owner and application IDs removed
- timestamps and half-hourly values kept as returned, so tests see real
  patterns: late data as `null`, cost as `0`, and the October clock change

Never add an unedited response. Replace or remove anything that identifies a
person, a property or a meter.
