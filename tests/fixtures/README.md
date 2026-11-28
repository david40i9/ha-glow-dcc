# Test fixtures

Real Glowmarkt API responses, anonymised before they were added here:

- every ID is replaced with a fake one (`00000000-0000-4000-8000-...`)
- meter point numbers, serials, addresses, owner and application IDs removed
- timestamps kept as returned, and half-hourly usage and cost scaled by a
  constant factor, so tests see realistic patterns (late data as `null`, cost
  as `0`, and the October clock change). The amounts are not real, but the
  timing and daily shape of the usage are
- prices (unit rates and standing charges) replaced with round example values

Never add an unedited response. Replace or remove anything that identifies a
person, a property or a meter.
