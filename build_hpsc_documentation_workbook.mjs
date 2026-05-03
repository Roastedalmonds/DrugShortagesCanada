import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { SpreadsheetFile, Workbook } from "@oai/artifact-tool";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const csvPath = path.resolve(
  __dirname,
  "data/hpsc_shortages_2016_may_2026/hpsc_reports_2016-01-01_to_2026-05-31_shortage.csv",
);
const outputDir = path.resolve(__dirname, "outputs/hpsc_documentation");
const outputPath = path.join(outputDir, "hpsc_shortage_csv_documentation.xlsx");
const sourceApi = "https://healthproductshortages.ca/api/v1";
const sourceDocs = "https://healthproductshortages.ca/blog/52";

function parseCsv(text) {
  const rows = [];
  let row = [];
  let value = "";
  let inQuotes = false;

  for (let i = 0; i < text.length; i += 1) {
    const char = text[i];
    const next = text[i + 1];

    if (inQuotes) {
      if (char === '"' && next === '"') {
        value += '"';
        i += 1;
      } else if (char === '"') {
        inQuotes = false;
      } else {
        value += char;
      }
      continue;
    }

    if (char === '"') {
      inQuotes = true;
    } else if (char === ",") {
      row.push(value);
      value = "";
    } else if (char === "\n") {
      row.push(value);
      rows.push(row);
      row = [];
      value = "";
    } else if (char !== "\r") {
      value += char;
    }
  }

  if (value.length > 0 || row.length > 0) {
    row.push(value);
    rows.push(row);
  }
  return rows;
}

function parseDate(value) {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return date;
}

function isBool(value) {
  return /^(true|false)$/i.test(value);
}

function isNumeric(value) {
  return value !== "" && Number.isFinite(Number(value));
}

function pct(value) {
  return Number(value.toFixed(4));
}

function truncate(value, max = 140) {
  const text = value == null ? "" : String(value);
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

function addCount(map, key) {
  const normalized = key == null || key === "" ? "(blank)" : String(key);
  map.set(normalized, (map.get(normalized) || 0) + 1);
}

function sortedCounts(map, limit = Infinity) {
  return [...map.entries()]
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .slice(0, limit)
    .map(([name, count]) => [name, count]);
}

function describeColumn(name) {
  const exact = {
    id: "Unique HPSC report identifier. Use this as the stable merge/upsert key.",
    created_date: "Timestamp when the shortage report was created in the HPSC system.",
    updated_date: "Timestamp for the latest change to the report in the HPSC system.",
    type_id: "Internal report type identifier returned by the API.",
    type_label: "Report type label. This export is filtered to shortage reports.",
    din: "Drug Identification Number associated with the shortage report.",
    company_name: "Company name associated with the report as returned by the API.",
    atc_number: "Anatomical Therapeutic Chemical classification code.",
    atc_description: "Description for the ATC classification.",
    anticipated_start_date: "Date the shortage was anticipated to start, when reported.",
    actual_start_date: "Date the shortage actually started, when reported.",
    estimated_end_date: "Estimated shortage end date, when reported.",
    actual_end_date: "Actual shortage end date, when resolved and reported.",
    status: "Current shortage status value returned by the API.",
    resolved: "Boolean-like API flag indicating whether the shortage is resolved.",
    avoided: "Boolean-like API flag indicating whether an anticipated shortage was avoided.",
    advance: "Boolean-like API flag related to advance reporting.",
    late_submission: "Boolean-like API flag for reports submitted late.",
    tier_3: "Boolean-like flag for reports designated Tier 3 by Health Canada.",
    gtins: "Serialized list of Global Trade Item Numbers returned by the API.",
  };
  if (exact[name]) return exact[name];

  if (name.startsWith("drug_company_address_")) {
    return "Nested drug company address attribute flattened from the API product/company object.";
  }
  if (name.startsWith("drug_company_")) {
    return "Nested drug company attribute flattened from the API product/company object.";
  }
  if (name.startsWith("drug_")) {
    return "Drug/product attribute returned by the API and flattened from the nested drug object.";
  }
  if (name.startsWith("shortage_reason_")) {
    return "Shortage reason attribute returned by the API and flattened from the nested reason object.";
  }
  if (name.startsWith("en_")) {
    return "English-language product/report field returned by the API.";
  }
  if (name.startsWith("fr_")) {
    return "French-language product/report field returned by the API.";
  }
  if (name.includes("duplication") || name.includes("duplicated")) {
    return "Boolean-like API flag related to possible duplicate report handling.";
  }
  if (name.startsWith("marker_") || name === "late_marker_disabled") {
    return "Internal marker/flag field returned by the API.";
  }
  if (name.endsWith("_date")) {
    return "Date or timestamp field returned by the API.";
  }
  return "Field returned by the HPSC API search endpoint and preserved in the flattened CSV.";
}

function inferType(values) {
  const nonBlank = values.filter((value) => value !== "");
  if (nonBlank.length === 0) return "empty";
  if (nonBlank.every((value) => parseDate(value))) return "date/time";
  if (nonBlank.every(isBool)) return "boolean";
  if (nonBlank.every(isNumeric)) {
    return nonBlank.every((value) => Number.isInteger(Number(value))) ? "integer" : "number";
  }
  if (nonBlank.every((value) => value.startsWith("[") || value.startsWith("{"))) return "json/list";
  return "text";
}

function makeColumnProfiles(headers, records) {
  return headers.map((name) => {
    const values = records.map((record) => record[name] ?? "");
    const nonBlank = values.filter((value) => value !== "");
    const counts = new Map();
    for (const value of values) addCount(counts, value);
    const uniqueNonBlank = new Set(nonBlank);
    const top = sortedCounts(counts, 1)[0] || ["", 0];
    const inferred = inferType(values);
    const dates = inferred === "date/time" ? nonBlank.map(parseDate).filter(Boolean) : [];
    const nums = inferred === "integer" || inferred === "number" ? nonBlank.map(Number) : [];
    const samples = [...uniqueNonBlank].slice(0, 3).map((value) => truncate(value, 80)).join(" | ");

    let min = "";
    let max = "";
    if (dates.length > 0) {
      min = new Date(Math.min(...dates)).toISOString().slice(0, 10);
      max = new Date(Math.max(...dates)).toISOString().slice(0, 10);
    } else if (nums.length > 0) {
      min = Math.min(...nums);
      max = Math.max(...nums);
    }

    return {
      column: name,
      inferredType: inferred,
      description: describeColumn(name),
      nonBlank: nonBlank.length,
      blank: records.length - nonBlank.length,
      blankPct: records.length ? pct((records.length - nonBlank.length) / records.length) : 0,
      unique: uniqueNonBlank.size,
      topValue: truncate(top[0], 120),
      topCount: top[1],
      sampleValues: samples,
      min,
      max,
    };
  });
}

function findDuplicates(records, field) {
  const counts = new Map();
  for (const record of records) addCount(counts, record[field]);
  return [...counts.entries()].filter(([key, count]) => key !== "(blank)" && count > 1);
}

function toA1(row, col) {
  let n = col;
  let letters = "";
  while (n > 0) {
    const mod = (n - 1) % 26;
    letters = String.fromCharCode(65 + mod) + letters;
    n = Math.floor((n - mod) / 26);
  }
  return `${letters}${row}`;
}

function rangeFor(row, col, rowCount, colCount) {
  return `${toA1(row, col)}:${toA1(row + rowCount - 1, col + colCount - 1)}`;
}

function writeBlock(sheet, startRow, startCol, values) {
  if (!values.length || !values[0].length) return null;
  const range = sheet.getRange(rangeFor(startRow, startCol, values.length, values[0].length));
  range.values = values;
  return range;
}

function styleTitle(sheet, rangeAddress) {
  const range = sheet.getRange(rangeAddress);
  range.format = {
    fill: "#1F4E5F",
    font: { name: "Aptos Display", size: 16, bold: true, color: "#FFFFFF" },
    horizontalAlignment: "left",
    verticalAlignment: "center",
  };
}

function styleHeader(range) {
  if (!range) return;
  range.getRow(0).format = {
    fill: "#DDEBF2",
    font: { name: "Aptos", size: 10, bold: true, color: "#17313B" },
    borders: { preset: "bottom", style: "thin", color: "#9FB7C3" },
    wrapText: true,
  };
}

function styleBody(range) {
  if (!range) return;
  range.format = {
    font: { name: "Aptos", size: 10, color: "#1F2933" },
    verticalAlignment: "top",
    wrapText: true,
    borders: { preset: "inside", style: "thin", color: "#E5E7EB" },
  };
}

function setWidths(sheet, widths) {
  widths.forEach((width, index) => {
    sheet.getRange(`${toA1(1, index + 1)}:${toA1(1, index + 1)}`).format.columnWidthPx = width;
  });
}

const csvText = await fs.readFile(csvPath, "utf8");
const parsed = parseCsv(csvText.charCodeAt(0) === 0xfeff ? csvText.slice(1) : csvText);
const headers = parsed[0];
const records = parsed.slice(1).filter((row) => row.length > 1).map((row) => {
  const record = {};
  headers.forEach((header, index) => {
    record[header] = row[index] ?? "";
  });
  return record;
});

const createdDates = records.map((r) => parseDate(r.created_date)).filter(Boolean);
const updatedDates = records.map((r) => parseDate(r.updated_date)).filter(Boolean);
const fileStats = await fs.stat(csvPath);
const columnProfiles = makeColumnProfiles(headers, records);
const duplicateIds = findDuplicates(records, "id");
const blankIds = records.filter((record) => !record.id).length;
const parseableCreated = createdDates.length;
const parseableUpdated = updatedDates.length;

const statusCounts = new Map();
const typeCounts = new Map();
const tierCounts = new Map();
const companyCounts = new Map();
const reasonCounts = new Map();
const atcCounts = new Map();
const yearCounts = new Map();
const monthlyCounts = new Map();

for (const record of records) {
  addCount(statusCounts, record.status);
  addCount(typeCounts, record.type_label);
  addCount(tierCounts, record.tier_3);
  addCount(companyCounts, record.company_name);
  addCount(reasonCounts, record.shortage_reason_en_reason);
  addCount(atcCounts, record.atc_description || record.atc_number);
  const created = parseDate(record.created_date);
  if (created) {
    addCount(yearCounts, String(created.getFullYear()));
    addCount(monthlyCounts, created.toISOString().slice(0, 7));
  }
}

const workbook = Workbook.create();
const overview = workbook.worksheets.add("Overview");
const metadata = workbook.worksheets.add("Metadata");
const dictionary = workbook.worksheets.add("Data Dictionary");
const quality = workbook.worksheets.add("Quality Checks");
const summaries = workbook.worksheets.add("Summaries");

const now = new Date();
const dateMin = new Date(Math.min(...createdDates)).toISOString().slice(0, 10);
const dateMax = new Date(Math.max(...createdDates)).toISOString().slice(0, 10);
const updatedMin = new Date(Math.min(...updatedDates)).toISOString().slice(0, 10);
const updatedMax = new Date(Math.max(...updatedDates)).toISOString().slice(0, 10);

writeBlock(overview, 1, 1, [["HPSC Shortage CSV Documentation Workbook"]]);
styleTitle(overview, "A1:H1");
writeBlock(overview, 3, 1, [
  ["Dataset", "Health Product Shortages Canada shortage reports"],
  ["Source CSV", csvPath],
  ["Workbook generated", now.toISOString()],
  ["Source API base", sourceApi],
  ["Source API documentation", sourceDocs],
  ["Rows", records.length],
  ["Columns", headers.length],
  ["Created date range", `${dateMin} to ${dateMax}`],
  ["Updated date range", `${updatedMin} to ${updatedMax}`],
  ["Merge key", "id"],
  ["Notes", "CSV is a flattened version of the HPSC /api/v1/search response filtered to type_label = shortage."],
]);
overview.getRange("A3:B13").format = {
  font: { name: "Aptos", size: 10, color: "#1F2933" },
  wrapText: true,
  verticalAlignment: "top",
  borders: { preset: "inside", style: "thin", color: "#E5E7EB" },
};
overview.getRange("A3:A13").format = {
  fill: "#EAF3F7",
  font: { name: "Aptos", size: 10, bold: true, color: "#17313B" },
};
writeBlock(overview, 3, 4, [
  ["Metric", "Value"],
  ["Duplicate IDs", duplicateIds.length],
  ["Blank IDs", blankIds],
  ["Parseable created_date", parseableCreated],
  ["Parseable updated_date", parseableUpdated],
  ["Blank created_date", records.length - parseableCreated],
  ["Blank updated_date", records.length - parseableUpdated],
]);
styleHeader(overview.getRange("D3:E9"));
styleBody(overview.getRange("D4:E9"));
setWidths(overview, [180, 520, 30, 180, 160, 40, 40, 40]);

const metadataRows = [
  ["Attribute", "Value", "Description"],
  ["file_name", path.basename(csvPath), "Name of the documented CSV file."],
  ["absolute_path", csvPath, "Absolute local path used to create this workbook."],
  ["file_size_bytes", fileStats.size, "CSV file size in bytes."],
  ["row_count", records.length, "Number of data rows excluding the header row."],
  ["column_count", headers.length, "Number of CSV columns."],
  ["encoding_used", "UTF-8 / UTF-8 BOM compatible", "Read with UTF-8; CSV exports from this project use UTF-8 with BOM."],
  ["date_field_for_export", "created_date", "Date field used for the original historical export window."],
  ["export_window_requested", "2016-01-01 to 2026-05-31", "Requested historical export window."],
  ["observed_created_date_min", dateMin, "Earliest created_date present in the CSV."],
  ["observed_created_date_max", dateMax, "Latest created_date present in the CSV."],
  ["observed_updated_date_min", updatedMin, "Earliest updated_date present in the CSV."],
  ["observed_updated_date_max", updatedMax, "Latest updated_date present in the CSV."],
  ["primary_key", "id", "Stable API report identifier used for incremental updates and de-duplication."],
  ["api_endpoint", "/api/v1/search", "Endpoint used to produce the source report listing."],
  ["api_sort", "orderby=id; order=asc", "Sort order used for paging the original export."],
  ["api_page_limit", 100, "Maximum page size accepted by the API during export."],
  ["api_rate_limit_note", "1000 requests/hour/account", "Rate limit stated in HPSC API documentation."],
  ["credential_handling", "Not included", "Credentials and tokens are excluded from this workbook."],
];
writeBlock(metadata, 1, 1, [["Dataset Metadata"]]);
styleTitle(metadata, "A1:C1");
const metadataRange = writeBlock(metadata, 3, 1, metadataRows);
styleHeader(metadataRange);
styleBody(metadata.getRange(`A4:C${metadataRows.length + 2}`));
setWidths(metadata, [220, 420, 520]);
metadata.freezePanes.freezeRows(3);

const dictionaryRows = [
  [
    "Column",
    "Inferred type",
    "Description",
    "Non-blank",
    "Blank",
    "Blank %",
    "Unique non-blank",
    "Top value",
    "Top count",
    "Sample values",
    "Min",
    "Max",
  ],
  ...columnProfiles.map((profile) => [
    profile.column,
    profile.inferredType,
    profile.description,
    profile.nonBlank,
    profile.blank,
    profile.blankPct,
    profile.unique,
    profile.topValue,
    profile.topCount,
    profile.sampleValues,
    profile.min,
    profile.max,
  ]),
];
writeBlock(dictionary, 1, 1, [["Data Dictionary"]]);
styleTitle(dictionary, "A1:L1");
const dictionaryRange = writeBlock(dictionary, 3, 1, dictionaryRows);
styleHeader(dictionaryRange);
styleBody(dictionary.getRange(`A4:L${dictionaryRows.length + 2}`));
dictionary.getRange(`F4:F${dictionaryRows.length + 2}`).format.numberFormat = "0.00%";
setWidths(dictionary, [220, 120, 430, 95, 85, 85, 115, 260, 85, 380, 105, 105]);
dictionary.freezePanes.freezeRows(3);
dictionary.freezePanes.freezeColumns(1);

const qualityRows = [
  ["Check", "Result", "Details"],
  ["CSV has rows", records.length > 0 ? "PASS" : "FAIL", `${records.length} data rows found.`],
  ["CSV has columns", headers.length > 0 ? "PASS" : "FAIL", `${headers.length} columns found.`],
  ["Primary key id is populated", blankIds === 0 ? "PASS" : "WARN", `${blankIds} blank id values.`],
  ["Primary key id is unique", duplicateIds.length === 0 ? "PASS" : "WARN", `${duplicateIds.length} duplicate id values.`],
  ["created_date parseable", parseableCreated === records.length ? "PASS" : "WARN", `${parseableCreated} of ${records.length} rows parse.`],
  ["updated_date parseable", parseableUpdated === records.length ? "PASS" : "WARN", `${parseableUpdated} of ${records.length} rows parse.`],
  ["Report type is shortage", sortedCounts(typeCounts).length === 1 && typeCounts.has("shortage") ? "PASS" : "WARN", JSON.stringify(Object.fromEntries(sortedCounts(typeCounts)))],
  ["Observed created_date range", "INFO", `${dateMin} to ${dateMax}`],
  ["Observed updated_date range", "INFO", `${updatedMin} to ${updatedMax}`],
];
writeBlock(quality, 1, 1, [["Data Quality Checks"]]);
styleTitle(quality, "A1:C1");
const qualityRange = writeBlock(quality, 3, 1, qualityRows);
styleHeader(qualityRange);
styleBody(quality.getRange(`A4:C${qualityRows.length + 2}`));
setWidths(quality, [250, 90, 520]);
quality.freezePanes.freezeRows(3);

let summaryRow = 1;
writeBlock(summaries, summaryRow, 1, [["Summary Tables"]]);
styleTitle(summaries, "A1:G1");
summaryRow += 2;

const summaryBlocks = [
  ["Status Counts", ["Status", "Count"], sortedCounts(statusCounts)],
  ["Type Counts", ["Type", "Count"], sortedCounts(typeCounts)],
  ["Tier 3 Counts", ["Tier 3", "Count"], sortedCounts(tierCounts)],
  ["Created Year Counts", ["Year", "Count"], sortedCounts(yearCounts).sort((a, b) => a[0].localeCompare(b[0]))],
  ["Top 25 Companies", ["Company", "Count"], sortedCounts(companyCounts, 25)],
  ["Top 25 Shortage Reasons", ["Reason", "Count"], sortedCounts(reasonCounts, 25)],
  ["Top 25 ATC Descriptions", ["ATC Description", "Count"], sortedCounts(atcCounts, 25)],
  ["Latest 24 Created Months", ["Month", "Count"], sortedCounts(monthlyCounts).sort((a, b) => a[0].localeCompare(b[0])).slice(-24)],
];

for (const [title, header, rows] of summaryBlocks) {
  writeBlock(summaries, summaryRow, 1, [[title]]);
  summaries.getRange(`A${summaryRow}:B${summaryRow}`).format = {
    fill: "#EAF3F7",
    font: { name: "Aptos", size: 11, bold: true, color: "#17313B" },
  };
  summaryRow += 1;
  const block = writeBlock(summaries, summaryRow, 1, [header, ...rows]);
  styleHeader(block);
  if (rows.length > 0) {
    styleBody(summaries.getRange(`A${summaryRow + 1}:B${summaryRow + rows.length}`));
  }
  summaryRow += rows.length + 3;
}
setWidths(summaries, [430, 110, 30, 30, 30, 30, 30]);
summaries.freezePanes.freezeRows(1);

for (const sheet of [overview, metadata, dictionary, quality, summaries]) {
  sheet.getRange("A1:Z200").format.verticalAlignment = "top";
}

await fs.mkdir(outputDir, { recursive: true });

const overviewCheck = await workbook.inspect({
  kind: "table",
  range: "Overview!A1:E12",
  include: "values,formulas",
  tableMaxRows: 12,
  tableMaxCols: 5,
});
console.log(overviewCheck.ndjson);

const errors = await workbook.inspect({
  kind: "match",
  searchTerm: "#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A",
  options: { useRegex: true, maxResults: 100 },
  summary: "final formula error scan",
});
console.log(errors.ndjson);

for (const sheetName of ["Overview", "Metadata", "Data Dictionary", "Quality Checks", "Summaries"]) {
  await workbook.render({ sheetName, range: "A1:H24", scale: 1 });
}

const output = await SpreadsheetFile.exportXlsx(workbook);
await output.save(outputPath);
console.log(`Saved ${outputPath}`);
