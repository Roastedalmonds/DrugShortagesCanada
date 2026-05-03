```js
import * as d3 from "npm:d3";
```

```js
const payload = await FileAttachment("data/shortages.json").json();
const records = payload.records.map((d) => ({
  ...d,
  startDate: new Date(`${d.start}T00:00:00`),
  endDate: new Date(`${d.displayEnd}T00:00:00`)
}));
const datasetStart = new Date(`${payload.metadata.dateExtent[0]}T00:00:00`);
const datasetEnd = new Date(`${payload.metadata.dateExtent[1]}T00:00:00`);
const statusDomain = Object.keys(payload.metadata.statusCounts).sort();
const statusColors = new Map([
  ["resolved", "#16897a"],
  ["active_confirmed", "#bf3b3b"],
  ["anticipated_shortage", "#b7791f"],
  ["avoided_shortage", "#2f6fed"]
]);
const statusLabels = new Map([
  ["resolved", "Resolved"],
  ["active_confirmed", "Active confirmed"],
  ["anticipated_shortage", "Anticipated shortage"],
  ["avoided_shortage", "Avoided shortage"]
]);
```

```js
html`<div class="page-header">
  <div>
    <div class="eyebrow">Health Product Shortages Canada</div>
    <h1>Drug Shortages Canada</h1>
  </div>
  <div class="date-range">${payload.metadata.dateExtent[0]} to ${payload.metadata.dateExtent[1]}</div>
</div>`
```

```js
const groupBy = view(Inputs.radio(
  new Map([["Company", "company"], ["Active ingredient", "ingredient"]]),
  {label: "Group by", value: "company"}
));
const selectedStatuses = view(Inputs.checkbox(statusDomain, {
  label: "Status",
  value: statusDomain
}));
const topGroups = view(Inputs.range([5, 30], {
  label: "Groups",
  value: 12,
  step: 1
}));
const maxPerGroup = view(Inputs.range([3, 25], {
  label: "Records per group",
  value: 10,
  step: 1
}));
const timelineStartValue = view(Inputs.date({
  label: "Timeline start",
  value: datasetStart,
  min: datasetStart,
  max: datasetEnd
}));
const timelineEndValue = view(Inputs.date({
  label: "Timeline end",
  value: datasetEnd,
  min: datasetStart,
  max: datasetEnd
}));
const query = view(Inputs.text({
  label: "Search",
  placeholder: "Drug, company, ingredient, DIN, reason"
}));
```

```js
html`<div class="controls-panel">
  <div class="panel-title">Filters</div>
  <div class="controls">
    ${groupBy}
    ${selectedStatuses}
    ${topGroups}
    ${maxPerGroup}
    ${timelineStartValue}
    ${timelineEndValue}
    ${query}
  </div>
</div>`
```

```js
function searchText(d) {
  return [
    d.company,
    d.ingredients.join(" "),
    d.brand,
    d.commonName,
    d.din,
    d.reason,
    d.atcDescription
  ].join(" ").toLowerCase();
}

function expandedRows(source, mode) {
  const rows = [];
  for (const d of source) {
    if (mode === "ingredient") {
      for (const ingredient of d.ingredients) {
        rows.push({
          ...d,
          group: ingredient,
          recordLabel: [d.company, d.brand, d.strength, d.dosageForm].filter(Boolean).join(" - ")
        });
      }
    } else {
      rows.push({
        ...d,
        group: d.company,
        recordLabel: [d.ingredients.join(", "), d.brand, d.strength, d.dosageForm].filter(Boolean).join(" - ")
      });
    }
  }
  return rows;
}

function inputDate(value) {
  return value instanceof Date ? value : new Date(`${value}T00:00:00`);
}

const timelineStartCandidate = inputDate(timelineStartValue);
const timelineEndCandidate = inputDate(timelineEndValue);
const timelineStart = new Date(Math.min(+timelineStartCandidate, +timelineEndCandidate));
const timelineEnd = new Date(Math.max(+timelineStartCandidate, +timelineEndCandidate));
const normalizedQuery = query.trim().toLowerCase();
const filtered = records.filter((d) =>
  selectedStatuses.includes(d.status) &&
  d.startDate <= timelineEnd &&
  d.endDate >= timelineStart &&
  (!normalizedQuery || searchText(d).includes(normalizedQuery))
);

const expanded = expandedRows(filtered, groupBy);
const groupCounts = d3.rollups(expanded, (v) => v.length, (d) => d.group)
  .sort((a, b) => d3.descending(a[1], b[1]) || d3.ascending(a[0], b[0]));
const selectedGroups = new Set(groupCounts.slice(0, topGroups).map(([group]) => group));

const chartRows = d3.groups(
  expanded.filter((d) => selectedGroups.has(d.group)),
  (d) => d.group
).flatMap(([group, values]) => {
  const picked = values
    .slice()
    .sort((a, b) => d3.ascending(a.startDate, b.startDate) || d3.descending(a.durationDays, b.durationDays))
    .slice(0, maxPerGroup);
  return [{kind: "group", group, count: values.length}].concat(picked.map((d) => ({kind: "record", ...d})));
});
```

```js
html`<div class="metric-grid">
  <div class="metric metric-total"><div class="value">${d3.format(",")(payload.metadata.recordCount)}</div><div class="label">shortage reports</div></div>
  <div class="metric"><div class="value">${d3.format(",")(filtered.length)}</div><div class="label">matching reports</div></div>
  <div class="metric"><div class="value">${d3.format(",")(groupCounts.length)}</div><div class="label">${groupBy === "company" ? "matching companies" : "matching ingredients"}</div></div>
  <div class="metric"><div class="value">${d3.utcFormat("%Y")(timelineStart)}-${d3.utcFormat("%Y")(timelineEnd)}</div><div class="label">selected timeline</div></div>
</div>`
```

```js
function truncate(value, length) {
  const text = `${value ?? ""}`;
  return text.length > length ? `${text.slice(0, length - 1)}…` : text;
}

function fmtDate(value) {
  return d3.utcFormat("%Y-%m-%d")(value);
}

function gantt(rows, domainStart, domainEnd) {
  if (!rows.length) {
    return html`<div class="chart-shell"><div class="empty-state">No shortage records match the current filters.</div></div>`;
  }

  const margin = {top: 40, right: 24, bottom: 36, left: 390};
  const rowHeight = 24;
  const width = 1360;
  const height = margin.top + margin.bottom + rows.length * rowHeight;
  const minDate = domainStart ?? d3.min(rows.filter((d) => d.kind === "record"), (d) => d.startDate) ?? new Date(payload.metadata.dateExtent[0]);
  const maxDate = domainEnd ?? d3.max(rows.filter((d) => d.kind === "record"), (d) => d.endDate) ?? new Date(payload.metadata.dateExtent[1]);
  const x = d3.scaleUtc().domain([minDate, maxDate]).range([margin.left, width - margin.right]).nice();
  const svg = d3.create("svg")
    .attr("class", "gantt")
    .attr("viewBox", [0, 0, width, height])
    .attr("width", width)
    .attr("height", height)
    .attr("role", "img");

  const ticks = x.ticks(Math.min(12, Math.max(4, Math.floor((width - margin.left - margin.right) / 90))));

  svg.append("g")
    .attr("class", "grid")
    .selectAll("line")
    .data(ticks)
    .join("line")
      .attr("x1", x)
      .attr("x2", x)
      .attr("y1", margin.top - 10)
      .attr("y2", height - margin.bottom)
      .attr("stroke", "#e9edf2");

  svg.append("g")
    .attr("class", "axis")
    .attr("transform", `translate(0,${margin.top - 10})`)
    .call(d3.axisTop(x).ticks(ticks.length).tickSizeOuter(0));

  const row = svg.append("g")
    .selectAll("g")
    .data(rows)
    .join("g")
      .attr("transform", (_, i) => `translate(0,${margin.top + i * rowHeight})`);

  row.filter((d) => d.kind === "group")
    .append("rect")
      .attr("x", 0)
      .attr("y", 0)
      .attr("width", width)
      .attr("height", rowHeight)
      .attr("fill", "#eef3f8");

  row.filter((d) => d.kind === "group")
    .append("text")
      .attr("class", "group-label")
      .attr("x", 12)
      .attr("y", 16)
      .text((d) => `${truncate(d.group, 48)} (${d.count})`);

  const recordRows = row.filter((d) => d.kind === "record");

  recordRows.append("rect")
    .attr("class", "record-bg")
    .attr("x", 0)
    .attr("y", 0)
    .attr("width", width)
    .attr("height", rowHeight);

  recordRows.append("text")
    .attr("class", "record-label")
    .attr("x", 28)
    .attr("y", 16)
    .text((d) => truncate(d.recordLabel, 66));

  recordRows.append("line")
    .attr("x1", margin.left)
    .attr("x2", width - margin.right)
    .attr("y1", rowHeight - 0.5)
    .attr("y2", rowHeight - 0.5)
    .attr("stroke", "#f0f2f5");

  recordRows.append("rect")
    .attr("class", (d) => `duration${d.openEnded ? " open-end" : ""}`)
    .attr("x", (d) => x(d3.max([d.startDate, minDate])))
    .attr("y", 6)
    .attr("width", (d) => Math.max(2, x(d3.min([d.endDate, maxDate])) - x(d3.max([d.startDate, minDate]))))
    .attr("height", 12)
    .attr("rx", 4)
    .style("fill", (d) => statusColors.get(d.status) ?? "#667085")
    .attr("opacity", 0.9)
    .append("title")
      .text((d) => [
        d.group,
        d.brand,
        d.commonName,
        `DIN ${d.din || "n/a"}`,
        `${fmtDate(d.startDate)} to ${d.openEnded ? "open/unknown" : fmtDate(d.endDate)}`,
        `${d.durationDays.toLocaleString()} days`,
        statusLabels.get(d.status) ?? d.status.replaceAll("_", " "),
        d.reason
      ].filter(Boolean).join("\n"));

  svg.append("g")
    .attr("class", "axis")
    .attr("transform", `translate(0,${height - margin.bottom})`)
    .call(d3.axisBottom(x).ticks(ticks.length).tickSizeOuter(0));

  const legendItems = statusDomain.map((status) => ({
    status,
    label: statusLabels.get(status) ?? status.replaceAll("_", " "),
    color: statusColors.get(status) ?? "#667085"
  }));

  return html`<div class="chart-shell">
    <div class="gantt-legend">
      ${legendItems.map((item) => html`<span class="legend-item">
        <span class="legend-swatch" style=${`background:${item.color}`}></span>
        <span>${item.label}</span>
      </span>`)}
    </div>
    ${svg.node()}
  </div>`;
}
```

```js
gantt(chartRows, timelineStart, timelineEnd)
```

```js
function statusLabel(status) {
  return statusLabels.get(status) ?? status.replaceAll("_", " ");
}

const detailRows = expanded
  .filter((d) => selectedGroups.has(d.group))
  .slice()
  .sort((a, b) => d3.descending(a.durationDays, b.durationDays))
  .slice(0, 25);
```

```js
html`<div class="table-wrap">
  <table class="summary-table">
    <thead>
      <tr>
        <th>Group</th>
        <th>Drug</th>
        <th>Status</th>
        <th>Start</th>
        <th>End</th>
        <th>Days</th>
        <th>Reason</th>
      </tr>
    </thead>
    <tbody>
      ${detailRows.map((d) => html`<tr>
        <td>${d.group}</td>
        <td>${d.brand}${d.commonName ? html`<br><span style="color:#5b6673">${d.commonName}</span>` : ""}</td>
        <td><span class=${`status-chip status-${d.status}`}>${statusLabel(d.status)}</span></td>
        <td>${d.start}</td>
        <td>${d.openEnded ? "open/unknown" : d.displayEnd}</td>
        <td>${d3.format(",")(d.durationDays)}</td>
        <td>${d.reason}</td>
      </tr>`)}
    </tbody>
  </table>
</div>`
```
