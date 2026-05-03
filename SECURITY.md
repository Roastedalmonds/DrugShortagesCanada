# Security

Do not commit real Health Product Shortages Canada credentials.

This repository ignores local `.env` files, `api-cred.env`, `API-Current.env`, raw API exports in `data/`, and generated workbooks in `outputs/`. Use `api-cred.example.env` as the template for local credential setup.

Before publishing, run a secret scan or at minimum inspect staged files:

```powershell
git status --short
git diff --cached --name-only
```

If credentials were ever committed, rotate them before making the repository public.
