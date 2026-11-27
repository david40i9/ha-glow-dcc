# Roadmap

Plans, not promises. Open an issue if something here matters to you.

## Next versions (in this order)

Agreed with the maintainer on 27 Nov 2026.

1. **Rename to "UK Smart Meter Statistics"** (chosen 27 Nov 2026; do it before
   going public, because a domain change after launch breaks everyone's
   setup). Proposed domain: `uk_smart_meter_statistics`, still to be
   confirmed. This changes the folder, manifest, statistic IDs, repository name
   and README. Keep "Glow", "Glowmarkt" and "Bright" in the description and
   README so people searching for them still find it. Update every "Glow DCC"
   in the README and UI (for example **Devices & services → Glow DCC →
   Configure**) to the new name. Existing history stays
   under the old statistic names and is back-filled again under the new ones.
2. **"Add to your Energy dashboard?"** as an opt-in step at the end of setup,
   plus a **Repairs fix button** for people who skipped it. It only adds
   sources, never replaces or removes any, and defaults to "don't change" if a
   grid or gas source already exists. If Home Assistant's internal energy code
   changes, it falls back to step-by-step instructions.
3. **Clear entity names** that don't clash with the older "DCC Sourced ..."
   names used by other Glow integrations.
4. **"Ignore this property"** option (for an old address whose data Glowmarkt
   refuses), instead of a permanent warning and unavailable sensors.
5. **First-run help:** a next-steps note after setup, and a "first 10 minutes"
   section at the top of the README.
6. **Re-check older gaps:** a setup and Configure option, with a choice of how
   far back (30, 90 or 365 days) and how often (for example daily), on by
   default for new installs and off for existing ones. Plus a "re-check gaps
   now" action and diagnostics showing what it filled in. Today only the last 7
   days are re-read.

Decided against: hiding the less-used sensors by default.

## Before going public (to do)

- [ ] Merge the privacy sweep and README (#18).
- [ ] Do the rename (item 1 above) before the repository goes public.
- [ ] Rewrite the README's "Installing" section for the release (new name,
      repository URL and HACS steps).
- [ ] Decide what to do about PR edit histories that still hold old
      session links (GitHub Support can clear them).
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
