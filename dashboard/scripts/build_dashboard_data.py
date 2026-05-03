from __future__ import annotations

import csv
import json
import re
from collections import Counter
from datetime import datetime, date, timezone
from pathlib import Path


APP_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE_CSV = REPO_ROOT / "data" / "hpsc_shortages_2016_may_2026" / "hpsc_reports_2016-01-01_to_2026-05-31_shortage.csv"
OUT_DIR = APP_ROOT / "src" / "data"
OUT_JSON = OUT_DIR / "shortages.json"
DATASET_END = date(2026, 5, 31)


def parse_date(value: str | None) -> date | None:
    if not value:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        pass
    try:
        return datetime.strptime(text[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def clean_text(value: str | None, fallback: str = "Unknown") -> str:
    text = re.sub(r"\s+", " ", (value or "").strip())
    return text if text else fallback


def boolish(value: str | None) -> bool:
    return str(value or "").strip().lower() == "true"


def ingredient_list(row: dict[str, str]) -> list[str]:
    text = row.get("en_ingredients") or ""
    parts = [clean_text(p, "") for p in re.split(r"[\n;|]+", text) if clean_text(p, "")]
    if parts:
        return sorted(set(parts))

    raw = row.get("drug_drug_ingredients") or ""
    if not raw:
        return ["Unknown"]
    try:
        parsed = json.loads(raw)
        items = parsed if isinstance(parsed, list) else [parsed]
        names = []
        for item in items:
            ingredient = item.get("ingredient", {}) if isinstance(item, dict) else {}
            name = clean_text(ingredient.get("en_name"), "")
            if name:
                names.append(name)
        return sorted(set(names)) or ["Unknown"]
    except Exception:
        return ["Unknown"]


def main() -> None:
    if not SOURCE_CSV.exists():
        if OUT_JSON.exists():
            print(f"Source CSV not found; using existing {OUT_JSON.relative_to(APP_ROOT)}")
            return
        raise FileNotFoundError(f"Source CSV not found: {SOURCE_CSV}")

    records: list[dict[str, object]] = []
    status_counts: Counter[str] = Counter()
    company_counts: Counter[str] = Counter()
    ingredient_counts: Counter[str] = Counter()
    min_start: date | None = None
    max_end: date | None = None
    skipped_no_start = 0

    with SOURCE_CSV.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            start = (
                parse_date(row.get("actual_start_date"))
                or parse_date(row.get("anticipated_start_date"))
                or parse_date(row.get("created_date"))
            )
            if start is None:
                skipped_no_start += 1
                continue

            actual_end = parse_date(row.get("actual_end_date"))
            estimated_end = parse_date(row.get("estimated_end_date"))
            end = actual_end or estimated_end
            open_ended = end is None
            display_end = end or DATASET_END
            if display_end < start:
                display_end = start

            ingredients = ingredient_list(row)
            company = clean_text(row.get("company_name") or row.get("drug_company_name"))
            brand = clean_text(row.get("en_drug_brand_name") or row.get("drug_brand_name"), "Unnamed drug")
            common = clean_text(row.get("en_drug_common_name"), "")
            status = clean_text(row.get("status"), "unknown")
            reason = clean_text(row.get("shortage_reason_en_reason"), "Not specified")
            duration_days = (display_end - start).days + 1

            record = {
                "id": int(row["id"]) if (row.get("id") or "").isdigit() else row.get("id"),
                "company": company,
                "ingredients": ingredients,
                "brand": brand,
                "commonName": common,
                "din": clean_text(row.get("din") or row.get("drug_din"), ""),
                "status": status,
                "reason": reason,
                "atcNumber": clean_text(row.get("atc_number"), ""),
                "atcDescription": clean_text(row.get("atc_description"), ""),
                "strength": clean_text(row.get("drug_strength"), ""),
                "dosageForm": clean_text(row.get("drug_dosage_form"), ""),
                "route": clean_text(row.get("drug_route"), ""),
                "packageQuantity": clean_text(row.get("drug_package_quantity"), ""),
                "start": start.isoformat(),
                "end": end.isoformat() if end else None,
                "displayEnd": display_end.isoformat(),
                "openEnded": open_ended,
                "durationDays": duration_days,
                "resolved": boolish(row.get("resolved")),
                "avoided": boolish(row.get("avoided")),
                "advance": boolish(row.get("advance")),
                "lateSubmission": boolish(row.get("late_submission")),
                "unknownEstimatedEndDate": boolish(row.get("unknown_estimated_end_date")),
            }
            records.append(record)
            status_counts[status] += 1
            company_counts[company] += 1
            for ingredient in ingredients:
                ingredient_counts[ingredient] += 1
            min_start = start if min_start is None else min(min_start, start)
            max_end = display_end if max_end is None else max(max_end, display_end)

    payload = {
        "metadata": {
            "sourceCsv": str(SOURCE_CSV.relative_to(REPO_ROOT)).replace("\\", "/"),
            "documentationWorkbook": "outputs/hpsc_documentation/hpsc_shortage_csv_documentation.xlsx",
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "recordCount": len(records),
            "skippedNoStartDate": skipped_no_start,
            "datasetEnd": DATASET_END.isoformat(),
            "dateExtent": [
                min_start.isoformat() if min_start else None,
                max_end.isoformat() if max_end else None,
            ],
            "statusCounts": dict(status_counts),
            "companyCount": len(company_counts),
            "ingredientCount": len(ingredient_counts),
            "topCompanies": company_counts.most_common(20),
            "topIngredients": ingredient_counts.most_common(20),
        },
        "records": records,
    }

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Wrote {OUT_JSON.relative_to(APP_ROOT)} with {len(records):,} records")


if __name__ == "__main__":
    main()
