# Drug Shortages Canada

Public Observable Framework dashboard for exploring Health Product Shortages Canada drug shortage timelines.

The dashboard can group shortage timelines by company or active ingredient, filter by status/date/search text, and color Gantt bars by shortage status.

## Repository Structure

```text
.
├── .github/workflows/deploy.yml      # GitHub Pages deployment
├── dashboard/                        # Observable Framework app
│   ├── src/index.md                  # Dashboard page
│   ├── src/styles.css                # Dashboard styling
│   ├── src/data/shortages.json       # Public generated data snapshot
│   └── scripts/build_dashboard_data.py
├── api-cred.example.env              # Credential template only
├── download_hpsc_shortages.ps1       # Optional local data export helper
├── download_hpsc_shortages.py        # Optional local data export helper
├── update_hpsc_shortages_csv.py      # Optional local CSV updater
└── SECURITY.md
```

Local credential files, raw exports, generated workbooks, build output, caches, and logs are ignored by `.gitignore`.

Use `git add` / `git commit` to publish this project. Do not drag-and-drop the entire local folder into GitHub, because that can bypass `.gitignore` and upload local-only files such as `api-cred.env`.

## Run Locally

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

## Deploy To GitHub Pages

1. Push this repository to GitHub.
2. In the repository settings, enable GitHub Pages with GitHub Actions as the source.
3. Push to `main`, or run the `Deploy dashboard` workflow manually.

The workflow builds `dashboard/` and uploads `dashboard/dist/`.

## Updating Data Locally

Credentials are only needed when downloading or updating raw HPSC data. Copy the example file and fill it locally:

```powershell
Copy-Item api-cred.example.env api-cred.env
```

Then run one of the local export/update helpers. Do not commit `api-cred.env`, `data/`, or `outputs/`.
