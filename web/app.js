const form = document.querySelector("#search-form");
const statusMessage = document.querySelector("#status");
const jobsContainer = document.querySelector("#jobs");
const categoryOptions = document.querySelector("#search-categories");
const filterControls = [
  "period",
  "filter-category",
  "filter-location",
  "filter-remote",
  "filter-type",
  "filter-match",
  "filter-status",
  "job-search",
  "saved-only",
];
let categories = [];
let statuses = ["Interested", "Applied", "Interview", "Rejected", "Expired"];
let refreshTimer;

const presets = {
  all: null,
  tech: ["software_it", "technical_support", "networking"],
  field: ["field_data", "data_entry"],
  office: ["administration", "customer_service"],
  retail: ["sales_retail", "operations"],
  logistics: ["logistics", "delivery"],
  remote: ["freelance_remote"],
  early: ["internships", "entry_level"],
};

async function api(url, options = {}) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Request failed.");
  return data;
}

function checkedCategories() {
  return [...categoryOptions.querySelectorAll('input[type="checkbox"]:checked')]
    .map((input) => input.value);
}

function renderCategoryOptions() {
  categoryOptions.replaceChildren();
  const categoryFilter = document.querySelector("#filter-category");
  categoryFilter.replaceChildren(new Option("All categories", ""));
  for (const category of categories) {
    const label = document.createElement("label");
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.value = category.id;
    checkbox.checked = true;
    label.append(checkbox, document.createTextNode(category.label));
    categoryOptions.append(label);
    categoryFilter.add(new Option(category.label, category.id));
  }
}

function dateLabel(job) {
  const value = job.published_at || "";
  const displayed = value.includes("T") ? value.replace("T", " ").slice(0, 16) : value;
  const source = job.date_source === "job_board"
    ? "board date"
    : job.date_source === "application_page"
      ? "verified page"
      : "unverified";
  return `${displayed} · ${source}`;
}

function setText(node, value) {
  node.textContent = value || "Not provided";
}

function renderJobs(jobs) {
  jobsContainer.replaceChildren();
  for (const job of jobs) {
    const card = document.createElement("article");
    card.className = "job-card";
    const head = document.createElement("div");
    head.className = "job-head";
    const titleBlock = document.createElement("div");
    const heading = document.createElement("h3");
    const titleLink = document.createElement("a");
    titleLink.href = job.original_url;
    titleLink.target = "_blank";
    titleLink.rel = "noopener noreferrer";
    titleLink.title = "Open original job-board listing";
    titleLink.textContent = job.title;
    heading.append(titleLink);
    const company = document.createElement("strong");
    setText(company, job.company);
    titleBlock.append(heading, company);
    const match = document.createElement("span");
    match.className = `badge ${job.match_classification}`;
    match.textContent = `${job.match_classification.replaceAll("_", " ")} · ${job.match_score}%`;
    head.append(titleBlock, match);
    card.append(head);

    const meta = document.createElement("div");
    meta.className = "job-meta";
    [
      job.category_label,
      job.location,
      job.employment_type,
      job.is_remote ? "Remote" : "Onsite / unspecified",
      `Posted ${dateLabel(job)}`,
      job.deadline ? `Deadline ${job.deadline}` : "",
    ].filter(Boolean).forEach((value) => {
      const badge = document.createElement("span");
      badge.className = "badge";
      badge.textContent = value;
      meta.append(badge);
    });
    for (const source of job.sources || [job.source]) {
      const badge = document.createElement("span");
      badge.className = "badge";
      badge.textContent = source.replaceAll("_", " ");
      badge.title = "Source platform";
      meta.append(badge);
    }
    card.append(meta);

    const matchDetails = document.createElement("p");
    matchDetails.className = "job-match";
    matchDetails.textContent = job.match_explanation;
    card.append(matchDetails);
    const trackingDates = document.createElement("p");
    trackingDates.className = "muted";
    trackingDates.textContent =
      `First discovered ${job.first_discovered_at} · Last checked ${job.last_checked_at}`;
    card.append(trackingDates);
    if (job.matched_skills?.length) {
      const skills = document.createElement("p");
      skills.className = "muted";
      skills.textContent = `Profile evidence: ${job.matched_skills.join(", ")}`;
      card.append(skills);
    }
    if (job.description) {
      const details = document.createElement("details");
      const summary = document.createElement("summary");
      summary.textContent = "Job description";
      const description = document.createElement("p");
      description.className = "job-description";
      description.textContent = job.description;
      details.append(summary, description);
      card.append(details);
    }

    const controls = document.createElement("div");
    controls.className = "job-controls";
    const savedButton = document.createElement("button");
    savedButton.type = "button";
    savedButton.className = "secondary";
    savedButton.textContent = job.saved ? "★ Saved" : "☆ Save job";
    savedButton.setAttribute("aria-pressed", String(job.saved));
    savedButton.addEventListener("click", () =>
      updateJob(job.job_key, { saved: !job.saved }),
    );
    const statusSelect = document.createElement("select");
    statusSelect.setAttribute("aria-label", `Application status for ${job.title}`);
    for (const value of statuses) {
      statusSelect.add(new Option(value, value, false, value === job.application_status));
    }
    statusSelect.addEventListener("change", () =>
      updateJob(job.job_key, { application_status: statusSelect.value }),
    );
    const apply = document.createElement("a");
    apply.className = "button-link";
    apply.href = job.application_url || job.original_url;
    apply.target = "_blank";
    apply.rel = "noopener noreferrer";
    apply.textContent = "Open application";
    controls.append(savedButton, statusSelect, apply);
    card.append(controls);
    jobsContainer.append(card);
  }
  const label = document.querySelector("#saved-only").checked
    ? "tracked job"
    : "fresh job";
  document.querySelector("#count").textContent =
    `${jobs.length} ${jobs.length === 1 ? label : `${label}s`}`;
}

function queryString() {
  const params = new URLSearchParams();
  const values = {
    period: document.querySelector("#period").value,
    category: document.querySelector("#filter-category").value,
    location: document.querySelector("#filter-location").value.trim(),
    remote: document.querySelector("#filter-remote").value,
    employment_type: document.querySelector("#filter-type").value,
    match: document.querySelector("#filter-match").value,
    status: document.querySelector("#filter-status").value,
    q: document.querySelector("#job-search").value.trim(),
    saved: document.querySelector("#saved-only").checked ? "true" : "",
  };
  for (const [key, value] of Object.entries(values)) {
    if (value) params.set(key, value);
  }
  return params.toString();
}

async function loadJobs() {
  const data = await api(`/api/jobs?${queryString()}`);
  renderJobs(data.jobs);
}

async function loadStats() {
  const data = await api("/api/stats");
  document.querySelector("#stat-total").textContent = data.total;
  document.querySelector("#stat-today").textContent = data.today;
  document.querySelector("#stat-24h").textContent = data.last_24_hours;
  document.querySelector("#stat-strong").textContent =
    data.matches.strong_match || 0;
  document.querySelector("#stat-saved").textContent = data.saved;
  document.querySelector("#stat-unverified").textContent = data.unverified;
  const summary = Object.entries(data.categories)
    .map(([label, count]) => `${label}: ${count}`)
    .join(" · ");
  document.querySelector("#category-stats").textContent =
    summary || "No fresh jobs yet. Run a search to discover vacancies.";
}

async function refreshDashboard() {
  await Promise.all([loadJobs(), loadStats()]);
}

async function updateJob(jobKey, changes) {
  try {
    await api(`/api/jobs/${encodeURIComponent(jobKey)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(changes),
    });
    await refreshDashboard();
  } catch (error) {
    showError(error);
  }
}

function showError(error) {
  statusMessage.classList.add("error");
  statusMessage.textContent = error.message;
}

function updatePreset() {
  const selected = presets[document.querySelector("#preset").value];
  for (const checkbox of categoryOptions.querySelectorAll('input[type="checkbox"]')) {
    checkbox.checked = selected === null || selected.includes(checkbox.value);
  }
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = document.querySelector("#submit");
  const sites = [...form.querySelectorAll('input[name="site"]:checked')]
    .map((input) => input.value);
  if (!sites.length) {
    showError(new Error("Select at least one source."));
    return;
  }
  const categoriesToSearch = checkedCategories();
  if (!categoriesToSearch.length) {
    showError(new Error("Select at least one job category."));
    return;
  }
  button.disabled = true;
  statusMessage.classList.remove("error");
  statusMessage.textContent = "Searching categories and sources; checking dates and matching descriptions…";
  try {
    const data = await api("/api/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        categories: categoriesToSearch,
        query: document.querySelector("#search-keywords").value,
        location: document.querySelector("#search-location").value,
        results_wanted: Number(document.querySelector("#results").value),
        sites,
        include_remote: document.querySelector("#include-remote").checked,
        fetch_description: document.querySelector("#fetch-description").checked,
      }),
    });
    const warnings = data.warnings ? ` Sources: ${data.warnings}` : "";
    const examples = data.verification_errors?.length
      ? ` Excluded: ${data.verification_errors.join(" | ")}`
      : "";
    statusMessage.textContent = `${data.message}${warnings}${examples}`;
    await refreshDashboard();
  } catch (error) {
    showError(error);
  } finally {
    button.disabled = false;
  }
});

document.querySelector("#preset").addEventListener("change", updatePreset);
for (const id of filterControls) {
  const element = document.getElementById(id);
  element.addEventListener(
    element.type === "text" ? "input" : "change",
    () => {
      clearTimeout(refreshTimer);
      refreshTimer = setTimeout(() => loadJobs().catch(showError), 200);
    },
  );
}
document.querySelector("#clear-filters").addEventListener("click", () => {
  document.querySelector("#period").value = "72h";
  document.querySelector("#filter-category").value = "";
  document.querySelector("#filter-location").value = "";
  document.querySelector("#filter-remote").value = "";
  document.querySelector("#filter-type").value = "";
  document.querySelector("#filter-match").value = "";
  document.querySelector("#filter-status").value = "";
  document.querySelector("#job-search").value = "";
  document.querySelector("#saved-only").checked = false;
  loadJobs().catch(showError);
});

async function initialize() {
  try {
    const data = await api("/api/categories");
    categories = data.categories;
    statuses = data.application_statuses;
    renderCategoryOptions();
    await refreshDashboard();
  } catch (error) {
    showError(error);
  }
}

initialize();
