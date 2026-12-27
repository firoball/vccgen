"use strict";

const token = document.querySelector('meta[name="token"]').content;
const $ = (id) => document.getElementById(id);
const TABS = [["grammar", "Grammar text"], ["tokens", "Tokens"], ["rules", "Rules"],
              ["check", "Check"], ["tester", "Regex tester"]];

let data = null;
let tab = "grammar";
let selected = { rules: null, tokens: null };
const open = new Set();
const drafts = new Map();          // unsaved editor content by key
const tester = { text: "", ignoreCase: false, result: null, token: "", pattern: "" };
let conflictReport = null;

const id = (rule) => JSON.stringify([rule.lhs, rule.symbols]);
const text = (rule) => rule.lhs + " \u2192 " + (rule.written || rule.symbols).join(" ") + (rule.symbols.length ? "" : "EPSILON");

function h(tag, attributes, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes || {})) {
    if (name.startsWith("on")) element.addEventListener(name.slice(2), value);
    else if (name in element && name !== "list") element[name] = value;
    else element.setAttribute(name, value);
  }
  element.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return element;
}

const badge = (status) => status === "linked" ? null :
  h("span", { className: "badge " + status }, status === "new" ? "New" : "Orphaned");
const button = (label, onclick, attributes) => h("button", { type: "button", onclick, ...attributes }, label);

function message(content, isError) {
  $("status").textContent = content;
  $("status").className = isError ? "error" : "";
}

function showAlert(content) {
  $("alert").hidden = !content;
  $("alert").replaceChildren(...content ? [h("span", null, content), button("Close", () => showAlert(""))] : []);
}

function fail(content) {
  message(content, true);
  showAlert(content);
}

async function api(path, body) {
  const options = { headers: { "X-Token": token } };
  if (body) {
    options.method = "POST";
    options.body = JSON.stringify({ version: data && data.version, ...body });
  }
  let response;
  try {
    response = await fetch("/api/" + path, options);
  } catch {
    fail("The editor server is not running.");
    return null;
  }
  const result = await response.json();
  if (!response.ok) {
    if (response.status === 409) await reload();
    fail(result.error);
    return null;
  }
  return result;
}

async function reload() {
  const result = await api("state");
  if (result && (!data || result.version !== data.version)) {
    setData(result);
    render();
  }
}

function setData(result) {
  if (data && result.version !== data.version) conflictReport = null;
  data = result;
}

// sends a change; the draft is dropped only if the server accepted it
async function change(path, body, draftKey, done) {
  const result = await api(path, body);
  if (!result) return;
  showAlert("");
  setData(result);
  if (draftKey) drafts.delete(draftKey);
  message(done || "Saved.");
  render();
}

// an input which keeps unsaved content while the view is rebuilt
function field(tag, key, saved, attributes) {
  const element = h(tag, { spellcheck: false, ...attributes });
  element.value = drafts.has(key) ? drafts.get(key) : saved;
  element.addEventListener("input", () => {
    if (element.value === saved) drafts.delete(key);
    else drafts.set(key, element.value);
    renderCounts();
  });
  return element;
}

function codeField(key, saved, rows, save) {
  const area = field("textarea", key, saved, { rows });
  area.addEventListener("keydown", (event) => {
    if (event.key === "Tab" && !event.shiftKey) {
      event.preventDefault();
      area.setRangeText("    ", area.selectionStart, area.selectionEnd, "end");
      area.dispatchEvent(new Event("input"));
    } else if (event.key === "s" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      save(area.value);
    }
  });
  return area;
}

// ---------------------------------------------------------------- dialogs

function showDialog(content) {
  $("dialog").replaceChildren(...content);
  if (!$("dialog").open) $("dialog").showModal();
}

function ask(question, accept) {
  return new Promise((resolve) => {
    let answer = false;
    showDialog([h("p", null, question), h("div", { className: "row end" },
      button(accept, () => { answer = true; $("dialog").close(); }, { className: "primary" }),
      button("Cancel", () => $("dialog").close()))]);
    $("dialog").addEventListener("close", () => resolve(answer), { once: true });
  });
}

// ---------------------------------------------------------------- files

const folderOf = (path) => path.slice(0, Math.max(path.lastIndexOf("/"), path.lastIndexOf("\\")) + 1);
const nameOf = (path) => path.slice(folderOf(path).length);

// dialog choosing the grammar and the configuration file, which may be in different folders
function chooseFiles(title, accept, preset, submit) {
  message("");
  const fields = ["Grammar", "Configuration"].map((label, i) =>
    ({ label, input: h("input", { type: "text", className: "wide mono", value: preset[i], spellcheck: false }) }));
  const [grammar, xml] = fields;
  const listing = h("div", { className: "browser" });
  const problem = h("p", { className: "severity error" });
  let active = grammar;
  let grammarChosen = false;

  async function browse(directory, moveName) {
    const result = await api("browse", { directory });
    if (!result) { problem.textContent = $("status").textContent; return; }
    showAlert("");
    const join = (name) => !result.directory ? name :
      result.directory.replace(/[\\/]$/, "") + result.separator + name;
    if (moveName) active.input.value = join(nameOf(active.input.value));
    const entry = (label, onclick, className) => h("div", { className: "item " + className, onclick },
      h("span", { className: "name" }, label));
    const wanted = active === xml ? /\.xml$/i : /^(?!.*\.(xml|log)$)/i;
    listing.replaceChildren(
      h("div", { className: "muted" }, result.directory || "Drives"),
      ...result.parent !== null ? [entry("..", () => browse(result.parent, true), "folder")] : [],
      ...result.folders.map((f) => entry(f + result.separator, () => browse(join(f), true), "folder")),
      ...result.files.filter((f) => wanted.test(f)).map((f) => entry(f, () => {
        active.input.value = join(f);
        const stem = f.replace(/\.[^.]*$/, "");
        // suggests the file belonging to the chosen one
        if (active === grammar) {
          grammarChosen = true;
          if (title === "Open" && result.files.includes(stem + ".xml")) xml.input.value = join(stem + ".xml");
        } else if (title === "Open" && !grammarChosen) {
          grammar.input.value = join(stem + ".txt");
        }
      }, "file")));
  }

  const rows = fields.map((field) => {
    const radio = h("input", { type: "radio", name: "field", checked: field === active });
    const select = () => {
      radio.checked = true;
      active = field;
      browse(folderOf(field.input.value));
    };
    radio.addEventListener("change", select);
    field.input.addEventListener("focus", () => { if (active !== field) select(); });
    field.input.addEventListener("change", () => browse(folderOf(field.input.value)));
    return h("div", { className: "row" }, h("label", { className: "label" }, radio, " " + field.label), field.input);
  });

  const done = async () => {
    problem.textContent = "";
    if (await submit(grammar.input.value, xml.input.value)) $("dialog").close();
    else problem.textContent = $("status").textContent;
  };
  showDialog([h("h2", null, title), ...rows, listing, problem, h("div", { className: "row end" },
    button(accept, done, { className: "primary" }), button("Cancel", () => $("dialog").close()))]);
  browse(folderOf(grammar.input.value));
}

async function switchProject(action, grammar, xml) {
  const result = await api(action, { grammar, xml });
  if (!result) return false;
  drafts.clear();
  selected = { rules: null, tokens: null };
  open.clear();
  showAlert("");
  setData(result);
  tab = "grammar";
  message("");
  render();
  return true;
}

async function discardDrafts() {
  return !drafts.size || ask("Unsaved changes are lost. Continue?", "Discard changes");
}

async function newProject() {
  if (!await discardDrafts()) return;
  const folder = folderOf(data.files[0]);
  chooseFiles("New", "Create", [folder + "grammar.txt", folder + "grammar.xml"],
    (grammar, xml) => switchProject("new", grammar, xml));
}

async function openProject() {
  if (!await discardDrafts()) return;
  chooseFiles("Open", "Open", data.files, (grammar, xml) => switchProject("open", grammar, xml));
}

function saveAs() {
  const overwrite = { files: "" };
  chooseFiles("Save as", "Save", data.files, async (grammar, xml) => {
    // a second click confirms replacing existing files
    const target = grammar + "\n" + xml;
    const unsaved = drafts.get("grammar");
    const result = await api("save-as", { grammar, xml, overwrite: overwrite.files === target,
      ...unsaved === undefined ? {} : { text: unsaved } });
    if (!result) return false;
    if (result.exists) {
      overwrite.files = target;
      message(`Exists already: ${result.exists.join(", ")}. Click Save again to replace.`, true);
      return false;
    }
    showAlert("");
    setData(result);
    drafts.delete("grammar");
    message("Saved as " + result.files.join(" and "));
    render();
    return true;
  });
}

// ---------------------------------------------------------------- lookup

const query = () => $("search").value.trim().toLowerCase();
const onlyMismatches = () => $("mismatches").checked;
const hit = (...values) => !query() || values.join("\n").toLowerCase().includes(query());
const tokenByName = (name) => data.tokens.find((t) => t.name === name);
const patternOf = (name) => (tokenByName(name) || {}).pattern || "";
const ruleMatches = (rule) => hit(rule.lhs, (rule.written || rule.symbols).join(" "), rule.symbols.join(" "),
  rule.code, ...rule.symbols.map(patternOf), (data.comments[rule.lhs] || []).join("\n"));

function showRule(lhs, key) {
  tab = "rules";
  open.add(lhs);
  const rule = data.rules.find((r) => id(r) === key) || data.rules.find((r) => r.lhs === lhs);
  selected.rules = rule ? { key: id(rule) } : null;
  render();
}

function showToken(name) {
  tab = "tokens";
  selected.tokens = { name };
  render();
}

function showOrphan(kind, key) {
  tab = kind === "rule" ? "rules" : "tokens";
  selected[tab] = { orphan: key };
  render();
}

function showSymbol(name) {
  if (data.nonterminals.includes(name)) showRule(name);
  else showToken(name);
}

// ---------------------------------------------------------------- header

function renderCounts() {
  const items = [...data.tokens, ...data.rules];
  const fresh = items.filter((i) => i.status === "new").length;
  const orphaned = data.orphanTokens.length + data.orphanRules.length;
  const errors = data.problems.filter((p) => p.severity === "error").length;
  $("counts").replaceChildren(
    h("span", { className: fresh ? "badge new" : "muted" }, `New ${fresh}`), " ",
    h("span", { className: orphaned ? "badge orphan" : "muted" }, `Orphaned ${orphaned}`), " ",
    h("span", { className: errors ? "badge orphan" : "muted" }, `Errors ${errors}`), " ",
    drafts.size ? h("span", { className: "badge new" }, `Unsaved ${drafts.size}`) : "");
}

function renderTabs() {
  $("tabs").replaceChildren(...TABS.map(([key, label]) =>
    button(label, () => { tab = key; render(); }, { className: key === tab ? "active" : "" })));
}

function renderBanner() {
  const parts = [];
  if (data.canExtract) {
    parts.push(h("div", { className: "row" },
      h("b", null, "The grammar file does not exist. It can be created from the rules of the configuration."),
      button("Create grammar", () => change("extract", {}, "grammar", "Grammar created."), { className: "primary" })));
  }
  if (data.order.length) {
    parts.push(h("div", null, h("b", null, "The order in the grammar has changed. The configured order is kept until you decide.")));
    for (const item of data.order) {
      parts.push(h("details", null, h("summary", null, item.title),
        h("table", null, h("tr", null, h("th", null, "Before"), h("th", null, "Now")),
          item.old.map((old, i) => h("tr", null, h("td", null, old),
            h("td", null, old === item.new[i] ? item.new[i] : h("mark", null, item.new[i])))))));
    }
    parts.push(h("div", { className: "row" },
      button("Keep configured order", () => change("order", { choice: "keep" }), { className: "primary" }),
      button("Adopt grammar order", () => change("order", { choice: "adopt" }))));
  }
  $("banner").replaceChildren(...parts);
}

async function checkIntegrity() {
  await reload();
  message("Checking...");
  const unsaved = drafts.get("grammar");
  const result = await api("integrity", unsaved === undefined ? {} : { text: unsaved });
  if (!result) return;
  result.text = unsaved;
  if (result.version !== data.version) await reload();
  conflictReport = result;
  tab = "check";
  message("Integrity check finished.");
  render();
}

// ---------------------------------------------------------------- lists

function item(label, isSelected, status, onclick, child, toggle) {
  return h("div", { className: "item" + (isSelected ? " selected" : "") + (child ? " child" : ""), onclick },
    toggle !== undefined ? h("span", { className: "toggle" }, toggle) : null,
    h("span", { className: "name", title: label }, label), badge(status));
}

// Drag and drop within one kind of rows. 'drop' receives the dragged key and whether
// it was dropped on the lower half of this row.
let dragged = null;

function draggable(row, { kind, key, fixed, above = true, below = true, drop }) {
  row.prepend(h("span", { className: "grip", title: fixed || "Drag to move" }, fixed ? "" : "\u283f"));
  row.draggable = !fixed;
  const lower = (event) => below && (!above ||
    event.clientY > row.getBoundingClientRect().top + row.offsetHeight / 2);
  const accepts = () => dragged && dragged.kind === kind && dragged.key !== key;
  const unmark = () => row.classList.remove("drop-before", "drop-after");
  row.addEventListener("dragstart", (event) => {
    dragged = { kind, key };
    event.dataTransfer.setData("text/plain", key);
    row.classList.add("dragging");
  });
  row.addEventListener("dragend", () => { dragged = null; row.classList.remove("dragging"); });
  row.addEventListener("dragover", (event) => {
    if (!accepts()) return;
    event.preventDefault();
    unmark();
    row.classList.add(lower(event) ? "drop-after" : "drop-before");
  });
  row.addEventListener("dragleave", unmark);
  row.addEventListener("drop", (event) => {
    event.preventDefault();
    unmark();
    if (accepts()) drop(dragged.key, lower(event));
  });
}

// the element following 'target' once 'moved' is taken out, or 'target' itself
function positionBefore(keys, moved, target, after) {
  const rest = keys.filter((k) => k !== moved);
  const next = rest[rest.indexOf(target) + (after ? 1 : 0)];
  return next === undefined ? null : next;
}

const NEW_HINT = "New entries can be moved once they are configured";

function ruleList() {
  const rows = [];
  const current = selected.rules || {};
  const orphans = data.orphanRules.filter(ruleMatches);
  if (orphans.length) {
    rows.push(h("div", { className: "group" }, "Orphaned rules"));
    for (const rule of orphans)
      rows.push(item(text(rule), current.orphan === id(rule), "orphan",
        () => { selected.rules = { orphan: id(rule) }; render(); }, true));
  }
  const names = [...new Set(data.rules.map((r) => r.lhs))];
  for (const lhs of names) {
    const all = data.rules.filter((r) => r.lhs === lhs);
    let shown = all.filter(ruleMatches);
    if (onlyMismatches()) shown = shown.filter((r) => r.status === "new");
    if (!shown.length) continue;
    const expanded = open.has(lhs) || query() !== "" || onlyMismatches();
    const isStart = lhs === data.start;
    const header = item(lhs + (isStart ? "  (start)" : ""), false,
      all.some((r) => r.status === "new") ? "new" : "linked",
      () => {
        if (open.has(lhs)) open.delete(lhs); else open.add(lhs);
        selected.rules = { key: id(all[0]) };
        render();
      }, false, expanded ? "\u25be" : "\u25b8");
    draggable(header, {
      kind: "group", key: lhs, above: !isStart,
      fixed: isStart ? "The start rule is always first" : all.every((r) => r.status === "new") ? NEW_HINT : "",
      drop: (moved, after) => change("move-rules",
        { lhs: moved, before: positionBefore(names, moved, lhs, after) }, null, "Moved."),
    });
    rows.push(header);
    if (!expanded) continue;
    for (const rule of shown) {
      const row = item(rule.symbols.length ? rule.written.join(" ") : "EPSILON", current.key === id(rule),
        rule.status, () => { selected.rules = { key: id(rule) }; render(); }, true);
      draggable(row, {
        kind: "alternative of " + lhs, key: id(rule), fixed: rule.status === "new" ? NEW_HINT : "",
        drop: (moved, after) => {
          const before = positionBefore(all.map(id), moved, id(rule), after);
          change("move-alternative",
            { rule: JSON.parse(moved), before: before && JSON.parse(before) }, null, "Moved.");
        },
      });
      rows.push(row);
    }
  }
  return rows;
}

function tokenList() {
  const rows = [];
  const current = selected.tokens || {};
  const orphans = data.orphanTokens.filter((t) => hit(t.name, t.pattern));
  if (orphans.length) {
    rows.push(h("div", { className: "group" }, "Orphaned tokens"));
    for (const entry of orphans)
      rows.push(item(entry.name, current.orphan === entry.name, "orphan",
        () => { selected.tokens = { orphan: entry.name }; render(); }, true));
  }
  rows.push(h("div", { className: "group" }, "Priority order"));
  data.tokens.forEach((entry, index) => {
    if (!hit(entry.name, entry.pattern, entry.spelled)) return;
    if (onlyMismatches() && entry.status !== "new") return;
    const label = `${index + 1}. ${entry.spelled}` + (entry.spelled !== entry.name ? `   (${entry.name})` : "");
    const row = item(label, current.name === entry.name, entry.status,
      () => { selected.tokens = { name: entry.name }; render(); });
    const fixedLast = entry.name === "IGNORE";
    draggable(row, {
      kind: "token", key: entry.name, below: !fixedLast,
      fixed: fixedLast ? "IGNORE is always last" : entry.status === "new" ? NEW_HINT : "",
      drop: (moved, after) => change("move",
        { name: moved, before: positionBefore(data.tokens.map((t) => t.name), moved, entry.name, after) },
        null, "Moved."),
    });
    rows.push(row);
  });
  return rows;
}

// ---------------------------------------------------------------- details

function problemsFor(filter) {
  return data.problems.filter(filter).map((p) => h("div", { className: "row" },
    h("span", { className: "severity " + p.severity }, p.severity), h("span", null, p.message)));
}

function suggestionBoxes(kind, matches) {
  return data.suggestions.filter((s) => s.kind === kind && matches(s)).map((s) => {
    const label = (value) => kind === "token" ? value : `${value[0]} \u2192 ${value[1].join(" ") || "EPSILON"}`;
    return h("div", { className: "box row" },
      h("span", null, "Looks like a renamed entry: ", h("code", null, label(s.orphan)), " \u21d2 ", h("code", null, label(s.target))),
      button("Move content", () => change("reassign", { kind, orphan: s.orphan, target: s.target }, null,
        "Content moved. Check $1, $2, ... against the new symbols.")));
  });
}

function ruleDetail() {
  const current = selected.rules;
  if (current && current.orphan) {
    const rule = data.orphanRules.find((r) => id(r) === current.orphan);
    if (rule) return orphanRuleDetail(rule);
  }
  const rule = current && data.rules.find((r) => id(r) === current.key);
  if (!rule) return [h("p", { className: "muted" }, "Select a rule on the left.")];

  const alternatives = data.rules.filter((r) => r.lhs === rule.lhs);
  const symbol = (name, written) => {
    const isRule = data.nonterminals.includes(name);
    const fresh = !isRule && (tokenByName(name) || {}).status === "new";
    return h("button", {
      type: "button", className: "symbol" + (isRule ? "" : " token") + (fresh ? " new" : ""),
      title: isRule ? "rule " + name : "token " + name + ": " + (patternOf(name) || "no expression yet"),
      onclick: (event) => { event.stopPropagation(); showSymbol(name); },
    }, written);
  };
  const parts = [h("h2", null, rule.lhs)];
  if (data.comments[rule.lhs]) parts.push(h("div", { className: "comment" }, data.comments[rule.lhs].join("\n")));
  for (const other of alternatives) {
    parts.push(h("div", {
      className: "alternative" + (id(other) === id(rule) ? " selected" : "") + (other.status === "new" ? " new" : ""),
      onclick: () => { selected.rules = { key: id(other) }; render(); },
    }, other.symbols.length ? other.symbols.map((s, i) => symbol(s, other.written[i])) : h("span", { className: "muted" }, "EPSILON"),
    badge(other.status)));
  }

  const key = "rule:" + id(rule);
  const save = (code) => change("code", { rule: [rule.lhs, rule.symbols], code }, key);
  const area = codeField(key, rule.code, 14, save);
  parts.push(h("h3", null, `Code of: ${text(rule)}`),
    h("div", { className: "row muted" }, `grammar line ${rule.line}`,
      rule.symbols.map((s, i) => h("code", null, `$${i + 1}=${rule.written[i]}`))),
    area,
    h("div", { className: "row" },
      button(rule.status === "new" ? "Accept rule" : "Save (Ctrl+S)", () => save(area.value), { className: "primary" }),
      button("Discard changes", () => { drafts.delete(key); render(); })),
    ...suggestionBoxes("rule", (s) => JSON.stringify(s.target) === id(rule)),
    ...problemsFor((p) => p.rule && JSON.stringify(p.rule) === id(rule)));

  const uses = data.rules.filter((r) => r.symbols.includes(rule.lhs));
  if (uses.length) parts.push(h("h3", null, `${rule.lhs} is used in`), uses.map((r) => usage(r)));
  return parts;
}

const usage = (rule) => h("div", null, button(text(rule), () => showRule(rule.lhs, id(rule))));

function orphanRuleDetail(rule) {
  const targets = data.rules.map((r, i) => [r, i]);
  targets.sort((a, b) => (b[0].lhs === rule.lhs) - (a[0].lhs === rule.lhs));
  const select = h("select", null, targets.map(([r, i]) => h("option", { value: i }, text(r))));
  const body = { kind: "rule", orphan: [rule.lhs, rule.symbols] };
  return [h("h2", null, text(rule), " ", badge("orphan")),
    h("p", { className: "muted" }, "The grammar has no such rule. It stays configured, and part of the parser, until you move or delete it."),
    h("pre", null, rule.code || "(no code)"),
    ...suggestionBoxes("rule", (s) => JSON.stringify(s.orphan) === id(rule)),
    h("div", { className: "row" }, "Move code to", select, button("Move", async () => {
      const target = data.rules[select.value];
      if (target.code.trim() && !await ask("The selected rule already has code. Replace it?", "Replace")) return;
      change("reassign", { ...body, target: [target.lhs, target.symbols] }, null, "Code moved. Check $1, $2, ... against the new symbols.");
    })),
    h("div", { className: "row" }, button("Delete", async () => {
      if (await ask("Delete this rule? Its code is written to the log file.", "Delete")) change("delete", body, null, `Deleted, see ${data.log}`);
    }))];
}

function tokenDetail() {
  const current = selected.tokens;
  if (current && current.orphan) {
    const entry = data.orphanTokens.find((t) => t.name === current.orphan);
    if (entry) return orphanTokenDetail(entry);
  }
  const index = current ? data.tokens.findIndex((t) => t.name === current.name) : -1;
  if (index < 0) {
    return [h("p", { className: "muted" }, "Select a token on the left. Of two matches with the same length, the upper token wins. Drag tokens to change their priority.")];
  }
  const entry = data.tokens[index];
  const fixed = entry.name === "IGNORE";
  const key = "token:" + entry.name;
  const input = field("input", key, entry.pattern || entry.default, { className: "wide mono", type: "text" });
  const movable = data.tokens.filter((t) => t.name !== entry.name);
  const position = fixed ? null : h("select", null, movable.map((t) => h("option", { value: t.name }, "before " + t.name)));
  if (position) position.value = (data.tokens[index + 1] || {}).name;
  const save = () => {
    const body = { name: entry.name, pattern: input.value };
    // a position chosen by hand takes precedence over the suggested one
    if (position && position.value !== data.tokens[index + 1].name) body.before = position.value;
    change("token", body, key);
  };
  input.addEventListener("keydown", (event) => { if (event.key === "Enter") save(); });

  const move = (before) => change("move", { name: entry.name, before }, null, "Moved.");
  const parts = [h("h2", null, entry.name, " ", badge(entry.status)),
    entry.literal ? h("p", { className: "muted" }, "Literal ", h("code", null, entry.literal)) : null,
    fixed ? h("p", { className: "muted" }, "Skipped input. Always the last token.") : null,
    h("div", { className: "row" }, "Expression", input),
    !fixed && entry.status === "new" ? h("div", { className: "row" }, "Position", position,
      h("span", { className: "muted" }, "A token which could never win at the suggested position is moved ahead.")) : null,
    h("div", { className: "row" },
      button(entry.status === "new" ? "Accept token" : "Save", save, { className: "primary" }),
      button("Test", () => { tester.token = entry.name; tester.pattern = input.value; tester.result = null; tab = "tester"; render(); }))];
  const placed = data.tokens.filter((t) => t.status === "linked" && t.name !== "IGNORE").map((t) => t.name);
  const rank = placed.indexOf(entry.name);
  if (!fixed && entry.status === "linked")
    parts.push(h("div", { className: "row" }, `Priority ${index + 1} of ${data.tokens.length}`,
      button("\u2191 Up", () => move(placed[rank - 1]), { disabled: rank === 0 }),
      button("\u2193 Down", () => change("move", { name: placed[rank + 1], before: entry.name }, null, "Moved."),
        { disabled: rank === placed.length - 1 }),
      "or move", position,
      button("Move", () => move(position.value))));
  parts.push(...suggestionBoxes("token", (s) => s.target === entry.name),
    ...problemsFor((p) => p.token === entry.name));
  const uses = data.rules.filter((r) => r.symbols.includes(entry.name));
  if (uses.length) parts.push(h("h3", null, "Used in"), uses.map(usage));
  return parts;
}

function orphanTokenDetail(entry) {
  const select = h("select", null, data.tokens.map((t) => h("option", { value: t.name }, t.name + (t.status === "new" ? " (new)" : ""))));
  const body = { kind: "token", orphan: entry.name };
  return [h("h2", null, entry.name, " ", badge("orphan")),
    h("p", { className: "muted" }, "The grammar has no such token. It stays configured until you move or delete it."),
    h("pre", null, entry.pattern),
    ...suggestionBoxes("token", (s) => s.orphan === entry.name),
    h("div", { className: "row" }, "Move expression to", select, button("Move", async () => {
      const target = tokenByName(select.value);
      if (target.pattern && !await ask("The selected token already has an expression. Replace it?", "Replace")) return;
      change("reassign", { ...body, target: target.name }, null, "Expression moved.");
    })),
    h("div", { className: "row" }, button("Delete", async () => {
      if (await ask("Delete this token? Its expression is written to the log file.", "Delete")) change("delete", body, null, `Deleted, see ${data.log}`);
    }))];
}

const SEPARATOR = /((?<=\w)\|(?![|=])|(?<!\|)\|(?=\w))/;
const span = (kind, content) => h("span", { className: "hl-" + kind }, content);

// one element per line
function highlight(source, marks) {
  const lines = source.split("\n");
  const rules = new Set(lines.map((l) => /^\s*([A-Za-z_]\w*)\s+->(\s|$)/.exec(l)).filter(Boolean).map((m) => m[1]));
  const word = (part) => {
    if (!part.trim()) return part;
    if (part === "->" || part === "|" || part === "EPSILON") return span("operator", part);
    if (rules.has(part)) return span("rule", part);
    if (part[0] !== "'" && /^\W*(epsilon|\u03b5)\W*$/i.test(part)) return span("error", part);
    return span("token", part);
  };
  return lines.map((line, index) => {
    const wrap = (...parts) => h("span", { className: marks.get(index + 1) ? "mark-" + marks.get(index + 1) : "" },
      ...parts, "\n");
    if (/^\s*%/.test(line)) return wrap(span("comment", line));
    const comment = /\s%(?=[A-Za-z]).*$/.exec(line);
    const code = comment ? line.slice(0, comment.index) : line;
    const parts = code.split(/(\s+)/).flatMap((w) => w.split(SEPARATOR)).map(word);
    return wrap(...parts, comment ? span("comment", comment[0]) : "");
  });
}

// line numbers and colored text beside and behind a textarea with invisible text
function highlighted(area, marks) {
  const colors = h("code"), numbers = h("code");
  const paint = () => {
    const lines = highlight(area.value, marks());
    colors.replaceChildren(...lines);
    numbers.replaceChildren(...lines.map((_, i) =>
      h("span", { className: marks().get(i + 1) ? "mark-" + marks().get(i + 1) : "" }, `${i + 1}\n`)));
    follow();
  };
  const follow = () => {
    colors.style.transform = `translate(${-area.scrollLeft}px, ${-area.scrollTop}px)`;
    numbers.style.transform = `translateY(${-area.scrollTop}px)`;
  };
  area.addEventListener("input", paint);
  area.addEventListener("scroll", follow);
  paint();
  const element = h("div", { className: "highlighter" },
    h("pre", { className: "gutter", "aria-hidden": "true" }, numbers),
    h("div", { className: "text" }, h("pre", { "aria-hidden": "true" }, colors), area));
  return { element, paint };
}

function jumpToLine(area, line) {
  const lines = area.value.split("\n");
  const start = lines.slice(0, line - 1).reduce((sum, l) => sum + l.length + 1, 0);
  area.focus();
  area.setSelectionRange(start, start + (lines[line - 1] || "").length);
  const height = parseFloat(getComputedStyle(area).lineHeight);
  area.scrollTop = Math.max(0, (line - 1) * height - area.clientHeight / 2);
  area.scrollLeft = 0;
  area.dispatchEvent(new Event("scroll"));
}

let lintTimer = null;

function grammarTab() {
  const saved = data.text.replace(/\r\n/g, "\n");
  const save = (content) => change("grammar", { text: content }, "grammar", "Grammar saved.");
  const area = codeField("grammar", saved, 20, save);
  let problems = [];
  // line number -> most severe finding
  const marks = () => {
    const found = new Map();
    for (const p of problems)
      if (p.line && found.get(p.line) !== "error") found.set(p.line, p.severity);
    return found;
  };
  const view = highlighted(area, marks);
  const state = h("b", null, "Checking...");
  const list = h("div", { className: "lint" });
  const lint = async () => {
    const content = area.value;
    const result = await api("lint", { text: content });
    if (!result || content !== area.value) return;
    problems = result.problems;
    const count = (severity) => problems.filter((p) => p.severity === severity).length;
    const errors = count("error"), warnings = count("warning");
    state.textContent = (errors ? `${errors} error(s)` : "Grammar is valid") +
      (warnings ? `, ${warnings} warning(s)` : "");
    state.className = "severity " + (errors ? "error" : warnings ? "warning" : "");
    list.replaceChildren(...problems.map((p) => h("div", {
      className: "item", onclick: () => p.line && jumpToLine(area, p.line),
    }, h("span", { className: "severity " + p.severity }, p.severity), h("span", null, p.message))));
    view.paint();
  };
  area.addEventListener("input", () => {
    clearTimeout(lintTimer);
    lintTimer = setTimeout(lint, 300);
  });
  lint();
  return [h("div", { className: "muted" }, data.files[0]), view.element,
    h("div", { className: "row" }, button("Save grammar (Ctrl+S)", () => save(area.value), { className: "primary" }),
      button("Discard changes", () => { drafts.delete("grammar"); render(); }), state),
    list];
}

function checkTab() {
  const problems = conflictReport ? conflictReport.problems : data.problems;
  const unsaved = conflictReport && conflictReport.text !== undefined;
  const outdated = conflictReport && conflictReport.text !== drafts.get("grammar");
  const show = (p) => {
    if (unsaved) return null;
    if (p.rule) return () => p.orphan ? showOrphan("rule", id({ lhs: p.rule[0], symbols: p.rule[1] })) : showRule(p.rule[0], JSON.stringify(p.rule));
    if (p.token) return () => p.orphan ? showOrphan("token", p.token) : showToken(p.token);
    return null;
  };
  const rows = problems.map((p) => h("div", { className: "row" },
    h("span", { className: "severity " + p.severity }, p.severity), h("span", null, p.message),
    show(p) ? button("Show", show(p)) : null));
  const parts = [h("h2", null, "Integrity"),
    conflictReport ? null : h("p", { className: "muted" }, "Parser conflicts are included after \"Check integrity\"."),
    unsaved ? h("p", { className: "severity warning" }, "Result for the unsaved grammar text.") : null,
    outdated ? h("p", { className: "severity warning" }, "The grammar text changed since this check.") : null,
    rows.length ? rows : h("p", { className: "muted" }, "No problems found.")];
  if (conflictReport && conflictReport.conflicts.checked) {
    const report = conflictReport.conflicts;
    parts.push(h("h3", null, "pyacc"), h("pre", null, report.output), report.states.map((s) => h("pre", null, s)));
  }
  const save = (code) => change("global", { code }, "global");
  const area = codeField("global", data.globalCode, 6, save);
  parts.push(h("h3", null, "Global code"), area, h("div", { className: "row" }, button("Save", () => save(area.value))));
  return parts;
}

function testerTab() {
  const sample = h("textarea", { rows: 10, value: tester.text, spellcheck: false, placeholder: "Sample input" });
  sample.addEventListener("input", () => { tester.text = sample.value; });
  const choose = h("select", null, h("option", { value: "" }, "(no override)"),
    data.tokens.map((t) => h("option", { value: t.name }, t.name)));
  choose.value = tester.token;
  const pattern = h("input", { type: "text", className: "wide mono", value: tester.pattern, disabled: !tester.token, spellcheck: false });
  choose.addEventListener("change", () => { tester.token = choose.value; tester.pattern = patternOf(choose.value); render(); });
  pattern.addEventListener("input", () => { tester.pattern = pattern.value; });
  const ignore = h("input", { type: "checkbox", checked: tester.ignoreCase, onchange: () => { tester.ignoreCase = ignore.checked; } });
  const run = async () => {
    const patterns = tester.token ? { [tester.token]: tester.pattern } : {};
    tester.result = await api("test", { text: tester.text, ignoreCase: tester.ignoreCase, patterns });
    if (tester.result) message("");
    render();
  };
  const parts = [h("h2", null, "Regex tester"),
    h("p", { className: "muted" }, "Splits the input into tokens: the longest match wins, then the upper token. Python's regex engine is used; .NET may differ in special constructs."),
    sample,
    h("div", { className: "row" }, "Try another expression for", choose, pattern),
    h("div", { className: "row" }, button("Test", run, { className: "primary" }), h("label", null, ignore, " ignore case"))];
  if (tester.result) {
    const { tokens, stopped } = tester.result;
    parts.push(h("table", null, h("tr", null, ["Position", "Token", "Text", "Also matching (length)"].map((t) => h("th", null, t))),
      tokens.map((t) => h("tr", null, h("td", null, String(t.start)),
        h("td", null, button(t.token, () => showToken(t.token))),
        h("td", null, h("code", null, JSON.stringify(t.text))),
        h("td", null, t.others.map((o) => `${o.token} (${o.length})`).join(", "))))));
    if (stopped !== null)
      parts.push(h("p", { className: "severity error" }, `No token matches at position ${stopped}: ${JSON.stringify(tester.text.slice(stopped, stopped + 30))}`));
  }
  return parts;
}

// ---------------------------------------------------------------- page

let shownDetail = "";

function renderFiles() {
  $("files").textContent = data.files.map(nameOf).join("  +  ");
  $("files").title = data.files.join("\n");
}

function render() {
  if (!data) return;
  renderFiles();
  const list = $("list"), detail = $("detail");
  const scroll = [list.scrollTop, detail.scrollTop];
  renderTabs();
  renderCounts();
  renderBanner();
  const hasList = tab === "rules" || tab === "tokens";
  list.hidden = !hasList;
  list.replaceChildren(...(tab === "rules" ? ruleList() : tab === "tokens" ? tokenList() : []).flat());
  const content = { rules: ruleDetail, tokens: tokenDetail, grammar: grammarTab, check: checkTab, tester: testerTab }[tab]();
  detail.replaceChildren(...content.flat(3).filter(Boolean));
  const key = tab + JSON.stringify(selected[tab] || "");
  list.scrollTop = scroll[0];
  detail.scrollTop = key === shownDetail ? scroll[1] : 0;
  shownDetail = key;
}

$("search").addEventListener("input", () => {
  if (tab !== "rules" && tab !== "tokens") tab = "rules";
  render();
});
$("mismatches").addEventListener("change", render);
$("integrity").addEventListener("click", checkIntegrity);
$("new").addEventListener("click", newProject);
$("open").addEventListener("click", openProject);
$("saveas").addEventListener("click", saveAs);
$("defaults").addEventListener("click", () => change("defaults", {}, null, "Defaults generated."));
document.addEventListener("keydown", (event) => {
  if (event.key === "/" && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) {
    event.preventDefault();
    $("search").focus();
  }
  if (event.key === "s" && (event.ctrlKey || event.metaKey)) event.preventDefault();
});
window.addEventListener("focus", reload);
window.addEventListener("beforeunload", (event) => { if (drafts.size) event.preventDefault(); });
reload();
