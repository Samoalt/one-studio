// ONE STUDIO client for the QS BoQ Service.
// Framework-agnostic (fetch + FormData); browser or Node 18+ backend route.
// Inside docker compose use http://qs-boq:8091. From the browser go through a Studio proxy route
// so BOQ_API_KEY never reaches the client.

const BASE = (typeof process !== "undefined" && process.env && process.env.BOQ_SERVICE_URL) || "http://localhost:8091";

async function call(path, { form, json, apiKey } = {}) {
  const headers = {};
  let body = form;
  if (json) { headers["Content-Type"] = "application/json"; body = JSON.stringify(json); }
  if (apiKey) { headers["X-API-Key"] = apiKey; if (form) form.append("x_api_key", apiKey); }
  const res = await fetch(BASE + path, { method: body ? "POST" : "GET", body, headers });
  if (!res.ok) throw new Error(`BoQ service ${res.status}: ${await res.text()}`);
  return res.json();
}

/** Read the BoQ only: items, units, quantities, PC/provisional sums. */
export async function extractBoq(tenderFile, apiKey) {
  const f = new FormData();
  f.append("tender_pdf", tenderFile);
  return call("/v1/boq/extract", { form: f, apiKey });
}

/**
 * Price a tender's BoQ.
 * @param {Blob|File} tenderFile
 * @param {Blob|File|null} rateLibraryFile  rate book upload (or opts.libraryId for one stored in RATE_LIBRARY_DIR)
 * @param {object} opts { libraryId, region: "S. Rift", companyRates: File, rateOverrides: {id: rate}, policy: {...}, apiKey }
 * @returns {Promise<{id, summary, needs_qs, library_key, files}>}
 */
export async function priceBoq(tenderFile, rateLibraryFile, opts = {}) {
  const f = new FormData();
  f.append("tender_pdf", tenderFile);
  if (rateLibraryFile) f.append("rate_library", rateLibraryFile);
  if (opts.libraryId) f.append("library_id", opts.libraryId);
  if (opts.region) f.append("region", opts.region);
  if (opts.companyRates) f.append("company_rates", opts.companyRates);
  if (opts.rateOverrides) f.append("rate_overrides", JSON.stringify(opts.rateOverrides));
  if (opts.policy) f.append("policy", JSON.stringify(opts.policy));
  return call("/v1/boq/price", { form: f, apiKey: opts.apiKey });
}

/** Full report (every line). */
export const boqReport = (id) => call(`/v1/boq/${id}`);

/** QS work queue. */
export const boqQueue = (id, statuses = "market,closest,none,policy") => call(`/v1/boq/${id}/items?status=${statuses}`);

/** QS decisions: {itemId: rate} or {itemId: {code, factor}}. Returns a NEW job id; decisions are learned by default. */
export async function repriceBoq(id, rateOverrides, { remember = true, apiKey } = {}) {
  const f = new FormData();
  f.append("rate_overrides", JSON.stringify(rateOverrides));
  f.append("remember", String(remember));
  return call(`/v1/boq/${id}/reprice`, { form: f, apiKey });
}

/** Lines the sourcing (search) module should price, with search hints and spec attributes. */
export const sourcingQueue = (id, statuses = "none,closest") => call(`/v1/boq/${id}/sourcing?status=${statuses}`);

/** Prices from the sourcing module -> 'market' lines. Returns a NEW job id plus accepted/rejected. */
export const postMarketPrices = (id, prices, { force = false, apiKey } = {}) =>
  call(`/v1/boq/${id}/market-prices`, { json: { prices, force }, apiKey });

export const boqFileUrl = (id, name /* priced_boq.xlsx | tender_priced.pdf | boq_pages.pdf | boq_review.pdf | report.json */) =>
  `${BASE}/v1/boq/${id}/files/${name}`;

// Company QS knowledge
export const getKnowledge = (name /* synonyms | recipes | policy */) => call(`/v1/qs/knowledge/${name}`);
export async function putKnowledge(name, obj, apiKey) {
  const f = new FormData();
  f.append("body", JSON.stringify(obj));
  if (apiKey) f.append("x_api_key", apiKey);
  const res = await fetch(`${BASE}/v1/qs/knowledge/${name}`, { method: "PUT", body: f });
  if (!res.ok) throw new Error(`BoQ service ${res.status}: ${await res.text()}`);
  return res.json();
}
export const getMappings = (libraryKey) => call(`/v1/qs/mappings/${libraryKey}`);

// QS agent
export const agentTools = () => call("/v1/agent/tools");
export const agentTool = (id, name, args, apiKey) => call(`/v1/boq/${id}/agent/tools/${name}`, { json: args || {}, apiKey });
export const agentRun = (id, opts = {}, apiKey) => call(`/v1/boq/${id}/agent/run`, { json: opts, apiKey });
export const agentState = (id) => call(`/v1/boq/${id}/agent`);
export const agentApply = (id, itemIds, apiKey) => call(`/v1/boq/${id}/agent/apply`, { json: itemIds ? { item_ids: itemIds } : {}, apiKey });
export const agentAccept = (id, itemIds, apiKey) => call(`/v1/boq/${id}/agent/accept`, { json: { item_ids: itemIds }, apiKey });
export const agentReject = (id, itemIds, reason, apiKey) => call(`/v1/boq/${id}/agent/reject`, { json: { item_ids: itemIds, reason }, apiKey });
export const agentAnswer = (id, itemId, answer, apiKey) => call(`/v1/boq/${id}/agent/answer`, { json: { item_id: itemId, answer }, apiKey });

// Market-price agent (step 2): OpenAI web search for routed product lines
export const marketRun = (id, opts = {} /* {item_ids, statuses, max_lines} */, apiKey) => call(`/v1/boq/${id}/market/run`, { json: opts, apiKey });
export const marketState = (id) => call(`/v1/boq/${id}/market`);
/** candidate: index | "suggested"; or pass {price} for the QS's own quote. Returns a NEW job id. */
export const marketAccept = (id, itemId, choice, apiKey) =>
  call(`/v1/boq/${id}/market/accept`, { json: typeof choice === "object" ? { item_id: itemId, ...choice } : { item_id: itemId, candidate: choice }, apiKey });
export const setMarketPolicy = (policy /* {supply_only_uplift_pct, vat_pct, max_age_days, job} */, apiKey) =>
  call("/v1/qs/market-policy", { json: policy, apiKey });

/** One call for a spreadsheet screen: per line rate book / market / our rate / amount, plus agent state. */
export const boqSheet = (id) => call(`/v1/boq/${id}/sheet`);
