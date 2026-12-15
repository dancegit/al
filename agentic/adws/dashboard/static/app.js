/* al work dashboard — vanilla JS, no dependencies, no build step.
 *
 * Modules (in order): util · store · live (SSE) · router · components (graph, timeline, transcript,
 * log) · views (now, runs, run, layers, layer, repos, job) · keyboard · boot.
 *
 * Safety rule for this file: agent output is untrusted. Text only ever reaches the page through
 * textContent / createTextNode / SVG attributes; nothing is parsed as HTML (a test enforces it).
 */
(() => {
  "use strict";

  // =========================================================================== util
  const SVG_NS = "http://www.w3.org/2000/svg";

  function h(tag, attrs, ...children) {
    const el = document.createElement(tag);
    applyAttrs(el, attrs);
    appendAll(el, children);
    return el;
  }

  function s(tag, attrs, ...children) {
    const el = document.createElementNS(SVG_NS, tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === "text") el.textContent = String(value);
      else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
      else el.setAttribute(key, String(value));
    }
    appendAll(el, children);
    return el;
  }

  function applyAttrs(el, attrs) {
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === "text") el.textContent = String(value);
      else if (key === "class") el.className = value;
      else if (key === "dataset") Object.assign(el.dataset, value);
      else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
      else if (key === "href") el.setAttribute("href", safeHref(value));
      else el.setAttribute(key, value === true ? "" : String(value));
    }
  }

  function appendAll(el, children) {
    for (const child of children.flat(Infinity)) {
      if (child === null || child === undefined || child === false) continue;
      el.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
    }
  }

  function safeHref(value) {
    const text = String(value);
    if (text.startsWith("#") || text.startsWith("/")) return text;
    if (/^https?:\/\//i.test(text)) return text;
    return "#";
  }

  /** Markdown → DOM nodes, built with h() and text nodes only, so raw HTML in a document stays text.
   * Blocks: fenced code, ATX headings, rules, blockquotes, one level of - / * / + and 1. lists,
   * paragraphs; lines starting with | (tables) are kept as one preformatted block. */
  function renderMarkdown(text) {
    const lines = String(text || "").replace(/\r\n?/g, "\n").split("\n");
    const RULE = /^\s{0,3}([-*_])(\s*\1){2,}\s*$/;
    const HEADING = /^\s{0,3}(#{1,6})\s+(.*?)\s*$/;
    const FENCE = /^\s{0,3}(```+|~~~+)/;
    const QUOTE = /^\s{0,3}>\s?(.*)$/;
    const BULLET = /^\s{0,3}[-*+]\s+(.*)$/;
    const NUMBER = /^\s{0,3}(\d{1,9})[.)]\s+(.*)$/;
    const TABLE = /^\s{0,3}\|/;
    const starts = (line) => FENCE.test(line) || HEADING.test(line) || RULE.test(line) || QUOTE.test(line)
      || BULLET.test(line) || NUMBER.test(line) || TABLE.test(line);
    const out = [];
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      let m;
      if (!line.trim()) { i += 1; continue; }
      if ((m = FENCE.exec(line))) {
        const fence = m[1];
        const code = [];
        i += 1;
        while (i < lines.length && !lines[i].trimStart().startsWith(fence)) code.push(lines[i++]);
        i += 1;
        out.push(h("pre", {}, h("code", { text: code.join("\n") })));
      } else if ((m = HEADING.exec(line))) {
        out.push(h(`h${m[1].length}`, {}, inlineMarkdown(m[2].replace(/\s+#+$/, ""))));
        i += 1;
      } else if (RULE.test(line)) {
        out.push(h("hr"));
        i += 1;
      } else if (QUOTE.test(line)) {
        const quoted = [];
        while (i < lines.length && (m = QUOTE.exec(lines[i]))) { quoted.push(m[1]); i += 1; }
        out.push(h("blockquote", {}, inlineMarkdown(quoted.join("\n").trim())));
      } else if (BULLET.test(line) || NUMBER.test(line)) {
        const ordered = !BULLET.test(line);
        const marker = ordered ? NUMBER : BULLET;
        const items = [];
        while (i < lines.length) {
          const current = lines[i];
          if ((m = marker.exec(current)) && !RULE.test(current)) { items.push(ordered ? m[2] : m[1]); i += 1; }
          else if (items.length && current.trim() && /^\s+/.test(current) && !starts(current.trimStart())) { items[items.length - 1] += ` ${current.trim()}`; i += 1; }
          else break;
        }
        const first = ordered ? Number(NUMBER.exec(line)[1]) : 1;
        out.push(h(ordered ? "ol" : "ul", ordered && first !== 1 ? { start: first } : {}, items.map((item) => h("li", {}, inlineMarkdown(item)))));
      } else if (TABLE.test(line)) {
        const rows = [];
        while (i < lines.length && TABLE.test(lines[i])) rows.push(lines[i++]);
        out.push(h("pre", { class: "md-table", text: rows.join("\n") }));
      } else {
        const para = [];
        while (i < lines.length && lines[i].trim() && (!para.length || !starts(lines[i]))) para.push(lines[i++].trim());
        out.push(h("p", {}, inlineMarkdown(para.join("\n"))));
      }
    }
    return out;
  }

  /** Inline Markdown → nodes: `code`, **strong** / __strong__, *em* / _em_, [label](url). Links go
   * through safeHref (javascript: and other schemes become "#") and open in a new tab without referrer. */
  function inlineMarkdown(text) {
    const out = [];
    const pattern = /`([^`\n]+)`|\*\*(.+?)\*\*|__(.+?)__|\*([^*\s](?:[^*]*?[^*\s])?)\*|(?<![A-Za-z0-9_])_([^_\s](?:[^_]*?[^_\s])?)_(?![A-Za-z0-9_])|\[([^\]\n]+)\]\(\s*([^)\s]*)(?:\s+"[^"\n]*")?\s*\)/g;
    let last = 0;
    let m;
    while ((m = pattern.exec(text))) {
      if (m.index > last) out.push(document.createTextNode(text.slice(last, m.index)));
      if (m[1] !== undefined) out.push(h("code", { text: m[1] }));
      else if (m[2] !== undefined || m[3] !== undefined) out.push(h("strong", {}, inlineMarkdown(m[2] ?? m[3])));
      else if (m[4] !== undefined || m[5] !== undefined) out.push(h("em", {}, inlineMarkdown(m[4] ?? m[5])));
      else out.push(h("a", { href: safeHref(m[7]), target: "_blank", rel: "noopener noreferrer" }, inlineMarkdown(m[6])));
      last = pattern.lastIndex;
    }
    if (last < text.length) out.push(document.createTextNode(text.slice(last)));
    return out;
  }

  function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); return el; }
  function replace(el, ...children) { clear(el); appendAll(el, children); return el; }
  const enc = encodeURIComponent;

  const fmt = {
    dur(sec) {
      if (sec === null || sec === undefined || !isFinite(sec)) return "—";
      sec = Math.max(0, sec);
      if (sec < 10) return `${sec.toFixed(1)}s`;
      if (sec < 60) return `${Math.round(sec)}s`;
      const m = Math.floor(sec / 60), r = Math.floor(sec % 60);
      if (m < 60) return `${m}m ${String(r).padStart(2, "0")}s`;
      return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
    },
    cost(c) {
      if (c === null || c === undefined) return "—";
      if (c === 0) return "$0";
      return c < 0.1 ? `$${c.toFixed(3)}` : `$${c.toFixed(2)}`;
    },
    tokens(n) {
      if (!n) return "0";
      if (n < 1000) return String(n);
      if (n < 1e6) return `${(n / 1000).toFixed(n < 10000 ? 1 : 0)}k`;
      return `${(n / 1e6).toFixed(1)}M`;
    },
    bytes(n) {
      if (n === null || n === undefined) return "";
      if (n < 1024) return `${n} B`;
      if (n < 1048576) return `${(n / 1024).toFixed(1)} kB`;
      return `${(n / 1048576).toFixed(1)} MB`;
    },
    kb(n) {
      if (n === null || n === undefined) return "—";
      if (n < 1048576) return `${Math.round(n / 1024)} MB`;
      return `${(n / 1048576).toFixed(n < 10485760 ? 1 : 0)} GB`;
    },
    time(epoch) {
      if (!epoch) return "—";
      const d = new Date(epoch * 1000);
      const pad = (v) => String(v).padStart(2, "0");
      return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
    },
    clock(epoch) {
      if (!epoch) return "";
      const d = new Date(epoch * 1000);
      return d.toTimeString().slice(0, 8);
    },
    ago(epoch) {
      if (!epoch) return "—";
      const sec = Date.now() / 1000 - epoch;
      if (sec < 60) return "just now";
      if (sec < 3600) return `${Math.floor(sec / 60)} min ago`;
      if (sec < 86400) return `${Math.floor(sec / 3600)} h ago`;
      return `${Math.floor(sec / 86400)} d ago`;
    },
    pct(v) { return v === null || v === undefined ? "—" : `${Math.round(v * 100)}%`; },
  };

  const now = () => Date.now() / 1000;

  function pill(status, label) {
    return h("span", { class: `pill s-${status || "unknown"}`, text: label || status || "unknown" });
  }

  function progress(steps) {
    return h("span", { class: "progress", title: steps.map((st) => `${st.name}: ${st.status}`).join("\n") },
      steps.map((st) => h("i", { class: `s-${st.status}` })));
  }

  /** A run a spending limit stopped: marked apart from other stops, with the limit that did it. */
  function budgetBadge(run) {
    const stop = run.budget && run.budget.stopped;
    if (!stop) return null;
    return h("span", { class: "badge budget", title: stop.reason || "", text: `budget stop: ${stop.limit}` });
  }

  /** "$1.20 of $5.00" against the run limit, else just the cost. */
  function costOfLimit(run) {
    const b = run.budget || {};
    return b.run !== null && b.run !== undefined ? `${fmt.cost(run.cost)} of ${fmt.cost(b.run)}` : fmt.cost(run.cost);
  }

  /** The agent CLI's name of a usage window, in words: five_hour → 5-hour, seven_day → weekly. */
  function windowLabel(name) {
    return { five_hour: "5-hour", seven_day: "weekly" }[name] || String(name || "").replace(/_/g, " ");
  }

  /** "API-equivalent" for a run whose agent calls ran on a subscription: its dollars are an estimate, not a bill. */
  function costLabel(run) {
    return run && (run.billing === "subscription" || run.billing === "mixed") ? "API-equivalent" : "";
  }

  /** A run a subscription usage limit stopped, with the window that did it. */
  function limitBadge(run) {
    const stop = run.usage && run.usage.stopped;
    if (!stop) return null;
    return h("span", { class: "badge limit", title: stop.reason || "", text: `limit stop: ${windowLabel(stop.window)}` });
  }

  /** One layer's block of the "Subscription usage" panel: what the agent CLI last reported. */
  function usagePanel(layer) {
    const usage = layer.usage || { state: "none", windows: [] };
    const el = h("div", { class: "usage-layer", dataset: { layer: layer.key } },
      h("div", { class: "name" }, h("a", { href: `#/layer/${enc(layer.key)}`, text: layer.name || layer.key })));
    const threshold = usage.threshold;
    if (usage.state === "api-key") {
      el.appendChild(h("div", { class: "empty", text: "API key: not applicable" }));
    } else if (usage.state !== "known") {
      el.appendChild(h("div", { class: "empty", text: "no data yet" }));
    } else {
      for (const w of usage.windows || []) {
        const known = w.used !== null && w.used !== undefined;
        let share;
        if (known) {
          const fill = h("i", { class: threshold && w.used * 100 >= threshold.percent ? "over" : "" });
          fill.style.width = `${Math.round(w.used * 100)}%`;
          share = [h("span", { class: "usage-bar" }, fill), h("b", { class: "num", text: fmt.pct(w.used) })];
        } else {
          share = h("span", { class: "faint", text: "share used: not reported by the CLI" });
        }
        const reset = w.expired ? "reset time passed; no newer report" : (w.resets_at ? `resets ${fmt.time(w.resets_at)}` : "reset time: not reported");
        el.appendChild(h("div", { class: "usage-window", dataset: { window: w.window } },
          h("span", { class: "label", text: w.label || windowLabel(w.window) }), share,
          w.status ? h("span", { class: `badge${w.status === "rejected" ? " limit" : (w.status === "allowed_warning" ? " warn" : "")}`, text: w.status }) : null,
          h("span", { class: "reset", text: reset }),
          h("span", { class: "faint" }, w.at ? `as of ${fmt.time(w.at)} (${fmt.ago(w.at)})` : "as of: unknown",
            w.run ? [" · ", h("a", { href: `#/run/${enc(layer.key)}/${enc(w.run)}`, text: w.run })] : null)));
      }
    }
    if (threshold) {
      el.appendChild(h("div", { class: "faint", text: `no new agent step at ${threshold.percent}% (then: ${threshold.on_limit === "wait"
        ? `wait for the reset, at most ${threshold.wait_minutes} min` : "hand over"})` }));
    }
    return el;
  }

  /** A step waiting for a slot, or a run merging its base / re-running its checks, with how long it has
   *  done so (ticks like every `data-since` figure). */
  function phaseLine(text, since) {
    return h("span", { class: "queued-text" }, text, " for ", h("b", { class: "num", "data-since": since, text: fmt.dur(now() - since) }));
  }

  /** Where a run executes: the host of a run its layer placed on another machine, `home` for one that stayed
   *  (nothing for a layer that places no runs). */
  function hostBadge(run) {
    if (!run || !run.host) return null;
    const remote = run.remote;
    const phase = remote ? remote.phase : "";
    const seen = remote && remote.last_seen ? ` · last answer ${fmt.time(remote.last_seen)} (${fmt.ago(remote.last_seen)})` : "";
    const title = !remote ? "runs on the home machine"
      : phase === "remote" ? `runs on ${run.host}${seen}`
        : phase === "gate" ? `ran on ${run.host}; the gate and what follows run on the home machine`
          : phase === "lost" ? `${run.host} stopped answering${seen}` : `placed on ${run.host}${seen}`;
    const note = phase === "gate" ? " · gate at home" : (phase === "lost" ? " · no answer" : "");
    return h("span", { class: `badge host${phase === "lost" ? " lost" : ""}`, title, dataset: { host: run.host }, text: `⌂ ${run.host}${note}` });
  }

  /** One layer's block of the "Hosts" panel: each declared host with this layer's runs on it now and what it
   *  answered in the scheduler's last survey (the load facts are as old as that survey). */
  function hostsPanel(layer, runs) {
    const hosts = layer.hosts || [];
    const at = (hosts.find((x) => x.at) || {}).at || null;
    const el = h("div", { class: "hosts-layer", dataset: { layer: layer.key } },
      h("div", { class: "name" }, h("a", { href: `#/layer/${enc(layer.key)}`, text: layer.name || layer.key }),
        h("span", { class: "faint survey" }, at ? ["load as of the last survey, ", h("span", { class: "num", "data-since": at, text: fmt.dur(now() - at) }), " ago"]
          : "no survey yet")));
    const mine = (runs || []).filter((r) => r.layer === layer.key && r.status === "running");
    for (const host of hosts) {
      // a run executes on its host while its phase is `remote`; before and after (the gate) on the home machine
      const here = mine.filter((r) => (r.remote && r.remote.phase === "remote" ? r.host : "home") === host.host);
      const max = host.max_runs === null || host.max_runs === undefined ? "?" : host.max_runs;
      const row = h("div", { class: `host-row${host.state === "silent" ? " silent" : ""}`, dataset: { host: host.host } },
        h("span", { class: "host-name", text: host.host }),
        h("span", { class: "num", title: here.map((r) => r.id).join("\n") || "none of this layer's runs" },
          "runs ", h("b", { text: `${here.length}/${max}` }), host.pending ? h("span", { class: "faint", text: ` +${host.pending} starting` }) : null));
      if (host.state === "silent") {
        row.appendChild(h("span", { class: "badge bad", title: host.silent || "", text: "no answer" }));
        if (host.silent) row.appendChild(h("span", { class: "faint", text: host.silent }));
      } else if (host.state !== "ok") {
        row.appendChild(h("span", { class: "faint", text: "not surveyed yet" }));
      } else {
        const logins = Object.entries(host.logins || {}).filter(([, v]) => v !== "not needed");
        appendAll(row, [
          h("span", { class: "num", title: "1-minute load average / CPUs" }, "load ", h("b", { text: host.load1 === null ? "—" : host.load1.toFixed(2) }),
            host.cpus ? h("span", { class: "faint", text: ` / ${host.cpus} cpu` }) : null),
          h("span", { class: "num" }, "memory free ", h("b", { text: fmt.kb(host.mem_available_kb) }),
            host.mem_total_kb ? h("span", { class: "faint", text: ` of ${fmt.kb(host.mem_total_kb)}` }) : null),
          h("span", { class: "num" }, "disk free ", h("b", { text: fmt.kb(host.disk_free_kb) })),
          host.image === null ? h("span", { class: "faint", text: "image: not needed" })
            : h("span", { class: `badge ${host.image ? "good" : "warn"}`, text: host.image ? "image present" : "image missing" }),
          logins.length ? logins.map(([agent, how]) => h("span", { class: `badge${how === "none" ? " bad" : ""}`, title: `how ${agent} logs in on ${host.host}`,
            text: `${agent}: ${how === "none" ? "no login" : how}` })) : h("span", { class: "faint", text: "login: not needed" })]);
      }
      el.appendChild(row);
    }
    return el;
  }

  /** A promotion run's badge: which stage goes where, and whether it waits for people. */
  function promotionBadge(run) {
    const p = run && run.promotion;
    if (!p) return null;
    const what = `promote ${p.from} → ${p.to}`;
    const state = p.dry_run ? "dry run" : (p.state === "waiting for approval" ? "waiting for approval" : p.state);
    return h("span", { class: `badge promote${run.status === "waiting" ? " waiting" : ""}`, title: p.why || what,
      text: `${what} · ${p.changes} change${p.changes === 1 ? "" : "s"}${p.refused ? `, ${p.refused} refused` : ""} · ${state}` });
  }

  function outcomeBadge(run) {
    const o = run.outcome || {};
    if (run.usage && run.usage.stopped) return limitBadge(run);
    if (run.budget && run.budget.stopped) return budgetBadge(run);
    if (run.status === "handed-over") {
      return h("span", { class: "badge handed-over", title: handoverText(o), text: "handed to a person" });
    }
    if (o.ship === "merge" && o.shipped) return h("span", { class: "badge good", text: "merged" });
    if (o.ship === "deploy" && o.shipped) return h("span", { class: "badge good", text: "deployed" });
    if (o.ship === "handoff") return h("span", { class: "badge warn", text: "needs human" });
    if (o.ship === "pr") return h("span", { class: "badge info", text: "PR" });
    if (o.ship) return h("span", { class: "badge", text: o.ship });
    return null;
  }

  /** A check's depth: full plain, targeted and smoke marked (they ran fewer tests than the whole suite). */
  function depthPill(depth) {
    return depth ? h("span", { class: `depth-pill d-${depth}`, title: depth === "full" ? "the whole suite ran"
      : `${depth}: fewer tests than the whole suite ran; the full suites are proven per batch`, text: depth }) : null;
  }

  /** A run a batch bisected a failure to: "broke the batch". */
  function brokeBatchBadge(run) {
    const b = run && run.broke_batch;
    if (!b) return null;
    return h("span", { class: "badge bad broke-batch-badge",
      title: `the full suites on ${b.branch} failed in batch ${b.batch}${(b.failing || []).length ? `: ${b.failing.join(", ")}` : ""}${b.fix_run ? `; fix run ${b.fix_run}` : ""}`,
      text: "broke the batch" });
  }

  /** "about 9 min", "under a minute", "no data yet": a level's typical check time. */
  function typicalMinutes(minutes) {
    if (minutes === null || minutes === undefined) return "no data yet";
    return minutes < 1 ? "under a minute" : `about ${Math.round(minutes)} min`;
  }

  /** An ISO time as "2026-11-16 14:07 (2 d ago)". */
  function isoWhen(value) {
    const epoch = Date.parse(value || "") / 1000;
    return isFinite(epoch) ? `${fmt.time(epoch)} (${fmt.ago(epoch)})` : (value || "—");
  }

  const testingChoice = new Map();   // layer key -> the level picked on the panel, not applied yet
  const testingNotes = new Map();    // layer key -> {text, error}: the last answer, kept when the page reloads

  /** The Layer page's Testing panel: the three levels (light = smoke, standard = targeted, heavy = full) with
   * their typical minutes and a switch (the local setting), each command's miss rate, and per stage or default
   * branch the batch state with "Run the full suites now". */
  function testingPanel(layer, reload) {
    const t = layer.testing;
    if (!t) return null;
    const key = layer.key;
    const last = testingNotes.get(key);
    const note = h("span", { class: `testing-note faint${last && last.error ? " error" : ""}`, role: "status", text: last ? last.text : "" });
    const show = (text, error) => {
      testingNotes.set(key, { text, error });
      for (const n of new Set([note, ...document.querySelectorAll(".testing-panel .testing-note")])) { n.textContent = text; n.classList.toggle("error", error); }
    };
    let picked = testingChoice.get(key) || t.level;
    const apply = h("button", { type: "button", class: "btn primary testing-apply", text: "Apply", disabled: !t.writable });
    const levels = h("div", { class: "testing-levels", role: "radiogroup", "aria-label": "testing level" });
    const mark = () => {
      for (const b of levels.children) {
        b.classList.toggle("picked", b.dataset.level === picked);
        b.setAttribute("aria-checked", b.dataset.level === picked ? "true" : "false");
      }
      apply.disabled = !t.writable || picked === t.level;   // nothing to change; Reset goes back to the layer file
    };
    for (const l of t.levels || []) {
      const allowed = (t.allowed || {})[l.level] || { ok: true, why: "" };
      levels.appendChild(h("button", { type: "button", role: "radio", class: `testing-level${l.level === t.level ? " current" : ""}`,
        dataset: { level: l.level }, disabled: !t.writable || !allowed.ok,
        title: allowed.ok ? `${l.level}: each run's checks at depth ${l.depth}` : allowed.why,
        onclick: () => { picked = l.level; testingChoice.set(key, l.level); mark(); } },
        h("b", { text: l.level }), depthPill(l.depth), h("span", { class: "minutes", text: typicalMinutes(l.minutes) })));
    }
    mark();
    const send = async (body, button) => {
      button.disabled = true;
      try {
        await api.post("/api/testing", { layer: key, ...body });
        testingChoice.delete(key);
        show(body.reset ? "reset: runs started from now on use the layer file's level" : "saved; applies to runs started from now on", false);
        reload();
      } catch (err) {
        show(String(err.message || err), true);
        button.disabled = false;
      }
    };
    apply.addEventListener("click", () => send({ level: picked }, apply));
    const reset = t.local ? h("button", { type: "button", class: "btn testing-reset", text: "Reset", disabled: !t.writable,
      title: "drop the local setting: runs use the layer file's level again", onclick: (e) => send({ reset: true }, e.target) }) : null;
    const policy = t.policy || {};
    const rhythm = [policy.batchEvery ? `every ${policy.batchEvery} landings` : "", policy.batchAfterHours ? `after ${policy.batchAfterHours} h` : ""].filter(Boolean).join(" or ");
    const commands = (t.commands || []).length ? h("div", { class: "table-wrap" }, h("table", { class: "testing-commands" },
      h("thead", {}, h("tr", {}, ["command", "forms", "targeted runs", "misses", "miss rate", ""].map((label) => h("th", { text: label })))),
      h("tbody", {}, t.commands.map((c) => h("tr", { dataset: { cmd: c.cmd } },
        h("td", { class: "mono", text: c.cmd }), h("td", {}, c.forms.map((f) => depthPill(f))),
        h("td", { class: "num", text: String(c.targeted) }), h("td", { class: "num", text: String(c.misses) }),
        h("td", { class: "num", title: Object.entries(c.by_strategy || {}).map(([s, v]) => `${s}: ${v.misses} of ${v.targeted} missed`).join("\n"),
          text: c.rate === null || c.rate === undefined ? "—" : `${c.rate}%` }),
        h("td", {}, c.fallback ? h("span", { class: "pill-fallback", title: `the miss rate is above ${policy.maxMissPercent}%: this command runs its full form until it falls`,
          text: "runs full" }) : null)))))) : null;
    const batches = (t.batches || []).map((b) => {
      const lb = b.last;
      const runLink = (id) => h("a", { class: "mono", href: `#/run/${enc(key)}/${enc(id)}`, text: id });
      const start = h("button", { type: "button", class: "btn batch-run", text: "Run the full suites now", disabled: !(t.batch || {}).enabled,
        title: (t.batch || {}).enabled ? `start the kit workflow verify-batch on ${b.branch}` : (t.batch || {}).why });
      start.addEventListener("click", async () => {
        start.disabled = true;
        try {
          const answer = await api.post("/api/batch", { layer: key, ...(b.stage ? { stage: b.stage } : {}) });
          go(answer.url);
        } catch (err) {
          show(String(err.message || err), true);
          start.disabled = false;
        }
      });
      const state = !lb ? h("span", { class: "faint", text: "no batch yet" })
        : h("span", { class: `batch-${lb.status}`, text: lb.status === "green" ? "✓ green" : "✗ red" });
      const facts = lb ? [
        h("span", { class: "dim", text: `${lb.depth || "full"} on ${String(lb.head || "").slice(0, 7) || "?"}, ${isoWhen(lb.at)}` }),
        lb.run ? h("span", {}, "batch ", runLink(lb.run)) : null,
        h("span", { class: "dim", text: `${(lb.delivered || []).length} change${(lb.delivered || []).length === 1 ? "" : "s"} proven` })] : [];
      const red = lb && lb.status === "red" ? h("div", { class: "batch-culprit" },
        h("span", {}, "culprit ", lb.culprit_run ? runLink(lb.culprit_run) : h("span", { class: "mono", text: lb.culprit || "not found (no failing commit: a flaky test?)" })),
        lb.fix_run ? h("span", {}, " · fix run ", runLink(lb.fix_run)) : null,
        (lb.failing || []).length ? h("span", { class: "mono dim", text: ` · ${lb.failing.join(", ")}` }) : null) : null;
      const since = b.delivered_since || [];
      return h("div", { class: "batch-row", dataset: { stage: b.stage || "", branch: b.branch } },
        h("div", { class: "batch-head" }, h("b", { text: b.stage || "default branch" }), h("span", { class: "mono dim", text: b.branch }), state, ...facts,
          h("span", { class: "spacer" }), start),
        red,
        h("div", { class: "batch-next dim" }, `landed since: ${since.length}`, since.length ? [" (", since.slice(0, 8).flatMap((id, i) => [i ? ", " : "", runLink(id)]),
          since.length > 8 ? ` … and ${since.length - 8} more` : "", ")"] : null, ` · next batch: ${b.next}`));
    });
    return h("div", { class: "card testing-panel", dataset: { layer: key } },
      h("div", { class: "card-head" }, h("h3", { text: "Testing" }),
        h("span", { class: "dim", text: "how deep each run's checks go; the full suites are proven per batch" }), h("span", { class: "spacer" }),
        h("span", { class: "testing-source", text: `level ${t.level} · from the ${t.source}` })),
      t.note ? h("div", { class: "testing-undeclared", text: t.note }) : null,
      h("div", { class: "testing-switch" }, levels, h("span", { class: "testing-actions" }, apply, reset, note)),
      t.error ? h("div", { class: "why error", text: t.error }) : null,
      !t.writable && t.why ? h("div", { class: "testing-why", text: t.why }) : null,
      t.declared ? h("div", { class: "faint testing-policy", text: `layer file: ${t.layer_depth} per run, ${policy.onStage || "full"} per batch${rhythm ? `, a batch ${rhythm}` : ", no batch rhythm"}; applies to runs started from now on` }) : null,
      commands,
      batches.length ? h("div", { class: "testing-batches" }, h("h4", { text: "Batches" }), batches) : null);
  }

  const reviewLimitTyped = new Map();   // "layer/option" -> the limit typed on the card, not applied yet
  const reviewPolicyNotes = new Map();  // layer key -> {text, error}: the last answer, kept when the page reloads

  /** The handover reasons of a run in words: a stop for size reads "diff N lines > limit M (review option ID),
   * F files changed" (outcome.size_stop) instead of diff-too-large:N>M. */
  function handoverText(outcome) {
    const o = outcome || {};
    return (o.handover || []).map((r) => (o.size_stop && /^diff-too-large:/.test(r) ? o.size_stop.text : r)).join(", ");
  }

  /** The Layer page's "Ship without review" card: each auto review option with what it ships by, its diff limit,
   * its allowed classes and its required checks, where each value comes from, and a form that overrides the
   * limit on this machine (the local setting agents/settings/review.json) after a confirmation. */
  function reviewPolicyPanel(layer, reload) {
    const view = layer.review_policy;
    if (!view || !(view.options || []).length) return null;
    const key = layer.key;
    const last = reviewPolicyNotes.get(key);
    const note = h("span", { class: `review-policy-note faint${last && last.error ? " error" : ""}`, role: "status", text: last ? last.text : "" });
    const show = (text, error) => {
      reviewPolicyNotes.set(key, { text, error });
      for (const n of new Set([note, ...document.querySelectorAll(".review-policy .review-policy-note")])) { n.textContent = text; n.classList.toggle("error", error); }
    };
    const sourced = (value, source) => [h("span", { class: "value", text: value }), h("span", { class: "source faint", text: source })];
    const list = (items) => ((items || []).length ? items.join(", ") : "none");
    const rows = view.options.map((o) => {
      const m = o.maxDiffLines;
      const typedKey = `${key}/${o.id}`;
      const input = h("input", { type: "number", class: "limit-input", min: String(view.min), max: String(view.max), step: "1",
        value: reviewLimitTyped.has(typedKey) ? reviewLimitTyped.get(typedKey) : String(m.value), "aria-label": `max diff lines of ${o.id}`,
        disabled: !view.writable });
      const who = h("input", { type: "text", class: "limit-who", placeholder: "your name", maxlength: "80", "aria-label": "your name",
        value: localStorage.getItem("al.settle.who") || "", disabled: !view.writable });
      const apply = h("button", { type: "button", class: "btn primary limit-apply", text: "Apply" });
      const typed = () => (/^\d+$/.test(input.value.trim()) ? Number(input.value.trim()) : NaN);
      const mark = () => {
        const n = typed();
        apply.disabled = !view.writable || !(n >= view.min && n <= view.max) || n === m.value || !who.value.trim();
      };
      input.addEventListener("input", () => { reviewLimitTyped.set(typedKey, input.value); mark(); });
      who.addEventListener("input", mark);
      mark();
      const send = async (body, button, saved) => {
        button.disabled = true;
        try {
          await api.post("/api/review-limit", { layer: key, option: o.id, ...body });
          reviewLimitTyped.delete(typedKey);
          show(saved, false);
          reload();
        } catch (err) {
          show(String(err.message || err), true);
          button.disabled = false;
        }
      };
      apply.addEventListener("click", async () => {
        const n = typed();
        const yes = await confirmDialog(`Change the ship-without-review limit of ${o.id}?`,
          `Runs of this layer reviewed by ${o.id} will ship without a person up to ${n} changed lines (declared: ${m.declared}). `
          + "It applies on this machine to every gate from now on, until you reset it. The checks, the review and the other rules stay as they are.",
          `Set to ${n}`);
        if (!yes) return;
        localStorage.setItem("al.settle.who", who.value.trim());
        send({ limit: n, who: who.value.trim() }, apply, "saved; applies to every gate from now on");
      });
      const reset = m.local !== null && m.local !== undefined ? h("button", { type: "button", class: "btn limit-reset", text: "Reset",
        disabled: !view.writable, title: "drop the local override: the declared limit applies again" }) : null;
      if (reset) {
        reset.addEventListener("click", async () => {
          const yes = await confirmDialog(`Reset the limit of ${o.id}?`, `The declared limit ${m.declared} applies again.`, "Reset");
          if (yes) send({ reset: true }, reset, "reset: the declared limit applies again");
        });
      }
      const set = m.set || {};
      const source = m.source === "local override"
        ? `local override${set.who ? ` by ${set.who}` : ""}${set.at ? `, ${isoWhen(set.at)}` : ""}; declared ${m.declared} (${m.declared_source})`
        : m.source;
      return h("tr", { dataset: { option: o.id } },
        h("td", { class: "mono", text: o.id }),
        h("td", {}, sourced(o.ship.value, o.ship.source)),
        h("td", { class: "limit-cell" },
          h("div", {}, h("b", { class: "limit-value num", text: String(m.value) }), " ", h("span", { class: "limit-source source faint", text: source })),
          m.ignored ? h("div", {}, h("span", { class: "badge warn limit-ignored", text: `local override ${m.local} not read by this layer's gate` })) : null,
          h("div", { class: "limit-form" }, input, who, apply, reset)),
        h("td", {}, sourced(list(o.allowedClasses.value), o.allowedClasses.source)),
        h("td", {}, sourced(list(o.requireChecks.value), o.requireChecks.source)));
    });
    return h("div", { class: "card review-policy", dataset: { layer: key } },
      h("div", { class: "card-head" }, h("h3", { text: "Ship without review" }),
        h("span", { class: "dim", text: "a run of these review options ships with no person when every rule holds; a larger diff goes to a person" }),
        h("span", { class: "spacer" }), note),
      h("div", { class: "table-wrap" }, h("table", { class: "review-policy-options" },
        h("thead", {}, h("tr", {}, ["review option", "ships by", "max diff lines", "allowed classes", "required checks"].map((label) => h("th", { text: label })))),
        h("tbody", {}, rows))),
      !view.writable && view.why ? h("div", { class: "why", text: view.why }) : null,
      view.error ? h("div", { class: "why error", text: view.error }) : null);
  }

  /** The optional password login: `on` when the server has a password (GET /api/session says
   * {"login": true}); then the Log out button shows, and a 401 sends the browser to /login. */
  const session = {
    on: false,
    probed: 0,
    gone() { location.assign("/login"); },
    async init() {
      let data = null;
      try { data = await api("/api/session"); } catch (_err) { return; }
      if (!data || data.login !== true) return;
      session.on = true;
      const button = document.getElementById("logout-button");
      if (!button) return;
      button.hidden = false;
      button.addEventListener("click", async () => {
        try { await api.post("/api/logout", {}); } catch (_err) { /* leave anyway */ }
        session.gone();
      });
    },
    async probe() {
      if (!session.on || Date.now() - session.probed < 5000) return;
      session.probed = Date.now();
      try {
        const response = await fetch("/api/session", { credentials: "same-origin", cache: "no-store" });
        if (response.status === 401) session.gone();
      } catch (_err) { /* the server is down: the stream reconnects */ }
    },
  };

  const voiceEnableNotes = new Map();   // layer key -> {text, error, href, link, notice}: the last status, kept when the page re-renders

  /** The confirm step of Enable voice, built like confirmAction: what it runs, what it changes and (a layer
   * whose definition reaches its default branch only by promotion) the notice that it takes effect with the
   * next promotion. Confirm posts the preview's nonce; `done(answer)` gets the job or the started run. An
   * error stays in the dialog. */
  function voiceEnableDialog(layer, preview, done) {
    const overlay = document.getElementById("overlay");
    const close = () => { overlay.hidden = true; clear(overlay); };
    const status = h("div", { class: "dim", "data-role": "preview-status" });
    const confirm = h("button", { type: "button", class: "btn primary", "data-role": "confirm", text: "Confirm" });
    const cancel = h("button", { type: "button", class: "btn", "data-role": "cancel", text: "Cancel", onclick: close });
    confirm.addEventListener("click", async () => {
      confirm.disabled = true;
      try {
        const answer = await api.post("/api/voice/enable", { layer: layer.key, confirm: preview.nonce });
        close();
        done(answer);
      } catch (error) {
        status.className = "why error";
        status.textContent = error.message;
        confirm.disabled = false;
      }
    });
    replace(overlay, h("div", { class: "panel action-confirm voice-enable-confirm", dataset: { layer: layer.key }, onclick: (e) => e.stopPropagation() },
      h("div", { class: "card-head" }, h("h3", { text: `Enable voice for ${layer.key}` }), h("span", { class: "spacer" }), cancel),
      h("div", { class: "dim", text: "the dashboard's voice helper: (voice kokoro) in the layer's agentic.rkt" }),
      h("h4", { text: "It runs" }), h("div", { class: "commands" }, (preview.commands || []).map((line) => h("code", { class: "cmd", text: line }))),
      h("h4", { text: "It changes" }), h("ul", { class: "writes" }, (preview.writes || []).map((path) => h("li", { class: "mono", text: path }))),
      preview.notice ? h("div", { class: "why voice-enable-notice", text: preview.notice }) : null,
      status, h("div", { class: "actions-row" }, confirm, cancel)));
    overlay.hidden = false;
    overlay.onclick = close;
  }

  /** The Enable voice action of a layer without (voice …) (`layer.voice.enable`): a button (disabled, with
   * why and the command to run by hand, when it is unavailable), the confirm step, then the job's progress
   * and result (direct) or the started run and its notice (promotion). `reload` runs when voice is on. */
  function voiceEnable(layer, reload) {
    const enable = (layer.voice || {}).enable;
    if (!enable) return null;
    const key = layer.key;
    const statusEl = h("span", { class: "voice-enable-status", role: "status" });
    const paint = (note) => {
      voiceEnableNotes.set(key, note);
      for (const el of new Set([statusEl, ...document.querySelectorAll(`.voice-enable[data-layer="${CSS.escape(key)}"] .voice-enable-status`)])) {
        el.classList.toggle("error", !!note.error);
        replace(el, note.text, note.href ? " " : null, note.href ? h("a", { href: note.href, text: note.link || note.href }) : null,
          note.notice ? h("span", { class: "dim", text: ` ${note.notice}` }) : null);
      }
    };
    const button = h("button", { type: "button", class: "btn voice-enable-button", text: "Enable voice",
      disabled: !enable.available, title: enable.available ? `runs ${enable.command} after a confirm step` : enable.why });
    const follow = async (answer) => {
      if (answer.job) {
        const href = `#/job/${enc(answer.job)}`;
        paint({ text: `enabling voice… (job ${answer.job})`, href, link: "the job" });
        const job = await waitForJob(answer.job, (current) => {
          const running = (current.steps || []).find((s) => s.status === "running");
          if (current.status === "running") paint({ text: `enabling voice… (job ${answer.job}${running ? `: ${running.name}` : ""})`, href, link: "the job" });
          return current.status !== "running";
        }, 3700000);
        if (job.status === "passed") {
          paint({ text: "voice is enabled" });
          reload();
          voiceDock.sync();
        } else {
          paint({ text: `enabling voice failed: ${job.reason || job.status}`, error: true, href, link: "the job" });
        }
      } else if (answer.run_id) {
        paint({ text: `run ${answer.run_id} started`, href: answer.url, link: "open the run", notice: answer.notice || "" });
      }
    };
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        const preview = await api.post("/api/voice/enable", { layer: key });
        voiceEnableDialog(layer, preview, (answer) => { follow(answer).catch((error) => paint({ text: `enabling voice failed: ${error.message}`, error: true })); });
      } catch (error) {
        paint({ text: error.message, error: true });
      } finally {
        button.disabled = !enable.available;
      }
    });
    const last = voiceEnableNotes.get(key);
    const out = h("span", { class: "voice-enable", dataset: { layer: key } }, button,
      enable.available ? null : h("code", { class: "cmd", text: enable.command }), statusEl);
    if (last) paint(last);
    return out;
  }

  /** The Layer page's Voice card: the dashboard's voice helper of this layer: off (with Enable voice), or
   * declared and whether it can be used, and the setup command when the models are not set up. */
  function voicePanel(layer, reload) {
    const v = layer.voice;
    if (!v) return null;
    return h("div", { class: "card voice-settings", dataset: { layer: layer.key } },
      h("div", { class: "card-head" }, h("h3", { text: "Voice" }),
        h("span", { class: "dim", text: "the dashboard's voice helper ((voice kokoro) in agentic.rkt)" })),
      v.declared
        ? h("div", { class: "voice-settings-state" }, h("span", { class: "badge", text: "declared" }), " ",
          v.available ? h("span", { class: "badge ok", text: "available" }) : h("span", { class: "dim", text: v.why || v.off || "" }),
          v.not_set_up && v.setup ? h("code", { class: "cmd", text: v.setup }) : null)
        : h("div", { class: "voice-settings-state" }, h("span", { class: "badge warn", text: "off" }), " ", voiceEnable(layer, reload)));
  }

  const toolchainNotes = new Map();   // layer key -> {text, error}: the last answer, kept when the page reloads

  /** The Layer page's Toolchain card: this machine's tool directories for the cmds declared
   * #:interpreter (host-tool NAME) (agents/settings/toolchain.json, never committed), each with its state and
   * the cmds that use it, Reset when configured, and a form that sets one. Absent when the layer uses no host
   * tool and the file names none. */
  function toolchainPanel(layer, reload) {
    const view = layer.toolchain;
    if (!view || (!(view.used || []).length && !(view.tools || []).length)) return null;
    const key = layer.key;
    const last = toolchainNotes.get(key);
    const note = h("span", { class: `toolchain-note faint${last && last.error ? " error" : ""}`, role: "status", text: last ? last.text : "" });
    const show = (text, error) => {
      toolchainNotes.set(key, { text, error });
      for (const n of new Set([note, ...document.querySelectorAll(".toolchain-panel .toolchain-note")])) { n.textContent = text; n.classList.toggle("error", error); }
    };
    const send = async (body, button, saved) => {
      button.disabled = true;
      try {
        await api.post("/api/toolchain", { layer: key, ...body });
        show(saved, false);
        reload();
      } catch (err) {
        show(String(err.message || err), true);
        button.disabled = false;
      }
    };
    const configured = new Map((view.tools || []).map((t) => [t.name, t]));
    const names = [...new Set([...(view.used || []).map((u) => u.tool), ...configured.keys()])].sort();
    const rows = names.map((name) => {
      const tool = configured.get(name);
      const cmds = (view.used || []).filter((u) => u.tool === name).map((u) => u.cmd);
      const reset = tool ? h("button", { type: "button", class: "btn toolchain-reset", text: "Reset", disabled: !view.writable,
        title: "drop the entry: its cmds run with the inherited PATH again" }) : null;
      if (reset) reset.addEventListener("click", () => send({ name, reset: true }, reset, `reset: ${name} is not configured`));
      return h("tr", { dataset: { tool: name } },
        h("td", { class: "mono", text: name }),
        h("td", { class: `mono toolchain-dir${tool ? "" : " faint"}`, text: tool ? tool.shown : "not configured" }),
        h("td", {}, tool ? h("span", { class: `toolchain-state${tool.state === "ok" ? "" : " badge warn"}`, text: tool.state })
          : h("span", { class: "toolchain-state faint", text: "inherited PATH" })),
        h("td", { class: "mono", text: cmds.length ? cmds.join(", ") : "—" }),
        h("td", {}, reset));
    });
    const nameInput = h("input", { type: "text", class: "toolchain-name", placeholder: "name", "aria-label": "host tool name",
      value: names.find((n) => !configured.has(n)) || "", disabled: !view.writable });
    const dirInput = h("input", { type: "text", class: "toolchain-dir mono", placeholder: "/path/to/python/bin",
      "aria-label": "directory on this machine", disabled: !view.writable });
    const apply = h("button", { type: "button", class: "btn primary toolchain-apply", text: "Apply" });
    const mark = () => {
      apply.disabled = !view.writable || !/^[a-z0-9][a-z0-9._-]*$/.test(nameInput.value.trim()) || !dirInput.value.trim().startsWith("/");
    };
    nameInput.addEventListener("input", mark);
    dirInput.addEventListener("input", mark);
    mark();
    apply.addEventListener("click", () => {
      const name = nameInput.value.trim();
      send({ name, dir: dirInput.value.trim() }, apply, `saved: ${name} applies to checks started from now on`);
    });
    return h("div", { class: "card toolchain-panel", dataset: { layer: key } },
      h("div", { class: "card-head" }, h("h3", { text: "Toolchain" }),
        h("span", { class: "dim", text: "this machine's tool directories (agents/settings/toolchain.json, never committed)" }),
        h("span", { class: "spacer" }), note),
      h("div", { class: "table-wrap" }, h("table", { class: "toolchain-tools" },
        h("thead", {}, h("tr", {}, ["host tool", "directory", "state", "used by", ""].map((label) => h("th", { text: label })))),
        h("tbody", {}, rows))),
      h("div", { class: "toolchain-form" }, nameInput, dirInput, apply),
      !view.writable && view.why ? h("div", { class: "why", text: view.why }) : null,
      view.error ? h("div", { class: "why error", text: view.error }) : null);
  }

  async function api(path) {
    const response = await fetch(path, { credentials: "same-origin", cache: "no-store" });
    if (!response.ok) {
      if (response.status === 401 && session.on) session.gone();
      throw new Error(`${response.status} ${path}`);
    }
    return response.json();
  }

  /** The dashboard's writes (POST /api/models, POST /api/start): JSON with the X-AL-Dashboard header;
   * throws the server's error, with its status and answer on the error. */
  api.post = async function post(path, body) {
    const response = await fetch(path, { method: "POST", credentials: "same-origin", cache: "no-store",
      headers: { "Content-Type": "application/json", "X-AL-Dashboard": "1" }, body: JSON.stringify(body) });
    let data = null;
    try { data = await response.json(); } catch (_err) { data = null; }
    if (!response.ok) {
      if (response.status === 401 && session.on) session.gone();
      const error = new Error((data && data.error) || `${response.status} ${path}`);
      error.status = response.status;
      error.data = data;
      throw error;
    }
    data = data || {};
    data.httpStatus = response.status;
    return data;
  };

  // static/voice.js (the voice helper panel) builds its nodes with these same helpers
  window.alUi = Object.freeze({ h, api });

  /** Whether a layer's page shows the voice helper panel: the server's `voice.panel` (a layer that declares
   * (voice …) with the dashboard helper on, outside --no-voice / a container); when speech cannot run here
   * the panel says why (not set up: the `al voice NAME setup` command). */
  function voiceShown(voice) {
    return !!(voice && window.alVoice && (voice.panel || voice.available));
  }

  const pageVoiceSlots = new Set();   // the in-page slots (layer page, repository panel): refreshed when the dock opens or closes

  /** The page the person is on, as the voice helper is told about it: the route (view, layer, run, step,
   * repository), the list's filter, the selected row and the selected text (not text inside the dock). The
   * server builds what the helper sees from its own data; nothing of the page itself is sent. */
  function pageDescriptor() {
    const route = parseRoute();
    const parts = route.parts;
    const view = route.view;
    let selection = "";
    try {
      const sel = window.getSelection();
      const dock = document.getElementById("voice-dock");
      const inDock = sel && sel.anchorNode && dock && dock.contains(sel.anchorNode);
      selection = sel && !inDock ? String(sel).slice(0, 1000) : "";
    } catch (_error) { selection = ""; }
    const params = {};
    for (const [key, value] of Object.entries(route.params || {})) if (value) params[key] = String(value).slice(0, 200);
    return {
      view,
      layer: view === "layer" || view === "run" ? parts[1] || "" : view === "runs" ? params.layer || "" : "",
      run: view === "run" ? parts[2] || "" : "",
      step: view === "run" && parts[3] === "step" ? parts[4] || "" : "",
      repo: view === "repo" ? parts[1] || "" : "",
      params,
      selected: current && current.pageState ? current.pageState().selected || "" : "",
      selection,
    };
  }

  /** Where the voice dock's helper sends the person: back in the history, or to a route the server built
   * (`#/…`); anything else is ignored. The dock tells the server whether there is an earlier dashboard
   * entry (`back` in each turn); when there is none, the server answers the home page's hash, not `back`. */
  function voiceNavigate(nav) {
    if (!nav || typeof nav !== "object") return;
    if (nav.back === true) history.back();
    else if (typeof nav.hash === "string" && nav.hash.startsWith("#/")) go(nav.hash);
  }

  /** The voice panel of a page: mounts once per (layer, repository) and survives the page's re-renders.
   * A page slot (not `docked`) stands back while the voice dock is open, so one panel is live (and holds
   * the microphone) at a time; `refresh()` shows again what was last asked for. */
  function voiceSlot(docked = false) {
    const host = h("div", { class: "voice-host" });
    let mounted = null, mountedKey = "", last = null;
    const slot = {
      host,
      show(voice, layerKey, repoKey, sure, page) {
        last = [voice, layerKey, repoKey, sure, page];
        // a function repository (the dock's) is read on every turn: it does not remount the panel
        const keyed = typeof repoKey === "function" ? "" : repoKey;
        const wanted = (!docked && voiceDock.isOpen()) ? "" : voiceShown(voice) ? `${layerKey}|${keyed || ""}` : "";
        if (wanted === mountedKey) return;
        if (mounted) mounted.destroy();
        mounted = null;
        mountedKey = wanted;
        clear(host);
        // the dock's panel says an opening line about each page it opens on; a page's own panel does not
        if (wanted) mounted = window.alVoice.panel(host, { layer: layerKey, repo: repoKey || "", sure, page: page || pageDescriptor, opening: docked, navigate: docked ? voiceNavigate : undefined });
      },
      refresh() { if (last) slot.show(...last); },
      pageChanged() { if (mounted && mounted.pageChanged) mounted.pageChanged(); },
      destroy() { if (mounted) mounted.destroy(); mounted = null; mountedKey = ""; last = null; pageVoiceSlots.delete(slot); },
    };
    if (!docked) pageVoiceSlots.add(slot);
    return slot;
  }

  /** The voice helper in a dock, reachable from the top bar's microphone button on every page (key `v`).
   * The dock is not part of a view, so it survives navigation. It opens in General (layer "*": every layer,
   * the server's host lends its voice) whenever the server offers it; else, or when the person picks a layer,
   * the layer's conversation (the one the layer page uses) with the page's repository, read on every turn,
   * else the server uses the layer's own repository; and it tells the panel whether the person chose that
   * layer. It tells the panel when the page changes. While it is open the page slots stand back: one live panel. */
  const voiceDock = (() => {
    const LAYER_KEY = "al.voice.layer";
    const button = document.getElementById("voice-button");
    const dock = document.getElementById("voice-dock");
    const slot = voiceSlot(true);
    let open = false, chosen = "", listed = "", shown = false;
    let sure = false;                    // did the person choose the layer (its page, or the picker), or did the dock?

    // voice.js loads after this file: window.alVoice is read here, at event time, never at load
    function layers() { return window.alVoice ? store.layers.filter((l) => l.voice && l.voice.declared) : []; }
    /** General mode as the server offers it ({enabled, host, why}). */
    function general() { return (window.alVoice && store.voiceGeneral) || { enabled: false }; }
    const GENERAL = "*";

    function pick(list) {
      if (general().enabled) { sure = true; return GENERAL; }   // General is the default mode
      const has = (key) => !!key && list.some((l) => l.key === key);
      const route = parseRoute();
      const onPage = (route.view === "layer" || route.view === "run") ? route.parts[1] : "";
      sure = has(onPage);
      if (sure) return onPage;
      let stored = "";
      try { stored = localStorage.getItem(LAYER_KEY) || ""; } catch (_error) { stored = ""; }
      if (has(stored)) return stored;
      const first = list.find((l) => voiceShown(l.voice)) || list[0];
      return first ? first.key : "";
    }

    /** The layers offered Enable voice (and whether it is available), as part of what the dock lists. */
    function offKeys() {
      return (store.layers || []).filter((l) => l.voice && l.voice.enable)
        .map((l) => `|-${l.key}:${l.voice.enable.available ? 1 : 0}`).join("");
    }

    /** The repository of the current page (#/repo/KEY), read when the panel makes a request. */
    function pageRepo() { const r = parseRoute(); return r.view === "repo" ? r.parts[1] || "" : ""; }

    function render() {
      const list = layers();
      const g = general().enabled;
      if (!(chosen === GENERAL ? g : list.some((l) => l.key === chosen))) chosen = pick(list);
      const layer = chosen === GENERAL ? null : list.find((l) => l.key === chosen);
      if (chosen !== GENERAL && !layer) return;
      const options = [...(g ? [{ value: GENERAL, text: "General" }] : []), ...list.map((l) => ({ value: l.key, text: l.key }))];
      let chooser;
      if (options.length > 1) {
        chooser = h("select", { class: "voice-dock-layer", "aria-label": "Layer" },
          options.map((o) => h("option", { value: o.value, text: o.text, selected: o.value === chosen })));
        chooser.value = chosen;
        chooser.addEventListener("change", () => {
          chosen = chooser.value;
          sure = true;
          try { localStorage.setItem(LAYER_KEY, chosen); } catch (_error) { /* private mode: not remembered */ }
          render();
          const again = dock.querySelector(".voice-dock-layer");
          if (again) again.focus();
        });
      } else {
        chooser = h("span", { class: "mono dim", text: chosen === GENERAL ? "General" : chosen });
      }
      const head = h("div", { class: "voice-dock-head" }, h("h3", { text: "Voice helper" }), chooser, h("span", { class: "spacer" }),
        h("button", { type: "button", class: "toggle voice-dock-close", "aria-label": "Close the voice helper", text: "close  esc", onclick: () => close() }));
      shown = chosen === GENERAL || voiceShown(layer.voice);
      let body;
      if (chosen === GENERAL) {           // the panel reads General's own status (/api/voice/status?layer=*)
        slot.show({ panel: true, available: true }, GENERAL, pageRepo, () => true, pageDescriptor);
        body = slot.host;
      } else if (shown) {
        slot.show(layer.voice, chosen, pageRepo, () => sure, pageDescriptor);   // the helper asks "which layer" when the dock picked it
        body = slot.host;                // re-attached, not rebuilt: the mounted panel keeps its conversation
      } else {
        slot.show(null);
        body = h("div", { class: "voice-dock-off", role: "status", text: layer.voice.off || layer.voice.why || "voice is off for this layer" });
      }
      // the layers without voice, each with its Enable voice (the mic button's own rule is unchanged)
      const off = (store.layers || []).filter((l) => l.voice && l.voice.enable);
      const enableList = off.length ? h("details", { class: "voice-dock-enable" },
        h("summary", { text: `${off.length} layer${off.length === 1 ? "" : "s"} without voice` }),
        off.map((l) => h("div", { class: "voice-dock-enable-row", dataset: { layer: l.key } },
          h("span", { class: "mono", text: l.key }), voiceEnable(l, () => voiceDock.sync())))) : null;
      replace(dock, head, enableList, body);
      dock.dataset.layer = chosen;
      listed = options.map((o) => o.value).join("|") + offKeys();
    }

    function openDock() {
      const list = layers();
      if (open || !(list.length || general().enabled)) return;
      open = true;                       // before the page slots are refreshed: they stand back
      chosen = pick(list);
      render();
      dock.hidden = false;
      button.setAttribute("aria-expanded", "true");
      for (const s of [...pageVoiceSlots]) s.refresh();
      const target = dock.querySelector(".voice-talk:not(:disabled)") || dock.querySelector(".voice-dock-layer") || dock.querySelector(".voice-dock-close");
      if (target) target.focus();
    }

    function close() {
      if (!open) return;
      const inside = dock.contains(document.activeElement);
      slot.destroy();                    // stops playback and closes the microphone
      clear(slot.host);
      clear(dock);
      dock.hidden = true;
      delete dock.dataset.layer;
      open = false;
      chosen = "";
      button.setAttribute("aria-expanded", "false");
      for (const s of [...pageVoiceSlots]) s.refresh();
      if (inside) button.focus();
    }

    function sync() {
      const list = layers();
      const g = general().enabled;
      button.hidden = !(g || list.length);
      if (!open) return;
      const layer = list.find((l) => l.key === chosen);
      if (chosen === GENERAL ? !g && !list.length : !layer) { close(); return; }
      if (chosen === GENERAL && !g) { chosen = ""; render(); return; }
      const keys = [...(g ? [GENERAL] : []), ...list.map((l) => l.key)].join("|") + offKeys();
      if (keys !== listed || (layer && voiceShown(layer.voice) !== shown)) render();
    }

    /** The person went to another page: the open panel tells the server (and says the opening about it). */
    function pageChanged() { if (open) slot.pageChanged(); }

    return { isOpen: () => open, open: openDock, close, toggle: () => (open ? close() : openDock()), sync, pageChanged, el: dock, button };
  })();

  const modelNotes = new Map();   // layer key -> {text, error}: the last answer, kept when the block is rebuilt

  /** One layer's block of the "Models" panel: which agent CLI runs its claude-code agents (with a
   * confirmation), which model each tier means, why, and a switch. */
  function modelsPanel(layer) {
    const m = layer.models || { tiers: [], known: [], writable: false, why: "", error: "" };
    const last = modelNotes.get(layer.key);
    const note = h("div", { class: `model-note faint${last && last.error ? " error" : ""}`, text: last ? last.text : "" });
    const el = h("div", { class: "models-panel", dataset: { layer: layer.key } },
      h("div", { class: "name" }, h("a", { href: `#/layer/${enc(layer.key)}`, text: layer.name || layer.key })));
    // the live update can rebuild this block while the POST is in flight: write the answer to every
    // note of this layer in the document (the rebuilt one), not only to this block's own
    const show = (text, error) => {
      modelNotes.set(layer.key, { text, error });
      const live = [...document.querySelectorAll(".models-panel .model-note")]
        .filter((n) => n.closest(".models-panel").dataset.layer === layer.key);
      for (const n of new Set([note, ...live])) { n.textContent = text; n.classList.toggle("error", error); }
    };
    const send = async (body, button) => {
      button.disabled = true;
      note.textContent = "";
      note.classList.remove("error");
      try {
        const answer = await api.post("/api/models", { layer: layer.key, ...body });
        show(answer.note || "saved; applies to runs started from now on", false);
      } catch (err) {
        show(String(err.message || err), true);
      } finally {
        button.disabled = false;
      }
    };
    {
      const current = m.agent || "claude-code";
      const select = h("select", { "aria-label": "agent CLI", disabled: !m.writable },
        (m.agents || ["claude-code", "grok", "pi"]).map((id) => h("option", { value: id, text: id, selected: id === current })));
      const apply = h("button", { class: "btn apply", text: "Apply", disabled: !m.writable });
      apply.addEventListener("click", async () => {
        const value = select.value;
        if (value === current) return;
        const yes = await confirmDialog(`Run ${layer.name || layer.key}'s agent steps on ${value}?`,
          value === "grok"
            ? "Runs started from now on run every claude-code agent step on the grok CLI. Runs in flight keep theirs. The usage-limit fallback is unchanged."
            : value === "pi"
              ? "Runs started from now on run every claude-code agent step on the pi CLI (a local model such as Qwen4 by default, started on demand). pi runs on the host: environments that put the agent in a container refuse it. Runs in flight keep theirs."
              : "Runs started from now on use the claude CLI again.",
          "Switch");
        if (yes) await send({ agent: value, confirm: true }, apply);
      });
      el.appendChild(h("div", { class: "tier-row", dataset: { tier: "agent" } },
        h("span", { class: "tier", text: "agent" }),
        h("span", { class: "current mono", text: current }),
        h("span", { class: "source", text: m.agent_source || "default" }),
        h("span", { class: "controls" }, select, apply)));
    }
    for (const t of m.tiers || []) {
      const known = m.known || [];
      const chain = Array.isArray(t.chain) && t.chain.length > 1 ? t.chain : null;   // a chain of pi models
      const custom = !!chain || !known.includes(t.model);
      const select = h("select", { "aria-label": `model of tier ${t.tier}`, disabled: !m.writable },
        known.map((id) => h("option", { value: id, text: id, selected: !custom && id === t.model })),
        h("option", { value: "", text: "custom…", selected: custom }));
      const input = h("input", { type: "text", class: "mono", placeholder: "model id, or ids separated by commas",
        "aria-label": `custom model id of tier ${t.tier}`,
        value: chain ? chain.join(",") : custom ? t.model || "" : "", disabled: !m.writable, hidden: !custom });
      select.addEventListener("change", () => { input.hidden = select.value !== ""; if (!input.hidden) input.focus(); });
      const apply = h("button", { class: "btn apply", text: "Apply", disabled: !m.writable });
      apply.addEventListener("click", () => {
        // several comma-separated ids are a chain: pi falls back along it when a provider refuses a call
        const ids = input.value.split(",").map((id) => id.trim()).filter((id) => id);
        const model = select.value || (ids.length > 1 ? ids : ids[0] || "");
        send({ tier: t.tier, model }, apply);
      });
      const reset = t.local ? h("button", { class: "btn reset", text: "Reset", disabled: !m.writable,
        title: "drop the local setting of this tier" }) : null;
      if (reset) reset.addEventListener("click", () => send({ tier: t.tier, reset: true }, reset));
      el.appendChild(h("div", { class: "tier-row", dataset: { tier: t.tier } },
        h("span", { class: "tier", text: t.tier }),
        h("span", { class: "current mono", text: chain ? chain.join(" → ") : t.model || "?" }),
        t.grok ? h("span", { class: "grok-model mono", title: "the model a grok call of this tier uses", text: `→ ${t.grok}` }) : null,
        t.pi ? h("span", { class: "grok-model mono", title: "the model a pi call of this tier uses", text: `→ ${t.pi}` }) : null,
        h("span", { class: "source", text: t.source || "unknown" }),
        h("span", { class: "controls" }, select, input, apply, reset)));
    }
    if (m.error) el.appendChild(h("div", { class: "why error", text: m.error }));
    if (!m.writable && m.why) el.appendChild(h("div", { class: "why", text: m.why }));
    el.appendChild(note);
    el.appendChild(h("div", { class: "faint foot",
      text: "Applies to runs started from now on; runs in flight keep their agent and models. --agent, AL_AGENT, --model and AL_MODELS still win." }));
    return el;
  }

  // ------------------------------------------------------------------------- the stand-in
  const STANDIN_KINDS = ["resume", "restart", "answer", "integrate", "settle", "land", "promote", "retry-job"];
  const STANDIN_MODES = [["off", "a person reads every hand-over"], ["suggest", "it proposes, you answer"],
    ["auto", "it takes the decisions ticked below and proposes the others"]];
  const ASK_STATUSES = ["failed", "died", "handed-over", "waiting"];
  const standinNotes = new Map();    // layer key -> {text, error}: the last answer, kept when the block is rebuilt
  const standinAsked = new Map();    // layer key -> Set of run ids "Handle the items already waiting" asked about
  const standinDrafts = new Map();   // layer key -> {per_run, per_hour}: a limit being typed, kept when the block is rebuilt
  let standinRebuilding = false;     // true while the blocks are replaced: Chrome can fire change and blur on a focused field as it is removed, before it is detached
  const BEYOND_NOTE = "beyond the layer's declaration (local setting)";
  const LIMIT_BOUNDS = { per_run: [1, 20], per_hour: [1, 1000] };   // of a layer's own declaration; a view may carry its own

  /** What a decision does, in a few words: "resume from build", "settle as abandoned", "promote: approve". */
  function actionText(d) {
    if (!d || !d.action) return "";
    if (d.action === "resume" || d.action === "resume-with") return `${d.action}${d.from_step ? ` from ${d.from_step}` : ""}`;
    if (d.action === "settle") return `settle as ${d.settle_as || "?"}`;
    if (d.action === "promote") return `promote: ${d.promote || "?"}`;
    if (d.action === "retry-job") return `retry${d.from_step ? ` from ${d.from_step}` : ""}`;
    return d.action;
  }

  /** May the stand-in be asked about this run? A failed, died, handed-over or waiting run that needs a
   * person and has no suggestion waiting. */
  function askable(run) {
    return run.bucket === "needs-you" && ASK_STATUSES.includes(run.status) && !run.suggestion;
  }

  /** The runs of a layer that waited already when the stand-in was switched on (the loop leaves them). */
  function waitingBefore(layer) {
    const view = layer.standin || {};
    const since = view.since ? Date.parse(view.since) / 1000 : 0;
    return store.runList().filter((r) => r.layer === layer.key && r.bucket === "needs-you" && ASK_STATUSES.includes(r.status)
      && !r.standin_last && (!since || (r.ended || r.last_seen || r.mtime || 0) <= since));
  }

  /** One layer's block of the "Stand-in" panel: its mode, its scope as check boxes, its limits, a pause
   * button, the items that waited already, and its live log. Every change is a POST /api/decider. */
  function standinPanel(layer) {
    const v = layer.standin || { available: false, why: "" };
    const last = standinNotes.get(layer.key);
    const note = h("div", { class: `standin-note faint${last && last.error ? " error" : ""}`, role: "status", text: last ? last.text : "" });
    const el = h("div", { class: "standin-panel", dataset: { layer: layer.key, mode: v.mode || "off" } },
      h("div", { class: "name" }, h("a", { href: `#/layer/${enc(layer.key)}`, text: layer.name || layer.key }),
        v.available && v.paused ? h("span", { class: "badge warn", text: "paused" }) : null));
    if (!v.available) {
      el.appendChild(h("div", { class: "why", text: v.why || "the stand-in is not available for this layer" }));
      return el;
    }
    const show = (text, error) => {
      standinNotes.set(layer.key, { text, error });
      const live = [...document.querySelectorAll(".standin-panel .standin-note")]
        .filter((n) => n.closest(".standin-panel").dataset.layer === layer.key);
      for (const n of new Set([note, ...live])) { n.textContent = text; n.classList.toggle("error", error); }
    };
    const send = async (path, body, done) => {
      store.standinSending = (store.standinSending || 0) + 1;   // the server's "layers" event waits for the answer's line
      try {
        const answer = await api.post(path, { layer: layer.key, ...body });
        show(done(answer), false);
      } catch (err) {
        show(String(err.message || err), true);
      } finally {
        store.standinSending -= 1;
        if (!store.standinSending && store.heldLayers) {
          store.layers = store.heldLayers;
          store.heldLayers = null;
          store.emit("layers");
        }
      }
    };
    const can = !!v.writable;
    // the mode
    const modes = h("div", { class: "standin-modes", role: "radiogroup", "aria-label": "mode of the stand-in" });
    for (const [mode, line] of STANDIN_MODES) {
      const radio = h("input", { type: "radio", name: `standin-mode-${layer.key}`, value: mode, checked: v.mode === mode, disabled: !can });
      radio.addEventListener("change", () => send("/api/decider", { mode }, () => `switched to ${mode}; applies to what stops from now on`));
      modes.appendChild(h("label", { class: `mode-row${v.mode === mode ? " on" : ""}`, dataset: { mode } }, radio,
        h("b", { text: mode }), h("span", { text: ` — ${line}` })));
    }
    const reset = v.source === "local setting" ? h("button", { type: "button", class: "btn reset", text: "Reset", disabled: !can,
      title: "drop the local mode: the layer's declaration applies, else off",
      onclick: () => send("/api/decider", { reset: true }, () => "the local mode is dropped") }) : null;
    el.appendChild(h("div", { class: "standin-row" }, modes,
      h("div", { class: "source faint" }, `from: ${v.source || "default"}`, reset)));
    // the scope
    const offered = v.offered || [], may = v.may || [], never = v.never || [];
    const boxes = [];
    const scope = h("div", { class: "standin-scope" }, h("div", { class: "label faint", text: "alone it may (the others it proposes):" }));
    for (const kind of STANDIN_KINDS.filter((k) => !never.includes(k))) {
      const beyond = !offered.includes(kind);
      const box = h("input", { type: "checkbox", value: kind, checked: may.includes(kind), disabled: !can });
      boxes.push(box);
      box.addEventListener("change", () => send("/api/decider", { may: boxes.filter((b) => b.checked).map((b) => b.value) },
        (answer) => `alone it may: ${((answer.standin || {}).may || []).join(", ") || "nothing"}`));
      scope.appendChild(h("label", { class: `kind-row${beyond ? " beyond" : ""}`, dataset: { kind }, title: beyond ? BEYOND_NOTE : "" }, box,
        h("b", { text: kind }), h("span", { class: "faint", text: ` — ${(v.kinds || {})[kind] || ""}` }),
        beyond ? h("span", { class: "beyond-note", text: BEYOND_NOTE }) : null));
    }
    if (never.length) scope.appendChild(h("div", { class: "never faint", text: `never (neither taken nor proposed): ${never.join(", ")}` }));
    const sourceText = (source) => (source === "local setting" ? "local setting" : source === "layer" ? "layer declaration" : "default");
    scope.appendChild(h("div", { class: "scope-source faint" },
      `from: ${v.may_source === "local setting" || v.may_source === "layer" ? sourceText(v.may_source) : "default (resume only)"}`,
      v.may_source === "local setting" ? h("button", { type: "button", class: "btn reset-may", text: "Reset to the declaration", disabled: !can,
        title: "drop the local list: the layer's declared #:may applies",
        onclick: () => send("/api/decider", { may: null },
          (answer) => `the declaration applies; alone it may: ${((answer.standin || {}).may || []).join(", ") || "nothing"}`) }) : null));
    el.appendChild(scope);
    // limits, pause, counts
    const counts = v.counts || {};
    const pause = h("button", { type: "button", class: "btn pause", text: v.paused ? "Continue" : "Pause", disabled: !can,
      onclick: () => send("/api/decider", { paused: !v.paused }, () => (v.paused ? "it continues" : "paused: it neither acts nor proposes")) });
    el.appendChild(h("div", { class: "standin-row limits" },
      h("span", { class: "limits-text", text: `at most ${v.per_run} actions per run · ${v.per_hour} per hour` }), pause,
      h("span", { class: "counts", text: `handled today ${counts.today || 0} · waiting on you ${counts.waiting || 0}` })));
    // the two limits as inputs: sent when a person leaves the field (change), never on each key
    const drafts = standinDrafts.get(layer.key) || {};
    standinDrafts.set(layer.key, drafts);
    const limitRow = h("div", { class: "standin-row limit-inputs" });
    const hint = [];
    for (const [key, words, css] of [["per_run", "per run", "per-run"], ["per_hour", "per hour", "per-hour"]]) {
      const [low, high] = (v.bounds || {})[key] || LIMIT_BOUNDS[key];
      const wrong = `${words}: a whole number from ${low} to ${high}`;
      hint.push(key === "per_run" ? wrong : `${words}: from ${low} to ${high}`);
      const input = h("input", { type: "number", class: `limit-${css}`, min: low, max: high, step: 1, inputmode: "numeric",
        disabled: !can, dataset: { limit: key }, "aria-label": `most actions ${words}` });
      input.value = drafts[key] !== undefined ? drafts[key] : String(v[key]);
      input.addEventListener("input", () => { drafts[key] = input.value; });
      const commit = () => {
        if (drafts[key] === undefined || !input.isConnected || standinRebuilding) return;   // nothing typed, or the block is being rebuilt
        delete drafts[key];
        const text = input.value.trim(), n = Number(text);
        if (!/^\d+$/.test(text) || n < low || n > high) {
          input.value = String(v[key]);
          return show(wrong, true);
        }
        if (n === v[key] && v[`${key}_source`] === "local setting") return undefined;
        return send("/api/decider", { [key]: n }, () => (key === "per_run" ? `at most ${n} actions per run` : `at most ${n} actions per hour`));
      };
      input.addEventListener("change", commit);
      input.addEventListener("blur", commit);       // a field rebuilt while it was typed in fires no change
      input.addEventListener("keydown", (event) => { if (event.key === "Enter") commit(); });
      const source = v[`${key}_source`], declared = (v.declared_limits || {})[key];
      const local = source === "local setting";
      const group = limitRow.appendChild(h("span", { class: "limit-group" }));
      group.appendChild(h("label", { class: "limit" }, h("span", { text: `${words} ` }), input));
      group.appendChild(h("span", { class: "limit-source faint", dataset: { limit: key },
        text: local ? `local setting${declared === undefined ? "" : ` (declared: ${declared})`}` : sourceText(source) }));
      if (local) {
        group.appendChild(h("button", { type: "button", class: `btn reset-${css}`, text: "Reset", disabled: !can,
          title: "drop the local limit: the layer's declaration applies",
          onclick: () => { delete drafts[key]; send("/api/decider", { [key]: null }, () => `${words}: the declaration applies`); } }));
      }
    }
    el.appendChild(limitRow);
    el.appendChild(h("div", { class: "limits-hint faint",
      text: `${hint.join(" · ")} (the bounds of a layer's own declaration). After the limit the item goes to you.` }));
    el.appendChild(delegationBlock(v, can, send));
    if (v.error) el.appendChild(h("div", { class: "why error", text: v.error }));
    if (!can && v.why) el.appendChild(h("div", { class: "why", text: v.why }));
    if (v.loop && v.loop !== "on") el.appendChild(h("div", { class: "why faint", text: `its loop does not run in this dashboard (${v.loop})` }));
    // the items that waited already when it was switched on: first what it would do, then "Do these"
    if (v.mode !== "off" && can) {
      const asked = standinAsked.get(layer.key) || new Set();
      const before = waitingBefore(layer);
      const proposals = store.runList().filter((r) => r.layer === layer.key && asked.has(r.id) && r.suggestion);
      if (before.length || proposals.length) {
        const box = h("div", { class: "standin-existing" });
        const open = before.filter((r) => !r.suggestion);
        if (open.length) {
          box.appendChild(h("button", { type: "button", class: "btn handle-existing",
            text: `Handle the ${open.length} item${open.length === 1 ? "" : "s"} already waiting`,
            title: "the stand-in first says what it would do with each; nothing is done until you say so",
            onclick: () => {
              standinAsked.set(layer.key, new Set([...asked, ...open.map((r) => r.id)]));
              send("/api/standin", { runs: open.map((r) => r.id).slice(0, 200) }, (answer) => `asked about ${answer.queued} run(s); its proposals appear here`);
            } }));
        }
        if (proposals.length) {
          const doable = proposals.filter((r) => may.includes(r.suggestion.kind));
          box.appendChild(h("ul", { class: "proposals" }, proposals.map((r) => h("li", { dataset: { run: r.id } },
            h("a", { class: "mono", href: `#/run/${enc(r.layer)}/${enc(r.id)}`, text: r.id }), " ",
            h("b", { text: actionText(r.suggestion) }), ` — ${r.suggestion.summary || ""}`,
            may.includes(r.suggestion.kind) ? null : h("span", { class: "faint", text: " (yours to answer: not in its scope)" })))));
          if (doable.length) {
            box.appendChild(h("button", { type: "button", class: "btn primary do-these", text: `Do these ${doable.length}`,
              onclick: () => send("/api/standin", { apply: doable.map((r) => r.id).slice(0, 200) }, (answer) => `${answer.queued} action(s) queued`) }));
          }
        }
        el.appendChild(box);
      }
    }
    // the live log, newest first
    const log = [...(v.log || [])].reverse();
    const rows = log.map((e) => h("tr", { dataset: { status: e.status || e.type } },
      h("td", { class: "num faint", title: e.at || "", text: e.at ? fmt.clock(Date.parse(e.at) / 1000) : "" }),
      h("td", { text: e.who || "" }),
      h("td", { text: e.type === "mode" ? `mode: ${e.mode}${e.paused ? ", paused" : ""}` : (e.type === "answer" ? `answer: ${e.answer || ""}` : actionText(e) || e.type) }),
      h("td", {}, e.run ? h("a", { class: "mono", href: `#/run/${enc(layer.key)}/${enc(e.run)}`, text: e.run }) : (e.job ? h("a", { class: "mono", href: `#/job/${enc(e.job)}`, text: `job ${e.job}` }) : "")),
      h("td", {}, e.status ? h("span", { class: `badge st-${e.status}${e.auto ? " auto" : ""}`, text: e.auto ? `${e.status} · automatic` : e.status }) : null),
      h("td", { class: "outcome", text: e.outcome || e.reason || "" })));
    el.appendChild(h("div", { class: "standin-log" }, h("div", { class: "label faint", text: "log (newest first)" }),
      rows.length ? h("table", {}, h("tbody", {}, rows)) : h("div", { class: "empty", text: "nothing yet" })));
    el.appendChild(note);
    el.appendChild(h("div", { class: "faint foot",
      text: "A local setting of this machine (the file `al decider` writes). It never overrides a rejected review, never lands a protected-path change or a failing check, and never approves its own work." }));
    return el;
  }

  /** The standing delegation of one layer's Stand-in panel: the line "Delegation: on · sweep every N min"
   * with its switch (POST /api/decider {layer, delegate}), the reserved classes, and a table of what
   * the stand-in decided, escalated and failed per day. */
  function delegationBlock(v, can, send) {
    const on = !!v.delegate;
    const toggle = h("input", { type: "checkbox", class: "delegate-switch", checked: on, disabled: !can,
      "aria-label": "standing delegation" });
    toggle.addEventListener("change", () => send("/api/decider", { delegate: toggle.checked },
      () => (toggle.checked ? "delegation on: in auto mode it decides what waits, and asks you only for the reserved classes"
        : "delegation off")));
    const classes = Object.keys(v.reserved_classes || {});
    const metrics = (v.metrics || []).slice(0, 14);
    const table = metrics.length
      ? h("table", { class: "delegation-metrics" },
        h("thead", {}, h("tr", {}, ["day", "Decided", "Escalated", "Failed"].map((label) => h("th", { text: label })))),
        h("tbody", {}, metrics.map((row) => h("tr", { dataset: { day: row.day || "" } },
          h("td", { class: "num", text: row.day || "" }), h("td", { class: "num decided", text: String(row.decided || 0) }),
          h("td", { class: "num escalated", text: String(row.escalated || 0) }), h("td", { class: "num failed", text: String(row.failed || 0) })))))
      : h("div", { class: "empty faint", text: "no decisions yet" });
    return h("div", { class: "standin-delegation", dataset: { delegate: on ? "on" : "off" } },
      h("label", { class: "delegation-line" }, toggle,
        h("span", { class: "delegation-text", text: `Delegation: ${on ? "on" : "off"}${on ? ` · sweep every ${v.sweep_minutes || 30} min` : ""}` })),
      classes.length ? h("div", { class: "reserved-classes faint", text: `reserved for you: ${classes.join(", ")}` }) : null,
      h("div", { class: "label faint", text: "Decided · Escalated · Failed" }), table);
  }

  /** The reason cell of a Needs you row: the class and question of a reserved item, else what the
   * stand-in did last (its action, status and the start of its rationale). Text only, never markup. */
  function standinNote(run) {
    if (run.reserved) {
      return h("div", { class: "standin-reserved" }, h("span", { class: "badge warn reserved", text: `reserved: ${run.reserved}` }),
        h("span", { class: "question", text: ` ${run.reserved_question || ""}` }));
    }
    const last = run.standin_last;
    if (!last || !last.action) return null;
    return h("div", { class: "standin-last faint" }, h("b", { text: `stand-in: ${last.action}` }),
      last.status ? h("span", { class: `badge st-${last.status}`, text: last.status }) : null,
      last.why ? h("span", { class: "standin-why", text: ` ${String(last.why).slice(0, 200)}` }) : null);
  }

  /** "proposes: resume from build — the check looks flaky" for a run that waits on a suggestion. */
  function proposalText(run) {
    const sg = run.suggestion;
    return sg ? `proposes: ${actionText(sg)} — ${sg.summary || ""}` : "";
  }

  /** The stand-in's suggestion for a run with its three answers: Go ahead, Yes with this change, No I decide.
   * Each is a POST /api/decision (the layer's own entry for an answer, as `al answer`).
   * `draft` ({ key, open, value }) is the caller's: the run page builds this card again whenever the run's
   * data changes, and the change field a person opened, with what they typed, must outlive that. It starts
   * closed and empty for another run or another suggestion, and after an answer was sent. */
  function suggestionCard(detail, layerKey, reload, draft) {
    const sm = detail.summary, sg = sm.suggestion, dc = detail.decision || {};
    const draftKey = `${sm.id}\n${JSON.stringify(sg)}`;
    const resetDraft = () => { draft.key = draftKey; draft.open = false; draft.value = ""; };
    if (draft.key !== draftKey) resetDraft();
    const note = h("div", { class: "suggestion-note", role: "status" });
    const el = h("div", { class: "card suggestion-card", dataset: { run: sm.id, kind: sg.kind || "" } });
    const answer = async (kind, text, button) => {
      button.disabled = true;
      try {
        const done = await api.post("/api/decision", { layer: layerKey, run: sm.id, answer: kind, ...(text ? { text } : {}) });
        if (kind !== "explain") resetDraft();   // asking for the explanation is not an answer: the typed change stays
        replace(note, h("span", { class: "badge ok", text: done.message || done.status }));
        if (kind === "reject") el.remove();   // the card closes; the run's normal actions stay
        reload();
      } catch (err) {
        replace(note, h("span", { class: "badge warn", text: String(err.message || err) }));
      } finally {
        button.disabled = false;
      }
    };
    const change = h("textarea", { class: "suggestion-change", rows: 2, maxlength: 4000, placeholder: "what to do differently", "aria-label": "your change", hidden: !draft.open });
    change.value = draft.value;
    change.addEventListener("input", () => { draft.value = change.value; });
    const go = h("button", { type: "button", class: "btn primary go-ahead", text: "Go ahead", onclick: () => answer("go", "", go) });
    const canAlter = !["land", "promote"].includes(sg.action);
    const alter = canAlter ? h("button", { type: "button", class: "btn with-change", text: "Yes, with this change", onclick: () => {
      if (change.hidden) { change.hidden = false; draft.open = true; change.focus(); return; }
      if (!change.value.trim()) { replace(note, h("span", { class: "badge warn", text: "write the change first" })); change.focus(); return; }
      answer("alter", change.value.trim(), alter);
    } }) : null;
    const no = h("button", { type: "button", class: "btn i-decide", text: "No, I decide", onclick: () => answer("reject", "", no) });
    const explain = dc.status === "suggested" ? h("button", { type: "button", class: "toggle explain", text: "send me the full explanation",
      title: "through the layer's notifiers", onclick: () => answer("explain", "", explain) }) : null;
    const confidence = sg.confidence === null || sg.confidence === undefined ? null
      : h("span", { class: "badge confidence", text: `${Math.round(sg.confidence * 100)}% sure` });
    appendAll(el, [
      h("div", { class: "card-head" }, h("h2", { text: "The stand-in proposes" }), h("span", { class: "badge decision", text: sg.kind || sg.action }), confidence,
        h("span", { class: "spacer" }), h("span", { class: "faint", text: "nothing happens until you answer" })),
      h("div", { class: "suggestion-action", text: actionText(sg) }),
      sg.instructions ? h("div", { class: "suggestion-instructions" }, h("span", { class: "faint", text: "instruction: " }), sg.instructions) : null,
      h("div", { class: "suggestion-reason" }, h("div", { class: "summary", text: sg.summary || "" }),
        dc.explanation ? h("div", { class: "explanation", text: dc.explanation }) : null),
      sg.held ? h("div", { class: "why", text: `not taken by itself: ${sg.held}` }) : null,
      (sg.read || []).length ? h("div", { class: "suggestion-read faint", text: `it read: ${sg.read.join(", ")}` }) : null,
      change, h("div", { class: "buttons" }, go, alter, no, explain, note)]);
    return el;
  }

  /** "Ask the stand-in" for a failed, died, handed-over or waiting run without a suggestion: it proposes
   * what to do (a suggestion, whatever the layer's mode) and changes nothing else. */
  function askStandinButton(summary) {
    const layer = store.layer(summary.layer);
    if (!askable(summary) || !layer || !(layer.standin || {}).available || !(layer.standin || {}).writable) return null;
    const button = h("button", { type: "button", class: "btn ask-standin", text: "Ask the stand-in",
      title: "it reads what you would read and proposes what to do; nothing else changes" });
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        await api.post("/api/standin", { layer: summary.layer, run: summary.id });
        button.textContent = "The stand-in is reading…";
      } catch (err) {
        button.disabled = false;
        button.textContent = `Ask the stand-in: ${err.message || err}`;
      }
    });
    return button;
  }

  /** The Decisions card of a run: who decided what, why, and what happened next. */
  function decisionsCard(detail) {
    const entries = detail.decisions || [];
    if (!entries.length) return null;
    const rows = entries.map((e) => h("tr", { dataset: { who: e.who || "", status: e.status || "" } },
      h("td", { class: "num faint", title: e.at || "", text: e.at ? fmt.time(Date.parse(e.at) / 1000) : "" }),
      h("td", {}, h("span", { class: `who ${e.who === "person" ? "person" : "standin"}`, text: e.who || "" }),
        e.auto ? h("span", { class: "badge auto", text: "automatic" }) : null,
        e.via ? h("span", { class: "faint", text: ` via ${e.via}` }) : null,
        e.tier || e.model ? h("div", { class: "tier faint", text: [e.tier, e.model].filter(Boolean).join(" · ") }) : null),
      h("td", {}, h("b", { text: e.type === "answer" ? `answer: ${e.answer || ""}` : actionText(e) || e.type }),
        e.status ? h("span", { class: `badge st-${e.status}`, text: e.status }) : null,
        e.reserved ? h("span", { class: "badge warn reserved", text: `reserved: ${e.reserved}` }) : null),
      h("td", { class: "why-cell" }, e.question ? h("div", { class: "question", text: e.question }) : null,
        e.summary ? h("div", { text: e.summary }) : null, e.why ? h("div", { class: "faint", text: e.why }) : null,
        e.reason ? h("div", { class: "reason", text: e.reason }) : null,
        (e.read || []).length ? h("div", { class: "faint", text: `it read: ${e.read.join(", ")}` }) : null),
      h("td", { class: "outcome" }, e.outcome || "",
        /^[0-9a-f]{8}$/.test(e.started || "") ? h("div", {}, h("a", { class: "mono started", href: `#/run/${enc(detail.summary.layer)}/${enc(e.started)}`, text: `run ${e.started}` })) : null)));
    return h("div", { class: "card decisions-card" },
      h("div", { class: "card-head" }, h("h2", { text: "Decisions" }), h("span", { class: "spacer" }),
        h("span", { class: "faint", text: "who decided what, why, and what happened next" })),
      h("div", { class: "table-wrap" }, h("table", {},
        h("thead", {}, h("tr", {}, ["when", "who", "what", "why", "what happened next"].map((label) => h("th", { text: label })))),
        h("tbody", {}, rows))));
  }

  /** "the stand-in proposes: retry from STEP — SUMMARY" for a job, from the layers' logs. */
  function jobProposal(job) {
    for (const layer of store.layers) {
      const found = [...((layer.standin || {}).log || [])].reverse().find((e) => e.job === job.id && e.type === "decision" && e.action);
      if (found) {
        const verb = found.status === "acted" ? "the stand-in did" : found.status === "suggested" ? "the stand-in proposes" : `the stand-in (${found.status})`;
        return h("div", { class: "job-proposal", dataset: { status: found.status || "" },
          text: `${verb}: ${actionText(found)} — ${found.summary || found.reason || ""}` });
      }
    }
    return null;
  }

  /** "heavy claude-fable-5-2 (local setting) · base claude-opus-5-5 (built-in default)" for a run's state.models. */
  function runModelsText(models) {
    return Object.entries(models || {}).map(([tier, spec]) => `${tier} ${(spec && spec.model) || "?"} (${(spec && spec.source) || "?"})`).join(" · ");
  }

  function debounce(fn, ms) {
    let timer = null;
    return (...args) => { clearTimeout(timer); timer = setTimeout(() => fn(...args), ms); };
  }

  function throttle(fn, ms) {
    let last = 0, timer = null;
    return (...args) => {
      const wait = ms - (Date.now() - last);
      if (wait <= 0) { last = Date.now(); fn(...args); return; }
      clearTimeout(timer);
      timer = setTimeout(() => { last = Date.now(); fn(...args); }, wait);
    };
  }

  /** Put `text` into `el`, wrapping case-insensitive matches of `query` in <mark>, as text nodes only. */
  function highlight(el, text, query) {
    clear(el);
    text = text || "";
    if (!query) { el.textContent = text; return 0; }
    const lower = text.toLowerCase(), q = query.toLowerCase();
    let from = 0, count = 0;
    for (;;) {
      const at = lower.indexOf(q, from);
      if (at < 0) break;
      if (at > from) el.appendChild(document.createTextNode(text.slice(from, at)));
      el.appendChild(h("mark", { text: text.slice(at, at + q.length) }));
      from = at + q.length;
      count += 1;
    }
    if (from < text.length) el.appendChild(document.createTextNode(text.slice(from)));
    return count;
  }

  // =========================================================================== store
  const store = {
    layers: [], runs: new Map(), slots: {}, containers: {}, inContainer: false, loaded: false,
    workspace: { enabled: false, roots: [], repos: [] }, al: { found: false, looked: [] }, actions: { enabled: false, why: "" },
    jobs: new Map(),
    listeners: new Set(),
    on(fn) { this.listeners.add(fn); return () => this.listeners.delete(fn); },
    emit(kind, data) { for (const fn of this.listeners) fn(kind, data); },
    runList() { return [...this.runs.values()]; },
    layer(key) { return this.layers.find((l) => l.key === key); },
  };

  function decorate(run) {
    // a candidate of a fan-out knows its parent
    return run;
  }

  // =========================================================================== live (SSE)
  const live = {
    source: null,
    connect() {
      const conn = document.getElementById("conn");
      const source = new EventSource("/api/events");
      this.source = source;
      const status = (cls, text) => { conn.className = `conn ${cls}`; conn.textContent = text; };
      source.addEventListener("open", () => status("conn-live", "live"));
      source.addEventListener("error", () => { status("conn-wait", "reconnecting"); session.probe(); });
      source.addEventListener("snapshot", (event) => {
        const snap = JSON.parse(event.data);
        store.layers = snap.layers;
        store.voiceGeneral = snap.voice_general || { enabled: false };   // the voice dock's General mode
        store.heldLayers = null;                    // a whole snapshot is newer than a held "layers" event
        store.runs = new Map(snap.runs.map((run) => [run.key, decorate(run)]));
        store.slots = snap.slots || {};
        store.containers = snap.containers || {};
        store.inContainer = !!snap.in_container;
        store.workspace = snap.workspace || { enabled: false, roots: [], repos: [] };
        store.al = snap.al || { found: false, looked: [] };
        store.actions = snap.actions || { enabled: false, why: "" };
        store.jobs = new Map((snap.jobs || []).map((job) => [job.id, job]));
        store.loaded = true;
        status("conn-live", "live");
        store.emit("snapshot");
      });
      source.addEventListener("run", (event) => {
        const run = JSON.parse(event.data);
        store.runs.set(run.key, decorate(run));
        store.emit("run", run);
      });
      source.addEventListener("run-removed", (event) => {
        const { key } = JSON.parse(event.data);
        store.runs.delete(key);
        store.emit("run-removed", key);
      });
      source.addEventListener("slots", (event) => {
        const data = JSON.parse(event.data);
        store.slots[data.layer] = data;
        store.emit("slots", data);
      });
      source.addEventListener("layers", (event) => {
        // while a stand-in setting is being sent, the new state is shown together with the answer's line, not before it
        if (store.standinSending) { store.heldLayers = JSON.parse(event.data); return; }
        store.layers = JSON.parse(event.data);
        store.emit("layers");
      });
      source.addEventListener("containers", (event) => {
        store.containers = JSON.parse(event.data);
        store.emit("containers");
      });
      source.addEventListener("workspace", (event) => {
        store.workspace = JSON.parse(event.data);
        store.emit("workspace");
      });
      source.addEventListener("job", (event) => {
        const job = JSON.parse(event.data);
        store.jobs.set(job.id, job);
        store.emit("job", job);
      });
    },
  };

  // =========================================================================== router
  function parseRoute() {
    const raw = location.hash.replace(/^#\/?/, "");
    const [path, query] = raw.split("?");
    const parts = (path || "now").split("/").filter(Boolean).map(decodeURIComponent);
    const params = Object.fromEntries(new URLSearchParams(query || ""));
    return { parts, params, view: parts[0] || "now" };
  }

  function go(hash, replaceState = false) {
    if (replaceState) history.replaceState(null, "", hash);
    else location.hash = hash;
    if (replaceState) router();
  }

  function routeHash(parts, params) {
    const path = parts.map((part) => enc(part)).join("/");
    const query = new URLSearchParams(Object.entries(params || {}).filter(([, v]) => v !== "" && v !== null && v !== undefined && v !== false)).toString();
    return `#/${path}${query ? `?${query}` : ""}`;
  }

  let current = null;

  /** The count on the Runs link: the runs that need someone, over every layer (layers[].needs_you). */
  function updateNavCount() {
    const total = (store.layers || []).reduce((sum, l) => sum + (l.needs_you || 0), 0);
    const waiting = store.runList().filter((r) => r.bucket === "needs-you" && r.suggestion).length;
    for (const el of document.querySelectorAll('[data-count="needs-you"]')) {
      el.textContent = total ? String(total) : "";
      el.hidden = !total;
      el.title = `${total} run${total === 1 ? "" : "s"} need${total === 1 ? "s" : ""} you`
        + (waiting ? ` (${waiting} with a suggestion of the stand-in)` : "");
    }
    const handled = (store.layers || []).reduce((sum, l) => sum + (((l.standin || {}).counts || {}).today || 0), 0);
    for (const el of document.querySelectorAll('[data-count="stand-in"]')) {
      el.textContent = handled ? String(handled) : "";
      el.hidden = !handled;
      el.title = `${handled} handled by the stand-in today`;
    }
  }
  store.on((kind) => { if (kind === "snapshot" || kind === "layers" || kind === "run") updateNavCount(); });

  function router() {
    const route = parseRoute();
    for (const link of document.querySelectorAll(".views a")) {
      link.classList.toggle("active", link.dataset.view === route.view || (route.view === "run" && link.dataset.view === "runs") || (route.view === "layer" && link.dataset.view === "layers")
        || ((route.view === "repo" || route.view === "job" || route.view === "generate") && link.dataset.view === "repos"));
    }
    const group = route.view === "repo" ? "repos" : route.view;   // the Repos view keeps its list while a repository is selected
    if (current && current.name === group && current.accepts && current.accepts(route)) {
      current.route(route);
      voiceDock.pageChanged();
      return;
    }
    if (current && current.destroy) current.destroy();
    const main = clear(document.getElementById("main"));
    delete main.dataset.rendered;
    const crumbs = clear(document.getElementById("crumbs"));
    const make = { now: NowView, runs: RunsView, run: RunView, layers: LayersView, layer: LayerView, repos: ReposView, repo: ReposView,
      job: JobView, generate: GenerateView }[route.view] || NowView;
    current = make(main, crumbs, route);
    current.name = group in { now: 1, runs: 1, run: 1, layers: 1, layer: 1, repos: 1, job: 1, generate: 1 } ? group : "now";
    main.focus({ preventScroll: true });
    window.scrollTo(0, 0);
    voiceDock.pageChanged();           // the voice helper sees the page the person is on now
  }

  // =========================================================================== components: workflow graph
  const GLYPH = { passed: "✓", failed: "✗", running: "●", pending: "○", skipped: "–", done: "•", unknown: "?", died: "⊘", waiting: "⏸", rejected: "⊗", "handed-over": "↪", "not-affected": "∅", reused: "↺", lost: "⌁" };
  // a check that was not run, in the runtime's own words (affected.summary_text)
  function checkResultText(r) {
    if (r.outcome === "not-affected") return `not affected (${r.why || "no covered path changed"}; ${r.paths_total ?? (r.paths || []).length} paths compared)`;
    if (r.outcome === "reused") return `reused from ${(r.from && r.from.step) || r.from_step || "an earlier run"}, same tree ${String(r.tree || "").slice(0, 8)}`;
    if (r.outcome === "failed") return r.exit === null || r.exit === undefined ? "failed" : `failed (exit ${r.exit})`;
    return r.outcome || "";
  }

  /** "claude-opus-5-5" → "opus-5-5": the part of a model name that tells models apart on a small node. */
  function shortModel(agent) {
    if (!agent) return "";
    return String(agent.model || agent.kind || "").replace(/^claude-/, "");
  }
  let graphSerial = 0;

  function renderGraph(graph, opts = {}) {
    graphSerial += 1;
    const marker = `arrow-${graphSerial}`;
    const nodes = new Map(graph.nodes.map((node) => [node.id, node]));
    const svg = s("svg", { viewBox: `0 0 ${graph.width} ${graph.height}`, class: opts.static ? "g-static" : "",
      role: "img", "aria-label": "workflow graph" });
    svg.style.minWidth = `${Math.round(graph.width * 0.72)}px`;
    svg.style.maxWidth = `${graph.width}px`;
    svg.appendChild(s("defs", {}, s("marker", { id: marker, viewBox: "0 0 8 8", refX: 7, refY: 4, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse" },
      s("path", { d: "M0,0 L8,4 L0,8 z", class: "g-arrow" }))));
    const live = (st) => ["passed", "failed", "running", "done", "died", "waiting", "rejected", "handed-over"].includes(st);
    const edgesLayer = s("g", {});
    const labelsLayer = s("g", {});
    for (const edge of graph.edges) {
      const a = nodes.get(edge.from), b = nodes.get(edge.to);
      if (!a || !b) continue;
      const taken = !opts.static && live(a.status) && live(b.status);
      let d, lx, ly;
      if (edge.kind === "resolve") {
        const x1 = a.x + a.w * 0.28, x2 = a.x + a.w * 0.72, y = a.y;
        d = `M${x1},${y} C${x1},${y - 30} ${x2},${y - 30} ${x2},${y}`;
        lx = a.x + a.w / 2; ly = y - 26;
      } else if (edge.kind === "patch") {
        const x1 = a.x + a.w / 2, x2 = b.x + b.w / 2, y1 = a.y + a.h, y2 = b.y + b.h;
        const depth = Math.max(y1, y2) + 34;
        d = `M${x1},${y1} C${x1},${depth} ${x2},${depth} ${x2},${y2}`;
        lx = (x1 + x2) / 2; ly = depth + 6;
      } else if (b.x < a.x && b.y > a.y + a.h) {
        // the workflow wrapped onto the next row: down from this node, back left in the gap between the rows, into the next
        const x1 = a.x + a.w / 2, y1 = a.y + a.h, x2 = b.x, y2 = b.y + b.h / 2, gap = (b.band ?? b.y) - 15, xl = Math.max(4, x2 - 14);
        d = `M${x1},${y1} V${gap} H${xl} V${y2 - 8} Q${xl},${y2} ${xl + 8},${y2} H${x2}`;
        lx = xl; ly = gap - 4;
      } else {
        const x1 = a.x + a.w, y1 = a.y + a.h / 2, x2 = b.x, y2 = b.y + b.h / 2, dx = (x2 - x1) / 2;
        d = `M${x1},${y1} C${x1 + dx},${y1} ${x2 - dx},${y2} ${x2},${y2}`;
        lx = x1 + dx; ly = (y1 + y2) / 2 - 4;
      }
      const waiting = !opts.static && edge.status === "waiting";
      edgesLayer.appendChild(s("path", { d, class: `g-edge ${edge.kind}${taken ? " taken" : ""}${waiting ? " waiting" : ""}`, "marker-end": `url(#${marker})` }));
      if (waiting && edge.kind === "flow") {
        labelsLayer.appendChild(s("text", { x: lx, y: ly, "text-anchor": "middle", class: "g-edge-label waiting", text: "waiting" }));
      }
      if (edge.label && (edge.kind === "resolve" || edge.kind === "patch")) {
        labelsLayer.appendChild(s("text", { x: lx, y: ly, "text-anchor": "middle", class: `g-edge-label ${edge.kind}`,
          text: edge.kind === "resolve" ? `↻ ${edge.label}` : `↺ ${edge.label}` }));
      } else if (edge.label && edge.kind === "branch") {
        labelsLayer.appendChild(s("text", { x: b.x - 6, y: b.y + b.h / 2 - 5, "text-anchor": "end", class: "g-edge-label", text: edge.label }));
      }
    }
    svg.appendChild(edgesLayer);
    svg.appendChild(labelsLayer);
    for (const node of graph.nodes) {
      const status = opts.static ? "pending" : (node.status || "pending");
      const classes = ["g-node", `st-${status}`];
      if (node.type === "script") classes.push("t-script-node");
      if (node.type === "setup") classes.push("t-setup-node");
      if (opts.selected && opts.selected === node.step && node.type !== "candidate") classes.push("selected");
      if (node.picked) classes.push("picked");
      const meta = [];
      if (!opts.static) {
        if (status === "skipped") meta.push("skipped");
        else if (status === "not-affected") meta.push("not affected");
        else if (node.duration !== null && node.duration !== undefined) meta.push(fmt.dur(node.duration));
        if (node.cost) meta.push(fmt.cost(node.cost));
        if (node.type === "check" && node.attempts > 1) meta.push(`${node.attempts} tries`);
        if (node.type === "check" && node.skipped) meta.push(`${node.skipped} skipped`);
        if (node.type === "check" && node.outcome === "reused") meta.push("reused");
        if (node.resolves) meta.push(`${node.resolves} fix`);
        if (node.left) meta.push("leftover commands stopped");
      } else if (node.when && node.when !== "always") {
        meta.push(`when ${node.when.replace("class-", "")}`);
      }
      const agentLine = node.agent ? `agent ${node.agent.id || "?"} · ${node.agent.kind}${node.agent.model ? ` · ${node.agent.model}` : ""}${node.agent.tier ? ` · tier ${node.agent.tier}${node.agent.tier_from ? ` (${node.agent.tier_from})` : ""}` : ""}` : "";
      const title = [`${node.label} (${node.type})`, node.sub, agentLine, status !== "pending" ? status : "", node.detail || "", opts.static ? "" : node.note || ""].filter(Boolean).join("\n");
      const subText = node.agent && !opts.static ? `${node.sub ? `${String(node.sub).split(" @")[0]} · ` : ""}${shortModel(node.agent)}` : node.sub;
      const g = s("g", { class: classes.join(" "), tabindex: opts.onNode ? 0 : null, "data-step": node.step, "data-node": node.id,
        onclick: opts.onNode ? () => opts.onNode(node) : null,
        onkeydown: opts.onNode ? (event) => { if (event.key === "Enter") opts.onNode(node); } : null },
        s("title", { text: title }),
        s("rect", { class: "box", x: node.x, y: node.y, width: node.w, height: node.h, rx: 6 }),
        s("rect", { class: `type t-${node.type}`, x: node.x, y: node.y + 6, width: 3, height: node.h - 12, rx: 1.5 }),
        s("text", { class: "label", x: node.x + 11, y: node.y + 18, text: clip(node.label, 17) }),
        s("text", { class: "sub", x: node.x + 11, y: node.y + 31, text: clip(subText, 24) }),
        s("text", { class: "meta", x: node.x + 11, y: node.y + 45, text: meta.join(" · ") }),
        opts.static ? null : s("text", { class: "icon", x: node.x + node.w - 9, y: node.y + 17, "text-anchor": "end", text: GLYPH[status] || "" }));
      svg.appendChild(g);
    }
    return svg;
  }

  /** What ran an agent call: the model when known, else the agent kind (claude-code, codex, custom, mock). */
  function agentLabel(a) {
    if (a.model) return a.agent_kind && a.agent_kind !== "claude-code" ? `${a.model} (${a.agent_kind})` : a.model;
    if (a.agent_kind) return a.agent_kind;
    return a.kind === "claude" ? "claude" : a.kind;
  }

  function clip(text, n) {
    text = String(text || "");
    return text.length > n ? `${text.slice(0, n - 1)}…` : text;
  }

  function graphLegend(graph) {
    const item = (cls, label) => h("span", {}, h("i", { class: cls }), label);
    const legend = h("div", { class: "legend" });
    const colours = { agent: "var(--agent)", check: "var(--check)", script: "var(--script)", review: "var(--review)", ship: "var(--ship)", "fan-out": "var(--fan)" };
    if (graph && (graph.nodes || []).some((node) => node.type === "integrate")) colours.integrate = "var(--integrate, #4fb6a8)";
    for (const [name, colour] of Object.entries(colours)) {
      const i = h("i");
      i.style.background = colour;
      legend.appendChild(h("span", {}, i, name));
    }
    legend.appendChild(h("span", { class: "faint", text: "↻ resolve loop · ↺ patch loop · dashed: by class" }));
    return legend;
  }

  // =========================================================================== components: timeline
  function niceStep(span) {
    const steps = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200];
    return steps.find((v) => span / v <= 8) || 14400;
  }

  function renderTimeline(timeline, opts = {}) {
    const bars = timeline.bars.filter((bar) => bar.start);
    const t0 = timeline.start || Math.min(...bars.map((b) => b.start));
    const tEnd = Math.max(timeline.end || 0, ...bars.map((b) => b.end || now()), t0 + 1);
    const W = Math.max(420, opts.width || 1000), labelW = Math.min(190, Math.round(W * 0.26)), right = 70, rowH = 18, top = 20;
    const span = tEnd - t0, k = (W - labelW - right) / span;
    const height = top + bars.length * rowH + 6;
    const svg = s("svg", { viewBox: `0 0 ${W} ${height}`, role: "img", "aria-label": "timeline" });
    const step = niceStep(span);
    for (let t = 0; t <= span + 0.001; t += step) {
      const x = labelW + t * k;
      svg.appendChild(s("line", { x1: x, x2: x, y1: top - 4, y2: height, class: "tl-axis" }));
      svg.appendChild(s("text", { x, y: 11, "text-anchor": "middle", class: "tl-tick", text: fmt.dur(t) }));
    }
    bars.forEach((bar, index) => {
      const y = top + index * rowH;
      const end = bar.end || now();
      const x = labelW + (bar.start - t0) * k, w = Math.max(bar.kind === "limit" ? 3 : 2, (end - bar.start) * k);
      const duration = end - bar.start;
      const label = bar.level === 0 ? bar.label : `  ${bar.label}`;
      const tip = `${bar.label} · ${bar.kind}${bar.role && bar.role !== "main" ? ` (${bar.role})` : ""} · ${bar.status}\n${fmt.dur(duration)}${bar.cost ? ` · ${fmt.cost(bar.cost)}` : ""}${bar.exit !== undefined && bar.exit !== null ? ` · exit ${bar.exit}` : ""}`;
      const row = s("g", { class: "tl-row", onclick: opts.onBar ? () => opts.onBar(bar) : null },
        s("title", { text: tip }),
        s("rect", { class: "tl-bg", x: 0, y, width: W, height: rowH }),
        s("text", { class: `tl-label l${bar.level}`, x: bar.level ? 14 : 4, y: y + 12, text: clip(label, 28) }),
        bar.status === "skipped" || bar.status === "not-affected" || bar.status === "reused"
          ? s("text", { class: "tl-tick", x: x + 3, y: y + 12, text: bar.status === "not-affected" ? "not affected" : bar.status })
          : s("rect", { class: `tl-bar k-${bar.kind} l${bar.level} st-${bar.status}`, x, y: y + 3, width: w, height: rowH - 6, rx: 2 }),
        (bar.level === 1 || bar.kind === "check") && !bar.outcome && bar.status !== "not-affected" ? s("text", { class: "tl-tick", x: Math.min(x + w + 4, W - right + 4), y: y + 12,
          text: `${fmt.dur(duration)}${bar.cost ? ` ${fmt.cost(bar.cost)}` : ""}` }) : null);
      svg.appendChild(row);
    });
    // the decisions of the stand-in and of people: one line each, inside the run's span (a later one sits at its end)
    for (const mark of timeline.marks || []) {
      if (!mark.at || mark.at < t0) continue;
      const x = labelW + (Math.min(mark.at, tEnd) - t0) * k;
      svg.appendChild(s("g", { class: `tl-mark ${mark.who === "person" ? "person" : "standin"}${mark.auto ? " auto" : ""}` },
        s("title", { text: `${mark.who}${mark.auto ? " (automatic)" : ""}: ${mark.action || "decision"} · ${fmt.time(mark.at)}` }),
        s("line", { x1: x, x2: x, y1: top - 6, y2: height }),
        s("circle", { cx: x, cy: top - 6, r: 3 })));
    }
    return svg;
  }

  // =========================================================================== components: transcript
  const KIND_LABEL = { init: "start", text: "says", thinking: "thinks", result: "result", final: "result", task: "task",
    meta: "info", user: "user", plain: "output", corrupt: "corrupt", mock: "mock" };
  const CATEGORY = { text: "say", user: "say", plain: "say", mock: "say", tool: "tools", result: "tools", thinking: "think",
    init: "system", meta: "system", task: "system", final: "final", corrupt: "final" };

  class TranscriptView {
    constructor(container, opts) {
      this.opts = opts;
      this.items = [];
      this.byTool = new Map();
      this.selected = -1;
      this.tools = new Set();
      this.filters = { say: true, tools: true, think: true, system: false, errors: opts.params.errors === "1",
        tool: opts.params.tool || "", q: opts.params.q || "" };
      for (const name of (opts.params.hide || "").split(",").filter(Boolean)) this.filters[name] = false;
      for (const name of (opts.params.show || "").split(",").filter(Boolean)) this.filters[name] = true;
      this.follow = opts.running;
      this.build(container);
      this.connect();
    }

    build(container) {
      const chip = (key, label) => {
        const button = h("button", { class: `toggle${this.filters[key] ? " on" : ""}`, type: "button", text: label, "data-filter": key,
          onclick: () => { this.filters[key] = !this.filters[key]; button.classList.toggle("on", this.filters[key]); this.applyFilters(); this.saveParams(); } });
        return button;
      };
      this.toolSelect = h("select", { "aria-label": "tool", onchange: () => { this.filters.tool = this.toolSelect.value; this.applyFilters(); this.saveParams(); } },
        h("option", { value: "", text: "all tools" }));
      this.search = h("input", { type: "search", placeholder: "search transcript  /", value: this.filters.q, "aria-label": "search transcript",
        oninput: debounce(() => { this.filters.q = this.search.value.trim(); this.applyFilters(); this.saveParams(); }, 150) });
      this.followButton = h("button", { class: `toggle${this.follow ? " on" : ""}`, type: "button", text: "follow  f", "data-role": "follow",
        onclick: () => this.toggleFollow() });
      this.count = h("span", { class: "count" });
      this.cost = h("span", { class: "count" });
      const download = h("a", { href: `${this.opts.rawUrl}?download=1`, class: "toggle", text: "raw .jsonl", title: "download the raw transcript" });
      this.toolbar = h("div", { class: "toolbar" }, chip("say", "says"), chip("tools", "tools"), chip("think", "thinking"), chip("system", "system"),
        chip("errors", "errors only"), this.toolSelect, this.search, this.followButton, download, this.count);
      this.feed = h("div", { class: "feed", tabindex: 0, "aria-label": "transcript" });
      this.feed.addEventListener("scroll", () => {
        const atBottom = this.feed.scrollHeight - this.feed.scrollTop - this.feed.clientHeight < 40;
        if (!atBottom && this.follow && !this.autoScrolling) this.setFollow(false);
      });
      this.empty = h("div", { class: "empty", text: "waiting for the agent's first event…" });
      this.feed.appendChild(this.empty);
      container.appendChild(this.toolbar);
      container.appendChild(this.feed);
    }

    saveParams() {
      const hide = ["say", "tools", "think"].filter((k) => !this.filters[k]);
      const show = this.filters.system ? ["system"] : [];
      this.opts.onParams({ q: this.filters.q, tool: this.filters.tool, errors: this.filters.errors ? "1" : "",
        hide: hide.join(","), show: show.join(",") });
    }

    connect() {
      const o = this.opts;
      this.source = new EventSource(`/api/tail?layer=${enc(o.layer)}&run=${enc(o.run)}&dir=${enc(o.dir)}&what=transcript`);
      this.source.addEventListener("rows", (event) => this.addRows(JSON.parse(event.data)));
      this.source.addEventListener("reset", () => this.reset());
      this.source.addEventListener("meta", (event) => { this.meta = JSON.parse(event.data); this.updateCount(); });
    }

    destroy() { if (this.source) this.source.close(); }

    reset() {
      this.items = []; this.byTool.clear(); this.selected = -1;
      clear(this.feed).appendChild(this.empty);
      this.updateCount();
    }

    addRows(rows) {
      if (this.empty.parentNode) this.empty.remove();
      const fragment = document.createDocumentFragment();
      for (const row of rows) {
        if (row.k === "result" && row.tid && this.byTool.has(row.tid)) {
          this.byTool.get(row.tid).attach(row);
          continue;
        }
        const item = this.makeItem(row);
        this.items.push(item);
        if (row.k === "tool" && row.tid) this.byTool.set(row.tid, item);
        if (row.tool && row.k === "tool" && !this.tools.has(row.tool)) {
          this.tools.add(row.tool);
          this.toolSelect.appendChild(h("option", { value: row.tool, text: row.tool, selected: this.filters.tool === row.tool }));
        }
        item.el.classList.toggle("hidden", !this.visible(item));
        fragment.appendChild(item.el);
      }
      this.feed.appendChild(fragment);
      if (this.filters.q) this.applyHighlight();
      this.updateCount();
      if (this.follow) this.scrollBottom();
    }

    makeItem(row) {
      const view = this;
      const body = h("div", { class: "body" });
      const el = h("div", { class: `ev k-${row.k}${row.err ? " err" : ""}`, "data-n": row.n },
        h("span", { class: "when", text: this.when(row) }),
        h("span", { class: "kind", text: row.k === "tool" ? row.tool : (KIND_LABEL[row.k] || row.k) }),
        body,
        h("button", { class: "raw-button", type: "button", title: "show the raw JSON of this event", text: "{}", onclick: () => item.toggleRaw() }));
      const searchable = [];
      const add = (node, text) => { searchable.push({ node, text }); return node; };
      const item = { row, el, body, searchable, results: [],
        text() { return [row.title, row.text, row.cmd, row.note, (row.diff || []).join("\n"), ...this.results.map((r) => r.text + (r.stderr || ""))].join("\n"); },
        attach(result) { this.results.push(result); if (result.err) el.classList.add("err"); body.appendChild(view.resultBlock(result, this)); },
        toggleRaw() {
          if (this.raw) { this.raw.remove(); this.raw = null; return; }
          this.raw = h("pre", { class: "rawjson", text: "loading…" });
          body.appendChild(this.raw);
          const o = view.opts;
          fetch(`/api/rawline?layer=${enc(o.layer)}&run=${enc(o.run)}&dir=${enc(o.dir)}&line=${row.n}`, { credentials: "same-origin" })
            .then((r) => r.text()).then((text) => { if (this.raw) this.raw.textContent = text; });
        },
        toggleOpen() { const block = body.querySelector(".result"); if (block) block.classList.toggle("open"); } };
      switch (row.k) {
        case "thinking":
          body.appendChild(h("span", { text: `thinking${row.chars ? ` (${row.chars} characters)` : ""}${row.ms ? ` · ${fmt.dur(row.ms / 1000)}` : ""}` }));
          break;
        case "tool":
          body.appendChild(add(h("div", { class: "title" }), row.title));
          if (row.note) body.appendChild(add(h("div", { class: "note" }), row.note));
          if (row.diff && row.diff.length) body.appendChild(this.diffBlock(row.diff));
          break;
        case "result":
          body.appendChild(this.resultBlock(row, item, true));
          break;
        case "final":
          body.appendChild(add(h("div", { class: "title" }), row.title));
          body.appendChild(h("div", { class: "final-figures" },
            h("span", {}, "cost ", h("b", { text: fmt.cost(row.cost) })), h("span", {}, "turns ", h("b", { text: row.turns ?? "—" })),
            h("span", {}, "time ", h("b", { text: fmt.dur((row.duration_ms || 0) / 1000) })),
            row.tokens ? h("span", {}, "tokens ", h("b", { text: `${fmt.tokens(row.tokens.in)} in · ${fmt.tokens(row.tokens.out)} out · ${fmt.tokens(row.tokens.cache_read)} cache read · ${fmt.tokens(row.tokens.cache_write)} cache write` })) : null));
          if (row.text) body.appendChild(add(h("div", { class: "text" }), row.text));
          break;
        case "text": case "user": case "plain": case "mock":
          if (row.title) body.appendChild(add(h("div", { class: "title" }), row.title));
          body.appendChild(add(h("div", { class: "text" }), row.text));
          break;
        default:
          body.appendChild(add(h("div", { class: "title" }), row.title || row.k));
          if (row.text) body.appendChild(add(h("div", { class: "text" }), row.text));
      }
      for (const entry of searchable) entry.node.textContent = entry.text || "";
      return item;
    }

    when(row) {
      if (row.ts && this.opts.start) return `+${fmt.dur(row.ts - this.opts.start)}`;
      return `#${row.n}`;
    }

    diffBlock(lines) {
      const block = h("div", { class: "diff" });
      const render = (list) => {
        clear(block);
        for (const line of list) {
          const cls = line.startsWith("@@") ? "hunk" : line.startsWith("+") ? "add" : line.startsWith("-") ? "del" : "";
          block.appendChild(h("div", { class: cls, text: line }));
        }
      };
      if (lines.length > 14) {
        render(lines.slice(0, 12));
        block.appendChild(h("button", { class: "more-button", type: "button", text: `show all ${lines.length} lines`, onclick: () => render(lines) }));
      } else {
        render(lines);
      }
      return block;
    }

    resultBlock(result, item, standalone) {
      const pre = h("pre");
      const searchableText = (result.text || "") + (result.stderr ? `\n--- stderr ---\n${result.stderr}` : "");
      item.searchable.push({ node: pre, text: searchableText });
      pre.textContent = searchableText || "(empty)";
      const label = `${standalone && result.tool ? `${result.tool} ` : ""}result · ${fmt.bytes(result.size)} · ${result.lines} line${result.lines === 1 ? "" : "s"}${result.err ? " · error" : ""}`;
      const block = h("div", { class: `result${result.err ? " err" : ""}` },
        h("div", { class: "result-head", onclick: () => block.classList.toggle("open") }, h("span", { class: "caret", text: "▸" }), h("span", { text: label }),
          result.more ? h("span", { class: "faint", text: "(preview; { } shows all)" }) : null),
        pre);
      if (result.diff && result.diff.length && !(item.row.diff && item.row.diff.length)) block.appendChild(this.diffBlock(result.diff));
      if (result.err) block.classList.add("open");
      return block;
    }

    visible(item) {
      const f = this.filters, row = item.row;
      const category = CATEGORY[row.k] || "system";
      if (category !== "final" && !f[category]) return false;
      if (f.errors && !(row.err || item.results.some((r) => r.err) || row.k === "corrupt")) return false;
      if (f.tool && !(row.k === "tool" && row.tool === f.tool)) return false;
      if (f.q && !item.text().toLowerCase().includes(f.q.toLowerCase())) return false;
      return true;
    }

    applyFilters() {
      for (const item of this.items) item.el.classList.toggle("hidden", !this.visible(item));
      this.applyHighlight();
      this.updateCount();
      if (this.follow) this.scrollBottom();
    }

    applyHighlight() {
      let total = 0;
      for (const item of this.items) {
        if (item.el.classList.contains("hidden") && !item.highlighted) continue;
        for (const entry of item.searchable) total += highlight(entry.node, entry.text, this.filters.q);
        item.highlighted = !!this.filters.q;
        if (this.filters.q && item.searchable.some((e) => e.node.tagName === "PRE" && e.node.querySelector("mark"))) {
          const block = item.body.querySelector(".result");
          if (block) block.classList.add("open");
        }
      }
      this.matches = total;
    }

    updateCount() {
      const shown = this.items.filter((i) => !i.el.classList.contains("hidden")).length;
      const m = this.meta || {};
      const parts = [`${shown} / ${this.items.length} events`];
      if (this.filters.q) parts.push(`${this.matches || 0} matches`);
      if (m.cost !== null && m.cost !== undefined) parts.push(fmt.cost(m.cost));
      if (m.turns) parts.push(`${m.turns} turns`);
      this.count.textContent = parts.join(" · ");
    }

    scrollBottom() {
      this.autoScrolling = true;
      this.feed.scrollTop = this.feed.scrollHeight;
      requestAnimationFrame(() => { this.autoScrolling = false; });
    }

    setFollow(on) {
      this.follow = on;
      this.followButton.classList.toggle("on", on);
      if (on) this.scrollBottom();
    }

    toggleFollow() { this.setFollow(!this.follow); }

    move(delta) {
      const visible = this.items.filter((i) => !i.el.classList.contains("hidden"));
      if (!visible.length) return;
      let index = visible.findIndex((i) => i.el.classList.contains("selected"));
      if (index >= 0) visible[index].el.classList.remove("selected");
      index = Math.max(0, Math.min(visible.length - 1, index + delta));
      visible[index].el.classList.add("selected");
      visible[index].el.scrollIntoView({ block: "nearest" });
      if (this.follow) this.setFollow(false);
    }

    open() {
      const item = this.items.find((i) => i.el.classList.contains("selected"));
      if (item) item.toggleOpen();
    }

    focusSearch() { this.search.focus(); this.search.select(); }
  }

  // =========================================================================== components: logs (ANSI segments)
  class LogView {
    constructor(container, opts) {
      this.opts = opts;
      this.follow = opts.running !== false;
      this.pre = h("div", { class: "log", tabindex: 0, "aria-label": opts.label || "log" });
      this.pre.addEventListener("scroll", () => {
        const atBottom = this.pre.scrollHeight - this.pre.scrollTop - this.pre.clientHeight < 40;
        if (!atBottom && this.follow && !this.autoScrolling) this.follow = false;
        if (atBottom) this.follow = true;
      });
      container.appendChild(this.pre);
      const o = opts;
      const what = o.what === "runlog" ? "what=runlog" : `what=check&file=${enc(o.file)}`;
      this.source = new EventSource(o.job ? `/api/tail?job=${enc(o.job)}&what=job`
        : `/api/tail?layer=${enc(o.layer)}&run=${enc(o.run)}&${what}`);
      this.source.addEventListener("text", (event) => this.add(JSON.parse(event.data).segments));
      this.source.addEventListener("reset", () => clear(this.pre));
    }

    add(segments) {
      const fragment = document.createDocumentFragment();
      for (const [text, fg, bg, flags] of segments) {
        if (!fg && !bg && !flags) { fragment.appendChild(document.createTextNode(text)); continue; }
        const span = h("span", { class: (flags || "").split("").join(" "), text });
        if (fg) span.style.color = fg;
        if (bg) span.style.backgroundColor = bg;
        fragment.appendChild(span);
      }
      this.pre.appendChild(fragment);
      if (this.follow) { this.autoScrolling = true; this.pre.scrollTop = this.pre.scrollHeight; requestAnimationFrame(() => { this.autoScrolling = false; }); }
    }

    /** True when this view streams the log `opts` asks for. */
    shows(opts) { return ["layer", "run", "what", "file"].every((key) => (this.opts[key] || "") === (opts[key] || "")); }

    /** Move the streaming log, with its text and position, into a freshly drawn panel. */
    mount(container) {
      const top = this.pre.scrollTop;
      container.appendChild(this.pre);
      this.pre.scrollTop = this.follow ? this.pre.scrollHeight : top;
      return this;
    }

    toggleFollow() { this.follow = !this.follow; if (this.follow) this.pre.scrollTop = this.pre.scrollHeight; }
    destroy() { this.source.close(); }
  }

  // =========================================================================== components: a job step's activity
  const ACTIVITY_WINDOW = 300;   // journal rows shown at first, and added by "show earlier"
  const TEXT_WINDOW = 500;       // log lines shown at first, and added by "show earlier"

  /** The toolbar both activity views share: a search box, an optional toggle and a count. */
  function activityTools(view, extra) {
    view.search = h("input", { type: "search", class: "act-search", placeholder: "search this step", "aria-label": "search this step's activity", "data-role": "search" });
    view.search.addEventListener("input", debounce(() => { view.query = view.search.value.trim(); view.render(); }, 150));
    view.count = h("span", { class: "count" });
    view.earlier = h("button", { type: "button", class: "toggle", "data-role": "earlier", text: "show earlier", hidden: true });
    return h("div", { class: "toolbar act-tools" }, view.search, extra, view.count);
  }

  /** Keep a scroll box at its bottom when it was there (or on the first draw), else where the reader left it. */
  function keepScroll(box, draw, first) {
    const atBottom = first || box.scrollHeight - box.scrollTop - box.clientHeight < 40;
    const top = box.scrollTop;
    draw();
    box.scrollTop = atBottom ? box.scrollHeight : top;
  }

  /** An agent step's journal (/api/job/journal, condensed by the job runner): its messages as Markdown,
   * each tool call as one line (tool, target, result size, duration), errors highlighted, the final
   * report and the totals. Hook, system and bookkeeping events stay hidden until "show everything". The
   * latest rows only, "show earlier" for more, and a search over every loaded row. */
  class ActivityView {
    constructor(container, opts) {
      this.opts = opts;
      this.events = [];
      this.next = 0;
      this.limit = ACTIVITY_WINDOW;
      this.showAll = false;
      this.query = "";
      this.drawn = false;
      this.gone = false;
      this.all = h("button", { type: "button", class: "toggle", "data-role": "show-all", "aria-pressed": "false", text: "show everything",
        title: "also show hooks, start-up, rate limits and other bookkeeping" });
      this.all.addEventListener("click", () => {
        this.showAll = !this.showAll;
        this.all.setAttribute("aria-pressed", String(this.showAll));
        this.all.classList.toggle("on", this.showAll);
        this.render();
      });
      const tools = activityTools(this, this.all);
      this.earlier.addEventListener("click", () => { this.limit += ACTIVITY_WINDOW; this.render(true); });
      this.list = h("div", { class: "act-list", tabindex: 0, "aria-label": `activity of ${opts.step}` });
      this.el = h("div", { class: "activity", "data-role": "activity", dataset: { step: opts.step, rows: "0", kind: "journal" } },
        tools, this.earlier, this.list);
      container.appendChild(this.el);
      this.refresh();
    }

    url() { return `/api/job/journal?id=${enc(this.opts.job)}&step=${enc(this.opts.step)}&from=${this.next}`; }

    /** Fetch the events after those already here (all of them after a retry started the journal afresh). */
    async refresh() {
      if (this.loading) { this.again = true; return; }
      this.loading = true;
      try {
        for (let page = 0; page < 100; page += 1) {
          const data = await api(this.url());
          if (this.gone) return;
          if (data.total < this.next) { this.events = []; this.next = 0; continue; }
          this.events.push(...data.events);
          const more = data.next_from > this.next && data.next_from < data.total;
          this.next = data.next_from;
          if (!more) break;
        }
        this.render();
      } catch (_error) {
        if (!this.drawn) this.render();   // no journal yet: the step has not started; the next job event asks again
      } finally {
        this.loading = false;
        if (this.again && !this.gone) { this.again = false; this.refresh(); }
      }
    }

    /** Events → rows: a tool call and its result are one row. */
    rows() {
      const calls = new Map();
      const rows = [];
      for (const event of this.events) {
        if (event.kind === "tool") { const row = { ...event, done: null }; calls.set(event.id, row); rows.push(row); }
        else if (event.kind === "tool.done") { const call = calls.get(event.id); if (call) call.done = event; }
        else rows.push(event);
      }
      return rows;
    }

    static rowText(row) {
      return [row.kind, row.what, row.tool, row.target, row.text].filter(Boolean).join(" ");
    }

    render(keepTop) {
      const q = this.query.toLowerCase();
      let rows = this.rows().filter((row) => this.showAll || row.kind !== "hidden");
      if (q) rows = rows.filter((row) => ActivityView.rowText(row).toLowerCase().includes(q));
      const shown = rows.slice(Math.max(0, rows.length - this.limit));
      const draw = () => replace(this.list, shown.length ? shown.map((row) => this.row(row, q))
        : h("div", { class: "faint act-empty", text: q ? `nothing matches “${this.query}”` : this.events.length ? "only bookkeeping so far (show everything)" : "nothing yet" }));
      if (keepTop) { const top = this.list.scrollTop; draw(); this.list.scrollTop = top; } else keepScroll(this.list, draw, !this.drawn);
      this.drawn = true;
      const hidden = rows.length - shown.length;
      this.earlier.hidden = hidden <= 0;
      this.earlier.textContent = `show earlier (${hidden} more)`;
      this.count.textContent = q ? `${rows.length} matching` : `${shown.length} of ${rows.length}`;
      this.el.dataset.rows = String(shown.length);
    }

    row(row, q) {
      const marked = (text, cls) => { const el = h("span", { class: cls || null }); highlight(el, text || "", q); return el; };
      const at = row.t ? fmt.clock(row.t) : "";
      const time = h("span", { class: "act-time faint", text: at });
      switch (row.kind) {
        case "message":
          return h("div", { class: "act-row act-msg" }, time, q ? h("div", { class: "act-text" }, marked(row.text)) : h("div", { class: "act-text md" }, renderMarkdown(row.text)));
        case "tool": {
          const done = row.done;
          return h("div", { class: `act-row act-tool${done && done.error ? " act-err" : ""}${done ? "" : " act-open"}`, title: row.text || "" },
            time, h("span", { class: "act-name", text: row.tool }), marked(row.target || row.text, "act-target mono"),
            h("span", { class: "act-size num dim", text: done ? `${fmt.bytes(done.bytes)}` : "…" }),
            h("span", { class: "act-dur num dim", text: done ? fmt.dur((done.ms || 0) / 1000) : "" }));
        }
        case "error":
          return h("div", { class: "act-row act-err" }, time, h("span", { class: "act-mark", text: "!" }), marked(row.text, "act-text"));
        case "report":
          return h("div", { class: "act-row act-report" }, h("div", { class: "act-report-head", text: "final report" }),
            q ? marked(row.text, "act-text") : h("div", { class: "act-text md" }, renderMarkdown(row.text)));
        case "result":
          return h("div", { class: `act-row act-result${row.error ? " act-err" : ""}` }, time,
            h("span", { text: [`${row.turns ?? "?"} turns`, fmt.dur((row.ms || 0) / 1000), fmt.cost(row.cost), row.error ? "ended with an error" : "finished"].join(" · ") }));
        case "hidden":
          return h("div", { class: "act-row act-hidden" }, time, h("span", { class: "act-name", text: row.what || "meta" }), marked(row.text, "act-text"));
        default:
          return h("div", { class: "act-row" }, time, marked(row.text, "act-text"));
      }
    }

    destroy() { this.gone = true; }
  }

  /** A plain command step's log (/api/job/log: ANSI stripped, the home directory as ~): the latest lines,
   * "show earlier" for more, and a search that keeps the matching lines and marks the matches. */
  class TextWindow {
    constructor(container, opts) {
      this.opts = opts;
      this.lines = [];
      this.first = 0;
      this.next = null;
      this.query = "";
      this.drawn = false;
      this.gone = false;
      const tools = activityTools(this, null);
      this.earlier.addEventListener("click", () => this.showEarlier());
      this.pre = h("div", { class: "text-window mono", tabindex: 0, "aria-label": `output of ${opts.step}` });
      this.el = h("div", { class: "activity", "data-role": "activity", dataset: { step: opts.step, rows: "0", kind: "log" } },
        tools, this.earlier, this.pre);
      container.appendChild(this.el);
      this.refresh();
    }

    url(params) { return `/api/job/log?id=${enc(this.opts.job)}&step=${enc(this.opts.step)}&${params}`; }

    async refresh() {
      if (this.loading) { this.again = true; return; }
      this.loading = true;
      try {
        for (let page = 0; page < 100; page += 1) {
          if (this.next === null) {
            const data = await api(this.url(`tail=${TEXT_WINDOW}`));
            if (this.gone) return;
            Object.assign(this, { lines: data.lines, first: data.from, next: data.next_from });
            break;
          }
          const data = await api(this.url(`from=${this.next}`));
          if (this.gone) return;
          if (data.total < this.next) { this.next = null; continue; }   // a retry started the log afresh
          this.lines.push(...data.lines);
          const more = data.next_from > this.next && data.next_from < data.total;
          this.next = data.next_from;
          if (!more) break;
        }
        this.render();
      } catch (_error) {
        if (!this.drawn) this.render();
      } finally {
        this.loading = false;
        if (this.again && !this.gone) { this.again = false; this.refresh(); }
      }
    }

    async showEarlier() {
      const from = Math.max(0, this.first - TEXT_WINDOW);
      try {
        const data = await api(this.url(`from=${from}`));
        this.lines = data.lines.slice(0, this.first - from).concat(this.lines);
        this.first = from;
        this.render(true);
      } catch (_error) { /* kept as it is */ }
    }

    render(keepTop) {
      const q = this.query.toLowerCase();
      const shown = q ? this.lines.filter((line) => line.toLowerCase().includes(q)) : this.lines;
      const draw = () => replace(this.pre, shown.length ? shown.map((line) => { const el = h("div", { class: "tw-line" }); highlight(el, line || " ", q); return el; })
        : h("div", { class: "faint", text: q ? `nothing matches “${this.query}”` : "no output yet" }));
      if (keepTop) { const top = this.pre.scrollTop; draw(); this.pre.scrollTop = top; } else keepScroll(this.pre, draw, !this.drawn);
      this.drawn = true;
      this.earlier.hidden = this.first <= 0;
      this.earlier.textContent = `show earlier (${this.first} more lines)`;
      this.count.textContent = q ? `${shown.length} matching lines` : `lines ${this.first + 1}–${this.first + this.lines.length}`;
      this.el.dataset.rows = String(shown.length);
    }

    destroy() { this.gone = true; }
  }

  // =========================================================================== views: Now
  function NowView(main, crumbs) {
    crumbs.textContent = "what the agents are doing now";
    const strip = h("div", { class: "strip" });
    const grid = h("div", { class: "now-grid" });
    const pools = h("div", { class: "pools" });
    const usage = h("div", { class: "usage" });
    const modelsBox = h("div", { class: "models" });
    const standinBox = h("div", { class: "standins" });
    const hostsHead = h("div", { class: "card-head" }, h("h2", { text: "Hosts" }), h("span", { class: "spacer" }),
      h("span", { class: "faint", text: "where placed runs execute; runs are live, the load is what each host last answered" }));
    const hostsBox = h("div", { class: "hosts" });
    const recent = h("div", { class: "table-wrap" });
    const containerNote = h("span", { class: "faint" });
    main.append(strip,
      h("div", { class: "card-head" }, h("h2", { text: "In flight" }), h("span", { class: "spacer" }), containerNote), grid,
      h("div", { class: "card-head" }, h("h2", { text: "Subscription usage" }), h("span", { class: "spacer" }),
        h("span", { class: "faint", text: "what the agent CLI last reported; not a live meter" })), usage,
      h("div", { class: "card-head" }, h("h2", { text: "Models" }), h("span", { class: "spacer" }),
        h("span", { class: "faint", text: "which agent CLI and which model each tier uses; a local setting of this machine" })), modelsBox,
      h("div", { class: "card-head" }, h("h2", { text: "Stand-in" }), h("span", { class: "spacer" }),
        h("span", { class: "faint", text: "a strong model that proposes, or takes, the routine decisions a run waits on you for" })), standinBox,
      h("div", { class: "card-head", style: null }, h("h2", { text: "Slots and ports" })), pools,
      hostsHead, hostsBox,
      h("div", { class: "card-head" }, h("h2", { text: "Recently finished" })), recent);
    hostsBox.style.marginBottom = "18px";
    grid.style.marginBottom = "18px";
    pools.style.marginBottom = "18px";
    usage.style.marginBottom = "18px";
    modelsBox.style.marginBottom = "18px";
    standinBox.style.marginBottom = "18px";
    const standinBlocks = new Map();
    const modelBlocks = new Map();   // layer key -> {sig, el}: a block is rebuilt only when its data changes
    const cards = new Map();
    let selected = -1;

    function stat(label, value, small) {
      return h("div", { class: "stat" }, h("div", { class: "label", text: label }), h("div", { class: "value" }, value, small ? h("small", { text: ` ${small}` }) : null));
    }

    /** A layer's spending limits and how much of today's limit its runs have used. */
    function budgetStat(layer) {
      const b = layer.budget;
      const limits = [b.run !== null ? `${fmt.cost(b.run)}/run` : "", b.step !== null ? `${fmt.cost(b.step)}/call` : ""].filter(Boolean).join(" · ");
      const value = b.day !== null ? `${fmt.cost(b.today)} of ${fmt.cost(b.day)}` : fmt.cost(b.today);
      const el = stat(`budget today · ${layer.name}`, value, [limits, b.stops_today ? `${b.stops_today} budget stop${b.stops_today > 1 ? "s" : ""}` : ""].filter(Boolean).join(" · "));
      el.classList.add("budget-stat");
      el.dataset.layer = layer.key;
      if (b.day !== null && b.today >= b.day) el.classList.add("over");
      return el;
    }

    function card(run) {
      const el = cards.get(run.key) || h("div", { class: "run-card", tabindex: 0, onclick: () => go(`#/run/${enc(run.layer)}/${enc(run.id)}`) });
      const waits = run.queued || run.waiting;
      el.className = `run-card${waits ? " waiting" : ""}${el.classList.contains("selected") ? " selected" : ""}`;
      el.dataset.key = run.key;
      const current = run.current || {};
      const container = run.container;
      const action = run.queued ? phaseLine(run.queued.text, run.queued.since)
        : run.phase ? phaseLine(run.phase.text, run.phase.since)
        : (run.waiting ? `waiting for a free ${run.waiting} slot` : (current.action || "working"));
      replace(el,
        h("div", { class: "head" }, h("span", { class: `dot s-${waits ? "waiting" : "running"}` }),
          h("span", { class: "where", text: `${run.layer} · ${run.adw}` }), h("span", { class: "mono faint", text: run.id }),
          run.dry_run ? h("span", { class: "badge", text: "dry run" }) : null, hostBadge(run), promotionBadge(run), h("span", { class: "spacer" }), progress(run.steps)),
        h("div", { class: "title", text: run.title || "(no request text)" }),
        h("div", { class: "doing" }, h("span", { class: "step", text: current.step ? `▶ ${current.step}` : "▶" }),
          h("span", { class: "action" }, action)),
        h("div", { class: "facts" },
          h("span", {}, "elapsed ", h("b", { class: "num", "data-since": run.started || "", text: fmt.dur(now() - (run.started || now())) })),
          h("span", {}, "cost so far ", h("b", { class: "num", text: costOfLimit(run) }),
            costLabel(run) ? h("span", { class: "faint", text: " API-equivalent" }) : null, run.cost_partial ? h("span", { class: "faint", text: " +running step" }) : null),
          current.since ? h("span", {}, "step ", h("b", { class: "num", "data-since": current.since, text: fmt.dur(now() - current.since) })) : null,
          run.queued ? h("span", { class: "badge warn queued", title: run.queued.text, text: "queued" })
            : run.waiting && !run.phase ? h("span", { class: "badge warn", text: `waiting: ${run.waiting} slot` }) : null,
          run.ports && run.ports.length ? h("span", { class: "mono faint", text: `ports ${run.ports.join(",")}` }) : null),
        h("div", { class: "container", title: "container" }, container
          ? `⬡ ${container.name} · ${container.state || "?"}${container.cpu ? ` · CPU ${container.cpu}` : ""}${container.mem ? ` · ${container.mem}` : ""}${container.source === "run.log" ? " (from run.log)" : ""}`
          : "⬡ no container recorded"));
      cards.set(run.key, el);
      return el;
    }

    function render() {
      const runs = store.runList();
      const running = runs.filter((r) => r.status === "running").sort((a, b) => (a.started || 0) - (b.started || 0));
      const day = runs.filter((r) => r.started && r.started > now() - 86400);
      const finishedDay = day.filter((r) => r.status === "passed" || r.status === "failed" || r.status === "handed-over" || r.status === "lost");
      const handedDay = finishedDay.filter((r) => r.status === "handed-over").length;
      const costDay = day.reduce((sum, r) => sum + (r.cost || 0), 0);
      replace(strip,
        stat("running", running.length, running.filter((r) => r.waiting).length ? `${running.filter((r) => r.waiting).length} waiting` : ""),
        stat("runs, 24 h", day.length, finishedDay.length ? `${fmt.pct(finishedDay.filter((r) => r.status === "passed").length / finishedDay.length)} passed`
          + (handedDay ? ` · ${handedDay} handed over` : "") : ""),
        stat("cost, 24 h", fmt.cost(costDay), day.some((r) => costLabel(r)) ? "API-equivalent" : ""),
        ...store.layers.filter((l) => l.budget).map((l) => budgetStat(l)),
        stat("layers watched", store.layers.length),
        stat("all runs", runs.length));
      const keep = new Set(running.map((r) => r.key));
      for (const key of [...cards.keys()]) if (!keep.has(key)) { cards.get(key).remove(); cards.delete(key); }
      if (!running.length) {
        replace(grid, h("div", { class: "empty", text: store.loaded ? "Nothing is running right now. Start a workflow and it appears here within a second." : "connecting…" }));
      } else {
        const empty = grid.querySelector(".empty");
        if (empty) empty.remove();
        running.forEach((run, index) => {
          const el = card(run);
          if (grid.children[index] !== el) grid.insertBefore(el, grid.children[index] || null);
        });
      }
      const info = store.containers || {};
      containerNote.textContent = info.available ? `containers: ${info.note}` : (info.note || "");
      renderUsage();
      renderModels();
      renderStandins();
      renderPools();
      renderHosts(runs);
      renderRecent(runs);
    }

    /** The "Hosts" section: only for layers that place their runs on hosts. */
    function renderHosts(runs) {
      const placed = store.layers.filter((layer) => (layer.hosts || []).length);
      hostsHead.hidden = hostsBox.hidden = !placed.length;
      replace(hostsBox, placed.map((layer) => hostsPanel(layer, runs)));
    }

    function renderUsage() {
      replace(usage, store.layers.length ? store.layers.map((layer) => usagePanel(layer)) : h("div", { class: "empty", text: "no layers yet" }));
    }

    function renderModels() {
      if (!store.layers.length) { modelBlocks.clear(); replace(modelsBox, h("div", { class: "empty", text: "no layers yet" })); return; }
      const blocks = store.layers.map((layer) => {
        const sig = JSON.stringify([layer.name, layer.models]);
        const known = modelBlocks.get(layer.key);
        if (known && known.sig === sig) return known.el;
        const el = modelsPanel(layer);
        modelBlocks.set(layer.key, { sig, el });
        return el;
      });
      for (const key of [...modelBlocks.keys()]) if (!store.layers.some((l) => l.key === key)) modelBlocks.delete(key);
      if (blocks.length !== modelsBox.children.length || blocks.some((el, i) => modelsBox.children[i] !== el)) replace(modelsBox, blocks);
    }

    function renderStandins() {
      if (!store.layers.length) { standinBlocks.clear(); replace(standinBox, h("div", { class: "empty", text: "no layers yet" })); return; }
      const blocks = store.layers.map((layer) => {
        const asked = standinAsked.get(layer.key) || new Set();
        const sig = JSON.stringify([layer.name, layer.standin, waitingBefore(layer).map((r) => [r.id, !!r.suggestion]),
          store.runList().filter((r) => r.layer === layer.key && asked.has(r.id)).map((r) => [r.id, r.suggestion, r.bucket])]);
        const known = standinBlocks.get(layer.key);
        if (known && known.sig === sig) return known.el;
        const el = standinPanel(layer);
        standinBlocks.set(layer.key, { sig, el });
        return el;
      });
      for (const key of [...standinBlocks.keys()]) if (!store.layers.some((l) => l.key === key)) standinBlocks.delete(key);
      if (blocks.length !== standinBox.children.length || blocks.some((el, i) => standinBox.children[i] !== el)) {
        // a limit field a person types in is built again: its text is in standinDrafts, the focus is put back here
        const typing = document.activeElement && standinBox.contains(document.activeElement) && document.activeElement.dataset.limit
          ? [document.activeElement.closest(".standin-panel").dataset.layer, document.activeElement.dataset.limit] : null;
        standinRebuilding = true;
        try { replace(standinBox, blocks); } finally { standinRebuilding = false; }
        if (typing) {
          const field = [...standinBox.querySelectorAll(".standin-panel")].filter((n) => n.dataset.layer === typing[0])
            .map((n) => n.querySelector(`input[data-limit="${typing[1]}"]`))[0];
          if (field && !field.disabled) {
            field.focus();
            try {                                     // the caret goes to the end: a number field has no selection API
              field.type = "text";
              field.setSelectionRange(field.value.length, field.value.length);
            } catch (err) { /* the focus is enough */ } finally {
              field.type = "number";
            }
          }
        }
      }
    }

    function renderPools() {
      clear(pools);
      const idle = [];
      for (const layer of store.layers) {
        const data = store.slots[layer.key];
        if (!data) continue;
        const busy = Object.values(data.pools).some((p) => p.used) || (data.ports || []).some((p) => p.alive !== false)
          || store.runList().some((r) => r.layer === layer.key && r.status === "running");
        if (!busy) { idle.push(layer.key); continue; }
        const rows = Object.entries(data.pools).map(([pool, p]) => {
          const meter = h("span", { class: "meter" });
          for (let i = 0; i < p.total; i += 1) meter.appendChild(h("i", { class: i < p.used ? "on" : "" }));
          return h("div", { class: "pool-row", title: p.holders.map((x) => x.who).join("\n") || "free" },
            h("span", { text: pool }), meter, h("span", { class: "num", text: `${p.used}/${p.total}` }));
        });
        const ports = (data.ports || []).filter((p) => p.alive !== false).map((p) => `${p.run}: ${p.ports.join(",")}`).join("  ");
        pools.appendChild(h("div", { class: "pool" },
          h("div", { class: "name" }, h("a", { href: `#/layer/${enc(layer.key)}`, text: layer.key }),
            h("span", { class: "faint", text: data.source === "locks" ? "from lock files" : "inferred from run state" }),
            data.waiting && data.waiting.length ? h("span", { class: "badge warn", text: `${data.waiting.length} waiting` }) : null),
          rows, h("div", { class: "ports", text: ports ? `ports ${ports}` : "no leased ports" })));
      }
      if (idle.length) {
        pools.appendChild(h("div", { class: "pool" }, h("div", { class: "name" }, h("span", { text: `${idle.length} idle layer${idle.length === 1 ? "" : "s"}` }),
          h("span", { class: "faint", text: "no slot held, no port leased" })),
          h("div", { class: "ports" }, idle.map((key, i) => [i ? " · " : "", h("a", { href: `#/layer/${enc(key)}`, text: key })]))));
      }
      if (!pools.children.length) pools.appendChild(h("div", { class: "empty", text: "no layers yet" }));
    }

    function renderRecent(runs) {
      const done = runs.filter((r) => r.status !== "running").sort((a, b) => (b.ended || b.started || 0) - (a.ended || a.started || 0)).slice(0, 8);
      const body = h("tbody");
      for (const run of done) {
        body.appendChild(h("tr", { onclick: () => go(`#/run/${enc(run.layer)}/${enc(run.id)}`) },
          h("td", {}, pill(run.status)), h("td", { class: "num dim", text: fmt.ago(run.ended || run.started) }),
          h("td", { text: `${run.layer} · ${run.adw}` }), h("td", { class: "title-cell", text: run.title }),
          h("td", { class: "right num", text: fmt.dur(run.duration) }), h("td", { class: "right num", text: fmt.cost(run.cost) }),
          h("td", {}, outcomeBadge(run))));
      }
      if (!done.length) body.appendChild(h("tr", {}, h("td", { class: "dim", text: store.loaded ? "no finished runs yet" : "loading…" })));
      replace(recent, h("table", {}, body));
    }

    const off = store.on(throttle(render, 300));
    render();
    return {
      destroy: off,
      move(delta) {
        const list = [...grid.querySelectorAll(".run-card")];
        if (!list.length) return;
        list.forEach((el) => el.classList.remove("selected"));
        selected = Math.max(0, Math.min(list.length - 1, selected + delta));
        list[selected].classList.add("selected");
        list[selected].focus();
      },
      open() { const el = grid.querySelector(".run-card.selected"); if (el) el.click(); },
    };
  }

  // =========================================================================== views: Runs
  /** The buckets of the Runs view (attention() in dashboard.py): what needs someone first. */
  const RUN_VIEWS = [["needs-you", "Needs you"], ["running", "Running"], ["landed", "Landed"], ["settled", "Settled"], ["all", "All"]];

  /** "landed in 1a2b3c4 (patch-id), 2026-11-02": what put a handed-over run's work on its target. */
  function landedText(run) {
    if (run.landed_by) return `landed by ${run.landed_by} (integration)`;   // settled by its integration run
    const l = run.landing || {};
    if (l.state !== "landed") return run.reason || "";
    return `landed in ${l.commit || "?"} (${l.how || "?"})${l.at ? `, ${fmt.time(l.at).slice(0, 10)}` : ""}`;
  }

  /** What settled a run: "superseded by B", "replaced by NEW (running)", "abandoned by WHO: note". */
  function settledText(run) {
    if (run.superseded_by) return `superseded by ${run.superseded_by}`;
    if (run.replaced_by && !run.settled) return run.reason || `replaced by ${run.replaced_by}`;
    return run.reason || "";
  }

  /** settledText as nodes: a settlement whose `by` is an http(s) URL (a shipped run's pull request) links it. */
  function settledNodes(run) {
    const text = settledText(run);
    const by = run.settled && typeof run.settled.by === "string" ? run.settled.by : "";
    const at = by && isHttpUrl(by) ? text.indexOf(by) : -1;
    if (at < 0) return [text];
    return [text.slice(0, at), h("a", { href: by, target: "_blank", rel: "noopener", text: by, onclick: (e) => e.stopPropagation() }),
      text.slice(at + by.length)];
  }

  /** Start each failed run of `runs` again (POST /api/start {again}), one after the other; `report`
   * gets one line per run. The request key again-<id> starts one run however often it is sent. */
  async function startAgain(runs, report) {
    const lines = [];
    for (const run of runs) {
      try {
        const answer = await api.post("/api/start", { layer: run.layer, again: run.id, request_key: `again-${run.id}` });
        lines.push({ ok: true, text: `${run.id} → ${answer.run_id || answer.status}${answer.existing ? " (already started)" : ""}` });
      } catch (err) {
        lines.push({ ok: false, text: `${run.id}: ${err.message || err}` });
      }
      report(lines);
    }
    return lines;
  }

  const groupState = { open: new Set(), lines: [] };   // failure groups: expanded, and the last "Start all again" answers

  function RunsView(main, crumbs, route) {
    const params = { view: "needs-you", layer: "", adw: "", status: "", klass: "", from: "", to: "", q: "", sort: "time", dir: "desc", sug: "", appr: "", ...route.params };
    if (!RUN_VIEWS.some(([v]) => v === params.view)) params.view = "needs-you";
    const selects = {};
    const select = (name, label, values) => {
      const el = h("select", { "aria-label": label, onchange: () => { params[name] = el.value; update(); } },
        h("option", { value: "", text: `all ${label}` }), values.map((v) => h("option", { value: v, text: v, selected: params[name] === v })));
      selects[name] = el;
      return el;
    };
    const search = h("input", { type: "search", placeholder: "search requests, ids, errors  /", value: params.q, "aria-label": "search runs",
      oninput: debounce(() => { params.q = search.value.trim(); update(); }, 150) });
    const from = h("input", { type: "date", value: params.from, "aria-label": "from date", onchange: () => { params.from = from.value; update(); } });
    const to = h("input", { type: "date", value: params.to, "aria-label": "to date", onchange: () => { params.to = to.value; update(); } });
    const filters = h("div", { class: "filters" });
    const chips = h("div", { class: "chips", role: "tablist", "aria-label": "which runs" });
    const totals = h("div", { class: "strip" });
    const report = h("div", { class: "start-report", role: "status" });   // what "Start all again" did, kept while rows change
    const standinBar = h("div", { class: "standin-bar" });                // "Ask the stand-in for all N", for a selected layer
    const giveAll = h("div", { class: "assign-all-bar" });                // "Give all N to agents", in the Needs-you view
    const approveAll = h("div", { class: "assign-all-bar approve-all-bar" });   // "Approve & resume all N", in the Needs-you view
    const table = h("table");
    main.append(chips, filters, totals, standinBar, approveAll, giveAll, report, h("div", { class: "table-wrap" }, table));
    const showReport = (lines) => {
      groupState.lines = lines;
      replace(report, lines.map((line) => h("div", { class: line.ok ? "ok" : "error", text: line.text })));
    };
    showReport(groupState.lines);
    let selectedKey = null;
    let autoError = "";   // why the last click on the Automatic switch was refused; the switch itself is the layer's, not kept here

    function buildFilters() {
      const runs = store.runList();
      const uniq = (key) => [...new Set(runs.map((r) => r[key]).filter(Boolean))].sort();
      replace(filters, select("layer", "layers", store.layers.map((l) => l.key)), select("adw", "workflows", uniq("adw")),
        select("status", "statuses", ["running", "passed", "handed-over", "failed", "lost", "died", "waiting", "unknown"]), select("klass", "classes", uniq("klass")),
        h("label", {}, "from", from), h("label", {}, "to", to), search);
    }

    const bucketOf = (r) => r.bucket || (r.status === "running" || r.status === "unknown" ? "running" : "done");
    const inView = (r) => (params.view === "all" || bucketOf(r) === params.view)
      && !(params.view === "needs-you" && params.sug === "1" && !r.suggestion)
      && !(params.view === "needs-you" && params.appr === "1" && !(approvalOf(r) || shipApprovalOf(r)));

    function filtered(all) {
      const q = params.q.toLowerCase();
      const fromT = params.from ? new Date(`${params.from}T00:00:00`).getTime() / 1000 : null;
      const toT = params.to ? new Date(`${params.to}T23:59:59`).getTime() / 1000 : null;
      let runs = store.runList().filter((r) => (!params.layer || r.layer === params.layer) && (!params.adw || r.adw === params.adw)
        && (!params.status || r.status === params.status) && (!params.klass || r.klass === params.klass)
        && (!fromT || (r.started || 0) >= fromT) && (!toT || (r.started || 0) <= toT)
        && (!q || `${r.id} ${r.title} ${r.prompt} ${r.error} ${r.adw} ${r.layer} ${r.reason || ""}`.toLowerCase().includes(q))
        && (all || inView(r)));
      const key = { time: (r) => r.started || 0, cost: (r) => r.cost ?? -1, duration: (r) => (r.duration ?? (r.status === "running" ? now() - (r.started || now()) : -1)) }[params.sort] || ((r) => r.started || 0);
      runs.sort((a, b) => (key(a) - key(b)) * (params.dir === "asc" ? 1 : -1));
      return runs;
    }

    function median(values) {
      if (!values.length) return null;
      const sorted = [...values].sort((a, b) => a - b), mid = Math.floor(sorted.length / 2);
      return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
    }

    function header(label, sortKey, right) {
      const active = params.sort === sortKey;
      return h("th", { class: `${right ? "right " : ""}${sortKey ? "sortable" : ""}${active ? " sorted" : ""}${active && params.dir === "asc" ? " asc" : ""}`, text: label,
        onclick: sortKey ? () => { params.dir = active && params.dir === "desc" ? "asc" : "desc"; params.sort = sortKey; update(); } : null });
    }

    function renderChips() {
      const every = filtered(true);
      const count = (view) => (view === "all" ? every.length : every.filter((r) => bucketOf(r) === view).length);
      replace(chips, RUN_VIEWS.map(([view, label]) => h("button", { type: "button", role: "tab", class: `chip${params.view === view ? " active" : ""}`,
        "aria-selected": params.view === view ? "true" : "false", dataset: { view },
        onclick: () => { params.view = view; update(); } }, label, " ", h("span", { class: "num", text: `(${count(view)})` }))));
      const suggested = every.filter((r) => bucketOf(r) === "needs-you" && r.suggestion).length;
      if (params.view === "needs-you" && (suggested || params.sug === "1")) {
        chips.appendChild(h("button", { type: "button", class: `chip sug${params.sug === "1" ? " active" : ""}`, dataset: { view: "suggestion" },
          title: "runs the stand-in has a proposal for", "aria-pressed": params.sug === "1" ? "true" : "false",
          onclick: () => { params.sug = params.sug === "1" ? "" : "1"; update(); } }, "with a suggestion ", h("span", { class: "num", text: `(${suggested})` })));
      }
      const approvable = every.filter((r) => approvalOf(r) || shipApprovalOf(r)).length;
      if (params.view === "needs-you" && (approvable || params.appr === "1")) {
        chips.appendChild(h("button", { type: "button", class: `chip appr${params.appr === "1" ? " active" : ""}`, dataset: { view: "approval" },
          title: "runs that only wait for your approval: approve and they go on from where they stopped",
          "aria-pressed": params.appr === "1" ? "true" : "false",
          onclick: () => { params.appr = params.appr === "1" ? "" : "1"; update(); } }, "waiting for approval ", h("span", { class: "num", text: `(${approvable})` })));
      }
      const all = store.runList();
      const need = all.filter((r) => r.bucket === "needs-you").length;
      const waiting = all.filter((r) => r.bucket === "needs-you" && r.suggestion).length;
      const handled = store.layers.reduce((sum, l) => sum + (((l.standin || {}).counts || {}).today || 0), 0);
      const autoKey = oneLayer(every);
      const automatic = autoKey && ((store.layer(autoKey) || {}).assign_auto || {}).on;
      replace(crumbs, h("span", { class: "need-count", text: `${need} need${need === 1 ? "s" : ""} you` }),
        waiting || handled ? h("span", { class: "standin-count", text: ` · ${waiting} suggestion${waiting === 1 ? "" : "s"} · ${handled} handled by the stand-in today` }) : null,
        automatic ? h("span", { class: "assign-auto-count", text: " · automatic on" }) : null);
    }

    /** The one layer these rows are about: the selected one, else the only layer that has rows (or the only layer there is); "" for several. */
    function oneLayer(rows) {
      if (params.layer) return params.layer;
      const layers = [...new Set(rows.map((r) => r.layer))];
      if (layers.length === 1) return layers[0];
      return !layers.length && store.layers.length === 1 ? store.layers[0].key : "";
    }

    function renderStandinBar() {
      const layer = params.layer ? store.layer(params.layer) : null;
      const view = (layer && layer.standin) || {};
      const open = layer && view.available && view.writable && params.view === "needs-you" ? store.runList().filter((r) => r.layer === layer.key && askable(r)) : [];
      if (!open.length) { clear(standinBar); return; }
      const button = h("button", { type: "button", class: "btn ask-all", text: `Ask the stand-in for all ${open.length}`,
        title: "it proposes what to do with each of these runs; nothing else changes", onclick: async () => {
          button.disabled = true;
          try {
            const answer = await api.post("/api/standin", { layer: layer.key, runs: open.map((r) => r.id).slice(0, 200) });
            button.textContent = `asked about ${answer.queued} run(s); the proposals appear in the rows`;
          } catch (err) {
            button.disabled = false;
            button.textContent = `Ask the stand-in: ${err.message || err}`;
          }
        } });
      replace(standinBar, button);
    }

    function groupRow(group, members, columns, hosted) {
      const open = groupState.open.has(group.id);
      const again = h("button", { type: "button", class: "btn start-all", text: "Start all again", onclick: async (e) => {
        e.stopPropagation();
        const yes = await confirmDialog(`Start ${members.length} runs again?`,
          `${members.map((r) => r.id).join(", ")} failed at ${group.step} with the same reason. Each starts again from its own request and records which run it replaces.`,
          "Start all again");
        if (!yes) return;
        again.disabled = true;
        showReport([]);
        try { await startAgain(members, (lines) => showReport([{ ok: true, text: `Start all again (${group.step}):` }, ...lines])); }
        finally { again.disabled = false; }
      } });
      const toggle = h("button", { type: "button", class: "toggle", "aria-expanded": open ? "true" : "false", text: open ? "hide runs" : "show runs",
        onclick: (e) => { e.stopPropagation(); if (open) groupState.open.delete(group.id); else groupState.open.add(group.id); render(); } });
      return h("tr", { class: "group-row", dataset: { group: group.id } },
        h("td", {}, pill("failed")), h("td", { class: "num", text: fmt.time(Math.max(...members.map((r) => r.started || 0))) }),
        h("td", { text: members[0].layer }), h("td", { text: [...new Set(members.map((r) => r.adw))].join(", ") }),
        hosted ? h("td", { class: "host-cell" }) : null,
        h("td", { class: "mono dim", text: members.map((r) => r.id).join(" ") }),
        h("td", { class: "title-cell", colspan: columns - (hosted ? 7 : 6) }, h("b", { text: `${members.length} runs: ${group.step}, same reason` }),
          h("div", { class: "reason dim", text: group.reason || "" })),
        h("td", { class: "next" }, toggle, again));
    }

    /** "Give all N to agents": N = the shown needs-you rows that can be given to an agent (their layer has
     * adws/assign.py), walked as render() walks them: a failure group counts as one item, its newest shown
     * run, and its other runs stay under Needs you. The same items are what the dialog lists and starts;
     * one layer at a time. Beside it the layer's Automatic switch (layer.assign_auto of the snapshot), with
     * what the loop did under it. */
    function renderGiveAll(runs, needs) {
      const items = [];
      const seen = new Set();
      for (const r of needs ? runs : []) {
        if (!(r.assign && r.assign.script)) continue;
        if (r.group && r.group.count > 1) {
          if (seen.has(r.group.id)) continue;
          seen.add(r.group.id);
          const members = runs.filter((m) => m.group && m.group.id === r.group.id && m.assign && m.assign.script);
          const newest = members.reduce((a, b) => ((b.started || 0) > (a.started || 0) ? b : a));
          items.push({ run: newest, group: r.group, members });
        } else {
          items.push({ run: r, group: null, members: [r] });
        }
      }
      const layers = [...new Set(items.map((i) => i.run.layer))];
      const several = layers.length > 1;
      const key = several ? "" : layers[0] || oneLayer(runs);
      const auto = needs ? (several ? layers.map((l) => (store.layer(l) || {}).assign_auto).find((a) => a && a.available)
        : (store.layer(key) || {}).assign_auto) : null;
      const parts = [];
      if (auto && auto.available) {
        const on = !several && !!auto.on;
        const waiting = store.runList().filter((r) => r.layer === key && r.bucket === "needs-you").length;
        const toggle = h("button", { type: "button", class: "btn assign-auto", text: `Automatic: ${on ? "on" : "off"}`, "aria-pressed": on ? "true" : "false",
          disabled: several || !auto.writable,
          title: several ? "runs of several layers are shown: choose one layer in the filter first" : !auto.writable ? auto.why || ""
            : "the stand-in gives every run of this layer under Needs you to an agent, once, as its plan says; what only a person may decide stays here",
          onclick: async () => {
            if (!on) {
              const yes = await confirmDialog(`Give every run of ${key} to an agent automatically?`,
                `${waiting} run${waiting === 1 ? "" : "s"} wait now. Each is given to an agent once, as its plan says (resume, start again, integrate, address the review); `
                + "what only a person may decide stays with you. Nothing ships without the checks, the review and the gate. "
                + "It goes on for every run that stops later, until you switch it off.", "Switch on");
              if (!yes) return;
            }
            toggle.disabled = true;
            try {
              await api.post("/api/assign", { layer: key, action: "auto", on: !on });
              autoError = "";
            } catch (err) {
              autoError = `Automatic: ${err.message || err}`;
            }
            render();
          } });
        parts.push(toggle);
        if (autoError) parts.push(" ", h("span", { class: "badge warn assign-auto-error", text: autoError }));
        if (!several) {
          if (auto.error) parts.push(h("div", { class: "why error", text: auto.error }));
          if (auto.on && auto.loop !== "on") parts.push(h("div", { class: "faint assign-auto-idle", text: `it does nothing in this dashboard (${auto.loop})` }));
          const log = auto.log || [];
          if (log.length) {
            parts.push(h("div", { class: "assign-auto-log" }, log.map((e) => h("div", { class: e.status === "error" ? "error" : "", dataset: { run: e.run },
              text: e.status === "started" ? `${e.run} → ${e.run_id && e.run_id !== e.run ? e.run_id : "resumed in place"} (${e.kind})`
                : e.status === "skipped" ? `${e.run}: stays with you: ${e.why}` : `${e.run}: ${e.why}` }))));
          }
        }
      }
      if (!items.length) { replace(giveAll, parts); return; }
      const button = h("button", { type: "button", class: "btn integrate assign-all", text: `Give all ${items.length} to agents`,
        disabled: layers.length !== 1,
        title: layers.length !== 1 ? "runs of several layers are shown: choose one layer in the filter first"
          : "see what an agent would do for each run, in the order they start; nothing starts until you confirm",
        onclick: async () => {
          const results = await assignAllDialog(layers[0], items);
          if (!results) return;
          showReport([{ ok: true, text: `Give all to agents (${layers[0]}):` }, ...results.map((r) => ({ ok: r.status !== "error",
            text: r.status === "started" ? `${r.run} → ${r.run_id && r.run_id !== r.run ? r.run_id : "resumed in place"} (${r.kind})` : `${r.run}: ${r.status}${r.why ? `: ${r.why}` : ""}` }))]);
        } });
      replace(giveAll, button, h("span", { class: "faint", text: " each run's plan is shown first" }), parts);
    }

    /** "Approve & resume all N": N = the shown needs-you runs that only wait for an approval; one layer at a time. */
    function renderApproveAll(runs, needs) {
      const mine = needs ? runs.filter((r) => approvalOf(r)) : [];
      const ships = needs ? runs.filter((r) => shipApprovalOf(r)) : [];
      if (!mine.length && !ships.length) { replace(approveAll); return; }
      const layers = [...new Set(mine.map((r) => r.layer))];
      const shipLayers = [...new Set(ships.map((r) => r.layer))];
      // "Approve & ship all N": the shown runs whose gate only asked for a person's yes; one layer at a time
      const shipButton = ships.length ? h("button", { type: "button", class: "btn approve-ship-all", text: `Approve & ship all ${ships.length}`,
        disabled: shipLayers.length !== 1,
        title: shipLayers.length !== 1 ? "runs of several layers are shown: choose one layer in the filter first"
          : "see what you approve for each run; nothing is recorded until you confirm",
        onclick: async () => {
          const answer = await approveShipDialog(shipLayers[0], ships.map((r) => ({ run: r.id, title: r.title || r.problem || "", approval: shipApprovalOf(r) })));
          if (!answer) return;
          const results = answer.results || [{ run: ships[0].id, status: answer.status, message: answer.message }];
          const ok = (r) => r.status === "merged" || r.status === "shipped";
          showReport([{ ok: true, text: `Approve & ship (${shipLayers[0]}):` }, ...results.map((r) => ({ ok: ok(r),
            text: ok(r) ? `${r.run} → ${r.message || r.status}` : `${r.run}: refused${r.reason ? ` (${r.reason})` : ""}: ${r.message || ""}` }))]);
          render();
        } }) : null;
      const button = !mine.length ? null : h("button", { type: "button", class: "btn approve-resume-all", text: `Approve & resume all ${mine.length}`,
        disabled: layers.length !== 1,
        title: layers.length !== 1 ? "runs of several layers are shown: choose one layer in the filter first"
          : "see what you approve for each run; nothing is recorded until you confirm",
        onclick: async () => {
          const answer = await approveResumeDialog(layers[0], mine.map((r) => ({ run: r.id, title: r.title || r.problem || "", approval: approvalOf(r) })));
          if (!answer) return;
          const results = answer.results || [{ run: mine[0].id, status: answer.status, message: answer.message, run_id: answer.run_id }];
          showReport([{ ok: true, text: `Approve & resume (${layers[0]}):` }, ...results.map((r) => ({ ok: r.status === "resumed",
            text: r.status === "resumed" ? `${r.run} → ${r.message || "resumed"}` : `${r.run}: refused${r.reason ? ` (${r.reason})` : ""}: ${r.message || ""}` }))]);
        } });
      replace(approveAll, button, button && shipButton ? " " : null, shipButton, h("span", { class: "faint", text: " what you approve is listed first" }));
    }

    /** The row's Approve & resume: the button, what it approves, and what the last one answered. */
    function approveCell(run) {
      const approval = approvalOf(run);
      const result = h("span", { class: "approve-result" }, approveResultNodes(approveResults.get(run.key)));
      const shipping = shipApprovalOf(run);
      if (shipping) {                                    // a gate stop that only needs a yes: Approve & merge / Approve & ship
        const ship = shipping.ship;
        const shipButton = h("button", { type: "button", class: "btn primary approve-ship", text: ship.label || "Approve & ship", dataset: { way: ship.way || "" },
          title: "the checks and the review passed and the gate asked for a person: see exactly what you approve first",
          onclick: async (event) => {
            event.stopPropagation();
            const answer = await approveShipDialog(run.layer, [{ run: run.id, title: run.title || run.problem || "", approval: shipping }]);
            if (!answer) return;
            approveResults.set(run.key, { text: answer.message || answer.status || "approved", url: "", at: Date.now() });
            showReport([{ ok: true, text: `${run.id}: ${answer.message || answer.status || "approved"}` }]);
            render();
          } });
        return h("div", { class: "approve-cell" }, shipButton,
          h("span", { class: "approve-items", title: (shipping.items || []).map((item) => item.text).join("\n") },
            (ship.reasons || []).join(", "), " · ", shipSize(ship), " → ", shipTarget(ship)), result);
      }
      if (!approval) return approveResults.has(run.key) ? h("div", { class: "approve-cell" }, result) : null;
      const button = h("button", { type: "button", class: "btn primary approve-resume", text: "Approve & resume",
        title: "approve what this run waits for; it goes on from where it stopped, and nothing ships without the checks, the review and the gate",
        onclick: async (event) => {
          event.stopPropagation();
          const answer = await approveResumeDialog(run.layer, [{ run: run.id, title: run.title || run.problem || "", approval }]);
          if (!answer) return;
          approveResults.set(run.key, { text: answer.message || "resumed", url: answer.url || "", at: Date.now() });
          showReport([{ ok: true, text: `${run.id}: ${answer.message || "resumed"}` }]);
          render();
        } });
      return h("div", { class: "approve-cell" }, button,
        h("span", { class: "approve-items", title: (approval.items || []).map((item) => item.text).join("\n"), text: itemsLine(approval) }), result);
    }

    /** "duplicate of NEW": an older run of a request whose newer run is under Running or Needs you too. */
    function duplicateBadge(run) {
      return run.duplicate_of ? h("span", { class: "badge duplicate-of", text: `duplicate of ${run.duplicate_of}`,
        title: "the same request has a newer run: settle this one, or look at the newer one" }) : null;
    }

    /** Each row that duplicates another right after the row it names; the order is kept otherwise. */
    function duplicatesTogether(runs) {
      const ids = new Set(runs.map((r) => `${r.layer}/${r.id}`));
      const after = new Map();
      for (const run of runs) {
        const target = run.duplicate_of ? `${run.layer}/${run.duplicate_of}` : "";
        if (target && target !== `${run.layer}/${run.id}` && ids.has(target)) {
          if (!after.has(target)) after.set(target, []);
          after.get(target).push(run);
        }
      }
      const placed = new Set([...after.values()].flat());
      const out = [];
      for (const run of runs) {
        if (placed.has(run)) continue;
        out.push(run, ...(after.get(`${run.layer}/${run.id}`) || []));
      }
      return out;
    }

    function runRow(run, needs, hosted) {
      const open = () => go(`#/run/${enc(run.layer)}/${enc(run.id)}`);
      const base = [h("td", {}, pill(run.status)), h("td", { class: "num", text: fmt.time(run.started) }), h("td", { text: run.layer }), h("td", { text: run.adw }),
        hosted ? h("td", { class: "host-cell" }, hostBadge(run)) : null,
        h("td", { class: "mono dim", text: run.id })];
      if (needs) {
        return h("tr", { "data-key": run.key, class: `${run.key === selectedKey ? "selected" : ""}${run.group ? " group-member" : ""}`, onclick: open },
          ...base, h("td", { class: "title-cell", title: run.prompt, text: run.title || run.problem || "" }),
          h("td", { class: "reason" }, limitBadge(run) || budgetBadge(run), duplicateBadge(run), run.duplicate_of ? " " : null, run.reserved ? "" : run.reason || "",
            run.suggestion ? h("div", { class: "proposal", text: proposalText(run) }) : null, standinNote(run)),
          h("td", { class: "next mono" }, run.next || "", approveCell(run), run.assign && run.assign.script
            ? h("button", { type: "button", class: "btn integrate assign-open", text: "Give to an agent",
              title: "an agent takes this run from where it stopped; you see the plan first, and nothing ships without the checks, the review and the gate",
              onclick: (event) => { event.stopPropagation(); go(routeHash(["run", run.layer, run.id], { assign: "1" })); } }) : null));
      }
      const bucket = bucketOf(run);
      const why = bucket === "landed" ? h("span", { class: "landing", text: landedText(run) })
        : bucket === "settled" ? h("span", { class: "landing settled" }, settledNodes(run)) : null;
      return h("tr", { "data-key": run.key, "data-bucket": bucket, class: run.key === selectedKey ? "selected" : "", onclick: open },
        ...base, h("td", { text: run.klass }),
        h("td", { class: "title-cell", title: run.prompt, text: run.title || run.problem || "" }), h("td", {}, progress(run.steps)),
        h("td", { class: "right num", ...(run.status === "running" ? { "data-since": run.started } : {}), text: run.status === "running" ? fmt.dur(now() - (run.started || now())) : fmt.dur(run.duration) }),
        h("td", { class: "right num", text: fmt.cost(run.cost) }), h("td", { class: "right num dim", text: fmt.tokens((run.tokens || {}).out) }),
        h("td", {}, why || outcomeBadge(run), why ? null : promotionBadge(run), brokeBatchBadge(run), run.dry_run ? h("span", { class: "badge", text: "dry" }) : null,
          duplicateBadge(run)));
    }

    function render() {
      renderChips();
      renderStandinBar();
      const listed = filtered();
      const runs = params.view === "needs-you" || params.view === "running" ? duplicatesTogether(listed) : listed;
      const finished = runs.filter((r) => r.status === "passed" || r.status === "failed" || r.status === "handed-over" || r.status === "lost");
      const passed = finished.filter((r) => r.status === "passed").length;
      const handedOver = finished.filter((r) => r.status === "handed-over").length;
      const costs = runs.map((r) => r.cost).filter((c) => c !== null && c !== undefined);
      const durations = finished.map((r) => r.duration).filter((d) => d !== null && d !== undefined);
      const stat = (label, value, small) => h("div", { class: "stat" }, h("div", { class: "label", text: label }), h("div", { class: "value" }, value, small ? h("small", { text: ` ${small}` }) : null));
      replace(totals, stat("runs", runs.length, `${finished.length} finished`), stat("pass rate", fmt.pct(finished.length ? passed / finished.length : null), `${passed}/${finished.length}`),
        stat("handed over", handedOver),
        stat("total cost", fmt.cost(costs.reduce((a, b) => a + b, 0))), stat("median cost", fmt.cost(median(costs))),
        stat("median time", fmt.dur(median(durations))), stat("total time", fmt.dur(durations.reduce((a, b) => a + b, 0))));
      const hosted = runs.some((r) => r.host);   // a host column only when a layer places its runs
      const body = h("tbody");
      const needs = params.view === "needs-you";
      renderApproveAll(runs, needs);
      renderGiveAll(runs, needs);
      const columns = (needs ? 8 : 12) + (hosted ? 1 : 0);
      const shown = new Set();
      for (const run of runs) {
        const group = needs && run.group && run.group.count > 1 ? run.group : null;
        if (group) {   // a failure group shows once, where its newest run would be
          if (shown.has(group.id)) continue;
          shown.add(group.id);
          const members = runs.filter((r) => r.group && r.group.id === group.id);
          body.appendChild(groupRow(group, members, columns, hosted));
          if (groupState.open.has(group.id)) for (const member of members) body.appendChild(runRow(member, true, hosted));
          continue;
        }
        body.appendChild(runRow(run, needs, hosted));
      }
      const empty = !store.loaded ? "loading…" : needs ? "nothing needs you" : "no runs match";
      if (!runs.length) body.appendChild(h("tr", {}, h("td", { colspan: columns, class: "dim", text: empty })));
      const head = needs
        ? [header("status"), header("started", "time"), header("layer"), header("workflow"), hosted ? header("host") : null, header("id"), header("request"), header("reason"), header("next")]
        : [header("status"), header("started", "time"), header("layer"), header("workflow"), hosted ? header("host") : null, header("id"), header("class"),
          header("request"), header("steps"), header("time", "duration", true), header("cost", "cost", true), header("out tok", null, true),
          header(params.view === "landed" ? "landed" : params.view === "settled" ? "settled" : "outcome")];
      table.className = needs ? "needs-you" : "";
      replace(table, h("thead", {}, h("tr", {}, head)), body);
    }

    function update() {
      history.replaceState(null, "", routeHash(["runs"], params));
      render();
    }

    buildFilters();
    render();
    const off = store.on(throttle((kind) => { if (kind === "snapshot" || kind === "layers") buildFilters(); render(); }, 400));
    return {
      destroy: off,
      accepts: () => false,
      searchInput: search,
      pageState: () => ({ selected: selectedKey || "" }),   // the voice helper's page: the selected row
      move(delta) {
        const rows = [...table.querySelectorAll("tbody tr[data-key]")];
        if (!rows.length) return;
        let index = rows.findIndex((r) => r.dataset.key === selectedKey);
        index = Math.max(0, Math.min(rows.length - 1, index + delta));
        rows.forEach((r) => r.classList.remove("selected"));
        rows[index].classList.add("selected");
        rows[index].scrollIntoView({ block: "nearest" });
        selectedKey = rows[index].dataset.key;
      },
      open() { const row = table.querySelector("tbody tr.selected"); if (row) row.click(); },
    };
  }

  // =========================================================================== views: Run detail
  const promotionForm = new Map();   // run key -> {by, comment, picked}: kept while the card is rebuilt

  /** One line for a delivery request (delivery_request.py): the pull request's link, or the file's path
   * (served from the layer), with its state as a badge and what the last cycle did; or why there is none. */
  function requestLine(req, layerKey) {
    if (!req) return null;
    if (req.skipped) return h("span", { class: "request-line faint", "data-role": "delivery-request", text: `skipped: ${req.skipped}` });
    if (req.none) return h("span", { class: "request-line faint", "data-role": "delivery-request", text: `none: ${req.none}` });
    const url = /^https?:\/\//.test(req.url || "") ? req.url : "";
    const where = url ? h("a", { href: url, target: "_blank", rel: "noopener", text: req.number ? `#${req.number} ${url}` : url })
      : req.path ? h("a", { href: `/files/${enc(layerKey)}/${String(req.path).split("/").map(enc).join("/")}`, target: "_blank", rel: "noopener" },
        h("code", { text: req.path }))
        : h("span", { class: "faint", text: req.action === "nothing-to-deliver" ? `${req.source} is not ahead of ${req.target}` : "" });
    const state = ["open", "merged", "closed"].includes(req.state) ? req.state : "";
    return h("span", { class: "request-line", "data-role": "delivery-request" },
      req.source && req.target ? h("span", { class: "mono", text: `${req.source} → ${req.target} ` }) : null, where,
      state ? h("span", { class: `badge req-${state}`, text: state }) : null,
      req.action ? h("span", { class: "badge", text: req.action }) : null,
      req.error ? h("span", { class: "badge bad", title: req.error, text: "error" }) : null);
  }

  /** The promotion card of a promotion run: the changes with their acceptance criteria and the proof of
   * each, the decisions so far, the pack, and Accept / Refuse (revert | patch) / Approve all / Continue,
   * which POST /api/promotion (the layer's own adws/promote.py records the decision or resumes the run). */
  function promotionCard(detail, layerKey, reload) {
    const p = detail.promotion, sm = detail.summary;
    const key = `${layerKey}/${p.id}`;
    const form = promotionForm.get(key) || { by: localStorage.getItem("al.promotion.by") || "", comment: "", picked: new Set() };
    promotionForm.set(key, form);
    const note = h("div", { class: "promotion-note", role: "status" });
    const status = p.approval_status || {};
    const fileLink = (rel, label) => h("a", { href: `/files/${enc(layerKey)}/${rel}`, target: "_blank", rel: "noopener", text: label });
    const send = async (body, done) => {
      form.by = by.value.trim();
      form.comment = comment.value;
      if (body.action === "decide" && !form.by) { replace(note, h("span", { class: "badge warn", text: "your name goes with every decision" })); by.focus(); return; }
      localStorage.setItem("al.promotion.by", form.by);
      try {
        const answer = await api.post("/api/promotion", { layer: layerKey, from: p.from, to: p.to, ...body,
          ...(body.action === "decide" ? { by: form.by, comment: form.comment } : {}) });
        replace(note, h("span", { class: "badge ok", text: done(answer) }));
        if (body.action === "decide") { form.comment = ""; form.picked.clear(); }
        reload();
      } catch (error) {
        replace(note, h("span", { class: "badge warn", text: error.message }));
      }
    };
    const proofItem = (item) => {
      const unaffected = item.outcome === "not-affected";
      const mark = unaffected ? GLYPH["not-affected"] : item.ok ? "✓" : "✗";
      const cls = unaffected ? "s-not-affected" : item.ok ? "ok" : "bad";
      if ((item.kind === "image" || item.kind === "video") && item.path) {
        return h("li", { class: cls }, `${mark} ${item.kind} `, fileLink(item.path, item.label));
      }
      return h("li", { class: cls, text: `${mark} ${item.label}` });
    };
    const decided = (change) => change.status === "refused"
      ? h("span", { class: "badge warn", text: `refused by ${change.by}${change.excluded ? ` · ${change.excluded}` : ""}` })
      : change.status === "accepted" ? h("span", { class: "badge ok", text: `accepted by ${change.by}` })
        : h("span", { class: "badge", text: "undecided" });
    const rows = p.changes.map((change) => {
      const pick = h("input", { type: "checkbox", "aria-label": `select change ${change.id}`, disabled: !p.can_decide || !!change.excluded,
        onchange: (e) => { if (e.target.checked) form.picked.add(change.id); else form.picked.delete(change.id); } });
      pick.checked = form.picked.has(change.id);
      return h("div", { class: `promotion-change s-${change.status}`, "data-change": change.id },
        h("div", { class: "card-head" }, pick, h("h3", { text: change.title || change.id }), h("span", { class: "mono dim", text: change.id }),
          h("span", { class: "badge", text: change.klass }), h("span", { class: "spacer" }), decided(change),
          change.patch_run && change.patch_run.run_id ? h("a", { class: "badge info", href: `#/run/${enc(layerKey)}/${enc(change.patch_run.run_id)}`, text: `patch run ${change.patch_run.run_id}` }) : null),
        change.comment ? h("div", { class: "why", text: `“${change.comment}”` }) : null,
        h("ul", { class: "criteria" }, change.criteria.map((c) => h("li", { class: c.uncovered ? "uncovered" : "" },
          h("span", { text: c.criterion }), c.uncovered ? h("span", { class: "badge warn", text: "no proof" }) : null,
          h("ul", { class: "proof" }, c.proof.map(proofItem))))),
        change.files.length ? h("div", { class: "faint mono", text: change.files.join("  ") }) : null);
    });
    const by = h("input", { type: "text", class: "promotion-by", placeholder: "your name", maxlength: 80, value: form.by, "aria-label": "your name" });
    const comment = h("textarea", { class: "promotion-comment", placeholder: "comment (why)", maxlength: 2000, rows: 2, "aria-label": "comment" });
    comment.value = form.comment;
    const picked = () => [...form.picked];
    const needPick = (verb) => { if (!picked().length) { replace(note, h("span", { class: "badge warn", text: `select the changes to ${verb}` })); return false; } return true; };
    const button = (text, cls, onclick, enabled = true) => h("button", { type: "button", class: `toggle ${cls}`, text, disabled: !enabled, onclick });
    const can = p.can_decide && sm.status !== "running";
    const actions = h("div", { class: "promotion-actions" }, by, comment,
      h("div", { class: "buttons" },
        button("Accept selected", "accept", () => needPick("accept") && send({ action: "decide", decision: "accept", changes: picked() }, () => `accepted ${picked().join(", ")}`), can),
        button("Refuse · revert", "refuse", () => needPick("refuse") && send({ action: "decide", decision: "refuse", then: "revert", changes: picked() }, () => "refused: it is reverted when the promotion continues"), can),
        button("Refuse · patch run", "refuse", () => needPick("refuse") && send({ action: "decide", decision: "refuse", then: "patch", changes: picked() }, () => "refused: reverted, and a patch run starts with your comment"), can),
        button("Approve all", "approve", () => send({ action: "decide", decision: "approve", changes: [] }, () => "approved"), can),
        button("Continue", "continue", () => send({ action: "continue" }, (a) => `continuing promotion ${a.run_id}`), p.open && sm.status !== "running")),
      note);
    const decisions = (p.decisions || []).map((d) => h("li", {}, h("b", { text: d.by }), ` ${d.decision} ${(d.scope || []).join(", ")}`,
      d.then ? ` (then ${d.then})` : "", d.comment ? ` — “${d.comment}”` : "", h("span", { class: "faint", text: ` ${d.at}${d.kind !== "human" ? ` · ${d.kind}` : ""}` })));
    const stopped = p.stopped ? h("div", { class: "badge warn", text: `stopped at ${p.stopped.step}: ${p.stopped.reason}` }) : null;
    return h("div", { class: "card promotion-card" },
      h("div", { class: "card-head" }, h("h2", { text: `Promote ${p.from_branch} → ${p.to_branch}` }),
        h("span", { class: "badge", text: `${p.method} · ${p.approval}${p.approval !== "auto" ? ` × ${p.approvers}` : ""}` }),
        p.open ? h("span", { class: "badge waiting", text: status.why || "open" }) : h("span", { class: "badge", text: p.closed_at ? "closed" : "not open" }),
        h("span", { class: "spacer" }), p.pack ? fileLink(p.pack, "open the presentation pack") : null,
        ...Object.entries(p.records || {}).map(([name, rel]) => fileLink(rel, name))),
      stopped,
      p.request ? h("div", { class: "promotion-request" }, h("span", { class: "dim", text: "delivery request " }), requestLine(p.request, layerKey)) : null,
      (p.notes || []).length ? h("ul", { class: "issues" }, p.notes.map((n) => h("li", { text: n }))) : null,
      p.review_video ? reviewVideoPanel(p.review_video, layerKey, send, can) : null,
      h("div", { class: "promotion-changes" }, rows),
      p.can_decide ? actions : null,
      decisions.length ? h("details", { class: "promotion-decisions", open: true }, h("summary", { text: `decisions (${decisions.length})` }), h("ul", {}, decisions)) : null);
  }

  /** The review video of a promotion (al demo): the player, chapters that seek, each scene with its
   * assertions and what it was generated from, the commits in no change, and the reviewed mark. The
   * video comes from the promotion's own folder through /files; every text is set as text. */
  function reviewVideoPanel(rv, layerKey, send, can) {
    const clock = (t) => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;
    const src = rv.video ? `/files/${enc(layerKey)}/${rv.video.split("/").map(enc).join("/")}` : "";
    const video = rv.video ? h("video", { class: "review-video-player", src, preload: "metadata", "aria-label": "review video" }) : null;
    if (video) video.controls = true;
    const mark = rv.reviewed ? h("span", { class: "badge ok review-video-mark", text: `reviewed by ${rv.reviewed.by}`, title: rv.reviewed.at })
      : rv.required ? h("span", { class: "badge warn review-video-mark", text: "required: not reviewed yet" })
        : h("span", { class: "badge review-video-mark", text: "advisory" });
    const seek = (start) => { if (!video) return; video.currentTime = start; const playing = video.play(); if (playing && playing.catch) playing.catch(() => {}); };
    const chapters = (rv.chapters || []).map((c) => h("li", {},
      h("button", { type: "button", class: `chapter k-${c.kind === "note" ? "note" : "recorded"}`, "data-start": String(c.start),
        disabled: !video, onclick: () => seek(c.start) },
      h("span", { class: "mono", text: clock(c.start) }), h("span", { class: "chapter-title", text: c.title || c.scene }))));
    const author = { agent: "demo-author", pinned: "pinned", scripts: "scripts" };
    const scenes = (rv.scenes || []).map((sc) => {
      const recorded = sc.status === "recorded";
      const from = [...new Set((sc.sources || []).map((x) => x.what).filter(Boolean))];
      const checks = (sc.assertions || []).map((a) => h("li", { class: a.ok ? "ok" : "bad", text: `${a.ok ? "✓" : "✗"} ${a.that} ${a.value}` }));
      return h("li", { class: `review-video-scene s-${recorded ? "recorded" : "note"}`, "data-scene": sc.name },
        h("div", { class: "scene-head" },
          h("span", { class: `badge ${recorded ? "ok" : ""}`, text: recorded ? "✓ recorded" : "note" }),
          h("span", { class: "scene-title", text: sc.title || sc.name }),
          h("span", { class: "mono dim", text: [sc.by, sc.ref].filter(Boolean).join(" ") || sc.name }),
          h("span", { class: "badge", text: recorded || !sc.wanted || sc.wanted === sc.kind ? sc.kind : `${sc.wanted} → note` })),
        !recorded && (sc.why || sc.note) ? h("div", { class: "scene-why", text: sc.why || sc.note }) : null,
        checks.length ? h("ul", { class: "proof" }, checks) : null,
        h("div", { class: "faint scene-from" },
          from.length ? h("span", { text: `generated from: ${from.join(", ")}` }) : null,
          author[sc.author] ? h("span", { text: `${from.length ? " · " : ""}by: ${author[sc.author]}` }) : null));
    });
    const total = rv.notes_total || (rv.notes || []).length;
    const notes = total ? h("details", { class: "review-video-notes" },
      h("summary", { text: `${total} commit${total === 1 ? "" : "s"} without a change: no visual change` }),
      h("ul", {}, (rv.notes || []).map((n) => h("li", {}, h("span", { class: "mono dim", text: n.commit }), ` ${n.subject}`)))) : null;
    return h("div", { class: "review-video", "data-status": rv.status },
      h("div", { class: "card-head" }, h("h3", { text: "Review video" }), mark,
        rv.video && rv.seconds ? h("span", { class: "faint", text: clock(rv.seconds) }) : null,
        !rv.video && rv.why ? h("span", { class: "dim review-video-why", text: rv.why }) : null,
        rv.refused ? h("span", { class: "badge warn review-video-refused", text: rv.refused }) : null,
        h("span", { class: "spacer" }),
        h("button", { type: "button", class: "toggle approve review-video-reviewed", text: "Mark reviewed", disabled: !(can && rv.video),
          title: "you watched this video; your name goes with the mark",
          onclick: () => send({ action: "decide", decision: "reviewed", changes: [] }, () => "marked reviewed") })),
      video ? h("div", { class: "review-video-body" }, video, chapters.length ? h("ol", { class: "review-video-chapters" }, chapters) : null) : null,
      scenes.length ? h("ul", { class: "review-video-scenes" }, scenes) : null,
      notes);
  }

  const settleForm = new Map();   // run key -> {as, by, note}: kept while the card is rebuilt

  /** The settle card of a finished run nobody settled yet: a person records that it needs nothing more
   * (landed, superseded, abandoned or shipped, with a run, a commit or a pull request's URL and a note); POST /api/settle
   * writes agents/<id>/settlement.json and nothing else. */
  function settleCard(detail, layerKey, reload) {
    const sm = detail.summary;
    const form = settleForm.get(sm.key) || { as: sm.landing && sm.landing.state === "landed" ? "landed" : "abandoned", by: "", note: "" };
    settleForm.set(sm.key, form);
    const note = h("div", { class: "settle-note", role: "status" });
    const as = h("select", { class: "settle-as", "aria-label": "settle as", onchange: () => { form.as = as.value; } },
      ["landed", "superseded", "abandoned", "shipped"].map((v) => h("option", { value: v, text: v, selected: form.as === v })));
    const by = h("input", { type: "text", class: "settle-by mono", placeholder: "by run or commit; shipped: the pull request URL", maxlength: 300, value: form.by,
      "aria-label": "by run, commit or pull request URL", title: "shipped: the pull request's URL or the commit; it is listed as landed once git shows it",
      oninput: () => { form.by = by.value; } });
    const why = h("textarea", { class: "settle-note-text", placeholder: "note (optional)", maxlength: 500, rows: 2, "aria-label": "note",
      oninput: () => { form.note = why.value; } });
    why.value = form.note;
    const who = h("input", { type: "text", class: "settle-who", placeholder: "your name", maxlength: 80,
      value: localStorage.getItem("al.settle.who") || localStorage.getItem("al.promotion.by") || "", "aria-label": "your name" });
    // The two evidence buttons only read (GET /api/settle/evidence): they show what was compared and, when
    // something was found, fill the form in. Nothing is written until the person clicks Settle.
    const evidenceBox = h("div", { class: "settle-evidence", role: "status" });
    const showEvidence = (found) => {
      form.evidence = found;
      replace(evidenceBox, h("div", { class: "evidence-head", text: found.kind === "landed" ? "Has it landed?" : "What replaced it?" }),
        h("ul", {}, (found.evidence || []).map((line) => h("li", { text: line }))),
        found.found ? h("div", { class: "evidence-proposal", text: `Proposed: settle as ${found.as} by ${found.by}. Nothing is written until you click the button below.` })
          : found.no_commits ? h("div", { class: "evidence-no-commits", text: found.why })
          : h("div", { class: "evidence-none faint", text: `Nothing to propose${found.why ? `: ${found.why}` : ""}.` }));
      // a run with no commits of its own past its start base cannot be landed: abandoned or superseded
      // (the override is `al settle --allow-no-commits`, a person's, never the page's)
      as.querySelector('option[value="landed"]').disabled = !!found.no_commits;
      if (found.no_commits) {
        form.as = "abandoned";
        as.value = form.as;
        button.textContent = "Settle";
      } else if (found.found) {
        form.as = found.as; form.by = found.by; form.note = found.note || "";
        as.value = form.as; by.value = form.by; why.value = form.note;
        button.textContent = `Settle as ${found.as} by ${found.by}`;
      } else {
        button.textContent = "Settle";
      }
    };
    const evidenceButton = (cls, label, kind, title) => {
      const b = h("button", { type: "button", class: `btn ${cls}`, text: label, title, onclick: async () => {
        b.disabled = true;
        try {
          showEvidence(await api(`/api/settle/evidence?layer=${enc(layerKey)}&run=${enc(sm.id)}&kind=${kind}`));
        } catch (error) {
          replace(evidenceBox, h("span", { class: "badge warn", text: error.message }));
        } finally {
          b.disabled = false;
        }
      } });
      return b;
    };
    const canGive = !!(sm.assign && sm.assign.script);
    // a batch run (kit workflow verify-batch) is never given to an agent: no button, and no `al gen` hint
    const batchRun = !!(sm.acts_on && sm.acts_on.kind === "batch");
    const resolve = sm.bucket === "needs-you" && !batchRun
      ? h("button", { type: "button", class: "btn primary integrate assign-open", text: "Give to an agent", disabled: !canGive,
        title: canGive ? "an agent takes this run from where it stopped; you see the plan first, and nothing ships without the checks, the review and the gate"
          : "run `al gen` to add adws/assign.py",
        onclick: () => { assignOpen.add(sm.key); reload(true); } }) : null;
    const button = h("button", { type: "button", class: "btn primary settle-go", text: "Settle", onclick: async () => {
      button.disabled = true;
      localStorage.setItem("al.settle.who", who.value.trim());
      try {
        const answer = await api.post("/api/settle", { layer: layerKey, run: sm.id, as: as.value, by: by.value.trim(), note: why.value, who: who.value.trim() });
        settleForm.delete(sm.key);
        replace(note, h("span", { class: "badge ok", text: `settled as ${answer.record.as}` }));
        reload();
      } catch (error) {
        replace(note, h("span", { class: "badge warn", text: error.message }));
      } finally {
        button.disabled = false;
      }
    } });
    const card = h("div", { class: "card settle-card" },
      h("div", { class: "card-head" }, h("h2", { text: "Settle this run" }), h("span", { class: "spacer" }),
        h("span", { class: "faint", text: "it leaves Needs you; nothing of the run is deleted" })),
      sm.reason ? h("div", { class: "settle-reason", text: `${sm.reason}${sm.next ? ` · next: ${sm.next}` : ""}` }) : null,
      h("div", { class: "settle-actions" }, resolve,
        evidenceButton("settle-check-landed", "Check if it has landed", "landed", "compare its work with the target branch now; nothing is written"),
        evidenceButton("settle-find-replaced", "Find what replaced it", "replaced", "look for a later run that names it, starts it again or has the same source; nothing is written")),
      evidenceBox,
      h("div", { class: "settle-fields" }, as, by, who, why, h("div", { class: "buttons" }, button, note)));
    if (form.evidence) showEvidence(form.evidence);
    return card;
  }

  const integrateOpen = new Set();       // run keys whose "Resolve with an agent" preview is open
  const integratePreviews = new Map();   // run key -> {at, promise}: one preview (and its confirmation) per look

  function loadPreview(layerKey, sm, fresh) {
    const cached = integratePreviews.get(sm.key);
    if (cached && !fresh && Date.now() - cached.at < 60000) return cached.promise;
    const promise = fetch(`/api/integrate/preview?layer=${enc(layerKey)}&run=${enc(sm.id)}`, { credentials: "same-origin", cache: "no-store" })
      .then(async (response) => {
        let data = null;
        try { data = await response.json(); } catch (_err) { data = null; }
        if (!response.ok) throw new Error((data && data.error) || `${response.status} preview`);
        return data;
      });
    integratePreviews.set(sm.key, { at: Date.now(), promise });
    promise.catch(() => integratePreviews.delete(sm.key));
    return promise;
  }

  /** "Resolve with an agent": what the integration will do (GET /api/integrate/preview: the branch, the
   * target, the conflicted files, the steps), then Start (POST /api/integrate with the preview's nonce),
   * which goes to the new run's page. A run the runtime refuses shows its words and no start button. */
  function integrateCard(detail, layerKey) {
    const sm = detail.summary;
    const content = h("div", { class: "integrate-preview", text: "looking at what it would do…" });
    const note = h("div", { class: "integrate-note", role: "status" });
    const close = h("button", { type: "button", class: "toggle integrate-close", text: "close", onclick: () => {
      integrateOpen.delete(sm.key);
      card.remove();
    } });
    const card = h("div", { class: "card integrate-card" },
      h("div", { class: "card-head" }, h("h2", { text: "Resolve with an agent" }), h("span", { class: "spacer" }),
        h("span", { class: "faint", text: "what will happen; nothing starts until you confirm" }), close),
      content, note);
    const sha = (text) => String(text || "").slice(0, 7);
    const show = (p) => {
      if (!p.eligible) {
        replace(content, h("div", { class: "integrate-refused" }, h("span", { class: "badge warn", text: "cannot be integrated" }),
          h("span", { class: "refusal", text: ` ${p.reason}: ${p.why}` })),
          h("div", { class: "faint", text: "A person merges it, or settles it below." }));
        return;
      }
      const generated = new Set(p.generated || []);
      const files = p.conflicts === null || p.conflicts === undefined ? h("span", { class: "faint", text: p.note || "known once it starts" })
        : !p.conflicts.length ? h("span", { class: "clean", text: "none: the branch applies cleanly (no agent is needed for the resolve step)" })
          : h("ul", { class: "conflicts" }, p.conflicts.map((name) => h("li", {}, h("span", { class: "mono", text: name }),
            generated.has(name) ? " " : null, generated.has(name) ? h("span", { class: "badge", text: "generated: regenerated, not merged by hand" }) : null)));
      const tier = h("select", { class: "integrate-tier", "aria-label": "model tier" },
        h("option", { value: "", text: "the layer's tiers (heavy for the resolve step)" }),
        (p.tiers || []).map((name) => h("option", { value: name, text: `every agent step on ${name}` })));
      const start = h("button", { type: "button", class: "btn primary integrate-start", text: "Start the integration",
        disabled: !(p.start && p.start.enabled && p.nonce), title: p.start && !p.start.enabled ? p.start.why : "", onclick: async () => {
          start.disabled = true;
          try {
            const answer = await api.post("/api/integrate", { layer: layerKey, run: sm.id, action: "start", confirm: p.nonce, model_set: tier.value });
            integrateOpen.delete(sm.key);
            integratePreviews.delete(sm.key);
            location.hash = answer.url;
          } catch (error) {
            integratePreviews.delete(sm.key);
            replace(note, h("span", { class: "badge warn", text: error.message }));
            if (error.status === 409) loadPreview(layerKey, sm, true).then(show).catch(() => {});
            else start.disabled = false;
          }
        } });
      const kv = (pairs) => h("dl", { class: "kv" }, pairs.filter(([, v]) => v !== null && v !== undefined && v !== "").map(([k, v]) => [h("dt", { text: k }), h("dd", {}, v)]));
      replace(content, kv([
        ["branch", h("span", {}, h("span", { class: "mono", text: p.branch }), ` at ${sha(p.tip)} (it is not changed)`)],
        ["target", h("span", {}, h("span", { class: "mono", text: p.target }), ` at ${sha(p.target_head)}`)],
        ["conflicted files", files],
        ["steps", (p.steps || []).join(" → ")],
        ["approval", p.approval === "person" ? "waits for your approval before it ships" : ""],
        ["queue", (p.ahead || []).length ? `queued behind ${p.ahead.join(", ")}` : ""],
        ["models", tier],
      ]), h("div", { class: "buttons" }, start,
        p.start && !p.start.enabled ? h("span", { class: "faint", text: p.start.why }) : null));
    };
    loadPreview(layerKey, sm, false).then(show).catch((error) => {
      replace(content, h("span", { class: "badge warn", text: error.message }));
    });
    return card;
  }

  const assignOpen = new Set();       // run keys whose "Give to an agent" plan is open
  const assignPreviews = new Map();   // run key -> {at, promise}: one preview (and its confirmation) per look
  const assignForm = new Map();       // run key -> {note, override}: kept while the card is rebuilt
  const ASSIGN_KINDS = { integrate: "bring it onto its target", blockers: "address the review's blockers", proof: "collect the proof",
    person: "a person decides", check: "resume from the failed check", resume: "resume", "start-again": "start again", none: "nothing to give" };

  function loadAssign(layerKey, sm, fresh) {
    const cached = assignPreviews.get(sm.key);
    if (cached && !fresh && Date.now() - cached.at < 60000) return cached.promise;
    const promise = fetch(`/api/assign/preview?layer=${enc(layerKey)}&run=${enc(sm.id)}`, { credentials: "same-origin", cache: "no-store" })
      .then(async (response) => {
        let data = null;
        try { data = await response.json(); } catch (_err) { data = null; }
        if (!response.ok) throw new Error((data && data.error) || `${response.status} preview`);
        return data;
      });
    assignPreviews.set(sm.key, { at: Date.now(), promise });
    promise.catch(() => assignPreviews.delete(sm.key));
    return promise;
  }

  /** "Give to an agent": the plan that follows from why the run stopped (GET /api/assign/preview: why it
   * stopped, the steps, for an integration the branch, the target and the conflicted files, the blockers,
   * what only a person decides, the earlier attempts and the limit), a sentence for the agent, then Start
   * (POST /api/assign with the preview's nonce), which goes to the run to watch. A "needs a person" item is
   * approved here by name ("I approve this, continue"); the card then shows the remaining plan. */
  function assignCard(detail, layerKey, reload) {
    const sm = detail.summary;
    const form = assignForm.get(sm.key) || { note: "", override: false };
    assignForm.set(sm.key, form);
    const content = h("div", { class: "assign-preview", text: "looking at what it would do…" });
    const note = h("div", { class: "assign-note", role: "status" });
    const close = h("button", { type: "button", class: "toggle assign-close", text: "close", onclick: () => {
      assignOpen.delete(sm.key);
      card.remove();
    } });
    const card = h("div", { class: "card assign-card" },
      h("div", { class: "card-head" }, h("h2", { text: "Give to an agent" }), h("span", { class: "spacer" }),
        h("span", { class: "faint", text: "what will happen; nothing starts until you confirm" }), close),
      content, note);
    const sha = (text) => String(text || "").slice(0, 7);
    const kv = (pairs) => h("dl", { class: "kv" }, pairs.filter(([, v]) => v !== null && v !== undefined && v !== "").map(([k, v]) => [h("dt", { text: k }), h("dd", {}, v)]));
    const refresh = () => loadAssign(layerKey, sm, true).then(show).catch((error) => {
      replace(content, h("span", { class: "badge warn", text: error.message }));
    });
    const planSteps = (steps) => {   // a line that starts with three spaces belongs to the step before it
      const list = h("ol", { class: "assign-steps" });
      for (const line of steps || []) {
        if (/^ {3}/.test(line) && list.lastChild) list.lastChild.appendChild(h("div", { class: "sub dim", text: line.trim() }));
        else list.appendChild(h("li", { text: line }));
      }
      return list;
    };
    const decision = (p, d) => {
      const open = d.approvable && !d.approved;
      const who = open ? h("input", { type: "text", class: "assign-who", placeholder: "your name", maxlength: 80,
        value: localStorage.getItem("al.settle.who") || localStorage.getItem("al.promotion.by") || "", "aria-label": "your name" }) : null;
      const approve = open ? h("button", { type: "button", class: "btn primary assign-approve", text: "I approve this, continue",
        disabled: !(p.start && p.start.enabled && p.nonce), title: p.start && !p.start.enabled ? p.start.why : "you approve exactly this item; nothing starts yet",
        onclick: async () => {
          approve.disabled = true;
          localStorage.setItem("al.settle.who", who.value.trim());
          try {
            const answer = await api.post("/api/assign", { layer: layerKey, run: sm.id, action: "approve", item: d.id, who: who.value.trim(), confirm: p.nonce });
            assignPreviews.set(sm.key, { at: Date.now(), promise: Promise.resolve(answer) });
            replace(note, h("span", { class: "badge ok", text: "approved: this is what remains" }));
            show(answer);
          } catch (error) {
            replace(note, h("span", { class: "badge warn", text: error.message }));
            if (error.status === 409) refresh();
            else approve.disabled = false;
          }
        } }) : null;
      return h("div", { class: `assign-decision${d.approved ? " approved" : ""}`, dataset: { item: d.id } },
        h("div", {}, h("span", { class: `badge ${d.approved ? "ok" : "warn"}`, text: d.approved ? `approved by ${d.approved.by}` : open ? "a person decides" : "a person's only" }),
          " ", h("span", { class: "decision-text", text: d.text })),
        d.approved ? h("div", { class: "faint", text: `${d.approved.at || ""}; it is quoted to the agent and to the review` })
          : open ? h("div", { class: "buttons" }, who, approve)
            : h("div", { class: "faint", text: "This is never given to an agent: do it yourself, or settle the run below." }));
    };
    const show = (p) => {
      const stop = p.stop || {};
      const merge = p.integrate && p.integrate.eligible ? p.integrate : null;
      const refusal = p.integrate && !p.integrate.eligible && p.integrate.reason ? `${p.integrate.reason}: ${p.integrate.why}` : "";
      const generated = new Set((merge && merge.generated) || []);
      const files = !merge ? null : merge.conflicts === null || merge.conflicts === undefined ? h("span", { class: "faint", text: "known once it starts" })
        : !merge.conflicts.length ? h("span", { class: "clean", text: "none: the branch applies cleanly (no agent is needed for the resolve step)" })
          : h("ul", { class: "conflicts" }, merge.conflicts.map((name) => h("li", {}, h("span", { class: "mono", text: name }),
            generated.has(name) ? " " : null, generated.has(name) ? h("span", { class: "badge", text: "generated: regenerated, not merged by hand" }) : null)));
      const decisions = p.decisions || [], attempts = p.attempts || [];
      const limited = p.blocked === "limit";
      const startable = p.kind !== "none" && p.kind !== "person" && (!p.blocked || limited);
      const text = h("input", { type: "text", class: "assign-note-text", placeholder: "add a sentence for the agent (optional)", maxlength: 500,
        value: form.note, "aria-label": "a sentence for the agent", oninput: () => { form.note = text.value; } });
      const override = limited ? h("input", { type: "checkbox", class: "assign-override", checked: form.override,
        onchange: () => { form.override = override.checked; ready(); } }) : null;
      const start = h("button", { type: "button", class: "btn primary assign-start", text: "Start",
        title: p.start && !p.start.enabled ? p.start.why : "", onclick: async () => {
          start.disabled = true;
          try {
            const answer = await api.post("/api/assign", { layer: layerKey, run: sm.id, action: "start", confirm: p.nonce,
              note: text.value.trim(), override: !!(override && override.checked) });
            assignOpen.delete(sm.key);
            assignPreviews.delete(sm.key);
            assignForm.delete(sm.key);
            if (location.hash === answer.url) reload(); else location.hash = answer.url;
          } catch (error) {
            assignPreviews.delete(sm.key);
            replace(note, h("span", { class: "badge warn", text: error.message }));
            if (error.status === 409) refresh();
            else ready();
          }
        } });
      function ready() { start.disabled = !(p.start && p.start.enabled && p.nonce && (!limited || (override && override.checked))); }
      ready();
      replace(content, kv([
        ["stopped", h("span", { class: "assign-stopped", text: stop.why || p.status || "" })],
        ["plan", h("div", { class: "assign-plan", dataset: { kind: p.kind } },
          h("div", {}, h("span", { class: "badge info assign-kind", text: ASSIGN_KINDS[p.kind] || p.kind }), " ", h("b", { class: "assign-summary", text: p.summary || "" })),
          p.kind === "person" || p.kind === "none" ? null : planSteps(p.steps))],
        ["cannot start", p.blocked && !limited && p.kind !== "person" ? h("span", { class: "assign-refused" },
          h("span", { class: "badge warn", text: p.blocked }), h("span", { class: "refusal", text: ` ${p.blocked_why || ""}` })) : ""],
        ["a person decides", decisions.length ? h("div", { class: "assign-decisions" }, decisions.map((d) => decision(p, d))) : ""],
        ["refused", refusal ? h("span", { class: "assign-refused" }, h("span", { class: "refusal", text: refusal })) : ""],
        ["branch", merge ? h("span", {}, h("span", { class: "mono", text: merge.branch }), ` at ${sha(merge.tip)} (it is not changed)`) : ""],
        ["target", merge ? h("span", {}, h("span", { class: "mono", text: merge.target }), ` at ${sha(merge.target_head)}`) : ""],
        ["conflicted files", files],
        ["steps", merge ? (merge.steps || []).join(" → ") : ""],
        ["approval", merge && merge.approval === "person" ? "waits for your approval before it ships" : ""],
        ["queue", merge && (merge.ahead || []).length ? `queued behind ${merge.ahead.join(", ")}` : ""],
        ["blockers", (p.blockers || []).length ? h("ul", { class: "issues assign-blockers" }, p.blockers.map((b) => h("li", { class: "sev-blocker" },
          h("div", { class: "desc", text: b.description || "" }), b.resolution ? h("div", { class: "res", text: `resolution: ${b.resolution}` }) : null))) : ""],
        ["proof found", (p.found || []).length ? h("span", { class: "mono", text: p.found.join(", ") }) : ""],
        ["proof commands", (p.commands || []).length ? h("span", { class: "mono", text: p.commands.join(" ; ") }) : ""],
        ["resumes from", p.from_step ? `${p.from_step}${p.tier ? ` (agent steps on the ${p.tier} tier)` : ""}` : ""],
        ["attempts", attempts.length ? h("ul", { class: "assign-attempts" }, attempts.map((a) => h("li", {},
          `${a.at ? `${fmt.time(Date.parse(a.at) / 1000)} · ` : ""}by ${a.by || "?"}${a.who ? ` (${a.who})` : ""} · ${a.kind || "?"} · `,
          a.run ? h("a", { class: "mono", href: `#/run/${enc(layerKey)}/${enc(a.run)}`, text: a.run }) : "no run",
          ` · ${a.outcome === "started" ? "running" : a.outcome || "?"}${a.why ? `: ${a.why}` : ""}`))) : ""],
        ["limit", h("span", { class: `assign-limit${limited ? " reached" : ""}`,
          text: `given to an agent ${givenCount(p.clicks, " times")}${limited ? `: ${p.blocked_why || "the limit is reached"}` : ""}` })],
        ["note", startable ? text : ""],
        ["override", limited ? h("label", { class: "assign-override-label" }, override, " give it once more (override)") : ""],
      ]), h("div", { class: "buttons" }, startable ? start : null,
        p.start && !p.start.enabled ? h("span", { class: "faint", text: p.start.why }) : null,
        !startable && p.kind === "person" && !decisions.some((d) => d.approvable && !d.approved)
          ? h("span", { class: "faint", text: "A person does this, or settles the run below." }) : null));
    };
    loadAssign(layerKey, sm, false).then(show).catch((error) => {
      replace(content, h("span", { class: "badge warn", text: error.message }));
    });
    return card;
  }

  // ---- Approve & resume: a run under Needs you that waits only for a person's approval (its summary's
  // `approval`, read from agents/<id>/approvable.json). One dialog and one endpoint for the row button,
  // "Approve & resume all N", the run page's banner and the proof-plan box's Approve button.
  const approveResults = new Map();   // run key -> {text, url, at}: what the last approve & resume answered
  // An approval of kind `ship` (a gate stop that only needs a yes) has its own buttons, dialog and endpoint.
  const isShipApproval = (approval) => !!(approval && approval.kind === "ship" && approval.ship);
  const approvalOf = (run) => (run && run.bucket === "needs-you" && run.approval && !isShipApproval(run.approval) ? run.approval : null);
  const shipApprovalOf = (run) => (run && run.bucket === "needs-you" && isShipApproval(run.approval) ? run.approval : null);
  const isHttpUrl = (text) => /^https?:\/\//.test(String(text || ""));
  const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
  const shipSize = (ship) => `${ship.diff_lines} lines, ${plural(ship.files_total, "file")}`;
  /** Where an approved run goes: its pull request (a link only for an http(s) URL), else the target branch. */
  function shipTarget(ship) {
    return isHttpUrl(ship.pr_url)
      ? h("a", { class: "approve-ship-target", href: ship.pr_url, target: "_blank", rel: "noopener", text: ship.pr_url, onclick: (e) => e.stopPropagation() })
      : h("span", { class: "mono approve-ship-target", text: ship.target || "?" });
  }
  /** Exactly what a ship approval approves: the gate's reasons, the diff size and files, the target or the
   * pull request, every check with its state, and what happens after. Text only. */
  function shipFacts(approval) {
    const ship = approval.ship;
    const files = ship.files || [];
    const more = (ship.files_total || 0) - files.length;
    return h("div", { class: "approve-ship-facts" },
      h("ul", { class: "approve-ship-reasons" }, (ship.reasons || []).map((reason) => h("li", { class: "mono", text: reason }))),
      h("div", { class: "approve-ship-size" }, `${ship.diff_lines} lines in ${plural(ship.files_total, "file")}`),
      files.length ? h("div", { class: "mono dim approve-ship-files" }, files.join("\n"), more > 0 ? `\nand ${more} more` : "") : null,
      h("div", { class: "approve-ship-to" }, ship.way === "merge" ? "merges into " : isHttpUrl(ship.pr_url) ? "pull request " : "for ", shipTarget(ship),
        ship.commit ? h("span", { class: "mono dim", text: ` (${String(ship.commit).slice(0, 7)})` }) : null),
      h("ul", { class: "approve-ship-checks" }, (ship.checks || []).map((check) => h("li", { dataset: { state: check.state || "" } },
        h("span", { class: "mono", text: check.name }), check.phase === "gate" ? h("span", { class: "dim", text: " (gate)" }) : null,
        " ", h("span", { class: "approve-ship-check-state", text: check.state })))),
      approval.after ? h("div", { class: "dim approve-after", text: `after: ${approval.after}` }) : null);
  }
  function itemsLine(approval) {
    const text = ((approval && approval.items) || []).map((item) => item.text || item.id).join("; ");
    return text.length > 140 ? `${text.slice(0, 139)}…` : text;
  }
  /** The answer of an approve & resume, as nodes (text only, and a link to the run that continues). */
  function approveResultNodes(result) {
    if (!result) return [];
    return [result.text || "", result.url ? " " : null, result.url ? h("a", { href: result.url, text: "open the run", onclick: (e) => e.stopPropagation() }) : null];
  }

  /** The confirmation of Approve & resume for one run or several of one layer (`entries`: [{run, title,
   * approval}]): every item in full, where each run resumes and what happens after, the person's name
   * (remembered) and an optional note. Confirm posts /api/approve-resume and resolves with the answer
   * (one run: {status, message, run_id, url}; several: {resumed, results}); null when cancelled. */
  function approveResumeDialog(layerKey, entries) {
    return new Promise((resolve) => {
      const overlay = document.getElementById("overlay");
      let done = false;
      let watch = null;
      const finish = (answer) => {
        if (done) return;
        done = true;
        if (watch) watch.disconnect();
        overlay.hidden = true;
        clear(overlay);
        overlay.onclick = null;
        resolve(answer);
      };
      const single = entries.length === 1;
      const who = h("input", { type: "text", class: "approve-who", placeholder: "your name", maxlength: 80, "aria-label": "your name",
        value: localStorage.getItem("al.approve.who") || localStorage.getItem("al.settle.who") || "" });
      const noteText = h("input", { type: "text", class: "approve-note-text", placeholder: "a note, kept with the approval (optional)",
        maxlength: 500, "aria-label": "a note (optional)" });
      const note = h("div", { class: "assign-note", role: "status" });
      const cancel = h("button", { class: "btn confirm-cancel", type: "button", text: "Cancel", onclick: () => finish(null) });
      const go = h("button", { class: "btn primary approve-resume-go", type: "button", text: "Approve & resume", disabled: !who.value.trim() });
      who.oninput = () => { go.disabled = !who.value.trim(); };
      go.onclick = async () => {
        const name = who.value.trim();
        if (!name) return;
        go.disabled = true;
        localStorage.setItem("al.approve.who", name);
        const one = (entry) => ({ run: entry.run, items: entry.approval.items.map((item) => item.id), token: entry.approval.token });
        const body = single ? { layer: layerKey, ...one(entries[0]), who: name, note: noteText.value.trim() }
          : { layer: layerKey, runs: entries.map(one), who: name, note: noteText.value.trim() };
        try {
          finish(await api.post("/api/approve-resume", body));
        } catch (error) {
          if (!single && error.data && Array.isArray(error.data.results)) { finish(error.data); return; }
          replace(note, h("span", { class: "badge warn", text: error.message }));
          go.disabled = false;
        }
      };
      const title = single ? `Approve & resume run ${entries[0].run}` : `Approve & resume ${entries.length} runs of ${layerKey}`;
      const list = h("ol", { class: "approve-resume-list" }, entries.map((entry) => h("li", { dataset: { run: entry.run } },
        h("span", { class: "mono", text: entry.run }), " ", h("span", { class: "dim", text: entry.title || "" }),
        h("ul", { class: "approve-resume-items" }, (entry.approval.items || []).map((item) => h("li", { dataset: { item: item.id } },
          h("span", { text: item.text || item.id }),
          (item.paths || []).length ? h("div", { class: "mono dim approve-paths", text: item.paths.join("\n") }) : null))),
        h("div", { class: "dim approve-after" }, entry.approval.from_step ? `resumes from ${entry.approval.from_step}` : "",
          entry.approval.from_step && entry.approval.after ? " · " : "", entry.approval.after ? `after: ${entry.approval.after}` : ""))));
      replace(overlay, h("div", { class: "panel start-confirm approve-resume-dialog", role: "dialog", "aria-modal": "true", "aria-label": title,
        dataset: { role: "approve-resume-dialog" }, onclick: (e) => e.stopPropagation() },
        h("h3", { text: title }),
        h("p", { class: "confirm-message", text: "You approve exactly what is listed; it is recorded with your name, the time and your note, and the run goes on from where it stopped. Nothing ships without the checks, the review and the gate." }),
        h("div", { class: "approve-resume-scroll" }, list),
        h("div", { class: "approve-resume-fields" }, who, noteText), note,
        h("div", { class: "confirm-buttons" }, cancel, go)));
      overlay.hidden = false;
      overlay.onclick = () => finish(null);
      watch = new MutationObserver(() => { if (overlay.hidden) finish(null); });
      watch.observe(overlay, { attributes: true, attributeFilter: ["hidden"] });
      (who.value.trim() ? go : who).focus();
    });
  }

  /** The confirmation of Approve & ship / Approve & merge for one run or several of one layer (`entries`:
   * [{run, title, approval}], approvals of kind ship): per run the gate's reasons, the diff size and files,
   * the target or the pull request, every check and what happens after; the person's name (remembered) and
   * an optional note. Confirm posts /api/approve-ship and resolves with the answer (one run: {status,
   * message, run_id, url}; several: {approved, results}); null when cancelled. */
  function approveShipDialog(layerKey, entries) {
    return new Promise((resolve) => {
      const overlay = document.getElementById("overlay");
      let done = false;
      let watch = null;
      const finish = (answer) => {
        if (done) return;
        done = true;
        if (watch) watch.disconnect();
        overlay.hidden = true;
        clear(overlay);
        overlay.onclick = null;
        resolve(answer);
      };
      const single = entries.length === 1;
      const label = single ? (entries[0].approval.ship.label || "Approve & ship") : `Approve & ship ${entries.length} runs`;
      const who = h("input", { type: "text", class: "approve-who", placeholder: "your name", maxlength: 80, "aria-label": "your name",
        value: localStorage.getItem("al.approve.who") || localStorage.getItem("al.settle.who") || "" });
      const noteText = h("input", { type: "text", class: "approve-note-text", placeholder: "a note, kept with the approval (optional)",
        maxlength: 500, "aria-label": "a note (optional)" });
      const note = h("div", { class: "assign-note", role: "status" });
      const cancel = h("button", { class: "btn confirm-cancel", type: "button", text: "Cancel", onclick: () => finish(null) });
      const go = h("button", { class: "btn primary approve-ship-go", type: "button", text: label, disabled: !who.value.trim() });
      who.oninput = () => { go.disabled = !who.value.trim(); };
      go.onclick = async () => {
        const name = who.value.trim();
        if (!name) return;
        go.disabled = true;
        localStorage.setItem("al.approve.who", name);
        const one = (entry) => ({ run: entry.run, token: entry.approval.token });
        const body = single ? { layer: layerKey, ...one(entries[0]), who: name, note: noteText.value.trim() }
          : { layer: layerKey, runs: entries.map(one), who: name, note: noteText.value.trim() };
        try {
          finish(await api.post("/api/approve-ship", body));
        } catch (error) {
          if (!single && error.data && Array.isArray(error.data.results)) { finish(error.data); return; }
          replace(note, h("span", { class: "badge warn", text: error.message }));
          go.disabled = false;
        }
      };
      const title = single ? `${label}: run ${entries[0].run}` : `Approve & ship ${entries.length} runs of ${layerKey}`;
      const list = h("ol", { class: "approve-resume-list approve-ship-list" }, entries.map((entry) => h("li", { dataset: { run: entry.run } },
        h("span", { class: "mono", text: entry.run }), " ", h("span", { class: "dim", text: entry.title || "" }),
        single ? null : h("span", { class: "badge", text: entry.approval.ship.label || "Approve & ship" }),
        shipFacts(entry.approval))));
      replace(overlay, h("div", { class: "panel start-confirm approve-resume-dialog approve-ship-dialog", role: "dialog", "aria-modal": "true", "aria-label": title,
        dataset: { role: "approve-ship-dialog" }, onclick: (e) => e.stopPropagation() },
        h("h3", { text: title }),
        h("p", { class: "confirm-message", text: "The checks and the review passed; the gate asked for a person, and this is that yes. You approve exactly what is listed; it is recorded with your name, the time and your note. A merge is fast-forward only and never into the default branch; everything else is settled as shipped, and a person or the forge merges it." }),
        h("div", { class: "approve-resume-scroll" }, list),
        h("div", { class: "approve-resume-fields" }, who, noteText), note,
        h("div", { class: "confirm-buttons" }, cancel, go)));
      overlay.hidden = false;
      overlay.onclick = () => finish(null);
      watch = new MutationObserver(() => { if (overlay.hidden) finish(null); });
      watch.observe(overlay, { attributes: true, attributeFilter: ["hidden"] });
      (who.value.trim() ? go : who).focus();
    });
  }

  /** "Give all N to agents" of the Needs-you view: the plans of the shown items of one layer in the order
   * they would start (GET /api/assign/bulk?runs=, each item's run; a failure group's item is its newest
   * run), then Start N (POST /api/assign {action: "bulk"} with that preview's nonce and the same runs).
   * Resolves with the answer's results, or null when the person cancelled. */
  function assignAllDialog(layerKey, items) {
    return new Promise((resolve) => {
      const overlay = document.getElementById("overlay");
      let done = false;
      let watch = null;
      const finish = (answer) => {
        if (done) return;
        done = true;
        if (watch) watch.disconnect();
        overlay.hidden = true;
        clear(overlay);
        overlay.onclick = null;
        resolve(answer);
      };
      const list = h("div", { class: "assign-bulk-list", text: "looking at what each would do…" });
      const note = h("div", { class: "assign-note", role: "status" });
      const go = h("button", { class: "btn primary confirm-go assign-bulk-start", type: "button", text: "Start", disabled: true });
      const cancel = h("button", { class: "btn confirm-cancel", type: "button", text: "Cancel", onclick: () => finish(null) });
      const title = `Give the stopped runs of ${layerKey} to agents`;
      replace(overlay, h("div", { class: "panel start-confirm assign-bulk", role: "dialog", "aria-modal": "true", "aria-label": title,
        onclick: (e) => e.stopPropagation() },
        h("h3", { text: title }),
        h("p", { class: "confirm-message", text: "In this order: resumes and restarts first, then one integration at a time. Nothing ships without the checks, the review and the gate." }),
        list, note, h("div", { class: "confirm-buttons" }, cancel, go)));
      overlay.hidden = false;
      overlay.onclick = () => finish(null);
      watch = new MutationObserver(() => { if (overlay.hidden) finish(null); });
      watch.observe(overlay, { attributes: true, attributeFilter: ["hidden"] });
      cancel.focus();
      const ids = items.map((i) => i.run.id);
      const groupOf = new Map(items.filter((i) => i.group).map((i) => [i.run.id, i]));
      const groupLine = (run) => {
        const item = groupOf.get(run);
        if (!item) return null;
        const others = item.members.filter((m) => m.id !== run).map((m) => m.id).join(" ");
        return h("div", { class: "assign-group dim",
          text: `newest of ${item.members.length} runs failing at ${item.group.step} the same way; the others (${others}) stay under Needs you` });
      };
      api(`/api/assign/bulk?layer=${enc(layerKey)}&runs=${ids.map(enc).join(",")}`).then((p) => {
        if (done) return;
        replace(list, h("ol", { class: "assign-bulk-plans" }, (p.plans || []).map((plan) => h("li", { class: plan.skip ? "skipped" : "", dataset: { run: plan.run } },
          h("span", { class: "mono", text: plan.run }), " ", h("span", { class: "dim", text: plan.title || "" }),
          h("div", { class: plan.skip ? "skip dim" : "summary", text: plan.skip ? `skipped: ${plan.skip}` : plan.summary || plan.kind }),
          groupLine(plan.run))))
          , !(p.plans || []).length ? h("div", { class: "dim", text: "none of the shown runs can be given" }) : null);
        go.textContent = `Start ${p.startable || 0}`;
        go.disabled = !(p.start && p.start.enabled && p.nonce && p.startable);
        if (p.start && !p.start.enabled) replace(note, h("span", { class: "faint", text: p.start.why }));
        go.onclick = async () => {
          go.disabled = true;
          try {
            const answer = await api.post("/api/assign", { layer: layerKey, action: "bulk", confirm: p.nonce, runs: ids });
            finish(answer.results || []);
          } catch (error) {
            replace(note, h("span", { class: "badge warn", text: error.message }));
          }
        };
      }).catch((error) => { replace(list, h("span", { class: "badge warn", text: error.message })); });
    });
  }

  /** On an integration run that waits at its approve step: who approves, then it ships. */
  function approveCard(detail, layerKey, reload) {
    const sm = detail.summary;
    const note = h("div", { class: "integrate-note", role: "status" });
    const who = h("input", { type: "text", class: "approve-who", placeholder: "your name", maxlength: 80,
      value: localStorage.getItem("al.settle.who") || localStorage.getItem("al.promotion.by") || "", "aria-label": "your name" });
    const button = h("button", { type: "button", class: "btn primary approve-go", text: "Approve and ship", onclick: async () => {
      button.disabled = true;
      localStorage.setItem("al.settle.who", who.value.trim());
      try {
        await api.post("/api/integrate", { layer: layerKey, run: sm.id, action: "approve", who: who.value.trim() });
        replace(note, h("span", { class: "badge ok", text: "approved: the run continues" }));
        reload();
      } catch (error) {
        replace(note, h("span", { class: "badge warn", text: error.message }));
        button.disabled = false;
      }
    } });
    return h("div", { class: "card integrate-card approve-card" },
      h("div", { class: "card-head" }, h("h2", { text: "Approve and ship" }), h("span", { class: "spacer" }),
        h("span", { class: "faint", text: `the conflicts are resolved, the checks and the review passed; run ${sm.integrates} lands when you approve` })),
      h("div", { class: "settle-fields" }, who, h("div", { class: "buttons" }, button, note)));
  }

  /** "1 of 2" up to the limit of two; above it "2 of 2, and 1 more by override" (never "3 of 2"). */
  function givenCount(clicks, unit = "") {
    const n = clicks || 0;
    return n <= 2 ? `${n} of 2${unit}` : `2 of 2${unit}, and ${n - 2} more by override`;
  }

  /** The Status block's "given to an agent": "1 of 2; last: stopped", with a link to the last attempt's run. */
  function givenFact(sm, layerKey) {
    const given = sm.assign || {}, attempts = given.attempts || [];
    if (!attempts.length) return "";
    const last = attempts[attempts.length - 1];
    return h("span", { class: "assign-fact" }, `${givenCount(given.clicks)}; last: ${last.outcome || "?"}`,
      last.run && last.run !== sm.id ? " (" : null,
      last.run && last.run !== sm.id ? h("a", { class: "mono", href: `#/run/${enc(layerKey)}/${enc(last.run)}`, text: last.run }) : null,
      last.run && last.run !== sm.id ? ")" : null, last.why ? `: ${last.why}` : "");
  }

  /** "Start again" for a failed or died run nothing replaces yet: the same request, recorded as replacing it.
   *  Not for a batch run (kit workflow verify-batch): `al batch` is its entry point, it is not a request. */
  function startAgainButton(summary) {
    if (!(summary.status === "failed" || summary.status === "died") || summary.replaced_by || summary.integrates) return null;
    if (summary.acts_on && summary.acts_on.kind === "batch") return null;
    const button = h("button", { type: "button", class: "btn start-again", text: "Start again", title: "start this request again; the new run records that it replaces this one" });
    const send = async (extra) => {
      button.disabled = true;
      try {
        const answer = await api.post("/api/start", { layer: summary.layer, again: summary.id, request_key: `again-${summary.id}`, ...extra });
        if (answer.url) location.hash = answer.url;
      } catch (err) {
        const data = err.data || {};
        if (err.status === 409 && data.confirm) {
          const yes = await confirmDialog(data.confirm === "ships" ? "This workflow ships without a person"
            : data.confirm === "again" ? "This request was started before" : "Start the same request again?",
            data.message || err.message, data.confirm === "ships" || data.confirm === "again" ? "Start anyway" : "Start again");
          if (yes) return send({ ...extra, [`confirm_${data.confirm}`]: true });
        } else {
          button.title = String(err.message || err);
          button.textContent = `Start again: ${err.message || err}`;
        }
      } finally {
        button.disabled = false;
      }
    };
    button.addEventListener("click", () => send({}));
    return button;
  }

  function RunView(main, crumbs, route) {
    let [, layerKey, runId] = route.parts;
    let detail = null;
    let shown = "";            // the JSON text of the detail last rendered
    let loads = 0;             // completed loads, published as main.dataset.rendered
    let proofPlanShown = { key: "", node: null };   // the Proof plan card last built, kept while its data is unchanged
    const suggestionDraft = { key: "", open: false, value: "" };   // the suggestion card's change field, kept across its rebuilds
    let gone = false;          // set by destroy(); a late load() then touches nothing
    let sub = null;            // the open step panel / log viewer
    let state = { tab: "overview", step: "", params: {} };
    let timelineDraw = null;
    let summaries = null;      // GET /api/summaries: { off, documents: {path: entry}, steps: {step: {path, …entry}} }
    let summariesFor = "";     // the documents and steps the summaries were last asked for
    let summaryLoads = 0;      // the latest loadSummaries(); an older answer is dropped
    let summaryPolls = 0;      // how often a pending summary was asked for again
    let summaryTimer = null;
    const onResize = debounce(() => { if (timelineDraw && state.tab === "overview") timelineDraw(); }, 200);
    window.addEventListener("resize", onResize);
    const head = h("div", { class: "run-head" });
    const tabs = h("div", { class: "tabs" });
    const graphCard = h("div", { class: "card" });
    const body = h("div");
    main.append(head, tabs, body);
    replace(crumbs, h("a", { href: "#/runs", text: "runs" }), " / ", h("a", { href: `#/layer/${enc(layerKey)}`, text: layerKey }), " / ", h("span", { class: "mono", text: runId }));

    function link(extra, params) { return routeHash(["run", layerKey, runId, ...extra], params); }

    async function load() {
      let fresh;
      try {
        fresh = await api(`/api/run?layer=${enc(layerKey)}&run=${enc(runId)}`);
      } catch (error) {
        if (gone) return;
        replace(body, h("div", { class: "empty", text: `This run is not (or no longer) available: ${error.message}` }));
        main.dataset.rendered = String(++loads);
        return;
      }
      if (gone) return;
      // the layer's ship-without-review limits are part of what a run stopped for size shows ("limit now …")
      // (only such a run: any other keeps its nodes when the layers arrive after its first render)
      const stopped = ((fresh.summary || {}).outcome || {}).size_stop;
      const limits = !stopped ? [] : (((store.layer(layerKey) || {}).review_policy || {}).options || []).map((o) => [o.id, o.maxDiffLines.value, o.maxDiffLines.source]);
      const text = JSON.stringify(fresh) + JSON.stringify(limits);
      if (text !== shown) {        // an unchanged detail keeps its nodes (hover, focus, selection)
        detail = fresh;
        shown = text;
        renderHead();
        renderTabs();
        renderGraph_();
        if (state.tab === "overview" && !state.step) renderOverview();
        else if (state.tab === "step") refreshStepHead();
        else if (state.tab === "artefacts") renderArtefacts();
        else if (state.tab === "documents") renderDocuments();
        // summaries: asked for when the detail is first shown and when its documents or steps change
        const wanted = JSON.stringify([(detail.documents || []).map((d) => [d.path, d.mtime, d.bytes]),
          detail.timeline.bars.filter((b) => b.level === 0).map((b) => [b.step, b.status])]);
        if (wanted !== summariesFor) { summariesFor = wanted; loadSummaries(); }
      }
      main.dataset.rendered = String(++loads);
    }

    // ------------------------------------------------------------------ summaries
    // A short plain-language summary above a document and a step, and one line per step under the timeline.
    // The layer makes them in the background; the page shows what there is and asks again while one is pending.
    async function loadSummaries(path, again = false) {
      clearTimeout(summaryTimer);
      summaryTimer = null;
      if (!again) summaryPolls = 0;
      const open = path !== undefined ? path : state.tab === "documents" ? state.params.path || "" : "";
      const serial = ++summaryLoads;
      let fresh;
      try {
        fresh = await api(`/api/summaries?${docQuery()}${open ? `&path=${enc(open)}` : ""}`);
      } catch (_error) {
        return;                    // a failed fetch leaves the page as it is
      }
      if (gone || serial !== summaryLoads || !fresh || typeof fresh !== "object") return;
      summaries = { off: typeof fresh.off === "string" ? fresh.off : "", documents: fresh.documents || {}, steps: fresh.steps || {} };
      paintSummaries();
      const pending = [...Object.values(summaries.documents), ...Object.values(summaries.steps)].some((e) => e && e.state === "pending");
      if (pending && summaryPolls < 60) {
        summaryPolls += 1;
        summaryTimer = setTimeout(() => { if (!gone) loadSummaries(undefined, true); }, 2000);
      }
    }

    /** The block above a document or a step: the summary, "summarising…", or one small line saying why there is none. */
    function summaryBlock(entry, full) {
      if (!entry || typeof entry !== "object") return null;
      if (entry.state === "failed" || entry.state === "off") {
        return h("div", { class: "summary-note", "data-role": "summary-note", text: String(entry.note || "no summary") });
      }
      if (entry.state !== "ready" && entry.state !== "pending") return null;
      const ready = entry.state === "ready";
      const lines = ready && Array.isArray(entry.summary) ? entry.summary : [];
      return h("div", { class: "summary", "data-role": "summary", "data-state": entry.state },
        h("div", { class: "summary-head" }, h("span", { class: "summary-label", text: "Summary" }),
          h("span", { class: "summary-by faint", text: ready
            ? `written by ${entry.model || "a model"} from this document; the full text is the source` : "summarising…" })),
        lines.length ? h("ul", { class: "summary-lines" }, lines.map((line) => h("li", { text: String(line) }))) : null,
        full ? h("a", { class: "summary-full", "data-role": "summary-full", href: full.href || location.hash || "#/", text: full.text,
          onclick: full.onclick ? (event) => { event.preventDefault(); full.onclick(); } : null }) : null);
    }

    function documentSummary(view, entry) {
      const top = () => { const el = view.querySelector(".doc-body"); if (el) el.scrollIntoView({ block: "start" }); };
      return summaryBlock(summaries && summaries.documents[entry.path], { text: "full text ↓", onclick: top });
    }

    function stepSummary(panel, step) {
      const entry = summaries && summaries.steps[step];
      if (!entry) return null;
      const listed = (detail.documents || []).some((d) => d.path === entry.path);
      const log = () => { const el = panel.querySelector(".step-content"); if (el) el.scrollIntoView({ block: "start" }); };
      return summaryBlock(entry, listed ? { text: "full text →", href: link(["documents"], { path: entry.path }) }
        : { text: "full log below", onclick: log });
    }

    /** One line per step that ran, under the timeline's bars: the step and what its artefact says. */
    function timelineLines() {
      const steps = (summaries && summaries.steps) || {};
      const bars = detail.timeline.bars.filter((b) => b.level === 0 && b.step && b.start
        && !["wait", "limit", "setup"].includes(b.kind) && !["pending", "skipped"].includes(b.status));
      return h("ol", { class: "tl-lines", "data-role": "timeline-lines" }, bars.map((bar) => {
        const entry = steps[bar.step];
        const ready = !!entry && entry.state === "ready";
        return h("li", { "data-step": bar.step, "data-state": entry ? String(entry.state) : "none" },
          h("a", { class: "tl-line-step", href: link(["step", bar.step]), text: bar.step }),
          h("span", { class: `tl-line-text${ready ? "" : " faint"}`,
            text: ready ? String(entry.line) : entry && entry.state === "pending" ? "summarising…" : "—" }));
      }));
    }

    function timelineNote() {
      const entries = Object.values((summaries && summaries.steps) || {});
      const why = entries.find((e) => e.state === "failed") || entries.find((e) => e.state === "off");
      return why ? h("div", { class: "summary-note", "data-role": "summary-note", text: String(why.note || "no summary") }) : null;
    }

    /** Put the summaries that arrived into the page that is shown, without redrawing anything else. */
    function paintSummaries() {
      if (!detail) return;
      const lines = body.querySelector(".tl-summaries");
      if (lines) replace(lines, timelineLines(), timelineNote());
      const panel = body.querySelector(".step-panel");
      const stepSlot = panel && panel.querySelector(".summary-slot");
      if (stepSlot) replace(stepSlot, stepSummary(panel, stepSlot.dataset.step));
      const view = body.querySelector(".doc-view");
      const docSlot = view && view.querySelector(".summary-slot");
      const entry = docSlot && (detail.documents || []).find((d) => d.path === docSlot.dataset.path);
      if (entry) replace(docSlot, documentSummary(view, entry));
    }

    const reload = debounce(load, 350);

    /** Why and when a run was lost, from its `remote` record (state.json). */
    function lostNote(remote) {
      const lost = remote && typeof remote.lost === "object" && remote.lost ? remote.lost : {};
      const at = typeof lost.at === "string" ? Date.parse(lost.at) / 1000 : null;
      return `${typeof lost.reason === "string" && lost.reason ? ` · ${lost.reason}` : ""}${at ? ` · ${fmt.time(at)}` : ""}`;
    }

    function renderHead() {
      const sm = detail.summary;
      const prompt = h("div", { class: "prompt", title: "click to expand", text: detail.state.prompt || sm.prompt || "", onclick: () => prompt.classList.toggle("open") });
      const elapsed = sm.status === "running" ? h("b", { class: "num", "data-since": sm.started, text: fmt.dur(now() - sm.started) }) : h("b", { class: "num", text: fmt.dur(sm.duration) });
      const fig = (label, value) => h("div", { class: "stat" }, h("div", { class: "label", text: label }), h("div", { class: "value" }, value));
      replace(head,
        h("div", {},
          h("div", { class: "line1" }, pill(sm.status), h("h1", { text: `${sm.adw}` }),
            sm.kit ? h("span", { class: "badge kit", title: "a workflow the kit gives every layer; the layer's definition does not declare it", text: "kit" }) : null,
            h("span", { class: "mono dim", text: sm.id }),
            h("span", { class: "badge", text: sm.layer }), sm.klass ? h("span", { class: "badge", text: `class ${sm.klass}` }) : null,
            sm.dry_run ? h("span", { class: "badge", text: "dry run (mock agent)" }) : null, hostBadge(sm), outcomeBadge(sm),
            sm.status === "handed-over" && (sm.outcome.handover || []).length
              ? h("span", { class: "badge handed-over", title: "why a person decides", text: `↪ ${handoverText(sm.outcome)}` }) : null,
            promotionBadge(sm), brokeBatchBadge(sm),
            sm.fanout_parent ? h("a", { class: "badge info", href: `#/run/${enc(layerKey)}/${enc(sm.fanout_parent)}`,
              text: sm.fanout && sm.fanout.index ? `candidate ${sm.fanout.index} of ${sm.fanout_parent}${sm.fanout.step ? ` (${sm.fanout.step})` : ""}` : `candidate of ${sm.fanout_parent}` }) : null,
            sm.status === "died" ? h("span", { class: "badge died", title: "state.json still says running, but its heartbeat stopped and its process is gone",
              text: `process died · last seen ${fmt.ago(sm.last_seen)} (${fmt.time(sm.last_seen)})` }) : null,
            sm.status === "lost" ? h("span", { class: "badge lost", title: "its host stopped answering; the run is finished here and can be started again",
              text: `lost${lostNote(detail.state.remote)}` }) : null,
            sm.queued ? h("span", { class: "badge warn queued-head" }, phaseLine(sm.queued.text, sm.queued.since))
              : sm.waiting && !sm.phase ? h("span", { class: "badge warn", text: `waiting for a ${sm.waiting} slot` }) : null,
            sm.phase ? h("span", { class: "badge info phase-head" }, phaseLine(sm.phase.text, sm.phase.since)) : null,
            sm.status === "waiting" ? h("span", { class: "badge waiting", title: "a script step exited with a code it declares as waiting; the worktree is kept",
              text: `⏸ waiting${sm.waiting_step ? ` at ${sm.waiting_step.name}` : ""} · resume: ${sm.resume || ""}` }) : null,
            sm.current ? h("span", { class: "badge info", text: sm.queued || sm.phase ? `▶ ${sm.current.step}` : `▶ ${sm.current.step}: ${sm.current.action}` }) : null,
            sm.bucket === "landed" && sm.landed_by ? h("a", { class: "badge good landing landed-by", href: `#/run/${enc(layerKey)}/${enc(sm.landed_by)}`,
              title: "the integration run that brought it onto its target", text: landedText(sm) })
              : sm.bucket === "landed" ? h("span", { class: "badge good landing", text: landedText(sm) }) : null,
            sm.bucket === "settled" ? h("span", { class: "badge settled" }, settledNodes(sm)) : null,
            sm.integrates ? h("a", { class: "badge info integrates acts-on", href: `#/run/${enc(layerKey)}/${enc(sm.integrates)}`, text: `integrates ${sm.integrates}` }) : null,
            sm.acts_on && sm.acts_on.kind === "promotion" ? h("a", { class: "badge info acts-on", href: `#/layer/${enc(layerKey)}`,
              title: "the promotion's row on the layer's page", text: `promotes ${sm.acts_on.from} → ${sm.acts_on.to}` }) : null,
            sm.acts_on && sm.acts_on.kind === "command" ? h("a", { class: "badge acts-on", href: `#/layer/${enc(layerKey)}`,
              title: "a single-command run: one step, never ships", text: `command /${sm.acts_on.name}` }) : null,
            sm.settled && sm.settled.via === "stand-in" ? undoButton(sm) : null,
            startAgainButton(sm), askStandinButton(sm),
            h("button", { class: "toggle", type: "button", text: "copy link", title: "copy a deep link to this view", onclick: (e) => copyLink(e.target) })),
          prompt,
          testingLine(sm),
          sm.problem ? h("div", { class: "badge warn", text: sm.problem }) : null),
        h("div", { class: "figures" }, fig("time", elapsed), fig(costLabel(sm) ? "cost (API-equivalent)" : "cost", h("b", { text: fmt.cost(sm.cost_children ? (sm.cost || 0) + sm.cost_children : sm.cost) },
          sm.cost_standin ? h("small", { class: "cost-standin", text: ` (stand-in ${fmt.cost(sm.cost_standin)})` }) : null,
          sm.cost_children ? h("small", { text: ` incl. ${fmt.cost(sm.cost_children)} candidates` }) : null,
          sm.budget && sm.budget.run !== null && sm.budget.run !== undefined ? h("small", { class: "budget-of", text: ` of ${fmt.cost(sm.budget.run)} run limit` }) : null)),
          fig("tokens out", h("b", { text: fmt.tokens(sm.tokens.out) })), fig("turns", h("b", { text: sm.turns || "—" }))));
    }

    /** "Undo" for a settlement the stand-in wrote: the run needs a person again (or its earlier settlement returns). */
    function undoButton(sm) {
      const button = h("button", { type: "button", class: "btn undo-settle", text: "Undo", title: "take the stand-in's settlement back" });
      button.addEventListener("click", async () => {
        button.disabled = true;
        try {
          await api.post("/api/settle", { layer: layerKey, run: sm.id, undo: true });
          load();
        } catch (err) {
          button.disabled = false;
          button.textContent = `Undo: ${err.message || err}`;
        }
      });
      return button;
    }

    /** "Testing: targeted (layer policy) · escalated: …", whether a person asked for the full suites
     * before it ships, and while the run runs the button that asks. */
    function testingLine(sm) {
      const t = detail.testing;
      if (!t || !(t.depth || t.declared || t.requested_full)) return null;
      const head = t.depth ? (t.source ? ` (${t.source})` : "") : "decided at its first check";
      const parts = [];
      if ((t.escalation || []).length) parts.push(`escalated: ${t.escalation.join("; ")}`);
      if (t.requested_full) parts.push(`full before it ships: asked by ${t.requested_full.by || "a person"}${t.requested_full.at ? ` ${isoWhen(t.requested_full.at)}` : ""}`);
      const note = h("span", { class: "faint testing-request-note", role: "status" });
      const ask = sm.status === "running" && t.declared && !t.requested_full
        ? h("button", { type: "button", class: "btn full-before-ship", text: "Full before it ships",
          title: "the gate runs the full suites before this run ships, whatever depth its checks ran at" }) : null;
      if (ask) {
        ask.addEventListener("click", async () => {
          ask.disabled = true;
          try {
            await api.post("/api/run-testing", { layer: layerKey, adw_id: runId, depth: "full" });
            load();
          } catch (err) {
            note.textContent = String(err.message || err);
            ask.disabled = false;
          }
        });
      }
      return h("div", { class: "testing-line" }, h("span", { class: "dim", text: "Testing: " }), depthPill(t.depth),
        h("span", { text: `${head}${parts.map((p) => ` · ${p}`).join("")}` }), ask, note);
    }

    function renderTabs() {
      const tab = (name, label, hash) => h("a", { href: hash, class: state.tab === name || (name === "overview" && state.tab === "step") ? "active" : "", text: label });
      replace(tabs, tab("overview", "Workflow", link([])),
        tab("documents", `Documents (${(detail.documents || []).length})`, link(["documents"])), tab("artefacts", `Artefacts (${detail.artefacts.length})`, link(["artefacts"])),
        tab("log", "Run log", link(["log"])));
    }

    function renderGraph_() {
      const legend = graphLegend(detail.graph);
      const wrap = h("div", { class: "graph-wrap" }, renderGraph(detail.graph, {
        selected: state.step,
        onNode: (node) => {
          if (node.type === "candidate" && node.run) go(`#/run/${enc(layerKey)}/${enc(node.run)}`);
          else go(link(["step", node.step]));
        } }));
      replace(graphCard, h("div", { class: "card-head" }, h("h2", { text: "Workflow" }), h("span", { class: "spacer" }), legend), wrap);
      if (graphCard.parentNode !== body) body.prepend(graphCard);
    }

    function renderOverview() {
      // the change field of the suggestion card is built again below: note the caret of a person typing in it
      const typing = body.querySelector("textarea.suggestion-change");
      const caret = typing && typing === document.activeElement
        ? [typing.selectionStart, typing.selectionEnd, typing.selectionDirection] : null;
      for (const child of [...body.children]) if (child !== graphCard) child.remove();
      if (detail.promotion) body.appendChild(promotionCard(detail, layerKey, load));
      const sm = detail.summary;
      if (sm.suggestion) {
        const card = body.appendChild(suggestionCard(detail, layerKey, load, suggestionDraft));
        const field = card.querySelector("textarea.suggestion-change");
        if (caret && field && !field.hidden) {
          field.focus();
          field.setSelectionRange(...caret);
        }
      }
      const broke = (detail.testing && detail.testing.broke_batch) || sm.broke_batch;
      if (broke) {
        // a batch's full suites failed and bisect named this run: the batch, the failing tests and the fix run
        const run = (id) => h("a", { class: "mono", href: `#/run/${enc(layerKey)}/${enc(id)}`, text: id });
        body.appendChild(h("div", { class: "card broke-batch", role: "alert" },
          h("div", { class: "card-head" }, h("h3", { text: "This run broke the batch" }), h("span", { class: "badge bad", text: "broke the batch" })),
          h("div", {}, "The full suites on ", h("span", { class: "mono", text: broke.branch || "?" }), " failed in batch ",
            /^[0-9a-f]{8}$/.test(broke.batch || "") ? run(broke.batch) : h("span", { class: "mono", text: broke.batch || "?" }),
            broke.at ? ` (${isoWhen(broke.at)})` : "", "; bisect named this run: its targeted checks passed, the whole did not."),
          (broke.failing || []).length ? h("div", {}, "Failing: ", h("span", { class: "mono", text: broke.failing.join(", ") })) : null,
          h("div", {}, broke.fix_run ? ["Fix run: ", run(broke.fix_run)] : "No fix run was opened (the layer's #:on-batch-failure has no open-fix).")));
      }
      const shipping = shipApprovalOf(sm);
      if (shipping) {
        // first on the page: the checks and the review passed, and the gate asked for this person's yes
        const result = h("div", { class: "approve-result", role: "status" }, approveResultNodes(approveResults.get(sm.key)));
        const button = h("button", { type: "button", class: "btn primary approve-ship", text: shipping.ship.label || "Approve & ship",
          dataset: { way: shipping.ship.way || "" }, onclick: async () => {
            const answer = await approveShipDialog(layerKey, [{ run: sm.id, title: sm.title || "", approval: shipping }]);
            if (!answer) return;
            approveResults.set(sm.key, { text: answer.message || answer.status || "approved", url: "", at: Date.now() });
            replace(result, approveResultNodes(approveResults.get(sm.key)));
            button.disabled = true;
            load();
          } });
        body.insertBefore(h("div", { class: "card approve-banner", role: "status", dataset: { role: "approve-banner" } },
          h("div", { class: "card-head" }, h("h3", { text: "This run waits for your approval to ship" }), h("span", { class: "badge", text: "ship" })),
          shipFacts(shipping), h("div", { class: "approve-row" }, button, " ", result)), body.firstChild);
      }
      const approval = approvalOf(sm);
      const approved = approveResults.get(sm.key);
      if (!shipping && (approval || (approved && Date.now() - approved.at < 120000))) {
        // first on the page: the run waits only for this person's approval (or was just approved here)
        const result = h("div", { class: "approve-result", role: "status" }, approveResultNodes(approved));
        const banner = h("div", { class: `card approve-banner${approval ? "" : " done"}`, role: "status", dataset: { role: "approve-banner" } });
        if (approval) {
          const button = h("button", { type: "button", class: "btn primary approve-resume", text: "Approve & resume", onclick: async () => {
            const answer = await approveResumeDialog(layerKey, [{ run: sm.id, title: sm.title || "", approval }]);
            if (!answer) return;
            approveResults.set(sm.key, { text: answer.message || "resumed", url: answer.run_id && answer.run_id !== sm.id ? answer.url : "", at: Date.now() });
            replace(result, approveResultNodes(approveResults.get(sm.key)));
            button.disabled = true;
            load();
          } });
          banner.append(h("div", { class: "card-head" }, h("h3", { text: "This run waits for your approval" }),
            h("span", { class: "badge", text: approval.kind || "approval" })),
            h("ul", { class: "approve-resume-items" }, (approval.items || []).map((item) => h("li", { dataset: { item: item.id }, text: item.text || item.id }))),
            h("div", { class: "dim approve-after" }, approval.from_step ? `resumes from ${approval.from_step}` : "",
              approval.from_step && approval.after ? " · " : "", approval.after ? `after: ${approval.after}` : ""),
            h("div", { class: "approve-row" }, button, " ", result));
        } else {
          banner.append(h("div", { class: "card-head" }, h("h3", { text: "Approved" })), result);
        }
        body.insertBefore(banner, body.firstChild);
      }
      if (state.params.assign === "1") assignOpen.add(sm.key);
      const canAssign = sm.bucket === "needs-you" && !sm.settled && sm.assign && sm.assign.script;
      if (!canAssign) assignOpen.delete(sm.key);
      if (assignOpen.has(sm.key)) body.appendChild(assignCard(detail, layerKey, load));
      if (sm.integrates && sm.status === "waiting" && sm.waiting_step && sm.waiting_step.name === "approve") body.appendChild(approveCard(detail, layerKey, load));
      if (!["running", "unknown"].includes(sm.status) && !sm.settled) body.appendChild(settleCard(detail, layerKey, (redraw) => (redraw === true ? renderOverview() : load())));
      const grid = h("div", { class: "grid-2" }, h("div", { class: "stack" }, timelineCard(), decisionsCard(detail), costsCard()), h("div", { class: "stack" }, outcomeCard()));
      body.appendChild(grid);
    }

    function timelineCard() {
      const t = detail.timeline.totals;
      const sw = (colour) => { const i = h("i"); i.style.background = colour; return i; };
      const wrap = h("div", { class: "tl-wrap" });
      const draw = () => replace(wrap, renderTimeline(detail.timeline, { width: wrap.clientWidth || 800, onBar: (bar) => {
        if (bar.kind === "wait" || bar.kind === "limit" || bar.kind === "setup") return;
        if (bar.kind === "agent") go(link(["step", bar.step || bar.ref], { agent: bar.ref }));
        else if (bar.kind === "check" || bar.kind === "gate") go(link(["step", bar.step || bar.check], { attempt: bar.ref }));
        else go(link(["step", bar.step]));
      } }));
      draw();                         // rows now: a redraw of the page never shows a card with an empty timeline
      requestAnimationFrame(draw);    // and again once the card is in the page and has its real width
      timelineDraw = draw;
      return h("div", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Timeline" }),
        h("span", { class: "spacer" }), h("span", { class: "faint", text: "click a bar to open it" })), wrap,
        h("div", { class: "tl-summaries" }, timelineLines(), timelineNote()),
        h("div", { class: "totals" }, h("span", {}, "run ", h("b", { text: fmt.dur(t.run) })),
          h("span", {}, sw("var(--agent)"), "agents ", h("b", { text: fmt.dur(t.agent) })),
          h("span", {}, sw("var(--check)"), "checks ", h("b", { text: fmt.dur(t.check) })),
          t.wait ? h("span", {}, sw("var(--waiting)"), "waiting for a slot ", h("b", { text: fmt.dur(t.wait) })) : null,
          h("span", {}, sw("var(--panel-3)"), "other (setup, slots, git, gate bookkeeping) ", h("b", { text: fmt.dur(t.other) }))));
    }

    function costsCard() {
      const agents = [...detail.agents].sort((a, b) => (a.start || 0) - (b.start || 0));
      const total = agents.reduce((sum, a) => sum + (a.cost || 0), 0);
      const sumKey = (key) => agents.reduce((sum, a) => sum + ((a.tokens || {})[key] || 0), 0);
      const rows = agents.map((a) => {
        const share = total ? (a.cost || 0) / total : 0;
        const bar = h("span", { class: "meter" });
        const fill = h("i", { class: "on" });
        fill.style.maxWidth = "none";
        fill.style.flex = `0 0 ${Math.round(share * 100)}%`;
        bar.style.width = "80px";
        bar.appendChild(fill);
        return h("tr", { onclick: () => go(link(["step", a.step || a.dir], { agent: a.dir })) },
          h("td", { text: a.step || "—" }), h("td", { class: "mono", text: a.dir }),
          h("td", { class: "dim", title: [a.agent_kind ? `agent ${a.agent_id || "?"} (${a.agent_kind})` : "", a.tier ? `tier ${a.tier}${a.tier_from ? `, chosen by: ${a.tier_from}` : ""}${a.model_from === "override" ? "; model overridden for this run" : ""}` : ""].filter(Boolean).join("\n"),
            text: `${agentLabel(a)}${a.tier ? ` · ${a.tier}` : ""}` }),
          h("td", { class: "right num", text: a.turns ?? "—" }), h("td", { class: "right num", text: fmt.tokens(a.tokens.in) }),
          h("td", { class: "right num", text: fmt.tokens(a.tokens.out) }), h("td", { class: "right num dim", text: `${fmt.tokens(a.tokens.cache_read)} / ${fmt.tokens(a.tokens.cache_write)}` }),
          h("td", { class: "right num", text: a.start ? fmt.dur((a.end || now()) - a.start) : "—" }), h("td", { class: "right num", text: fmt.cost(a.cost) }), h("td", {}, bar));
      });
      return h("div", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Cost and tokens" }), h("span", { class: "spacer" }),
        h("span", { class: "faint", text: costLabel(detail.summary)
          ? "from each agent's final result event; API-equivalent: these calls ran on a subscription; cache = read / write"
          : "from each agent's final result event; cache = read / write" })),
        h("div", { class: "table-wrap" }, h("table", {},
          h("thead", {}, h("tr", {}, ["step", "agent", "model", "turns", "in", "out", "cache", "time", "cost", "share"].map((label, i) => h("th", { class: i >= 3 && i <= 8 ? "right" : "", text: label })))),
          h("tbody", {}, rows.length ? rows : h("tr", {}, h("td", { colspan: 10, class: "dim", text: "no agent steps yet" }))),
          h("tfoot", {}, h("tr", { class: "sum-row" }, h("td", { text: "total" }), h("td", { text: `${agents.length} agents` }), h("td"),
            h("td", { class: "right num", text: agents.reduce((s2, a) => s2 + (a.turns || 0), 0) }), h("td", { class: "right num", text: fmt.tokens(sumKey("in")) }),
            h("td", { class: "right num", text: fmt.tokens(sumKey("out")) }), h("td", { class: "right num", text: `${fmt.tokens(sumKey("cache_read"))} / ${fmt.tokens(sumKey("cache_write"))}` }),
            h("td"), h("td", { class: "right num", text: fmt.cost(total) }), h("td"))))));
    }

    /** The plan's Proof plan (state.json proof_plan): a state per criterion from the moment the plan
     * exists, the stop box with who can clear it (and the Approve button for an approver), the evidence
     * pack. Every text is set as text. */
    function proofPlanCard(pp) {
      const block = h("div", { class: "outcome-block proof-plan", "data-role": "proof-plan" },
        h("div", { class: "card-head" }, h("h3", { text: "Proof plan" }),
          pp.stopped && pp.stopped.at ? h("span", { class: "badge bad", text: `stopped at ${pp.stopped.at}` })
            : pp.why_stopped ? h("span", { class: "badge", text: pp.why_stopped }) : null));
      const packOf = new Map((pp.pack || []).map((row) => [row.id, row]));
      block.appendChild(h("div", { class: "table-wrap" }, h("table", { class: "proof proof-plan-table" },
        h("thead", {}, h("tr", {}, ["#", "Criterion", "Proven by", "State", "Evidence"].map((label) => h("th", { text: label })))),
        h("tbody", {}, (pp.rows || []).map((row) => {
          const pack = packOf.get(row.id);
          const evidence = pack ? [pack.check, pack.exit === null || pack.exit === undefined ? "" : `exit ${pack.exit}`,
            pack.tree ? `tree ${pack.tree}` : "", pack.carried, `${pack.passed || 0} passed, ${pack.skipped || 0} skipped`,
            (pack.files || []).length ? `${pack.files.length} file${pack.files.length === 1 ? "" : "s"}` : "",
            pack.note !== pack.carried ? pack.note : ""]
            .filter(Boolean).join(" · ") : row.outcome && !/^proven/.test(row.outcome) ? `${row.outcome}: ${row.why}` : row.outcome || "";
          return h("tr", { "data-criterion": row.id, "data-state": row.state },
            h("td", { class: "mono", text: row.id }), h("td", { text: row.criterion }), h("td", { class: "mono", text: row.command }),
            h("td", {}, h("span", { class: `badge proof-state ps-${row.state}`, text: row.state })),
            h("td", { class: "dim", text: evidence }));
        })))));
      const stop = pp.stopped || {};
      if (stop.at) {
        const box = h("div", { class: "proof-stop", "data-party": stop.party },
          h("div", { class: "why", text: (stop.reason || "").split("\n")[0] }),
          h("dl", { class: "kv" },
            h("dt", { text: "who can clear it" }), h("dd", { text: stop.party || "" }),
            ...(pp.rows || []).filter((row) => row.fix && !/^proven/.test(row.outcome || "")).flatMap((row) =>
              [h("dt", { text: row.id }), h("dd", { class: "mono", text: row.fix })]),
            ...(stop.question ? [h("dt", { text: "question" }), h("dd", { text: stop.question })] : [])));
        if (stop.party === "approver" && (stop.approvals || []).length && detail.summary.status === "failed") {
          const result = h("span", { class: "dim approve-result" });
          const button = h("button", { type: "button", class: "approve-go", text: `Approve ${stop.approvals.join(", ")}`,
            onclick: async () => {
              const approval = approvalOf(detail.summary);
              if (approval) {   // the same confirmation and endpoint as the banner: who approves, and a note
                const answer = await approveResumeDialog(layerKey, [{ run: runId, title: detail.summary.title || "", approval }]);
                if (!answer) return;
                button.disabled = true;
                result.textContent = answer.message || "resumed";
                approveResults.set(detail.summary.key, { text: answer.message || "resumed", url: "", at: Date.now() });
                load();
                return;
              }
              button.disabled = true;   // a layer generated before approve & resume: the approvals alone
              try {
                const answer = await api.post("/api/approve", { layer: layerKey, run: runId, what: stop.approvals });
                result.textContent = answer.message || "resumed";
              } catch (err) {
                result.textContent = err.message;
                button.disabled = false;
              }
            } });
          box.appendChild(h("div", { class: "approve-row" }, button, " ", result));
        }
        block.appendChild(box);
      }
      if ((pp.debt || []).length) {
        block.appendChild(h("div", { class: "proof-debt" }, h("div", { class: "dim", text: "debt filed" }),
          h("ul", { class: "issues" }, pp.debt.map((item) => h("li", {}, h("span", { text: item.text }), " ",
            h("span", { class: "dim mono", text: item.where }))))));
      }
      return block;
    }

    function outcomeCard() {
      const sm = detail.summary, blocks = [];
      const kv = (pairs) => h("dl", { class: "kv" }, pairs.filter(([, v]) => v !== null && v !== undefined && v !== "").map(([k, v]) => [h("dt", { text: k }), h("dd", {}, v)]));
      blocks.push(h("div", { class: "outcome-block" }, h("div", { class: "card-head" }, h("h3", { text: "Status" }), pill(sm.status)),
        kv([["failed step", sm.failed_step], ["why", sm.error], ["branch", detail.state.branch ? h("span", { class: "mono", text: detail.state.branch }) : ""],
          ["plan", detail.state.plan ? h("span", { class: "mono", text: detail.state.plan }) : ""], ["source", detail.state.source],
          ["ports", (detail.state.ports || []).join(", ")],
          ["models", runModelsText(detail.state.models)],
          ["stand-in", detail.standin ? `${detail.standin.mode} (${detail.standin.from === "--decider" ? "--decider" : "layer default"})` : ""],
          ["started by", detail.start ? `${detail.start.by}${detail.start.who ? ` (${detail.start.who})` : ""}${detail.start.via ? ` via ${detail.start.via}` : ""}${detail.start.again ? ", started anyway" : ""}` : ""],
          ["replaces", sm.replaces ? h("a", { class: "mono", href: `#/run/${enc(layerKey)}/${enc(sm.replaces)}`, text: sm.replaces }) : ""],
          ["replaced by", sm.replaced_by ? h("a", { class: "mono", href: `#/run/${enc(layerKey)}/${enc(sm.replaced_by)}`, text: sm.replaced_by }) : ""],
          ["superseded by", sm.superseded_by ? h("a", { class: "mono", href: `#/run/${enc(layerKey)}/${enc(sm.superseded_by)}`, text: sm.superseded_by }) : ""],
          ["landed", sm.landing && sm.status === "handed-over" ? (sm.landing.state === "landed" ? landedText(sm)
            : sm.landing.state === "partly" ? `partly: ${(sm.landing.differs || []).join(", ")} differ on ${sm.landing.target}`
              : `${sm.landing.state}${sm.landing.why ? ` (${sm.landing.why})` : ""} on ${sm.landing.target || "?"}`) : ""],
          ["settled", sm.settled ? `${settledText(sm)}${sm.settled.at ? ` · ${sm.settled.at}` : ""}` : ""],
          ["integration", sm.integration ? h("span", { class: "integration-fact" },
            h("a", { class: "mono", href: `#/run/${enc(layerKey)}/${enc(sm.integration.run)}`, text: sm.integration.run }),
            ` ${sm.integration.status}${sm.integration.commit ? ` in ${sm.integration.commit.slice(0, 7)}` : ""}${sm.integration.why ? `: ${sm.integration.why}` : ""}`) : ""],
          ["integrates", sm.integrates ? h("a", { class: "mono integrates-fact", href: `#/run/${enc(layerKey)}/${enc(sm.integrates)}`, text: sm.integrates }) : ""],
          ["given to an agent", givenFact(sm, layerKey)],
          ["next", sm.bucket === "needs-you" ? sm.next : ""]])));
      if (detail.budget) {
        const b = detail.budget, stop = b.stopped;
        const limit = (v) => (v === null || v === undefined ? "none" : fmt.cost(v));
        blocks.push(h("div", { class: "outcome-block budget-block" }, h("div", { class: "card-head" }, h("h3", { text: "Spending" }),
          stop ? h("span", { class: "badge budget", text: `stopped by the ${stop.limit} limit` }) : null),
          kv([["spent", `${fmt.cost(b.spent)}${b.run !== null && b.run !== undefined ? ` of ${fmt.cost(b.run)} run limit` : ""}${b.run_from && b.run_from !== "layer" ? ` (${b.run_from})` : ""}`],
            ["limits", `run ${limit(b.run)} · per agent call ${limit(b.step)} · per day ${limit(b.day)}`],
            ["why it stopped", stop ? stop.reason : ""],
            ["no cost reported", (b.unreported || []).length ? `${b.unreported.join(", ")} (cost unknown)` : ""]])));
      }
      if (detail.usage && detail.usage.stopped) {
        const stop = detail.usage.stopped;
        blocks.push(h("div", { class: "outcome-block limit-block" }, h("div", { class: "card-head" }, h("h3", { text: "Subscription limit" }),
          h("span", { class: "badge limit", text: `stopped by the ${windowLabel(stop.window)} limit` })),
          kv([["window", windowLabel(stop.window)], ["share used", stop.used === null || stop.used === undefined ? "not reported by the CLI" : fmt.pct(stop.used)],
            ["resets", stop.resets_at ? fmt.time(stop.resets_at) : "not reported"], ["why", stop.reason]])));
      }
      if (detail.handoff) {
        const ho = detail.handoff;
        const target = ho.file ? h("a", { href: `/files/${enc(layerKey)}/agents/${enc(runId)}/PR.md`, text: "PR.md" })
          : /^https?:\/\//.test(ho.target || "") ? h("a", { href: ho.target, target: "_blank", rel: "noopener noreferrer", text: ho.target }) : ho.target;
        blocks.push(h("div", { class: "outcome-block" }, h("div", { class: "card-head" }, h("h3", { text: "Why this stopped" }), h("span", { class: "badge warn", text: "handed to a human" })),
          ho.why ? h("div", { class: "why", text: ho.why }) : null,
          kv([["stopped at", ho.stopped_at], ["what the agent asks", ho.asks ? h("pre", { text: ho.asks }) : ""], ["target", target],
            ["reasons", ho.reasons && ho.reasons.length ? h("ul", { class: "issues" }, ho.reasons.map((r) => h("li", { text: r }))) : ""],
            ["handoff error", ho.error], ["no handoff", ho.skipped]])));
      }
      if (detail.decision) {
        // the stand-in decider (decide.py); read-only: answers go through `al answer`, e-mail or the webhook
        const dc = detail.decision, ans = dc.answer;
        const badge = ans ? `answered: ${ans.kind}` : dc.skipped ? "not used" : dc.status === "failed" ? "failed"
          : dc.mode === "auto" ? "auto" : dc.status === "suggested" || dc.status === "explained" ? "suggested" : dc.status || dc.mode;
        const file = dc.file ? h("a", { href: `/files/${enc(layerKey)}/agents/${enc(runId)}/decision.md`, text: "decision.md" }) : "";
        blocks.push(h("div", { class: "outcome-block decision-block" }, h("div", { class: "card-head" }, h("h3", { text: "Decision" }),
          h("span", { class: `badge decision ${dc.status === "failed" ? "bad" : ""}`, text: badge })),
          dc.summary ? h("div", { class: "decision-summary", text: dc.summary }) : null,
          kv([["mode", dc.mode], ["action", dc.action], ["from step", dc.action && dc.action.startsWith("resume") ? dc.from_step : ""],
            ["instructions", dc.instructions], ["status", dc.status], ["auto round", dc.mode === "auto" && dc.rounds ? String(dc.rounds) : ""],
            ["answer", ans ? `${ans.kind} via ${ans.via}${ans.at ? ` (${fmt.time(Date.parse(ans.at) / 1000)})` : ""}${ans.text ? `: ${ans.text}` : ""}` : ""],
            ["not used", dc.skipped], ["decider failed", dc.reason], ["record", file]])));
      }
      if (detail.kept) {
        // a workflow without a ship step: its work is committed on its branch and copied into the run's artefacts
        const kp = detail.kept;
        const keptLink = (rel, label) => h("a", { "data-role": "kept-doc", href: link(["documents"], { path: rel }), text: label });
        const badge = kp.error ? h("span", { class: "badge warn", text: "keeping failed" })
          : kp.changed ? h("span", { class: "badge info", text: "kept on a branch" }) : h("span", { class: "badge", text: "nothing changed" });
        const files = (kp.files || []).map((f) => h("li", {}, f.artefact ? keptLink(f.artefact, f.path) : h("span", { class: "mono", text: f.path })));
        if (kp.more) files.push(h("li", { class: "dim", text: `… and ${kp.more} more` }));
        blocks.push(h("div", { class: "outcome-block kept-block" }, h("div", { class: "card-head" }, h("h3", { text: "Kept on a branch" }), badge),
          kp.changed === false ? h("div", { class: "dim", text: "The workflow has no ship step and the run changed nothing." }) : null,
          kv([["error", kp.error ? `${kp.error}; the worktree is kept` : ""],
            ["branch", kp.changed ? h("span", { class: "mono", text: kp.branch || "no branch" }) : ""],
            ["commit", kp.commit ? h("span", { class: "mono", text: kp.commit }) : ""],
            ["files", kp.changed ? String(kp.count) : ""],
            ["kept files", files.length ? h("ul", { class: "issues" }, files) : ""],
            ["diff", kp.diff && kp.changed ? keptLink(kp.diff, "changes.diff") : ""],
            ["too large", (kp.too_large || []).length ? h("ul", { class: "issues" }, kp.too_large.map((t) => h("li", { text: `${t.path} (${t.bytes} bytes; on the branch only)` }))) : ""],
            ["not copied", (kp.skipped || []).length ? h("span", { class: "mono", text: kp.skipped.join("  ") }) : ""],
            ["left uncommitted", (kp.left_uncommitted || []).length ? h("span", { class: "mono", text: kp.left_uncommitted.join("  ") }) : ""]])));
      }
      if (detail.gate || (detail.ship && detail.ship.action)) {
        const gate = detail.gate || {}, ship = detail.ship || {};
        const url = ship.url || (ship.pr && ship.pr.url) || "";
        // a stop for size, in words, and the limit as it is now (it may have been changed since)
        const stop = (detail.summary.outcome || {}).size_stop;
        const policy = ((store.layer(layerKey) || {}).review_policy || {}).options || [];
        const nowLimit = stop ? (policy.find((o) => o.id === stop.option) || {}).maxDiffLines : null;
        const size = stop ? h("span", {}, h("span", { class: "size-stop", text: stop.text }),
          nowLimit ? [" ", h("span", { class: "faint size-now", text: `limit now ${nowLimit.value} (${nowLimit.source})` })] : null) : "";
        blocks.push(h("div", { class: "outcome-block" }, h("div", { class: "card-head" }, h("h3", { text: "Gate and ship" }),
          gate.action ? h("span", { class: `badge ${gate.ship ? "good" : (gate.reasons || []).every((r) => /^review-(human|agent):/.test(r)) ? "info" : "warn"}`,
            text: gate.ship ? `gate: ${gate.action}` : "gate: a human decides" }) : null),
          kv([["action", ship.action], ["shipped", ship.shipped === undefined ? "" : String(ship.shipped)], ["target", ship.target],
            ["pull request", /^https?:\/\//.test(url) ? h("a", { href: url, target: "_blank", rel: "noopener noreferrer", text: url }) : ""],
            ["commit", ship.commit ? h("span", { class: "mono", text: String(ship.commit).slice(0, 12) }) : ""],
            ["size", size],
            ["gate reasons", gate.reasons && gate.reasons.length ? h("ul", { class: "issues" }, gate.reasons.map((r) => h("li", { class: /^review-(human|agent):/.test(r) ? "" : "sev-blocker", text: r }))) : (gate.action ? "none: every rule held" : "")],
            ["diff", gate.diff_lines !== undefined ? `${gate.diff_lines} lines in ${(gate.changed_files || []).length} files` : ""],
            ["changed", gate.changed_files && gate.changed_files.length ? h("span", { class: "mono", text: gate.changed_files.join("  ") }) : ""],
            ["proof", ship.proof ? `${ship.proof.attached || 0} file(s) attached${ship.proof.reason ? ` (${ship.proof.reason})` : ""}` : ""],
            ["note", ship.note],
            ["delivery request", requestLine(detail.delivery_request, layerKey)]])));
      } else if (detail.delivery_request) {
        // a promotion or batch run has no ship step, but its cycle may still request the next delivery
        blocks.push(h("div", { class: "outcome-block" }, h("div", { class: "card-head" }, h("h3", { text: "Delivery request" })),
          kv([["delivery request", requestLine(detail.delivery_request, layerKey)]])));
      }
      if ((detail.proof || []).length) {
        // what each check proved: ran (passed / failed), not affected (why) or reused; text only
        const cls = { passed: "good", failed: "bad", "not-affected": "not-affected", reused: "reused" };
        const evidence = (r) => {
          if (r.outcome === "not-affected") {
            const paths = r.paths || [], total = r.paths_total ?? paths.length;
            return `${total} path${total === 1 ? "" : "s"} compared${paths.length ? `: ${paths.slice(0, 5).join(", ")}${total > Math.min(paths.length, 5) ? ` … and ${total - Math.min(paths.length, 5)} more` : ""}` : ""}`;
          }
          if (r.outcome === "reused") return `tree ${String(r.tree || "").slice(0, 8)}${r.from && r.from.log ? ` · log ${r.from.log}` : ""}`;
          return [r.tree ? `tree ${String(r.tree).slice(0, 8)}` : "", r.log ? `log ${r.log}` : ""].filter(Boolean).join(" · ");
        };
        // the depth each ran at (targeted testing); only for ledgers that record it, so older runs read as before
        const depths = detail.proof.some((r) => r.depth);
        blocks.push(h("div", { class: "outcome-block", "data-role": "proof" }, h("div", { class: "card-head" }, h("h3", { text: "What the checks proved" })),
          h("div", { class: "table-wrap" }, h("table", { class: `proof${depths ? " with-depth" : ""}` },
            h("thead", {}, h("tr", {}, ["Check", "Where", "Result", ...(depths ? ["Depth"] : []), "Evidence"].map((label) => h("th", { text: label })))),
            h("tbody", {}, detail.proof.map((r) => h("tr", { "data-outcome": r.outcome, "data-depth": r.depth || "" },
              h("td", { class: "mono", text: r.check }), h("td", { text: r.where }),
              h("td", {}, h("span", { class: `badge ${cls[r.outcome] || ""}`, text: checkResultText(r) })),
              depths ? h("td", { class: "depth" }, depthPill(r.depth),
                // the accounting reads on from the pill: "targeted" + ": ran 14 of 812 tests …"
                r.accounting && r.accounting !== r.depth ? h("span", { class: "accounting",
                  text: r.depth && r.accounting.startsWith(r.depth) ? r.accounting.slice(r.depth.length) : ` ${r.accounting}` }) : null) : null,
              h("td", { class: "dim", text: evidence(r) }))))))));
      }
      if (detail.proof_plan && (detail.proof_plan.rows || []).length) {
        // a running run's detail changes on every poll (its durations); an unchanged plan keeps its node
        const key = JSON.stringify([detail.proof_plan, sm.status]);
        if (proofPlanShown.key !== key) proofPlanShown = { key, node: proofPlanCard(detail.proof_plan) };
        blocks.push(proofPlanShown.node);
      }
      const review = detail.review;
      if (review && (review.rounds.length || review.mode)) {
        const block = h("div", { class: "outcome-block" }, h("div", { class: "card-head" }, h("h3", { text: "Review" }),
          review.mode ? h("span", { class: "badge", text: review.mode }) : null,
          review.success === true ? h("span", { class: "badge good", text: "approved" }) : review.success === false ? h("span", { class: "badge bad", text: "rejected" }) : null));
        if (!review.rounds.length && review.summary) block.appendChild(h("div", { class: "dim", text: review.summary }));
        block.append(...reviewRounds(review));
        blocks.push(block);
      }
      if (Object.keys(detail.fanout || {}).length) {
        for (const [name, fan] of Object.entries(detail.fanout)) {
          blocks.push(h("div", { class: "outcome-block" }, h("div", { class: "card-head" }, h("h3", { text: `Fan-out ${name}` }), h("span", { class: "badge", text: `pick ${fan.pick}` })),
            h("table", {}, h("tbody", {}, fan.candidates.map((c) => h("tr", { onclick: () => go(`#/run/${enc(layerKey)}/${enc(c.id)}`) },
              h("td", {}, pill(c.status)), h("td", { class: "mono", text: c.id }), h("td", { text: fan.picked.includes(c.id) ? "picked" : "" }),
              h("td", { class: "num", text: fmt.dur(c.seconds) }), h("td", { class: "num dim", text: `${c.diff_lines || 0} lines` }), h("td", { class: "dim title-cell", text: c.reason || "" })))))));
        }
      }
      return h("div", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Outcome" })), blocks);
    }

    // ------------------------------------------------------------------ step panel
    function sourcesFor(step) {
      const node = detail.graph.nodes.find((n) => n.step === step && n.type !== "candidate");
      const type = node ? node.type : "agent";
      const sources = [];
      for (const agent of detail.agents.filter((a) => a.step === step || (!a.step && a.dir === step))) {
        sources.push({ key: agent.dir, kind: "agent", label: agent.dir, status: agent.status, start: agent.start, agent });
      }
      const checkName = type === "check" ? step : null;
      for (const [name, attempts] of Object.entries(detail.checks)) {
        for (const at of attempts) {
          const inStep = name === checkName || (type === "review" && at.phase === step);
          if (!inStep) continue;
          if (at.outcome) {   // a decision: the check was not run (not affected, or its pass on the same tree reused)
            sources.push({ key: `${name}.decision.${at.attempt}`, kind: "check", label: `${name} ${at.outcome === "reused" ? "reused" : "not affected"}${at.phase ? " (re-check)" : ""}`,
              status: at.outcome, start: at.start || at.end, attempt: at, check: name });
            continue;
          }
          const status = at.running ? "running" : at.exit === 0 ? "passed" : at.exit === null || at.exit === undefined ? "done" : "failed";
          sources.push({ key: at.file, kind: "check", label: `${name} #${at.attempt}${at.phase ? " (re-check)" : ""}${at.running ? " (running)" : ""}`, status, start: at.start || at.end, attempt: at, check: name });
        }
      }
      const script = (type === "script" || type === "setup") && detail.scripts ? detail.scripts[step] : null;
      if (script) {
        const waits = !!script.waiting;
        sources.push({ key: script.log, kind: "script", label: `${step} (exit ${script.exit}${waits ? ", waiting" : ""})`,
          status: script.exit === 0 ? "passed" : (waits ? "waiting" : "failed"),
          start: (detail.steps_detail[step] || {}).started, script });
      }
      if (type === "ship") {
        for (const bar of detail.timeline.bars.filter((b) => b.kind === "gate")) {
          sources.push({ key: bar.ref, kind: "check", label: bar.label, status: bar.status, start: bar.start, check: bar.check,
            attempt: { file: bar.ref, exit: bar.exit, outcome: bar.outcome, why: bar.why, paths: bar.paths, paths_total: bar.paths_total, tree: bar.tree, from_step: bar.from_step } });
        }
      }
      const live = detail.timeline.bars.find((b) => b.level === 1 && b.kind === "check" && b.step === step && b.status === "running");
      if (live && !sources.some((src) => src.key === live.ref)) sources.push({ key: live.ref, kind: "check", label: `${live.label} (running)`, status: "running", start: live.start, attempt: { file: live.ref }, check: live.check, pending: true });
      sources.sort((a, b) => (a.start || 0) - (b.start || 0));
      return { node, type, sources };
    }

    function openStep() {
      // A log that is already streaming is kept when the panel is drawn again for the same file
      // (a running check that settles): emptying it and fetching it afresh would blank it meanwhile.
      const previous = sub;
      sub = null;
      try { renderStep(previous); } finally { if (previous && previous !== sub) previous.destroy(); }
    }

    // the inner steps of a script step that follows its own journal (script.event lines), with their documents and usage
    function innerSteps(step, sc) {
      const docs = (detail.documents || []).filter((d) => d.kind === "inner" && d.step === step);
      const usage = (u) => (u ? `${fmt.tokens(u.in)} in · ${fmt.tokens(u.out)} out${u.cost !== null && u.cost !== undefined ? ` · ${fmt.cost(u.cost)}` : ""}` : "");
      const subjectDocs = (subject) => docs.filter((d) => subject && d.name.split("/")[0] === subject);
      return h("details", { class: "section inner-steps", open: "" },
        h("summary", { text: `inner steps (${sc.inner.length})${sc.usage ? ` · ${usage(sc.usage)}` : ""}` }),
        h("table", { class: "inner" }, h("tbody", {}, sc.inner.map((e) => h("tr", {},
          h("td", { class: "num dim", text: fmt.clock(e.at) }), h("td", { class: "mono", text: e.kind || "—" }),
          h("td", { text: e.subject || "" }), h("td", { class: "num", text: usage(e.usage) }),
          h("td", {}, subjectDocs(e.fields && e.fields.step ? e.fields.step : e.subject).map((d) =>
            h("a", { class: "toggle", href: link(["documents"], { path: d.path }), text: d.name }))))))),
        docs.length ? h("div", { class: "inner-docs" }, h("span", { class: "dim", text: "documents: " }),
          docs.map((d) => h("a", { class: "toggle", href: link(["documents"], { path: d.path }), text: d.name }))) : null);
    }

    /** Each review round's verdicts, every reviewer's issues and the patch between rounds. */
    function reviewRounds(review) {
      const out = [];
      const pp = detail.proof_plan || {};
      const progress = new Map((pp.rounds || []).map((r) => [r.round, r]));
      for (const round of review.rounds) {
        out.push(h("div", { class: "dim", text: `round ${round.round}: ${round.success ? "approved" : "not approved"}` }));
        const moved = progress.get(round.round);
        if (moved) {
          out.push(h("div", { class: "round-progress", "data-round": round.round,
            text: `resolved ${moved.resolved.length} · still open ${moved.open.length} · new ${moved.new.length}`
              + (moved.seconds ? ` · ${fmt.dur(moved.seconds)}` : "") }));
        }
        for (const reviewer of round.reviewers) {
          const issues = [...reviewer.issues].sort((a, b) => ["blocker", "tech_debt", "skippable"].indexOf(a.severity) - ["blocker", "tech_debt", "skippable"].indexOf(b.severity));
          out.push(h("div", { class: "reviewer" },
            h("span", { class: reviewer.success ? "s-passed" : "s-failed", text: reviewer.success ? "✓" : "✗" }),
            h("div", {}, h("a", { href: link(["step", "review"], { agent: reviewer.dir }), class: "mono", text: reviewer.dir }), " ", h("span", { text: reviewer.summary }),
              issues.length ? h("ul", { class: "issues" }, issues.map((issue) => h("li", { class: `sev-${issue.severity}` },
                h("span", { class: `badge sev-${issue.severity}`, text: issue.severity }), " ", h("span", { class: "desc", text: issue.description }),
                issue.resolution ? h("div", { class: "res", text: `→ ${issue.resolution}` }) : null))) : null)));
        }
        if (round.patch) {
          out.push(h("div", { class: "reviewer" }, h("span", { class: "s-running", text: "↺" }),
            h("div", {}, "patch: ", h("a", { href: link(["step", "review"], { agent: round.patch.dirs[0] }), class: "mono", text: round.patch.dirs[0] }), " → ",
              h("a", { href: link(["step", "review"], { agent: round.patch.dirs[1] }), class: "mono", text: round.patch.dirs[1] }),
              round.patch.rerun.length ? ` → re-checked ${round.patch.rerun.join(", ")}` : "")));
        }
      }
      if (pp.why_stopped) out.push(h("div", { class: "dim rounds-stopped", text: `rounds ended: ${pp.why_stopped}` }));
      return out;
    }

    function renderStep(previous) {
      for (const child of [...body.children]) if (child !== graphCard) child.remove();
      const step = state.step;
      const { node, type, sources } = sourcesFor(step);
      const panel = h("div", { class: "card step-panel" });
      body.appendChild(panel);
      const wanted = state.params.agent || state.params.attempt;
      let source = sources.find((src) => src.key === wanted) || sources.find((src) => src.status === "running") || sources[sources.length - 1];
      const record = detail.steps_detail[step] || {};
      const chips = h("div", { class: "chips" }, sources.map((src) => h("button", { type: "button", class: `chip${src === source ? " active" : ""}`, "data-source": src.key,
        onclick: () => go(link(["step", step], src.kind === "agent" ? { agent: src.key } : { attempt: src.key }), true) },
        h("span", { class: `dot s-${src.status}` }), src.label)));
      const headEl = h("div", { class: "step-head" },
        h("button", { class: "toggle", type: "button", text: "← workflow  esc", onclick: () => go(link([])) }),
        h("h3", { text: step }), h("span", { class: "badge", text: type }), pill(record.status || (node && node.status) || "pending"),
        record.started ? h("span", { class: "num dim", ...(record.status === "running" ? { "data-since": record.started } : {}),
          text: fmt.dur((record.ended || now()) - record.started) }) : null,
        node && node.cost ? h("span", { class: "num", text: fmt.cost(node.cost) }) : null,
        record.detail && !record.detail.trimStart().startsWith("{") ? h("span", { class: "dim title-cell", text: clip(record.detail, 160) }) : null);
      for (const doc of (detail.documents || []).filter((d) => d.step === step)) {
        headEl.appendChild(h("a", { class: "toggle", href: link(["documents"], { path: doc.path }), text: `document: ${doc.name}` }));
      }
      panel.appendChild(headEl);
      if (record.queued) panel.appendChild(h("div", { class: "step-queued warn" }, phaseLine(record.queued.text, record.queued.since)));
      if (record.note) panel.appendChild(h("div", { class: "step-note dim", text: record.note }));
      if (record.phase) panel.appendChild(h("div", { class: "step-phase" }, phaseLine(record.phase.text, record.phase.since)));
      panel.appendChild(h("div", { class: "summary-slot", dataset: { step } }, stepSummary(panel, step)));
      if (record.discipline) {
        const ok = record.discipline.ok;
        panel.appendChild(h("div", { class: `discipline ${ok ? "good" : "warn"}`, text: record.discipline.text }));
      }
      if (record.agent) panel.appendChild(h("div", { class: `agent-used${record.agent.chosen ? " chosen" : ""}`, title: record.agent.from ? `chosen by: ${record.agent.from}` : "the layer's declared agent", text: record.agent.text }));
      if (record.fallback) panel.appendChild(h("div", { class: "fallback warn", title: record.fallback.reason, text: record.fallback.text }));
      if (record.bash_limit) panel.appendChild(h("div", { class: "bash-limit", title: "the longest one Bash call of this step's agent may run, and the limit of a call that names none", text: record.bash_limit.text }));
      if (type === "review" && detail.review && detail.review.rounds.length) {
        panel.appendChild(h("div", { class: "step-rounds" }, reviewRounds(detail.review)));
      }
      panel.refreshHead = () => {};
      if (sources.length > 1 || type === "check" || type === "review") panel.appendChild(chips);
      if (type === "fan-out") {
        panel.appendChild(h("div", { class: "dim", text: "Each candidate is its own run; open one from the graph lanes or the outcome table." }));
      }
      if (!source) {
        panel.appendChild(h("div", { class: "empty", text: record.status === "skipped" ? `Skipped: ${record.detail || ""}` : "Nothing recorded for this step yet." }));
        return;
      }
      const content = h("div", { class: "step-content" });
      panel.appendChild(content);
      if (source.kind === "agent") {
        const agent = source.agent;
        const tabName = state.params.tab || "transcript";
        const tabBar = h("div", { class: "tabs" });
        const tab = (name, label) => h("button", { type: "button", class: tabName === name ? "active" : "", text: label,
          onclick: () => go(link(["step", step], { ...state.params, agent: agent.dir, tab: name === "transcript" ? "" : name }), true) });
        const figures = h("span", { class: "dim num" }, `${agentLabel(agent)} · ${fmt.cost(agent.cost)} · ${agent.turns ?? "—"} turns · `,
          `${fmt.tokens(agent.tokens.in)} in / ${fmt.tokens(agent.tokens.out)} out · `, agent.status === "running" ? h("span", { "data-since": agent.start, text: fmt.dur(now() - agent.start) }) : fmt.dur(agent.start ? (agent.end || now()) - agent.start : null));
        tabBar.append(tab("transcript", "Transcript"), tab("prompt", "Prompt"), tab("output", "Output"), h("span", { class: "spacer" }), figures);
        tabBar.style.alignItems = "center";
        content.appendChild(tabBar);
        if (tabName === "transcript") {
          sub = new TranscriptView(content, { layer: layerKey, run: runId, dir: agent.dir, start: agent.start, running: agent.status === "running",
            rawUrl: `/files/${enc(layerKey)}/agents/${enc(runId)}/${enc(agent.dir)}/raw.jsonl`, params: state.params,
            onParams: (p) => history.replaceState(null, "", link(["step", step], { agent: agent.dir, ...p })) });
        } else {
          const block = h("div", { class: "textblock" }, h("pre", { text: "loading…" }));
          content.appendChild(block);
          api(`/api/step?layer=${enc(layerKey)}&run=${enc(runId)}&dir=${enc(agent.dir)}`).then((data) => {
            if (tabName === "prompt") replace(block, markdownSections(data.prompt));
            else replace(block, h("pre", { text: data.output || "(no output yet)" }), data.stderr ? h("details", { class: "section" }, h("summary", { text: "stderr" }), h("pre", { text: data.stderr })) : null);
          });
        }
      } else if (source.kind === "script") {
        const sc = source.script;
        content.appendChild(h("div", { class: "dim" }, "a script step: it runs the codebase's own command; nothing fixes it when it fails, and the gate does not count it as a check"));
        content.appendChild(h("dl", { class: "kv" }, [h("dt", { text: "command" }), h("dd", { class: "mono", text: sc.cmd || "" }),
          h("dt", { text: "arguments" }), h("dd", { class: "mono", text: (sc.args || []).join(" ") || "(none)" }),
          h("dt", { text: "exit" }), h("dd", { class: "num", text: String(sc.exit) + (sc.waiting ? " (waiting: --resume runs it again)" : "") }),
          sc.journal && sc.journal.path ? h("dt", { text: "journal" }) : null,
          sc.journal && sc.journal.path ? h("dd", { class: "mono", text: `${sc.journal.path} · ${sc.journal.found ? `${sc.journal.lines} line(s)` : "not found"}`
            + `${sc.journal.malformed ? ` · ${sc.journal.malformed} malformed` : ""}${sc.journal.refused ? ` · refused: ${sc.journal.refused}` : ""}` }) : null]));
        if ((sc.inner || []).length) content.appendChild(innerSteps(step, sc));
        const block = h("div", { class: "textblock script-log" }, h("pre", { text: "loading…" }));
        content.appendChild(block);
        fetch(`/files/${enc(layerKey)}/${sc.log.split("/").map(enc).join("/")}`, { credentials: "same-origin" })
          .then((r) => (r.ok ? r.text() : `(log not available: ${r.status})`)).then((text) => replace(block, h("pre", { text })));
      } else {
        const at = source.attempt || {};
        const cmd = detail.check_cmds[source.check] || "";
        const resolveAfter = detail.agents.find((a) => a.dir === `${source.check}-resolve-${at.attempt}`);
        content.appendChild(h("div", { class: "toolbar" },
          h("span", { class: "mono", text: cmd ? `$ ${cmd}` : source.label }),
          at.exit !== undefined && at.exit !== null ? h("span", { class: `badge ${at.exit === 0 ? "good" : "bad"}`, text: at.exit === "fail" ? "exit ≠ 0" : `exit ${at.exit}` }) : null,
          at.outcome ? h("span", { class: `badge ${at.outcome}`, "data-role": "decision-badge", text: at.outcome === "reused" ? "reused" : "not affected" }) : null,
          at.skipped ? h("span", { class: "badge warn", "data-role": "skips", text: `${at.skipped} skipped`,
            title: (at.skip_reasons || []).map(([reason, count]) => `${reason} ×${count}`).join("\n") }) : null,
          at.env ? h("span", { class: "badge", text: `in ${at.env}` }) : null,
          source.pending ? h("span", { class: "badge info" }, "running for ", h("span", { class: "num", "data-since": source.start, text: fmt.dur(now() - source.start) }),
            " · this run's runtime writes the log when the command finishes") : null,
          at.running ? h("span", { class: "badge info", "data-role": "live-check" }, "running for ", h("span", { class: "num", "data-since": source.start, text: fmt.dur(now() - source.start) }),
            " · following the log as it is written") : null,
          resolveAfter ? h("a", { href: link(["step", step], { agent: resolveAfter.dir }), class: "toggle", text: `→ resolved by ${resolveAfter.dir}` }) : null,
          h("span", { class: "spacer" }),
          !source.pending && at.file ? h("a", { class: "toggle", href: `/files/${enc(layerKey)}/agents/${enc(runId)}/checks/${enc(at.file)}?download=1`, text: "download log" }) : null));
        if (at.outcome) {
          // why the command was not run: text only, with the paths that were compared
          const paths = at.paths || [], total = at.paths_total ?? paths.length;
          content.appendChild(h("div", { class: "decision", "data-role": "decision" },
            h("div", { class: "decision-what", text: at.outcome === "reused"
              ? `reused from ${at.from_step || "an earlier run"}, tree ${String(at.tree || "").slice(0, 8)}: the command was not run again`
              : `not affected: ${at.why || "no covered path changed"}` }),
            at.outcome !== "reused" || paths.length ? h("div", { class: "dim", text: `${total} path${total === 1 ? "" : "s"} compared${paths.length ? ":" : ""}` }) : null,
            paths.length ? h("pre", { class: "decision-paths", text: paths.join("\n") + (total > paths.length ? `\n… and ${total - paths.length} more` : "") }) : null,
            at.outcome === "reused" && at.file ? h("div", { class: "dim", text: "the log below is the log of the run that passed on this tree" }) : null));
        }
        if (!source.pending && at.file) {
          const opts = { layer: layerKey, run: runId, what: "check", file: at.file, running: !!at.running, label: source.label };
          sub = previous instanceof LogView && previous.shows(opts) ? previous.mount(content) : new LogView(content, opts);
        }
      }
    }

    function refreshStepHead() {
      // the graph shows live status; re-open the panel only when its set of sources changed
      const { sources } = sourcesFor(state.step);
      const signature = sources.map((src) => `${src.key}:${src.status}`).join("|");
      if (signature !== state.sourceSig) { state.sourceSig = signature; if (!(sub && sub instanceof TranscriptView && sources.some((src) => src.status === "running"))) openStep(); }
    }

    function markdownSections(text) {
      // the prompt rendered as text, split at headings into collapsible sections
      const out = [];
      const parts = text.split(/\n(?=#{1,3} )/);
      for (const part of parts) {
        const first = part.split("\n", 1)[0];
        if (/^#{1,3} /.test(first)) {
          out.push(h("details", { class: "section", open: true }, h("summary", { text: first.replace(/^#+ /, "") }), h("pre", { text: part.slice(first.length + 1) })));
        } else if (part.trim()) {
          out.push(h("pre", { text: part }));
        }
      }
      return out;
    }

    // ------------------------------------------------------------------ artefacts and log tabs
    function renderArtefacts() {
      for (const child of [...body.children]) child.remove();
      const card = h("div", { class: "card" });
      body.appendChild(card);
      const leftOut = (entry) => h("div", { class: "left-out", dataset: { id: entry.id },
        title: entry.matched ? `${entry.matched} files matched; the artefact's limit handed ${entry.matched - entry.left_out} of them over, files of this change first` : "" },
        `${entry.id}: ${entry.left_out} more file${entry.left_out === 1 ? "" : "s"} matched and ${entry.left_out === 1 ? "was" : "were"} not handed to the reviewers`);
      const left = detail.left_out || [];
      if (!detail.artefacts.length) {
        card.appendChild(h("div", { class: "empty", text: "This run collected no artefacts." }));
        for (const entry of left) card.appendChild(leftOut(entry));
        return;
      }
      const file = (path) => `/files/${enc(layerKey)}/${path.split("/").map(enc).join("/")}`;
      const groups = new Map();
      for (const art of detail.artefacts) {
        const key = `${art.id}`;
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(art);
      }
      const rank = { image: 0, video: 1, audio: 2, html: 3, junit: 4, coverage: 5, trace: 6, log: 8 };
      const ordered = [...groups].sort((a, b) => (rank[a[1][0].type] ?? 7) - (rank[b[1][0].type] ?? 7));
      for (const [id, items] of ordered) {
        const type = items[0].type;
        const group = h("div", { class: "art-group" }, h("div", { class: "card-head" }, h("h3", { text: id }), h("span", { class: "badge", text: type }),
          h("span", { class: "dim", text: `collected by step ${items[0].step}` }), h("span", { class: "dim", text: `${items.length} file${items.length === 1 ? "" : "s"}` })));
        for (const entry of left.filter((e) => e.id === id)) group.appendChild(leftOut(entry));
        if (type === "image") {
          group.appendChild(h("div", { class: "thumbs" }, items.map((art) => h("div", { class: "thumb", onclick: () => lightbox(file(art.path)) },
            h("img", { src: file(art.path), alt: art.name, loading: "lazy" }), h("div", { class: "cap", text: `${art.name} · ${fmt.bytes(art.bytes)}` })))));
        } else if (type === "video") {
          for (const art of items) {
            group.appendChild(h("video", { src: file(art.path), controls: true, preload: "metadata" }));
            group.appendChild(h("div", { class: "dim", text: `${art.name} · ${fmt.bytes(art.bytes)}${art.warning ? ` · ${art.warning}` : ""}` }));
            if (art.keyframes.length) {
              group.appendChild(h("div", { class: "frames" }, art.keyframes.map((frame) => h("img", { src: file(frame), alt: "keyframe", loading: "lazy", onclick: () => lightbox(file(frame)) }))));
            }
          }
        } else {
          group.appendChild(h("ul", { class: "issues" }, items.map((art) => h("li", {},
            h("a", { href: file(art.path), target: "_blank", rel: "noopener", text: art.name }), h("span", { class: "dim", text: ` · ${fmt.bytes(art.bytes)}` }),
            art.tail ? h("pre", { class: "dim", text: art.tail.split("\n").slice(-6).join("\n") }) : null))));
        }
        card.appendChild(group);
      }
      for (const entry of left.filter((e) => !groups.has(`${e.id}`))) card.appendChild(leftOut(entry));
    }

    // ------------------------------------------------------------------ documents tab
    let docCache = null;   // { path, mtime, data }: the open document, kept across reloads while its file is unchanged

    function docQuery() { return `layer=${enc(layerKey)}&run=${enc(runId)}`; }

    function renderDocuments() {
      for (const child of [...body.children]) child.remove();
      const docs = detail.documents || [];
      const steps = new Set(detail.graph.nodes.map((n) => n.step));
      const card = h("div", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Documents" }), h("span", { class: "spacer" }),
        docs.length ? h("a", { class: "toggle", href: `/api/doc/zip?${docQuery()}`, download: "", text: "Download all (.zip)" }) : null));
      body.appendChild(card);
      if (!docs.length) {
        card.appendChild(h("div", { class: "empty", text: "This run has produced no documents yet." }));
      } else {
        card.appendChild(h("table", { class: "docs" },
          h("thead", {}, h("tr", {}, ["name", "step", "size", "time", ""].map((label) => h("th", { text: label })))),
          h("tbody", {}, docs.map((d) => h("tr", { class: d.path === state.params.path ? "selected" : "", dataset: { path: d.path } },
            h("td", {}, h("div", { class: "doc-name", text: d.name }), h("div", { class: "faint mono", text: d.path })),
            h("td", {}, d.step && steps.has(d.step) ? h("a", { href: link(["step", d.step]), text: d.step }) : h("span", { class: "dim", text: d.step || "—" })),
            h("td", { class: "num", text: fmt.bytes(d.bytes) }),
            h("td", { class: "num", text: fmt.time(d.mtime) }),
            h("td", { class: "actions" },
              h("button", { type: "button", class: "toggle", "data-role": "view", text: "View", onclick: () => go(link(["documents"], { path: d.path }), true) }),
              h("a", { class: "toggle", "data-role": "download", href: `/api/doc/download?${docQuery()}&path=${enc(d.path)}`, download: d.filename, text: "Download" })))))));
      }
      const path = state.params.path;
      if (!path) return;
      const entry = docs.find((d) => d.path === path);
      const view = h("div", { class: "card doc-view" });
      body.appendChild(view);
      if (!entry) { view.appendChild(h("div", { class: "empty", text: `${path} is not a document of this run (yet).` })); return; }
      if (docCache && docCache.path === path && docCache.mtime === entry.mtime) { showDocument(view, entry, docCache.data); return; }
      view.appendChild(h("div", { class: "dim", text: "loading…" }));
      api(`/api/doc?${docQuery()}&path=${enc(path)}`).then((data) => {
        docCache = { path, mtime: data.mtime, data };
        if (view.isConnected) showDocument(view, entry, data);
      }, (error) => replace(view, h("div", { class: "empty", text: `Could not load ${path}: ${error.message}` })));
    }

    function showDocument(view, entry, data) {
      const raw = !!state.params.raw;
      const markdown = data.type === "markdown" && data.viewable;
      let content;
      if (data.too_large) content = h("div", { class: "empty", text: `too large to show here (${fmt.bytes(data.bytes)}); download it instead` });
      else if (!data.viewable) content = h("div", { class: "empty", text: "download only" });
      else if (markdown && !raw) content = h("div", { class: "md" }, renderMarkdown(data.text));
      else if (data.type === "json") {
        let pretty = data.text;
        try { pretty = JSON.stringify(JSON.parse(data.text), null, 2); } catch (_error) { /* shown as written */ }
        content = h("pre", { text: pretty });
      } else content = h("pre", { class: "doc-raw", text: data.text });
      replace(view,
        h("div", { class: "card-head" }, h("h2", { text: entry.name }), h("span", { class: "badge", text: entry.kind }),
          entry.step ? h("span", { class: "dim", text: `step ${entry.step}` }) : null,
          h("span", { class: "dim num", text: `${fmt.bytes(entry.bytes)} · ${fmt.time(entry.mtime)}` }), h("span", { class: "spacer" }),
          markdown ? h("button", { type: "button", class: "toggle", "data-role": "raw-toggle", text: raw ? "rendered" : "raw",
            onclick: () => go(link(["documents"], { path: entry.path, raw: raw ? "" : "1" }), true) }) : null,
          h("a", { class: "toggle", href: `/api/doc/download?${docQuery()}&path=${enc(entry.path)}`, download: entry.filename, text: "Download" }),
          h("a", { class: "toggle", href: link(["documents"]), text: "close" })),
        h("div", { class: "summary-slot", dataset: { path: entry.path } }, documentSummary(view, entry)),
        h("div", { class: "doc-body" }, content));
    }

    function renderLog() {
      for (const child of [...body.children]) child.remove();
      const card = h("div", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "run.log" }), h("span", { class: "spacer" }),
        h("a", { class: "toggle", href: `/files/${enc(layerKey)}/agents/${enc(runId)}/run.log?download=1`, text: "download" })));
      body.appendChild(card);
      sub = new LogView(card, { layer: layerKey, run: runId, what: "runlog", running: true, label: "run log" });
    }

    function apply(route) {
      const parts = route.parts;
      const tab = parts[3] === "step" ? "step" : parts[3] || "overview";
      const changedRun = parts[1] !== layerKey || parts[2] !== runId;
      if (changedRun) return false;
      const sameStep = tab === "step" && state.tab === "step" && state.step === parts[4]
        && (state.params.agent || "") === (route.params.agent || "") && (state.params.attempt || "") === (route.params.attempt || "")
        && (state.params.tab || "") === (route.params.tab || "");
      const tabChanged = tab !== state.tab && !(tab === "step" && state.tab === "overview") && !(tab === "overview" && state.tab === "step");
      state = { ...state, tab, step: tab === "step" ? parts[4] : "", params: route.params };
      if (sameStep) return true;
      if (tabChanged) window.scrollTo(0, 0);
      if (sub) { sub.destroy(); sub = null; }
      if (!detail) return true;
      renderTabs();
      renderGraph_();
      if (tab === "overview") renderOverview();
      else if (tab === "step") { state.sourceSig = sourcesFor(state.step).sources.map((src) => `${src.key}:${src.status}`).join("|"); openStep(); }
      else if (tab === "artefacts") renderArtefacts();
      else if (tab === "documents") { renderDocuments(); if (route.params.path) loadSummaries(route.params.path); }
      else if (tab === "log") renderLog();
      return true;
    }

    const off = store.on((kind, data) => {
      if (kind === "run" && data.key === `${layerKey}/${runId}`) reload();
      if (kind === "snapshot") reload();
      if (kind === "layers" && detail && (detail.summary.outcome || {}).size_stop) reload();   // its limit may have changed
    });
    const timer = setInterval(() => {
      if (detail && detail.summary.status === "running" && (state.tab === "overview" || state.tab === "step")) reload();
    }, 4000);

    apply(route);
    load().then(() => {
      if (state.tab === "step") { state.sourceSig = sourcesFor(state.step).sources.map((src) => `${src.key}:${src.status}`).join("|"); openStep(); }
      else if (state.tab === "log" && !sub) renderLog();
    });

    return {
      accepts: (r) => r.parts[1] === layerKey && r.parts[2] === runId,
      route: (r) => apply(r),
      destroy() { gone = true; off(); clearInterval(timer); clearTimeout(summaryTimer); window.removeEventListener("resize", onResize); if (sub) sub.destroy(); },
      get searchInput() { return sub && sub.search; },
      move(delta) {
        if (sub && sub.move) return sub.move(delta);
        // step through the graph nodes
        const nodes = detail ? detail.graph.nodes.filter((n) => n.type !== "candidate") : [];
        if (!nodes.length) return;
        let index = nodes.findIndex((n) => n.step === state.step);
        index = Math.max(0, Math.min(nodes.length - 1, index + delta));
        go(link(["step", nodes[index].step]));
      },
      open() { if (sub && sub.open) sub.open(); },
      toggleFollow() { if (sub && sub.toggleFollow) sub.toggleFollow(); },
      back() { if (state.tab !== "overview") go(link([])); else go("#/runs"); },
    };
  }

  function copyLink(button) {
    const text = location.href;
    const done = () => { button.textContent = "copied"; setTimeout(() => { button.textContent = "copy link"; }, 1200); };
    if (navigator.clipboard) navigator.clipboard.writeText(text).then(done, () => prompt("Copy this link", text));
    else prompt("Copy this link", text);
  }

  function lightbox(src) {
    const overlay = document.getElementById("overlay");
    replace(overlay, h("img", { src, alt: "artefact" }));
    overlay.hidden = false;
    overlay.onclick = () => { overlay.hidden = true; clear(overlay); };
  }

  // =========================================================================== components: start work
  /** A request key: the same key never starts a second run (a double click, a retried request). */
  function requestKey() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") return window.crypto.randomUUID();
    const bytes = new Uint8Array(16);
    window.crypto.getRandomValues(bytes);
    return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  }

  /** Ask before something happens that a person should agree to; resolves true for "start anyway". */
  function confirmDialog(title, message, action) {
    return new Promise((resolve) => {
      const overlay = document.getElementById("overlay");
      let done = false;
      let watch = null;
      const finish = (answer) => {
        if (done) return;
        done = true;
        if (watch) watch.disconnect();
        overlay.hidden = true;
        clear(overlay);
        overlay.onclick = null;
        resolve(answer);
      };
      const go = h("button", { class: "btn primary confirm-go", type: "button", text: action, onclick: () => finish(true) });
      const cancel = h("button", { class: "btn confirm-cancel", type: "button", text: "Cancel", onclick: () => finish(false) });
      replace(overlay, h("div", { class: "panel start-confirm", role: "dialog", "aria-modal": "true", "aria-label": title,
        onclick: (e) => e.stopPropagation() },
        h("h3", { text: title }), h("p", { class: "confirm-message", text: message }), h("div", { class: "confirm-buttons" }, cancel, go)));
      overlay.hidden = false;
      overlay.onclick = () => finish(false);
      // Esc (the page's own key handler) or anything else that hides the overlay is a "Cancel"
      watch = new MutationObserver(() => { if (overlay.hidden) finish(false); });
      watch.observe(overlay, { attributes: true, attributeFilter: ["hidden"] });
      go.focus();
    });
  }

  /** The "Start work" panel of one layer: a prompt, any workflow or command of the layer (also as
   * `/name` with completion), class and tiers, optionally an issue; then the new run. */
  function startPanel(layer) {
    const status = layer.start || { enabled: false, why: "" };
    const el = h("div", { class: "start-panel card", dataset: { layer: layer.key } },
      h("div", { class: "card-head" }, h("h3", { text: "Start work" }), h("span", { class: "dim", text: layer.name || layer.key })));
    if (!status.enabled) {
      el.appendChild(h("div", { class: "why start-off", text: status.why || "starting work is off" }));
      return el;
    }
    const body = h("div", { class: "start-body" }, h("div", { class: "empty", text: "loading…" }));
    el.appendChild(body);
    let key = requestKey();
    api(`/api/startable?layer=${enc(layer.key)}`).then((catalog) => build(catalog)).catch((err) => {
      replace(body, h("div", { class: "why", text: `cannot load what this layer can start: ${err.message || err}` }));
    });

    function build(catalog) {
      const entries = [
        ...catalog.workflows.map((w) => ({ kind: "workflow", name: w.name, summary: w.summary, description: w.description, item: w })),
        ...catalog.commands.map((c) => ({ kind: "command", name: c.name, summary: c.summary, description: c.description, item: c })),
        // the workflows the kit gives every layer: each takes a run or two stages, not a prompt
        ...(catalog.kit || []).map((k) => ({ kind: "kit", name: k.name, summary: k.purpose, description: "", item: k })),
      ];
      const kitStartable = (k) => !!(k.start && k.start.by_hand) && !k.off;
      const valueOf = (e) => `${e.kind}:${e.name}`;
      const byValue = new Map(entries.map((e) => [valueOf(e), e]));
      const prompt = h("textarea", { class: "start-prompt", rows: 4, "aria-label": "what to do",
        placeholder: "Describe the work. Type / to pick a workflow or a single command, e.g. /plan-chore tidy the readme" });
      const select = h("select", { class: "start-target", "aria-label": "workflow or command" },
        h("optgroup", { label: "Workflows" }, catalog.workflows.map((w) => h("option", { value: `workflow:${w.name}`, text: `/${w.name}` }))),
        catalog.commands.length ? h("optgroup", { label: "Single command (one step, never ships)" },
          catalog.commands.map((c) => h("option", { value: `command:${c.name}`,
            text: `/${catalog.collisions.includes(c.name) ? "command:" : ""}${c.name} ${c.argument_hint || ""}`.trim() }))) : null,
        (catalog.kit || []).length ? h("optgroup", { label: "Kit workflows" },
          catalog.kit.map((k) => h("option", { value: `kit:${k.name}`, disabled: !kitStartable(k), title: kitStartable(k) ? k.purpose : (k.start && k.start.why) || "",
            text: `/${k.name}${k.off ? " (off)" : kitStartable(k) ? "" : " (not started here)"}` }))) : null);
      const list = h("ul", { class: "start-complete", role: "listbox", hidden: true, "aria-label": "workflows and commands" });
      const summary = h("div", { class: "start-summary" });
      const klass = h("select", { class: "start-class", "aria-label": "class" },
        h("option", { value: "", text: "let the workflow classify" }), (catalog.classes || ["chore", "bug", "feature"]).map((c) => h("option", { value: c, text: c })));
      const tier = h("select", { class: "start-tier", "aria-label": "tier for every step" },
        h("option", { value: "", text: "each step's own tier" }), (catalog.tiers || []).map((t) => h("option", { value: t, text: `every step on ${t}` })));
      const modelInputs = (catalog.tiers || []).map((t) => h("input", { type: "text", class: "mono start-model", dataset: { tier: t },
        placeholder: `${t}: model id (optional)`, "aria-label": `model id for tier ${t}` }));
      const deciderInfo = catalog.decider || { modes: ["off", "suggest", "auto"], layer: "off" };
      const decider = h("select", { class: "start-decider", "aria-label": "stand-in for this run" },
        h("option", { value: "", text: `layer default (${deciderInfo.layer})` }), deciderInfo.modes.map((m) => h("option", { value: m, text: m })));
      const issue = h("select", { class: "start-issue", "aria-label": "log as an issue" });
      const issueRow = h("label", { class: "start-row", hidden: !catalog.issue.available }, h("span", { text: "issue" }), issue);
      const classRow = h("label", { class: "start-row" }, h("span", { text: "class" }), klass);
      // how deep this run's checks go (al run --testing): the layer's level unless chosen here
      const levels = (layer.testing && layer.testing.levels) || [];
      const testing = h("select", { class: "start-testing", "aria-label": "testing depth of this run",
        title: "light = smoke, standard = the tests the change concerns, heavy = the full suites" },
        h("option", { value: "", text: `layer default${layer.testing ? ` (${layer.testing.level})` : ""}` }),
        levels.map((l) => h("option", { value: l.level, text: `${l.level} (${l.depth}${l.minutes !== null && l.minutes !== undefined ? `, ${typicalMinutes(l.minutes)}` : ""})` })));
      const testingRow = h("label", { class: "start-row", hidden: !levels.length }, h("span", { text: "testing" }), testing);
      // decisions only a person may take, pre-approved for this run (approvals.py); the gate is unchanged
      const approvals = h("input", { type: "text", class: "mono start-approvals", "aria-label": "pre-approve for this run",
        placeholder: "pre-approve, comma-separated: vocabulary, edit:PATH, dependency:NAME" });
      const approvalsRow = h("label", { class: "start-row start-approvals-row" }, h("span", { text: "approve" }), approvals);
      const unattended = h("div", { class: "start-unattended" });
      const note = h("div", { class: "start-note faint" });
      const go = h("button", { class: "btn primary start-go", type: "button", text: "Start" });
      const kitBox = h("div", { class: "start-kit", hidden: true });
      const inputBox = h("div", { class: "start-input" });
      const promptOnly = [];   // what only a start with a prompt uses: hidden while a kit workflow is chosen
      let active = -1;
      let shown = [];

      const chosen = () => byValue.get(select.value) || entries[0];
      const typed = () => {
        const m = /^\s*\/(\S*)/.exec(prompt.value);
        return m ? m[1] : null;
      };
      /** A kit workflow takes a handed-over run or two stages: the picker for it, in place of the prompt. */
      function describeKit(e) {
        const k = e.item;
        const page = k.page_start || { enabled: false, why: "" };
        const head = h("div", { class: "start-kit-head" }, h("span", { class: "mono", text: `/${k.name}` }), " ",
          h("span", { class: "badge kit", text: "kit" }), k.off ? h("span", { class: "badge warn", text: "off" }) : null);
        if (!kitStartable(k)) {
          replace(kitBox, head, h("div", { class: "why start-none", text: (k.start && k.start.why) || "not started from the page" }),
            k.off && k.setting ? h("div", { class: "faint kit-setting", text: `turn it on: ${k.setting.turn_on} (${k.setting.where})` }) : null);
          return;
        }
        if (k.input && k.input.kind === "run") {
          const candidates = k.candidates || [];
          if (!candidates.length) {
            replace(kitBox, head, h("div", { class: "why start-none", text: k.none_why || "no run to choose" }));
            return;
          }
          const preview = h("div", { class: "start-kit-preview" });
          const picker = h("select", { class: "start-run", "aria-label": "the handed-over run to integrate" },
            h("option", { value: "", text: `choose a handed-over run (${candidates.length})` }),
            candidates.map((c) => h("option", { value: c.id, text: `${c.id} — ${c.title || "(no title)"}${c.target ? ` → ${c.target}` : ""}` })));
          picker.addEventListener("change", () => {
            clear(preview);
            if (!picker.value) return;
            const sm = { key: `${layer.key}/${picker.value}`, id: picker.value };
            integratePreviews.delete(sm.key);   // a fresh look: its confirmation is used once
            preview.appendChild(integrateCard({ summary: sm }, layer.key));
          });
          replace(kitBox, head, h("label", { class: "start-row" }, h("span", { text: "handed-over run" }), picker),
            h("div", { class: "faint", text: "Only runs handed over because of a merge conflict or a moved target are listed. You see what will happen before anything starts." }),
            !page.enabled ? h("div", { class: "why start-off", text: page.why }) : null, preview);
          return;
        }
        if (k.input && k.input.kind === "stages") {
          const note = h("span", { class: "faint promotion-note", role: "status" });
          const promote = async (dry) => {
            try {
              const answer = await api.post("/api/promotion", { layer: layer.key, action: k.open ? "continue" : "start", from: k.input.from, to: k.input.to, dry_run: dry });
              location.hash = answer.url;
            } catch (error) { replace(note, h("span", { class: "badge warn", text: error.message })); }
          };
          replace(kitBox, head, h("div", { class: "promotion-row start-stages" },
            h("b", { text: `${k.input.from} → ${k.input.to}` }),
            k.approval ? h("span", { class: "badge", text: `${k.approval}${k.approval !== "auto" && k.approvers ? ` × ${k.approvers}` : ""} · ${k.method || ""}` }) : null,
            k.open ? h("a", { class: "badge waiting", href: `#/run/${enc(layer.key)}/${enc(k.open.id)}`, text: `open: ${k.open.id}` }) : null,
            h("span", { class: "spacer" }),
            h("button", { type: "button", class: "btn primary start-promote", disabled: !page.enabled, title: page.enabled ? "" : page.why,
              text: k.open ? `Continue ${k.input.from} → ${k.input.to}` : `Promote ${k.input.from} → ${k.input.to}`, onclick: () => promote(false) }),
            h("button", { type: "button", class: "btn start-promote-dry", disabled: !page.enabled,
              title: page.enabled ? "build the pack and say what would happen; changes nothing" : page.why, text: "Dry run", onclick: () => promote(true) }),
            note), !page.enabled ? h("div", { class: "why start-off", text: page.why }) : null);
          return;
        }
        replace(kitBox, head, h("div", { class: "why start-none", text: (k.start && (k.start.why || k.start.command)) || "" }));
      }
      function describe() {
        const e = chosen();
        if (!e) return;
        const isKit = e.kind === "kit";
        kitBox.hidden = !isKit;
        inputBox.hidden = isKit;
        for (const el of promptOnly) if (el) el.hidden = isKit;
        if (isKit) {
          summary.textContent = e.summary;
          unattended.className = "start-unattended";
          unattended.textContent = e.item.ships ? `Ships: ${e.item.ships}.` : "";
          describeKit(e);
          return;
        }
        issueRow.hidden = !catalog.issue.available;
        summary.textContent = e.summary + (e.description ? ` — ${e.description}` : "");
        classRow.hidden = e.kind !== "workflow";
        testingRow.hidden = e.kind !== "workflow" || !levels.length;
        approvalsRow.hidden = e.kind !== "workflow";
        const options = [["none", "do not log it as an issue"], ["start", "log it as an issue and start now"]];
        if (e.kind === "workflow" && catalog.issue.trigger.includes(e.name)) options.push(["trigger", "create the issue and let the trigger start it"]);
        const previous = issue.value;
        replace(issue, options.map(([value, text]) => h("option", { value, text })));
        if (options.some(([value]) => value === previous)) issue.value = previous;
        const ships = e.kind === "workflow" ? e.item.ships_unattended : "";
        unattended.className = `start-unattended${ships ? " warn" : ""}`;
        unattended.textContent = e.kind === "command"
          ? "One step in the layer's normal environment. It never merges, deploys or opens a pull request."
          : ships ? `Without a person, this workflow ${ships === "merge" ? "merges into the main branch" : "deploys"} when every gate passes; you will be asked to confirm.`
            : "Nothing is merged or deployed without a person: the work ends in a review for you.";
      }
      function closeList() { list.hidden = true; active = -1; shown = []; prompt.setAttribute("aria-expanded", "false"); }
      function pick(e) {
        if (e.kind === "kit") {   // no prompt: the entry's own picker takes its place
          prompt.value = "";
          select.value = valueOf(e);
          closeList();
          describe();
          return;
        }
        const label = e.kind === "command" && catalog.collisions.includes(e.name) ? `command:${e.name}` : e.name;
        prompt.value = prompt.value.replace(/^\s*\/\S*\s*/, `/${label} `);
        select.value = valueOf(e);
        closeList();
        describe();
        prompt.focus();
        prompt.setSelectionRange(prompt.value.length, prompt.value.length);
      }
      function complete() {
        const word = typed();
        const caret = prompt.selectionStart || 0;
        if (word === null || caret > prompt.value.indexOf("/") + 1 + word.length) return closeList();
        const forced = word.startsWith("command:");
        const stem = forced ? word.slice(8) : word;
        shown = entries.filter((e) => e.name.startsWith(stem) && (!forced || e.kind === "command")).slice(0, 14);
        if (!shown.length) return closeList();
        active = Math.min(Math.max(active, 0), shown.length - 1);
        replace(list, shown.map((e, i) => h("li", { role: "option", class: i === active ? "active" : "", "aria-selected": i === active ? "true" : "false",
          dataset: { value: valueOf(e) }, onmousedown: (ev) => { ev.preventDefault(); pick(e); } },
          h("span", { class: "mono", text: `/${e.name}` }),
          e.kind === "kit" ? h("span", { class: "badge kit", text: "kit" }) : h("span", { class: "dim", text: e.kind === "workflow" ? " workflow" : ` ${e.item.kind}` }),
          h("span", { class: "faint", text: ` — ${e.summary}` }))));
        list.hidden = false;
        prompt.setAttribute("aria-expanded", "true");
      }
      function syncFromText() {
        const word = typed();
        if (word === null) return;
        const forced = word.startsWith("command:");
        const name = forced ? word.slice(8) : word;
        const match = (!forced && byValue.get(`workflow:${name}`)) || byValue.get(`command:${name}`);
        if (match && select.value !== valueOf(match)) { select.value = valueOf(match); describe(); }
      }
      prompt.addEventListener("input", () => { active = 0; complete(); syncFromText(); });
      prompt.addEventListener("blur", () => setTimeout(closeList, 100));
      prompt.addEventListener("keydown", (ev) => {
        if (list.hidden) {
          if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); submit(); }
          return;
        }
        if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
          ev.preventDefault();
          active = (active + (ev.key === "ArrowDown" ? 1 : -1) + shown.length) % shown.length;
          complete();
        } else if (ev.key === "Enter" || ev.key === "Tab") {
          ev.preventDefault();
          if (shown[active]) pick(shown[active]);
        } else if (ev.key === "Escape") {
          ev.preventDefault();
          ev.stopPropagation();
          closeList();
        }
      });
      select.addEventListener("change", describe);

      function request(extra) {
        const e = chosen();
        const models = {};
        for (const input of modelInputs) if (input.value.trim()) models[input.dataset.tier] = input.value.trim();
        const out = { layer: layer.key, request_key: key, issue: issue.value || "none", model_set: tier.value || null, models, ...extra };
        if (e.kind === "workflow" && klass.value) out.class = klass.value;
        if (decider.value) out.decider = decider.value;
        if (e.kind === "workflow" && testing.value) out.testing = testing.value;
        const given = approvals.value.split(",").map((a) => a.trim()).filter(Boolean);
        if (e.kind === "workflow" && given.length) out.approvals = given;
        if (typed() !== null) out.text = prompt.value;
        else { out.target = { kind: e.kind, name: e.name }; out.prompt = prompt.value; }
        return out;
      }
      async function submit(extra = {}) {
        if (chosen().kind === "kit") return;   // a kit workflow starts from its own picker
        go.disabled = true;
        note.textContent = "";
        note.classList.remove("error");
        try {
          const answer = await api.post("/api/start", request(extra));
          key = requestKey();   // a new request from now on; the same one never starts twice
          if (answer.run_id) {
            note.textContent = `run ${answer.run_id} started${answer.queued ? `; ${answer.queued}` : ""}`;
            location.hash = answer.url;
            return;
          }
          const issueUrl = answer.issue && answer.issue.url;
          note.textContent = `${answer.message || "issue created"}${issueUrl ? `: ${issueUrl}` : ""}`;
        } catch (err) {
          const data = err.data || {};
          if (err.status === 409 && data.confirm) {
            const title = data.confirm === "ships" ? "This workflow ships without a person"
              : data.confirm === "again" ? "This request was started before" : "Start the same request again?";
            const yes = await confirmDialog(title, data.message || err.message,
              data.confirm === "ships" || data.confirm === "again" ? "Start anyway" : "Start again");
            if (yes) return submit({ ...extra, [`confirm_${data.confirm}`]: true });
            note.textContent = "not started";
          } else {
            note.textContent = String(err.message || err);
            note.classList.add("error");
          }
        } finally {
          go.disabled = false;
        }
      }
      go.addEventListener("click", () => submit());
      inputBox.append(prompt, list);
      const tierRow = h("label", { class: "start-row" }, h("span", { text: "tier" }), tier);
      const deciderRow = h("label", { class: "start-row", title: "who decides when this run stops: the layer's stand-in mode, or one for this run only" },
        h("span", { text: "stand-in" }), decider);
      const modelsRow = modelInputs.length ? h("div", { class: "start-models" }, modelInputs) : null;
      const actions = h("div", { class: "start-actions" }, go, h("span", { class: "faint", text: "Ctrl+Enter" }), note);
      promptOnly.push(classRow, tierRow, testingRow, deciderRow, issueRow, approvalsRow, modelsRow, actions);
      replace(body,
        inputBox,
        h("div", { class: "start-controls" },
          h("label", { class: "start-row" }, h("span", { text: "run" }), select),
          classRow, tierRow, testingRow, deciderRow, issueRow, approvalsRow),
        modelsRow,
        summary, unattended, kitBox,
        (catalog.problems || []).length ? h("div", { class: "why registry-problems", text: catalog.problems.join("; ") }) : null,
        actions);
      describe();
    }
    return el;
  }

  // =========================================================================== views: Layers
  /** The layer's review numbers over its runs with a Proof plan (dashboard.review_convergence =
   * al kpis' Reviews and proof); nothing for a layer without such runs. */
  function reviewsLine(rv) {
    if (!rv || !rv.runs_with_proof_plan) return null;
    const rounds = rv.rounds_per_run || {};
    const top = (rv.missing_declarations || [])[0];
    return h("div", { class: "adw-stats layer-reviews", "data-role": "reviews" },
      h("span", { class: "dim", text: "Reviews" }),
      h("span", {}, h("b", { text: rounds.mean === null || rounds.mean === undefined ? "-" : rounds.mean.toFixed(1) }), " rounds per run"),
      h("span", {}, h("b", { text: rv.repeated_blockers }), " repeated blockers"),
      h("span", {}, h("b", { text: (rv.idle_hours || 0).toFixed(1) }), " idle hours"),
      (rv.stopped_early || {}).runs ? h("span", {}, h("b", { text: rv.stopped_early.runs }), " stopped early") : null,
      top ? h("span", { class: "mono missing-declaration", title: "the declaration stops asked for most often", text: `add first: ${top.declaration}` }) : null);
  }

  function LayersView(main, crumbs) {
    crumbs.textContent = "watched layers";
    const startHost = h("div", { class: "start-host" });
    const grid = h("div", { class: "layer-grid" });
    main.append(startHost, grid);
    let startShown = "";
    let startChoice = "";
    /** The panel is rebuilt only when its layer or whether it may start changes: typing is kept. */
    function renderStart() {
      if (!store.layers.length) { clear(startHost); startShown = ""; return; }
      if (!store.layers.some((l) => l.key === startChoice)) startChoice = store.layers[0].key;
      const layer = store.layer(startChoice);
      const sig = JSON.stringify([store.layers.map((l) => l.key), startChoice, layer.start]);
      if (sig === startShown) return;
      startShown = sig;
      const chooser = store.layers.length > 1 ? h("label", { class: "start-row start-layer" }, h("span", { text: "layer" }),
        h("select", { "aria-label": "layer to start work in", onchange: (e) => { startChoice = e.target.value; renderStart(); } },
          store.layers.map((l) => h("option", { value: l.key, text: l.name || l.key, selected: l.key === startChoice })))) : null;
      replace(startHost, chooser, startPanel(layer));
    }
    function render() {
      renderStart();
      clear(grid);
      for (const layer of store.layers) {
        const runs = store.runList().filter((r) => r.layer === layer.key);
        const finished = runs.filter((r) => r.status === "passed" || r.status === "failed" || r.status === "handed-over" || r.status === "lost");
        const passed = finished.filter((r) => r.status === "passed").length;
        const handedOver = finished.filter((r) => r.status === "handed-over").length;
        const cost = runs.reduce((sum, r) => sum + (r.cost || 0), 0);
        grid.appendChild(h("div", { class: "card layer-card", tabindex: 0, onclick: () => go(`#/layer/${enc(layer.key)}`) },
          h("div", { class: "card-head" }, h("h3", { text: layer.name }), layer.key !== layer.name ? h("span", { class: "dim mono", text: layer.key }) : null,
            h("span", { class: "spacer" }), layer.running ? h("span", { class: "badge info", text: `${layer.running} running` }) : null),
          h("div", { class: "dim mono", text: layer.dir }), layer.description ? h("div", { text: layer.description }) : null,
          h("div", { class: "adw-stats" }, h("span", {}, h("b", { text: runs.length }), " runs"), h("span", {}, h("b", { text: fmt.pct(finished.length ? passed / finished.length : null) }), " passed"),
            handedOver ? h("span", {}, h("b", { text: handedOver }), " handed over") : null,
            h("span", {}, h("b", { text: fmt.cost(cost) }), " total"), h("span", {}, h("b", { text: layer.adws.length }), " workflows")),
          h("div", { class: "piter" }, layer.adws.map((name) => h("span", { class: "badge", text: name }))),
          reviewsLine(layer.reviews)));
      }
      if (!store.layers.length) grid.appendChild(h("div", { class: "empty", text: store.loaded ? "No layers found. Start with --layer DIR or --scan DIR." : "connecting…" }));
    }
    const off = store.on(throttle(render, 500));
    render();
    return { destroy: off };
  }

  function LayerView(main, crumbs, route) {
    const key = route.parts[1];
    replace(crumbs, h("a", { href: "#/layers", text: "layers" }), " / ", h("span", { text: key }));
    const content = h("div", {}, h("div", { class: "empty", text: "loading…" }));
    const voice = voiceSlot();
    const rest = h("div", {});   // re-rendered below the voice panel, which keeps its state
    main.append(content, voice.host, rest);
    let shown = "";   // the answer on the page: a reload with the same answer (a save's reload and its event) rebuilds nothing
    const load = async () => {
      let data;
      try { data = await api(`/api/layer?layer=${enc(key)}`); } catch (error) {
        shown = "";
        replace(content, h("div", { class: "empty", text: `No such layer: ${key}` }));
        clear(rest);
        return;
      }
      const layer = data.layer, st = data.stats;
      voice.show(layer.voice || (store.layer(key) || {}).voice, key, "", undefined, pageDescriptor);
      const sig = JSON.stringify(data);
      if (sig === shown) return;
      shown = sig;
      const explain = data.explain ? h("button", { class: "toggle", type: "button", text: "what this layer does, in plain words", onclick: () => {
        const overlay = document.getElementById("overlay");
        replace(overlay, h("div", { class: "panel", onclick: (e) => e.stopPropagation() }, h("div", { class: "card-head" }, h("h3", { text: data.explain }), h("span", { class: "spacer" }),
          h("button", { class: "toggle", type: "button", text: "close  esc", onclick: () => { overlay.hidden = true; } })), h("pre", { text: data.explain_text })));
        overlay.hidden = false;
        overlay.onclick = () => { overlay.hidden = true; };
      } }) : h("span", { class: "faint", text: "no plain-language explanation file (EXPLAIN.md) in this layer" });
      replace(content,
        h("div", { class: "run-head" }, h("div", {}, h("div", { class: "line1" }, h("h1", { text: layer.name }), h("span", { class: "dim mono", text: layer.dir })),
          h("div", { class: "prompt open", text: layer.description || "" }), h("div", { class: "piter" }, explain,
            h("a", { class: "toggle", href: `/files/${enc(key)}/agentic-layer.json`, target: "_blank", rel: "noopener", text: "agentic-layer.json" }),
            h("a", { class: "toggle", href: routeHash(["runs"], { layer: key }), text: "all runs" }),
            h("span", { class: "badge layer-agent", title: "the agent CLI this layer's claude-code steps run on; switch it in the Models panel on Now",
              text: `agent ${(layer.models || {}).agent || "claude-code"} (${(layer.models || {}).agent_source || "default"})` }),
            layer.voice && layer.voice.enable ? h("span", { class: "badge warn voice-off", text: "voice off" }) : null,
            layer.voice && layer.voice.enable ? voiceEnable(layer, load) : null)),
          h("div", { class: "figures" }, [["runs", st.count], ["pass rate", fmt.pct(st.pass_rate)], ["total cost", fmt.cost(st.cost_total)], ["median time", fmt.dur(st.duration_median)]]
            .map(([label, value]) => h("div", { class: "stat" }, h("div", { class: "label", text: label }), h("div", { class: "value", text: value }))))));
      replace(rest,
        testingPanel(layer, load),
        reviewPolicyPanel(layer, load),
        toolchainPanel(layer, load),
        voicePanel(layer, load),
        (data.promotions || []).length ? h("div", { class: "card promotions-section" },
          h("div", { class: "card-head" }, h("h3", { text: "Promotions" }), h("span", { class: "dim", text: "a stage moves into the next once people accept it" }),
            h("span", { class: "spacer" }), h("span", { class: "promotion-note", role: "status" })),
          data.promotions.map((p) => {
            const note = h("span", { class: "faint" });
            const start = async (dry) => {
              try {
                const answer = await api.post("/api/promotion", { layer: key, action: p.open ? "continue" : "start", from: p.from, to: p.to, dry_run: dry });
                go(answer.url);
              } catch (error) { replace(note, h("span", { class: "badge warn", text: error.message })); }
            };
            const enabled = data.promote && data.promote.available && data.promote.start.enabled;
            const why = !data.promote || !data.promote.available ? "run `al gen` to add adws/promote.py" : data.promote.start.why;
            return h("div", { class: "promotion-row" },
              h("b", { text: `${p.from} → ${p.to}` }), h("span", { class: "badge", text: `${p.approval}${p.approval !== "auto" ? ` × ${p.approvers}` : ""} · ${p.method}` }),
              p.hotfix ? h("span", { class: "badge warn", text: "hotfix" }) : null, p.tag ? h("span", { class: "badge", text: `tag ${p.tag}` }) : null,
              p.open ? h("a", { class: "badge waiting", href: `#/run/${enc(key)}/${enc(p.open.id)}`, text: `open: ${p.open.id}` }) : null,
              p.request ? requestLine(p.request, key) : null,
              h("span", { class: "spacer" }),
              h("button", { type: "button", class: "toggle", disabled: !enabled, title: enabled ? "" : why, text: p.open ? `Continue ${p.from} → ${p.to}` : `Promote ${p.from} → ${p.to}`, onclick: () => start(false) }),
              h("button", { type: "button", class: "toggle", disabled: !enabled, title: enabled ? "build the pack and say what would happen; changes nothing" : why, text: "Dry run", onclick: () => start(true) }),
              note);
          })) : null,
        data.adws.map((adw) => h("div", { class: "card adw-section" },
          h("div", { class: "card-head" }, h("h3", { text: adw.name }), h("span", { class: "dim", text: adw.description }), h("span", { class: "spacer" }),
            h("a", { class: "toggle", href: routeHash(["runs"], { layer: key, adw: adw.name }), text: `${adw.stats.count} runs` })),
          h("div", { class: "piter" }, h("span", { class: "badge", text: `input: ${(adw.input || []).join(", ") || "cli"}` }), h("span", { class: "badge", text: `trigger: ${(adw.trigger || []).join(", ") || "manual"}` }),
            h("span", { class: "badge", text: `environment: ${(adw.environment || []).join(" → ") || "worktree"}` }), h("span", { class: "badge", text: `review: ${adw.review}` })),
          h("div", { class: "adw-stats" }, h("span", {}, h("b", { text: fmt.pct(adw.stats.pass_rate) }), " passed"), h("span", {}, "average time ", h("b", { text: fmt.dur(adw.stats.duration_mean) })),
            h("span", {}, "average cost ", h("b", { text: fmt.cost(adw.stats.cost_mean) })), h("span", {}, "total ", h("b", { text: fmt.cost(adw.stats.cost_total) }))),
          h("div", { class: "graph-wrap" }, renderGraph(adw.graph, { static: true })),
          h("div", { class: "mini-runs" }, adw.recent.map((run) => h("a", { href: `#/run/${enc(key)}/${enc(run.id)}`, title: run.title },
            h("span", { class: `dot s-${run.status}` }), run.id, h("span", { class: "dim", text: fmt.cost(run.cost) })))))),
        (data.problems || []).length ? h("div", { class: "why registry-problems", text: data.problems.join("; ") }) : null,
        (data.kit || []).length ? h("div", { class: "group-head kit-group" }, h("h2", { text: "Kit workflows" }),
          h("span", { class: "dim", text: "every layer gets them; the definition does not declare them" })) : null,
        (data.kit || []).map((k) => kitSection(k)),
        (data.commands || []).length ? h("div", { class: "card run-section commands-section" },
          h("div", { class: "card-head" }, h("h3", { text: "Commands (single-command runs)" }),
            h("span", { class: "dim", text: "one step in the layer's normal environment; never ships" })),
          h("div", { class: "command-list" }, data.commands.map((c) => h("div", { class: `command-row${c.off ? " off" : ""}`, dataset: { command: c.name } },
            h("span", { class: "mono", text: `/${c.name}` }), h("span", { class: "badge", text: c.kind }),
            c.purpose ? h("span", { class: "dim", text: c.purpose }) : null, h("span", { class: "spacer" }),
            c.stats.count ? h("a", { class: "toggle", href: routeHash(["runs"], { layer: key, adw: c.adw }), text: `${c.stats.count} runs` }) : h("span", { class: "faint", text: "no runs" }),
            h("span", { class: "mini-runs" }, c.recent.slice(0, 4).map((run) => h("a", { href: `#/run/${enc(key)}/${enc(run.id)}`, title: run.title },
              h("span", { class: `dot s-${run.status}` }), run.id))))))) : null,
        (data.suite || []).length ? h("div", { class: "card run-section suite-section" },
          h("div", { class: "card-head" }, h("h3", { text: "Suite commands" }),
            h("span", { class: "dim", text: "codebase commands a script step runs; not started by hand" })),
          h("div", { class: "command-list" }, data.suite.map((c) => h("div", { class: "command-row", dataset: { command: c.name } },
            h("span", { class: "mono", text: c.name }), h("span", { class: "dim", text: c.why }),
            c.purpose ? h("span", { class: "faint mono", text: c.purpose }) : null)))) : null);
    };
    /** One workflow the kit gives every layer: its mark, what it is for, its steps, how it is started,
     * its runs; dimmed with the setting that turns it on when it is off. */
    function kitSection(k) {
      const start = k.start || {};
      const how = start.by_hand ? `started with ${start.command}${start.how === "form" ? ", or from Start work" : ""}`
        : start.how === "cli" ? `not started from the page: ${start.command}` : "not started by hand";
      return h("div", { class: `card run-section kit-section${k.off ? " off" : ""}`, dataset: { kit: k.name } },
        h("div", { class: "card-head" }, h("h3", { text: k.name }), h("span", { class: "badge kit", title: "a workflow the kit gives every layer", text: "kit" }),
          k.off ? h("span", { class: "badge warn kit-off", text: "off" }) : null,
          h("span", { class: "dim", text: k.purpose }), h("span", { class: "spacer" }),
          k.stats.count ? h("a", { class: "toggle", href: routeHash(["runs"], { layer: key, adw: k.name }), text: `${k.stats.count} runs` }) : h("span", { class: "faint", text: "no runs" })),
        h("div", { class: "piter" },
          h("span", { class: "badge", text: `input: ${(k.input && (k.input.what || k.input.kind)) || "none"}${k.input && k.input.from ? ` (${k.input.from} → ${k.input.to})` : ""}` }),
          h("span", { class: "badge", text: how }), k.ships ? h("span", { class: "badge", text: `ships: ${k.ships}` }) : null,
          k.setting ? h("span", { class: `badge${k.setting.on ? "" : " warn"} kit-setting`, text: `${k.setting.where} (${k.setting.key}): ${k.setting.on ? "on" : "off"}` }) : null),
        k.off && k.setting ? h("div", { class: "why kit-turn-on", text: `turn it on: ${k.setting.turn_on}` })
          : !start.by_hand && start.why ? h("div", { class: "faint kit-why", text: start.why }) : null,
        k.off && !k.setting && start.why ? h("div", { class: "why kit-turn-on", text: start.why }) : null,
        k.graph ? h("div", { class: "graph-wrap" }, renderGraph(k.graph, { static: true }))
          : (k.steps || []).length ? h("div", { class: "kit-steps mono dim", text: k.steps.join(" → ") }) : null,
        (k.recent || []).length ? h("div", { class: "mini-runs" }, k.recent.map((run) => h("a", { href: `#/run/${enc(key)}/${enc(run.id)}`, title: run.title },
          h("span", { class: `dot s-${run.status}` }), run.id, h("span", { class: "dim", text: fmt.cost(run.cost) })))) : null);
    }
    load();
    const off = store.on(throttle((kind) => { if (kind !== "slots" && kind !== "containers") load(); }, 3000));
    return { destroy() { off(); voice.destroy(); } };
  }

  // =========================================================================== views: Repos (the workspace) and Job
  const STATE_TITLE = { layer: "has an al layer (in the repository or a sibling NAME.al)",
    setup: "has an agent setup al can adopt (rule files, prompts, workflow scripts or a hand-built suite)",
    none: "no layer and no agent setup found" };

  function stateBadge(state) {
    return h("span", { class: `badge badge-${state || "none"}`, title: STATE_TITLE[state] || "", text: state || "none" });
  }

  /** A unified diff as one div per line, classed by its kind; every line is text. */
  function renderDiff(text) {
    return h("div", { class: "diff mono" }, String(text || "").split("\n").map((line) => {
      const kind = line.startsWith("+++") || line.startsWith("---") ? "diff-file" : line.startsWith("@@") ? "diff-hunk"
        : line.startsWith("+") ? "diff-add" : line.startsWith("-") ? "diff-del" : "";
      return h("div", { class: kind || null, text: line || " " });
    }));
  }

  /** A job's document as the run documents are shown: Markdown rendered as text nodes, JSON pretty, a diff by line. */
  function jobDocument(name, data) {
    if (data.too_large) return h("div", { class: "empty", text: `too large to show here (${fmt.bytes(data.bytes)})` });
    if (name.endsWith(".diff.txt")) return renderDiff(data.text);
    if (name.endsWith(".md")) return h("div", { class: "md" }, renderMarkdown(data.text));
    if (name.endsWith(".json")) {
      let pretty = data.text;
      try { pretty = JSON.stringify(JSON.parse(data.text), null, 2); } catch (_error) { /* shown as written */ }
      return h("pre", { text: pretty });
    }
    return h("pre", { class: "doc-raw", text: data.text });
  }

  async function waitForJob(id, until, timeoutMs = 120000) {
    const end = Date.now() + timeoutMs;
    for (;;) {
      const job = await api(`/api/job?id=${enc(id)}`);
      if (until(job) || Date.now() > end) return job;
      await new Promise((resolve) => setTimeout(resolve, 400));
    }
  }

  const CHOICE_LABEL = { forge: "forge", host: "forge host", repo: "repository", input: "work comes from", trigger: "started by",
    environment: "environment", review: "review", delivery: "delivery preset" };
  // one plain sentence per choice: what it decides
  const CHOICE_HELP = {
    forge: "where the repository's issues and pull requests live",
    host: "the address of a self-hosted forge",
    repo: "the repository on the forge, as owner/name",
    input: "where requests for work come from: a task file or forge issues",
    trigger: "what starts a run",
    environment: "where agents work: a private worktree, optionally inside a container or a Nix shell",
    review: "who decides a change is done: a person, or an agent whose verdict a person merges",
    delivery: "the branching style runs deliver into",
  };
  const PLACEMENT_LABEL = { beside: "beside the repository", inside: "inside the repository" };
  let pickerSerial = 0;

  /** Where a new layer goes: one row per placement of an action view (GET /api/repo: beside the
   * repository or inside it) with a radio (disabled when the server says it cannot be used), what it
   * means, the resulting path, three checks and the reason it is refused. → { el, value() }; the
   * selection is `selectedName` when usable, else the first usable one ("" when none is). */
  function placementPicker(placements, selectedName, onChange) {
    pickerSerial += 1;
    const usable = placements.filter((p) => p.ok);
    let value = usable.some((p) => p.name === selectedName) ? selectedName : usable.length ? usable[0].name : "";
    const el = h("div", { class: "placement-picker", role: "radiogroup", "aria-label": "where the layer goes", "data-role": "placement" },
      placements.map((p) => {
        const radio = h("input", { type: "radio", name: `placement-${pickerSerial}`, value: p.name, checked: p.name === value, disabled: !p.ok });
        radio.addEventListener("change", () => {
          if (!radio.checked) return;
          value = p.name;
          if (onChange) onChange(value);
        });
        const checks = [[true, p.exists ? "exists: files there are kept" : "will be created"],
          [p.writable, p.writable ? "writable" : "not writable"], [!p.layer, p.layer ? "already a layer" : "not a layer yet"]];
        return h("label", { class: `placement${p.ok ? "" : " off"}`, dataset: { placement: p.name } }, radio,
          h("span", { class: "placement-label", text: p.label }), h("span", { class: "mono placement-path", text: p.path }),
          h("div", { class: "dim placement-explain", text: p.explain }),
          h("div", { class: "checks" }, checks.map(([ok, text]) => h("span", { class: `check ${ok ? "ok" : "bad"}`, text }))),
          p.problem ? h("div", { class: "why error", text: p.problem }) : null);
      }));
    return { el, value: () => value };
  }

  /** The detected choices of a create or adopt (choices.json of the preview job): one row per choice with
   * its value (a select, or a text field for host and repository) and the fact that supports it. A row the
   * person changes is marked "changed"; only changed choices are sent with the confirmation. */
  function choicesForm(choices) {
    const rows = [];
    const form = h("div", { class: "choices" });
    for (const [key, choice] of Object.entries(choices || {})) {
      const options = choice.options || [];
      const given = String(choice.value || "");
      // a list in the options' order, as the checkboxes report it, so an untouched one is unchanged
      const detected = choice.multi ? options.filter((o) => given.split(",").includes(o)).join(",") : given;
      const mark = h("span", { class: "badge warn changed-mark", text: "changed", hidden: true });
      let field;
      if (!options.length) {
        field = h("input", { type: "text", class: "mono", value: detected, placeholder: key === "host" ? "https://forge.example.org" : "owner/name",
          "aria-label": CHOICE_LABEL[key] || key, dataset: { choice: key } });
      } else if (choice.multi) {   // a list: one checkbox per option
        const chosen = new Set(detected.split(","));
        field = h("span", { class: "multi", role: "group", "aria-label": CHOICE_LABEL[key] || key, dataset: { choice: key } },
          options.map((value) => h("label", {}, h("input", { type: "checkbox", value, checked: chosen.has(value) }), ` ${value}`)));
      } else {
        field = h("select", { "aria-label": CHOICE_LABEL[key] || key, dataset: { choice: key } },
          options.map((value) => h("option", { value, text: value, selected: value === detected })));
      }
      const current = () => (choice.multi && options.length
        ? Array.from(field.querySelectorAll("input:checked")).map((box) => box.value).join(",") : field.value.trim());
      const row = h("div", { class: "choice", dataset: { key } },
        h("label", { class: "choice-key", text: CHOICE_LABEL[key] || key }), field, mark,
        CHOICE_HELP[key] ? h("div", { class: "choice-help", text: CHOICE_HELP[key] }) : null,
        h("div", { class: "fact", text: choice.fact || "" }));
      const update = () => {
        const changed = current() !== detected;
        row.classList.toggle("changed", changed);
        mark.hidden = !changed;
      };
      field.addEventListener("change", update);
      field.addEventListener("input", update);
      rows.push({ key, detected, current });
      form.appendChild(row);
    }
    return { el: form, changed: () => Object.fromEntries(rows.filter((r) => r.current() !== r.detected).map((r) => [r.key, r.current()])),
      rows: () => rows.map((r) => ({ key: r.key, value: r.current(), changed: r.current() !== r.detected })) };
  }

  /** Preview the restore of snapshot `snapId` of `repo` ({key, name}) and open the confirm dialog. */
  async function startRestore(repo, snapId, button, note) {
    button.disabled = true;
    try {
      const answer = await api.post("/api/action", { repo: repo.key, action: "restore", snapshot: snapId });
      confirmAction(repo, { name: "restore", description: "restore a snapshot of the layer (takes a snapshot of the current state first)" },
        answer, (job) => go(`#/job/${enc(job)}`), { snapshot: snapId });
    } catch (error) {
      note.className = "why error";
      note.textContent = error.message;
    } finally { button.disabled = false; }
  }

  /** The confirmation of a writing action: its command lines, what it writes, (adopt) the dry run's diff,
   * (regen) the hand-edited files it overwrites, (restore) what the restore changes, (create, adopt) the
   * placement that was previewed and (create, adopt, reauthor) the detected choices, each editable.
   * `typed` holds the value the preview was asked with ({request} of improve, {snapshot} of restore): the
   * confirmation sends the same, as the server binds it to the preview. */
  function confirmAction(repo, action, preview, done, typed = {}) {
    const overlay = document.getElementById("overlay");
    const close = () => { overlay.hidden = true; clear(overlay); };
    const status = h("div", { class: "dim", "data-role": "preview-status" });
    const diff = h("div", { class: "preview-diff" });
    const diffPart = h("div", { hidden: true }, h("h4", { text: "What the dry run would write" }), diff);
    const textSlot = h("pre", { class: "doc-raw", "data-role": "preview-text" });
    const textTitle = h("h4", {});
    const textPart = h("div", { hidden: true }, textTitle, textSlot);
    const choicesSlot = h("div", { class: "choices-slot" });
    const choicesPart = h("div", { hidden: true }, h("h4", { text: "Detected choices" }),
      h("div", { class: "dim", text: "what al author will declare, each with the fact that supports it; change any before you confirm" }), choicesSlot);
    let form = null;
    // create, adopt, reauthor: which agent CLI runs scout and author (claude-code, pi on a local model, grok)
    const AGENT_NOTE = { "claude-code": "Claude Code (claude CLI)", pi: "pi — a local model (Qwen4 by default)", grok: "grok CLI" };
    const agentSelect = preview.author_agents ? h("select", { "aria-label": "author agent", "data-role": "author-agent" },
      preview.author_agents.map((id) => h("option", { value: id, text: AGENT_NOTE[id] || id, selected: id === preview.author_agent }))) : null;
    const confirm = h("button", { type: "button", class: "btn primary", "data-role": "confirm", text: "Confirm", disabled: !!preview.job });
    const cancel = h("button", { type: "button", class: "btn", "data-role": "cancel", text: "Cancel", onclick: close });
    confirm.addEventListener("click", async () => {
      confirm.disabled = true;
      try {
        const body = { repo: repo.key, action: action.name, confirm: preview.nonce, ...typed };
        if (preview.placement) body.placement = preview.placement.name;   // the one that was previewed
        const changed = form ? form.changed() : {};
        if (Object.keys(changed).length) body.choices = changed;
        if (agentSelect && agentSelect.value !== preview.author_agent) body.agent = agentSelect.value;
        const answer = await api.post("/api/action", body);
        close();
        done(answer.job);
      } catch (error) {
        status.className = "why error";
        status.textContent = error.message;
        confirm.disabled = false;
      }
    });
    replace(overlay, h("div", { class: "panel action-confirm", onclick: (e) => e.stopPropagation() },
      h("div", { class: "card-head" }, h("h3", { text: `${action.name} · ${repo.name}` }), h("span", { class: "spacer" }), cancel),
      h("div", { class: "dim", text: action.description }),
      preview.placement ? h("div", { class: "placement-line", "data-role": "placement" }, "placement: ",
        h("strong", { text: PLACEMENT_LABEL[preview.placement.name] || preview.placement.name }), " → ",
        h("span", { class: "mono", text: preview.placement.path })) : null,
      agentSelect ? h("div", { class: "agent-line", "data-role": "agent" }, "agent: ", agentSelect,
        h("span", { class: "dim", text: " — runs scout and author; the commands below show the default" })) : null,
      h("h4", { text: "It runs" }), h("div", { class: "commands" }, preview.commands.map((line) => h("code", { class: "cmd", text: line }))),
      typed.request ? h("div", { class: "typed-request", "data-role": "typed-request" }, "request: ", h("q", { text: typed.request })) : null,
      typed.snapshot ? h("div", { class: "typed-snapshot", "data-role": "typed-snapshot" }, "snapshot: ", h("span", { class: "mono", text: typed.snapshot })) : null,
      h("h4", { text: "It writes" }), h("ul", { class: "writes" }, (preview.writes.length ? preview.writes : ["nothing outside the jobs directory"]).map((path) => h("li", { class: "mono", text: path }))),
      choicesPart, diffPart, textPart,
      status, h("div", { class: "actions-row" }, confirm, cancel)));
    overlay.hidden = false;
    overlay.onclick = close;
    if (preview.job) {
      status.textContent = action.name === "adopt" ? "running the dry run and detecting choices…"
        : action.name === "regen" ? "listing hand edits…" : action.name === "restore" ? "previewing the restore…" : "detecting choices…";
      waitForJob(preview.job, (job) => job.status !== "running").then(async (job) => {
        if (job.status !== "passed") {
          status.className = "why error";
          status.textContent = `the preview ${job.status} (exit ${job.exit}); see job ${job.id}`;
          return;
        }
        const names = job.steps.map((step) => step.name);
        if (names.includes("adopt-dry-run")) {
          const doc = await api(`/api/job/doc?id=${enc(job.id)}&name=preview.diff.txt`);
          replace(diff, renderDiff(doc.text));
          diffPart.hidden = false;
        }
        if (names.includes("edits") || names.includes("restore")) {
          const [name, title] = names.includes("edits") ? ["hand-edits.txt", "Hand-edited generated files it overwrites"]
            : ["restore.txt", "What the restore changes"];
          const doc = await api(`/api/job/doc?id=${enc(job.id)}&name=${name}`);
          textTitle.textContent = title;
          textSlot.textContent = doc.text;
          textPart.hidden = false;
        }
        if (names.includes("choices")) {
          const doc = await api(`/api/job/doc?id=${enc(job.id)}&name=choices.json`);
          form = choicesForm(JSON.parse(doc.text));
          replace(choicesSlot, form.el);
          choicesPart.hidden = false;
        }
        status.textContent = "";
        confirm.disabled = false;
      }).catch((error) => { status.className = "why error"; status.textContent = error.message; });
    }
  }

  /** The rows of a create or adopt job's result card (result.json of its `result` step, read by the server
   * and shown inside the passed outcome card): [label, data-role, value] for the forge, the workflows, what
   * was adopted and left behind, the commands that failed or did not run, and the next steps. Its paths
   * are already shown as the job shows them (the server shortens them). */
  function resultRows(card) {
    const forge = card.forge || {};
    const adopted = card.adopted || {};
    const workflows = card.workflows || [];
    const unverified = card.unverified || [];
    return {
      forge: ["forge", "forge", h("code", { class: "mono", text: forge.clause || forge.kind || "(forge none)" })],
      workflows: ["workflows", "workflows", workflows.length ? workflows.map((name) => h("span", { class: "badge", text: name })) : "none"],
      adopted: ["adopted", "adopted", `${(adopted.rules || []).length} rule file(s), ${(adopted.commands || []).length} command(s), ${(adopted.suite || []).length} suite workflow(s)`],
      leftBehind: ["left behind", "left-behind", (card.left_behind || []).length ? card.left_behind.join(", ") : "nothing"],
      commands: ["unverified commands", "unverified-commands", unverified.length
        ? h("ul", {}, unverified.map((u) => h("li", {}, h("span", { class: "mono", text: u.name }), ` ${u.result}`))) : "none"],
      next: ["next", "next", h("ol", { class: "next" }, (card.next || []).map((step) => h("li", { class: "mono", text: step })))],
    };
  }

  function ReposView(main, crumbs, route) {
    const filter = h("input", { type: "search", class: "repo-filter", placeholder: "filter repositories  /", "aria-label": "filter repositories" });
    const list = h("div", { class: "repo-list", role: "listbox", "aria-label": "repositories" });
    const panelTop = h("div", {});
    const panelRest = h("div", {});
    const voice = voiceSlot();     // between the repository's card and its al panel; kept across re-renders
    const panel = h("div", { class: "repo-panel" }, panelTop, voice.host, panelRest);
    const refresh = h("button", { type: "button", class: "toggle", "data-role": "refresh", text: "refresh", title: "rescan the workspace" });
    const guided = h("a", { class: "toggle", href: "#/generate", "data-role": "guided", text: "generate a layer…",
      title: "guided generation: repository, placement, options, review" });
    main.append(h("div", { class: "repos" }, h("div", { class: "repo-side" }, h("div", { class: "repo-tools" }, filter, refresh, guided), list), panel));
    const placed = {};   // "<repo>/<action>" → the placement picked in the al panel, kept while the panel is redrawn
    let selected = route.view === "repo" ? route.parts[1] || "" : "";
    let loaded = null;

    function setCrumbs() {
      const roots = (store.workspace.roots || []).join(", ");
      replace(crumbs, h("a", { href: "#/repos", text: "repos" }), roots ? h("span", { class: "dim", text: ` in ${roots}` }) : null,
        selected ? [" / ", h("span", { text: selected })] : null);
    }

    function renderList() {
      clear(list);
      const ws = store.workspace;
      if (!ws.enabled) {
        list.appendChild(h("div", { class: "empty", text: store.loaded ? "No workspace: start with --workspace DIR, or with --layer for a layer whose repository sits in a folder of repositories." : "connecting…" }));
        return;
      }
      const q = filter.value.trim().toLowerCase();
      const repos = ws.repos.filter((r) => !q || r.name.toLowerCase().includes(q) || r.state.includes(q));
      for (const repo of repos) {
        list.appendChild(h("a", { class: `repo-row${repo.key === selected ? " selected" : ""}`, href: `#/repo/${enc(repo.key)}`, role: "option",
          dataset: { repo: repo.key }, "aria-selected": repo.key === selected ? "true" : "false" },
          h("span", { class: "repo-name", text: repo.name }), stateBadge(repo.state),
          repo.running_job ? h("span", { class: "pill s-running", text: "running" }) : null,
          h("span", { class: "spacer" }),
          h("span", { class: "mono dim", text: repo.branch || "" }), repo.dirty ? h("span", { class: "dirty", title: "uncommitted changes", text: "●" }) : null,
          h("span", { class: "faint", text: fmt.ago(repo.last_activity) })));
      }
      if (!repos.length) list.appendChild(h("div", { class: "empty", text: q ? `no repository matches “${q}”` : "no git repositories in the workspace" }));
    }

    async function loadPanel() {
      if (!selected) {
        replace(panelTop, h("div", { class: "empty", text: store.workspace.enabled ? "Choose a repository." : "" }));
        clear(panelRest);
        voice.show(null);
        return;
      }
      let data;
      try { data = await api(`/api/repo?repo=${enc(selected)}`); } catch (_error) {
        replace(panelTop, h("div", { class: "empty", text: `No repository ${selected} in the workspace.` }));
        clear(panelRest);
        voice.show(null);
        return;
      }
      loaded = data;
      renderPanel(data);
    }

    function runAction(repo, action, button, picker, field) {
      return async () => {
        button.disabled = true;
        try {
          const body = { repo: repo.key, action: action.name };
          if (picker) body.placement = picker.value();
          const typed = field ? { request: field.value.trim() } : {};
          Object.assign(body, typed);
          const answer = await api.post("/api/action", body);
          if (answer.preview) confirmAction(repo, action, answer, (job) => go(`#/job/${enc(job)}`), typed);
          else go(`#/job/${enc(answer.job)}`);
        } catch (error) {
          const note = panel.querySelector(`[data-action="${action.name}"] .why`);
          if (note) { note.className = "why error"; note.textContent = error.message; }
        } finally { button.disabled = !action.available || (!!picker && !picker.value()) || (!!field && !field.value.trim()); }
      };
    }

    function renderPanel(data) {
      const repo = data.repo;
      const layer = repo.layer_key ? store.layer(repo.layer_key) : null;
      const actions = data.actions.map((action) => {
        const button = h("button", { type: "button", class: `btn${action.writes ? " writes" : ""}`, text: action.name, disabled: !action.available,
          title: action.available ? action.description : action.why });
        const commands = h("div", { class: "commands" });
        const show = (lines) => replace(commands, lines.map((line) => h("code", { class: "cmd", text: line })));
        let picker = null;
        if (action.placements) {   // create and adopt: beside or inside; the lines are those of the selected placement
          const key = `${repo.key}/${action.name}`;
          const of = (name) => action.placements.find((p) => p.name === name);
          picker = placementPicker(action.placements, placed[key] || "beside", (name) => { placed[key] = name; show(of(name).commands); });
          show((of(picker.value()) || action).commands);
          if (!picker.value()) button.disabled = true;
        } else show(action.commands);
        let field = null;
        if (action.param === "request") {   // improve: what to change, one line; the button waits for it
          field = h("input", { type: "text", class: "improve-request", "data-role": "improve-request", maxlength: 2000,
            placeholder: "what to change, in plain words", "aria-label": `${action.name}: what to change`, disabled: !action.available });
          button.disabled = true;
          field.addEventListener("input", () => { button.disabled = !action.available || !field.value.trim(); });
          field.addEventListener("keydown", (event) => { if (event.key === "Enter" && !button.disabled) button.click(); });
        }
        button.addEventListener("click", runAction(repo, action, button, picker, field));
        return h("div", { class: `action${action.available ? "" : " off"}`, dataset: { action: action.name } },
          h("div", { class: "action-head" }, button, h("span", { class: "dim", text: action.description }),
            action.writes ? h("span", { class: "badge warn", text: "writes · asks first" }) : null),
          picker ? picker.el : null,
          field,
          commands,
          h("div", { class: "why", text: action.available ? "" : action.why }));
      });
      voice.show(layer && layer.voice, layer && layer.key, repo.key, undefined, pageDescriptor);
      replace(panelTop,
        h("div", { class: "card" },
          h("div", { class: "card-head" }, h("h2", { text: repo.name }), stateBadge(repo.state), h("span", { class: "mono dim", text: repo.branch }),
            repo.dirty ? h("span", { class: "badge warn", text: "uncommitted changes" }) : null, h("span", { class: "spacer" }),
            h("span", { class: "dim mono", text: repo.dir })),
          repo.error ? h("div", { class: "why error", text: repo.error }) : null,
          repo.truncated ? h("div", { class: "faint", text: `classified from the first ${repo.files} tracked files` }) : null,
          repo.layer ? h("div", { class: "repo-layer" }, "layer: ", h("span", { class: "mono", text: repo.layer }),
            layer ? [" · ", h("a", { href: `#/layer/${enc(layer.key)}`, text: "workflows and runs" }), " ",
              h("span", { class: "piter" }, layer.adws.map((name) => h("span", { class: "badge", text: name })))]
              : h("span", { class: "faint", text: repo.layer_generated ? " (not watched yet)" : " (not generated yet: run gen)" })) : null));
      replace(panelRest,
        h("div", { class: "card al-panel" }, h("div", { class: "card-head" }, h("h3", { text: "al" }),
          h("span", { class: "dim", text: "each button runs exactly the command line shown under it" }),
          repo.state === "none" || repo.state === "setup" ? [h("span", { class: "spacer" }),
            h("a", { class: "toggle", href: `#/generate/${enc(repo.key)}`, "data-role": "guided-repo", text: "guided",
              title: "generate this repository's layer step by step" })] : null),
          data.al.found ? null : h("div", { class: "why", text: `The al tool was not found; the actions need it. Looked for: ${data.al.looked.join(", ")}` }),
          toolsTable(data.al.tools || []),
          (data.help || []).length ? h("ul", { class: "action-help", "data-role": "action-help" }, data.help.map((line) => h("li", { text: line }))) : null,
          actions),
        (data.snapshots || []).length ? snapshotsCard(repo, data.snapshots) : null,
        data.jobs.length ? h("div", { class: "card" }, h("div", { class: "card-head" }, h("h3", { text: "Jobs" })),
          h("div", { class: "job-list" }, data.jobs.map((job) => h("a", { class: "job-row", href: `#/job/${enc(job.id)}` },
            pill(job.status), h("span", { class: "mono", text: job.id }), h("span", { text: job.action + (job.preview ? " (dry run)" : "") }),
            h("span", { class: "faint", text: fmt.ago(job.created) }), jobProposal(job))))) : null,
        data.summary ? h("div", { class: "card" }, h("div", { class: "card-head" }, h("h3", { text: "Existing agent setup" })),
          h("div", { class: "md" }, renderMarkdown(data.summary))) : null);
    }

    /** The layer's snapshots (al snapshot), newest first, each with the command that restores it and a
     * button that previews that restore (POST /api/action restore, then the confirm dialog). */
    function snapshotsCard(repo, snapshots) {
      return h("div", { class: "card snapshots", "data-role": "snapshots" },
        h("div", { class: "card-head" }, h("h3", { text: "Snapshots" }),
          h("span", { class: "dim", text: "backups of the layer folder; a restore takes a snapshot of the current state first" })),
        h("table", { class: "snapshot-list" }, h("tbody", {}, snapshots.map((snap) => {
          const note = h("span", { class: "why" });
          const button = h("button", { type: "button", class: "btn writes", "data-role": "restore", text: "restore…",
            disabled: !store.actions.enabled });
          button.addEventListener("click", () => startRestore(repo, snap.id, button, note));
          return h("tr", { dataset: { snapshot: snap.id } },
            h("td", { class: "mono", text: snap.id }), h("td", { text: snap.kind }), h("td", { class: "faint", text: snap.created }),
            h("td", { text: snap.note }), h("td", {}, h("code", { class: "cmd", text: snap.restore })), h("td", {}, button, " ", note));
        }))));
    }

    /** What al doctor sees on this machine: each tool, where it was found (or why not), its version. */
    function toolsTable(tools) {
      if (!tools.length) return null;
      return h("table", { class: "tools" },
        h("thead", {}, h("tr", {}, ["tool", "found where", "version"].map((text) => h("th", { text })))),
        h("tbody", {}, tools.map((tool) => h("tr", { class: tool.found ? "" : "missing", dataset: { tool: tool.tool } },
          h("td", { class: "mono", text: tool.tool }),
          h("td", {}, tool.found ? [h("span", { class: "mono", text: tool.path }), " ", h("span", { class: "faint", text: `(${tool.source})` })]
            : h("div", { class: "why", text: tool.sentence })),
          h("td", { class: "dim", text: tool.version || "" })))));
    }

    filter.addEventListener("input", renderList);
    refresh.addEventListener("click", async () => {
      refresh.disabled = true;
      try { store.workspace = await api("/api/workspace?refresh=1"); renderList(); loadPanel(); } finally { refresh.disabled = false; }
    });
    const reload = throttle(() => { if (selected) loadPanel(); }, 1000);
    const off = store.on((kind, data) => {
      if (kind === "snapshot" || kind === "workspace") { renderList(); setCrumbs(); reload(); }
      if (kind === "job" && data && data.repo === selected) reload();
      if (kind === "layers" && loaded) renderPanel(loaded);
    });
    setCrumbs();
    renderList();
    loadPanel();
    return {
      destroy() { off(); voice.destroy(); },
      searchInput: filter,
      accepts: (r) => r.view === "repos" || r.view === "repo",
      route(r) {
        selected = r.view === "repo" ? r.parts[1] || "" : "";
        setCrumbs();
        renderList();
        loadPanel();
      },
      back() { if (selected) go("#/repos"); },
    };
  }

  /** Guided layer generation (#/generate[/<repo>]): four steps — the repository, the placement, the
   * options (the detected choices, each explained), a review — and Start. It sends what the create and
   * adopt buttons send: the POST /api/action preview (when the options step opens) and its confirmation
   * (Start); nothing else is written or run. Going back keeps the answers; another repository, action or
   * placement asks for a new preview. */
  function GenerateView(main, crumbs, route) {
    const STEPS = [["repo", "Repository"], ["placement", "Placement"], ["options", "Options"], ["review", "Review"]];
    const state = { step: "repo", repo: route.parts[1] || "", adopt: true, placement: "", detail: null,
      preview: null, previewKey: "", form: null, diff: "", detecting: "", error: null, network: false };
    let serial = 0;        // the latest preview asked for: an older answer is dropped
    let loading = 0;       // the latest GET /api/repo of the placement step
    let pending = null;    // the preview job still running (one job per repository at a time)
    let listed = "";       // what the repository step last showed, so a store event redraws it only when it changed
    const stepsRow = h("ol", { class: "wizard-steps", "aria-label": "steps" });
    const body = h("div", { class: "wizard-body" });
    const nav = h("div", { class: "actions-row wizard-nav" });
    main.append(h("div", { class: "card wizard" },
      h("div", { class: "card-head" }, h("h2", { text: "Generate a layer" }),
        h("span", { class: "dim", text: "four steps; nothing is written before Start" })),
      stepsRow, body, nav));

    const entry = () => (store.workspace.repos || []).find((r) => r.key === state.repo) || null;
    const actionName = () => { const repo = entry(); return repo && repo.state === "setup" && state.adopt ? "adopt" : "create"; };
    const previewKey = () => `${state.repo}/${actionName()}/${state.placement}`;
    const actionView = () => (state.detail ? state.detail.actions.find((a) => a.name === actionName()) : null);
    const offReason = () => (!store.loaded ? "" : !store.actions.enabled ? store.actions.why || "actions are off"
      : !store.workspace.enabled ? "no workspace: start the dashboard with --workspace DIR" : "");

    function goTo(step) { state.step = step; render(); }

    function button(role, text, onclick, opts = {}) {
      return h("button", { type: "button", class: `btn${opts.primary ? " primary" : ""}`, "data-role": role, text, disabled: !!opts.disabled, onclick });
    }

    function setNav(...buttons) { replace(nav, buttons); }

    function panel(name, title, hint, ...children) {
      replace(body, h("div", { class: "wizard-panel", dataset: { step: name } },
        h("h3", { text: title }), hint ? h("div", { class: "dim", text: hint }) : null, children));
    }

    function render() {
      replace(crumbs, h("a", { href: "#/repos", text: "repos" }), " / ", h("span", { text: "generate a layer" }),
        state.repo ? [" / ", h("span", { text: state.repo })] : null);
      const at = STEPS.findIndex(([name]) => name === state.step);
      replace(stepsRow, STEPS.map(([name, label], index) => h("li", { class: index < at ? "done" : index === at ? "current" : "",
        dataset: { crumb: name }, "aria-current": index === at ? "step" : null },
        h("span", { class: "num", text: String(index + 1) }), ` ${label}`)));
      ({ repo: renderRepo, placement: renderPlacement, options: renderOptions, review: renderReview })[state.step]();
    }

    // ---- 1: the repository (and, for one with an agent setup, whether to adopt it)
    function repoSignature() {
      return JSON.stringify([store.loaded, offReason(), (store.workspace.repos || []).map((r) => [r.key, r.state])]);
    }

    function renderRepo() {
      listed = repoSignature();
      if (!store.loaded) {
        panel("repo", "Which repository?", "", h("div", { class: "empty", text: "connecting…" }));
        setNav();
        return;
      }
      const why = offReason();
      if (why) {
        panel("repo", "Which repository?", "", h("div", { class: "why", text: why }));
        setNav();
        return;
      }
      const usable = () => { const repo = entry(); return !!repo && repo.state !== "layer"; };
      const next = button("next", "Next", () => goTo("placement"), { primary: true, disabled: !usable() });
      const adoptSlot = h("div", { class: "wizard-adopt" });
      const showAdopt = () => {
        const repo = entry();
        if (!repo || repo.state === "layer") { clear(adoptSlot); return; }
        if (repo.state !== "setup") {
          replace(adoptSlot, h("div", { class: "dim", text: "No agent setup was found in it: a new layer is created." }));
          return;
        }
        const box = h("input", { type: "checkbox", "data-role": "adopt", checked: state.adopt });
        box.addEventListener("change", () => { state.adopt = box.checked; });
        replace(adoptSlot, h("label", {}, box, " adopt the existing agent setup (rules, prompts, workflows)"),
          h("div", { class: "dim", text: "Unchecked, a new layer is created and the existing setup is left as it is." }));
      };
      const repos = store.workspace.repos || [];
      const rows = repos.map((repo) => {
        const has = repo.state === "layer";
        const radio = h("input", { type: "radio", name: "wizard-repo", value: repo.key, checked: repo.key === state.repo && !has, disabled: has });
        radio.addEventListener("change", () => {
          if (!radio.checked) return;
          state.repo = repo.key;
          state.network = false;
          history.replaceState(null, "", `#/generate/${enc(repo.key)}`);   // the address keeps the repository
          replace(crumbs, h("a", { href: "#/repos", text: "repos" }), " / ", h("span", { text: "generate a layer" }), " / ", h("span", { text: repo.key }));
          showAdopt();
          next.disabled = !usable();
        });
        return h("label", { class: `wizard-repo${has ? " off" : ""}`, dataset: { repo: repo.key } }, radio,
          h("span", { class: "repo-name", text: repo.name }), stateBadge(repo.state), h("span", { class: "mono dim", text: repo.dir }),
          has ? h("span", { class: "faint", text: "already has a layer" }) : null);
      });
      panel("repo", "Which repository?", "A layer is generated for one repository of the workspace.",
        rows.length ? h("div", { class: "wizard-repos", role: "radiogroup", "aria-label": "repositories" }, rows)
          : h("div", { class: "empty", text: "no git repositories in the workspace" }),
        adoptSlot);
      showAdopt();
      setNav(next);
    }

    // ---- 2: beside or inside, with the resulting path and its checks
    async function renderPlacement() {
      const next = button("next", "Next", () => goTo("options"), { primary: true, disabled: true });
      setNav(button("back", "Back", () => goTo("repo")), next);
      panel("placement", "Where does the layer go?", "", h("div", { class: "empty", text: "checking the paths…" }));
      loading += 1;
      const mine = loading;
      let data = null, failure = "";
      try { data = await api(`/api/repo?repo=${enc(state.repo)}`); } catch (error) { failure = `No repository ${state.repo} in the workspace.`; }
      if (mine !== loading || state.step !== "placement") return;
      state.detail = data;
      const view = actionView();
      if (!view || !view.placements || !view.available) {
        panel("placement", "Where does the layer go?", "",
          h("div", { class: "why", text: failure || (view && view.why) || `${actionName()} is not available for ${state.repo}` }));
        return;
      }
      const commands = h("div", { class: "commands" });
      const show = (name) => {
        const placed = view.placements.find((p) => p.name === name);
        replace(commands, (placed ? placed.commands : []).map((line) => h("code", { class: "cmd", text: line })));
      };
      const picker = placementPicker(view.placements, state.placement || "beside", (name) => {
        state.placement = name;
        show(name);
        next.disabled = false;
      });
      state.placement = picker.value();
      show(state.placement);
      next.disabled = !state.placement;
      panel("placement", "Where does the layer go?", `${actionName()} · ${state.repo}: the path of each placement, checked now; the server checks it again at the start.`,
        picker.el, h("h4", { text: "It would run" }), commands);
    }

    // ---- 3: the detected choices (and, for adopt, the dry run's diff)
    function renderOptions() {
      const key = previewKey();
      const next = button("next", "Next", () => goTo("review"), { primary: true, disabled: true });
      setNav(button("back", "Back", () => goTo("placement")), next);
      const again = () => button("detect-again", "detect again", () => { state.error = null; requestPreview(); });
      if (state.error && state.error.key === key) {
        panel("options", "Options", "", h("div", { class: "why error", "data-role": "preview-status" }, state.error.text,
          state.error.job ? [" ", h("a", { href: `#/job/${enc(state.error.job)}`, text: `job ${state.error.job}` })] : null), again());
        return;
      }
      if (state.preview && state.previewKey === key && state.form) {
        panel("options", "Options", "What al author will declare, each with the fact that supports it. Change any; unchanged ones keep the detected value.",
          state.form.el,
          h("label", { class: "wizard-network" },
            h("input", { type: "checkbox", "data-role": "network", checked: state.network, onchange: (event) => { state.network = event.target.checked; } }),
            " Allow network for build and test (downloads dependencies)"),
          h("div", { class: "dim", "data-role": "network-note", text: "Lets scout run the detected build and test commands that download packages or dependencies; same safety rules as al scout --network (once, in a throwaway worktree, with a time limit). Off: they are skipped and stay UNVERIFIED." }),
          state.diff ? [h("h4", { text: "What the dry run would write" }), h("div", { class: "preview-diff" }, renderDiff(state.diff))] : null);
        next.disabled = false;
        return;
      }
      panel("options", "Options", "", h("div", { class: "dim", "data-role": "preview-status",
        text: actionName() === "adopt" ? "running the dry run and detecting choices…" : "detecting choices…" }));
      if (state.detecting !== key) requestPreview();
    }

    async function requestPreview() {
      const key = previewKey();
      const request = { repo: state.repo, action: actionName(), placement: state.placement };
      serial += 1;
      const mine = serial;
      Object.assign(state, { preview: null, previewKey: key, form: null, diff: "", detecting: key, error: null });
      if (state.step === "options") renderOptions();
      const fail = (text, job) => { state.error = { key, text, job: job || "" }; };
      try {
        if (pending) { try { await pending; } catch (_error) { /* that preview's own answer reported it */ } }
        if (mine !== serial) return;
        const preview = await api.post("/api/action", request);
        let job = null;
        if (preview.job) {
          pending = waitForJob(preview.job, (j) => j.status !== "running");
          job = await pending;
          pending = null;
        }
        if (mine !== serial) return;
        if (job && job.status !== "passed") {
          fail(`the preview ${job.status} (exit ${job.exit}); see`, job.id);
        } else {
          const names = job ? job.steps.map((step) => step.name) : [];
          let diff = "", choices = {};
          if (names.includes("adopt-dry-run")) diff = (await api(`/api/job/doc?id=${enc(job.id)}&name=preview.diff.txt`)).text;
          if (names.includes("choices")) choices = JSON.parse((await api(`/api/job/doc?id=${enc(job.id)}&name=choices.json`)).text);
          if (mine !== serial) return;
          Object.assign(state, { preview, form: choicesForm(choices), diff });
        }
      } catch (error) {
        if (mine !== serial) return;
        fail(error.message);
      }
      state.detecting = "";
      if (state.step === "options" && previewKey() === key) renderOptions();
    }

    // ---- 4: the summary, then Start (the confirmation of the preview)
    function renderReview() {
      const preview = state.preview;
      if (!preview || state.previewKey !== previewKey() || !state.form) { goTo("options"); return; }
      const repo = entry();
      const view = actionView();
      const status = h("div", { class: "dim", "data-role": "start-status" });
      const againSlot = h("span", {});
      const row = (name, label, ...value) => h("tr", { dataset: { row: name } }, h("th", { text: label }), h("td", {}, value));
      const placed = preview.placement || { name: state.placement, path: "" };
      const start = button("start", "Start", async () => {
        start.disabled = true;
        try {
          const request = { repo: state.repo, action: actionName(), placement: state.placement, confirm: preview.nonce };
          const changed = state.form.changed();
          if (Object.keys(changed).length) request.choices = changed;
          if (state.network) request.network = true;
          const answer = await api.post("/api/action", request);
          go(`#/job/${enc(answer.job)}`);
        } catch (error) {   // the confirmation is spent: only a new preview can start it
          status.className = "why error";
          status.textContent = error.message;
          replace(againSlot, button("detect-again", "detect again", () => { state.preview = null; state.error = null; goTo("options"); }));
        }
      }, { primary: true });
      panel("review", "Review", "Nothing has been written yet. Start runs the command lines below, in order; the first that fails stops the job.",
        h("table", { class: "wizard-summary" }, h("tbody", {},
          row("repository", "repository", repo ? repo.name : state.repo),
          row("action", "action", h("strong", { text: actionName() }), view ? h("span", { class: "dim", text: ` — ${view.description}` }) : null),
          row("placement", "placement", h("strong", { text: PLACEMENT_LABEL[placed.name] || placed.name }), " → ", h("span", { class: "mono", text: placed.path })),
          state.form.rows().map((choice) => row(`choice-${choice.key}`, choice.key === "repo" ? "forge repository" : CHOICE_LABEL[choice.key] || choice.key,
            h("span", { class: "mono", text: choice.value || "—" }),
            choice.changed ? [" ", h("span", { class: "badge warn changed-mark", text: "changed" })] : null)),
          row("network", "network", state.network ? "allowed for build and test (scout runs with --network)" : "off"))),
        h("h4", { text: "It runs" }), h("div", { class: "commands" }, preview.commands.map((line) => h("code", { class: "cmd", text: line }))),
        h("h4", { text: "It writes" }), h("ul", { class: "writes" }, (preview.writes.length ? preview.writes : ["nothing outside the jobs directory"]).map((path) => h("li", { class: "mono", text: path }))),
        status);
      setNav(button("back", "Back", () => goTo("options")), start, againSlot);
    }

    const off = store.on((kind) => {
      if ((kind === "snapshot" || kind === "workspace") && state.step === "repo" && repoSignature() !== listed) render();
    });
    render();
    return {
      destroy() { off(); serial += 1; loading += 1; },
      accepts: (r) => r.view === "generate",
      route(r) {
        const key = r.parts[1] || "";
        if (key !== state.repo) { state.repo = key; state.step = "repo"; state.network = false; }
        render();
      },
      back() {
        const at = STEPS.findIndex(([name]) => name === state.step);
        if (at > 0) goTo(STEPS[at - 1][0]); else go("#/repos");
      },
    };
  }

  /** A workspace action's job, in the order a person reads it: the header (status, duration, how many
   * items need a person), the outcome once it ended (what was created, with a passed create's or adopt's
   * result card inside it, or which step failed, why, and "Retry from STEP"), the steps row (what the
   * running step is doing right now), the selected step's activity (an agent step's condensed journal, the
   * last agent step by default; a plain step's log), the author's Decisions and Left out,
   * the changed files and documents, and last the full output (collapsed; open for a job from before
   * the steps/ files existed). */
  function JobView(main, crumbs, route) {
    const id = route.parts[1] || "";
    let chosen = route.params.step || "";   // the step a person picked (kept in the route as ?step=)
    let current = null;                      // the job as last loaded
    let view = null, viewKey = "";           // the selected step's ActivityView or TextWindow
    let log = null;                          // the full output's LogView, made when it is first opened
    let outputSet = false;
    let shownDoc = "";
    const fileUrl = (name) => `/api/job/file?id=${enc(id)}&name=${enc(name)}`;
    const head = h("div", { class: "job-head" });
    const outcome = h("div", { class: "job-outcome-slot" });
    // the row is made once and only its chips are redrawn: a reader that holds the row keeps a node on the page
    const stepRow = h("div", { class: "job-steprow", "data-role": "steps" });
    const steps = h("div", { class: "card job-steps" });
    const activityHead = h("div", { class: "card-head" });
    const activityBody = h("div", { class: "activity-slot" });
    const activityCard = h("div", { class: "card job-activity" }, activityHead, activityBody);
    const reports = h("div", { class: "job-reports" });
    const changed = h("div", { class: "card job-changed" });
    const docs = h("div", { class: "card job-docs" });
    const docView = h("div", { class: "doc-view-slot" });
    const outputBody = h("div", { class: "job-output-body" });
    const output = h("details", { class: "card job-output", "data-role": "full-output" },
      h("summary", {}, h("h3", { text: "Full output" }), h("span", { class: "dim", text: "every step, as it ran (an agent step condensed)" })), outputBody);
    output.addEventListener("toggle", () => { if (output.open && !log) log = new LogView(outputBody, { job: id, running: true, label: "job output" }); });
    main.append(head, outcome, steps, activityCard, reports, changed, docs, docView, output);

    /** The step whose activity shows: the one picked, else the running one, else the failed one, else the last
     * agent step (author rather than scout), else the last step with activity. */
    function selected(job) {
      if (chosen && job.steps.some((s) => s.name === chosen)) return chosen;
      const failed = job.outcome && job.outcome.step;
      const pick = job.steps.find((s) => s.status === "running") || job.steps.find((s) => failed && s.name === failed && s.activity)
        || [...job.steps].reverse().find((s) => s.stream === "agent" && s.activity) || [...job.steps].reverse().find((s) => s.activity);
      return pick ? pick.name : "";
    }

    function choose(name) {
      chosen = name;
      go(routeHash(["job", id], { step: name }), true);
    }

    function render(job) {
      current = job;
      replace(crumbs, h("a", { href: "#/repos", text: "repos" }), " / ", h("a", { href: `#/repo/${enc(job.repo)}`, text: job.repo_name || job.repo }),
        " / ", h("span", { text: `job ${job.id}` }));
      const duration = job.started ? (job.ended || now()) - job.started : null;
      replace(head, h("div", { class: "run-head" }, h("div", {},
        h("div", { class: "line1" }, h("h1", { text: `${job.action}${job.preview ? " (dry run)" : ""} · ${job.repo_name}` }), pill(job.status),
          job.exit !== null && job.exit !== undefined ? h("span", { class: "badge", text: `exit ${job.exit}` }) : null,
          job.needs_person > 0 ? h("span", { class: "badge warn", "data-role": "needs-person", title: "items of the author's report left for a person (Left out and why)",
            text: `needs a person: ${job.needs_person}` }) : null),
        h("div", { class: "dim" }, h("span", { class: "mono", text: job.repo_dir }), job.layer ? [" · layer ", h("span", { class: "mono", text: job.layer })] : null,
          job.placement ? [" · ", h("span", { "data-role": "placement", text: `placement: ${PLACEMENT_LABEL[job.placement] || job.placement}` })] : null,
          job.network ? [" · ", h("span", { "data-role": "network", text: "network: allowed for build and test" })] : null,
          ` · started ${fmt.time(job.started || job.created)} · `,
          job.status === "running" && job.started ? h("span", { dataset: { since: job.started }, text: fmt.dur(duration) }) : fmt.dur(duration),
          job.output_bytes ? [" · ", h("a", { href: fileUrl("output.log"), download: true, "data-role": "download-output", text: "Download full output" })] : null),
        job.reason ? h("div", { class: `why${job.outcome ? " brief" : ""}`, text: job.reason }) : null)));
      replace(outcome, outcomeCard(job));
      const sel = selected(job);
      replace(stepRow, job.steps.map((step) => stepChip(step, step.name === sel)));
      if (!stepRow.isConnected) replace(steps, h("div", { class: "card-head" }, h("h3", { text: "Steps" }), h("span", { class: "dim", text: "run in order; the first that fails stops the job" })), stepRow);
      renderActivity(job, sel);
      const report = job.report || { decisions: [], left_out: [] };
      // a layer inside the repository changes the repository on purpose: say what to do with it, not a warning
      const insideOnly = job.placement === "inside" && job.repo_unchanged === false && job.repo_changes.length > 0
        && job.repo_changes.every((line) => String(line).slice(3).startsWith("agentic/"));
      replace(reports, report.decisions.length ? reportCard("Decisions", "decisions", report.decisions) : null,
        report.left_out.length ? reportCard("Left out and why", "left-out", report.left_out) : null);
      replace(changed, h("div", { class: "card-head" }, h("h3", { text: "Changed files" })),
        job.status === "running" ? h("div", { class: "faint", text: "listed when the job ends" })
          : [job.changed.length ? h("ul", { class: "changed" }, job.changed.map((c) => h("li", {}, h("span", { class: `badge change-${c.change}`, text: c.change }), " ",
            h("span", { class: "mono", text: c.path })))) : h("div", { class: "faint", text: "no file of the layer changed" }),
          h("div", { class: job.repo_unchanged === false && !insideOnly ? "why" : "faint", "data-role": "repo-changes",
            text: insideOnly ? `the layer was written inside the repository: ${job.repo_changes.length} path(s); commit agentic/ with the code`
              : job.repo_unchanged === false ? `the repository's working tree changed: ${job.repo_changes.join(", ")}` : "the repository itself is unchanged" })]);
      replace(docs, h("div", { class: "card-head" }, h("h3", { text: "Documents" })),
        (job.docs || []).length ? h("table", { class: "docs" }, h("tbody", {}, job.docs.map((doc) => h("tr", { dataset: { doc: doc.name } },
          h("td", {}, h("span", { class: "doc-name", text: doc.name })), h("td", { class: "num", text: fmt.bytes(doc.bytes) }),
          h("td", { class: "actions" }, h("button", { type: "button", class: "toggle", "data-role": "view", text: "View", onclick: () => showDoc(doc.name) }))))))
          : h("div", { class: "faint", text: "none" }));
      if (!outputSet) {   // a job from before the steps/ files: its combined log is all there is, open
        outputSet = true;
        if (!job.has_steps_dir) output.open = true;
      }
      if (shownDoc) showDoc(shownDoc);
    }

    function outcomeCard(job) {
      const o = job.outcome;
      if (!o) return null;
      if (o.status === "passed") {
        const c = o.created || {};
        const counts = [c.added ? `${c.added} added` : "", c.modified ? `${c.modified} changed` : "", c.removed ? `${c.removed} removed` : ""].filter(Boolean).join(", ");
        const made = job.action === "create" || job.action === "adopt";
        const card = o.card ? resultRows(o.card) : null;
        const rows = [
          c.layer ? [made ? "created" : "layer", "created", [h("span", { class: "mono", text: c.layer }), counts ? h("span", { class: "dim", text: ` · ${counts}` }) : null]] : null,
          card ? card.forge : null,
          card ? card.workflows : null,
          card ? card.adopted : o.adopted ? ["adopted", "adopted", `${o.adopted} file${o.adopted === 1 ? "" : "s"} under adopted/`] : null,
          card ? card.leftBehind : null,
          job.report ? ["unverified", "unverified", o.unverified.length
            ? h("ul", { class: "plain-list" }, o.unverified.map((item) => h("li", {}, inlineMarkdown(item)))) : h("span", { class: "faint", text: "nothing" })] : null,
          card ? card.commands : null,
          card ? card.next : o.next ? ["next", "next", inlineMarkdown(o.next)] : null,
        ].filter(Boolean);
        // with a result card, its rows (.result-card .card-row); else the plain key/value list
        const body = card
          ? rows.map(([label, role, value]) => h("div", { class: "card-row", "data-role": role },
            h("span", { class: "card-key", text: label }), h("span", { class: "card-value" }, value)))
          : h("dl", { class: "kv" }, rows.map(([label, role, value]) => [h("dt", { text: label }), h("dd", { "data-role": role }, value)]));
        return h("div", { class: `card job-outcome${card ? " result-card" : ""} s-passed`, "data-role": "outcome" },
          h("div", { class: "outcome-title" }, pill("passed"), h("span", { text: made ? " the layer is written" : " done" })), body,
          o.diff ? definitionDiff(o.diff) : null);
      }
      return h("div", { class: `card job-outcome s-${o.status}`, "data-role": "outcome" },
        h("div", { class: "outcome-title" }, pill(o.status), h("span", { text: " at step " }), h("strong", { class: "mono", "data-role": "outcome-step", text: o.step || "?" })),
        h("div", { class: "outcome-reason", "data-role": "reason", text: o.reason }),
        h("div", { class: "outcome-actions" },
          job.retry_from && store.actions.enabled ? h("div", { class: "job-retry" }, retryButton(job)) : null,
          jobProposal(job),
          o.log ? h("a", { class: "btn", href: fileUrl(`steps/${o.log}`), download: true, "data-role": "download-log", text: "Download log" }) : null),
        o.lines.length ? h("pre", { class: "outcome-lines", "data-role": "lines", text: o.lines.join("\n") }) : null,
        o.definition_aside ? h("div", { class: "dim", "data-role": "definition-aside",
          text: "the old definition is kept beside it as agentic.rkt.before-…" }) : null,
        o.restore ? restoreOffer(job, o.restore) : null);
    }

    /** A failed regen or reauthor: the snapshot its first step took, and a button that previews its restore. */
    function restoreOffer(job, offer) {
      const note = h("span", { class: "why" });
      const button = h("button", { type: "button", class: "btn writes", "data-role": "restore-snapshot", text: `restore ${offer.snapshot}…`,
        disabled: !store.actions.enabled });
      button.addEventListener("click", () => startRestore({ key: job.repo, name: job.repo_name }, offer.snapshot, button, note));
      return h("div", { class: "restore-offer", "data-role": "restore-offer" },
        h("div", { text: `the snapshot ${offer.snapshot} taken before this job can bring the layer back` }),
        h("code", { class: "cmd", text: offer.command }), h("div", { class: "outcome-actions" }, button, " ", note));
    }

    /** A passed reauthor: the diff of the old definition against the new one (its doc definition.diff.txt). */
    let diffText = null;
    function definitionDiff(name) {
      const slot = h("div", { class: "preview-diff", "data-role": "definition-diff" });
      const fill = () => replace(slot, renderDiff(diffText));
      if (diffText !== null) fill();
      else api(`/api/job/doc?id=${enc(id)}&name=${enc(name)}`).then((doc) => { diffText = doc.text; fill(); })
        .catch((error) => replace(slot, h("div", { class: "why error", text: error.message })));
      return h("div", { class: "definition-diff" }, h("h4", { text: "What changed in agentic.rkt" }), slot);
    }

    function stepChip(step, isSelected) {
      const chip = h("div", { class: `job-step step-chip s-${step.status}${isSelected ? " selected" : ""}`, role: "button", tabindex: 0,
        "aria-pressed": isSelected ? "true" : "false", dataset: { step: step.name } },
        h("div", { class: "chip-top" }, pill(step.status), h("span", { class: "step-name", text: step.name }), h("span", { class: "spacer" }),
          h("span", { class: "num dim", text: step.exit !== null && step.exit !== undefined ? `exit ${step.exit}` : "" }),
          h("span", { class: "num dim", text: step.started ? fmt.dur((step.ended || now()) - step.started) : "" })),
        h("code", { class: "cmd", text: step.display }),
        step.doing ? h("div", { class: "doing", "data-role": "doing", text: step.doing }) : null,
        step.reason ? h("div", { class: "why", text: step.reason }) : null);
      chip.addEventListener("click", () => choose(step.name));
      chip.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); choose(step.name); } });
      return chip;
    }

    function renderActivity(job, name) {
      const step = job.steps.find((s) => s.name === name);
      activityCard.hidden = !job.has_steps_dir;
      if (!job.has_steps_dir || !step) {
        if (view) view.destroy();
        view = null;
        viewKey = "";
        clear(activityBody);
        return;
      }
      const file = `steps/${step.name}.log`;
      replace(activityHead, h("h3", { text: `Activity · ${step.name}` }), step.doing ? h("span", { class: "dim doing", text: step.doing }) : null,
        h("span", { class: "spacer" }),
        h("span", { class: "downloads" },
          step.raw ? h("a", { href: fileUrl(file), download: true, "data-role": "raw", title: "the agent's whole event stream", text: `raw events (${fmt.bytes(step.log_bytes)})` })
            : step.activity ? h("a", { href: fileUrl(file), download: true, "data-role": "log", text: `log (${fmt.bytes(step.log_bytes)})` }) : null,
          step.journal ? h("a", { href: fileUrl(`steps/${step.name}.journal.jsonl`), download: true, "data-role": "journal", text: "journal" }) : null));
      const key = `${step.name}:${step.activity}`;
      if (key !== viewKey) {
        if (view) view.destroy();
        clear(activityBody);
        viewKey = key;
        const opts = { job: id, step: step.name, running: step.status === "running" };
        view = step.activity === "journal" ? new ActivityView(activityBody, opts) : step.activity === "log" ? new TextWindow(activityBody, opts) : null;
        if (!view) activityBody.appendChild(h("div", { class: "faint", text: step.status === "pending" ? "not started yet"
          : step.status === "skipped" ? "skipped: an earlier step did not pass" : "no output was recorded" }));
      } else if (view) view.refresh();
    }

    function reportCard(title, role, items) {
      return h("div", { class: "card job-report", "data-role": role },
        h("div", { class: "card-head" }, h("h3", { text: title }), h("span", { class: "badge", text: String(items.length) })),
        h("ul", { class: "md report-items" }, items.map((item) => h("li", {}, renderMarkdown(item)))));
    }

    /** "Retry from STEP": the steps that did not pass run again (a retried author accepts the agentic.rkt
     * the earlier attempt left, when it compiles); the passed ones and the output stay. */
    function retryButton(job) {
      const from = job.retry_from;
      const names = job.steps.map((step) => step.name);
      const again = names.slice(names.indexOf(from));
      const note = h("span", { class: "dim" });
      const button = h("button", { type: "button", class: "btn writes", "data-role": "retry", text: `Retry from ${from}` });
      button.addEventListener("click", async () => {
        if (!window.confirm(`Run ${again.join(", ")} again for ${job.repo_name}? The steps that passed are kept.`)) return;
        button.disabled = true;
        try {
          await api.post("/api/job/retry", { job: job.id, from });
          await load();
        } catch (error) {
          note.className = "why error";
          note.textContent = error.message;
          button.disabled = false;
        }
      });
      return [button, " ", note];
    }

    async function showDoc(name) {
      shownDoc = name;
      try {
        const data = await api(`/api/job/doc?id=${enc(id)}&name=${enc(name)}`);
        replace(docView, h("div", { class: "card doc-view" }, h("div", { class: "card-head" }, h("h2", { text: name }),
          h("span", { class: "dim num", text: fmt.bytes(data.bytes) }), h("span", { class: "spacer" }),
          h("button", { type: "button", class: "toggle", text: "close", onclick: () => { shownDoc = ""; clear(docView); } })), jobDocument(name, data)));
      } catch (error) { replace(docView, h("div", { class: "empty", text: `Could not load ${name}: ${error.message}` })); }
    }

    async function load() {
      try { render(await api(`/api/job?id=${enc(id)}`)); } catch (_error) {
        replace(head, h("div", { class: "empty", text: `No such job: ${id}` }));
      }
      main.dataset.rendered = String(Number(main.dataset.rendered || 0) + 1);
    }
    const reload = throttle(load, 500);
    const off = store.on((kind, data) => { if (kind === "job" && data && data.id === id) reload(); if (kind === "snapshot") reload(); });
    load();
    return {
      destroy() { off(); if (view) view.destroy(); if (log) log.destroy(); },
      accepts: (r) => r.view === "job" && r.parts[1] === id,
      route(r) { chosen = r.params.step || ""; if (current) render(current); },
      get searchInput() { return view && view.search; },
      toggleFollow: () => { if (log) log.toggleFollow(); },
      back: () => history.back(),
    };
  }

  // =========================================================================== keyboard
  function help() {
    const overlay = document.getElementById("overlay");
    const keys = [["1 · 2 · 3 · 4", "Now · Runs · Layers · Repos"], ["j / k", "next / previous run, step or transcript event"], ["Enter", "open the selection / expand an event"],
      ["/", "search (runs or transcript)"], ["f", "follow the running step's transcript or log"], ["Esc", "back / close"], ["?", "this help"],
      ["v", "voice helper: open or close it from any page"], ["Space", "voice helper: hold to talk (focus in its panel)"], ["Esc", "voice helper: stop speaking"], ["M", "voice helper: close the microphone"]];
    replace(overlay, h("div", { class: "panel", onclick: (e) => e.stopPropagation() }, h("h3", { text: "Keyboard" }),
      h("div", { class: "shortcuts" }, keys.map(([k, v]) => [h("span", {}, h("kbd", { text: k })), h("span", { text: v })])),
      h("p", { class: "dim", text: "Every view is a link: copy the address bar to share a run, a step or a filtered transcript." })));
    overlay.hidden = false;
    overlay.onclick = () => { overlay.hidden = true; };
  }

  document.addEventListener("keydown", (event) => {
    const overlay = document.getElementById("overlay");
    const typing = /^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement && document.activeElement.tagName);
    if (event.key === "Escape") {
      if (!overlay.hidden) { overlay.hidden = true; clear(overlay); return; }
      if (voiceDock.isOpen() && voiceDock.el.contains(document.activeElement)) {   // Escape in the dock: leave the field, then close
        if (typing) voiceDock.el.focus(); else voiceDock.close();
        return;
      }
      if (typing) { document.activeElement.blur(); return; }
      if (current && current.back) current.back();
      return;
    }
    if (typing || event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.key === "/") { const input = current && current.searchInput; if (input) { event.preventDefault(); input.focus(); input.select && input.select(); } return; }
    if (event.key === "1") return go("#/now");
    if (event.key === "2") return go("#/runs");
    if (event.key === "3") return go("#/layers");
    if (event.key === "4") return go("#/repos");
    if (event.key === "?") return help();
    if (event.key === "v" && !voiceDock.button.hidden) return voiceDock.toggle();
    if (event.key === "j" && current && current.move) { event.preventDefault(); return current.move(1); }
    if (event.key === "k" && current && current.move) { event.preventDefault(); return current.move(-1); }
    if (event.key === "Enter" && current && current.open && !(document.activeElement && document.activeElement.closest && document.activeElement.closest(".g-node"))) { return current.open(); }
    if (event.key === "f" && current && current.toggleFollow) return current.toggleFollow();
  });

  // =========================================================================== boot
  setInterval(() => {
    const t = now();
    for (const el of document.querySelectorAll("[data-since]")) {
      const since = parseFloat(el.dataset.since);
      if (since) el.textContent = fmt.dur(t - since);
    }
  }, 1000);
  document.getElementById("help-button").addEventListener("click", help);
  session.init();
  window.addEventListener("hashchange", router);
  if (!location.hash) history.replaceState(null, "", "#/now");
  voiceDock.button.addEventListener("click", voiceDock.toggle);
  store.on((kind) => { if (kind === "snapshot" || kind === "layers") voiceDock.sync(); });
  voiceDock.sync();
  live.connect();
  router();
})();
