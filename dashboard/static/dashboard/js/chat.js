// The only elements we create are from the fixed Markdown subset below.
// All message fragments enter the DOM as text nodes, never as HTML.
function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
}

function inline(parent, line) {
    const pattern = /`([^`\n]+)`|\*\*([^*\n]+)\*\*|\*([^*\n]+)\*|(?:\b_)([^_\n]+)_\b/g;
    let cursor = 0;
    for (const match of line.matchAll(pattern)) {
        parent.append(document.createTextNode(line.slice(cursor, match.index)));
        const [, code, bold, italic, emphasis] = match;
        parent.append(element(code ? "code" : bold ? "strong" : "em", code || bold || italic || emphasis));
        cursor = match.index + match[0].length;
    }
    parent.append(document.createTextNode(line.slice(cursor)));
    return parent;
}

// Enhance recognizable savings lines only. Preserve the original text for copy and history.
function styleSavings(fragment) {
    for (const line of fragment.querySelectorAll("p, li, h4")) {
        const total = line.textContent.match(/^(.*(?:total|estimated).*?savings?(?: upper estimate)?)\s*[:—-]\s*(₹[\d,]+\.\d{2})\.?$/i);
        if (total) {
            line.classList.add("saving-total");
            line.replaceChildren("Total potential saving", element("strong", total[2]));
            continue;
        }
        const row = line.textContent.match(/^([\w.-]+)\s+[—:-]\s+(.+?(?:average CPU|days since access)),\s*(₹[\d,]+\.\d{2})$/i);
        if (!row) continue;
        const vm = /CPU/i.test(row[2]);
        const icon = element("span", undefined, "chip");
        const icons = document.getElementById("resource-icons").content;
        icon.append(icons.querySelector(vm ? ".vm" : ".storage").cloneNode(true));
        const name = element("span");
        const type = vm ? "Virtual Machine" : "Storage account";
        name.append(element("strong", row[1]), element("small", type));
        line.title = row[2];
        line.setAttribute("aria-label", row[0]);
        line.classList.add("saving-resource");
        line.replaceChildren(icon, name, element("strong", row[3], "amount"));
    }
    const rows = fragment.querySelectorAll(".saving-resource");
    const total = fragment.querySelector(".saving-total");
    if (rows.length && total === fragment.firstElementChild && rows[0].parentNode === fragment) {
        rows[rows.length - 1].after(total);
        fragment.prepend(element("p", "Estimated 30-day savings for idle resources"));
    }
}

function markdown(text) {
    const fragment = document.createDocumentFragment();
    const lines = text.replaceAll("\r", "").split("\n");
    const cells = line => line.trim().replace(/^\||\|$/g, "").split("|").map(cell => cell.trim());
    let list;
    for (let i = 0; i < lines.length; i++) {
        const line = lines[i].trim();
        const item = line.match(/^([-*+]|\d+\.)\s+(.+)$/);
        if (item) {
            const tag = item[1].endsWith(".") ? "ol" : "ul";
            if (list?.localName !== tag) {
                list = element(tag);
                fragment.append(list);
            }
            list.append(inline(element("li"), item[2]));
            continue;
        }
        list = null;
        if (!line) continue;
        const heading = line.match(/^#{1,6}\s+(.+)$/);
        if (heading) {
            fragment.append(inline(element("h4"), heading[1]));
        } else if (line.includes("|") && lines[i+1]?.includes("|") &&
                   cells(lines[i+1]).every(cell => /^:?-{3,}:?$/.test(cell))) {
            const table = element("table");
            const header = table.createTHead().insertRow();
            for (const label of cells(line)) header.append(inline(element("th"), label));
            i++;
            const body = table.createTBody();
            while (lines[i+1]?.includes("|")) {
                const row = body.insertRow();
                for (const value of cells(lines[++i])) row.append(inline(element("td"), value));
            }
            fragment.append(table);
        } else {
            fragment.append(inline(element("p"), line));
        }
    }
    return fragment;
}

const chat = document.getElementById("chat");
const form = document.getElementById("chat-form");
const input = form.elements.message;
const sendButton = document.getElementById("send-chat");
const stopButton = document.getElementById("stop-chat");
const threadList = document.getElementById("thread-list");
const historyToggle = document.getElementById("history-toggle");
const welcome = document.getElementById("welcome");
const messages = document.getElementById("chat-messages");
const scroll = document.getElementById("chat-scroll");
const chatStatus = document.getElementById("chat-status");
const typing = document.getElementById("typing");
const historyURL = chat.dataset.history;
let conversationId = null;
let lastQuestion = "";
let busy = false;

const root = document.documentElement;
const themes = document.querySelectorAll(".theme-toggle");
const drawer = document.body.classList.contains("dashboard");
const mode = document.getElementById("agent-mode");
const initialMode = mode.textContent;
const composerMode = document.getElementById("composer-mode");
document.getElementById("quick-new").onclick = () => document.getElementById("new-chat").click();
const compact = matchMedia("(max-width: 820px)");
const launchers = document.querySelectorAll("#ask-agent, #nav-chat, [data-investigate]");

function setTheme(dark) {
    root.dataset.theme = dark ? "dark" : "light";
    themes.forEach(button => button.setAttribute("aria-pressed", dark));
    window.dispatchEvent(new Event("themechange"));
}
themes.forEach(button => button.addEventListener("click", () => {
    setTheme(root.dataset.theme !== "dark");
    try { localStorage.setItem("azure-theme", root.dataset.theme); } catch { /* Private browsing. */ }
}));
setTheme(root.dataset.theme === "dark");

function rememberPanel(open) {
    try { localStorage.setItem("azure-panel", open ? "open" : "closed"); } catch { /* Storage disabled. */ }
}

function setPanel(open) {
    root.dataset.panel = open ? "open" : "closed";
    launchers.forEach(button => button.setAttribute("aria-expanded", open));
    chat.inert = !open;
    document.querySelector(".sidebar").inert = open && compact.matches;
    document.querySelector("main").inert = open && compact.matches;
    window.dispatchEvent(new Event("panelchange"));
}

function dismissPanel() {
    setPanel(false);
    rememberPanel(false);
    document.getElementById("ask-agent").focus({preventScroll: true});
}

if (drawer) {
    const nav = document.getElementById("navigation");
    const menu = document.getElementById("menu");
    function closeMenu() {
        menu.setAttribute("aria-expanded", "false");
    }
    menu.addEventListener("click", () => {
        menu.setAttribute("aria-expanded", menu.getAttribute("aria-expanded") !== "true");
        if (menu.getAttribute("aria-expanded") === "true") nav.querySelector("a").focus();
    });
    nav.addEventListener("click", closeMenu);
    compact.addEventListener("change", closeMenu);
    document.addEventListener("click", event => {
        if (!event.target.closest(".sidebar")) closeMenu();
    });
    document.addEventListener("keydown", event => {
        if (event.key === "Escape" && menu.getAttribute("aria-expanded") === "true") {
            closeMenu();
            menu.focus();
        }
    });

    setPanel(root.dataset.panel === "open");
    compact.addEventListener("change", () => setPanel(!chat.inert));
    launchers.forEach(button => button.addEventListener("click", () => {
        rememberPanel(true);
        setPanel(true);
        if (button.dataset.investigate) {
            sendMessage(`Why did cost spike on ${button.dataset.investigate}?`);
        }
        requestAnimationFrame(() => input.focus({preventScroll: true}));
    }));
    document.getElementById("close-chat").onclick = dismissPanel;
    document.addEventListener("keydown", event => {
        if (event.key !== "Escape" || event.isComposing || event.defaultPrevented || chat.inert) return;
        if (event.target.matches("input, textarea") && event.target !== input) return;
        if (threadList.classList.contains("expanded")) toggleHistory(false);
        else dismissPanel();
    });
} else {
    document.getElementById("back-dashboard").onclick = () => rememberPanel(true);
}

// Keep only the active ID in this tab. Message text stays in Django's session-scoped history.
function rememberThread(id) {
    conversationId = id;
    try {
        if (id === null) sessionStorage.removeItem("azure-thread");
        else sessionStorage.setItem("azure-thread", String(id));
    } catch { /* The in-page chat still works without storage. */ }
}

async function restoreChat() {
    let id;
    try { id = Number(sessionStorage.getItem("azure-thread")); } catch { /* No stored selection. */ }
    if (id) await openThread(id);
    else if (conversationId) selectThread(null);
    await refreshHistory();
}

window.addEventListener("pageshow", event => {
    if (!event.persisted) return;
    try {
        setTheme(localStorage.getItem("azure-theme") === "dark");
        if (drawer) setPanel(localStorage.getItem("azure-panel") === "open");
    } catch { /* Keep the current view. */ }
    restoreChat();
});

function setBusy(value) {
    busy = value;
    sendButton.disabled = value;
    for (const button of document.querySelectorAll("#new-chat, .thread button, .starters button, .regenerate, [data-investigate]")) {
        button.disabled = value;
    }
}

function status(message = "", error = false) {
    chatStatus.classList.toggle("error", error);
    chatStatus.textContent = message;
}

async function request(url, payload) {
    const options = payload ? {
        method: "POST",
        headers: {"Content-Type": "application/json", "X-CSRFToken": form.elements.csrfmiddlewaretoken.value},
        body: JSON.stringify(payload),
    } : {};
    const response = await fetch(url, options);
    if (response.status === 403) throw new Error("Refresh the page and try again.");
    const data = await response.json().catch(() => null);
    if (response.status === 404) {
        selectThread(null);
        throw new Error("This conversation is no longer available. Start a new chat.");
    }
    if (!response.ok || !data) throw new Error(data?.error || "Could not load chat. Please try again.");
    return data;
}

function toggleHistory(expanded) {
    historyToggle.setAttribute("aria-expanded", expanded);
    threadList.classList.toggle("expanded", expanded);
}
historyToggle.onclick = () => toggleHistory(!threadList.classList.contains("expanded"));

function resizeInput() {
    input.style.height = "auto";
    input.style.height = input.scrollHeight + "px";
}
input.oninput = resizeInput;
input.onkeydown = event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        if (!busy) form.requestSubmit();
    }
};

function selectThread(id) {
    rememberThread(id);
    composerMode.textContent = mode.textContent = initialMode;
    lastQuestion = "";
    messages.replaceChildren();
    welcome.hidden = id !== null;
    input.value = "";
    resizeInput();
    status();
    toggleHistory(false);
    for (const button of threadList.querySelectorAll("[data-id]")) {
        if (Number(button.dataset.id) === id) button.setAttribute("aria-current", "true");
        else button.removeAttribute("aria-current");
    }
}
document.getElementById("new-chat").onclick = () => {
    selectThread(null);
    input.focus();
};

function toBottom() {
    scroll.scrollTop = scroll.scrollHeight;
}

function addUser(text) {
    welcome.hidden = true;
    const node = element("div", text, "user-message");
    messages.append(node);
    toBottom();
    return node;
}

function addReply(turn, animate = false) {
    const reply = element("div", undefined, "reply");
    const body = element("div", undefined, "reply-body");
    const content = element("div", undefined, "markdown");
    body.append(content);
    const avatar = element("span", undefined, "agent-avatar");
    avatar.setAttribute("aria-hidden", "true");
    reply.append(avatar, body);
    messages.append(reply);
    composerMode.textContent = mode.textContent = turn.mode === "groq" ? "Groq" : "Offline";
    const providerStatus = document.getElementById("provider-status");
    if (animate && providerStatus) providerStatus.textContent = "Last reply · " + mode.textContent;
    const parts = [mode.textContent, ...turn.tools_used];
    if (turn.token_count != null) parts.push(turn.token_count + " tokens");
    const finish = () => {
        const formatted = markdown(turn.content);
        if (turn.tools_used.includes("get_idle_resources")) styleSavings(formatted);
        content.replaceChildren(formatted);
        body.append(element("small", parts.join(" · "), "reply-meta"));
    };
    if (!animate || matchMedia("(prefers-reduced-motion: reduce)").matches) {
        finish();
        return;
    }
    // The complete reply is saved already. Stop skips the remaining animation.
    return new Promise(resolve => {
        sendButton.hidden = true;
        stopButton.hidden = false;
        reply.setAttribute("aria-busy", "true");
        const words = turn.content.match(/\S+\s*/g) || [];
        const text = document.createTextNode("");
        content.append(text);
        let index = 0;
        const done = () => {
            clearInterval(timer);
            stopButton.onclick = null;
            stopButton.hidden = true;
            sendButton.hidden = false;
            finish();
            reply.removeAttribute("aria-busy");
            resolve();
        };
        const timer = setInterval(() => {
            if (index === words.length) return done();
            text.appendData(words[index++]);
            toBottom();
        }, 32);
        stopButton.onclick = done;
    });
}

function replyControls(content) {
    const actions = element("div", undefined, "reply-actions");
    const copy = element("button", "Copy");
    const regenerate = element("button", "Regenerate", "regenerate");
    copy.onclick = async () => {
        try {
            await navigator.clipboard.writeText(content);
            copy.textContent = "Copied";
            setTimeout(() => { copy.textContent = "Copy"; }, 1800);
        } catch {
            status("Clipboard access is unavailable. Select the answer to copy it.", true);
        }
    };
    regenerate.onclick = () => sendMessage(lastQuestion);
    actions.append(copy, regenerate);
    const body = messages.lastElementChild.querySelector(".reply-body");
    body.append(actions);
    if (body.querySelector(".saving-resource")) {
        const followups = element("div", undefined, "followups");
        for (const text of ["Show cost by service", "What is driving the forecast?", "How can I save more?"]) {
            const chip = element("button", text);
            chip.onclick = () => sendMessage(text);
            followups.append(chip);
        }
        messages.lastElementChild.append(followups);
    }
    toBottom();
}

async function openThread(id) {
    if (busy) return;
    setBusy(true);
    try {
        const data = await request(historyURL + id + "/");
        selectThread(id);
        for (const turn of data.messages) {
            if (turn.role === "user") {
                lastQuestion = turn.content;
                addUser(turn.content);
            } else {
                addReply(turn);
            }
        }
        const last = data.messages.at(-1);
        if (last?.role === "assistant") replyControls(last.content);
    } catch (error) {
        status(error.message, true);
    } finally {
        setBusy(false);
    }
}

async function deleteThread(thread, row) {
    if (busy || !confirm("Delete this conversation and all its messages?")) return;
    setBusy(true);
    try {
        await request(historyURL + thread.id + "/delete/", {});
        if (conversationId === thread.id) selectThread(null);
        row.remove();
        await refreshHistory();
    } catch (error) {
        status(error.message, true);
    } finally {
        setBusy(false);
    }
}

let historyRequest = 0;
async function refreshHistory() {
    const requestId = ++historyRequest;
    try {
        const data = await request(historyURL);
        if (requestId !== historyRequest) return;
        threadList.replaceChildren();
        if (!data.conversations.length) threadList.append(element("p", "No saved chats yet."));
        for (const thread of data.conversations) {
            const row = element("div", undefined, "thread");
            const open = element("button");
            open.dataset.id = thread.id;
            open.title = thread.title;
            open.disabled = busy;
            if (thread.id === conversationId) open.setAttribute("aria-current", "true");
            const date = new Date(thread.updated_at).toLocaleDateString("en-GB", {
                timeZone: "Asia/Kolkata",
            }).replaceAll("/", "-");
            open.append(element("span", thread.title), element("small", date));
            open.onclick = () => openThread(thread.id);
            const remove = element("button", "×");
            remove.setAttribute("aria-label", "Delete chat " + thread.title);
            remove.disabled = busy;
            remove.onclick = () => deleteThread(thread, row);
            row.append(open, remove);
            threadList.append(row);
        }
    } catch {
        if (requestId === historyRequest) status("Could not refresh chat history.", true);
    }
}

async function sendMessage(question) {
    const message = question.trim();
    if (!message || busy) return;
    setBusy(true);
    toggleHistory(false);
    const user = addUser(message);
    if (question === input.value) input.value = "";
    resizeInput();
    typing.hidden = false;
    status("Waiting for an answer…");
    try {
        const payload = {message, conversation_id: conversationId};
        const result = await request(form.action, payload);
        rememberThread(result.conversation_id);
        lastQuestion = message;
        messages.querySelector(".reply-actions")?.remove();
        messages.querySelector(".followups")?.remove();
        typing.hidden = true;
        status();
        refreshHistory();
        await addReply({...result, content: result.answer}, true);
        replyControls(result.answer);
    } catch (error) {
        user.remove();
        welcome.hidden = messages.childElementCount > 0;
        if (!input.value) input.value = message;
        resizeInput();
        status(error.message, true);
    } finally {
        typing.hidden = true;
        setBusy(false);
        if (!chat.inert) input.focus({preventScroll: true});
    }
}
form.onsubmit = event => {
    event.preventDefault();
    sendMessage(input.value);
};
for (const button of welcome.querySelectorAll("button")) {
    button.onclick = () => sendMessage(button.textContent);
}
restoreChat();
