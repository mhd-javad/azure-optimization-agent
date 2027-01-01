# Azure Optimization Agent (Django)

This Django dashboard analyses Azure cost data, flags idle resources, oversized databases and cost spikes, and forecasts the next seven days by comparing three methods on the same test period. A chat agent uses Python tools to answer questions about the demo data. Human reviewers can approve or reject idle-resource recommendations, and each decision creates a new audit log entry.

![Dashboard](docs/dashboard.png)

## Demo limits

- **All bundled data is synthetic.** The application has no live Azure connection.
- **Savings are upper estimates.** A human must confirm that each flagged resource is unused. Database sizing suggestions are for review only.
- **Approval only records a decision.** Neither button changes anything in Azure.
- **Chat always uses the demo dataset**, even while the dashboard shows an uploaded CSV.
- Uploaded CSVs are analysed in memory and never saved. If you record a decision, SQLite retains its details, including the source filename. Returning to the home page restores the demo dashboard.

## Demo results

| Metric | Synthetic demo result |
| --- | --- |
| Data | 630 rows across 7 resources and 90 days |
| Date range | 24-09-2026 to 22-12-2026 |
| Total cost | ₹2,33,028.46 |
| Estimated 30-day saving | ₹11,788.36 upper estimate |
| Cost spikes | 01-12-2026 to 03-12-2026 |
| Seven-day moving average baseline MAE | ₹125.95/day |
| Linear Regression MAE | ₹295.79/day |
| Gradient Boosting MAE | **₹24.74/day** (lowest error) |
| Forecast for 23-12-2026 to 29-12-2026 | **₹18,448.42** |

Mean absolute error (MAE) measures how far the predictions were from the actual daily costs on average. The low winning MAE reflects clean synthetic patterns. Real workloads may be less predictable.

## Tech stack

Python, Django, pandas, scikit-learn, Microsoft Agent Framework, HTML, CSS, plain JavaScript and SQLite.

## How it works

1. The Django view loads the demo CSV or validates an upload. If the demo CSV is missing, the generator recreates the data in memory.
2. The analysis functions total costs, check the last 30 days for idle resources and oversized databases, and compare daily spending with the previous 14-day median to detect spikes.
3. The forecast uses the newest 14 days for testing. It compares a rolling seven-day average with Linear Regression and Gradient Boosting trained on earlier days. The lowest MAE wins. If a trained model wins, it is refitted on all available days before forecasting.
4. The template displays the results. JavaScript draws the actual and forecast costs on a canvas.
5. Microsoft Agent Framework connects Groq to Python tools that calculate the figures. A timeout or server error allows one retry. Missing keys, authentication failures and rate limits go straight to offline keyword matching with the same tools.
6. Approve and Reject submit a decision to Django. The dashboard shows the latest status per resource and data source, plus the ten most recent decisions across sources in Indian Standard Time (IST).

## Setup on Windows Command Prompt

Open Command Prompt in the project root, where `manage.py` is located. The demo was tested with Python 3.13.7 and Django 6.1.4.

### 1. Create the environment and install dependencies

```bat
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
```

### 2. Choose a chat mode

Offline chat works without keys. To force offline mode for this Command Prompt session, run the following command.

```bat
set AGENT_OFFLINE=1
```

For optional online chat, leave `AGENT_OFFLINE` unset and create a local configuration file only if one does not already exist.

```bat
if not exist .env copy .env.example .env
```

Add your own free-tier Groq key to `GROQ_API_KEY` in the local file. Leave `GROQ_MODEL` empty to use the default. Keep credentials private and out of version control.

Chat stores full conversations in SQLite. The history panel lists the latest 50 conversations for this browser session. Clearing cookies or letting the session expire removes access to those chats. Delete a conversation from the history panel to remove its messages from the database.

When online, Groq receives your question and up to six previous messages, each shortened to 500 characters. Token counts appear when available. The browser reveals the saved answer word by word. Stop shows the full reply immediately.

### 3. Create the database tables and start Django

```bat
python manage.py migrate
python manage.py runserver
```

Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/). Try asking “Which resources are idle?” in chat. Press Ctrl+C in Command Prompt to stop the server.

## CSV upload format

Choose a `.csv` file of **2 MB or less** with **at least 30 distinct dates** and exactly these six columns.

```csv
date,service,resource,cost_inr,cpu_percent,days_since_access
2026-12-22,Virtual Machines,vm-old-01,183.86,2.41,0
2026-12-22,Storage,storage-backup,92.12,,120
```

These two synthetic rows illustrate the format. Use one row per resource per day, dates in `YYYY-MM-DD`, and numeric amounts without currency symbols or thousands separators. Only `cpu_percent` may be blank. The bundled `data/azure_costs.csv` is a complete example.

## Tests

Run the tests from the activated environment. Chat tests use offline answers or simulated providers.

```bat
python manage.py test dashboard
```

## Project structure

| File | Purpose |
| --- | --- |
| `manage.py` | Runs Django commands |
| `config/settings.py` | Configures SQLite, timezone and in-memory uploads |
| `data/azure_costs.csv` | Contains the synthetic demo history |
| `dashboard/data.py` | Generates repeatable demo data |
| `dashboard/analysis.py` | Calculates costs and flags resources and spikes |
| `dashboard/forecast.py` | Compares models and forecasts the next week |
| `dashboard/agent.py` | Defines chat tools, provider selection and offline answers |
| `dashboard/urls.py` and `dashboard/views.py` | Route and handle dashboard, chat and decision requests |
| `dashboard/models.py` and `dashboard/forms.py` | Define conversations and messages, and validate decision records |
| `dashboard/migrations/0001_initial.py` | Creates the audit table |
| `dashboard/templatetags/dashboard_format.py` | Formats dates and rupee amounts |
| `dashboard/templates/dashboard/home.html` | Displays the dashboard, chat and audit log |
| `dashboard/static/dashboard/css/home.css` | Styles the page |
| `dashboard/static/dashboard/js/home.js` | Draws charts and handles navigation, themes and uploads |
| `dashboard/static/dashboard/js/chat.js` | Handles the chat composer, history and formatted replies |
| `dashboard/tests.py` | Tests the dashboard, calculations, chat and decisions |
| `requirements.txt` and `.env.example` | List dependencies and optional configuration names |
