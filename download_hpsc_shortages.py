#!/usr/bin/env python3
"""
Batch download Health Product Shortages Canada report data.

Default behavior downloads all reports from the /api/v1/search endpoint, filters
to shortage reports created from 2016-01-01 through 2026-05-31, and writes raw
JSON plus flattened CSV files.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any


API_BASE = "https://healthproductshortages.ca/api/v1"
DEFAULT_START = "2016-01-01"
DEFAULT_END = "2026-05-31"
DEFAULT_LIMIT = 100


class ApiError(RuntimeError):
    pass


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
        if os.environ.get(key):
            values[key] = os.environ[key]
    return values


def parse_date(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").date()


def value_to_date(value: Any) -> date | None:
    if not value:
        return None
    if isinstance(value, str):
        normalized = value.replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(normalized).date()
        except ValueError:
            try:
                return datetime.strptime(value[:10], "%Y-%m-%d").date()
            except ValueError:
                return None
    return None


def request_json(
    method: str,
    url: str,
    *,
    token: str | None = None,
    params: dict[str, Any] | None = None,
    form: dict[str, Any] | None = None,
    timeout: int = 60,
    retries: int = 5,
    retry_backoff_seconds: float = 2.0,
) -> tuple[dict[str, Any], dict[str, str]]:
    if params:
        query = urllib.parse.urlencode(params)
        url = f"{url}?{query}"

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
    last_error: str | None = None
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
                raise ApiError(last_error) from exc
        except urllib.error.URLError as exc:
            last_error = f"{method} {url} failed: {exc.reason}"
            if attempt == retries:
                raise ApiError(last_error) from exc

        sleep_for = retry_backoff_seconds * attempt
        print(f"Request failed; retrying in {sleep_for:.1f}s ({attempt}/{retries})", flush=True)
        time.sleep(sleep_for)

    raise ApiError(last_error or f"{method} {url} failed")


def login(env: dict[str, str], api_base: str) -> str:
    if env.get("HPSC_AUTH_TOKEN"):
        return env["HPSC_AUTH_TOKEN"]

    email = env.get("HPSC_EMAIL")
    password = env.get("HPSC_PASSWORD")
    if not email or not password:
        raise ApiError("Set HPSC_EMAIL/HPSC_PASSWORD or HPSC_AUTH_TOKEN in the env file.")

    _, headers = request_json(
        "POST",
        f"{api_base}/login",
        form={"email": email, "password": password},
    )
    token = headers.get("auth-token")
    if not token:
        raise ApiError("Login succeeded but no auth-token header was returned.")
    return token


def get_path_value(record: dict[str, Any], field: str) -> Any:
    value: Any = record
    for part in field.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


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


def write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def write_csv(path: Path, records: list[dict[str, Any]]) -> None:
    flat_records = [flatten(record) for record in records]
    fieldnames = sorted({key for record in flat_records for key in record})
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(flat_records)


def report_type(record: dict[str, Any]) -> str:
    value = record.get("type")
    if isinstance(value, dict):
        return str(value.get("label", "")).lower()
    return str(value or "").lower()


def keep_record(
    record: dict[str, Any],
    *,
    start: date,
    end: date,
    date_field: str,
    report_types: set[str],
) -> bool:
    record_date = value_to_date(get_path_value(record, date_field))
    if not record_date or record_date < start or record_date > end:
        return False

    if "all" in report_types:
        return True

    normalized_type = report_type(record)
    if "shortage" in report_types and normalized_type == "shortage":
        return True
    if "discontinuance" in report_types and normalized_type in {"discontinuance", "discontinuation"}:
        return True
    return False


def search_all(token: str, api_base: str, limit: int, pause_seconds: float) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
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
            raise ApiError("Search response did not contain a data array.")

        total = int(payload.get("total", len(page_records)))
        returned_limit = int(payload.get("limit", limit) or limit)
        records.extend(page_records)

        print(f"Fetched {len(records):,} / {total:,} search records", flush=True)
        if not page_records:
            break
        offset += returned_limit
        if pause_seconds > 0:
            time.sleep(pause_seconds)

    return records


def fetch_details(
    records: list[dict[str, Any]],
    *,
    token: str,
    api_base: str,
    details_dir: Path,
    pause_seconds: float,
) -> None:
    details_dir.mkdir(parents=True, exist_ok=True)
    for index, record in enumerate(records, start=1):
        record_id = record.get("id")
        if not record_id:
            continue

        normalized_type = report_type(record)
        if normalized_type == "shortage":
            endpoint = "shortages"
        elif normalized_type in {"discontinuance", "discontinuation"}:
            endpoint = "discontinuances"
        else:
            print(f"Skipping report {record_id}: unknown report type {normalized_type!r}", flush=True)
            continue

        output_path = details_dir / f"{endpoint}_{record_id}.json"
        if output_path.exists():
            continue

        payload, _ = request_json("GET", f"{api_base}/{endpoint}/{record_id}", token=token)
        write_json(output_path, payload)
        print(f"Fetched detail {index:,} / {len(records):,}: {endpoint}/{record_id}", flush=True)
        if pause_seconds > 0:
            time.sleep(pause_seconds)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Download HPSC shortage report data.")
    parser.add_argument("--env-file", default="api-cred.env", help="Path to env file containing HPSC credentials.")
    parser.add_argument("--output-dir", default="data/hpsc_shortages_2016_may_2026")
    parser.add_argument("--api-base", default=API_BASE)
    parser.add_argument("--start", default=DEFAULT_START)
    parser.add_argument("--end", default=DEFAULT_END)
    parser.add_argument("--date-field", default="created_date", help="Report date field used for filtering.")
    parser.add_argument(
        "--types",
        default="shortage",
        help="Comma-separated report types: shortage, discontinuance, or all.",
    )
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="Search page size. API currently caps at 100.")
    parser.add_argument(
        "--search-pause-seconds",
        type=float,
        default=0.2,
        help="Delay between search page requests.",
    )
    parser.add_argument(
        "--fetch-details",
        action="store_true",
        help="Also fetch detailed per-report JSON files. This can take many hours under the 1000/hour rate limit.",
    )
    parser.add_argument(
        "--detail-pause-seconds",
        type=float,
        default=4.0,
        help="Delay between detail requests. 4 seconds keeps detail mode under 1000 requests/hour.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    start = parse_date(args.start)
    end = parse_date(args.end)
    report_types = {item.strip().lower() for item in args.types.split(",") if item.strip()}

    env = load_env(Path(args.env_file))
    token = login(env, args.api_base)
    all_records = search_all(token, args.api_base, args.limit, args.search_pause_seconds)
    filtered = [
        record
        for record in all_records
        if keep_record(
            record,
            start=start,
            end=end,
            date_field=args.date_field,
            report_types=report_types,
        )
    ]

    label = f"{args.start}_to_{args.end}_{'_'.join(sorted(report_types))}"
    raw_path = output_dir / f"hpsc_reports_{label}.raw.json"
    csv_path = output_dir / f"hpsc_reports_{label}.csv"
    manifest_path = output_dir / "manifest.json"

    write_json(raw_path, filtered)
    write_csv(csv_path, filtered)
    write_json(
        manifest_path,
        {
            "downloaded_at": datetime.now(timezone.utc).isoformat(),
            "api_base": args.api_base,
            "date_field": args.date_field,
            "start": args.start,
            "end": args.end,
            "types": sorted(report_types),
            "search_records_downloaded": len(all_records),
            "records_written": len(filtered),
            "raw_json": str(raw_path),
            "csv": str(csv_path),
            "detail_mode": bool(args.fetch_details),
            "source_documentation": "https://healthproductshortages.ca/blog/52",
        },
    )

    if args.fetch_details:
        fetch_details(
            filtered,
            token=token,
            api_base=args.api_base,
            details_dir=output_dir / "details",
            pause_seconds=args.detail_pause_seconds,
        )

    print(f"Wrote {len(filtered):,} filtered records")
    print(f"Raw JSON: {raw_path}")
    print(f"CSV: {csv_path}")
    print(f"Manifest: {manifest_path}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ApiError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
