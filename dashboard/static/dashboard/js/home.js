const root = document.documentElement;
const nav = document.getElementById("navigation");
const menu = document.getElementById("menu");
const links = [...nav.querySelectorAll("a")];
const sections = links.map(link => document.querySelector(link.hash));
const mobile = matchMedia("(max-width: 820px)");

function closeMenu() {
    menu.setAttribute("aria-expanded", "false");
}
menu.addEventListener("click", () => {
    menu.setAttribute("aria-expanded", menu.getAttribute("aria-expanded") !== "true");
    if (menu.getAttribute("aria-expanded") === "true") links[0].focus();
});
nav.addEventListener("click", closeMenu);
mobile.addEventListener("change", closeMenu);
document.addEventListener("click", event => {
    if (!event.target.closest(".sidebar")) closeMenu();
});
document.addEventListener("keydown", event => {
    if (event.key === "Escape" && menu.getAttribute("aria-expanded") === "true") {
        closeMenu();
        menu.focus();
    }
});

function markSection() {
    const panelActive = root.dataset.panel === "open" && !mobile.matches;
    const marker = (mobile.matches ? 66 : 0) + 48;
    let index = sections.findLastIndex(section => section.getBoundingClientRect().top <= marker);
    // Several short sections can share the last screen. Honour a visible anchor there.
    if (window.scrollY + innerHeight >= root.scrollHeight - 2) {
        const anchor = links.findIndex(link => link.hash === location.hash);
        index = anchor >= 0 && sections[anchor].getBoundingClientRect().top >= marker - 48
            ? anchor : links.length - 1;
    }
    links.forEach((link, i) => {
        if (!panelActive && i === Math.max(0, index)) link.setAttribute("aria-current", "location");
        else link.removeAttribute("aria-current");
    });
}
const observer = new IntersectionObserver(markSection, {threshold: [0, .25, .5, .75, 1]});
sections.forEach(section => observer.observe(section));
window.addEventListener("hashchange", markSection);
window.addEventListener("scrollend", markSection);
markSection();

window.addEventListener("panelchange", markSection);
const colour = name => getComputedStyle(root).getPropertyValue("--" + name).trim();
window.addEventListener("themechange", () => {
    drawChart();
    drawChart(-1, strip);
    drawDonut();
    sparks.forEach(drawSpark);
});

const today = new Date();
document.getElementById("today-date").textContent =
    "Today: " + today.toLocaleDateString("en-GB").replaceAll("/", "-");

const actual = JSON.parse(document.getElementById("daily-data").textContent);
const forecast = JSON.parse(document.getElementById("forecast-data").textContent);
const points = actual.concat(forecast);
const canvas = document.getElementById("cost-chart");
const strip = document.getElementById("cost-strip");
const tooltip = document.getElementById("point");
const money = new Intl.NumberFormat("en-IN", {style: "currency", currency: "INR"});
if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
    const counters = [...document.querySelectorAll("[data-amount]")].map(element => ({
        element, amount: Number(element.dataset.amount), final: element.textContent,
    }));
    const start = performance.now();
    function count(now) {
        const t = Math.max(0, Math.min(1, (now - start) / 800));
        for (const {element, amount, final} of counters) {
            element.textContent = t === 1 ? final : money.format(amount * (1 - (1 - t) ** 3));
        }
        if (t < 1) requestAnimationFrame(count);
    }
    count(start);
}
const axis = new Intl.NumberFormat("en-IN", {maximumFractionDigits: 2});
const displayDate = iso => iso.split("-").reverse().join("-");
const costs = points.map(point => point.cost_inr);
const low = costs.reduce((a, b) => Math.min(a, b));
const high = costs.reduce((a, b) => Math.max(a, b));
const padding = Math.max((high - low) * 0.1, 1);
const bottomValue = low - padding;
const topValue = high + padding;
let left, step;

function drawChart(selected = -1, target = canvas) {
    const compact = target === strip;
    const ctx = target.getContext("2d");
    const width = target.clientWidth;
    const height = target.clientHeight;
    if (!width || !height) return;
    const scale = window.devicePixelRatio || 1;
    target.width = width * scale;
    target.height = height * scale;
    ctx.scale(scale, scale);
    ctx.font = '12.5px "Segoe UI", system-ui, -apple-system, Arial, sans-serif';
    ctx.fillStyle = colour("muted");
    const labels = Array.from({length: 5}, (_, i) =>
        "₹" + axis.format(topValue - i * (topValue - bottomValue) / 4));
    const inset = compact ? 2 : Math.max(...labels.map(label => ctx.measureText(label).width)) + 10;
    const top = compact ? 2 : 12;
    const bottom = height - (compact ? 2 : 32);
    const right = width - 6;
    const spacing = (right - inset) / (points.length - 1);
    const x = i => inset + i * spacing;
    const y = i => top + (topValue - costs[i]) / (topValue - bottomValue) * (bottom - top);

    if (!compact) {
        left = inset;
        step = spacing;
        ctx.textAlign = "right";
        labels.forEach((label, i) => {
            const row = top + i * (bottom - top) / 4;
            ctx.fillText(label, left - 10, row + 4);
            ctx.fillStyle = colour("line");
            ctx.fillRect(left, row, right - left, 1);
            ctx.fillStyle = colour("muted");
        });
        const ticks = Math.max(2, Math.floor((right - left) / 105));
        ctx.textAlign = "center";
        for (let i = 0; i < ticks; i++) {
            const index = Math.round(i * (points.length - 1) / (ticks - 1));
            const labelX = Math.max(left, Math.min(right - 34, x(index)));
            ctx.fillText(displayDate(points[index].date), labelX, height - 6);
        }
    }

    function line(start, end, colour, dash) {
        ctx.beginPath();
        ctx.moveTo(x(start), y(start));
        for (let i = start + 1; i <= end; i++) {
            // Horizontal tangents keep the curve inside each adjacent pair of values.
            const mid = (x(i - 1) + x(i)) / 2;
            ctx.bezierCurveTo(mid, y(i - 1), mid, y(i), x(i), y(i));
        }
        ctx.strokeStyle = colour;
        ctx.lineWidth = 2.4;
        ctx.lineJoin = "round";
        ctx.setLineDash(dash);
        ctx.stroke();
    }
    const last = actual.length - 1;
    line(0, last, colour("accent"), []);
    const gradient = ctx.createLinearGradient(0, top, 0, bottom);
    gradient.addColorStop(0, colour("accent") + "33");
    gradient.addColorStop(1, colour("accent") + "00");
    ctx.lineTo(x(last), bottom);
    ctx.lineTo(inset, bottom);
    ctx.fillStyle = gradient;
    ctx.fill();
    line(last, points.length - 1, colour("forecast"), [5, 3]);
    if (compact) return;
    tooltip.hidden = selected < 0;
    if (selected >= 0) {
        const point = points[selected];
        ctx.fillStyle = selected <= last ? colour("accent") : colour("forecast");
        ctx.fillRect(x(selected), top, 1, bottom - top);
        ctx.beginPath();
        ctx.arc(x(selected), y(selected), 4, 0, 2 * Math.PI);
        ctx.fill();
        tooltip.textContent = (selected <= last ? "Actual " : "Forecast ") +
            displayDate(point.date) + " · " + money.format(point.cost_inr);
        tooltip.style.left = Math.max(0, Math.min(width - tooltip.offsetWidth, x(selected) - 90)) + "px";
    }
}

canvas.addEventListener("pointermove", event => {
    const index = Math.round((event.offsetX - left) / step);
    drawChart(Math.max(0, Math.min(points.length - 1, index)));
});
canvas.addEventListener("pointerleave", () => drawChart());
const chartObserver = new ResizeObserver(entries => {
    for (const entry of entries) drawChart(-1, entry.target);
});
chartObserver.observe(canvas);
chartObserver.observe(strip);

// Draw the recorded series directly. Savings are per resource, not a daily history.
const sparks = [...document.querySelectorAll(".spark")];
const series = {
    daily: actual.slice(-21).map(point => point.cost_inr),
    forecast: forecast.map(point => point.cost_inr),
    saving: [...document.querySelectorAll("[data-saving]")].map(row => Number(row.dataset.saving)),
};
function drawSpark(spark) {
    const values = series[spark.dataset.series];
    const width = spark.clientWidth;
    const height = spark.clientHeight;
    if (!width || !height || !values.length) return;
    const scale = window.devicePixelRatio || 1;
    spark.width = width * scale;
    spark.height = height * scale;
    const pen = spark.getContext("2d");
    pen.scale(scale, scale);
    pen.fillStyle = pen.strokeStyle = colour("sky");
    if (spark.dataset.series === "saving") {
        const peak = values.reduce((a, b) => Math.max(a, b), 0);
        if (peak <= 0) return;
        const step = width / values.length;
        values.forEach((value, i) => {
            const h = Math.max(0, value) * (height - 4) / peak;
            pen.beginPath();
            pen.roundRect(step * (i + .2), height - h, step * .6, h, 3);
            pen.fill();
        });
        return;
    }
    const min = Math.min(...values);
    const span = Math.max(...values) - min;
    pen.lineWidth = 2;
    pen.lineJoin = "round";
    pen.beginPath();
    values.forEach((value, i) => {
        const x = i * width / (values.length - 1);
        const y = span ? height - 3 - (value - min) / span * (height - 6) : height / 2;
        pen.lineTo(x, y);
    });
    pen.stroke();
    pen.lineTo(width, height);
    pen.lineTo(0, height);
    const fade = pen.createLinearGradient(0, 0, 0, height);
    fade.addColorStop(0, colour("sky") + "40");
    fade.addColorStop(1, colour("sky") + "00");
    pen.fillStyle = fade;
    pen.fill();
}
const sparkObserver = new ResizeObserver(entries => entries.forEach(entry => drawSpark(entry.target)));
sparks.forEach(spark => sparkObserver.observe(spark));

// The service table doubles as the keyboard-accessible chart legend.
const services = JSON.parse(document.getElementById("service-data").textContent);
const rows = [...document.querySelectorAll("#services tbody tr")];
const donut = document.getElementById("service-chart");
const ring = donut.getContext("2d");
const centreLabel = donut.nextElementSibling.querySelector("span");
const centreValue = donut.nextElementSibling.querySelector("strong");
const totalLabel = centreValue.textContent;
const palette = ["action", "slice2", "slice3", "slice4", "slice5"];
const turn = 2 * Math.PI;
const total = Number(document.querySelector("[data-amount]").dataset.amount);
// Signed credits cannot be represented as positive donut slices.
const canPlot = total > 0 && services.every(item => item.cost_inr >= 0);
let end = 0;
const slices = services.map((item, index) => {
    const start = end;
    const share = canPlot ? item.cost_inr / total : 0;
    end += share * turn;
    const row = rows[index];
    row.querySelector(".share").textContent = canPlot ? (share * 100).toFixed(1) + "%" : "—";
    const paint = "var(--" + palette[index % palette.length] + ")";
    row.style.setProperty("--slice", paint);
    row.addEventListener("pointerenter", () => drawDonut(index));
    row.addEventListener("pointerleave", () => drawDonut());
    row.addEventListener("focusin", () => drawDonut(index));
    row.addEventListener("focusout", () => drawDonut());
    row.querySelector("button").addEventListener("click", () => drawDonut(index));
    return {start, end};
});

function drawDonut(selected = -1) {
    const size = donut.clientWidth;
    const scale = window.devicePixelRatio || 1;
    donut.width = donut.height = size * scale;
    const mid = size / 2;
    ring.scale(scale, scale);
    ring.translate(mid, mid);
    ring.rotate(-Math.PI / 2);
    ring.lineWidth = 22;
    if (!canPlot) {
        ring.strokeStyle = colour("line");
        ring.beginPath();
        ring.arc(0, 0, mid - 18, 0, turn);
        ring.stroke();
    }
    slices.forEach(({start, end}, i) => {
        const active = i === selected;
        rows[i].classList.toggle("selected", active);
        if (end <= start) return;
        const gap = Math.min(.014, (end - start) / 6);
        ring.beginPath();
        ring.arc(0, 0, mid - 18, start + gap, end - gap);
        ring.lineWidth = active ? 29 : 22;
        ring.globalAlpha = selected < 0 || active ? 1 : .48;
        ring.strokeStyle = getComputedStyle(rows[i]).getPropertyValue("--slice").trim();
        ring.stroke();
    });
    centreLabel.textContent = selected < 0 ? "Total cost" : services[selected].service;
    centreValue.textContent = selected < 0 ? totalLabel : rows[selected].lastElementChild.textContent;
}

function pointAtSlice(event) {
    const mid = donut.clientWidth / 2;
    const x = event.offsetX - mid;
    const y = event.offsetY - mid;
    const angle = (Math.atan2(y, x) + Math.PI / 2 + turn) % turn;
    const onRing = Math.abs(Math.hypot(x, y) - (mid - 18)) <= 15;
    drawDonut(onRing ? slices.findIndex(slice => angle >= slice.start && angle < slice.end) : -1);
}
donut.addEventListener("pointermove", pointAtSlice);
donut.addEventListener("pointerdown", pointAtSlice);
donut.addEventListener("pointerleave", () => drawDonut());
new ResizeObserver(() => drawDonut()).observe(donut);

const dropZone = document.getElementById("drop-zone");
const csvInput = document.getElementById("csv-file");
const selection = document.getElementById("file-selection");
const fileInfo = document.getElementById("file-info");
const fileError = document.getElementById("file-error");
const analyseButton = document.getElementById("analyse-csv");

function clearSelection(error = "") {
    csvInput.value = "";
    csvInput.setAttribute("aria-invalid", Boolean(error));
    fileError.textContent = error;
    fileError.hidden = !error;
    fileInfo.textContent = "";
    selection.hidden = true;
    analyseButton.disabled = true;
}

function showSelection() {
    const file = csvInput.files[0];
    if (!file) return clearSelection();
    if (!file.name.toLowerCase().endsWith(".csv")) {
        return clearSelection("Please choose a CSV file ending in .csv.");
    }
    if (file.size > 2 * 1024 * 1024) {
        return clearSelection("This file is too large. Choose a CSV up to 2 MB.");
    }
    const size = file.size < 1024 ? file.size + " bytes" : (file.size / 1024).toFixed(1) + " KB";
    csvInput.removeAttribute("aria-invalid");
    fileError.hidden = true;
    fileError.textContent = "";
    selection.hidden = false;
    fileInfo.textContent = file.name + " · " + size;
    analyseButton.disabled = false;
}

csvInput.addEventListener("change", showSelection);
window.addEventListener("pageshow", showSelection);
document.getElementById("remove-file").addEventListener("click", () => {
    clearSelection();
    csvInput.focus();
});
dropZone.addEventListener("dragover", event => {
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
    dropZone.classList.add("dragging");
});
dropZone.addEventListener("dragleave", event => {
    if (!dropZone.contains(event.relatedTarget)) dropZone.classList.remove("dragging");
});
dropZone.addEventListener("drop", event => {
    event.preventDefault();
    dropZone.classList.remove("dragging");
    if (event.dataTransfer.files.length !== 1) {
        return clearSelection("Drop one CSV file at a time.");
    }
    // Submit dropped files through the same multipart form as the file picker.
    csvInput.files = event.dataTransfer.files;
    showSelection();
});
