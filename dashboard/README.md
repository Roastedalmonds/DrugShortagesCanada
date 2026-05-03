# Drug Shortages Canada Dashboard

Observable Framework dashboard for Health Product Shortages Canada shortage timelines.

## Local Development

```powershell
cd dashboard
npm install
npm run dev
```

Open <http://127.0.0.1:3000/>.

## Build

```powershell
cd dashboard
npm run build
```

The static site is written to `dashboard/dist/`.

## Data

The dashboard ships with a generated public-data snapshot at `src/data/shortages.json`.

When the local source CSV exists at:

```text
../data/hpsc_shortages_2016_may_2026/hpsc_reports_2016-01-01_to_2026-05-31_shortage.csv
```

`npm run data` rebuilds the JSON snapshot from that CSV. In GitHub Actions, if the raw CSV is not present, the build uses the committed JSON snapshot.
