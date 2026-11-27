# Roadmap

Plans, not promises. Open an issue if something here matters to you.

## Next versions (in this order)

Agreed with the maintainer on 27 Nov 2026.

1. **Rename to "UK Smart Meter Statistics"**: done in 0.2.0 (internal name
   `uk_smart_meter_statistics`). Existing "Glow DCC" installs need to remove the
   old entry and add the new one; see the CHANGELOG.
2. **"Add to your Energy dashboard?"** (done) as an opt-in step at setup, plus
   an entry under Configure for people who skipped it (a Repairs fix button was
   dropped as unnecessary). It only adds
   sources, never replaces or removes any, and defaults to "don't change" if a
   grid or gas source already exists. If Home Assistant's internal energy code
   changes, it falls back to step-by-step instructions.
3. **Clear entity names**: done in 0.2.0. Devices are "Smart meter -
   *property*" and entity IDs start with `smart_meter_`, so they don't clash
   with the "DCC Sourced ..." names used by other Glow integrations.
4. **"Ignore this property"** option (done) (for an old address whose data Glowmarkt
   refuses), instead of a permanent warning and unavailable sensors.
5. **First-run help** (done): a next-steps note after setup, and a "first 10 minutes"
   section at the top of the README.
6. **Re-check older gaps** (done): a setup and Configure option, with a choice of how
   far back (30, 90 or 365 days) and how often (for example daily), on by
   default for new installs and off for existing ones. Plus a "re-check gaps
   now" action and diagnostics showing what it filled in. Today only the last 7
   days are re-read.

Decided against: hiding the less-used sensors by default.

## Before going public (to do)

- [x] Merge the privacy sweep and README (#18).
- [x] Do the rename (item 1 above) before the repository goes public.
- [ ] Decide what to do about PR edit histories that still hold old
      session links (GitHub Support can clear them).
- [x] Read Glowmarkt's terms of use for the API and check this kind of use (done 27 Nov 2026: personal use via your own account is allowed; README now has a "Terms and fair use" section)
      is allowed.
- [ ] Update the README's install steps for the first release (the HACS and
      by-hand instructions are provisional).
- [ ] Make the repository public.
- [ ] Switch the `protect main` ruleset (created, currently disabled) to
      **Active**: pull request required, 0 approvals, checks "Lint, type-check
      and test", "Hassfest" and "HACS validation", no force-pushes, no deletion.
      Rulesets need a public repo on the Free plan.
- [ ] Turn on Dependabot alerts and "Automatically delete head branches".
- [ ] Optionally allow squash merges only.
- [ ] Check the HACS validation job passes now it can run.

## Then: public beta (0.2.0-beta)

Make the repository public, release as a pre-release, installed from HACS as a
custom repository, and collect reports from other accounts, meters and tariffs.

## Later

- 1.0 once a few other people have used it without problems.
- Submit to the HACS default list.
- Export and gas: better handling of feeds that arrive late or in lumps.
