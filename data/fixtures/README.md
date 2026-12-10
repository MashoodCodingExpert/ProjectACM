# Fixture data (synthetic)

Everything in this folder is **synthetic demo data**. None of it is a real price, listing,
store ID, commute time or campus statistic. It exists so the app runs locally with no API keys.

- Files are prefixed `synthetic_`.
- They load only with `DEMO_MODE=true` (or `seed --demo`), and are stored with
  `source_registry.is_fixture = true` so every screen shows a demo badge.
- Production never falls back to these files. If verified data is missing, the app shows
  "unavailable" instead.

The synthetic housing files (`synthetic_utd_properties.json`, `synthetic_utd_housing_posts.json`)
are used only by the tests. The demo seed loads real sample listings from
`data/sample/utd_sample_housing.json` instead.

Replace the price files with verified data by editing the CSV and re-running the seed command
(spec section 15).
