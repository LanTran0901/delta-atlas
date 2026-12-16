const byId = (id) => document.getElementById(id);
const thread = byId("thread");
const scroll = byId("scroller");
const field = byId("question");
const send = byId("send");
const filter = byId("filter");
const phone = matchMedia("(max-width:960px)");
let guides = [],
  history = [],
  request = null;

function element(tag, className = "", text = "") {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS(svg.namespaceURI, "use");
  use.setAttribute("href", "#" + name);
  svg.setAttribute("aria-hidden", "true");
  svg.append(use);
  return svg;
}

function articleLink(url) {
  const link = element("a");
  link.href = url;
  link.rel = "noopener noreferrer";
  link.target = "_blank";
  return link;
}

function renderArticles() {
  const search = filter.value.toLowerCase().trim();
  const found = guides.filter((item) => item.title.toLowerCase().includes(search));
  byId("count").textContent = found.length;
  const list = byId("articles");
  list.replaceChildren();
  for (const guide of found) {
    const link = articleLink(guide.url);
    link.append(icon("file"), element("span", "", guide.title));
    list.append(link);
  }
  if (!found.length)
    list.append(
      element(
        "p",
        "",
        guides.length
          ? "No matching articles."
          : "No articles on disk. Run the sync to refresh the library.",
      ),
    );
}

filter.oninput = renderArticles;
function displayMode() {
  const local = byId("local").checked;
  byId("current").textContent = local ? "Local guides" : "Gemini";
  byId("mode").classList.toggle("offline", local);
  byId("hint").textContent = local
    ? "Local search · Showing excerpts from saved help articles"
    : "Powered by Gemini · Answers based on OptiSigns help articles";
  field.placeholder = local ? "Search saved guides…" : "Ask OptiBot a question…";
}

async function refreshStatus() {
  try {
    const response = await fetch("/api/status");
    if (!response.ok) throw new Error();
    const status = await response.json();
    byId("model").textContent = status.model || "Unavailable. Check the key and store.";
    byId("gemini").disabled = !status.model;
    byId("local").disabled = !status.articles && !!status.model;
    if (!status.model) byId("local").checked = true;
    if (byId("local").disabled) byId("gemini").checked = true;
    const date = new Date(status.exported_at).toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
    byId("summary").textContent = status.exported_at
      ? status.articles + " guides · " + status.chunks + " chunks\nExported " + date
      : "No local guides. Run the sync first.";
    displayMode();
  } catch {
    byId("summary").textContent = "Couldn’t load the library status.";
  }
}
byId("settings").onchange = () => {
  displayMode();
  byId("settings").hidePopover();
  field.focus();
};
byId("settings").ontoggle = (e) => {
  if (e.newState === "open") refreshStatus();
};
refreshStatus();

fetch("/api/articles")
  .then((r) => r.json())
  .then((items) => {
    guides = items;
    renderArticles();
  })
  .catch(() =>
    byId("articles").append(element("p", "", "Articles unavailable. Reload to try again.")),
  );

function sidebar(show) {
  document.body.classList.toggle("open", phone.matches && show);
  document.body.classList.toggle("collapsed", !phone.matches && !show);
  byId("toggle").setAttribute("aria-expanded", String(show));
  document.querySelector("main").inert = phone.matches && show;
  if (phone.matches && show) byId("close").focus();
  if (!show) byId("toggle").focus();
}
byId("toggle").onclick = () => sidebar(byId("toggle").getAttribute("aria-expanded") !== "true");
byId("shade").onclick = byId("close").onclick = () => sidebar(false);
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && document.body.classList.contains("open")) sidebar(false);
});
phone.onchange = () => sidebar(!phone.matches);
sidebar(!phone.matches);

function updateInput() {
  field.style.height = "auto";
  field.style.height = field.scrollHeight + "px";
  send.disabled = !field.value.trim() || Boolean(request);
}
field.oninput = updateInput;
field.onkeydown = (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    submit(field.value);
  }
};
byId("composer").onsubmit = (event) => {
  event.preventDefault();
  submit(field.value);
};
byId("reset").onclick = () => {
  if (phone.matches) sidebar(false);
  request?.abort();
  request = null;
  history = [];
  thread.replaceChildren();
  byId("welcome").hidden = false;
  field.value = "";
  updateInput();
  field.focus();
};
for (const item of document.querySelectorAll("#suggestions button")) {
  item.onclick = () => submit(item.textContent);
}

// Only render a small Markdown subset. Untrusted text never passes through innerHTML.
function appendText(parent, text) {
  let list;
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    if (!line) continue;
    const bullet = /^(?:[-*+•]|\d+[.)])\s+/;
    const isItem = bullet.test(line);
    if (isItem && !list) {
      list = element("ul");
      parent.append(list);
    }
    if (!isItem) list = null;
    const block = element(isItem ? "li" : "p");
    const value = line.replace(bullet, "").replace(/^#{1,6}\s+/, "");
    value.split(/\*\*(.+?)\*\*/g).forEach((piece, i) => {
      block.append(i % 2 ? element("strong", "", piece) : piece);
    });
    (list || parent).append(block);
  }
}

function renderAnswer(parent, data) {
  appendText(parent, data.text);
  for (const source of data.sources) {
    const link = articleLink(source.url);
    link.className = "source";
    const detail = element("div");
    detail.append(element("strong", "", source.title), "Article URL: " + source.url);
    link.append(icon("book"), detail, icon("external"));
    parent.append(link);
    if (source.excerpt) {
      const proof = element("details", "evidence");
      proof.append(element("summary", "", "View source excerpt"), element("blockquote", "", source.excerpt));
      parent.append(proof);
    }
  }
  const copy = element("button", "copy");
  const caption = data.mode === "local" ? "Copy excerpt" : "Copy answer";
  copy.append(icon("copy"), caption);
  copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(
        [data.text, ...data.sources.map((s) => "Article URL: " + s.url)].join("\n"),
      );
      copy.textContent = "Copied";
    } catch {
      copy.textContent = "Select the answer to copy it";
    }
    setTimeout(() => copy.replaceChildren(icon("copy"), caption), 2000);
  };
  parent.append(copy);
}

async function submit(value) {
  const question = value.trim();
  if (!question || request) return;
  const controller = new AbortController();
  const local = byId("local").checked;
  request = controller;
  field.value = "";
  updateInput();
  byId("welcome").hidden = true;
  const bubble = element("div", "question", question);
  const reply = element("article", "reply");
  const author = element("div", "author", "OptiBot");
  const bot = new Image();
  bot.src = "/static/bot.svg";
  bot.alt = "";
  author.prepend(bot);
  const loading = element("div", "loading", "Searching the help articles…");
  reply.append(author, loading);
  thread.append(bubble, reply);
  scroll.scrollTop = scroll.scrollHeight;
  try {
    const res = await fetch("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, local, history: local ? [] : history }),
      signal: AbortSignal.any([controller.signal, AbortSignal.timeout(90000)]),
    });
    const data = await res.json();
    if (!res.ok)
      throw new Error(
        typeof data.detail === "string" ? data.detail : "Please try a shorter question.",
      );
    if (controller.signal.aborted) return;
    if (data.mode === "local") {
      author.replaceChildren(icon("book"), "Local guide search");
      author.classList.add("excerpt");
      if (!local)
        reply.append(
          element("p", "notice", "Gemini is unavailable. Showing local search results."),
        );
    }
    renderAnswer(reply, data);
    if (data.mode === "gemini" && data.sources.length)
      history = [...history, { question, answer: data.text.slice(0, 5000) }].slice(-3);
  } catch (error) {
    if (controller.signal.aborted) return;
    const retry = element("button", "retry", "Try again");
    retry.onclick = () => {
      if (request) return;
      bubble.remove();
      reply.remove();
      submit(question);
    };
    reply.append(
      element(
        "p",
        "",
        error.name === "Error" ? error.message : "Couldn’t reach OptiBot. Please try again.",
      ),
      retry,
    );
  } finally {
    loading.remove();
    if (request === controller) {
      request = null;
      updateInput();
      if (!phone.matches) field.focus({ preventScroll: true });
      scroll.scrollTop = Math.max(
        0,
        bubble.getBoundingClientRect().top -
          scroll.getBoundingClientRect().top +
          scroll.scrollTop -
          24,
      );
    }
  }
}
