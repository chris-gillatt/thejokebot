// Change the version when the page starts reading new fields from the snapshot.
const DATA_URL = "data/metrics.json?v=2";
const EMBED_SCRIPT_URL = "https://embed.bsky.app/static/embed.js";
const AVATAR_ORIGIN = "https://cdn.bsky.app";
const colours = ["#087fdb", "#df6255", "#138a78", "#e9aa31", "#08a9cf"];
const charts = {};
let metrics;
let selectedTopRange = "30";
let selectedPerformanceRange = "90";
let selectedPackRange = "365";
let selectedPacks;
let selectedRepostRange = "30";
let blueskyEmbedLoad;
const dashboardViews = ["audience", "operations"];
const historicalViews = {
  audience: { selection: "30", period: null, data: null, revision: 0 },
  following: { selection: "30", period: null, data: null, revision: 0 },
  operations: { selection: "30", period: null, data: null, revision: 0 },
};
const historyRequests = new Map();

const numberFormat = new Intl.NumberFormat("en-GB");
const percentageFormat = new Intl.NumberFormat("en-GB", { maximumFractionDigits: 1 });
const compactFormat = new Intl.NumberFormat("en-GB", {
  notation: "compact",
  maximumFractionDigits: 1,
});
const dateFormat = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
  timeZone: "UTC",
});
const dateTimeFormat = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
  timeZone: "UTC",
  timeZoneName: "short",
});

function setText(id, value) {
  document.getElementById(id).textContent = value;
}

function safeAvatarUrl(value) {
  try {
    const url = new URL(value);
    return url.origin === AVATAR_ORIGIN ? url.href : "";
  } catch {
    return "";
  }
}

function dashboardViewFromHash() {
  const view = window.location.hash.slice(1);
  return dashboardViews.includes(view) ? view : "audience";
}

function showDashboardView(view) {
  const selectedView = dashboardViews.includes(view) ? view : "audience";
  document.querySelectorAll("[data-dashboard-view]").forEach((tab) => {
    const selected = tab.dataset.dashboardView === selectedView;
    tab.setAttribute("aria-selected", String(selected));
    tab.tabIndex = selected ? 0 : -1;
  });
  document.querySelectorAll("[data-dashboard-panel]").forEach((panel) => {
    panel.hidden = panel.dataset.dashboardPanel !== selectedView;
  });
  requestAnimationFrame(() => Object.values(charts).forEach((chart) => chart.resize()));
  if (metrics && selectedView === "operations" && !historicalViews.operations.revision) {
    void updateHistoricalView("operations", "30");
  }
}

function selectDashboardView(view) {
  if (window.location.hash === `#${view}`) showDashboardView(view);
  else window.location.hash = view;
}

function bindDashboardViews() {
  const tabs = [...document.querySelectorAll("[data-dashboard-view]")];
  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => selectDashboardView(tab.dataset.dashboardView));
    tab.addEventListener("keydown", (event) => {
      let targetIndex;
      if (event.key === "ArrowLeft") targetIndex = (index - 1 + tabs.length) % tabs.length;
      else if (event.key === "ArrowRight") targetIndex = (index + 1) % tabs.length;
      else if (event.key === "Home") targetIndex = 0;
      else if (event.key === "End") targetIndex = tabs.length - 1;
      else return;
      event.preventDefault();
      const target = tabs[targetIndex];
      selectDashboardView(target.dataset.dashboardView);
      target.focus();
    });
  });
  window.addEventListener("hashchange", () => showDashboardView(dashboardViewFromHash()));
  showDashboardView(dashboardViewFromHash());
}

function metricText(value) {
  return value == null ? "--" : numberFormat.format(value);
}

function signedNumber(value) {
  return `${value > 0 ? "+" : ""}${numberFormat.format(value)}`;
}

function renderProfile() {
  const profileLink = document.getElementById("profile-link");
  profileLink.href = metrics.account.profile_url;
  document.getElementById("profile-avatar").src = safeAvatarUrl(metrics.account.avatar);
  setText("profile-handle", `@${metrics.account.handle}`);
  setText("collection-time", `Updated ${dateTimeFormat.format(new Date(metrics.generated_at))}`);
}

function createPostEmbed(post) {
  const quote = document.createElement("blockquote");
  quote.className = "bluesky-embed post-fallback";
  quote.dataset.blueskyUri = post.uri;

  const header = document.createElement("div");
  header.className = "post-fallback-header";
  const avatar = document.createElement("img");
  avatar.src = safeAvatarUrl(metrics.account.avatar);
  avatar.alt = "";
  const name = document.createElement("span");
  name.textContent = `${metrics.account.display_name} @${metrics.account.handle}`;
  header.append(avatar, name);

  const text = document.createElement("p");
  text.className = "post-fallback-text";
  text.textContent = post.text;
  const link = document.createElement("a");
  link.href = post.url;
  link.textContent = "View on Bluesky";
  quote.append(header, text, link);
  return quote;
}

function loadBlueskyEmbeds(container = document) {
  if (window.bluesky?.scan) {
    window.bluesky.scan(container);
    return;
  }
  if (!blueskyEmbedLoad) {
    blueskyEmbedLoad = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = EMBED_SCRIPT_URL;
      script.async = true;
      script.addEventListener("load", resolve, { once: true });
      script.addEventListener("error", reject, { once: true });
      document.head.append(script);
    });
  }
  blueskyEmbedLoad
    .then(() => window.bluesky?.scan(container))
    .catch((error) => console.error("Unable to load Bluesky embeds", error));
}

function renderLatestJoke() {
  const latest = metrics.latest_joke;
  setText("latest-date", dateFormat.format(new Date(latest.created_at)));
  const stage = document.getElementById("latest-post");
  stage.replaceChildren(createPostEmbed(latest));
}

function deltaText(current, previous) {
  if (!previous) return "Baseline snapshot";
  const difference = current - previous;
  if (difference === 0) return "No change";
  return `${difference > 0 ? "+" : ""}${numberFormat.format(difference)} since last update`;
}

function renderMetrics() {
  const current = metrics.current;
  const sampledSnapshots = metrics.snapshots.filter((item) => item.source === "bluesky_snapshot");
  const previous = sampledSnapshots.length > 1 ? sampledSnapshots.at(-2) : null;
  setText("followers", compactFormat.format(current.followers));
  setText("following", compactFormat.format(current.following));
  setText("profile-posts", compactFormat.format(current.profile_posts));
  setText("engagement-rate", numberFormat.format(current.engagement_per_joke));
  setText("joke-posts", `Across ${numberFormat.format(current.joke_posts)} jokes`);
  setText("followers-delta", deltaText(current.followers, previous?.followers));
  setText("following-delta", deltaText(current.following, previous?.following));
  setText("posts-delta", deltaText(current.profile_posts, previous?.profile_posts));
}

async function readHistoryJson(url) {
  if (!historyRequests.has(url)) {
    historyRequests.set(url, fetch(url).then(async (response) => {
      if (!response.ok) throw new Error(`History request failed: ${response.status}`);
      return response.json();
    }).catch((error) => {
      historyRequests.delete(url);
      throw error;
    }));
  }
  return historyRequests.get(url);
}

function historyComparison(current, previous, rate = false) {
  if (current == null || previous == null) return "Comparison unavailable";
  const change = current - previous;
  if (rate) return `${change > 0 ? "+" : ""}${percentageFormat.format(change)} percentage points vs previous period`;
  const relative = previous > 0
    ? ` (${signedNumber(Math.round(change * 1000 / previous) / 10)}%)`
    : "";
  return `${signedNumber(change)}${relative} vs previous period (${numberFormat.format(previous)})`;
}

function renderHistorySummary(viewName) {
  const view = historicalViews[viewName];
  const current = DashboardHistory.summary(view.data, view.period);
  const prior = DashboardHistory.summary(view.data, DashboardHistory.previous(view.period));
  const end = new Date(`${view.period.end}T00:00:00Z`);
  end.setUTCDate(end.getUTCDate() - 1);
  setText(`${viewName}-history-period`, `${dateFormat.format(new Date(`${view.period.start}T00:00:00Z`))} to ${dateFormat.format(end)} · complete UTC days`);
  const available = DashboardHistory.availability(view.data);
  const coverage = `Loaded workflow observations from ${available.workflows || "unavailable"}; operational snapshots from ${available.operations || "unavailable"}. ${current.postingRuns} posting runs have pressure telemetry.`;
  setText(`${viewName}-history-coverage`, `${coverage} Gaps are not zeroes. Comparisons use the preceding ${view.period.days} complete days.`);
  const fields = ["completed", "failed", "successRate", "fallthroughRate"];
  fields.forEach((field) => {
    const rate = field.endsWith("Rate");
    const value = current[field];
    const partial = current.observedActivity[field];
    const displayed = value ?? partial?.total;
    setText(`${viewName}-history-${field}`, displayed == null ? "--" : `${numberFormat.format(Math.round(displayed * 10) / 10)}${rate ? "%" : ""}`);
    const comparison = value == null && partial?.total != null
      ? `Observed subtotal: ${partial.days}/${view.period.days} days; comparison unavailable`
      : historyComparison(value, prior[field], rate);
    setText(`${viewName}-history-${field}-comparison`, comparison);
  });
}

function renderOperationalHistory() {
  const view = historicalViews.operations;
  const daily = DashboardHistory.series(view.data, view.period);
  const labels = daily.map((item) => item.date);
  const options = baseOptions();
  options.plugins.legend.labels.color = "#b8cedd";
  Object.values(options.scales).forEach((scale) => {
    scale.ticks = { ...scale.ticks, color: "#b8cedd" };
    scale.grid.color = "#31516a";
  });
  options.scales.y.beginAtZero = true;
  options.scales.y.ticks.precision = 0;
  replaceChart("workflowHistory", document.getElementById("workflow-history-chart"), {
    type: "bar",
    data: { labels, datasets: [{ label: "Failed workflow attempts", data: daily.map((item) => item.failures), backgroundColor: colours[1] }] },
    options,
  });
  const rates = baseOptions();
  rates.plugins.legend.labels.color = "#b8cedd";
  rates.scales.x.ticks.color = "#b8cedd";
  rates.scales.y = {
    min: 0, max: 100,
    ticks: { color: "#b8cedd" },
    grid: { color: "#31516a" },
    title: { display: true, text: "Percent", color: "#b8cedd" },
  };
  replaceChart("pressureHistory", document.getElementById("pressure-history-chart"), {
    type: "line",
    data: {
      labels,
      datasets: [
        { label: "Daily posting-run fall-through", data: daily.map((item) => item.fallthroughRate), borderColor: colours[1], spanGaps: false },
        { label: "Sampled rolling 7-day slot delivery", data: daily.map((item) => item.deliveryRate), borderColor: colours[0], spanGaps: false },
      ],
    },
    options: rates,
  });
  replaceChart("sourceHistory", document.getElementById("source-history-chart"), {
    type: "line",
    data: {
      labels,
      datasets: ["followback", "interaction", "discovery"].map((source, index) => ({
        label: source === "followback" ? "Existing follower retention" : `${displayName(source)} reciprocity`,
        data: daily.map((item) => item.sourceOutcomes[source]),
        borderColor: colours[index],
        spanGaps: false,
      })),
    },
    options: rates,
  });
  renderProviderSupply(daily, rates);
  renderIncidentHistory();
  const events = view.data.activity_runs.filter((run) =>
    run.workflow === "bluesky_unfollow" && run.unfollows > 0 &&
    DashboardHistory.inPeriod(run.created_at, view.period),
  ).sort((left, right) => left.created_at.localeCompare(right.created_at));
  const list = document.getElementById("history-maintenance-events");
  list.replaceChildren();
  events.forEach((event) => {
    const item = document.createElement("li");
    item.textContent = `${dateTimeFormat.format(new Date(event.created_at))}: ${numberFormat.format(event.unfollows)} unfollows completed`;
    list.append(item);
  });
  document.getElementById("history-maintenance-empty").hidden = events.length > 0;
}

function runLink(run, label) {
  const link = document.createElement("a");
  if (!Number.isSafeInteger(run.id) || run.id <= 0 || !Number.isSafeInteger(run.attempt || 1) || (run.attempt || 1) < 1) {
    throw new Error("Invalid workflow run identity.");
  }
  link.href = `https://github.com/chris-gillatt/thejokebot/actions/runs/${run.id}/attempts/${run.attempt || 1}`;
  link.textContent = label;
  return link;
}

function renderIncidentHistory() {
  const view = historicalViews.operations;
  const episodes = DashboardHistory.incidents(view.data, view.period);
  const body = document.querySelector("#incident-table tbody");
  body.replaceChildren();
  episodes.forEach((episode) => {
    const row = document.createElement("tr");
    const ci = (metrics.operations?.ci_workflows || []).includes(episode.workflow);
    appendCell(row, `${displayName(episode.workflow)} (${ci ? "CI" : "production"})`);
    appendCell(row, `${dateTimeFormat.format(new Date(episode.first_failure_at))} – ${dateTimeFormat.format(new Date(episode.last_failure_at))}`);
    const links = document.createElement("div");
    episode.failures.forEach((run) => {
      const entry = document.createElement("p");
      entry.append(runLink(run, `Run ${run.id}, attempt ${run.attempt || 1}`));
      const steps = document.createElement("span");
      steps.textContent = run.failed_steps?.length
        ? ` · ${run.failed_steps.map((step) => step.name).join("; ")}`
        : " · Failed step unavailable";
      entry.append(steps);
      links.append(entry);
    });
    appendCell(row, links);
    appendCell(row, episode.recovery
      ? runLink(episode.recovery, `Successful run ${episode.recovery.id} (${dateTimeFormat.format(new Date(episode.recovery.updated_at || episode.recovery.created_at))})`)
      : "No successful recovery observed in loaded history");
    body.append(row);
  });
  document.getElementById("incident-empty").hidden = episodes.length > 0;
}

function renderComponentFreshness() {
  const body = document.querySelector("#component-freshness-table tbody");
  body.replaceChildren();
  (metrics.operations?.components || []).forEach((component) => {
    const row = document.createElement("tr");
    appendCell(row, component.name);
    appendCell(row, component.observed_at ? dateTimeFormat.format(new Date(component.observed_at)) : "Not observed");
    appendCell(row, component.last_success_at ? dateTimeFormat.format(new Date(component.last_success_at)) : "Not observed / not applicable");
    let status = "Unavailable";
    if (component.observed_at) status = component.overdue ? "Overdue at collection" : "Observed at collection";
    appendCell(row, status);
    body.append(row);
  });
  const checkpoint = metrics.operations?.components?.find((item) => item.name === "Joke-request checkpoint");
  setText("production-checkpoint", checkpoint?.observed_at ? dateTimeFormat.format(new Date(checkpoint.observed_at)) : "Not observed");
  setText("production-moderation", metricText(metrics.moderation_activity?.unresolved));
  const moderation = metrics.operations?.components?.find((item) => item.name === "Moderation summary");
  setText("production-moderation-note", moderation?.observed_at ? `At ${dateTimeFormat.format(new Date(moderation.observed_at))}; not a live queue` : "Summary observation unavailable");
  const bodySlots = document.querySelector("#slot-exceptions-table tbody");
  bodySlots.replaceChildren();
  const observedExceptions = metrics.posting_delivery?.closed_slot_exceptions;
  const exceptions = observedExceptions || [];
  setText("slot-exceptions-summary", observedExceptions
    ? `${numberFormat.format(exceptions.length)} closed-slot exceptions in the recent 30 days`
    : "Closed-slot exceptions (detail unavailable)");
  setText("slot-exceptions-empty", observedExceptions
    ? "No missed or delayed closed slots observed in the retained 30-day window."
    : "Closed-slot exception detail unavailable in this metrics snapshot.");
  exceptions.forEach((slot) => {
    const row = document.createElement("tr");
    appendCell(row, dateTimeFormat.format(new Date(slot.slot_at)));
    appendCell(row, slot.outcome === "delayed" ? "Delayed (more than 30 minutes)" : "Missed within matching window");
    appendCell(row, slot.published_at ? dateTimeFormat.format(new Date(slot.published_at)) : "No matching publication observed");
    bodySlots.append(row);
  });
  document.getElementById("slot-exceptions-empty").hidden = exceptions.length > 0;
}

function providerSupplyCells(row, provider, prior) {
  appendCell(row, displayName(provider.name));
  const share = provider.publicationShare == null ? "--" : `${percentageFormat.format(provider.publicationShare)}%`;
  appendCell(row, `${provider.published} (${share})`);
  appendCell(row, provider.detailed ? `${provider.visits} / ${provider.fetches}` : "Not measured");
  appendCell(row, provider.detailed ? `${provider.selected} / ${provider.candidates}` : "Not measured");
  appendCell(row, provider.rejectionRate == null ? "--" : `${percentageFormat.format(provider.rejectionRate)}% (${provider.duplicate + provider.too_long}/${provider.candidates})`);
  appendCell(row, provider.detailed ? `${provider.exhausted}` : "Not measured");
  appendCell(row, provider.errorRate == null ? "--" : `${percentageFormat.format(provider.errorRate)}% (${provider.network_error + provider.provider_error}/${provider.fetches})`);
  const reasons = Object.fromEntries(["duplicate", "too_long", "network_error", "provider_error"].map((reason) => [reason, provider[reason]]));
  appendCell(row, provider.detailed ? rejectionSummary(reasons) : "Historical detail unavailable");
  appendCell(row, historyComparison(provider.rejectionRate, prior?.rejectionRate, true));
}

function renderProviderSupply(daily, options) {
  const view = historicalViews.operations;
  const current = DashboardHistory.providerSupply(view.data, view.period);
  const prior = DashboardHistory.providerSupply(view.data, DashboardHistory.previous(view.period));
  setText("provider-supply-coverage", `${current.measuredRuns}/${current.postingAttempts} archived posting attempts have publication outcomes; ${current.detailedRuns} have per-provider candidate detail. ${current.published} publications; ${current.failedPublications} unsuccessful publication attempts. Manual runs and retries count as separate attempts, not scheduled slots. Missing archive/log observations are not zeroes.`);
  setText("provider-leading-source", current.leadingSource ? displayName(current.leadingSource) : "--");
  setText("provider-leading-share", current.leadingShare == null ? "--" : `${percentageFormat.format(current.leadingShare)}%`);
  setText("provider-leading-change", historyComparison(current.leadingShare, prior.leadingShare, true));
  setText("provider-concentration", current.concentration == null ? "--" : numberFormat.format(current.concentration));
  setText("provider-publication-change", `All-source publications: ${historyComparison(current.measuredRuns ? current.published : null, prior.measuredRuns ? prior.published : null)}`);
  const body = document.querySelector("#provider-supply-table tbody");
  body.replaceChildren();
  current.providers.forEach((provider) => {
    const row = document.createElement("tr");
    providerSupplyCells(row, provider, prior.providers.find((item) => item.name === provider.name));
    body.append(row);
  });
  document.getElementById("provider-supply-empty").hidden = current.providers.length > 0;
  replaceChart("providerConcentration", document.getElementById("provider-concentration-chart"), {
    type: "line",
    data: {
      labels: daily.map((item) => item.date),
      datasets: [
        { label: "Largest source's daily publication share", data: daily.map((item) => item.providerLeadingShare), borderColor: colours[2], spanGaps: false },
        { label: "Daily concentration index × 100", data: daily.map((item) => item.providerConcentration == null ? null : item.providerConcentration * 100), borderColor: colours[3], spanGaps: false },
      ],
    },
    options,
  });
  replaceChart("providerRejections", document.getElementById("provider-rejections-chart"), {
    type: "line",
    data: {
      labels: daily.map((item) => item.date),
      datasets: current.providers.filter((provider) => provider.detailed).map((provider, index) => ({
        label: `${displayName(provider.name)} content rejection`,
        data: daily.map((item) => item.providerRejectionRates[provider.name] ?? null),
        borderColor: colours[index % colours.length],
        spanGaps: false,
      })),
    },
    options,
  });
}

async function updateHistoricalView(viewName, selection, custom = {}) {
  const view = historicalViews[viewName];
  const revision = ++view.revision;
  const status = document.getElementById(`${viewName}-history-status`);
  status.hidden = false;
  status.textContent = "Loading selected and comparison history...";
  try {
    const index = await readHistoryJson("data/history/index.json");
    const daily = viewName === "operations" ? null : await readHistoryJson("data/history/daily.json");
    const earliest = daily?.snapshots?.[0]?.collected_at || index.months?.[0]?.first_timestamp;
    if (selection === "all" && !earliest) throw new Error("No archived history is available.");
    const period = DashboardHistory.range(selection, metrics.generated_at, custom, earliest);
    const compare = custom.compareStart || custom.compareEnd
      ? DashboardHistory.range("custom", metrics.generated_at, { start: custom.compareStart, end: custom.compareEnd })
      : DashboardHistory.previous(period);
    const needsPartitions = viewName === "operations" || (viewName === "audience" && !daily.followbacks);
    const partitions = needsPartitions ? await DashboardHistory.loadPartitions(index, period, readHistoryJson) : [];
    if (viewName === "audience" && needsPartitions && (custom.compareStart || custom.compareEnd)) {
      const knownMonths = new Set(partitions.map((partition) => partition.month));
      const extra = await DashboardHistory.loadPartitions(index, compare, readHistoryJson);
      partitions.push(...extra.filter((partition) => !knownMonths.has(partition.month)));
    }
    const data = DashboardHistory.merge(partitions, metrics, daily);
    if (revision !== view.revision) return;
    Object.assign(view, { selection, period, compare, data });
    const attribute = `${viewName}Range`;
    document.querySelectorAll(`[data-${viewName}-range]`).forEach((button) => {
      const selected = button.dataset[attribute] === selection;
      button.classList.toggle("active", selected);
      button.setAttribute("aria-pressed", String(selected));
    });
    if (viewName === "operations") {
      renderHistorySummary(viewName);
      renderOperationalHistory();
    } else {
      renderAudienceChart(viewName);
      if (viewName === "audience") renderIncomingFollows(view);
    }
    status.hidden = true;
  } catch (error) {
    if (revision !== view.revision) return;
    console.error(error);
    historyRequests.clear();
    status.textContent = `${error.message} Previous charts remain unchanged. Select the period again to retry.`;
  }
}

function replaceChart(name, context, config) {
  charts[name]?.destroy();
  charts[name] = new Chart(context, config);
}

function baseOptions() {
  return {
    responsive: true,
    maintainAspectRatio: false,
    interaction: { intersect: false, mode: "index" },
    plugins: {
      legend: { position: "bottom", labels: { usePointStyle: true, boxWidth: 8 } },
      tooltip: { displayColors: true },
    },
    scales: {
      x: { grid: { display: false }, ticks: { maxTicksLimit: 7 } },
      y: { beginAtZero: false, grid: { color: "#e4eaeb" } },
    },
  };
}

function renderAudienceChart(viewName) {
  const { data, period } = historicalViews[viewName];
  const field = viewName === "audience" ? "followers" : "following";
  const daily = DashboardHistory.series(data, period);
  const values = daily.map((day) => day[field]);
  const change = DashboardHistory.snapshotDelta(data.snapshots, field, period);
  setText(`${viewName}-change`, change == null ? "Period change unavailable" : `${signedNumber(change)} in this period`);
  const options = baseOptions();
  options.plugins.legend.display = false;
  replaceChart(viewName, document.getElementById(`${viewName}-chart`), {
    type: "line",
    data: {
      labels: daily.map((day) => day.date),
      datasets: [{
        label: field === "followers" ? "Followers" : "Following",
        data: values,
        borderColor: field === "followers" ? colours[0] : colours[2],
        pointRadius: 0,
      }],
    },
    options,
  });
  renderTable(`${viewName}-table`, daily.map((day) => [day.date, metricText(day[field])]));
}

const followOrder = [
  ["followed_first", "Followed TJB first"],
  ["followed_back", "Followed TJB back"],
  ["unknown", "Order unknown"],
];

function rangeLabel(period) {
  const end = new Date(`${period.end}T00:00:00Z`);
  end.setUTCDate(end.getUTCDate() - 1);
  return `${period.start} to ${end.toISOString().slice(0, 10)}`;
}

function incomingSummary(data, followbacks, incoming, packs, period) {
  const counts = followOrder.map(([key]) => DashboardHistory.dates(period).reduce(
    (total, date) => total + (incoming?.daily?.[date]?.[key] || 0), 0,
  ));
  const hasIncoming = Boolean(incoming?.coverage_started_at && incoming?.last_checked_at
    && period.start > incoming.coverage_started_at.slice(0, 10)
    && period.end <= incoming.last_checked_at.slice(0, 10));
  const selected = Object.entries(followbacks).filter(([date]) => DashboardHistory.inPeriod(date, period));
  const packCount = packs.reduce((total, pack) => total + Object.entries(pack.daily || {})
    .filter(([date]) => DashboardHistory.inPeriod(date, period))
    .reduce((sum, [, count]) => sum + count, 0), 0);
  const outgoing = selected.length ? DashboardHistory.summary(data, period).follows : null;
  return {
    net: DashboardHistory.snapshotDelta(data.snapshots, "followers", period),
    counts: hasIncoming ? counts : counts.map((count) => count || null),
    packs: selected.length || packCount ? packCount : null,
    reciprocated: selected.length ? selected.reduce((sum, [, count]) => sum + count, 0) : null,
    outgoing,
  };
}

function renderIncomingFollows({ data, period, compare }) {
  const incoming = metrics.incoming_follows;
  const packs = metrics.starter_pack_attribution?.history || [];
  const archived = data.activity_runs.filter((run) => run.workflow === "bluesky_follows_and_likes"
    && run.conclusion === "success" && run.social_summary_observed);
  const followbacks = data.followbacks || {};
  if (!data.followbacks) {
    const runs = new Map([...(metrics.social_activity?.runs || []), ...archived]
      .map((run) => [run.created_at, run]));
    for (const run of runs.values()) {
      const date = run.created_at.slice(0, 10);
      followbacks[date] = (followbacks[date] || 0) + run.follow_back_added;
    }
  }
  const dates = DashboardHistory.dates(period);
  const weeks = dates.filter((_, index) => index % 7 === 0).map((start, index) => ({
    start,
    end: dates[(index + 1) * 7] || period.end,
    days: Math.min(7, dates.length - index * 7),
  }));
  const weekly = weeks.map((week) => incomingSummary(data, followbacks, incoming, packs, week));
  const dataset = (label, colour, values, stack) => ({
    label, data: values, backgroundColor: colour, stack,
  });
  const options = baseOptions();
  options.scales.y.beginAtZero = true;
  options.scales.y.ticks = { precision: 0 };
  options.scales.y.stacked = true;
  replaceChart("incoming", document.getElementById("incoming-chart"), {
    type: "bar",
    data: {
      labels: weeks.map((week) => week.start),
      datasets: [
        ...followOrder.map(([, label], index) =>
          dataset(label, colours[index], weekly.map((week) => week.counts[index]), "incoming")),
        dataset("TJB followed back", colours[3], weekly.map((week) => week.reciprocated), "historical"),
      ],
    },
    options,
  });
  const comparison = [period, compare].map((range) => {
    const { net, counts, packs: attributed, reciprocated, outgoing } = incomingSummary(data, followbacks, incoming, packs, range);
    return [`${rangeLabel(range)} (${range.days} days)`, net == null ? "—" : signedNumber(net),
      ...[...counts, attributed, reciprocated, outgoing].map((value) => value == null ? "—" : metricText(value))];
  });
  setText("incoming-period", `${rangeLabel(period)} · UTC`);
  setText("incoming-note", incoming?.coverage_started_at
    ? `Incoming follows tracked since ${incoming.coverage_started_at.slice(0, 10)}. Starter-pack follows can also appear in the follow-order counts. TJB followed back is dated by the bot’s action.`
    : "Incoming order is awaiting its first collection. TJB followed back shows when the bot reciprocated.");
  renderTable("incoming-table", comparison);
}

function linkedCell(row, label, url) {
  const cell = document.createElement("td");
  const link = document.createElement("a");
  link.href = url;
  link.textContent = label;
  cell.append(link);
  row.append(cell);
}

function renderStarterPacks() {
  const attribution = metrics.starter_pack_attribution || {};
  const packs = attribution.history || [];
  const end = Date.parse(metrics.generated_at.slice(0, 10));
  const days = selectedPackRange === "all" ? null : Number(selectedPackRange);
  const earliest = packs.flatMap((pack) => Object.keys(pack.daily))
    .sort((left, right) => left.localeCompare(right))[0];
  const date = (time) => new Date(time).toISOString().slice(0, 10);
  const cutoff = days === null ? earliest : date(end - (days - 1) * 86400000);
  const stop = date(end);
  const activeDays = (pack) => Object.entries(pack.daily).filter(([day]) => day >= cutoff && day <= stop);
  const total = (entries) => entries.reduce((sum, [, count]) => sum + count, 0);
  const ranked = [...packs].sort((left, right) => total(activeDays(right)) - total(activeDays(left)));
  selectedPacks ??= new Set(ranked.filter((pack) => Object.keys(pack.daily).length).slice(0, 4).map((pack) => pack.url));
  const body = document.querySelector("#pack-table tbody");
  body.replaceChildren();
  ranked.forEach((pack) => {
    const row = document.createElement("tr");
    const label = document.createElement("label");
    const toggle = document.createElement("input");
    toggle.type = "checkbox";
    toggle.checked = selectedPacks.has(pack.url);
    toggle.disabled = !Object.keys(pack.daily).length;
    toggle.setAttribute("aria-label", `Chart follows via ${pack.name}`);
    toggle.addEventListener("change", () => {
      if (toggle.checked) selectedPacks.add(pack.url);
      else selectedPacks.delete(pack.url);
      renderPackChart(ranked, activeDays, cutoff, stop);
    });
    label.append(toggle);
    linkedCell(row, pack.name, pack.url);
    row.firstChild.prepend(label);
    appendCell(row, total(activeDays(pack)));
    appendCell(row, total(Object.entries(pack.daily)));
    appendCell(row, pack.membership_observed_at?.slice(0, 10) || "—");
    body.append(row);
  });
  const dates = packs.flatMap((pack) => activeDays(pack).map(([day, count]) => [day, pack.name, count]));
  renderTable("pack-dates", dates.sort((left, right) => right[0].localeCompare(left[0])));
  setText("pack-period", cutoff ? `${cutoff} to ${stop} · UTC` : "");
  setText("starter-pack-empty", packs.length
    ? "Follows attributed by Bluesky. Membership dates show when inclusion was last verified."
    : "No detailed starter-pack history available yet.");
  renderPackChart(ranked, activeDays, cutoff, stop);
}

function renderPackChart(packs, activeDays, cutoff, stop) {
  const selected = packs.filter((pack) => selectedPacks.has(pack.url));
  const frame = document.getElementById("pack-chart-frame");
  frame.hidden = !selected.length || !cutoff;
  if (frame.hidden) return;
  const observations = selected.flatMap((pack) => activeDays(pack).map(([day]) => day));
  const labels = [...new Set([cutoff, stop, ...observations])]
    .sort((left, right) => left.localeCompare(right));
  const options = baseOptions();
  options.scales.y.beginAtZero = true;
  options.scales.y.ticks = { precision: 0 };
  replaceChart("packs", document.getElementById("pack-chart"), {
    type: "line",
    data: {
      datasets: selected.map((pack, index) => {
        let total = 0;
        const daily = Object.fromEntries(activeDays(pack));
        return {
          label: pack.name,
          data: labels.map((day) => ({ x: Date.parse(day), y: total += daily[day] || 0 })),
          borderColor: colours[index % colours.length],
          stepped: "after",
        };
      }),
    },
    options: {
      ...options,
      plugins: {
        ...options.plugins,
        tooltip: { callbacks: { title: ([item]) => new Date(item.parsed.x).toISOString().slice(0, 10) } },
      },
      scales: {
        ...options.scales,
        x: {
          type: "linear",
          ticks: { maxTicksLimit: 6, callback: (value) => new Date(value).toISOString().slice(0, 10) },
        },
      },
    },
  });
}

function renderReposts() {
  const reposts = metrics.reposts || {};
  const summary = reposts.windows?.[selectedRepostRange];
  setText("reposts-received", reposts.received == null ? "Waiting for updated data" : metricText(reposts.received));
  setText("repost-coverage", summary
    ? `${metricText(summary.total)} repost${summary.total === 1 ? "" : "s"} from ${metricText(summary.distinct_authors)} author${summary.distinct_authors === 1 ? "" : "s"}`
    : "Repost totals are awaiting a complete inventory.");
  for (const [id, authors, fields] of [
    ["repost-author-table", summary?.authors || [], ["count"]],
    ["repost-review-table", reposts.author_reviews || [], ["reviewed", "approved", "removed"]],
  ]) {
    const body = document.querySelector(`#${id} tbody`);
    body.replaceChildren();
    authors.forEach((author) => {
      const row = document.createElement("tr");
      if (author.handle) {
        linkedCell(row, `@${author.handle}`, `https://bsky.app/profile/${encodeURIComponent(author.handle)}`);
      } else {
        appendCell(row, "Unavailable author");
      }
      fields.forEach((field) => appendCell(row, metricText(author[field])));
      body.append(row);
    });
  }
  document.getElementById("repost-review-details").hidden = !(reposts.author_reviews || []).length;
}

function renderTable(id, rows) {
  const body = document.querySelector(`#${id} tbody`);
  body.replaceChildren();
  rows.forEach((row) => {
    const tableRow = document.createElement("tr");
    row.forEach((value) => {
      const cell = document.createElement("td");
      cell.textContent = value;
      tableRow.append(cell);
    });
    body.append(tableRow);
  });
}

function renderEngagement() {
  const entries = Object.entries(metrics.current.engagement);
  const total = entries.reduce((sum, [, count]) => sum + count, 0);
  setText("engagement-total", numberFormat.format(total));
  const momentum = metrics.engagement_momentum?.deltas || {};
  const momentumText = (value) => {
    if (value == null) return "--";
    return `${value > 0 ? "+" : ""}${numberFormat.format(value)}`;
  };
  setText("engagement-change-7", momentumText(momentum["7"]));
  setText("engagement-change-30", momentumText(momentum["30"]));
  setText(
    "engagement-history-note",
    momentum["30"] != null
      ? "Changes in visible joke engagement between sampled totals"
      : "Collecting sampled history; removed or hidden posts can reduce totals",
  );
  replaceChart("engagement", document.getElementById("engagement-chart"), {
    type: "doughnut",
    data: {
      labels: entries.map(([name]) => name),
      datasets: [{ data: entries.map(([, count]) => count), backgroundColor: colours, borderWidth: 0 }],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      cutout: "66%",
      plugins: { legend: { display: false } },
    },
  });
  const legend = document.getElementById("engagement-legend");
  legend.replaceChildren();
  entries.forEach(([name, count], index) => {
    const row = document.createElement("div");
    row.className = "legend-row";
    const swatch = document.createElement("span");
    swatch.className = "legend-swatch";
    swatch.style.background = colours[index];
    const label = document.createElement("span");
    label.textContent = name[0].toUpperCase() + name.slice(1);
    const value = document.createElement("strong");
    value.textContent = numberFormat.format(count);
    row.append(swatch, label, value);
    legend.append(row);
  });
}

function displayName(value) {
  const names = {
    fallback: "Static fallback",
    api_ninjas: "API Ninjas",
    bluesky_dashboard: "Dashboard",
    bluesky_follow_fellows: "Follow fellows",
    bluesky_follows_and_likes: "Follows and likes",
    bluesky_manage_starter_pack: "Starter pack",
    bluesky_post_joke: "Post joke",
    bluesky_process_reports: "Process reports",
    bluesky_unfollow: "Unfollow",
    bluesky_validate_unfollow_ignore: "Validate unfollow ignore",
    codeql: "CodeQL",
    groandeck: "GroanDeck",
    icanhazdadjoke: "icanhazdadjoke",
    jokeapi: "JokeAPI",
    pr_auto_merge: "PR auto-merge",
    provider_health_check: "Provider health",
    python_tests: "Python tests",
    ruff_quality: "Ruff quality",
    syrsly: "Syrsly",
    validate_runtime_config: "Runtime config",
  };
  return names[value] || value.replaceAll("_", " ");
}

function appendCell(row, value, className) {
  const cell = document.createElement("td");
  if (className) cell.className = className;
  if (value instanceof Node) cell.append(value);
  else cell.textContent = value;
  row.append(cell);
}

function providerHealth(provider) {
  if (provider.configured === false) return { label: "Not configured", className: "unknown" };
  if (provider.healthy === true) return { label: "Healthy", className: "healthy" };
  if (provider.healthy === false) return { label: "Attention", className: "attention" };
  return { label: "No check", className: "unknown" };
}

function rejectionSummary(counts) {
  const labels = {
    duplicate: "duplicate",
    too_long: "too long",
    network_error: "network",
    provider_error: "provider",
  };
  const parts = Object.entries(counts || {})
    .filter(([, count]) => count > 0)
    .map(([reason, count]) => `${numberFormat.format(count)} ${labels[reason] || reason}`);
  return parts.length ? parts.join(" · ") : "--";
}

function durationText(seconds) {
  if (seconds == null) return "--";
  if (seconds < 60) return `${numberFormat.format(seconds)} sec`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${numberFormat.format(minutes)} min`;
  const hours = Math.floor(minutes / 60);
  const remainder = minutes % 60;
  return remainder ? `${hours} hr ${remainder} min` : `${hours} hr`;
}

function renderProviders() {
  const providerMetrics = metrics.providers;
  const providers = providerMetrics.providers;
  const minimumComparisonPosts = providerMetrics.minimum_comparison_posts || 30;
  const checked = providers.filter(
    (provider) => provider.configured !== false && typeof provider.healthy === "boolean",
  );
  const healthy = checked.filter((provider) => provider.healthy === true).length;
  setText("providers-healthy", `${healthy}/${checked.length}`);
  setText("retained-publications", numberFormat.format(providerMetrics.retained_publications));

  const pressure = metrics.provider_pressure?.windows || {};
  const sevenDays = pressure["7"];
  const thirtyDays = pressure["30"];
  const hasPressureHistory = sevenDays?.completed_runs > 0;
  setText(
    "provider-pressure-note",
    hasPressureHistory
      ? `${numberFormat.format(sevenDays.completed_runs)} posting runs observed over 7 days`
      : "Posting run history will appear after the next completed run.",
  );
  setText(
    "provider-fallthrough-7",
    hasPressureHistory ? `${percentageFormat.format(sevenDays.fallthrough_rate)}%` : "--",
  );
  setText(
    "provider-fallthrough-runs-7",
    hasPressureHistory
      ? `${numberFormat.format(sevenDays.fallthroughs)} fall-through runs`
      : "-- runs",
  );
  setText(
    "provider-attempts-7",
    hasPressureHistory ? numberFormat.format(sevenDays.average_attempts) : "--",
  );
  setText(
    "provider-static-fallbacks-7",
    hasPressureHistory ? numberFormat.format(sevenDays.static_fallbacks) : "--",
  );
  setText(
    "provider-fallthrough-30",
    thirtyDays?.completed_runs
      ? `${percentageFormat.format(thirtyDays.fallthrough_rate)}%`
      : "--",
  );
  setText(
    "provider-fallthrough-runs-30",
    thirtyDays?.completed_runs
      ? `${numberFormat.format(thirtyDays.fallthroughs)} fall-through runs`
      : "-- runs",
  );
  const rejectionValues = {
    "provider-rejection-duplicate": sevenDays?.rejections?.duplicate,
    "provider-rejection-too-long": sevenDays?.rejections?.too_long,
    "provider-rejection-network": sevenDays?.rejections?.network_error,
    "provider-rejection-provider": sevenDays?.rejections?.provider_error,
  };
  Object.entries(rejectionValues).forEach(([id, value]) => {
    setText(id, metricText(hasPressureHistory ? value : null));
  });
  const starts = Object.entries(sevenDays?.starting_providers || {})
    .sort((left, right) => right[1] - left[1] || left[0].localeCompare(right[0]))
    .map(([name, count]) => `${displayName(name)} ${numberFormat.format(count)}`);
  const sources = Object.entries(sevenDays?.successful_sources || {})
    .sort((left, right) => right[1] - left[1] || left[0].localeCompare(right[0]))
    .map(([name, count]) => `${displayName(name)} ${numberFormat.format(count)}`);
  const sourceSummary = [];
  if (starts.length) sourceSummary.push(`Started: ${starts.join(" · ")}`);
  if (sources.length) sourceSummary.push(`Published: ${sources.join(" · ")}`);
  setText(
    "provider-source-note",
    hasPressureHistory && sourceSummary.length ? sourceSummary.join(" | ") : "--",
  );

  const body = document.querySelector("#provider-table tbody");
  body.replaceChildren();
  providers.forEach((provider) => {
    const row = document.createElement("tr");
    const providerName = document.createElement("div");
    providerName.className = "provider-name";
    const name = document.createElement("strong");
    name.textContent = displayName(provider.name);
    const share = providerMetrics.retained_publications
      ? (provider.published * 100) / providerMetrics.retained_publications
      : 0;
    const bar = document.createElement("span");
    bar.className = "provider-share";
    bar.style.setProperty("--provider-share", `${share}%`);
    providerName.append(name, bar);
    if (provider.last_failure_reason) {
      const reason = document.createElement("small");
      reason.textContent = provider.last_failure_reason;
      providerName.append(reason);
    }
    appendCell(row, providerName);
    appendCell(row, numberFormat.format(provider.published));
    const average = document.createElement("span");
    average.className = "sample-cell";
    const averageValue = document.createElement("span");
    averageValue.textContent =
      provider.average_interactions === null
        ? "Collecting"
        : numberFormat.format(provider.average_interactions);
    const sampleSize = document.createElement("small");
    sampleSize.textContent =
      provider.average_interactions === null
        ? `${numberFormat.format(provider.visible_posts)}/${numberFormat.format(minimumComparisonPosts)} visible posts`
        : `${numberFormat.format(provider.visible_posts)} visible posts`;
    average.append(averageValue, sampleSize);
    appendCell(row, average);
    appendCell(row, numberFormat.format(provider.fallthroughs));
    appendCell(row, rejectionSummary(provider.rejection_counts), "rejection-summary");
    const health = providerHealth(provider);
    const badge = document.createElement("span");
    badge.className = `health-badge ${health.className}`;
    badge.textContent = health.label;
    if (Number.isFinite(provider.last_health_check_at)) {
      badge.title = `Availability observed ${dateTimeFormat.format(new Date(provider.last_health_check_at * 1000))}`;
    }
    appendCell(row, badge);
    body.append(row);
  });
}

function renderModerationActivity() {
  const moderation = metrics.moderation_activity || { completed_runs: 0 };
  const hasModerationHistory = moderation.completed_runs > 0;
  setText(
    "moderation-proposals",
    metricText(hasModerationHistory ? moderation.proposals : null),
  );
  setText(
    "moderation-acknowledgements",
    metricText(hasModerationHistory ? moderation.acknowledgements : null),
  );
  setText(
    "moderation-removals",
    metricText(hasModerationHistory ? moderation.approved_removals : null),
  );
  setText(
    "moderation-unresolved",
    metricText(hasModerationHistory ? moderation.unresolved : null),
  );
  setText(
    "moderation-history-note",
    hasModerationHistory
      ? `${numberFormat.format(moderation.completed_runs)} report workflow runs observed over 30 days`
      : "Report workflow history will appear after the next completed run.",
  );
  const resolution = metrics.report_resolution;
  setText(
    "moderation-resolution-median",
    resolution?.median_seconds == null
      ? "Collecting"
      : durationText(resolution.median_seconds),
  );
  const samples = resolution?.sample_count ?? 0;
  const minimum = resolution?.minimum_samples ?? 3;
  const coverage = resolution?.coverage_started_at;
  setText(
    "moderation-resolution-note",
    `${numberFormat.format(samples)} timed approved-post removals in the last ${resolution?.window_days ?? 30} days; median requires ${minimum}. ${
      Number.isFinite(coverage)
        ? `Timing observed since ${dateTimeFormat.format(new Date(coverage * 1000))}.`
        : "Timing starts with the next report scan."
    }`,
  );
    }

    function renderPostingDelivery() {
  const delivery = metrics.posting_delivery;
  const sevenDays = delivery?.windows?.["7"];
  const thirtyDays = delivery?.windows?.["30"];
  setText("production-delivery", sevenDays ? `${sevenDays.delivered}/${sevenDays.expected}` : "--");
  setText("production-missed", metricText(sevenDays?.missed));
  setText(
    "posting-delivery-rate",
    sevenDays?.delivery_rate == null
      ? "--"
      : `${percentageFormat.format(sevenDays.delivery_rate)}%`,
  );
  setText(
    "posting-delivered",
    sevenDays ? `${numberFormat.format(sevenDays.delivered)}/${numberFormat.format(sevenDays.expected)}` : "--",
  );
  setText(
    "posting-delivery-rate-30",
    thirtyDays?.delivery_rate == null
      ? "30 days: --"
      : `30 days: ${percentageFormat.format(thirtyDays.delivery_rate)}%`,
  );
  setText(
    "posting-delivered-30",
    thirtyDays
      ? `30 days: ${numberFormat.format(thirtyDays.delivered)}/${numberFormat.format(thirtyDays.expected)}`
      : "30 days: --",
  );
  setText("posting-missed", sevenDays ? numberFormat.format(sevenDays.missed) : "--");
  setText(
    "posting-missed-context",
    sevenDays && thirtyDays
      ? `${numberFormat.format(sevenDays.delayed)} delayed · 30 days: ${numberFormat.format(thirtyDays.missed)} missed, ${numberFormat.format(thirtyDays.delayed)} delayed`
      : "Delayed slots unavailable",
  );
  setText(
    "posting-streak",
    delivery ? numberFormat.format(delivery.current_streak) : "--",
  );
}

function operationalAlertText(alert) {
  if (alert.kind === "monitor_unavailable") return `${displayName(alert.workflow)} observations unavailable`;
  if (alert.kind === "writer_activity") {
    const labels = {
      expired: "Expired runs skipped", spacing: "Runs skipped for spacing",
      "monthly limit": "Monthly maintenance repeats skipped", "daily limit": "Daily posting limit reached",
      recovered: "Checkpoints recovered", interrupted: "Interrupted writers without a recovery file",
      pending: "Writer reservations awaiting completion", deferred: "Runs with deferred activity"
    };
    return `${labels[alert.reason] || "Writer events"} (${alert.count})`;
  }
  if (alert.kind === "api_usage") {
    return `${numberFormat.format(alert.count)} API usage warning${alert.count === 1 ? "" : "s"}; inspect the API usage panel`;
  }
  if (alert.kind === "stale_dashboard") return "Dashboard collection is overdue";
  if (alert.kind === "workflow_failure") return `${displayName(alert.workflow)} failed most recently`;
  if (alert.kind === "workflow_overdue") return `${displayName(alert.workflow)} is overdue`;
  if (alert.kind === "workflow_failure_streak") {
    return `${displayName(alert.workflow)} failed ${numberFormat.format(alert.count)} consecutive completed runs; check the workflow logs`;
  }
  if (alert.kind === "mutation_persistence_uncertain") {
    const attempt = Number.isSafeInteger(alert.attempt) ? `, attempt ${alert.attempt}` : "";
    return `${displayName(alert.workflow)} run ${alert.run_id}${attempt} failed after making changes; verify saved state against completed actions before retrying`;
  }
  if (alert.kind === "joke_request_checkpoint_stale") {
    return "Joke-request checking is overdue; check the Follows and likes workflow";
  }
  if (alert.kind === "provider_health") {
    return `${numberFormat.format(alert.count)} configured provider${alert.count === 1 ? " needs" : "s need"} attention`;
  }
  if (alert.kind === "posting_delivery") {
    return `${numberFormat.format(alert.count)} posting slot${alert.count === 1 ? "" : "s"} missed in 7 complete days`;
  }
  return `Unrecognised operational alert: ${alert.kind}; check the dashboard collector`;
}

function renderOperationalPulse(automation) {
  const alerts = [...(automation.alerts || [])];
  if (Date.now() - new Date(metrics.generated_at).getTime() > 8 * 60 * 60 * 1000) {
    alerts.unshift({ kind: "stale_dashboard", level: "attention" });
  }
  const pulse = document.getElementById("operational-pulse");
  pulse.replaceChildren();
  const ciNames = metrics.operations?.ci_workflows || [];
  const production = alerts.filter((alert) => !ciNames.includes(alert.workflow));
  const ci = alerts.filter((alert) => ciNames.includes(alert.workflow));
  if (!production.length) {
    const clear = document.createElement("p");
    clear.className = "pulse-clear";
    clear.textContent = "No production alerts in the latest observation";
    pulse.append(clear);
  } else {
    production.forEach((alert) => {
      const item = document.createElement("p");
      item.className = `pulse-alert ${alert.level || "attention"}`;
      item.textContent = operationalAlertText(alert);
      pulse.append(item);
    });
  }
  const ciPulse = document.getElementById("ci-pulse");
  ciPulse.replaceChildren();
  const note = document.createElement("p");
  note.textContent = ci.length ? ci.map(operationalAlertText).join(" · ") : "No current CI alerts. Passing CI does not prove that posting or social actions completed.";
  ciPulse.append(note);
  renderComponentFreshness();
}

function renderApiUsage() {
  const usage = metrics.api_usage;
  const body = document.querySelector("#api-quota-table tbody");
  body.replaceChildren();
  ["api-bluesky", "api-runs", "api-minutes", "api-github-quota"].forEach((id) => setText(id, "--"));
  setText("api-usage-scope", "");
  setText("api-github-observed", "Server observation unavailable");
  if (!usage?.generated_at) {
    setText("api-usage-status", "API usage has not been collected yet; missing observations are not zero usage.");
    return;
  }
  const month = usage.periods["30"];
  const week = usage.periods["7"];
  const observed = (value) => Number.isFinite(value) ? numberFormat.format(value) : "--";
  setText("api-bluesky", observed(week.bluesky_requests));
  setText("api-runs", observed(month.workflow_runs));
  setText("api-minutes", observed(month.observed_job_minutes));
  const quota = usage.github_quota;
  const expired = quota && new Date(quota.reset_at).getTime() <= Date.now();
  setText("api-github-quota", quota && !expired ? `${observed(quota.remaining)} / ${observed(quota.limit)}` : "--");
  setText("api-github-observed", quota
    ? `Observed ${new Date(quota.observed_at).toLocaleString("en-GB")}; ${expired ? "window expired" : quota.resource}`
    : "Server observation unavailable");
  usage.quotas.forEach((quotaRow) => {
    const row = document.createElement("tr");
    appendCell(row, quotaRow.label);
    appendCell(row, observed(quotaRow.observed_peak));
    appendCell(row, observed(quotaRow.limit));
    const state = quotaRow.observed_peak === null ? "No observations"
      : quotaRow.warning ? `At least ${usage.warning_percent}% of published quota`
        : "Recorded sample below warning level";
    appendCell(row, `${state}; documentation ${quotaRow.limit_status}`, quotaRow.warning ? "failure-count" : "");
    body.append(row);
  });
  const stale = Date.now() - new Date(usage.generated_at).getTime() > 8 * 60 * 60 * 1000;
  const coverage = usage.coverage;
  const warnings = usage.warnings.filter((warning) => !expired || warning !== "GitHub API quota near its limit");
  setText("api-usage-status",
    `${stale ? "Stale report. " : ""}Collected ${new Date(usage.generated_at).toLocaleString("en-GB")}. `
    + `${coverage.inventory_runs} workflow runs inventoried. `
    + `${coverage.telemetry_observed}/${coverage.cached_attempts} cached attempts have complete API telemetry; `
    + `${month.attempts_with_job_time}/${month.attempts} cached attempts have job-time observations. `
    + `${usage.inventory_complete ? "" : "Run inventory is incomplete. "}`
    + (warnings.length ? `Attention: ${warnings.join("; ")}.` : "No quota warning in the recorded sample."));
  setText("api-usage-scope", usage.scope);
}

function renderWorkflowTable(workflows) {
  const body = document.querySelector("#workflow-table tbody");
  body.replaceChildren();
  [...workflows]
    .sort((left, right) => right.runs - left.runs || left.name.localeCompare(right.name))
    .forEach((workflow) => {
      const row = document.createElement("tr");
      appendCell(row, displayName(workflow.name));
      appendCell(row, numberFormat.format(workflow.runs));
      const completed = workflow.successful + workflow.failed;
      appendCell(
        row,
        completed ? `${percentageFormat.format((workflow.successful * 100) / completed)}%` : "--",
      );
      appendCell(row, numberFormat.format(workflow.failed), workflow.failed ? "failure-count" : "");
      const runtime = document.createElement("span");
      runtime.className = "runtime-cell";
      const runtimeMedian = document.createElement("span");
      runtimeMedian.textContent = `${durationText(workflow.median_duration_seconds)} median`;
      const runtimeLatest = document.createElement("small");
      runtimeLatest.textContent = `${durationText(workflow.latest_duration_seconds)} latest`;
      runtime.append(runtimeMedian, runtimeLatest);
      appendCell(row, runtime);
      const latest = document.createElement("span");
      const latestState = workflow.last_conclusion || workflow.last_status || "unknown";
      const latestLabels = {
        in_progress: "In progress",
        queued: "Queued",
        requested: "Queued",
        waiting: "Waiting",
        pending: "Pending",
        unknown: workflow.runs ? "Unknown" : "No runs",
      };
      latest.className = `run-status ${latestState}`;
      latest.textContent = latestLabels[latestState] || latestState;
      appendCell(row, latest);
      body.append(row);
    });
}

function renderAutomation() {
  const automation = metrics.automation || { workflows: [], alerts: [] };
  setText(
    "automation-rate",
    automation.success_rate === null ? "--" : `${numberFormat.format(automation.success_rate)}%`,
  );
  setText("automation-runs", numberFormat.format(automation.runs));
  setText("automation-failed", numberFormat.format(automation.failed));
  renderModerationActivity();
  renderPostingDelivery();
  renderOperationalPulse(automation);
  renderApiUsage();
  renderWorkflowTable(automation.workflows);
}

function renderTopPosts() {
  const container = document.getElementById("top-posts");
  document.getElementById("top-post-range").hidden = !metrics.top_posts_by_window;
  const posts = metrics.top_posts_by_window?.[selectedTopRange] || metrics.top_posts;
  const emptyState = document.getElementById("top-posts-empty");
  container.replaceChildren();
  emptyState.hidden = posts.length > 0;
  posts.forEach((post) => {
    const article = document.createElement("article");
    article.className = "top-post-stage";
    article.append(createPostEmbed(post));
    container.append(article);
  });
  loadBlueskyEmbeds(container);
}

function renderJokePerformance() {
  const now = Date.parse(metrics.generated_at);
  const cutoff = selectedPerformanceRange === "all" ? -Infinity : now - Number(selectedPerformanceRange) * 86400000;
  const posts = (metrics.joke_performance?.first_month || [])
    .filter((post) => Date.parse(post.created_at) >= cutoff)
    .map((post) => ({ ...post, total: Object.values(post.engagement).reduce((sum, value) => sum + value, 0) }))
    .sort((left, right) => right.total - left.total || right.created_at.localeCompare(left.created_at))
    .slice(0, 6);
  const bars = document.getElementById("performance-chart");
  const container = document.getElementById("performance-posts");
  bars.replaceChildren();
  container.replaceChildren();
  document.getElementById("performance-posts-empty").hidden = Boolean(posts.length);
  posts.forEach((post, index) => {
    const rank = `#${index + 1}`;
    const score = `${metricText(post.total)} interactions`;
    const row = document.createElement("li");
    const link = document.createElement("a");
    link.href = `#first-month-joke-${index + 1}`;
    link.textContent = rank;
    link.setAttribute("aria-label", `Joke ${index + 1}`);
    const track = document.createElement("progress");
    track.max = Math.max(1, posts[0].total);
    track.value = post.total;
    track.setAttribute("aria-label", `${rank} ${score}`);
    const value = document.createElement("span");
    value.textContent = metricText(post.total);
    row.append(link, track, value);
    bars.append(row);

    const article = document.createElement("article");
    article.id = `first-month-joke-${index + 1}`;
    const title = document.createElement("h3");
    const day = Math.min(30, Math.floor((now - Date.parse(post.created_at)) / 86400000) + 1);
    title.textContent = `${rank} · ${score}${post.counting ? ` · Still counting, day ${day} of 30` : ""}`;
    const card = createPostEmbed({
      ...post,
      url: `https://bsky.app/profile/${encodeURIComponent(metrics.account.handle)}/post/${encodeURIComponent(post.uri.split("/").at(-1))}`,
    });
    card.classList.remove("bluesky-embed");
    delete card.dataset.blueskyUri;
    article.append(title, card);
    container.append(article);
  });
}

function renderCharts() {
  renderStarterPacks();
  renderReposts();
  renderEngagement();
  renderJokePerformance();
}

function bindRangeControls() {
  for (const [type, callback] of [
    ["repost", (value) => { selectedRepostRange = value; renderReposts(); }],
    ["pack", (value) => { selectedPackRange = value; renderStarterPacks(); }],
    ["performance", (value) => { selectedPerformanceRange = value; renderJokePerformance(); }],
  ]) {
    const buttons = document.querySelectorAll(`[data-${type}-range]`);
    buttons.forEach((button) => button.addEventListener("click", () => {
      buttons.forEach((item) => {
        item.classList.toggle("active", item === button);
        item.setAttribute("aria-pressed", String(item === button));
      });
      callback(button.dataset[`${type}Range`]);
    }));
  }
  document.getElementById("slot-exceptions-inspect").addEventListener("click", () => {
    document.getElementById("slot-exceptions-region").focus();
  });
  ["audience", "following", "operations"].forEach((viewName) => {
    document.querySelectorAll(`[data-${viewName}-range]`).forEach((button) => {
      button.addEventListener("click", () => selectHistoricalPeriod(viewName, button.dataset[`${viewName}Range`]));
    });
    const form = document.getElementById(`${viewName}-history-custom`);
    const start = document.getElementById(`${viewName}-history-start`);
    const end = document.getElementById(`${viewName}-history-end`);
    const compareStart = document.getElementById("audience-compare-start");
    const compareEnd = document.getElementById("audience-compare-end");
    const lastComplete = new Date(`${metrics.generated_at.slice(0, 10)}T00:00:00Z`);
    lastComplete.setUTCDate(lastComplete.getUTCDate() - 1);
    start.max = end.max = compareStart.max = compareEnd.max = lastComplete.toISOString().slice(0, 10);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      void updateHistoricalView(viewName, "custom", {
        start: start.value, end: end.value,
        ...(viewName === "audience" ? { compareStart: compareStart.value, compareEnd: compareEnd.value } : {}),
      });
    });
  });
  document.querySelectorAll("[data-top-range]").forEach((button) => {
    button.addEventListener("click", () => {
      selectedTopRange = button.dataset.topRange;
      document.querySelectorAll("[data-top-range]").forEach((item) => {
        const selected = item === button;
        item.classList.toggle("active", selected);
        item.setAttribute("aria-pressed", String(selected));
      });
      renderTopPosts();
    });
  });

}

function selectHistoricalPeriod(viewName, selection) {
  const form = document.getElementById(`${viewName}-history-custom`);
  form.hidden = selection !== "custom";
  if (selection === "custom") {
    document.getElementById(`${viewName}-history-start`).focus();
    return;
  }
  void updateHistoricalView(viewName, selection);
}

async function initialise() {
  bindDashboardViews();
  try {
    const response = await fetch(DATA_URL, { cache: "no-cache" });
    if (!response.ok) throw new Error(`Metrics request failed: ${response.status}`);
    metrics = await response.json();
    renderProfile();
    renderLatestJoke();
    renderMetrics();
    renderCharts();
    renderProviders();
    renderAutomation();
    renderTopPosts();
    bindRangeControls();
    void updateHistoricalView("audience", "30");
    void updateHistoricalView("following", "30");
    if (dashboardViewFromHash() === "operations") void updateHistoricalView("operations", "30");
  } catch (error) {
    console.error(error);
    document.getElementById("page-error").hidden = false;
    setText("collection-time", "Statistics unavailable");
  }
}

void initialise();
