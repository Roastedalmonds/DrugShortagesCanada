#!/usr/bin/env python3
"""
Incrementally update the local Health Product Shortages Canada shortage CSV.

The script:
1. Reads the existing flattened CSV.
2. Finds the latest created_date already present.
3. Authenticates to https://healthproductshortages.ca/api/v1.
4. Downloads the API search listing.
5. Keeps shortage reports with created_date from the latest local date through
   today's date.
6. Upserts by report id and rewrites the CSV.

The HPSC public API documentation lists /search pagination but does not document
a created_date server-side filter, so this script filters locally after paging
through the API results.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime
from pathlib import Path
from typing import Any


API_BASE = "https://healthproductshortages.ca/api/v1"
DEFAULT_CSV = Path(
    "data/hpsc_shortages_2016_may_2026/"
    "hpsc_reports_2016-01-01_to_2026-05-31_shortage.csv"
)


class HpscError(RuntimeError):
    pass


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Update the local HPSC shortage CSV from the latest created_date through today."
    )
    parser.add_argument("--csv", default=str(DEFAULT_CSV), help="Existing shortage CSV to update in place.")
    parser.add_argument("--env-file", default="api-cred.env", help="Env file with HPSC credentials.")
    parser.add_argument("--api-base", default=API_BASE)
    parser.add_argument("--date-field", default="created_date")
    parser.add_argument("--id-field", default="id")
    parser.add_argument("--types", default="shortage", help="Comma-separated report types to keep.")
    parser.add_argument("--limit", type=int, default=100, help="API page size. The API currently caps this at 100.")
    parser.add_argument("--today", default=None, help="Override today's date as YYYY-MM-DD.")
    parser.add_argument("--search-pause-seconds", type=float, default=0.2)
    parser.add_argument("--no-backup", action="store_true", help="Do not create a timestamped .bak CSV.")
    parser.add_argument(
        "--delta-json",
        default=None,
        help="Optional path to save raw API records kept for the incremental date window.",
    )
    return parser.parse_args()


def load_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.exists():
        for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                value = value[1:-1]
            values[key.strip()] = value

    for key in ("HPSC_EMAIL", "HPSC_PASSWORD", "HPSC_AUTH_TOKEN"):
        env_value = os.environ.get(key)
        if env_value:
            values[key] = env_value
    return values


def parse_api_date(value: Any) -> date | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    normalized = text.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(normalized).date()
    except ValueError:
        pass
    try:
        return datetime.strptime(text[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def request_json(
    method: str,
    url: str,
    *,
    token: str | None = None,
    params: dict[str, Any] | None = None,
    form: dict[str, Any] | None = None,
    retries: int = 5,
    retry_backoff_seconds: float = 2.0,
    timeout: int = 60,
) -> tuple[dict[str, Any], dict[str, str]]:
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"

    data = None
    headers = {
        "Accept": "application/json",
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
    }
    if token:
        headers["auth-token"] = token
    if form is not None:
        data = urllib.parse.urlencode(form).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"

    transient_statuses = {400, 408, 409, 425, 429, 500, 502, 503, 504}
    last_error = ""
    for attempt in range(1, retries + 1):
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read().decode("utf-8")
                payload = json.loads(body) if body else {}
                return payload, dict(response.headers.items())
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            last_error = f"{method} {url} failed with HTTP {exc.code}: {body[:500]}"
            if exc.code not in transient_statuses or attempt == retries:
                raise HpscError(last_error) from exc
        except urllib.error.URLError as exc:
            last_error = f"{method} {url} failed: {exc.reason}"
            if attempt == retries:
                raise HpscError(last_error) from exc

        sleep_for = retry_backoff_seconds * attempt
        print(f"Request failed; retrying in {sleep_for:.1f}s ({attempt}/{retries})", flush=True)
        time.sleep(sleep_for)

    raise HpscError(last_error or f"{method} {url} failed")


def login(env: dict[str, str], api_base: str) -> str:
    if env.get("HPSC_AUTH_TOKEN"):
        return env["HPSC_AUTH_TOKEN"]

    email = env.get("HPSC_EMAIL")
    password = env.get("HPSC_PASSWORD")
    if not email or not password:
        raise HpscError("Set HPSC_EMAIL/HPSC_PASSWORD or HPSC_AUTH_TOKEN in the env file.")

    _, headers = request_json(
        "POST",
        f"{api_base}/login",
        form={"email": email, "password": password},
    )
    token = headers.get("auth-token")
    if not token:
        raise HpscError("Login succeeded but no auth-token header was returned.")
    return token


def read_csv(path: Path, date_field: str) -> tuple[list[dict[str, str]], list[str], date]:
    if not path.exists():
        raise HpscError(f"CSV does not exist: {path}")

    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise HpscError(f"CSV has no header: {path}")
        rows = list(reader)
        fieldnames = list(reader.fieldnames)

    latest: date | None = None
    for row in rows:
        row_date = parse_api_date(row.get(date_field))
        if row_date and (latest is None or row_date > latest):
            latest = row_date

    if latest is None:
        raise HpscError(f"No parseable {date_field!r} values found in {path}")
    return rows, fieldnames, latest


def report_type(record: dict[str, Any]) -> str:
    value = record.get("type")
    if isinstance(value, dict):
        return str(value.get("label", "")).lower()
    return str(value or "").lower()


def keep_record(
    record: dict[str, Any],
    *,
    date_field: str,
    start_date: date,
    end_date: date,
    wanted_types: set[str],
) -> bool:
    record_date = parse_api_date(record.get(date_field))
    if record_date is None or record_date < start_date or record_date > end_date:
        return False
    if "all" in wanted_types:
        return True

    normalized_type = report_type(record)
    if "shortage" in wanted_types and normalized_type == "shortage":
        return True
    if "discontinuance" in wanted_types and normalized_type in {"discontinuance", "discontinuation"}:
        return True
    return False


def flatten(value: Any, prefix: str = "") -> dict[str, Any]:
    rows: dict[str, Any] = {}
    if isinstance(value, dict):
        for key, child in value.items():
            child_prefix = f"{prefix}_{key}" if prefix else str(key)
            rows.update(flatten(child, child_prefix))
    elif isinstance(value, list):
        rows[prefix] = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    else:
        rows[prefix] = value
    return rows


def fetch_incremental_records(
    *,
    token: str,
    api_base: str,
    limit: int,
    date_field: str,
    start_date: date,
    end_date: date,
    wanted_types: set[str],
    pause_seconds: float,
) -> list[dict[str, Any]]:
    kept: list[dict[str, Any]] = []
    offset = 0
    total = None

    while total is None or offset < total:
        payload, _ = request_json(
            "GET",
            f"{api_base}/search",
            token=token,
            params={
                "orderby": "id",
                "order": "asc",
                "limit": limit,
                "offset": offset,
            },
        )
        page_records = payload.get("data", [])
        if not isinstance(page_records, list):
            raise HpscError("Search response did not contain a data array.")

        total = int(payload.get("total", len(page_records)))
        for record in page_records:
            if keep_record(
                record,
                date_field=date_field,
                start_date=start_date,
                end_date=end_date,
                wanted_types=wanted_types,
            ):
                kept.append(record)

        print(
            f"Scanned {min(offset + len(page_records), total):,} / {total:,}; "
            f"kept {len(kept):,}",
            flush=True,
        )

        if not page_records:
            break
        offset += int(payload.get("limit", limit) or limit)
        if pause_seconds > 0:
            time.sleep(pause_seconds)

    return kept


def merge_rows(
    existing_rows: list[dict[str, str]],
    existing_fieldnames: list[str],
    new_records: list[dict[str, Any]],
    id_field: str,
) -> tuple[list[dict[str, Any]], list[str], int, int]:
    merged_by_id: dict[str, dict[str, Any]] = {}
    order: list[str] = []

    for row in existing_rows:
        row_id = str(row.get(id_field, "")).strip()
        if not row_id:
            continue
        if row_id not in merged_by_id:
            order.append(row_id)
        merged_by_id[row_id] = dict(row)

    inserted = 0
    updated = 0
    new_fieldnames = list(existing_fieldnames)
    known_fields = set(new_fieldnames)

    for record in new_records:
        flat = flatten(record)
        row_id = str(flat.get(id_field, "")).strip()
        if not row_id:
            continue

        for key in flat:
            if key not in known_fields:
                known_fields.add(key)
                new_fieldnames.append(key)

        if row_id in merged_by_id:
            merged_by_id[row_id].update(flat)
            updated += 1
        else:
            merged_by_id[row_id] = flat
            order.append(row_id)
            inserted += 1

    return [merged_by_id[row_id] for row_id in order], new_fieldnames, inserted, updated


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    temp_path = path.with_suffix(path.suffix + ".tmp")
    with temp_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    temp_path.replace(path)


def main() -> int:
    args = parse_args()
    csv_path = Path(args.csv)
    env_path = Path(args.env_file)
    today = parse_api_date(args.today) if args.today else date.today()
    if today is None:
        raise HpscError(f"Could not parse --today value: {args.today}")

    existing_rows, fieldnames, latest_date = read_csv(csv_path, args.date_field)
    print(f"Existing rows: {len(existing_rows):,}")
    print(f"Latest {args.date_field}: {latest_date.isoformat()}")
    print(f"Fetching API records from {latest_date.isoformat()} through {today.isoformat()}")

    env = load_env(env_path)
    token = login(env, args.api_base)
    wanted_types = {item.strip().lower() for item in args.types.split(",") if item.strip()}
    new_records = fetch_incremental_records(
        token=token,
        api_base=args.api_base,
        limit=args.limit,
        date_field=args.date_field,
        start_date=latest_date,
        end_date=today,
        wanted_types=wanted_types,
        pause_seconds=args.search_pause_seconds,
    )

    if args.delta_json:
        delta_path = Path(args.delta_json)
        delta_path.parent.mkdir(parents=True, exist_ok=True)
        delta_path.write_text(json.dumps(new_records, ensure_ascii=False, indent=2), encoding="utf-8")

    merged_rows, merged_fieldnames, inserted, updated = merge_rows(
        existing_rows,
        fieldnames,
        new_records,
        args.id_field,
    )

    if not args.no_backup:
        backup_path = csv_path.with_suffix(csv_path.suffix + f".{datetime.now():%Y%m%d_%H%M%S}.bak")
        shutil.copy2(csv_path, backup_path)
        print(f"Backup written: {backup_path}")

    write_csv(csv_path, merged_rows, merged_fieldnames)
    print(f"API records kept for date window: {len(new_records):,}")
    print(f"Rows inserted: {inserted:,}")
    print(f"Rows refreshed: {updated:,}")
    print(f"Final CSV rows: {len(merged_rows):,}")
    print(f"Updated CSV: {csv_path}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except HpscError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
