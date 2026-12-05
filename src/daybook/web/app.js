/* Daybook UI. Talks to the local API in daybook/api.py.
   Tenants drive everything: the composer fields, the timeline, the stats,
   and the accent colour all come from whichever tenant is selected. */

const $ = (s) => document.querySelector(s);
const iso = (d) => d.toISOString().slice(0, 10);
const esc = (s) => String(s).replace(/[&<>"]/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

const state = {
  tenants: [],
  current: null,
  day: iso(new Date()),
  entries: [],
  stats: null,
  pips: {},
  values: {},
  search: "",
};

/* ------------------------------------------------------------------ api --- */

async function api(path, options) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch { /* non-JSON body */ }
    throw new Error(detail);
  }
  return res.status === 204 ? null : res.json();
}

function toast(message, bad = false) {
  const el = $("#toast");
  el.textContent = message;
  el.className = "toast on" + (bad ? " bad" : "");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { el.className = "toast"; }, 2600);
}

/* --------------------------------------------------------------- helpers --- */

function hm(minutes) {
  const h = Math.floor(minutes / 60), m = minutes % 60;
  return h ? (m ? `${h}h ${m}m` : `${h}h`) : `${m}m`;
}

function weekDays() {
  const anchor = new Date(state.day + "T12:00:00");
  const monday = new Date(anchor);
  monday.setDate(anchor.getDate() - ((anchor.getDay() + 6) % 7));
  return Array.from({ length: 7 }, (_, i) => {
    const d = new Date(monday);
    d.setDate(monday.getDate() + i);
    return iso(d);
  });
}

function tenant() {
  return state.tenants.find((t) => t.slug === state.current);
}

function wash(hex) {
  // Tint the tenant colour toward the current ground for chip and bar fills.
  const dark = matchMedia("(prefers-color-scheme: dark)").matches
    && document.documentElement.dataset.theme !== "light";
  const n = parseInt(hex.slice(1), 16);
  const [r, g, b] = [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  const mix = (c, target, amount) => Math.round(c + (target - c) * amount);
  const t = dark ? 18 : 255, a = dark ? 0.82 : 0.9;
  return `rgb(${mix(r, t, a)}, ${mix(g, t, a)}, ${mix(b, t, a)})`;
}

/* ----------------------------------------------------------------- load --- */

async function loadTenants() {
  state.tenants = await api("/api/tenants");
  if (!state.tenants.length) return;
  if (!state.tenants.some((t) => t.slug === state.current)) {
    state.current = state.tenants[0].slug;
  }
}

async function refresh() {
  const days = weekDays();
  const params = new URLSearchParams({ tenant: state.current });
  if (state.search) params.set("q", state.search);
  else params.set("day", state.day);

  const [entries, stats, pips, values] = await Promise.all([
    api(`/api/entries?${params}`),
    api(`/api/stats?tenant=${state.current}&day=${state.day}`),
    api(`/api/days?since=${days[0]}&until=${days[6]}`),
    api(`/api/values?tenant=${state.current}`),
  ]);
  state.entries = entries;
  state.stats = stats;
  state.pips = pips;
  state.values = values;
  render();
}

/* --------------------------------------------------------------- render --- */

function render() {
  const t = tenant();
  if (!t) return;
  document.documentElement.style.setProperty("--ac", t.color);
  document.documentElement.style.setProperty("--aw", wash(t.color));
  $("#sub").textContent = `${location.host} · sqlite`;
  renderRail(); renderWeek(); renderComposer(); renderTimeline(); renderStats();
}

function renderRail() {
  $("#rail").innerHTML = state.tenants.map((t) => {
    const active = t.slug === state.current;
    const count = (state.pips[state.day] || []).includes(t.slug) ? "●" : "—";
    return `<button class="tn" role="tab" aria-selected="${active}" data-tn="${esc(t.slug)}"
      style="--tc:${esc(t.color)};--tw:${wash(t.color)}">
      <i class="dot"></i><span class="nm">${esc(t.name)}</span>
      <span class="ct">${count}</span></button>`;
  }).join("");

  const s = state.stats;
  $("#railfoot").innerHTML = `
    <p class="eyebrow" style="margin-bottom:2px">${esc(tenant().name)} · this day</p>
    <div class="kv"><span>Entries</span><b>${s.entries}</b></div>
    <div class="kv"><span>Logged</span><b>${s.minutes ? hm(s.minutes) : "—"}</b></div>
    <div class="kv"><span>Day streak</span><b>${s.streak}</b></div>
    <div class="kv"><span>All time</span><b>${s.total_entries}</b></div>`;
}

function renderWeek() {
  const today = iso(new Date());
  $("#week").innerHTML = weekDays().map((d) => {
    const dt = new Date(d + "T12:00:00");
    const pips = (state.pips[d] || []).map((slug) => {
      const t = state.tenants.find((x) => x.slug === slug);
      return t ? `<i style="background:${esc(t.color)}"></i>` : "";
    }).join("");
    return `<button class="dy ${d === today ? "today" : ""}" aria-selected="${d === state.day}"
      data-d="${d}"><span class="dow">${dt.toLocaleDateString("en", { weekday: "short" })}</span>
      <span class="num">${dt.getDate()}</span><span class="pips">${pips}</span></button>`;
  }).join("");
}

function renderComposer() {
  const t = tenant();
  $("#ta").placeholder = t.prompt || "What happened?";
  const fields = t.fields.map((f) => {
    let input;
    if (f.type === "select" && f.options.length) {
      input = `<select data-f="${esc(f.key)}"><option value=""></option>${
        f.options.map((o) => `<option>${esc(o)}</option>`).join("")}</select>`;
    } else if (f.type === "number") {
      input = `<input data-f="${esc(f.key)}" type="number" placeholder="30">`;
    } else {
      // Open field: past values are suggestions, not a whitelist.
      const past = state.values[f.key] || [];
      const listId = `dl-${esc(t.slug)}-${esc(f.key)}`;
      input = `<input data-f="${esc(f.key)}" type="text" list="${listId}"
          placeholder="${past[0] ? esc(past[0]) : "…"}">
        <datalist id="${listId}">${past.map((v) => `<option>${esc(v)}</option>`).join("")}</datalist>`;
    }
    return `<span class="fld"><label>${esc(f.label)}</label>${input}</span>`;
  }).join("");
  $("#comprow").innerHTML = fields
    + `<span class="fld"><label>mins</label><input data-minutes type="number" placeholder="30"></span>`
    + `<span class="hint">⌘↩</span>`
    + `<button class="add" type="submit">Log to ${esc(t.name)}</button>`;
}

function renderTimeline() {
  const rows = [...state.entries].reverse();
  if (!rows.length) {
    $("#tl").innerHTML = state.search
      ? `<div class="empty"><b>No matches in ${esc(tenant().name)}</b>Search covers titles and bodies within the selected tenant.</div>`
      : `<div class="empty"><b>Nothing logged in ${esc(tenant().name)} yet</b>Other tenants keep their own day. Switching does not mix them.</div>`;
    return;
  }
  $("#tl").innerHTML = rows.map((e) => {
    const chips = [];
    for (const [k, v] of Object.entries(e.meta)) {
      if (k === "status") continue;
      chips.push(`<span class="chip proj">${esc(v)}</span>`);
    }
    if (e.minutes) chips.push(`<span class="chip dur">${hm(e.minutes)}</span>`);
    if (e.meta.status) {
      chips.push(`<span class="st ${esc(e.meta.status)}">${esc(e.meta.status)}</span>`);
    }
    // The title is usually the body's first sentence, so print only the remainder.
    let text = (e.body || "").trim();
    const headline = e.title.trim();
    if (text.toLowerCase().startsWith(headline.toLowerCase())) {
      text = text.slice(headline.length).replace(/^[.\s]+/, "");
    }
    const stamp = state.search ? `${e.day.slice(5)} ${e.at}` : e.at;
    return `<article class="en"><span class="when">${esc(stamp)}</span><i class="node"></i>
      <div class="card">
        <button class="del" data-del="${e.id}" title="Delete entry" aria-label="Delete entry">&times;</button>
        <h3>${esc(e.title)}</h3>
        ${text ? `<p>${esc(text)}</p>` : ""}
        <div class="meta">${chips.join("")}</div>
      </div></article>`;
  }).join("");
}

function renderStats() {
  const s = state.stats, t = tenant();
  const max = s.breakdown.length ? Math.max(...s.breakdown.map((r) => r.minutes), 1) : 1;
  const daily = s.daily.slice(-14);
  const peak = Math.max(1, ...daily.map((d) => d.count));

  $("#stats").innerHTML = `
  <div class="panel"><h4>${esc(t.name)} · logged this day</h4>
    <div class="bignum"><b>${s.minutes ? hm(s.minutes) : s.entries}</b>
      <span>${s.minutes ? `across ${s.entries} ${s.entries === 1 ? "entry" : "entries"}`
                        : (s.entries === 1 ? "entry" : "entries")}</span></div>
  </div>
  ${s.group_key ? `<div class="panel"><h4>By ${esc(s.group_key)} · all time</h4>
    <div class="brk">${s.breakdown.length
      ? s.breakdown.map((r) => `<div class="row"><span>${esc(r.key)}</span>
          <b>${r.minutes ? hm(r.minutes) : "—"}</b>
          <span class="bar"><i style="width:${Math.round(r.minutes / max * 100)}%"></i></span></div>`).join("")
      : '<p class="note">No entries yet.</p>'}</div></div>` : ""}
  ${daily.length ? `<div class="panel"><h4>Entries per day</h4>
    <div class="spark">${daily.map((d) => `<span class="b ${d.day === state.day ? "on" : ""}"
      style="height:${Math.max(4, Math.round(d.count / peak * 100))}%" title="${d.day}: ${d.count}"></span>`).join("")}</div>
    <div class="sparkax"><span>${daily[0].day.slice(5)}</span><span>peak ${peak}</span>
      <span>${daily[daily.length - 1].day.slice(5)}</span></div></div>` : ""}
  <div class="panel"><h4>Fields in ${esc(t.name)}</h4>
    <p class="note">${t.fields.length
      ? `This tenant records <b>${t.fields.map((f) => esc(f.key)).join(", ")}</b>. Other tenants record their own, and stats group by them separately.`
      : "This tenant has no extra fields. Add them with <b>day tenant add</b>."}</p>
  </div>`;
}

/* ---------------------------------------------------------------- events --- */

document.addEventListener("click", async (ev) => {
  const tn = ev.target.closest("[data-tn]");
  if (tn) { state.current = tn.dataset.tn; await refresh(); return; }

  const day = ev.target.closest("[data-d]");
  if (day) {
    state.day = day.dataset.d;
    state.search = ""; $("#q").value = "";
    await refresh(); return;
  }

  const del = ev.target.closest("[data-del]");
  if (del) {
    if (!confirm("Delete this entry?")) return;
    try {
      await api(`/api/entries/${del.dataset.del}`, { method: "DELETE" });
      await refresh(); toast("Entry deleted");
    } catch (e) { toast(e.message, true); }
  }
});

$("#comp").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const body = $("#ta").value.trim();
  if (!body) { $("#ta").focus(); return; }

  const meta = {};
  document.querySelectorAll("#comprow [data-f]").forEach((el) => {
    if (el.value.trim()) meta[el.dataset.f] = el.value.trim();
  });
  const minutesEl = document.querySelector("#comprow [data-minutes]");
  const minutes = minutesEl && minutesEl.value ? Number(minutesEl.value) : null;

  const button = $("#comp .add");
  button.disabled = true;
  try {
    await api("/api/entries", {
      method: "POST",
      body: JSON.stringify({ tenant: state.current, body, day: state.day, minutes, meta }),
    });
    $("#ta").value = "";
    state.search = ""; $("#q").value = "";
    await refresh();
    toast(`Logged to ${tenant().name}`);
  } catch (e) {
    toast(e.message, true);
  } finally {
    button.disabled = false;
  }
});

$("#ta").addEventListener("keydown", (ev) => {
  if ((ev.metaKey || ev.ctrlKey) && ev.key === "Enter") {
    ev.preventDefault();
    $("#comp").requestSubmit();
  }
});

let searchTimer;
$("#q").addEventListener("input", (ev) => {
  clearTimeout(searchTimer);
  const value = ev.target.value.trim();
  searchTimer = setTimeout(async () => {
    state.search = value;
    try { await refresh(); } catch (e) { toast(e.message, true); }
  }, 220);
});

$("#exp").addEventListener("click", () => {
  window.location = `/api/export?tenant=${encodeURIComponent(state.current)}`;
});

/* Number keys jump between tenants; arrows move the day. */
document.addEventListener("keydown", async (ev) => {
  if (/^(INPUT|TEXTAREA|SELECT)$/.test(ev.target.tagName)) return;
  const index = Number(ev.key) - 1;
  if (index >= 0 && index < state.tenants.length) {
    state.current = state.tenants[index].slug;
    await refresh(); return;
  }
  if (ev.key === "ArrowLeft" || ev.key === "ArrowRight") {
    const d = new Date(state.day + "T12:00:00");
    d.setDate(d.getDate() + (ev.key === "ArrowRight" ? 1 : -1));
    state.day = iso(d);
    await refresh();
  }
});

/* ------------------------------------------------------------------ boot --- */

(async () => {
  try {
    await loadTenants();
    if (!state.tenants.length) {
      $("#tl").innerHTML = `<div class="empty"><b>No tenants yet</b>Create one with <code>day tenant add work</code>.</div>`;
      $("#sub").textContent = "no tenants";
      return;
    }
    await refresh();
  } catch (e) {
    $("#sub").textContent = "offline";
    toast(`Could not reach the API: ${e.message}`, true);
  }
})();
