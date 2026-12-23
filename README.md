# <img src="src/pledger/web/static/favicon.svg" alt="" width="36" align="top"> pledger

**Your money, one movement at a time.**

pledger is a personal, double-entry ledger that lives in plain files you own. You write down
every time money moves, and pledger works out the rest: balances, gains and losses, equity over
time, investments, debts, credit cards, salaries and inflation. It all shows up in a small local
web app.

![Python](https://img.shields.io/badge/python-3.10%2B-3776ab?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-HTMX-009688?logo=fastapi&logoColor=white)
![License](https://img.shields.io/badge/license-GPL--3.0-blue)

- 📄 **Plain-text source of truth.** Movements live in a CSV and settings in YAML, so you can
  diff them, back them up and edit them by hand. pledger only ever appends or removes a single
  line and leaves the rest of the file byte-for-byte untouched.
- ⚖️ **Real double-entry bookkeeping.** Every movement debits one account and credits another,
  so equity always adds up.
- 📊 **Charts out of the box.** See what your assets and liabilities are made of, a result
  statement, equity over time, debt and liquidity ratios, and inflation-adjusted currencies.
- 🔒 **Local and private.** No accounts, no cloud. The 👁️ button masks every amount when
  someone is looking over your shoulder.

---

## Contents

- [Quick start](#-quick-start)
- [A tour of the app](#-a-tour-of-the-app)
- [Your data files](#-your-data-files)
- [Concepts](#-concepts)
- [Reference](#-reference)
  - [Accounts](#accounts)
  - [Audit](#audit)
  - [Budget](#budget)
  - [Cart](#cart)
  - [Trip](#trip)
  - [Split](#split)
  - [Base movements and built-in movements](#base-movements-and-built-in-movements)
  - [Currencies and inflation](#currencies-and-inflation)
  - [Investments](#investments)
  - [Debt](#debt)
  - [Services](#services)
  - [Credit cards](#credit-cards)
  - [Work](#work)
- [Development](#-development)

---

## 🚀 Quick start

pledger runs on your own computer, from a copy of this repository. You need Git and Python 3.10
or newer.

### Windows

No WSL, Docker or `make` needed.

1. **Install Git and Python**, once (skip this if you have them). Open **PowerShell** and run:

   ```powershell
   winget install Git.Git Python.Python.3.13
   ```

2. **Get pledger.** Close PowerShell and open it again. It starts in your user folder, a good
   place for pledger (avoid *Documents* if OneDrive syncs it). Run:

   ```powershell
   git clone https://github.com/trOOnies/pledger.git
   ```

3. **Start it.** In the new `pledger` folder, double-click **`Start pledger.bat`**. The first
   time it installs pledger (a few minutes) and asks for the code of your currency (e.g. `ARS`,
   `USD`, `EUR`). Then pledger opens in your browser.

Leave the black window open while you use pledger: **Save & Quit**, at the top right of the app,
stops pledger and closes the window.

- **Next time**, just double-click `Start pledger.bat`. For a shortcut on the desktop,
  right-click it and pick *Send to* > *Desktop (create shortcut)*.
- **To update**, close pledger and double-click **`Update pledger.bat`**.
- **If another program uses its port**, `Start pledger.bat` says so: start it from PowerShell,
  in the `pledger` folder, with `& '.\Start pledger.bat' --port 8001`.
- **Your data** is in the `info` folder inside `pledger`. Updates don't touch it, but **deleting
  the folder deletes your data**: download a copy from the **Data** tab now and then. Don't edit
  its files in Excel while pledger runs (Excel locks them, and saves its CSVs in another
  encoding).

### Linux (and WSL)

```sh
python3 -m venv .venv && source .venv/bin/activate
make install   # editable install with the web and dev extras
make serve     # http://127.0.0.1:8000 (API docs at /docs, the API tab, in a new browser tab)
```

`pledger-web --open` (or `python -m pledger.web --open`) starts it without reloading on code
changes, and opens it in the browser.

### First start

pledger reads its files from `info/` in the current directory (see
[Your data files](#-your-data-files)). The first time, when there is no `info/` yet, it creates
one with **starter data**: the accounts *Cash* and *Bank account*, a few result types and base
movements (*Food*, *Rent*, *Salary*...) and every built-in one, in the base currency it asks for
(`USD` when it can't ask, as when not run from a terminal). Rename them and add your own in the
**Accounts** and **Results** tabs, then go to **Ledger** and add your first movement. An existing
`info/` is never changed.

> [!WARNING]
> The app has no authentication, so keep it bound to `127.0.0.1`. It only answers to the
> loopback hosts (`127.0.0.1`, `localhost`, `::1`), so no other site can reach it through a
> name of its own, and it refuses changes sent by pages of another origin or site. Its pages
> can't be framed by another site, and run only their own scripts (a Content-Security-Policy).
> Set `PLEDGER_ALLOWED_HOSTS` (comma-separated, or `*` for any) to change the hosts; binding
> `--host` beyond loopback requires it, since anyone who reaches pledger can then read and
> change your data.

---

## 🧭 A tour of the app

A FastAPI + HTMX UI, one tab per area:

| Tab | What it shows |
| --- | --- |
| 🏠 **Dashboard** | The home page, opened by clicking the pledger logo. A fixed **New movement** panel, with a button per kind of movement that goes to its tab and form (Currencies, Work, Investments, People, Services, Credit Cards, Cart, Split and Ledger; only those the tab shows), and slots for **number cards** (8) and **plots** (6): a free slot is dotted with a **+**, which picks what goes in it (assets, liabilities, equity, net liquidity, the gains, losses and profit of this month, the equity change of this month, the monthly expenses and the months of them covered by equity and by net liquidity; equity over time, debt and net liquidity over equity, gains, losses and profit by month, equity in months of expenses; grouped in the picker by Accounts and Results), and the **×** of a card or plot frees its slot. **Rearrange** lets you drag them to other slots of their kind (or move them with their arrows) until **Done**, Escape or leaving the tab. Kept in `dashboard.yaml`. |
| 🏦 **Accounts** | Balances (also in their currency, for the accounts in another one), total assets, liabilities and equity, a form to add accounts, edit the asset and liability ones (✎), the composition of assets and liabilities (by currency or by liquidity) and, at each month end, debt over equity and net liquidity (liquid assets minus liquid liabilities) over equity. |
| 💱 **Currencies** | Balances per currency, the balance of each account in other currencies in its own currency, the daily CPI of the base currency, its monthly inflation, the nominal and real value of each other currency, and the share of each currency in the assets at each month end. The conversions are added (picking the currency sold and the one bought), edited and deleted here, filtered by currency and account, each with the account's balance in its own currency after it. |
| 📊 **Results** | The nominal and real change of equity in the period and the months of expenses it covers (how long equity would last at the average monthly losses of the last year, leaving out the initial ones and those of the built-in result types and of those tagged `employment`), gains, losses and profit by result type (also cumulative), a waterfall of the result by type (with its result statement as a table, both also as a share of the gains of the first result type, e.g. *Operative*), equity in months of expenses at each month end (of the loss result types picked, or their raw average monthly losses stacked) and equity over time. Result types and base movements are listed and added here, with a badge on the result types tagged Employment. |
| 💼 **Work** | The company, job position and salary of each month, from gross to net through its deductions (taxes, contributions...), with a chart of both salaries (0 for the months without a job). Below, what each company owes in `Wo` (the net salaries it hasn't paid yet) and its movements; the salaries received are added (*Salary received*) and deleted here. |
| 📈 **Investments** | The investments of the investment accounts with their price (amount over quantity), their composition by type or by account, the results of each one, the interest on money of regular accounts, and charts of the total invested and the total result. The broker fees of each investment are shown over its amount. The **Investment account**, **Investment** and **Base movement** filters narrow the movements down (an investment shows all its movements, whatever their accounts), each with the total of its account and the amount and quantity of its investment after it. The built-in `Invest` movements are added, edited and deleted here, and so are new prices of the investments, from which their capital gains and losses are generated. |
| 👥 **People** | Who we owe and who owes us among the people, in the debt and loan accounts of each currency, each in its currency and in all in the base one, with alerts and the movements of the month, each with what we owe whoever it names after it. The debt and loan movements of the people are added and edited here, in any currency, debt is moved between their debt and loan accounts (a *Debt/loan exchange*) or to another currency (*Change debt/loan currency*), and new people added to `creditors.yaml`. (The `Debt` menu has People, Services and Credit Cards.) |
| 🧾 **Services** | The services, in their own debt accounts `SeD` and `SeL`, with their base movements and monthly values, what was owed to them this month and in all, and what we owe them now, with the table of monthly values and the movements of `SeD` and `SeL`. The monthly values and the payments (*New service payment*) are added here, and the payments deleted. |
| 💳 **Credit Cards** | What we owe on each card (also in its currency, for a card in another one), what was charged and paid (card payments only) in the month, a chart of the monthly charges, the net owed over equity, and the movements of the month (charges included), each with what we owe on its card after it, and the installments of the statement of the month, made or still due, with a check of what was assigned to the statements against what was paid for them. The card payments are added and edited here, and so are the statement closing dates of each card for each month. |
| 🛒 **Cart** | Many movements at once: a purchase at a store on a date, paid from an account (in any currency), with its products in bags of a base movement (and installments, with a credit card). The carts are listed, edited and deleted here. See [Cart](#cart). |
| ✈️ **Trip** | The planned expenses of a trip, in any currency, against what was spent on it in the ledger. See [Trip](#trip). |
| 🧾 **Split** | Splits the tab of a get-together among you and up to 7 more, says who pays whom, settles what is paid now and creates the movements of your part, debts and loans included. See [Split](#split). |
| 🔍 **Audit** | Fill in the balances you checked by hand, without seeing pledger's, then compare them with the actual ones and, if you want, add a correction for each difference. |
| 🎯 **Budget** | Monthly budgets by loss base movement against what was spent, and saving goals tracking the balance of an account. See [Budget](#budget). |
| 📋 **Ledger** | Lists, adds, edits and deletes movements, with the balances of their accounts right after each one, filtered by month, account and base movement, by whether it can be edited here, and by a search (every word in its id, date, base movement, accounts, comment or amount; `"quote"` a phrase). Press `?` in any tab for its keyboard shortcuts (`/` search, `n` a new movement, `[` and `]` the month before and after). **Export CSV** downloads the movements shown, with those filters, as a CSV (`GET /ledger/export.csv`, with the same parameters as the tab). The **Debit** and **Credit** fields of every form, and the **Account** filter, group the accounts by currency (the base one first), then by type (the assets first, then the liabilities), with the equity ones last, and the **Base movement** filter and field group the base movements by result type, then the transfers. Its ⧉ button fills the form in with a movement, to add a similar one: nothing is saved until it is added, as a new movement. Conversions, debt movements and card payments are added in their own tabs instead. No movement, added or edited in any tab, is dated after the Sunday of this week (one later in this week is saved, with a warning). |
| 📦 **Data** | Exports every data file in one zip, at its path in `info/`, and imports such a zip back, replacing the data with its own. It lists the data files (each one downloads on its own) and the backups of the imports. See [Your data files](#-your-data-files). |
| ❓ **Help** | The concepts, explained for everyday users, in sections with an index and Previous and Next links, and a page for each tab (under *The tabs*), with the steps of what is done there and a link to it. |

A few things are shared across tabs:

- 🗓️ The **month filter** is shared by Ledger, Accounts, Results, People and Credit Cards, and
  remembered in a cookie.
- 🔮 In the Currencies tab, the months that haven't ended yet and the estimated ones are
  **projected**: dashed in the CPI chart and faded in the inflation one.
- 👁️ The **eye button** in the top bar replaces every amount with `******` until clicked
  again. The browser remembers the choice.
- 🌙 The **theme button**, next to it, switches between dark (a moon) and light (a sun) mode.
  Until clicked it follows the system's theme; then the browser remembers the choice.
- 🔗 The **ID** of a movement links to its other face: from the Ledger tab to its row in the tab
  that handles it (like the emoji of that tab), and from the Investments, Currencies, Debt and
  Credit Cards tabs back to the Ledger tab.
- ↕️ The bars of Accounts, Results, Investments and Debt have an **Expand all / Collapse all**
  toggle.
- ⏻ **Save & Quit**, in the top bar, saves what is left to save (the IDs of the rows added to the
  CSVs by hand) and stops the server, `make serve` included (on Windows, it also closes the window
  of `Start pledger.bat`). The page then says pledger has stopped, and the tab can be closed.
- 💲 Amounts are shown with a `$` symbol and two decimals. Set `PLEDGER_CURRENCY` (e.g. `ARS`)
  to use another one.

---

## 🗂️ Your data files

Everything lives in `info/`, relative to the current directory. Each path can be overridden
with an environment variable:

| File | Required | Override | Holds |
| --- | :---: | --- | --- |
| `accounts.yaml` | ✅ | `PLEDGER_ACCOUNTS` | The accounts |
| `result_types.yaml` | ✅ | `PLEDGER_BASE_MOVEMENTS` | Result types and base movements |
| `movements/ledger.csv` | ✅ | `PLEDGER_LEDGER` | The movements |
| `movements/conversion.csv` | | `PLEDGER_CONVERSIONS` | The conversions between the base currency and the other ones |
| `movements/investment.csv` | | `PLEDGER_INVESTMENT_MOVEMENTS` | The movements of the investments |
| `movements/interest.csv` | | `PLEDGER_INTEREST` | The interest on money of the regular accounts |
| `movements/prices.csv` | | `PLEDGER_PRICES` | The prices of the investments |
| `audits.csv` | | `PLEDGER_AUDITS` | The history of the audits |
| `budgets.csv` | | `PLEDGER_BUDGETS` | The monthly budgets |
| `goals.csv` | | `PLEDGER_GOALS` | The saving goals |
| `trips.csv` | | `PLEDGER_TRIPS` | The trips |
| `trip_items.csv` | | `PLEDGER_TRIP_ITEMS` | The planned expenses of the trips |
| `carts.csv` | | `PLEDGER_CARTS` | The carts of the Cart tab (their products are in `ledger.csv`) |
| `dashboard.yaml` | | `PLEDGER_DASHBOARD` | What each slot of the Dashboard tab shows (created when changing it) |
| `currencies.yaml` | ✅ | `PLEDGER_CURRENCIES` | Base and other currencies, with the debt and loan accounts of each one (with `base_currency.csv` and `currencies.csv` next to it) |
| `investment.yaml` | | `PLEDGER_INVESTMENTS` | The investments of each investment account |
| `creditors.yaml` | | `PLEDGER_CREDITORS` | Who the debt accounts are owed by or owe to: the people and the services |
| `credit_cards.yaml` | | `PLEDGER_CREDIT_CARDS` | The credit card accounts |
| `work.csv` | | `PLEDGER_WORK` | The work history, one row per month |
| `services.csv` | | `PLEDGER_SERVICES` | The monthly values of the services, a column per service |

On startup, `pledger-web` checks that every one of these files (and `base_currency.csv` and
`currencies.csv`) exists. With none of the required ones yet, it creates the starter data (see
[First start](#first-start)) and starts. Otherwise any missing ones are created, the YAMLs empty
and the CSVs with just their header. pledger then lists them and exits, so you can fill in the
required ones before you start it again.

pledger writes its files as UTF-8 text, and keeps the line endings it finds (`\n` or `\r\n`). On
Windows, a file open in another program, like Excel, can't be saved: pledger says so, and nothing
changes until it is closed. A file Excel saved in its own encoding doesn't load until saved again
as UTF-8 (e.g. from Notepad), and pledger names it.

**A value you don't know yet is `estimated`.** That reserved word goes in a cell of
`base_currency.csv`, `currencies.csv` or `services.csv` when there is definitely a value there,
but not its exact one yet. pledger estimates it, and replacing the word with the real value is
all it takes to correct it, in the Currencies and Services tabs or in the file:

| File | The estimate |
| --- | --- |
| `base_currency.csv` | Exactly the last known inflation. |
| `currencies.csv` | Exactly the last known value of the currency: no change, so no Foreign currency movements until the real one is known. |
| `services.csv` | The last known value of the service, grown by the inflation of each month since then, to the cent. |

There must be a known value before it: the ledger doesn't load otherwise. A date or month after the
last one of `base_currency.csv` takes its last inflation, and an estimated value of a currency
revalues nothing.

On startup, pledger adds the months and weeks missing from these three files, from their first row
up to the current month or week, as `estimated` (a week on its Monday, see [Work](#work)). Those
files are left as they are if they have no rows. In `currencies.csv`, only the currencies with an
earlier value get it, and in `services.csv` only the services with a value in the month before, as
an empty cell there means there is none. When a month ends and is still `estimated`, the
Currencies and Services tabs warn about it in the section that shows it. When a week ends without a
known value of a currency (still `estimated`, empty or without a row), the *Weekly values* of the
Currencies tab warn about it, naming each currency and each of its past weeks without one.

**The CSV stays the source of truth.** Adding a movement appends one line, deleting removes
one line, and the rest of the file is left byte-for-byte as it was. New accounts and base
movements are inserted at the end of their section in the YAML files (gains and losses under
their result type, transfers under `transfer`), leaving the rest of each file as it was.

**Export and import.** The Data tab (or `GET /api/data/export`) downloads every data file in one zip, `pledger-<date>.zip`, each one at its path in `info/` (e.g. `movements/ledger.csv`), whatever its `PLEDGER_*` path: unzipped as `info/`, it is a working data folder. Importing one (in the tab, or `POST /api/data/import` with the zip as `file`) replaces the data with that of the zip, all of it:

- It is only imported if it **loads as a whole**, as pledger would load it, in a folder of its own: else nothing changes, and the tab says what is wrong (e.g. an export from an older pledger, in a format this one no longer reads).
- The current data is saved first, as an export, to `backups/before-import-<date and time>.zip` next to `accounts.yaml`. Importing that backup undoes the import. The tab lists the backups.
- The data files missing from the zip are removed (the required ones of startup are created again, empty), so the data is exactly that of the zip. Its other entries, unknown, are left out, and a zip of the data folder itself (`info/accounts.yaml`...) works too.
- Then, like on startup, the rows without an id get theirs and the missing months and weeks are added as `estimated`.

**Undo and automatic backups.** Each change of the data made while pledger runs, from a page or
the API, is recorded: a toast offers to **undo** it, and the Data tab lists the last 20, the newest
undoable (or `POST /api/data/undo`). Undoing puts the files it changed back as they were, unless
something changed them since (e.g. by hand). The record is kept only while pledger runs; for the
rest, pledger also **backs up** the data on its own, to `backups/auto-<date and time>.zip`, when it
starts and with the first change of each day, if the data changed since the last one. It keeps
the last 20 of them; set `PLEDGER_BACKUPS_KEPT` to keep another number, or `0` for none. Importing
one goes back to its data.

**Every movement has an id that never changes**, shown in the Ledger tab and the API. The
rows of the four CSVs of movements keep theirs in a last `id` column: `L-1`, `L-2`… in
`ledger.csv`, `C-…` in `conversion.csv`, `I-…` in `investment.csv` and `M-…` in
`interest.csv`. **Pledger gives them itself**: on startup and whenever it adds a movement to a
CSV, every row without a valid id (one added by hand, or copied with another row's id) gets
the next number, appended to its line, and the column is added if missing. Leave the `id`
empty when adding rows by hand. The generated movements get theirs from what they come from:
`A-<account>` (initial amounts), `W-<month>-<week>` (salaries), `S-<service>-<month>-<week>` (services), `R-<account>-<date>`
(results of the accounts in other currencies) and `P-<account>-<investment>-<date>` (capital gains
and losses of a price of `prices.csv`, with `-<n>` for the n-th investment bought or sold that
date). `prices.csv` has no ids.

---

## 💡 Concepts

| Term | Meaning |
| --- | --- |
| **Account** | A place where money is kept or owed: an *asset*, a *liability* or *equity* (assets minus liabilities). |
| **Movement** | One ledger line: a date, a base movement, a debit account, a credit account and an amount. |
| **Base movement** | The category of a movement (e.g. `Basic - Food`). It can fix the debit or credit account. |
| **Result type** | A family of gain and loss base movements (e.g. *Operative*, *Taxes*). Each one names the result type right before it in its `after` (exactly one is `after: FIRST` and one `after: LAST`), in a single chain: pledger numbers them 1 to N in that order. |
| **Gain / Loss / Transfer** | A gain is credited to equity, a loss is debited from it, and a transfer moves money between your own accounts. |

---

## 📚 Reference

### Accounts

The top-level `built_in` key has the same sections as the rest of the file, with exactly the
five **built-in accounts**, which pledger needs and no other section has:

- `Fi` (asset): an intermediary between movements, like the conversions between two other
  currencies (see [Conversions](#conversions)). Usually with the `net_zero` check.
- `Eq` (equity): the only equity account.
- `SeD` (liability) and `SeL` (asset): the debt accounts of the services, what we owe them and
  what they owe us (see [Services](#services)).
- `Wo` (asset): the loan account of the companies of the work history, what they owe us of the
  salaries (see [Work](#work)).

The **debt and loan accounts of the people** are built-in too, but they are declared with their
currency, in `currencies.yaml` (see [Currencies and inflation](#currencies-and-inflation) and
[Debt](#debt)).

`Fi`, `SeD`, `SeL` and `Wo` are in the base currency. Every account but `Eq`, the investment ones
and the debt ones (`SeD`, `SeL` and `Wo` too) must set an `initial_amount`, in its currency (those
must not): that of a debt account is that of its creditors. Accounts also take these optional keys:

- `currency`: the base currency by default.
- `is_liquid`: `false` by default.
- `initial_date`: the initial week by default (see `previous_month` below), else the first date
  of the ledger. With a `previous_month`, it must be after its initial week.
- `checks`: a list of checks on the account balance at the end of each day of the ledger, with
  all the movements of the day summed. None by default.
  - `net_positive`: the balance is never negative.
  - `net_zero`: the balance is always 0.00, for accounts like an intermediary between
    movements that should never hold money.

  The ledger doesn't load if an account breaks a check, and a movement that would break one
  can't be added or deleted. The New account form can set one, and the Accounts tab shows them
  in its Checks column.

```yaml
previous_month: 2025-12
asset:
  Ca:
    description: ARS in physical safety deposit box
    is_liquid: true
    initial_amount: 400000.00
    checks:
    - net_positive
liability: null
built_in:
  asset:
    Fi:
      description: Ficticious balance as an intermediary between movements
      initial_amount: 0.00
      checks:
      - net_zero
    SeL:
      description: What the services owe us (they charge in advance)
    Wo:
      description: What the companies owe us (the salaries)
  liability:
    SeD:
      description: What we owe the services
  equity:
    Eq:
      description: Equity account
```

The optional top-level `previous_month` (`YYYY-MM`, a past month) is the last month left out of
the movements: an initial picture of the accounts. Its last week (a week belongs to the month of
its Thursday) is the **initial week**: the initial movements of the accounts are on its Monday,
and they are the only movements in it, so the movements and the salaries of the work history
start on the week after it, the first one of the next month. Accounts starting later set their
own `initial_date`, after the initial week. The values of the currencies in the initial week
revalue nothing until the first date of `currencies.csv` after it. Without a `previous_month`,
the ledger starts on the date of its first movement.

The Accounts tab groups their balances by currency or by liquidity. Its ✎ edits an asset or
liability account in its YAML, the built-in ones too (all but its name, type and currency), and
the accounts an investment account moves money with (see [Investments](#investments)).

### Audit

The Audit tab compares your asset and liability accounts with what you checked by hand. It lists
them without their balances, so you **fill them in blind**, each in the currency of the account. An
account left empty isn't audited, while a `0.00` is audited as zero.

Confirming shows each balance filled in next to the actual one at the end of today. Each difference
has a button to add a correction, which is optional: you can fix the difference yourself in your
data files instead. Investment accounts are compared too, but aren't corrected, because their
balance comes from their investments.

Each confirmation is saved as an audit in `audits.csv`, with the amounts of every account audited
as they were then, and listed in the **History** of the tab, newest first. A correction you accept
is marked in its audit, with its movement; if you later delete it from the ledger, it shows as
deleted. The amounts of past audits stay closed until you open them, as seeing them could influence
the balances you are filling in.

A correction is a movement dated today, in the ledger CSV, of one of these built-in base movements:

```yaml
built_in:
  result_types:
    Corr:   # or any other built-in result type, or a regular one (see Base movements and built-in movements)
      after: LAST   # the result type right before it, FIRST or LAST (see Result types)
      long_name: Corrections
      description: Results because of untracked movements that prompted balance corrections
      base_movements:
        gain:
          Correction (G): Money correction in favour of oneself
        loss:
          Correction (L): Money correction against oneself
```

The Ledger tab shows them with a 🔍 linking to their account, and can delete them.

### Budget

The Budget tab compares the budgets of a month with what was spent then. A budget is a monthly
amount for a loss base movement in the base currency, kept in `budgets.csv`. It holds from its
month on, until a later month of that base movement changes it, so past months keep the budget they
had. Stopping one writes a 0 from the month picked on, or removes it if it had no earlier budget.
Refunds aren't taken off what was spent, as they are gains of their own base movements.

A saving goal, in `goals.csv`, is a target in the currency of an asset account, optionally by a due
date. What is saved is the balance of that account today, so goals on the same account each count
all of it, and are flagged. With a due date, it shows what to save each month to get there.

Neither of them adds movements to the ledger, and saving a goal with the name of another updates it.

### Cart

The Cart tab adds many movements at once: a **cart** is a purchase at a store on a date, paid from an
account, kept in `carts.csv` (`id;date;store;account`). Its products go in **bags**: each bag has a
loss base movement of the Ledger tab and, if the cart is paid with a credit card, a number of
installments (see [Credit cards](#credit-cards)), shared by its products. Bags only organize the cart:
two of them may have the same base movement and installments.

Each product is a movement of `ledger.csv`: its bag's base movement from equity, crediting the account
of the cart, of its amount, on the date of the cart, its comment naming the store then the product
(e.g. `Coto: Milk`, or just the store without a product name). Its cart and bag are in an optional
`cart` column of `ledger.csv`, as `<cart id>/<bag number>`, added with the first one:

```csv
move_date;base_movement;acc_debit;amount;acc_credit;comment;id;installments;cart
2026-11-10;Basic - Food;Eq;1,200.00;Vi;Coto: Milk;L-1335;;1/1
2026-11-10;Basic - Fixed assets;Eq;90,000.00;Vi;Coto: Microwave;L-1337;3;1/2
```

- A cart is paid from an asset or liability account: not a built-in, investment or debt one. The base
  movement of each bag must take that account on its credit side.
- A cart paid from an account in **another currency** (say, a card in USD) has its amounts in that
  currency, with up to 4 decimals, like a loss of the Ledger tab (see *Gains and losses in another currency* in
  [Currencies and inflation](#currencies-and-inflation)):
  each product is a movement in the base currency, at the value of the currency on the date of the cart
  (the last one up to then), crediting `Fi`, with its own `Foreign currency - Sold` conversion out of the
  account, linked to it in `conversions.csv`. The tab shows the amounts in that currency and in the base
  one. Its bags can't be in installments, and a base movement with the account fixed on its credit side
  can't be used. Saving the cart again replaces its conversions; deleting it deletes them, and they
  aren't edited or deleted from the Currencies tab.
- Saving a cart adds or replaces all of its movements together, or none of them, and leaves the rest of
  the file as it was. Editing it keeps the line and ID of each product kept, appends the new ones and
  deletes those removed; deleting it deletes all of its movements.
- Its movements are only edited and deleted from the Cart tab: the Ledger tab shows them with a 🛒
  linking there. The tab warns about a movement whose date or account differs from its cart's (e.g.
  edited by hand), until the cart is saved again.

### Trip

The Trip tab plans a trip, in `trips.csv`, with its expenses, in `trip_items.csv`. Each expense has a
category and its own currency, and adds up in the base currency at today's value of it.

What was spent is the movements of the base movement picked for the trip, e.g. `Going out - Trips
(L)`, listed in the tab. As the ledger can date movements on the Monday of their week, they count
from the Monday of the week the trip starts to the first Monday after it ends, so with movements
dated by day a few days around the trip count too. Before it starts, the tab shows what to set
aside each month. Nothing here adds movements to the ledger, and saving a trip with the name of
another updates it, keeping its expenses.

### Split

The Split tab takes a get-together (a night out, a dinner...) with you and 1 to 7 more people to
the ledger, in three steps. Nothing is written until the last one.

**Step 1: What was meant vs What was paid.** One table: a column per person, named in its header
(*+* adds one, up to 7 besides you, and the *×* of its header removes it), and a row per item, with
its name, price and **base movement** (a loss one, that of your share: only needed for the items
you have a share in; a new row takes the one above), fronted by the people checked in it, evenly;
with *Percentages*, each row takes a percentage per person instead, none negative and adding up to
100%. Its last row is what each one actually put into the tab, which must add up to the items.
*Split* shows what each one fronts, put in and gets back, and the transfers that settle it:
whoever owes the most pays whoever is owed the most, until everyone is even, so there is at most
one transfer fewer than people. The amounts are split in cents, the ones left by rounding going
to the first people. Changing the table afterwards asks to split it again.

**Step 2: Settling differences.** The date and an optional description of the movements, the
account you paid from (only if you put something in), and for each transfer with you (the others
aren't yours) what is paid now, 0.00 by default, and the account it goes into (they pay you) or
comes out of (you pay them), only needed if it isn't 0.00. Each one is tagged as *In People* or
*New: added to People*, matching the names of the People tab ignoring case; a service or a company
can't be in a split.

**Step 3: Reflect with movements.** *Process all* lists the movements, checked like any other,
with Steps 1 and 2 locked: *Return to Settling* goes back to Step 2, and *Create movements*
creates them all together, adding the new people to `creditors.yaml` first (with nothing owed
before; if the movements can't be created, they aren't added either). With P what you put in and C
your share of the items:
- Your share of each item is a movement of its base movement. If P ≥ C, out of the account you
  paid from; else out of it up to P, then out of the debt account of the people (`De`) for what
  each one you owe paid for you, naming them, so an item can be in two movements.
- If P > C, a `Loan - Given` out of the account you paid from to each one who owes you.
- What is paid now is a `Loan - Collected` (they pay you) or a `Debt - Paid` (you pay them); the
  rest stays owed, in the People tab.

The comments are the description and the item (or the item), and the description (or `Split`)
for the debts and loans, naming who they are about first. `POST /api/split` takes Step 1, with the
shares of each item as numbers (1 or 0, or the percentages), and answers in cents, saving nothing.

### Base movements and built-in movements

A base movement is a dict (`description` and optional fixed `debit`/`credit` accounts) or just
its description. A side set to `INVESTMENT`, `CREDIT CARD` or `FOREIGN CURRENCY` (reserved
names) takes any investment, credit card or foreign currency account (in another currency, but
the investment ones) instead of a fixed one, and the forms only offer those there. So do
`DEBT ACCOUNT` and `LOAN ACCOUNT`, the debt or loan account of any currency, of the debt
movements (see [Debt](#debt)). The Accounts
tab marks the investment, credit card and debt accounts in its Special column.

A result type can set `employment: true`: its gains and losses rely on having a job, like the
salary and the taxes taken from it. Its losses are then left out of the expenses whose months equity
covers (the Results tab and the Dashboard), as they would stop with the job; the initial movements
are never counted there either.

```yaml
result_types:
  W Taxes:
    after: Taxes
    long_name: Work Taxes
    description: The taxes and tax returns of work
    employment: true
    base_movements:
      loss:
        Work - Income taxes:
          description: Income taxes taken from the salary
          credit: Wo
```

The top-level `built_in` key mirrors the rest of the file: its `result_types`, sharing their ids
with the other ones, next to a `transfer` section. Its base movements are reserved for pledger
itself. They can't be picked for a new movement in the Ledger tab, their movements can't be deleted
by hand (but those of the Investments, Debt and Credit Cards tabs, from there), and its result
types can't get new base movements. An entry of its `result_types` named like a regular result
type only has `base_movements`: built-in base movements of that regular one, like the corrections
in `Rest` (they count as its losses, also as expenses):

```yaml
built_in:
  result_types:
    Rest:   # a regular result type: only its built-in base movements
      base_movements:
        loss:
          Correction (L): Money correction against oneself
```

> [!NOTE]
> **Exception: investments.** The base movements of the built-in `Invest` result type (interest,
> broker fees...) and the built-in transfers with an `INVESTMENT` side (buying and selling
> investments...) can't be added or deleted from the Ledger tab or `/api/movements`, but they can
> from the Investments tab and `/api/investments/movements`. But for `Capital gains` and
> `Capital losses`: those are generated from the prices (see [Investments](#investments)).
> Their movements are kept in `movements/investment.csv` and `movements/interest.csv` (see
> [Investments](#investments)), never in `ledger.csv`.

The built-in gain `Foreign currency (G)` and loss `Foreign currency (L)` are required in the same way
(their side may also be `FOREIGN CURRENCY`) once an account in another currency has to be revalued (see
[Currencies and inflation](#currencies-and-inflation)). Their movements are generated, and
can't be in `ledger.csv`, just like the initial ones below, but they aren't hidden. So are the
built-in gain `Capital gains` and loss `Capital losses` (their side may also be `INVESTMENT`) once
an investment has to be revalued at a new price (see [Investments](#investments)).

The built-in gain `Initial (G)` and loss `Initial (L)` are required (with no fixed debit or
credit account, respectively). Every account with a non-zero initial amount gets one such
movement against equity, on its initial date. That of an account in another currency is at the
value of its currency on that date (the last one up to then, else its first one). These movements:

- are generated when the ledger is loaded, are never stored in `ledger.csv`, and can't be
  written there;
- count towards balances and equity;
- are left out of the movements, gains, losses, profit and result charts, unless the
  *Initial movements* filter (or the `initial` API parameter) is on.

### Currencies and inflation

`currencies.yaml` names the `base_currency` and the `other_currencies`, each with its
`description` and the two **debt accounts** of the people (see [Debt](#debt)), both mandatory: its `debt_account` (a liability:
what we owe in that currency) and its `loan_account` (an asset: what we are owed in it), each with
its `name` and `description` and the optional keys of the accounts of `accounts.yaml` but the
`currency` (that of the entry) and the `initial_amount` (that of their creditors, see
[Debt](#debt)). Their names can't be those of other accounts.

```yaml
base_currency:
  name: ARS
  description: Argentinean Pesos
  debt_account:
    name: De
    description: Money we owe (debts) in base currency
  loan_account:
    name: Lo
    description: Money owed to us (loans) in base currency
other_currencies:
  - name: USD
    description: US Dollar MEP
    debt_account:
      name: DeD
      description: Money we owe (debts) in USD
    loan_account:
      name: LoD
      description: Money owed to us (loans) in USD
```

`base_currency.csv` has the `monthly_inflation` of the base currency for each `month`, as a
percentage (the `%` is optional) or `estimated` (see [Your data files](#-your-data-files)), with
no month missing:

```csv
month;monthly_inflation
2026-01;2.90%
2026-02;2.90%
```

From it, pledger builds a **daily customer price index (CPI)**. The CPI is 100 at the end of the
day before the first month, and each month's inflation compounds evenly over its days. So on
the month's last day, the CPI has grown by the whole month's inflation. On day `d` of `n`, it
is the previous month's CPI times `(1 + inflation) ** (d / n)`.

The Currencies tab lists it as **Inflation by month**, newest first, and sets it with its form (✎ on a
row edits it; the API has `GET` and `PUT /api/currencies/inflation`), so there is no need to edit the
file: at most to fill in many months at first. A month left empty is `estimated`, the same as the last
known one, until its real inflation is set. The form starts on the first month still estimated, and a
new month is the one after the last (or before the first), as none can be missing. `base_currency.csv`
is where pledger keeps it, so don't delete it: as with the other data files, each change can be undone,
and is in the automatic backups.

The Currencies tab also shows the share of equity in the accounts in other currencies, valued
in the base currency.

`currencies.csv` has, for each `date`, the value of each other currency in the base one, one
column each (no other columns). Values must be positive and dates can't repeat. An empty cell
is a date without that value, and `estimated` one yet to be known (see
[Your data files](#-your-data-files)). Without other currencies, the file is optional.

The Currencies tab shows it as its **Weekly values**, newest first, and sets them with the *New
week* form (✎ on a row edits it; the API has `GET` and `PUT /api/currencies`): saving replaces the
row of that date, else the one of its week with no known value (the `estimated` row added on
startup), else adds it in date order. The form starts on the first week without a known value of
some currency, and *Fill in the last known values* fills it in. Turning an estimate into a known
value is all it takes for pledger to make the Foreign currency movements of that date (see below).

```csv
date;USD;USC
2026-01-05;1504.7200;1504.7200
2026-01-12;1473.0600;1473.0600
```

The Currencies tab charts each other currency's **nominal** value in the base one next to its
**real** value: deflated by the daily CPI, in the base currency of its last date with a CPI.

**Gains and losses in another currency.** In the Ledger tab (and `POST /api/movements`), the amount
of a gain or loss of an account in another currency, a credit card too, is in that currency. At its
value on that date (the last one up to then), pledger adds the movement in the base currency through
`Fi`, and the `Foreign currency - Sold` or `Bought` conversion between `Fi` and the account, linked to
it like the ones of the investments (see [Investments](#investments)): deleting one deletes both, and
their date and amount can't be edited. A base movement with that account fixed can't go through `Fi`:
it is a single row of the amount in the base currency. Transfers stay in the base currency. Once
such an account is picked, the form names its currency in the prefix and label of the amount (*Amount
in USD*, up to 4 decimals, like a conversion), with a note of how the Ledger gets it. Its ⧉
button fills the form in with the account and the amount in its currency.

#### Conversions

Buying or selling another currency is a **conversion**, kept in `movements/conversion.csv`
instead of `ledger.csv`, with the amount in each currency:

```csv
move_date;base_movement;acc_debit;amount_base_currency;acc_credit;comment;amount_other_currency
2026-01-12;Foreign currency - Bought;BMD;17,293.72;Fi;;11.7400
2026-01-12;Foreign currency - Sold;Fi;7,645.18;BMD;;5.1900
```

Each one is between an account in the base currency and one in another currency (`comment` is
optional, and other columns are kept). The ledger gets it as a movement of
`amount_base_currency`. They are added and deleted from the Currencies tab and
`/api/conversions`, and the file is created with the first one.

Conversions are of these built-in transfers, for every other currency: `Foreign currency -
Bought` debiting the account in the other currency, or `Foreign currency - Sold` crediting it.
The Currencies tab picks it from the currency sold and the one bought, so they can't be added
from the Ledger or Investments tabs.

Selling one other currency for another (e.g. USC for USD), or moving one between two of its
accounts (e.g. USD for USD), is a **cross conversion**, through the
built-in `Fi`: a `Foreign currency - Sold` of the currency sold into it, right followed by a
`Foreign currency - Bought` of the one bought out of it, both of the amount sold at the value of
its currency on that date (in `currencies.csv`, the last one up to then), so `Fi` is left as it
was. The Currencies tab adds them from its form, and marks both rows with ⇄ and the ID of the
other one; they are edited and deleted together. Two such rows added by hand count as one too.

```yaml
built_in:
  transfer:
    Foreign currency - Bought:
      description: Buying of foreign currency with base_currency
      debit: FOREIGN CURRENCY
    Foreign currency - Sold:
      description: Selling of foreign currency for base_currency
      credit: FOREIGN CURRENCY
```

#### Results of the other currencies

The accounts in other currencies hold their balance in the base currency in the ledger, but
pledger also follows it **in their currency**: the conversions with their
`amount_other_currency`, its initial amount, in its currency, and every other movement at the
value of the currency on its date, the last one up to then (or its first one, if none). At the
end of each date of `currencies.csv`, from its first movement on, each one is **revalued**: a
`Foreign currency (G)` or `Foreign currency (L)` movement against equity, to the cent, brings its
balance in the base currency to its balance in its currency at that value. Investment accounts
are left out: their capital gains and losses already do that. The debt and loan accounts in other
currencies are revalued too, like any other liability or asset in that currency: what is owed in
them stays as it is in their currency, so a revaluation is about no one (see [Debt](#debt)).

### Investments

Investment accounts are the asset accounts listed as top-level keys in `investment.yaml`. Under
its `investments` key, each one maps its investments to their `type` and initial `quantity`, or
just to their type (with no initial quantity). An initial quantity needs an initial price, in `movements/prices.csv` with
`previous_month` as its date: the initial amount of the investment is its quantity at that price,
and the account's initial amount is the sum of those amounts. A quantity can't go below 0.

```yaml
BMI:
  balance_accounts:
  - BM
  - BMC
  investments:
    T:
      type: stock
      quantity: 65.00
    GOOGL: stock
```

The type is one of `public_bond`, `private_bond`, `mutual_fund`, `etf`, `forex`, `stock`,
`derivative` and `fixed_term`.

**Which accounts it moves money with.** The optional `balance_accounts` are the only regular
accounts a movement of the investment account can have on its other side, in any CSV and tab.
Without the key, it can be any of them; with an empty list, none. The built-in accounts (`Fi`,
`Eq` and the debt and loan accounts) and the other investment accounts are never left out, so they aren't listed, while
credit cards are regular accounts. A movement in another currency that goes through `Fi` must
still pick one of them: it is the account of the money that counts. They are set in the *Moves
money with* field of the account in the Accounts tab (✎) or here by hand; an account it already
has movements with can't be left out. The form of the Investments tab only lists them once an
investment (or its account) is picked, also for its dividends and broker fees, whose movements
have no investment account on their sides: those aren't checked. It leaves out the built-in
accounts too, but the one a movement being edited already has (e.g. `Fi`).

**How movements change the investments.** The movements of the investment base movements,
but the interest on money, are kept in `movements/investment.csv`, with the columns of
`ledger.csv` plus the `quantity` and the `investment`:

```csv
move_date;base_movement;acc_debit;amount;acc_credit;quantity;investment;comment
2026-01-12;Investment - Bought;BMI;1,494,988.65;BM;27.00;OC01Q;
2026-01-12;Broker fees;Eq;2,261.18;BM;;OC01Q;
```

The investment it names, in the investment account on either side, gets its amount and
quantity on a debit, and loses them on a credit. The file is created when adding the first one.

- The investment is required when a side is `INVESTMENT`.
- The quantity is required for `Investment - Bought`, `Investment - Sold`, `Stock split (More)`
  and `Stock split (Less)`, and no other base movement can have one.
- A movement of an investment account names one of its investments: one in `investment.yaml`
  or only in the ledger. Add a new one first, with its type (and optionally its initial quantity
  and price), in the *New investment* form of the Investments tab (or `POST /api/investments`).
- An investment that is only in the ledger has no type until it is added to `investment.yaml`.
  The Investments tab warns about these, and its *New investment* form gives them their type.
- The tab lists the investments held, with their last price (amount over quantity), their
  results, the `Broker fees` as a share of their total result (when positive) and a totals row,
  and lists the ones no longer held apart.

**Prices and capital gains.** An investment is held at its last price, and its capital gains and
losses are never written by hand: pledger generates them (`Capital gains` debiting the investment
account, `Capital losses` crediting it, against equity) whenever an investment gets a new price:

- **From `movements/prices.csv`**, with the price of one unit of an investment of an investment
  account on some dates, as often as you like, for some or all of them. At the end of that date
  (after its movements), the investment is revalued at it: its quantity at that price minus its
  amount, to the cent. Rows with `previous_month` as their date are the initial prices instead.

  ```csv
  date;account;investment;price
  previous_month;BMI;T;12,490.00
  2026-03-16;BMI;T;13,560.00
  ```

- **From `Investment - Bought` and `Investment - Sold`**: their amount over their quantity is a
  price too. Right before the movement, the quantity held is revalued at it, so what is left after
  a partial sale has that price as well.

A revaluation with no quantity held, or that changes nothing, generates no movement. The
Investments tab lists the generated ones among the investment movements (not editable), and its
*Update prices* section, at the bottom, adds the prices typed in for the investments held, on a
shared date (or `POST /api/investments/prices`, one at a time), one per investment and date at most.
Those left blank are ignored, and in that section those that wouldn't change the amount held by a
cent are left out, with no row in `prices.csv` nor movement. Either all the others are added or, if
any is invalid, none. `prices.csv` is created with the first one.

**Capital repayments.** A `Capital repayments` movement pays back a part of the capital of an
investment (e.g. a bond): it lowers its amount, and so its price, but never its quantity. It must
have the **percentage of the original capital** it repays, typed in whatever its amount and price,
in the optional `repaid` column of `investment.csv`, added with the first one. pledger tracks the
percentage left: 100 minus what the repayments add up to, which can't go over it.

- What was repaid before the first movement of an investment here is the optional `repaid` key of
  its entry in `investment.yaml` (from 0 to under 100), also set in the *Capital already repaid*
  section of the Investments tab, which lists the bonds held. It changes no amount.

  ```yaml
  MR43O:
    type: private_bond
    repaid: 37.5
  ```

- A repayment of **all the capital left** closes the investment. The form says so before adding it,
  and with it goes an `Investment - Sold` of its whole quantity for 0.00, which first revalues what
  was left of its amount at a price of 0.00, as a capital gain or loss. The sale has the id of the
  repayment in the optional `linked` column of `investment.csv`: deleting either one deletes both,
  and only their comments can be edited. The investment can't have later movements that change its
  quantity or capital.

In the form, the **All** button of a sale fills in the quantity held, and that of a repayment the
percentage left (in `POST /api/investments/movements`, `repaid`).

A free side (neither fixed nor `INVESTMENT`) of an investment base movement can't be an
investment account, in the form or in `investment.csv`. What pays for an investment bought, gets
the money of one sold, or gets its dividends or pays its fees is another account (e.g. `Fi`).
So only the `INVESTMENT` sides change the investments.

**Results per investment.** The gains and losses naming an investment, except stock splits,
are totalled per investment and base movement, whatever their other account. They are counted
in the investment account on a side, if any, else in the one with an investment of that name.
For each investment, held or not, and overall, the Investments tab shows:

- its **net capital gains**: the gains and losses with an `INVESTMENT` side, e.g.
  `Capital gains` minus `Capital losses`, which add up over time whatever is bought or sold;
- the total of each other one (`Dividends & Interest`, `Broker fees`...);
- the **total result**: all of them, losses subtracted, plus the net interest on money.

**Interest on money.** The interest earned and paid on the money of a regular account (e.g.
`MP`), with no investment involved, is kept in `movements/interest.csv`: the account, never an
investment one, and only one with an `interest_frequency` (`weekly` or `monthly`, in the accounts YAML or
the Accounts tab; none by default), and the amount, **positive if earned, negative if paid**.

```csv
move_date;acc_debit;amount;comment
2026-01-05;MP;21,697.40;
2026-01-12;St;-1,500.00;Overdraft
```

Earned interest is an `Interest on Money (G)` movement debiting the account, and paid interest
an `Interest on Money (L)` one crediting it, against equity: both built-in base movements are
required for the rows that use them. The Investments tab adds and deletes them like the other
investment movements, totals them in their own section, by account (every account with an interest
frequency, and only those) and month by month, and adds
their net (its *Net interest on money* card) to the total result. The interest of an
investment is one of its results instead (e.g. `Dividends & Interest`, in `investment.csv`).

It also charts the total invested and the total result at each month end, and warns about
the movements naming an investment of no investment account. For every account of `interest.csv`,
it warns about each week already ended without a row of that account, from the week of its first one
on, or about each calendar month for a `monthly` one; a row of `0.00` is enough for a week (or month)
with no interest. Each week or month it names links to the investment movement form, filled in with
its `Interest on Money (G)` debiting the account, in its currency, dated the Monday of the week or the
last day of the month, so only the amount is left to enter.

**Broker fees and other currencies.** The form of the Investments tab (or `POST
/api/investments/movements`, with `currency` and `fees`) adds what takes several rows:

- `Dividends & Interest`, `Investment - Bought` and `Investment - Sold` have an optional **Broker
  fees** field, which adds a `Broker fees` movement of the same investment, out of the same account.
- The **Currency** is that of the amount and the fees, at its value in `currencies.csv` on that date
  (the last one up to then), and picking an account picks its currency. In another currency, with an
  account in another currency, the movements of `investment.csv` are in the base currency through
  `Fi`, and a `Foreign currency - Sold` conversion takes the money out of that account into `Fi`
  (with the fees), or a `Foreign currency - Bought` one brings it in (without them). If the account
  is in a third currency, its amount is what the base amount is worth in it. With an account in the
  base currency no conversion is needed, and an interest on money stays in its own account.

Those rows only balance `Fi` together, so the conversion lists their ids in an optional `linked`
column of `conversion.csv`, added with the first one. Deleting any of them, from any tab, deletes
them all, and their amounts can't be edited: delete them and add them again.

### Debt

The **debt accounts** track what we owe someone and what they owe us, one account per kind of
creditor and role:

| Who | Debts (a liability: what we owe) | Loans (an asset: what we are owed) | Tab |
| --- | --- | --- | --- |
| People | the `debt_account` of each currency | the `loan_account` of each currency | People |
| Services | `SeD` | `SeL` | [Services](#services) |
| Companies | (none) | `Wo` | [Work](#work) |

Every currency has the two debt accounts of the people, both built-in, declared in
`currencies.yaml` (see [Currencies and inflation](#currencies-and-inflation)). Below, `De` and `Lo`
are those of the base currency, and `DeD` and `LoD` those of the USD. `SeD`, `SeL` and `Wo` are
built-in accounts of `accounts.yaml`, in the base currency (see [Accounts](#accounts)). They all
share `creditors.yaml` (optional: without it, they have no creditors but the companies), which has
up to two top-level sections, `people` and `services`, mapping who we have debts with to the initial
amount: **positive if we owe them, negative if they owe us**. A name can only be in one section,
and each one is only in the accounts of its kind.

Instead of the amount, a name can map to its `amount` and its `expected` role:

| `expected` | Meaning |
| --- | --- |
| `creditor` | We should owe them, or nothing. |
| `debtor` | They should owe us, or nothing. |
| `null` | No expectation. |

Without `expected`, people have no expected role, services are expected to be creditors and
companies debtors. The expected role is also **the accounts they are in**, of their kind: a
creditor only in the debt accounts, a debtor only in the loan accounts, and someone with no expected
role in all of them. E.g. a service that charges in advance (the rent) is expected to be a debtor,
in `SeL`, and one that charges afterwards (the gas) a creditor, in `SeD`.

```yaml
people:
  Dad: 0.00
services:
  Rent:
    amount: 0.00
    expected: debtor
    base_movement: Rent - Base
```

The People tab adds someone to `people` with its *New person* form (or `POST /api/debt/people`,
with `name`, `amount` and `expected`), creating the file if missing: their initial amount (0 by
default) and expected role, which the amount must not contradict. Their name must not be taken by
anyone else, a service or a company included, not even in another case.

The companies aren't in the file: every company of `work.csv` is a company, always a debtor (in
`Wo`), with an initial amount of 0, and can't be in another section. The initial amounts are in
the base currency: that of someone in both accounts of their kind is in the debt one (`De`, `SeD`)
if we owe them and in the loan one (`Lo`, `SeL`) if they owe us. The initial amount of each account
is the sum of its initial amounts; those of the people in the other currencies start at 0. Either
balance can have the other sign (e.g. paying more than we owed).

**Who a movement counts for.** The ledger movements with a debt account on either side add to
whoever of that account is named in their `comment`: as a whole word, ignoring case, the
earliest name there, and the longest one if several start there. A credit is more that we owe
them, and a debit is less, in the currency of the account: its `amount_other_currency` (see below),
else its amount at the value of the currency on that date. A movement naming only someone of another
debt account is unassigned, and the People tab warns about it (e.g. a payment of the rent in `De`
instead of `SeL`).

The **debt movements** are those of four built-in transfers, which the People, Services and Work
tabs need under `transfer` in the `built_in` section:

```yaml
built_in:
  transfer:
    Debt - Incurred:   # we owe more
      description: Debt incurred by oneself
      credit: DEBT ACCOUNT
    Debt - Paid:       # we owe less
      description: Debt paid by oneself
      debit: DEBT ACCOUNT
    Loan - Given:      # we are owed more
      description: Loan given to another person
      debit: LOAN ACCOUNT
    Loan - Collected:  # we are owed less
      description: Loan repaid by another person
      credit: LOAN ACCOUNT
```

They are only added from their tabs (or `/api/debt/movements`), each naming who it is about first
in the comment, who must be of the account: a person in the debt accounts of the people, a service
in `SeD` or `SeL`, a company in `Wo`. The **People** tab adds, edits and deletes those of the people,
picking one of them in two steps (Debt, then Incurred or Paid; Loan, then Given or Collected), with
only the debt accounts of the people on the side of its debt account and never a debt or loan
account on the other one (see *Exchanges and currency changes* below). Its form asks who of its account the movement
is about (so never an expected debtor for a debt, or an expected creditor for a loan). The Ledger tab
shows them with a 👥 linking there. The services are paid from the [Services](#services) tab (`Debt -
Paid` in `SeD`, `Loan - Given` in `SeL`), and the salaries received from the [Work](#work) tab (`Loan -
Collected` from `Wo`): each tab lists the movements of its accounts and deletes them, and the Ledger tab
links them there.

**Debts and loans in other currencies.** The form picks the debt or loan account of any currency
(`DEBT ACCOUNT` and `LOAN ACCOUNT` take any of them, those of the services and companies too, see [Base movements](#base-movements-and-built-in-movements)).
Its *Amount* is in the currency of the other account, and when the two accounts are in different
currencies it also asks for the *Amount in* the currency of the debt account: the movement was
**converted when it was made**, at the rate of those two amounts (e.g. paying a USD debt with
pesos). The debt account follows its amount exactly, in the `amount_other_currency` column of
`ledger.csv` (added with the first one), and the other account its own:

- With both accounts in the base currency, it is a single row, as usual.
- With the debt account in another currency and the other one in the base currency, it is a
  single row of the amount in the base currency, with the amount of the debt account in its
  `amount_other_currency`.
- With the other account in another currency, the same one or not, it goes through `Fi`, with a
  `Foreign currency - Sold` or `Bought` conversion of its amount linked to the movement (see
  [Investments](#investments)): the row is of the amount of the debt account if it is in the base
  currency, else of the amount of the other account at the value of its currency on that date,
  with that of the debt account in its `amount_other_currency`.

What a debt account in another currency is worth in the base one changes with its currency: it is
**revalued** like any account in another currency (see [Results of the other
currencies](#results-of-the-other-currencies)), and the Currencies tab follows it once it has
movements. So whatever a movement paid over or under the value of the currency then is a `Foreign
currency` result of its next date of `currencies.csv`, while what is owed in it stays as it was. The
debt accounts never take conversions of their own, and a gain or loss of one in another currency
in the Ledger tab is in its currency too, a single row with its `amount_other_currency`.

**Exchanges and currency changes.** Debt moves between the debt and loan accounts of the people
with two forms of their own in the People tab (or `POST /api/debt/exchanges` and
`/api/debt/currency-changes`), as the debt movement form never has one on both sides:

- **Debt/loan exchange**: between two debt or loan accounts of the same currency, or two people of
  one, picking the account and who of it of each side. What we owe whoever is on the *Debit* side
  goes down (in a loan account, what they owe us goes up), and what we owe whoever is on the
  *Credit* side goes up (what they owe us goes down): e.g. Mum paying Dad what she owed us (`De`
  for Dad, `Lo` for Mum), or what we owe Dad passing to Mum (`De` for both).
- **Change debt/loan currency**: what is owed with someone in one currency, changed to another at a
  rate of its own, from a debt account to the debt account of another currency (or a loan account to
  a loan account): a debt stays a debt, and a loan a loan. It asks for the amount in each currency,
  and each account follows its own. Only shown with debt accounts in more than one currency.

Each is a pair of debt movements of the four built-in transfers above against `Fi`, one about each
side, each naming its person first in the comment (with what it was, like `Dad: exchange with Mum
in Lo` or `Dad: changed to ARS`), so each account adds it to them. Their rows name each other in
the `linked` column of `ledger.csv` (added with the first pair): they are deleted together, and
editing one only changes who it is about, its comment and its amount in another currency. Both rows
are of the same amount in the base currency, so `Fi` balances: that of the accounts, if they are in
the base currency, else of the amount at the value of its currency on that date (of the amount
changed from, in a currency change between two other currencies), with the amount in each account
in another currency in its `amount_other_currency`. Like any debt movement in another currency, what
that was worth over or under the value of the currencies then is a result of their next
revaluations.
`/api/debt/movements` takes the amount of the debt account as `amount_debt`. When editing, *Amount*
is the one in the ledger, in the base currency, and that of a debt account in another currency is
required.

**Set remaining as Difference.** A new debt movement can settle what would remain with whoever it
is about: e.g. paying 90 of a debt of 100 and forgetting about the other 10. The form then shows
their balance now, after the movement, and the `Difference (G)` (what we owed them) or
`Difference (L)` (what they owed us) it adds, in the same date and with the same comment, to leave
them at 0.00 in that account (a debt account for a debt, a loan account for a loan) in all the
ledger, in its currency. Both rows are added together, or none of them, and nothing is added
if nothing remains. It needs these built-in base movements of any built-in result type but
`Invest`, against the equity account:

```yaml
built_in:
  result_types:
    Corr:
      after: LAST   # the result type right before it, FIRST or LAST (see Result types)
      long_name: Corrections
      description: Results because of corrections and differences
      base_movements:
        gain:
          Difference (G): Money difference in favour of oneself
        loss:
          Difference (L): Money difference against oneself
```

A Difference can't be edited, and is deleted from the People or Ledger tabs, on its own: deleting the
movement it came with leaves it there. The Ledger tab shows the ones of the debt accounts with a 👥 linking to the People tab. `/api/debt/movements` takes it as `remaining_as_difference`, and
answers with the `difference` added.

Like Accounts, the People tab shows everyone as of the end of the month picked, only the people
(the services are in the Services tab, and the companies in the Work tab). It lists them in a table
per currency, each with what we owe them in its debt and loan accounts and in both, in that
currency: everyone in the base currency, and in another one only whoever its movements named (a
table without anyone isn't shown). The cards and bars add up what we owe everyone in the base currency, at the value of the other currencies at the end of that month (or
today, for all time), and the movements naming no one are unassigned. It alerts when there is unassigned debt (listing it by
comment), when a movement names someone of another debt account, and when anyone is in the
opposite role to the expected one. It also lists the movements of the debt accounts in the month picked, the initial
ones included, with whoever each one names, and the **Who** filter shows only the movements of
one of them (or of no one).

### Credit cards

Credit card accounts are the top-level keys of `credit_cards.yaml`. They are set like the
accounts of `accounts.yaml`, with a `description`, an `initial_amount` and the optional
`currency` and `initial_date`, but they aren't listed there. They are always liquid
liabilities, and can't be investment or built-in accounts.

```yaml
Vi:
  description: Visa Credit Card from Santander
  initial_amount: 57236.80
```

**Statement closing dates.** A card may list the `closing_dates` of its statements, a
YYYY-MM month to its date, in that month or the next one, each later than the one before. The
Credit Cards tab shows them in a table of the months of a year (rows) by card (columns), and sets (or unsets) them there. A month
without one is autocompleted: it is the last one set before it, as many months later (or the 1st
of the month after, if that month hasn't its day: after a 31st of January, the 1st of March in
February, then the 31st of March), or the last day of the month for a card without any set
before it.

The *Charged per month* and *Paid per month* charts of the tab follow them: a charge counts in
the first statement closing on or after its date (so a charge after the closing date counts in
the next month), and its installments one a statement from that one on, each still due until its
statement closes. Everything else, the results included, counts the charge in the month of its
date, like any other movement. So does the *Movements (includes Charges)* table, while the
*Installments* table below it lists the installments of the statement of the picked month (both
by the *Credit card* filter too).

```yaml
Vi:
  description: Visa Credit Card from Santander
  initial_amount: 57236.80
  closing_dates:
    2026-01: 2026-01-29
    2026-06: 2026-06-25
```

A card in another `currency` is followed in that currency, like the other accounts in other
currencies (see [Results of the other currencies](#results-of-the-other-currencies)), and the Credit
Cards tab shows what is owed on it in that currency too. Charges are added in the card's currency in the Ledger tab (see
[Currencies and inflation](#currencies-and-inflation)).

**Paying a card in another currency.** Its debt is paid in its currency: the *Paid in the card's
currency* field says how much, and the card follows that amount exactly. The *Amount* is in the
currency of the other account:

- In the card's currency, that is the only amount needed. It goes through `Fi`, at the value of the
  currency on that date: a `Foreign currency - Sold` conversion linked to the payment (see
  [Investments](#investments)).
- In the base currency, *Paid in the card's currency* is required, and the payment is a single
  row, with that amount in the `amount_other_currency` column of `ledger.csv`, added with the first
  one. What it paid over or under the value of the currency is a `Foreign currency` result on the
  next date of `currencies.csv`.
- In a third currency, it is required too, and goes through `Fi` like the first case.

`POST /api/credit-cards/payments` takes it as `amount_card`, and a payment of such a card without it
is refused. The form shows *Paid in the card's currency* only once the debit and credit accounts
picked are in different currencies. When editing a payment, *Amount* is the one in the ledger, in the
base currency, and the field is always shown for such a card. A surplus works the same way.

The **card payments** and **surpluses** (negative payments: money the card gives back) are
those of two built-in transfers, which the Credit Cards tab needs under `transfer` in the
`built_in` section:

```yaml
built_in:
  transfer:
    Credit card - Payment:
      description: Payment of a credit card balance
      debit: CREDIT CARD
    Credit card - Surplus:
      description: Surplus of a credit card balance (a negative payment)
      credit: CREDIT CARD
```

They are added, edited and deleted from the Credit Cards tab only (or
`/api/credit-cards/payments`), picking the base movement, the card and the other account. The Ledger tab
shows them with a 💳 linking there. The **Credit card** filter, next to the month one, shows the whole tab for one card (all but the statement closing dates).

**Statement.** Each payment or surplus says which statement (`YYYY-MM`) it is of, kept in an
optional `statement` column of `ledger.csv`, added with the first one. The form asks for it,
starting with the last statement the card closed before the date of the payment (its closing date
shown under it), since with a card closing mid-month the month a payment is of isn't always the one
its date suggests. The API takes it as `statement`, optional: a payment without one (as the older
ones) is of the last statement closed before its date. The movements show it next to the comment.

**Installments.** A movement of the Ledger tab crediting a credit card can be in **installments**
(1 by default, up to 120), kept in an optional `installments` column of `ledger.csv`, added with the
first one (empty is 1). The card is charged the whole amount on its date all the same; the
*Paid per month* chart of the Credit Cards tab splits it into its installments, one a month from its
date on, striping the ones still due. A charge to a card in another currency that goes through `Fi`
can't be in installments.

The Credit Cards tab warns about the cards with a negative balance (more paid than charged),
which is rare and may be an error. It also charts what was charged to them in each month (their
credits, without the payments) and the net owed on them over equity at each month end. It lists
the movements of the cards in the month picked, the initial ones included.

**Assigned vs paid.** The tab also checks, as of today, that what was assigned to the closed statements
of each card (the installments billed in each, less the card's other debits in it, such as a charge
given back, and the initial amount) was paid, but for the last
statement while nothing was paid for it. That is the same as what is owed on the card being what is
still to pay of its statements. It warns about a card where they differ by a unit or more, and lists
its statements, each with what was assigned to it against what was paid for it (the card payments set to it,
and those without a statement after it closed, up to the next closing), with the difference and its
running total; the initial amount comes first, against what was paid before the first closing. Where the running total jumps and stays, a charge
is likely missing or wrong, a payment is, or the initial amount leaves out the installments still
to come of charges made before the ledger starts. A card in another currency isn't checked, since
the value of its currency moves its balance.

### Services

The services (the `services` section of `creditors.yaml`) are how the charges that repeat are
owed: **monthly values**, kept in `services.csv`, a row per month and a column per service, named
after it. They have their own debt accounts, the built-in `SeD` (what we owe them) and `SeL` (what
they owe us), of `accounts.yaml` (see [Accounts](#accounts)), and each service is owed its values in
**its account**: `SeL` if it is expected to be a debtor (it charges in advance), else `SeD`. Each
service has the base movement it is owed with in its `base_movement`: a loss (not built-in) whose
credit side is free or its account. Several services can share one. A service without a
`base_movement` has no column, and only counts the movements of `SeD` and `SeL` naming it.

```yaml
services:
  Rent:  # paid in advance: in SeL
    amount: 0.00
    expected: debtor
    base_movement: Rent - Base
  Gas:  # paid afterwards: in SeD
    amount: 0.00
    base_movement: Rent - Basic services
```

```csv
month;Rent;Gas
2026-02;800,000.00;13,504.61
2026-03;800,000.00;
```

- Each value is that month's. An empty cell is nothing, `estimated` a value yet to be known (see
  [Your data files](#-your-data-files)), and a month has one row at most.
- The value is split equally between the weeks of its month, on their Mondays, like the salaries
  (a week belongs to the month of its Thursday, see [Work](#work)). This is the only frequency.

Each one is a generated movement of its service's base movement, from equity crediting its account, its
comment naming the service first, so it adds to what we owe the service. They are owed **up to today** (none dated after it, so future months
can be filled in ahead), never before the first date of the ledger or in the previous month, and
can't be edited by hand: the Ledger tab shows them with a 🧾 linking to the Services tab. Pay a
service with the *New service payment* form of the Services tab, a `Debt - Paid` in `SeD` (in
advance, a `Loan - Given` in `SeL`): pick the service and month, and the account it was paid from (in
the base currency, not a debt account). A known value of the month fills in the amount; paying
another amount leaves the value as it is, so the difference stays with the service, to balance
later. A month whose value isn't known (estimated or empty) asks for the amount paid, and *Make this
amount the value of the month* saves it as its value, no longer estimated. The payment's comment
names the service and the month (`Rent: payment of 2026-02`).

The Services tab lists the services, with each one's account, base movement, value this month, what was owed
this month and in all, and what we owe each service now, and shows the monthly
values as a table. Its form adds a month (by default the one after the last, with a *Fill in from*
button for the last month's values) or, for an existing month, replaces it, with a field per
service; each month's ✎ button loads it into the form. `PUT /api/services` sets a single value.
New months go in month order, and a column missing from the file is added with its first value. It
also lists the movements of `SeD` and `SeL`, the values owed and the payments, filtered by service
(or the ones naming none), each with what we owe that service after it; the payments are deleted
there (× of their row), and the Ledger tab links them there with a 🧾. It warns about the movements
of `SeD` and `SeL` naming no service. The file is created with the first month.

### Work

The Work tab reads the work history from `work.csv`, one row per month, in order:

```csv
Month;Company;Position;Work - Salary Main;Received payment date;Taxes - Income (L);Taxes - Pension
2024-09;Acme;Acme Sr;4291295.67;2024-10-03;100,000.00;79,334.45
2024-10;;;;;;
2024-11;Globex;GX Dev;3165000.42;;250,000.00;220,405.42
```

- **No month can be missing.** A month without a job is a row with no company, position or
  salary.
- `Work - Salary Main` is the gross salary, required for a worked month.
- **Every other column is a deduction** of the gross salary, named after its base movement:
  taxes, contributions, fees... The **net salary** is the gross one minus them all, so they
  can't add up to more than it. Empty cells are 0.
- The `Received payment date` column is optional. It is added when a date is first entered.
- The companies and their job positions come from the rows. The **current job** is the one of
  the month of this week (the month of its Thursday, see *Salaries* below), if it isn't a gap:
  a new job listed for later months only becomes the current one once its first week comes.

The tab shows the gross, deducted and net salary of each month, and how this year's gross salary
gets to the net one through each deduction. Its form adds a month right after the last one (or
right before the first one) or, for an existing month, replaces it. It has a field for each
deduction column; add a new deduction as a column of `work.csv`. Its *Fill in from* button fills
the form in with the company, position and salaries of the last month (not its month or received
payment date), in the browser only. Each row's ✎ button loads it into the form. Only the first and last
months can be deleted. The file is created if missing.

**Salaries.** The gross salary of each worked month is in the ledger **week by week**, from the
first date of the ledger on up to this week: months listed ahead are in the Work tab, but their
salaries only reach the ledger week by week as their weeks come. Weeks go from Monday to Sunday, and each one belongs to the month
with at least 4 of its days (the month of its Thursday), so a month has 4 or 5 weeks. The gross
salary is split equally between them, to the cent (the cents left over go to the first weeks),
as a `Work - Salary Main` movement on each Monday.

- `Work - Salary Main` must be a gain debiting `Wo`, the built-in loan account of the companies
  (see [Accounts](#accounts)), so that the company owes the salary until it's paid.
- Its comment names the company first (e.g. `Galicia (GAL DS): week 2/5 of 2026-01`), so a debt
  account attributes it to the company (see [Debt](#debt)).
- These movements are generated when the ledger is loaded, like the initial ones: they can't be
  added by hand or be in `ledger.csv`. Editing a month of the Work tab updates them.

**Deductions.** Each deduction of a month is split between the same weeks the same way, as a
movement of its base movement on each Monday, next to the salary's. It credits the debit account
of `Work - Salary Main`, `Wo`, so that the company owes the net salary.

- The base movement of a deduction must be a non-built-in loss with a fixed debit account
  (e.g. `Eq`), and no fixed credit account other than `Wo`.
- Unlike the salary's, these base movements can still be used by hand in `ledger.csv`, e.g. for
  taxes paid outside of work. Don't record a deduction there too, or it counts twice.

**What the companies owe.** Below the work history, the Work tab shows what each company owes in
`Wo` (its net salaries minus what it paid) and what it paid in all, and the movements of `Wo` but
the generated salaries and deductions, each with what its company owes after it. Its *Salary
received* form adds a company's payment: a `Loan - Collected` crediting `Wo` (see [Debt](#debt)),
into an account in the base currency that isn't a debt account, filled in with what the company
picked (the current job's, by default) owes. The payments are deleted with the × of their row, and
the Ledger tab links them there with a 💼.

---

## 🛠️ Development

```sh
make install   # editable install with the web and dev extras
make test      # pytest with coverage
make lint      # ruff check --fix
make serve     # run the app with auto-reload
make build     # build the package
```

GitHub Actions runs the tests and the linter on Linux and Windows, with Python 3.10 and 3.13
(`.github/workflows/tests.yml`). The `.bat` files are checked out with Windows line endings,
which `cmd` needs, whatever the system (`.gitattributes`): edit them from WSL as usual.

## 📜 License

[GPL-3.0](LICENSE)
