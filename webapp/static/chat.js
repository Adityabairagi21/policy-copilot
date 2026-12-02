(() => {
  "use strict";
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  const root = document.querySelector(".chat");
  let conversation = root.dataset.conversation;
  const thread = document.getElementById("thread");
  const form = document.getElementById("composer");
  const q = document.getElementById("q");
  const sendBtn = form.querySelector(".send");
  const srcList = document.getElementById("src-list");
  const srcCount = document.getElementById("src-count");
  const markUrl = document.querySelector('link[rel="icon"]').href;
  const sourcesByMsg = new Map();
  let busy = false;

  const TOOL_LABEL = {
    get_my_leave_balance: "Checked your leave balance",
    calculate_expense_limit: "Calculated the limit with FIN-01 rules",
    create_it_ticket: "Drafted an IT ticket",
    search_policies: "Searched the library again",
  };

  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  };

  async function post(url, body) {
    const r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
      body: JSON.stringify(body || {}),
      credentials: "same-origin",
    });
    let data = {};
    try { data = await r.json(); } catch (_) { /* non-JSON error page */ }
    return { ok: r.ok, status: r.status, data };
  }

  function autosize() {
    q.style.height = "auto";
    q.style.height = Math.min(q.scrollHeight, 180) + "px";
  }

  function scrollDown() { thread.scrollTop = thread.scrollHeight; }

  function showSources(msgId, highlight) {
    const sources = sourcesByMsg.get(msgId) || [];
    srcList.replaceChildren();
    srcCount.textContent = sources.length ? `${sources.length} cited section${sources.length > 1 ? "s" : ""}` : "No policy sections cited";
    for (const s of sources) {
      const card = el("div", "src-card");
      card.dataset.n = s.n;
      const top = el("div", "src-top");
      top.append(el("span", "cite static", String(s.n)), el("b", null, s.citation), el("span", "muted", s.heading));
      const p = el("p", null, s.text);
      const [doc, sec] = s.chunk_id.split("#");
      const a = el("a", null, `Open ${s.doc_title} →`);
      a.href = `/policies/${encodeURIComponent(doc)}#s-${sec}`;
      a.target = "_blank";
      a.rel = "noopener";
      card.append(top, p, a);
      if (String(s.n) === String(highlight)) card.classList.add("hl");
      srcList.append(card);
    }
    const hl = srcList.querySelector(".src-card.hl");
    if (hl) hl.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }

  function ticketCard(t) {
    const card = el("div", "ticket-card");
    const top = el("div", "t-top");
    top.append(el("span", `pill p-${t.priority.toLowerCase()}`, t.priority), el("span", null, `Draft ticket #${t.id} · ${t.category.replace("_", " ")}`));
    const sum = el("div", "t-sum", t.summary);
    const act = el("div", "t-act");
    const ok = el("button", "btn small primary", "Confirm and submit");
    const no = el("button", "btn small ghost", "Cancel");
    ok.type = no.type = "button";
    const finish = (msg, done) => { act.replaceChildren(el("span", "muted", msg)); if (done) card.classList.add("done"); };
    ok.onclick = async () => {
      ok.disabled = no.disabled = true;
      const r = await post(`/api/tickets/${t.id}/confirm`);
      r.ok ? finish(`Submitted to the IT service desk as ${t.priority}.`, true) : finish(r.data.error || "Could not submit.");
    };
    no.onclick = async () => {
      ok.disabled = no.disabled = true;
      const r = await post(`/api/tickets/${t.id}/cancel`);
      finish(r.ok ? "Draft cancelled." : (r.data.error || "Could not cancel."));
    };
    act.append(ok, no);
    card.append(top, sum, act);
    return card;
  }

  function botMessage(data) {
    const m = el("div", "msg bot");
    const head = el("div", "bot-head");
    const img = el("img"); img.src = markUrl; img.alt = "";
    head.append(img, el("span", null, "Policy Copilot"));
    const body = el("div", "bot-body");
    body.innerHTML = data.html; // server renders Markdown and sanitises it with bleach (allow-list of tags, no attributes)
    m.append(head, body);

    (data.tickets || []).forEach((t) => m.append(ticketCard(t)));

    const badges = el("div", "badges");
    const seen = new Set();
    (data.tools || []).forEach((t) => {
      if (seen.has(t.tool)) return; seen.add(t.tool);
      badges.append(el("span", "badge tool", TOOL_LABEL[t.tool] || t.tool));
    });
    if (data.pii && data.pii.length) badges.append(el("span", "badge warn", `Masked before processing: ${[...new Set(data.pii)].join(", ")}`));
    if (data.blocked) badges.append(el("span", "badge danger", "Blocked by the safety filter"));
    else if (!data.grounded && !data.error) badges.append(el("span", "badge warn", "No policy source cited, so check this with HR"));
    if (badges.childElementCount) m.append(badges);

    if (data.id && !data.blocked && !data.error) {
      const row = el("div", "meta-row");
      row.append(el("span", null, `${(data.latency_ms / 1000).toFixed(1)} s`));
      const fb = el("span", "fb");
      [["👍", 1, "Helpful"], ["👎", -1, "Not helpful"]].forEach(([icon, v, label]) => {
        const b = el("button", null, icon); b.type = "button"; b.title = label; b.setAttribute("aria-label", label);
        b.onclick = async () => {
          const r = await post(`/api/feedback/${data.id}`, { value: v });
          if (r.ok) { fb.querySelectorAll("button").forEach((x) => x.classList.remove("on")); b.classList.add("on"); }
        };
        fb.append(b);
      });
      row.append(fb);
      m.append(row);
    }

    const key = String(data.id || Math.random());
    m.dataset.msg = key;
    sourcesByMsg.set(key, data.sources || []);
    m.addEventListener("click", (e) => {
      const c = e.target.closest("button.cite");
      showSources(key, c ? c.dataset.n : null);
      if (c) {
        thread.querySelectorAll("button.cite.active").forEach((x) => x.classList.remove("active"));
        c.classList.add("active");
      }
    });
    return { node: m, key };
  }

  async function ask(text) {
    if (busy || !text.trim()) return;
    busy = true; sendBtn.disabled = true;
    document.getElementById("empty")?.remove();
    thread.append(el("div", "msg user", text));
    const wait = el("div", "msg bot");
    const dots = el("div", "typing"); dots.append(el("i"), el("i"), el("i"));
    wait.append(dots);
    thread.append(wait);
    scrollDown();
    q.value = ""; autosize();

    let r;
    try {
      r = await post("/api/ask", { question: text, conversation });
    } catch (_) {
      r = { ok: false, data: { error: "Network error. Check your connection and try again." } };
    }
    wait.remove();
    if (r.ok) {
      conversation = r.data.conversation || conversation;
      const { node, key } = botMessage(r.data);
      thread.append(node);
      showSources(key);
    } else {
      const m = el("div", "msg bot");
      m.append(el("div", "badge danger", r.data.error || `Something went wrong (${r.status}).`));
      thread.append(m);
    }
    scrollDown();
    busy = false; sendBtn.disabled = false; q.focus();
  }

  form.addEventListener("submit", (e) => { e.preventDefault(); ask(q.value); });
  q.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(q.value); }
  });
  q.addEventListener("input", autosize);
  document.querySelectorAll(".chip").forEach((c) => c.addEventListener("click", () => ask(c.dataset.q)));
  q.focus();
})();
