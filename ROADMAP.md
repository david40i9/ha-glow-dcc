# Roadmap

Plans, not promises. Open an issue if something here matters to you.

## Next: re-check older gaps (0.1.8)

After the first back-fill, the integration re-reads only the last 7 days, so
history that Glowmarkt fills in later than that is never picked up. Planned:

- A setup and **Configure** option to re-check older days, with a choice of how
  far back (30, 90 or 365 days) and how often (for example daily).
- On by default for new installs, off for existing ones until you choose.
- A "re-check gaps now" action, and diagnostics showing what it filled in.

## Before going public (to do)

- [ ] Merge the privacy sweep and README (#18).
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
