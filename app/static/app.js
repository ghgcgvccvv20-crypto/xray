const state = {
  inbounds: [],
  publicHost: "",
  editingInboundId: null,
  activeInboundForClient: null,
};

function esc(value) {
  const div = document.createElement("div");
  div.textContent = value == null ? "" : String(value);
  return div.innerHTML;
}

function fmtBytes(bytes) {
  const n = Number(bytes) || 0;
  if (n < 1024) return `${n} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let val = n / 1024;
  let i = 0;
  while (val >= 1024 && i < units.length - 1) {
    val /= 1024;
    i++;
  }
  return `${val.toFixed(val >= 100 ? 0 : val >= 10 ? 1 : 2)} ${units[i]}`;
}

function fmtUptime(seconds) {
  const s = Math.max(0, Number(seconds) || 0);
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d > 0) return `${d}д ${h}ч`;
  if (h > 0) return `${h}ч ${m}м`;
  return `${m}м`;
}

function fmtExpiry(ts) {
  if (!ts || Number(ts) <= 0) return "Безлимит";
  return new Date(Number(ts) * 1000).toLocaleDateString("ru-RU");
}

function toast(msg, isError = false) {
  const wrap = document.getElementById("toastWrap");
  const el = document.createElement("div");
  el.className = `toast${isError ? " error" : ""}`;
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), 3600);
}

async function api(url, options = {}) {
  const opts = {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  };
  const res = await fetch(url, opts);
  if (res.status === 401) {
    window.location.href = "/login";
    throw new Error("Требуется авторизация");
  }
  if (!res.ok) {
    let detail = `Ошибка HTTP ${res.status}`;
    try {
      const body = await res.json();
      if (body.detail) detail = body.detail;
    } catch (_) {}
    throw new Error(detail);
  }
  const ct = res.headers.get("content-type") || "";
  if (ct.includes("application/json")) return res.json();
  return res.text();
}

function switchTab(name) {
  document.querySelectorAll(".tab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === name);
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.classList.toggle("active", p.id === `tab-${name}`);
  });
}

function openModal(id) { document.getElementById(id).classList.add("open"); }
function closeModal(id) { document.getElementById(id).classList.remove("open"); }

async function loadStatus() {
  try {
    const s = await api("/api/system/status");
    const pill = document.getElementById("xrayStatusPill");
    const text = document.getElementById("xrayStatusText");
    pill.classList.toggle("running", Boolean(s.xray_running));
    text.textContent = s.xray_running
      ? `Xray ${s.xray_version} · Активен`
      : `Xray ${s.xray_installed ? "остановлен" : "не найден"}`;

    document.getElementById("mCpu").textContent = `${s.cpu_percent}%`;
    document.getElementById("mCpuSub").textContent = `${s.cpu_cores} яд. · Uptime ${fmtUptime(s.uptime_seconds)}`;
    document.getElementById("mCpuBar").style.width = `${Math.min(100, s.cpu_percent)}%`;

    document.getElementById("mRam").textContent = `${s.ram_percent}%`;
    document.getElementById("mRamSub").textContent = `${fmtBytes(s.ram_used)} / ${fmtBytes(s.ram_total)}`;
    document.getElementById("mRamBar").style.width = `${Math.min(100, s.ram_percent)}%`;

    document.getElementById("mDisk").textContent = `${s.disk_percent}%`;
    document.getElementById("mDiskSub").textContent = `${fmtBytes(s.disk_used)} / ${fmtBytes(s.disk_total)}`;
    document.getElementById("mDiskBar").style.width = `${Math.min(100, s.disk_percent)}%`;

    document.getElementById("mTraffic").textContent = fmtBytes(s.total_up + s.total_down);
    document.getElementById("mTrafficSub").textContent =
      `↑ ${fmtBytes(s.total_up)} · ↓ ${fmtBytes(s.total_down)} · Клиенты: ${s.active_clients}/${s.clients_count}`;
  } catch (err) {
    toast(err.message, true);
  }
}

async function loadInbounds() {
  try {
    const data = await api("/api/inbounds");
    state.inbounds = data.inbounds || [];
    state.publicHost = data.public_host || "";
    const hostInput = document.getElementById("settingPublicHost");
    if (hostInput && !hostInput.matches(":focus")) hostInput.value = state.publicHost;
    renderInbounds();
  } catch (err) {
    toast(err.message, true);
  }
}

function renderInbounds() {
  const container = document.getElementById("inboundList");
  const filter = (document.getElementById("searchClients")?.value || "").trim().toLowerCase();

  if (!state.inbounds.length) {
    container.innerHTML = `
      <div class="card empty-state">
        Подключений пока нет. Нажмите <b>«+ Новое подключение»</b>, чтобы поднять VLESS + Reality за минуту.
      </div>`;
    return;
  }

  container.innerHTML = state.inbounds
    .map((ib) => {
      const clients = (ib.clients || []).filter((c) => {
        if (!filter) return true;
        return c.email.toLowerCase().includes(filter) || c.uuid.toLowerCase().includes(filter);
      });
      const sniText = (ib.server_names || []).join(", ") || "—";
      const rows = clients.length
        ? clients
            .map((c) => {
              const total = (c.up || 0) + (c.down || 0);
              const limitTxt = c.limit_gb > 0 ? `${fmtBytes(total)} / ${c.limit_gb} GB` : fmtBytes(total);
              const expired = c.expiry_ts > 0 && c.expiry_ts <= Math.floor(Date.now() / 1000);
              const statusBadge = !c.enabled
                ? `<span class="badge badge-off">Выкл</span>`
                : expired
                ? `<span class="badge badge-warn">Истёк</span>`
                : `<span class="badge">Активен</span>`;
              return `
                <tr>
                  <td><b>${esc(c.email)}</b></td>
                  <td>${statusBadge}</td>
                  <td>${esc(limitTxt)} <span style="color:var(--text-muted);font-size:11px">(↑${fmtBytes(c.up)} ↓${fmtBytes(c.down)})</span></td>
                  <td>${esc(fmtExpiry(c.expiry_ts))}</td>
                  <td>
                    <div class="actions-cell">
                      <button class="btn btn-sm btn-primary" onclick="copyVless(${ib.id}, ${c.id})">Копировать</button>
                      <button class="btn btn-sm" onclick="showQr(${ib.id}, ${c.id})">QR</button>
                      <button class="btn btn-sm" onclick="toggleClient(${c.id})">${c.enabled ? "Пауза" : "Вкл"}</button>
                      <button class="btn btn-sm" onclick="resetTraffic(${c.id})">Сброс</button>
                      <button class="btn btn-sm btn-danger" onclick="deleteClient(${c.id})">Удалить</button>
                    </div>
                  </td>
                </tr>`;
            })
            .join("")
        : `<tr><td colspan="5" class="empty-state">Нет клиентов${filter ? " по фильтру" : ""}. Добавьте первого пользователя кнопкой «+ Клиент».</td></tr>`;

      return `
        <div class="inbound-card">
          <div class="inbound-head">
            <div>
              <div class="inbound-title">
                <span>${esc(ib.remark)}</span>
                <span class="badge">${esc(ib.protocol)}</span>
                <span class="badge">${esc(ib.network)} + ${esc(ib.security)}</span>
                ${ib.enabled ? "" : '<span class="badge badge-off">Отключено</span>'}
              </div>
              <div class="inbound-meta">
                Порт: <b>${esc(ib.port)}</b> · SNI: ${esc(sniText)} · Трафик: ${fmtBytes((ib.up || 0) + (ib.down || 0))} · Клиентов: ${(ib.clients || []).length}
              </div>
            </div>
            <div class="actions-cell">
              <button class="btn btn-sm btn-primary" onclick="openClientModal(${ib.id})">+ Клиент</button>
              <button class="btn btn-sm" onclick="openEditInbound(${ib.id})">Изменить</button>
              <button class="btn btn-sm" onclick="toggleInbound(${ib.id})">${ib.enabled ? "Выкл" : "Вкл"}</button>
              <button class="btn btn-sm btn-danger" onclick="deleteInbound(${ib.id})">Удалить</button>
            </div>
          </div>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Клиент</th>
                  <th>Статус</th>
                  <th>Трафик</th>
                  <th>Срок</th>
                  <th>Действия</th>
                </tr>
              </thead>
              <tbody>${rows}</tbody>
            </table>
          </div>
        </div>`;
    })
    .join("");
}

function updateInboundFormVisibility() {
  const sec = document.getElementById("ibSecurity").value;
  const net = document.getElementById("ibNetwork").value;
  document.querySelectorAll(".sec-reality").forEach((el) => {
    el.style.display = sec === "reality" ? "block" : "none";
  });
  document.querySelectorAll(".sec-tls").forEach((el) => {
    el.style.display = sec === "tls" ? "block" : "none";
  });
  document.querySelectorAll(".net-grpc").forEach((el) => {
    el.style.display = net === "grpc" ? "block" : "none";
  });
  document.querySelectorAll(".net-ws").forEach((el) => {
    el.style.display = net === "ws" ? "block" : "none";
  });
}

function openCreateInbound() {
  state.editingInboundId = null;
  document.getElementById("inboundModalTitle").textContent = "Новое подключение";
  document.getElementById("inboundForm").reset();
  document.getElementById("ibPort").value = 443;
  document.getElementById("ibNetwork").value = "tcp";
  document.getElementById("ibSecurity").value = "reality";
  document.getElementById("ibDest").value = "www.microsoft.com:443";
  document.getElementById("ibSni").value = "www.microsoft.com";
  document.getElementById("ibGrpcService").value = "mrlv-grpc";
  document.getElementById("ibWsPath").value = "/";
  document.getElementById("ibFingerprint").value = "chrome";
  updateInboundFormVisibility();
  openModal("inboundModal");
}

function openEditInbound(id) {
  const ib = state.inbounds.find((x) => x.id === id);
  if (!ib) return;
  state.editingInboundId = id;
  document.getElementById("inboundModalTitle").textContent = `Редактирование: ${ib.remark}`;
  document.getElementById("ibRemark").value = ib.remark;
  document.getElementById("ibPort").value = ib.port;
  document.getElementById("ibNetwork").value = ib.network;
  document.getElementById("ibSecurity").value = ib.security;
  document.getElementById("ibDest").value = ib.dest || "";
  document.getElementById("ibSni").value = (ib.server_names || []).join(", ");
  document.getElementById("ibPrivKey").value = ib.private_key || "";
  document.getElementById("ibPubKey").value = ib.public_key || "";
  document.getElementById("ibShortIds").value = (ib.short_ids || []).join(", ");
  document.getElementById("ibGrpcService").value = ib.grpc_service_name || "mrlv-grpc";
  document.getElementById("ibWsPath").value = ib.ws_path || "/";
  document.getElementById("ibWsHost").value = ib.ws_host || "";
  document.getElementById("ibTlsCert").value = ib.tls_cert_path || "";
  document.getElementById("ibTlsKey").value = ib.tls_key_path || "";
  document.getElementById("ibFingerprint").value = ib.fingerprint || "chrome";
  updateInboundFormVisibility();
  openModal("inboundModal");
}

function applySniPreset(domain) {
  document.getElementById("ibSni").value = domain;
  document.getElementById("ibDest").value = `${domain}:443`;
}

async function generateKeys() {
  try {
    const keys = await api("/api/xray/generate-reality-keys");
    document.getElementById("ibPrivKey").value = keys.private_key;
    document.getElementById("ibPubKey").value = keys.public_key;
    document.getElementById("ibShortIds").value = keys.short_id;
    toast("Reality ключи x25519 сгенерированы");
  } catch (err) {
    toast(err.message, true);
  }
}

async function saveInbound(e) {
  e.preventDefault();
  const payload = {
    remark: document.getElementById("ibRemark").value.trim(),
    port: Number(document.getElementById("ibPort").value),
    network: document.getElementById("ibNetwork").value,
    security: document.getElementById("ibSecurity").value,
    dest: document.getElementById("ibDest").value.trim(),
    server_names: document.getElementById("ibSni").value.split(",").map((s) => s.trim()).filter(Boolean),
    private_key: document.getElementById("ibPrivKey").value.trim(),
    public_key: document.getElementById("ibPubKey").value.trim(),
    short_ids: document.getElementById("ibShortIds").value.split(",").map((s) => s.trim()).filter(Boolean),
    grpc_service_name: document.getElementById("ibGrpcService").value.trim(),
    ws_path: document.getElementById("ibWsPath").value.trim() || "/",
    ws_host: document.getElementById("ibWsHost").value.trim(),
    tls_cert_path: document.getElementById("ibTlsCert").value.trim(),
    tls_key_path: document.getElementById("ibTlsKey").value.trim(),
    fingerprint: document.getElementById("ibFingerprint").value,
    sniffing_enabled: true,
    enabled: true,
  };
  try {
    if (state.editingInboundId) {
      await api(`/api/inbounds/${state.editingInboundId}`, { method: "PUT", body: JSON.stringify(payload) });
      toast("Подключение обновлено");
    } else {
      await api("/api/inbounds", { method: "POST", body: JSON.stringify(payload) });
      toast("Подключение создано и применено");
    }
    closeModal("inboundModal");
    await Promise.all([loadInbounds(), loadStatus()]);
  } catch (err) {
    toast(err.message, true);
  }
}

async function toggleInbound(id) {
  try {
    await api(`/api/inbounds/${id}/toggle`, { method: "POST" });
    toast("Статус подключения изменён");
    await Promise.all([loadInbounds(), loadStatus()]);
  } catch (err) {
    toast(err.message, true);
  }
}

async function deleteInbound(id) {
  if (!confirm("Удалить подключение и всех его клиентов?")) return;
  try {
    await api(`/api/inbounds/${id}`, { method: "DELETE" });
    toast("Подключение удалено");
    await Promise.all([loadInbounds(), loadStatus()]);
  } catch (err) {
    toast(err.message, true);
  }
}

function openClientModal(inboundId) {
  state.activeInboundForClient = inboundId;
  document.getElementById("clientForm").reset();
  document.getElementById("clLimitGb").value = "0";
  document.getElementById("clExpiryDays").value = "0";
  openModal("clientModal");
}

async function saveClient(e) {
  e.preventDefault();
  const days = Number(document.getElementById("clExpiryDays").value || 0);
  const expiryTs = days > 0 ? Math.floor(Date.now() / 1000) + Math.floor(days * 86400) : 0;
  const payload = {
    email: document.getElementById("clEmail").value.trim(),
    uuid: document.getElementById("clUuid").value.trim() || null,
    limit_gb: Number(document.getElementById("clLimitGb").value || 0),
    expiry_ts: expiryTs,
    enabled: true,
  };
  try {
    await api(`/api/inbounds/${state.activeInboundForClient}/clients`, { method: "POST", body: JSON.stringify(payload) });
    toast("Клиент добавлен");
    closeModal("clientModal");
    await Promise.all([loadInbounds(), loadStatus()]);
  } catch (err) {
    toast(err.message, true);
  }
}

function findClient(inboundId, clientId) {
  const ib = state.inbounds.find((x) => x.id === inboundId);
  if (!ib) return null;
  return (ib.clients || []).find((c) => c.id === clientId) || null;
}

async function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  document.execCommand("copy");
  ta.remove();
}

async function copyVless(inboundId, clientId) {
  const c = findClient(inboundId, clientId);
  if (!c) return;
  try {
    await copyText(c.vless_link);
    toast(`Ссылка ${c.email} скопирована`);
  } catch (_) {
    toast("Не удалось скопировать", true);
  }
}

async function showQr(inboundId, clientId) {
  const c = findClient(inboundId, clientId);
  if (!c) return;
  document.getElementById("qrTitle").textContent = `QR-код · ${c.email}`;
  document.getElementById("qrUri").textContent = c.vless_link;
  document.getElementById("qrCopyBtn").onclick = () => copyVless(inboundId, clientId);
  const box = document.getElementById("qrBox");
  box.innerHTML = '<span style="color:#111;font-size:13px">Загрузка...</span>';
  openModal("qrModal");
  try {
    const svg = await api(`/api/clients/${clientId}/qr`);
    box.innerHTML = svg;
  } catch (err) {
    box.innerHTML = `<span style="color:#b91c1c;font-size:12px">${esc(err.message)}</span>`;
  }
}

async function toggleClient(id) {
  try {
    await api(`/api/clients/${id}/toggle`, { method: "POST" });
    toast("Статус клиента изменён");
    await Promise.all([loadInbounds(), loadStatus()]);
  } catch (err) {
    toast(err.message, true);
  }
}

async function resetTraffic(id) {
  if (!confirm("Сбросить счётчик трафика этого клиента?")) return;
  try {
    await api(`/api/clients/${id}/reset-traffic`, { method: "POST" });
    toast("Трафик сброшен");
    await loadInbounds();
  } catch (err) {
    toast(err.message, true);
  }
}

async function deleteClient(id) {
  if (!confirm("Удалить клиента?")) return;
  try {
    await api(`/api/clients/${id}`, { method: "DELETE" });
    toast("Клиент удалён");
    await Promise.all([loadInbounds(), loadStatus()]);
  } catch (err) {
    toast(err.message, true);
  }
}

async function xrayAction(action) {
  try {
    const res = await api(`/api/xray/${action}`, { method: "POST" });
    toast(res.message || "Готово");
    await Promise.all([loadStatus(), loadInbounds()]);
  } catch (err) {
    toast(err.message, true);
  }
}

async function saveSettings(e) {
  e.preventDefault();
  const publicHost = document.getElementById("settingPublicHost").value.trim();
  try {
    await api("/api/settings", { method: "PUT", body: JSON.stringify({ public_host: publicHost }) });
    toast("Адрес сервера сохранён");
    await loadInbounds();
  } catch (err) {
    toast(err.message, true);
  }
}

async function changePassword(e) {
  e.preventDefault();
  const payload = {
    current_password: document.getElementById("pwCurrent").value,
    new_username: document.getElementById("pwUsername").value.trim() || null,
    new_password: document.getElementById("pwNew").value,
  };
  try {
    const res = await api("/api/settings/password", { method: "POST", body: JSON.stringify(payload) });
    document.getElementById("pwForm").reset();
    document.getElementById("pwUsername").value = res.username;
    const logoutBtn = document.getElementById("logoutBtn");
    if (logoutBtn) logoutBtn.textContent = `Выйти (${res.username})`;
    toast("Логин/пароль обновлены");
  } catch (err) {
    toast(err.message, true);
  }
}

async function logout() {
  await api("/api/auth/logout", { method: "POST" });
  window.location.href = "/login";
}

document.addEventListener("DOMContentLoaded", () => {
  document.getElementById("ibSecurity").addEventListener("change", updateInboundFormVisibility);
  document.getElementById("ibNetwork").addEventListener("change", updateInboundFormVisibility);
  document.getElementById("inboundForm").addEventListener("submit", saveInbound);
  document.getElementById("clientForm").addEventListener("submit", saveClient);
  document.getElementById("settingsForm").addEventListener("submit", saveSettings);
  document.getElementById("pwForm").addEventListener("submit", changePassword);
  document.getElementById("searchClients").addEventListener("input", renderInbounds);

  document.querySelectorAll(".modal-backdrop").forEach((m) => {
    m.addEventListener("click", (e) => { if (e.target === m) m.classList.remove("open"); });
  });

  loadStatus();
  loadInbounds();
  setInterval(loadStatus, 15000);
});
