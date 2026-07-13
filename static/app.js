/* 配管材料 在庫管理アプリ フロントエンド (Vanilla JS + Bootstrap 5) */

const $app = document.getElementById("app");
const $modalRoot = document.getElementById("modalRoot");

const state = {
  items: [],
  locations: [],
  masters: { pipe_type: [], fitting_shape: [], diameter: [] },
  filters: { category: "", location_id: "", q: "", low_stock: false },
  photoAiAvailable: false,
};

// ---------------- API helpers ----------------
async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: opts.body && !(opts.body instanceof FormData) ? { "Content-Type": "application/json" } : undefined,
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || "エラーが発生しました");
  return data;
}
const apiGet = (p) => api(p);
const apiPost = (p, body) => api(p, { method: "POST", body: JSON.stringify(body) });
const apiPut = (p, body) => api(p, { method: "PUT", body: JSON.stringify(body) });
const apiDel = (p) => api(p, { method: "DELETE" });

function toast(msg, isError = false) {
  const el = document.createElement("div");
  el.className = `toast align-items-center text-bg-${isError ? "danger" : "success"} border-0 position-fixed`;
  el.style.cssText = "bottom:90px;left:50%;transform:translateX(-50%);z-index:2000;min-width:240px;";
  el.innerHTML = `<div class="d-flex"><div class="toast-body">${msg}</div></div>`;
  document.body.appendChild(el);
  const t = new bootstrap.Toast(el, { delay: 2200 });
  t.show();
  el.addEventListener("hidden.bs.toast", () => el.remove());
}

function getOperator() {
  return localStorage.getItem("pipeInv_operator") || "";
}
function setOperator(name) {
  if (name) localStorage.setItem("pipeInv_operator", name);
}

// ---------------- 初期ロード ----------------
async function loadAll() {
  const [locations, pipeTypes, fittingShapes, diameters, health] = await Promise.all([
    apiGet("/api/locations"),
    apiGet("/api/master/pipe_type"),
    apiGet("/api/master/fitting_shape"),
    apiGet("/api/master/diameter"),
    apiGet("/api/health"),
  ]);
  state.locations = locations;
  state.masters.pipe_type = pipeTypes.map((o) => o.value);
  state.masters.fitting_shape = fittingShapes.map((o) => o.value);
  state.masters.diameter = diameters.map((o) => o.value);
  state.photoAiAvailable = health.photo_ai_available;
  await loadItems();
}

async function loadItems() {
  const params = new URLSearchParams();
  if (state.filters.category) params.set("category", state.filters.category);
  if (state.filters.location_id) params.set("location_id", state.filters.location_id);
  if (state.filters.q) params.set("q", state.filters.q);
  if (state.filters.low_stock) params.set("low_stock", "1");
  state.items = await apiGet("/api/items?" + params.toString());
  renderMain();
}

// ---------------- メイン画面 ----------------
function renderMain() {
  const catBtn = (val, label) => `
    <button class="btn btn-sm ${state.filters.category === val ? "btn-primary" : "btn-outline-primary"}"
      data-action="filter-category" data-val="${val}">${label}</button>`;

  const locOptions = state.locations
    .map((l) => `<option value="${l.id}" ${String(state.filters.location_id) === String(l.id) ? "selected" : ""}>${esc(l.name)}</option>`)
    .join("");

  const pipes = state.items.filter((i) => i.category === "pipe");
  const fittings = state.items.filter((i) => i.category === "fitting");

  const listHtml = (arr) =>
    arr.length
      ? arr.map(itemCardHtml).join("")
      : `<div class="empty-state">該当する在庫がありません</div>`;

  $app.innerHTML = `
    <div class="filter-bar">
      <div class="d-flex gap-2 category-toggle mb-2">
        ${catBtn("", "すべて")}${catBtn("pipe", "パイプ(直管)")}${catBtn("fitting", "継手")}
      </div>
      <div class="row g-2">
        <div class="col-7">
          <input type="search" class="form-control" id="searchBox" placeholder="🔍 管種・口径・メモで検索"
            value="${esc(state.filters.q)}">
        </div>
        <div class="col-5">
          <select class="form-select" id="locFilter">
            <option value="">場所: すべて</option>
            ${locOptions}
          </select>
        </div>
      </div>
      <div class="form-check mt-2">
        <input class="form-check-input" type="checkbox" id="lowStockOnly" ${state.filters.low_stock ? "checked" : ""}>
        <label class="form-check-label small" for="lowStockOnly">在庫が発注目安以下の品目のみ表示</label>
      </div>
    </div>

    ${!state.filters.category || state.filters.category === "pipe" ? `<div class="section-title">パイプ（直管）</div>${listHtml(pipes)}` : ""}
    ${!state.filters.category || state.filters.category === "fitting" ? `<div class="section-title">継手</div>${listHtml(fittings)}` : ""}
  `;

  document.getElementById("searchBox").addEventListener("input", debounce((e) => {
    state.filters.q = e.target.value;
    loadItems();
  }, 350));
  document.getElementById("locFilter").addEventListener("change", (e) => {
    state.filters.location_id = e.target.value;
    loadItems();
  });
  document.getElementById("lowStockOnly").addEventListener("change", (e) => {
    state.filters.low_stock = e.target.checked;
    loadItems();
  });
}

function itemCardHtml(item) {
  const locBadge = item.location_name ? `<span class="badge badge-loc">${esc(item.location_name)}</span>` : `<span class="badge bg-light text-muted">場所未設定</span>`;
  const stockClass = item.low_stock ? "stock-low" : "";
  return `
    <div class="item-card" data-id="${item.id}">
      <div class="item-info" data-action="open-detail" data-id="${item.id}">
        <div class="item-name">${esc(item.display_name)}</div>
        <div class="item-meta">${locBadge} ${item.note ? "・" + esc(item.note) : ""}</div>
      </div>
      <div class="stock-badge ${stockClass}">${item.stock}<div class="item-meta">${esc(item.unit)}</div></div>
      <div class="actions">
        <button class="btn btn-outline-danger" data-action="quick-use" data-id="${item.id}" title="使用">－</button>
        <button class="btn btn-outline-success" data-action="quick-add" data-id="${item.id}" title="追加">＋</button>
      </div>
    </div>`;
}

function esc(s) {
  if (s === null || s === undefined) return "";
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function debounce(fn, ms) {
  let t;
  return (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), ms);
  };
}

// ---------------- クリック委譲 ----------------
document.addEventListener("click", (e) => {
  const t = e.target.closest("[data-action]");
  if (!t) return;
  const action = t.dataset.action;
  const id = t.dataset.id ? parseInt(t.dataset.id) : null;

  if (action === "filter-category") {
    state.filters.category = t.dataset.val;
    loadItems();
  } else if (action === "quick-use") {
    openTxModal(findItem(id), "use");
  } else if (action === "quick-add") {
    openTxModal(findItem(id), "add");
  } else if (action === "open-detail") {
    openItemDetail(findItem(id));
  }
});

function findItem(id) {
  return state.items.find((i) => i.id === id);
}

document.getElementById("navHome").addEventListener("click", () => loadItems());
document.getElementById("btnLocations").addEventListener("click", openLocationsModal);
document.getElementById("fabAdd").addEventListener("click", openFabChoiceModal);

// ---------------- 数量変更モーダル(使用/追加) ----------------
let txModalInstance = null;

function openTxModal(item, type) {
  if (!item) return;
  $modalRoot.innerHTML = `
    <div class="modal fade" id="txModal" tabindex="-1">
      <div class="modal-dialog modal-dialog-centered">
        <div class="modal-content">
          <div class="modal-header">
            <h5 class="modal-title">在庫を変更</h5>
            <button type="button" class="btn-close" data-bs-dismiss="modal"></button>
          </div>
          <div class="modal-body">
            <div class="fw-bold mb-3">${esc(item.display_name)}　<span class="text-muted">(現在庫: ${item.stock}${esc(item.unit)})</span></div>
            <div class="btn-group w-100 mb-3">
              <button type="button" class="btn ${type === "use" ? "btn-danger" : "btn-outline-danger"}" id="txTypeUse">使用（持ち出し）</button>
              <button type="button" class="btn ${type === "add" ? "btn-success" : "btn-outline-success"}" id="txTypeAdd">追加（購入）</button>
            </div>
            <div class="mb-3">
              <label class="form-label">数量</label>
              <div class="input-group input-group-lg">
                <button class="btn btn-outline-secondary" type="button" id="qtyMinus">－</button>
                <input type="number" class="form-control text-center" id="txQuantity" value="1" min="1">
                <button class="btn btn-outline-secondary" type="button" id="qtyPlus">＋</button>
              </div>
            </div>
            <div class="mb-3">
              <label class="form-label">担当者名</label>
              <input type="text" class="form-control" id="txOperator" value="${esc(getOperator())}" placeholder="例: 山田">
            </div>
            <div class="mb-2">
              <label class="form-label">メモ（任意）</label>
              <input type="text" class="form-control" id="txNote" placeholder="現場名など">
            </div>
            <div id="txError" class="text-danger small"></div>
          </div>
          <div class="modal-footer">
            <button class="btn btn-primary w-100" id="txSubmit">確定</button>
          </div>
        </div>
      </div>
    </div>`;

  let currentType = type;
  const $use = document.getElementById("txTypeUse");
  const $add = document.getElementById("txTypeAdd");
  const setType = (tp) => {
    currentType = tp;
    $use.className = "btn " + (tp === "use" ? "btn-danger" : "btn-outline-danger");
    $add.className = "btn " + (tp === "add" ? "btn-success" : "btn-outline-success");
  };
  $use.addEventListener("click", () => setType("use"));
  $add.addEventListener("click", () => setType("add"));

  const $qty = document.getElementById("txQuantity");
  document.getElementById("qtyMinus").addEventListener("click", () => {
    $qty.value = Math.max(1, parseInt($qty.value || "1") - 1);
  });
  document.getElementById("qtyPlus").addEventListener("click", () => {
    $qty.value = parseInt($qty.value || "1") + 1;
  });

  document.getElementById("txSubmit").addEventListener("click", async () => {
    const quantity = parseInt($qty.value);
    const operator = document.getElementById("txOperator").value.trim();
    const note = document.getElementById("txNote").value.trim();
    const $err = document.getElementById("txError");
    $err.textContent = "";
    try {
      setOperator(operator);
      await apiPost(`/api/items/${item.id}/transactions`, { type: currentType, quantity, operator, note });
      txModalInstance.hide();
      toast(`${currentType === "use" ? "使用" : "追加"}を記録しました`);
      await loadItems();
    } catch (e) {
      $err.textContent = e.message;
    }
  });

  txModalInstance = new bootstrap.Modal(document.getElementById("txModal"));
  txModalInstance.show();
}

// ---------------- 品目詳細（履歴・編集） ----------------
async function openItemDetail(item) {
  if (!item) return;
  const detail = await apiGet(`/api/items/${item.id}`);
  const locOptions = state.locations
    .map((l) => `<option value="${l.id}" ${detail.location_id === l.id ? "selected" : ""}>${esc(l.name)}</option>`)
    .join("");
  const txRows = (detail.recent_transactions || [])
    .map((t) => `<tr>
        <td>${new Date(t.created_at).toLocaleString("ja-JP")}</td>
        <td class="${t.type === "use" ? "text-danger" : "text-success"}">${t.type === "use" ? "使用" : "追加"}</td>
        <td>${t.quantity}</td>
        <td>${esc(t.operator || "")}</td>
        <td>${esc(t.note || "")}</td>
      </tr>`)
    .join("") || `<tr><td colspan="5" class="text-muted text-center">履歴がありません</td></tr>`;

  $modalRoot.innerHTML = `
    <div class="modal fade" id="detailModal" tabindex="-1">
      <div class="modal-dialog modal-dialog-scrollable modal-dialog-centered">
        <div class="modal-content">
          <div class="modal-header">
            <h5 class="modal-title">${esc(detail.display_name)}</h5>
            <button type="button" class="btn-close" data-bs-dismiss="modal"></button>
          </div>
          <div class="modal-body">
            <div class="mb-3">
              <label class="form-label">保管場所</label>
              <select class="form-select" id="editLocation">
                <option value="">未設定</option>
                ${locOptions}
              </select>
            </div>
            <div class="mb-3">
              <label class="form-label">発注目安（この数以下で「在庫少」表示。任意）</label>
              <input type="number" class="form-control" id="editMinStock" value="${detail.min_stock ?? ""}" min="0">
            </div>
            <div class="mb-3">
              <label class="form-label">メモ</label>
              <input type="text" class="form-control" id="editNote" value="${esc(detail.note || "")}">
            </div>
            <button class="btn btn-outline-primary btn-sm mb-3" id="saveDetail">保存</button>
            <button class="btn btn-outline-danger btn-sm mb-3 float-end" id="deleteItem">この品目を削除</button>

            <h6 class="mt-3">使用・追加履歴</h6>
            <div class="table-responsive">
              <table class="table table-sm">
                <thead><tr><th>日時</th><th>区分</th><th>数量</th><th>担当者</th><th>メモ</th></tr></thead>
                <tbody>${txRows}</tbody>
              </table>
            </div>
          </div>
        </div>
      </div>
    </div>`;

  document.getElementById("saveDetail").addEventListener("click", async () => {
    const location_id = document.getElementById("editLocation").value || null;
    const min_stock = document.getElementById("editMinStock").value || null;
    const note = document.getElementById("editNote").value.trim();
    await apiPut(`/api/items/${item.id}`, { location_id, min_stock, note });
    toast("更新しました");
    bootstrap.Modal.getInstance(document.getElementById("detailModal")).hide();
    await loadItems();
  });
  document.getElementById("deleteItem").addEventListener("click", async () => {
    if (!confirm("この品目と履歴を削除します。よろしいですか？")) return;
    await apiDel(`/api/items/${item.id}`);
    bootstrap.Modal.getInstance(document.getElementById("detailModal")).hide();
    toast("削除しました");
    await loadItems();
  });

  new bootstrap.Modal(document.getElementById("detailModal")).show();
}

// ---------------- 場所管理 ----------------
async function openLocationsModal() {
  renderLocationsModal();
}

function renderLocationsModal() {
  const rows = state.locations
    .map((l) => `
      <tr>
        <td>${esc(l.name)}</td>
        <td class="text-muted small">${esc(l.note || "")}</td>
        <td class="text-muted small">${l.item_count}件</td>
        <td class="text-end">
          <button class="btn btn-sm btn-outline-danger" data-action="del-loc" data-id="${l.id}">削除</button>
        </td>
      </tr>`)
    .join("") || `<tr><td colspan="4" class="text-muted text-center">場所が未登録です</td></tr>`;

  $modalRoot.innerHTML = `
    <div class="modal fade" id="locModal" tabindex="-1">
      <div class="modal-dialog modal-dialog-scrollable modal-dialog-centered">
        <div class="modal-content">
          <div class="modal-header">
            <h5 class="modal-title">保管場所の管理</h5>
            <button type="button" class="btn-close" data-bs-dismiss="modal"></button>
          </div>
          <div class="modal-body">
            <div class="input-group mb-3">
              <input type="text" class="form-control" id="newLocName" placeholder="新しい場所名（例: 第2倉庫 棚A）">
              <button class="btn btn-primary" id="addLocBtn">追加</button>
            </div>
            <div id="locError" class="text-danger small mb-2"></div>
            <table class="table table-sm">
              <tbody id="locTableBody">${rows}</tbody>
            </table>
          </div>
        </div>
      </div>
    </div>`;

  document.getElementById("addLocBtn").addEventListener("click", async () => {
    const name = document.getElementById("newLocName").value.trim();
    const $err = document.getElementById("locError");
    $err.textContent = "";
    if (!name) return;
    try {
      await apiPost("/api/locations", { name });
      state.locations = await apiGet("/api/locations");
      renderLocationsModal();
      new bootstrap.Modal(document.getElementById("locModal")).show();
      toast("場所を追加しました");
    } catch (e) {
      $err.textContent = e.message;
    }
  });

  document.getElementById("locTableBody").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-action='del-loc']");
    if (!btn) return;
    try {
      await apiDel(`/api/locations/${btn.dataset.id}`);
      state.locations = await apiGet("/api/locations");
      renderLocationsModal();
      new bootstrap.Modal(document.getElementById("locModal")).show();
      await loadItems();
    } catch (e2) {
      alert(e2.message);
    }
  });

  new bootstrap.Modal(document.getElementById("locModal")).show();
}

// ---------------- FAB: 登録方法選択 ----------------
function openFabChoiceModal() {
  $modalRoot.innerHTML = `
    <div class="modal fade" id="fabModal" tabindex="-1">
      <div class="modal-dialog modal-dialog-centered">
        <div class="modal-content">
          <div class="modal-header">
            <h5 class="modal-title">品目を登録・在庫変更</h5>
            <button type="button" class="btn-close" data-bs-dismiss="modal"></button>
          </div>
          <div class="modal-body d-grid gap-2">
            <button class="btn btn-outline-primary btn-lg" id="fabPhoto">📷 写真から登録・使用/追加</button>
            <button class="btn btn-outline-secondary btn-lg" id="fabManual">✏️ 手入力で新しい品目を登録</button>
          </div>
        </div>
      </div>
    </div>`;
  document.getElementById("fabPhoto").addEventListener("click", () => {
    bootstrap.Modal.getInstance(document.getElementById("fabModal")).hide();
    setTimeout(openPhotoModal, 200);
  });
  document.getElementById("fabManual").addEventListener("click", () => {
    bootstrap.Modal.getInstance(document.getElementById("fabModal")).hide();
    setTimeout(() => openManualForm(), 200);
  });
  new bootstrap.Modal(document.getElementById("fabModal")).show();
}

// ---------------- 手入力フォーム（共通: 手動登録 / 写真確認後の登録） ----------------
function specFormFieldsHtml(prefill = {}) {
  const category = prefill.category || "pipe";
  return `
    <div class="btn-group w-100 mb-3" id="specCategoryGroup">
      <button type="button" class="btn ${category === "pipe" ? "btn-primary" : "btn-outline-primary"}" data-cat="pipe">パイプ（直管）</button>
      <button type="button" class="btn ${category === "fitting" ? "btn-primary" : "btn-outline-primary"}" data-cat="fitting">継手</button>
    </div>
    <div class="mb-3">
      <label class="form-label">管種</label>
      <input type="text" class="form-control" id="specPipeType" list="pipeTypeList" value="${esc(prefill.pipe_type || "")}" placeholder="例: VP, VU, HIVP">
      <datalist id="pipeTypeList">${state.masters.pipe_type.map((v) => `<option value="${esc(v)}">`).join("")}</datalist>
    </div>
    <div class="mb-3" id="fittingShapeGroup" style="display:${category === "fitting" ? "block" : "none"}">
      <label class="form-label">継手種</label>
      <input type="text" class="form-control" id="specFittingShape" list="fittingShapeList" value="${esc(prefill.fitting_shape || "")}" placeholder="例: エルボ90°, チーズ">
      <datalist id="fittingShapeList">${state.masters.fitting_shape.map((v) => `<option value="${esc(v)}">`).join("")}</datalist>
    </div>
    <div class="mb-3">
      <label class="form-label">口径</label>
      <input type="text" class="form-control" id="specDiameter" list="diameterList" value="${esc(prefill.diameter || "")}" placeholder="例: 50A, 75A">
      <datalist id="diameterList">${state.masters.diameter.map((v) => `<option value="${esc(v)}">`).join("")}</datalist>
    </div>
    <div class="mb-3">
      <label class="form-label">保管場所</label>
      <select class="form-select" id="specLocation">
        <option value="">未設定</option>
        ${state.locations.map((l) => `<option value="${l.id}">${esc(l.name)}</option>`).join("")}
      </select>
    </div>`;
}

function wireSpecCategoryToggle() {
  document.querySelectorAll("#specCategoryGroup [data-cat]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#specCategoryGroup [data-cat]").forEach((b) => (b.className = "btn btn-outline-primary"));
      btn.className = "btn btn-primary";
      document.getElementById("fittingShapeGroup").style.display = btn.dataset.cat === "fitting" ? "block" : "none";
    });
  });
}
function currentCategory() {
  const active = document.querySelector("#specCategoryGroup .btn-primary");
  return active ? active.dataset.cat : "pipe";
}

function openManualForm() {
  $modalRoot.innerHTML = `
    <div class="modal fade" id="manualModal" tabindex="-1">
      <div class="modal-dialog modal-dialog-scrollable modal-dialog-centered">
        <div class="modal-content">
          <div class="modal-header">
            <h5 class="modal-title">新しい品目を登録</h5>
            <button type="button" class="btn-close" data-bs-dismiss="modal"></button>
          </div>
          <div class="modal-body">
            ${specFormFieldsHtml()}
            <div class="mb-3">
              <label class="form-label">初期在庫数（任意・0でも登録可）</label>
              <input type="number" class="form-control" id="specInitialStock" value="0" min="0">
            </div>
            <div class="mb-3">
              <label class="form-label">単位</label>
              <input type="text" class="form-control" id="specUnit" value="本">
            </div>
            <div class="mb-2">
              <label class="form-label">メモ（任意）</label>
              <input type="text" class="form-control" id="specNote">
            </div>
            <div id="manualError" class="text-danger small"></div>
          </div>
          <div class="modal-footer">
            <button class="btn btn-primary w-100" id="manualSubmit">登録する</button>
          </div>
        </div>
      </div>
    </div>`;
  wireSpecCategoryToggle();

  document.getElementById("manualSubmit").addEventListener("click", async () => {
    const $err = document.getElementById("manualError");
    $err.textContent = "";
    const payload = {
      category: currentCategory(),
      pipe_type: document.getElementById("specPipeType").value.trim(),
      fitting_shape: document.getElementById("specFittingShape").value.trim(),
      diameter: document.getElementById("specDiameter").value.trim(),
      location_id: document.getElementById("specLocation").value || null,
      unit: document.getElementById("specUnit").value.trim() || "本",
      initial_stock: parseInt(document.getElementById("specInitialStock").value || "0"),
      note: document.getElementById("specNote").value.trim(),
      operator: getOperator(),
    };
    try {
      await apiPost("/api/items", payload);
      bootstrap.Modal.getInstance(document.getElementById("manualModal")).hide();
      toast("品目を登録しました");
      await loadAll();
    } catch (e) {
      $err.textContent = e.message;
    }
  });

  new bootstrap.Modal(document.getElementById("manualModal")).show();
}

// ---------------- 写真から登録・使用/追加 ----------------
function openPhotoModal() {
  $modalRoot.innerHTML = `
    <div class="modal fade" id="photoModal" tabindex="-1">
      <div class="modal-dialog modal-dialog-scrollable modal-dialog-centered">
        <div class="modal-content">
          <div class="modal-header">
            <h5 class="modal-title">📷 写真から登録・使用/追加</h5>
            <button type="button" class="btn-close" data-bs-dismiss="modal"></button>
          </div>
          <div class="modal-body">
            <div class="d-grid gap-2 mb-3">
              <label class="btn btn-outline-primary">
                カメラで撮影
                <input type="file" accept="image/*" capture="environment" id="photoCameraInput" hidden>
              </label>
              <label class="btn btn-outline-secondary">
                アルバムから選択
                <input type="file" accept="image/*" id="photoAlbumInput" hidden>
              </label>
            </div>
            <div id="photoPreviewArea"></div>
            <div id="photoAnalyzing" class="text-center text-muted small" style="display:none">🔍 AIが判定中です...</div>
            <div id="photoFormArea"></div>
          </div>
        </div>
      </div>
    </div>`;

  const handleFile = async (file) => {
    if (!file) return;
    const previewUrl = URL.createObjectURL(file);
    document.getElementById("photoPreviewArea").innerHTML = `<img src="${previewUrl}" class="photo-preview">`;
    document.getElementById("photoFormArea").innerHTML = "";
    document.getElementById("photoAnalyzing").style.display = "block";

    const fd = new FormData();
    fd.append("photo", file);
    let guess = {};
    try {
      guess = await api("/api/photo/analyze", { method: "POST", body: fd });
    } catch (e) {
      guess = { error: e.message };
    }
    document.getElementById("photoAnalyzing").style.display = "none";
    renderPhotoConfirmForm(guess);
  };

  document.getElementById("photoCameraInput").addEventListener("change", (e) => handleFile(e.target.files[0]));
  document.getElementById("photoAlbumInput").addEventListener("change", (e) => handleFile(e.target.files[0]));

  new bootstrap.Modal(document.getElementById("photoModal")).show();
}

function renderPhotoConfirmForm(guess) {
  const notice = guess.error
    ? `<div class="alert alert-warning small">${esc(guess.error)}</div>`
    : `<div class="alert alert-info small">AIによる推定結果です（確信度: ${esc(guess.confidence || "不明")}）。内容を確認・修正してから確定してください。${guess.note ? "<br>" + esc(guess.note) : ""}</div>`;

  document.getElementById("photoFormArea").innerHTML = `
    ${notice}
    ${specFormFieldsHtml({
      category: guess.category === "fitting" ? "fitting" : "pipe",
      pipe_type: guess.pipe_type || "",
      fitting_shape: guess.fitting_shape || "",
      diameter: guess.diameter || "",
    })}
    <div class="btn-group w-100 mb-3">
      <button type="button" class="btn btn-outline-danger" id="photoTypeUse">使用（持ち出し）</button>
      <button type="button" class="btn btn-success" id="photoTypeAdd">追加（購入）</button>
    </div>
    <div class="mb-3">
      <label class="form-label">数量</label>
      <input type="number" class="form-control" id="photoQuantity" value="1" min="1">
    </div>
    <div class="mb-3">
      <label class="form-label">担当者名</label>
      <input type="text" class="form-control" id="photoOperator" value="${esc(getOperator())}">
    </div>
    <div class="mb-2">
      <label class="form-label">メモ（任意）</label>
      <input type="text" class="form-control" id="photoNote">
    </div>
    <div id="photoError" class="text-danger small"></div>
    <button class="btn btn-primary w-100 mt-2" id="photoSubmit">確定</button>
  `;
  wireSpecCategoryToggle();

  let currentType = "add";
  const $use = document.getElementById("photoTypeUse");
  const $add = document.getElementById("photoTypeAdd");
  const setType = (tp) => {
    currentType = tp;
    $use.className = "btn " + (tp === "use" ? "btn-danger" : "btn-outline-danger");
    $add.className = "btn " + (tp === "add" ? "btn-success" : "btn-outline-success");
  };
  $use.addEventListener("click", () => setType("use"));
  $add.addEventListener("click", () => setType("add"));

  document.getElementById("photoSubmit").addEventListener("click", async () => {
    const $err = document.getElementById("photoError");
    $err.textContent = "";
    const specPayload = {
      category: currentCategory(),
      pipe_type: document.getElementById("specPipeType").value.trim(),
      fitting_shape: document.getElementById("specFittingShape").value.trim(),
      diameter: document.getElementById("specDiameter").value.trim(),
      location_id: document.getElementById("specLocation").value || null,
      operator: document.getElementById("photoOperator").value.trim(),
    };
    const quantity = parseInt(document.getElementById("photoQuantity").value);
    const operator = document.getElementById("photoOperator").value.trim();
    const note = document.getElementById("photoNote").value.trim();

    try {
      const item = await apiPost("/api/items", specPayload);
      setOperator(operator);
      await apiPost(`/api/items/${item.id}/transactions`, {
        type: currentType, quantity, operator, note,
        photo_path: guess.photo_path || null,
      });
      bootstrap.Modal.getInstance(document.getElementById("photoModal")).hide();
      toast(`${currentType === "use" ? "使用" : "追加"}を記録しました`);
      await loadAll();
    } catch (e) {
      $err.textContent = e.message;
    }
  });
}

// ---------------- 起動 ----------------
loadAll().catch((e) => {
  $app.innerHTML = `<div class="alert alert-danger mt-3">読み込みに失敗しました: ${esc(e.message)}</div>`;
});
