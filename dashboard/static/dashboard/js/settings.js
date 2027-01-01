const form = document.getElementById("preferences");
const budget = document.getElementById("budget");
const alerts = document.getElementById("alerts");
const tips = document.getElementById("tips");
const email = document.getElementById("email");
const saved = document.getElementById("saved");
const comparison = document.getElementById("comparison");
const format = new Intl.NumberFormat("en-IN", {maximumFractionDigits: 2});
const choices = document.querySelectorAll("[data-choice]");

function syncTheme() {
    for (const button of choices) {
        button.setAttribute("aria-pressed", button.dataset.choice === document.documentElement.dataset.theme);
    }
}

function choose(theme) {
    if (document.documentElement.dataset.theme !== theme) document.getElementById("theme").click();
}

choices.forEach(button => button.onclick = () => choose(button.dataset.choice));
window.addEventListener("themechange", syncTheme);
syncTheme();

function update() {
    const raw = budget.value.trim();
    const amount = Number(raw.replaceAll(",", ""));
    const valid = /^(?:\d+|\d{1,2}(?:,\d{2})*,\d{3})(?:\.\d{1,2})?$/.test(raw) && amount > 0;
    budget.setCustomValidity(valid ? "" : "Enter a positive rupee amount with up to two decimal places.");
    document.getElementById("reminder").hidden = !tips.checked;
    if (!valid) {
        comparison.textContent = budget.validationMessage;
        return;
    }
    const percent = Number(form.dataset.total) * 100 / amount;
    const status = !alerts.checked ? "Alerts off" : percent >= 100 ? "Budget reached" :
        percent >= 80 ? "80% threshold reached" : "Below 80%";
    comparison.textContent = format.format(percent) + "% of budget · " + status;
    return amount;
}

const key = "azure-demo-preferences";
try {
    const prefs = JSON.parse(localStorage.getItem(key));
    if (prefs) {
        budget.value = format.format(prefs.budget);
        alerts.checked = prefs.alerts;
        tips.checked = prefs.tips;
        email.checked = prefs.email;
    }
} catch { /* Defaults are available when storage is disabled. */ }
update();
form.oninput = () => {
    saved.textContent = "";
    update();
};
budget.onblur = () => {
    const amount = update();
    if (amount) budget.value = format.format(amount);
};
form.onsubmit = event => {
    event.preventDefault();
    const prefs = {budget: update(), alerts: alerts.checked, tips: tips.checked, email: email.checked};
    try {
        localStorage.setItem(key, JSON.stringify(prefs));
        saved.textContent = "Saved in this browser.";
    } catch {
        saved.textContent = "Storage unavailable. Changes apply to this page only.";
    }
};
form.onreset = () => {
    choose("light");
    try {
        localStorage.removeItem(key);
        saved.textContent = "Defaults restored.";
    } catch {
        saved.textContent = "Defaults apply to this page only.";
    }
    queueMicrotask(update);
};
