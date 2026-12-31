const today = new Date();
document.getElementById("today-date").textContent =
    "Today: " + today.toLocaleDateString("en-GB").replaceAll("/", "-");

const actual = JSON.parse(document.getElementById("daily-data").textContent);
const forecast = JSON.parse(document.getElementById("forecast-data").textContent);
const points = actual.concat(forecast);
const canvas = document.getElementById("cost-chart");
const ctx = canvas.getContext("2d");
const tooltip = document.getElementById("point");
const money = new Intl.NumberFormat("en-IN", {style: "currency", currency: "INR"});
const axis = new Intl.NumberFormat("en-IN", {maximumFractionDigits: 2});
const displayDate = iso => iso.split("-").reverse().join("-");
const costs = points.map(point => point.cost_inr);
const low = Math.min(...costs);
const high = Math.max(...costs);
const padding = Math.max((high - low) * 0.1, 1);
const bottomValue = low - padding;
const topValue = high + padding;
let left, step;

function drawChart(selected = -1) {
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    const scale = window.devicePixelRatio || 1;
    canvas.width = width * scale;
    canvas.height = height * scale;
    ctx.scale(scale, scale);
    ctx.font = '12px "Segoe UI", sans-serif';
    ctx.fillStyle = "#526961";
    const labels = Array.from({length: 5}, (_, i) =>
        "₹" + axis.format(topValue - i * (topValue - bottomValue) / 4));
    left = Math.max(...labels.map(label => ctx.measureText(label).width)) + 10;
    const top = 12;
    const bottom = height - 32;
    const right = width - 6;
    step = (right - left) / (points.length - 1);
    const x = i => left + i * step;
    const y = i => top + (topValue - costs[i]) / (topValue - bottomValue) * (bottom - top);

    ctx.textAlign = "right";
    labels.forEach((label, i) => {
        const row = top + i * (bottom - top) / 4;
        ctx.fillText(label, left - 10, row + 4);
        ctx.fillStyle = "#e2ebe6";
        ctx.fillRect(left, row, right - left, 1);
        ctx.fillStyle = "#526961";
    });
    const ticks = Math.max(2, Math.floor((right - left) / 105));
    ctx.textAlign = "center";
    for (let i = 0; i < ticks; i++) {
        const index = Math.round(i * (points.length - 1) / (ticks - 1));
        const labelX = Math.max(left, Math.min(right - 34, x(index)));
        ctx.fillText(displayDate(points[index].date), labelX, height - 6);
    }

    function line(start, end, colour, dash) {
        ctx.beginPath();
        ctx.moveTo(x(start), y(start));
        for (let i = start + 1; i <= end; i++) ctx.lineTo(x(i), y(i));
        ctx.strokeStyle = colour;
        ctx.lineWidth = 2.4;
        ctx.lineJoin = "round";
        ctx.setLineDash(dash);
        ctx.stroke();
    }
    const last = actual.length - 1;
    line(0, last, "#087754", []);
    line(last, points.length - 1, "#6754ce", [5, 3]);
    tooltip.hidden = selected < 0;
    if (selected >= 0) {
        const point = points[selected];
        ctx.fillStyle = selected <= last ? "#087754" : "#6754ce";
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
new ResizeObserver(() => drawChart()).observe(canvas);

const chatForm = document.getElementById("chat-form");
const messages = document.getElementById("chat-messages");
const chatStatus = document.getElementById("chat-status");
const modeLabels = {groq: "Groq", gemini: "Gemini", offline: "Offline"};

function appendMessage(text, mode) {
    const bubble = document.createElement("div");
    bubble.className = mode ? "bubble agent" : "bubble user";
    const label = document.createElement("small");
    label.textContent = mode ? "Agent · " + modeLabels[mode] : "You";
    const body = document.createElement("p");
    body.textContent = text;
    bubble.append(label, body);
    messages.append(bubble);
    messages.scrollTop = messages.scrollHeight;
}

chatForm.addEventListener("submit", async event => {
    event.preventDefault();
    const input = chatForm.elements.message;
    const button = chatForm.querySelector("button");
    const message = input.value.trim();
    if (button.disabled || !message) return;

    document.getElementById("chat-hint").hidden = true;
    appendMessage(message);
    input.value = "";
    button.disabled = true;
    chatStatus.className = "";
    chatStatus.textContent = "Waiting for an answer…";
    try {
        const response = await fetch(chatForm.action, {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "X-CSRFToken": chatForm.elements.csrfmiddlewaretoken.value,
            },
            body: JSON.stringify({message}),
        });
        if (response.status === 403) {
            chatStatus.className = "error";
            chatStatus.textContent = "Refresh the page and send your question again.";
            return;
        }
        const result = await response.json();
        if (!response.ok) {
            chatStatus.className = "error";
            chatStatus.textContent = result.error || "Unable to send this question.";
            return;
        }
        appendMessage(result.answer, result.mode);
        chatStatus.textContent = "";
    } catch {
        chatStatus.className = "error";
        chatStatus.textContent = "Could not reach chat. Please try again.";
    } finally {
        button.disabled = false;
        input.focus();
    }
});
