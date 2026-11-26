const state = {
  examples: [],
  catalog: { banners: [], templates: {} },
  data: null,
  result: null,
  editor: false,
  shipments: [],
  weightDraft: {},
  game: "endfield",
  requestVersion: 0,
  inputVersion: 0,
};

const $ = (id) => document.getElementById(id);
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[char]));
const labels = {
  weighted: "逐角色综合评分",
  six_star_total: "六星总出货",
  up: "当期UP获取",
  off: "非UP获取情况",
};
const poolLabels = {
  chartered: "特许寻访（限定池）",
  reconstruction: "重构寻访（复刻池）",
  standard: "常驻寻访",
  "ba-cn-pickup-3pct": "普通招募",
  "ba-cn-fes-6pct": "Fes招募",
  "ak-cn-single-150": "限时单UP",
  "ak-cn-standard-dual-selection": "常驻标准双UP",
  "ak-cn-kernel-dual-selection": "常驻中坚双UP",
  "ak-cn-limited-dual-70": "限定双UP",
  "ak-cn-legacy-dual-50": "历史双UP",
};

function fail(message) {
  const error = $("error");
  error.textContent = message;
  error.hidden = false;
  setTimeout(() => { error.hidden = true; }, 6500);
}

function invalidateResult() {
  state.inputVersion += 1;
  state.result = null;
  $("results").hidden = true;
  $("empty").hidden = false;
}

async function api(url, options) {
  const response = await fetch(url, options);
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || "请求失败");
  return value;
}

function parseNumber(value) {
  const parts = String(value ?? "1").split("/");
  return parts.length === 1 ? Number(parts[0]) : Number(parts[0]) / Number(parts[1]);
}

function metricName(value) { return state.result?.metric_labels?.[value] || labels[value] || value; }
function isWeapon(data = state.data) { return data?.profile_id === "endfield-weapon-basic-20261126"; }
function isGrouped(data = state.data) { return data?.schema_version === 2; }
function isUpCharacter(banner, id) { return (banner?.up_ids || [banner?.up_id]).includes(id); }

function currentBanner() {
  const id = $("banner").value;
  return state.catalog.banners.find((item) => item.id === id);
}

function characterChoices(banner) {
  if (banner?.type === "standard") {
    return [{ id: "__six_star__", name: "六星总出货", kind: "standard" }];
  }
  return banner?.characters || [];
}

function usedCharacters(data) {
  if (isGrouped(data)) return characterChoices(currentBanner());
  const bannerIds = new Set((data?.plan || []).map((segment) => segment.banner_id));
  if ([...(data?.banners || [])].some((banner) => bannerIds.has(banner.id) && banner.type === "standard")) {
    return [{ id: "__six_star__", name: "六星总出货", kind: "standard" }];
  }
  const characters = new Map();
  for (const banner of data?.banners || []) {
    if (bannerIds.has(banner.id)) {
      for (const character of banner.characters || []) characters.set(character.id, character);
    }
  }
  return [...characters.values()];
}

function actualCharacterCounts() {
  const counts = {};
  if (isGrouped()) {
    for (const item of state.data.observed?.records || []) {
      if (isWeapon()) {
        counts.up = (counts.up || 0) + Number(item.up || 0);
        counts.off = (counts.off || 0) + Number(item.off || 0);
      } else counts[item.category] = (counts[item.category] || 0) + 1;
    }
    return counts;
  }
  for (const segment of state.data?.observed?.segments || []) {
    for (const [id, amount] of Object.entries(segment.counts || {})) counts[id] = (counts[id] || 0) + amount;
    for (const item of segment.six_stars || []) counts[item.character_id] = (counts[item.character_id] || 0) + 1;
  }
  return counts;
}

function rememberWeights() {
  if (!state.data) return;
  if (!isGrouped() && state.data.banners?.every((banner) => banner.type === "standard")) return;
  state.data.weights ||= {};
  for (const input of document.querySelectorAll(".weight")) {
    const id = input.dataset.id;
    state.data.weights[id] = input.value;
    state.weightDraft[`${state.game}:${id}`] = input.value;
  }
}

function drawWeights() {
  const body = $("weightRows");
  body.replaceChildren();
  if (!state.data) return;
  const usedBanners = new Set((state.data.plan || []).map((item) => item.banner_id));
  const characters = usedCharacters(state.data);
  const counts = actualCharacterCounts();
  for (const character of characters) {
    const banner = isGrouped() ? currentBanner() : (state.data.banners || []).find((item) => usedBanners.has(item.id)
      && ((item.characters || []).some((candidate) => candidate.id === character.id)
        || (item.type === "standard" && character.id === "__six_star__")));
    const isUp = isUpCharacter(banner, character.id);
    const fallbackWeight = state.data.weights?.[character.id] ?? (isUp ? "5" : "1");
    const weight = state.weightDraft[`${state.game}:${character.id}`] ?? fallbackWeight;
    const row = document.createElement("tr");
    const role = character.id === "__six_star__"
      ? "常驻池仅统计总数"
      : isUp ? (isGrouped() && banner?.up_ids?.length > 1 ? character.name : "当期UP") : isGrouped() ? "非UP" : character.kind === "limited" ? "往期限定" : "常驻";
    row.dataset.up = String(isUp);
    row.innerHTML = `<td><b>${esc(character.name || character.id)}</b><br><span class="muted">${esc(character.id)}</span></td><td>${role}</td><td>${counts[character.id] || 0}</td><td>${character.id === "__six_star__" ? "1" : `<input class="weight" data-id="${esc(character.id)}" inputmode="decimal" aria-label="${esc(character.name || character.id)} 权重" value="${esc(weight)}">`}</td>`;
    body.appendChild(row);
  }
}

function renderShipments() {
  const body = $("shipments");
  body.replaceChildren();
  $("addShipment").textContent = isWeapon() ? "＋ 添加一批" : "＋ 添加一条";
  const choices = characterChoices(currentBanner());
  for (const [index, item] of state.shipments.entries()) {
    const row = document.createElement("tr");
    if (isWeapon()) {
      row.innerHTML = `<td>${index + 1}</td><td colspan="2"><label class="weapon-count">第${index + 1}次申领 UP六星数<input class="shipment-up" type="number" min="0" max="10" value="${esc(item.up ?? 0)}"></label><label class="weapon-count">非UP六星数<input class="shipment-off" type="number" min="0" max="10" value="${esc(item.off ?? 0)}"></label></td><td><button class="remove-shipment" type="button" aria-label="删除第${index + 1}条申领">删除</button></td>`;
      body.appendChild(row); continue;
    }
    const options = choices.map((character) => `<option value="${esc(character.id)}"${character.id === item.character_id ? " selected" : ""}>${esc(character.name || character.id)}</option>`).join("");
    const choiceLabel = isGrouped() ? "分类" : "角色";
    const pullLabel = isGrouped() ? "本期第几抽" : "第几次普通抽";
    row.innerHTML = `<td>${index + 1}</td><td><select class="shipment-character" aria-label="第${index + 1}条出货${choiceLabel}"><option value="">选择${choiceLabel}</option>${options}</select></td><td><input class="shipment-pull" type="number" min="1" max="${isGrouped() ? 2000 : 10000}" step="1" inputmode="numeric" aria-label="第${index + 1}条出货是${pullLabel}" value="${esc(item.pull)}"></td><td><button class="remove-shipment" type="button" aria-label="删除第${index + 1}条出货">删除</button></td>`;
    body.appendChild(row);
  }
  $("addShipment").disabled = isWeapon() && state.shipments.length >= Number($("totalPulls").value || 0);
}

function readShipments() {
  return [...document.querySelectorAll("#shipments tr")].map((row) => isWeapon()
    ? { up: row.querySelector(".shipment-up").value, off: row.querySelector(".shipment-off").value }
    : { character_id: row.querySelector(".shipment-character").value, pull: row.querySelector(".shipment-pull").value });
}

function scopeKey(banner) {
  if (banner.type === "standard") return "standard";
  return banner.type === "reconstruction" ? `reconstruction:${banner.family_id}` : `chartered:${banner.id}`;
}

function resetForBanner(banner, preserveWeights = true) {
  const template = state.catalog.templates[banner.id];
  if (!template) throw new Error("该卡池没有可用的分析模板。");
  if (preserveWeights) rememberWeights();
  state.data = JSON.parse(JSON.stringify(template));
  const initialWeights = state.data.weights || {};
  for (const character of characterChoices(banner)) {
    const key = `${state.game}:${character.id}`;
    if (state.weightDraft[key] !== undefined) initialWeights[character.id] = state.weightDraft[key];
    else if (character.id !== "__six_star__") state.weightDraft[key] = initialWeights[character.id] ?? (isUpCharacter(banner, character.id) ? "5" : "1");
  }
  if (banner.type !== "standard") state.data.weights = initialWeights;
  state.editor = true;
  invalidateResult();
  state.shipments = [];
  $("totalPulls").value = "0";
  $("initialPity").value = "0";
  $("guarantee").value = "true";
  $("guaranteeWrap").hidden = isGrouped() || banner.type === "standard";
  $("pityWrap").hidden = isGrouped() && banner.max_pity === 0;
  $("weaponPityWrap").hidden = !isWeapon();
  $("weaponGuaranteeWrap").hidden = !isWeapon();
  $("initialPity").max = String(banner.max_pity ?? 79);
  $("initialPity").disabled = banner.pity_scope === "this_limited_banner";
  $("totalPulls").max = isWeapon() ? "500" : isGrouped() ? "2000" : "10000";
  $("initialPityLabel").textContent = isWeapon() ? "进入本期前连续未出六星十连数" : isGrouped() ? "进入本期前的六星垫抽" : "进入本次前的六星垫抽";
  $("weaponInitialUp").value = isWeapon() ? "0" : $("weaponInitialUp").value;
  $("weaponGuaranteeUsed").value = "false";
  $("totalPullsLabel").textContent = isWeapon() ? "本期申领次数" : isGrouped() ? "本期总抽数" : "本次普通抽数";
  $("shipmentCategoryLabel").textContent = isWeapon() ? "批次出货" : isGrouped() ? "出货分类" : "角色名";
  $("shipmentPullLabel").textContent = isWeapon() ? "UP／非UP六星数" : isGrouped() ? "本期第几抽" : "第几次普通抽";
  $("weightsTitle").textContent = isGrouped() && banner.up_ids?.length > 1 ? "UP①／UP②／非UP独立权重" : isGrouped() ? "UP／非UP权重" : "角色权重";
  $("inputNote").textContent = banner.note || "出货表只填写普通寻访的累计第几抽；加急不占普通抽数、不改变普通保底，不填进这张表。抽数从本次记录起点连续累计，不是每次出货之间的间隔。";
  $("editorStatus").textContent = `${poolLabels[banner.type] || "机制模板"} · ${banner.name}`;
  $("editorStatus").className = "editor-status";
  $("context").textContent = banner.name;
  renderShipments();
  drawWeights();
  refreshJSON();
}

function setBannerOptions(preferredId, preserveWeights = true) {
  const type = $("poolType").value;
  const banners = state.catalog.banners.filter((banner) => banner.type === type);
  $("banner").innerHTML = banners.map((banner) => `<option value="${esc(banner.id)}">${esc(banner.name)}</option>`).join("");
  const selected = banners.find((banner) => banner.id === preferredId) || banners[0];
  if (!selected) {
    $("editorStatus").textContent = "目录里还没有此类型的可分析卡池。";
    $("shipments").replaceChildren();
    return;
  }
  $("banner").value = selected.id;
  resetForBanner(selected, preserveWeights);
}

function refreshJSON() {
  if (state.data) $("json").value = JSON.stringify(state.data, null, 2);
}

function singleNormalSegment(data) {
  return (data?.plan || []).length === 1
    && data.plan[0].source === "normal"
    && data.observed?.mode === "full"
    && (data.observed.segments || []).length === 1;
}

function setEditorFromInput(data) {
  if (isGrouped(data)) {
    const banner = state.catalog.banners.find((item) => item.id === data.profile_id || item.profile_id === data.profile_id);
    if (!banner) return false;
    $("poolType").value = banner.type;
    setBannerOptions(banner.id, false);
    state.data = JSON.parse(JSON.stringify(data));
    for (const [id, value] of Object.entries(data.weights || {})) state.weightDraft[`${state.game}:${id}`] = value;
    state.editor = true;
    $("totalPulls").value = data.draws;
    $("initialPity").value = isWeapon() ? data.initial.no_six_batches : data.initial.pity;
    if (isWeapon()) {
      $("weaponInitialUp").value = data.initial.no_up_batches;
      $("weaponGuaranteeUsed").value = String(data.initial.up_guarantee_used);
    }
    state.shipments = isWeapon()
      ? (data.observed.records || []).map((item) => ({ up: String(item.up), off: String(item.off) }))
      : (data.observed.records || []).map((item) => ({ pull: String(item.pull), character_id: item.category }));
    renderShipments(); drawWeights(); refreshJSON();
    return true;
  }
  if (!singleNormalSegment(data)) return false;
  const segment = data.plan[0];
  const banner = data.banners.find((item) => item.id === segment.banner_id);
  if (!banner || !state.catalog.templates[banner.id]) return false;
  $("poolType").value = banner.type;
  setBannerOptions(banner.id, false);
  state.data = JSON.parse(JSON.stringify(data));
  for (const [id, value] of Object.entries(data.weights || {})) state.weightDraft[`${state.game}:${id}`] = value;
  state.editor = true;
  $("totalPulls").value = segment.count;
  $("initialPity").value = data.initial.pity[banner.type];
  $("guaranteeWrap").hidden = banner.type === "standard";
  if (banner.type !== "standard") $("guarantee").value = String(data.initial.scopes[scopeKey(banner)].guarantee_pending);
  state.shipments = (data.observed.segments[0].six_stars || []).map((record) => ({
    pull: String(record.pull), character_id: record.character_id,
  }));
  $("editorStatus").textContent = `${poolLabels[banner.type]} · ${banner.name}`;
  $("editorStatus").className = "editor-status";
  $("context").textContent = banner.name;
  renderShipments();
  drawWeights();
  refreshJSON();
  return true;
}

async function load(data, editable = false) {
  if (!data || typeof data !== "object" || Array.isArray(data)) throw new Error("输入需为JSON对象。");
  const game = data.game_id || "endfield";
  if (!["endfield", "blue_archive", "arknights"].includes(game)) throw new Error("未知游戏。");
  if (game !== state.game) {
    rememberWeights();
    state.game = game;
    $("game").value = game;
    state.data = null;
    state.editor = false;
    invalidateResult();
    await updateCatalog();
    if (state.game !== game) return;
  }
  if (isGrouped(data) && !state.catalog.templates[data.profile_id]) throw new Error("找不到输入指定的机制模板。");
  state.data = JSON.parse(JSON.stringify(data));
  invalidateResult();
  state.weightDraft = {};
  state.editor = editable && setEditorFromInput(state.data);
  if (!state.editor) {
    state.shipments = [];
    renderShipments();
    const segmentCount = state.data.plan?.length || 0;
    $("editorStatus").textContent = `正在查看示例／JSON：${segmentCount} 个抽取阶段。切换上方卡池后，可用表格录入单池普通寻访记录。`;
    $("editorStatus").className = "editor-status subdued";
    $("context").textContent = (state.data.banners || []).map((item) => item.name).join(" → ") || "查看 JSON 数据";
    drawWeights();
    refreshJSON();
  }
  $("results").hidden = true;
  $("empty").hidden = false;
}

function syncForm() {
  if (!state.editor) {
    rememberWeights();
    refreshJSON();
    return;
  }
  const banner = currentBanner();
  if (!banner) throw new Error("请先选择目录中的卡池。");
  rememberWeights();
  const totalPulls = Number($("totalPulls").value);
  const initialPity = Number($("initialPity").value);
  const maximum = isWeapon() ? 500 : isGrouped() ? 2000 : 10000;
  const maxPity = banner.max_pity ?? 79;
  if (!Number.isInteger(totalPulls) || totalPulls < 0 || totalPulls > maximum) throw new Error(`抽数应填写0至${maximum}之间的整数。`);
  if (!Number.isInteger(initialPity) || initialPity < 0 || initialPity > maxPity) throw new Error(`初始垫抽应为0至${maxPity}之间的整数。`);
  const entries = readShipments();
  if (isWeapon()) {
    if (entries.length > totalPulls) throw new Error("出货批次数不能超过本期申领次数。");
    const data = JSON.parse(JSON.stringify(state.catalog.templates[banner.id]));
    data.draws = totalPulls; data.initial.no_six_batches = initialPity; data.initial.no_up_batches = Number($("weaponInitialUp").value);
    data.initial.up_guarantee_used = $("weaponGuaranteeUsed").value === "true";
    if (!Number.isInteger(data.initial.no_up_batches) || data.initial.no_up_batches < 0 || data.initial.no_up_batches > 7) throw new Error("进入本期前连续未出UP十连数应为0至7的整数。");
    data.observed.records = entries.map((entry, index) => {
      const up = Number(entry.up), off = Number(entry.off);
      if (!Number.isInteger(up) || !Number.isInteger(off) || up < 0 || off < 0 || up + off > 10) throw new Error(`第${index + 1}次申领的六星数不合法。`);
      return { batch: index + 1, up, off };
    });
    for (const category of Object.keys(data.weights)) data.weights[category] = state.weightDraft[`${state.game}:${category}`] ?? data.weights[category];
    state.data = data; drawWeights(); refreshJSON(); return;
  }
  const records = [];
  for (const [index, entry] of entries.entries()) {
    if (!entry.character_id || entry.pull === "") throw new Error(`请补完第${index + 1}条出货，或删除这一行。`);
    const pull = Number(entry.pull);
    if (!Number.isInteger(pull) || pull < 1 || pull > totalPulls) throw new Error(`第${index + 1}条出货抽数必须在1至${isGrouped() ? "本期总抽数" : "本次普通抽数"}(${totalPulls})之间。`);
    records.push({ pull, character_id: entry.character_id });
  }
  records.sort((a, b) => a.pull - b.pull);
  for (let index = 1; index < records.length; index += 1) {
    if (records[index - 1].pull === records[index].pull) throw new Error(`第${records[index].pull}抽有重复出货记录。`);
  }
  const choices = new Set(characterChoices(banner).map((item) => item.id));
  if (records.some((record) => !choices.has(record.character_id))) throw new Error("出货角色不属于所选卡池，请检查角色选项。");

  const data = JSON.parse(JSON.stringify(state.catalog.templates[banner.id]));
  if (isGrouped(data)) {
    data.draws = totalPulls;
    data.initial.pity = initialPity;
    data.observed.records = records.map((record) => ({ pull: record.pull, category: record.character_id }));
    for (const category of Object.keys(data.weights)) data.weights[category] = state.weightDraft[`${state.game}:${category}`] ?? data.weights[category];
    state.data = data;
    drawWeights(); refreshJSON();
    return;
  }
  data.plan[0].count = totalPulls;
  data.initial.pity[banner.type] = initialPity;
  if (banner.type !== "standard") data.initial.scopes[scopeKey(banner)].guarantee_pending = $("guarantee").value === "true";
  data.observed.mode = "full";
  data.observed.segments = [{ six_stars: records }];
  if (banner.type === "standard") {
    delete data.weights;
  } else {
    data.weights ||= {};
    for (const character of characterChoices(banner)) {
      data.weights[character.id] = state.weightDraft[`${state.game}:${character.id}`] ?? "1";
    }
  }
  state.data = data;
  drawWeights();
  refreshJSON();
}

function compactNumber(value, digits = 3) {
  if (!Number.isFinite(value)) return "—";
  return Number(value.toFixed(digits)).toString();
}

function chart(name) {
  const metric = state.result.metrics[name];
  const points = metric.distribution.points || [];
  const svg = $("chart");
  const width = 900;
  const height = 320;
  const left = 60;
  const right = 24;
  const top = 28;
  const bottom = 52;
  const innerWidth = width - left - right;
  const innerHeight = height - top - bottom;
  const unit = parseNumber(metric.unit);
  const meanIndex = points.reduce((sum, [score, probability]) => sum + score * probability, 0);
  const varianceIndex = points.reduce((sum, [score, probability]) => sum + ((score - meanIndex) ** 2) * probability, 0);
  const mean = meanIndex * unit;
  const deviation = Math.sqrt(Math.max(0, varianceIndex)) * Math.abs(unit);
  const actual = parseNumber(metric.actual);
  const low = Math.min(0, mean - 4 * deviation, actual - Math.max(deviation * 0.12, 0.15));
  const high = Math.max(1, mean + 4 * deviation, actual + Math.max(deviation * 0.12, 0.15));
  const span = Math.max(high - low, 1);
  const x = (value) => left + ((value - low) / span) * innerWidth;
  const density = (value) => deviation > 0 ? Math.exp(-0.5 * ((value - mean) / deviation) ** 2) : 0;
  let html = `<title>${esc(metricName(name))}正态参考曲线</title><desc>橙色竖线为本次结果；百分位由实际离散概率计算。</desc>`;
  for (let tick = 0; tick <= 4; tick += 1) {
    const y = top + innerHeight * tick / 4;
    html += `<line x1="${left}" y1="${y}" x2="${width - right}" y2="${y}" stroke="#e6eef0"/><text x="${left - 12}" y="${y + 4}" text-anchor="end" fill="#789097" font-size="11">${compactNumber(1 - tick / 4, 2)}</text>`;
  }
  html += `<line x1="${left}" y1="${top + innerHeight}" x2="${width - right}" y2="${top + innerHeight}" stroke="#c8dadd"/><line x1="${left}" y1="${top}" x2="${left}" y2="${top + innerHeight}" stroke="#c8dadd"/>`;

  if (deviation > 0 && points.length > 1) {
    const densityMaximum = density(mean);
    let path = "";
    for (let index = 0; index <= 200; index += 1) {
      const score = low + span * index / 200;
      const px = x(score);
      const py = top + innerHeight - (density(score) / densityMaximum) * innerHeight;
      path += `${index === 0 ? "M" : "L"}${px.toFixed(2)},${py.toFixed(2)} `;
    }
    html += `<path d="${path.trim()}" fill="none" stroke="#159e96" stroke-width="4" stroke-linecap="round"/>`;
    html += `<text x="${left + 9}" y="${top + 17}" fill="#137f78" font-size="12">正态参考曲线（μ=${esc(compactNumber(mean, 2))}，σ=${esc(compactNumber(deviation, 2))}）</text>`;
  } else {
    const px = x(mean);
    html += `<line x1="${px}" y1="${top + innerHeight}" x2="${px}" y2="${top + 12}" stroke="#159e96" stroke-width="3"/><text x="${left + 9}" y="${top + 17}" fill="#137f78" font-size="12">${points.length <= 1 ? "结果无可区分波动" : "正态参考曲线"}</text>`;
  }

  for (let tick = 0; tick <= 4; tick += 1) {
    const value = low + span * tick / 4;
    html += `<text x="${x(value)}" y="${height - 23}" text-anchor="middle" fill="#66808a" font-size="11">${esc(compactNumber(value, 2))}</text>`;
  }
  const markerX = x(actual);
  const markerLabelX = Math.min(width - right - 6, Math.max(left + 6, markerX + 9));
  const markerAnchor = markerX > width - right - 210 ? "end" : "start";
  const markerTextX = markerAnchor === "end" ? Math.min(width - right - 6, markerX - 9) : markerLabelX;
  html += `<line x1="${markerX}" y1="${top}" x2="${markerX}" y2="${top + innerHeight}" stroke="#ee7650" stroke-width="3"/><text x="${markerTextX}" y="${top + 37}" text-anchor="${markerAnchor}" fill="#c85435" font-size="12">你的结果：${esc(compactNumber(actual, 4))}</text><text x="${markerTextX}" y="${top + 55}" text-anchor="${markerAnchor}" fill="#c85435" font-size="12">中间秩百分位：${(metric.rank.midrank * 100).toFixed(3)}%</text>`;
  svg.innerHTML = html;
  $("chartTitle").textContent = `${metricName(name)} · 正态参考图`;
  $("chartCaption").textContent = `曲线按本次${state.result.computation?.sampling_used ? "模拟分布" : "精确分布"}的均值与标准差绘制，仅作直观参考；橙色百分位来自离散结果的中间秩计算，不由正态曲线估算。横轴为所选指标，纵轴为相对曲线高度。`;
}

function show(result) {
  state.result = result;
  const primary = result.metrics[result.primary_metric];
  const rank = primary.rank;
  $("empty").hidden = true;
  $("results").hidden = false;
  $("percentile").textContent = `${(rank.midrank * 100).toFixed(3)}%`;
  $("summary").textContent = `前 ${(rank.top_midrank * 100).toFixed(3)}% · 严格差于 ${(rank.lower * 100).toFixed(3)}% · 同分 ${(rank.tied * 100).toFixed(3)}% · 严格好于 ${(rank.higher * 100).toFixed(3)}%`;
  $("cards").replaceChildren();
  $("metric").replaceChildren();
  for (const [name, metric] of Object.entries(result.metrics)) {
    const card = document.createElement("div");
    card.className = "card";
    card.innerHTML = `<div class="label">${esc(metricName(name))}</div><div class="value">${esc(metric.actual)}</div><div class="detail">期望 ${Number(metric.expected).toFixed(4)} · 百分位 ${(metric.rank.midrank * 100).toFixed(3)}%</div>`;
    $("cards").appendChild(card);
    const option = document.createElement("option");
    option.value = name;
    option.textContent = metricName(name);
    $("metric").appendChild(option);
  }
  $("metric").value = result.primary_metric;
  $("report").textContent = result.markdown;
  chart(result.primary_metric);
}

async function run() {
  const version = state.requestVersion;
  const inputVersion = state.inputVersion;
  const button = $("run");
  try {
    syncForm();
    const payload = { input: state.data, method: $("method").value };
    if (payload.method === "simulate") {
      payload.samples = Number($("samples").value) || 50000;
      const seed = $("seed").value.trim();
      if (seed) payload.seed = Number(seed);
    }
    button.disabled = true;
    button.textContent = "计算中…";
    const result = await api("/api/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (version !== state.requestVersion || inputVersion !== state.inputVersion) return;
    show(result);
    location.hash = "result";
  } catch (error) { if (version === state.requestVersion && inputVersion === state.inputVersion) fail(error.message); }
  finally { button.disabled = false; button.textContent = "运行分析"; }
}

function download(name, content, type) {
  const anchor = document.createElement("a");
  anchor.href = URL.createObjectURL(new Blob([content], { type }));
  anchor.download = name;
  anchor.click();
  URL.revokeObjectURL(anchor.href);
}

async function updateCatalog() {
  const game = state.game;
  const version = ++state.requestVersion;
  const preferredId = $("banner").value;
  const preferredType = $("poolType").value;
  const response = await api(`/api/catalog?game=${encodeURIComponent(game)}&refresh=${Date.now()}`);
  if (version !== state.requestVersion) return;
  state.catalog = response;
  $("catalog").textContent = `目录 ${response.id} · ${response.banners.length} 个可选卡池 · 目录来源：${response.source === "user_confirmed" ? "已归档数据" : response.source}`;
  configurePoolTypes();
  if ([...$("poolType").options].some((option) => option.value === preferredType)) $("poolType").value = preferredType;
  setBannerOptions(preferredId);
  return response;
}

function configurePoolTypes() {
  const grouped = state.game !== "endfield";
  if (grouped) {
    // Historical entries share their profile id with the reusable mechanism
    // template. Keep one option per mechanism and show the individual period
    // in the adjacent banner selector.
    const seen = new Set();
    const types = state.catalog.banners.filter((banner) => {
      if (seen.has(banner.type)) return false;
      seen.add(banner.type);
      return true;
    });
    $("poolType").innerHTML = types.map((banner) =>
      `<option value="${esc(banner.type)}">${esc(poolLabels[banner.type] || banner.name)}</option>`).join("");
  } else {
    $("poolType").innerHTML = '<option value="chartered">特许寻访（限定池）</option><option value="reconstruction">重构寻访（复刻池）</option><option value="standard">常驻寻访</option><option value="weapon">武器池（武库申领）</option>';
  }
  $("poolTypeLabel").textContent = grouped ? "卡池机制" : "寻访类型";
  $("exampleControls").hidden = grouped;
  $("heroLoad").hidden = grouped;
  $("gameContext").textContent = $("game").selectedOptions[0]?.textContent || "终末地";
  $("heroDescription").textContent = grouped ? "记录UP与非UP出货，按本期卡池的真实概率和保底，比较同条件下的运气百分位。" : "使用真实六星概率、保底与加急隔离，看看你的结果在同条件玩家中的位置。";
}

async function init() {
  try {
    const [health, examples, catalog] = await Promise.all([
      api("/api/health"), api("/api/examples"), api("/api/catalog"),
    ]);
    state.examples = examples;
    state.catalog = catalog;
    $("health").textContent = `● 本地引擎已连接 · ${health.version}`;
    $("catalog").textContent = `目录 ${catalog.id} · ${catalog.banners.length} 个可选卡池 · 目录来源：${catalog.source === "user_confirmed" ? "已归档数据" : catalog.source}`;
    $("example").innerHTML = examples.map((example, index) => `<option value="${index}">${esc(example.name)}</option>`).join("");
    configurePoolTypes();
    setBannerOptions();
  } catch (error) { fail(error.message); }
}

$("game").addEventListener("change", async () => {
  rememberWeights();
  state.game = $("game").value;
  state.data = null;
  state.editor = false;
  invalidateResult();
  $("run").disabled = true;
  try { await updateCatalog(); }
  catch (error) { fail(error.message); }
  finally { $("run").disabled = false; }
});

$("poolType").addEventListener("change", () => {
  try { setBannerOptions(); } catch (error) { fail(error.message); }
});
$("banner").addEventListener("change", () => {
  const banner = currentBanner();
  if (banner) {
    try { resetForBanner(banner); } catch (error) { fail(error.message); }
  }
});
$("refreshCatalog").addEventListener("click", async () => {
  try { await updateCatalog(); } catch (error) { fail(error.message); }
});
$("addShipment").addEventListener("click", () => {
  if (!state.editor) return fail("示例数据目前以原始JSON方式查看；切换上方寻访类型可开始表格录入。");
  state.shipments = readShipments();
  if (isWeapon()) {
    if (state.shipments.length >= Number($("totalPulls").value || 0)) return fail("先填写本期申领次数，出货批次数不能超过申领总批数。");
    state.shipments.push({ up: "0", off: "0" });
  } else state.shipments.push({ character_id: "", pull: "" });
  renderShipments();
  invalidateResult();
});
$("shipments").addEventListener("input", (event) => {
  const row = event.target.closest("tr");
  if (!row) return;
  const index = [...row.parentElement.children].indexOf(row);
  state.shipments[index] = isWeapon()
    ? { up: row.querySelector(".shipment-up").value, off: row.querySelector(".shipment-off").value }
    : { character_id: row.querySelector(".shipment-character").value, pull: row.querySelector(".shipment-pull").value };
  invalidateResult();
});
$("shipments").addEventListener("change", (event) => {
  if (!event.target.matches(".shipment-character") && !event.target.matches(".shipment-up") && !event.target.matches(".shipment-off")) return;
  const row = event.target.closest("tr");
  const index = [...row.parentElement.children].indexOf(row);
  state.shipments[index] = isWeapon()
    ? { up: row.querySelector(".shipment-up").value, off: row.querySelector(".shipment-off").value }
    : { character_id: row.querySelector(".shipment-character").value, pull: row.querySelector(".shipment-pull").value };
  invalidateResult();
});
$("shipments").addEventListener("click", (event) => {
  if (!event.target.matches(".remove-shipment")) return;
  state.shipments = readShipments();
  state.shipments.splice([...event.target.closest("tr").parentElement.children].indexOf(event.target.closest("tr")), 1);
  renderShipments();
  invalidateResult();
});
$("weightRows").addEventListener("input", () => { rememberWeights(); invalidateResult(); });
for (const id of ["totalPulls", "initialPity", "weaponInitialUp", "weaponGuaranteeUsed", "guarantee"]) {
  $(id).addEventListener("input", invalidateResult);
  $(id).addEventListener("change", invalidateResult);
}
$("totalPulls").addEventListener("input", () => { if (isWeapon()) renderShipments(); });
$("load").addEventListener("click", async () => {
  const example = state.examples[Number($("example").value)];
  try { if (example) await load(example.input); } catch (error) { fail(error.message); }
});
$("heroLoad").addEventListener("click", async () => {
  try { if (state.examples[0]) await load(state.examples[0].input); } catch (error) { fail(error.message); }
  location.hash = "record";
});
$("run").addEventListener("click", run);
$("apply").addEventListener("click", async () => {
  try { await load(JSON.parse($("json").value), true); } catch (error) { fail(`JSON格式错误：${error.message}`); }
});
$("downloadInput").addEventListener("click", () => {
  try { syncForm(); download(`${state.game}-input.json`, JSON.stringify(state.data, null, 2), "application/json"); }
  catch (error) { fail(error.message); }
});
$("downloadReport").addEventListener("click", () => {
  if (state.result) download(`${state.result.game_id || "endfield"}-report.md`, state.result.markdown, "text/markdown");
});
$("metric").addEventListener("change", () => { if (state.result) chart($("metric").value); });
document.querySelectorAll("#presets button").forEach((button) => button.addEventListener("click", () => {
  for (const input of document.querySelectorAll(".weight")) {
    const row = input.closest("tr");
    input.value = row?.dataset.up === "true" ? button.dataset.up : button.dataset.off;
    state.weightDraft[`${state.game}:${input.dataset.id}`] = input.value;
  }
  invalidateResult();
}));

init();
