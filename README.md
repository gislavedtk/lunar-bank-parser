# Lunar Bank Statement Parser

Parse PDF bank statements (Kontoutdrag) from [Lunar Bank](https://lunar.app) into structured JSON or CSV.

Built for Swedish business accounts but works with any Lunar statement.

## Why?

Lunar's PDF statements look like tables but aren't — they're just positioned text. Standard PDF-to-text extraction merges the **Belopp** (amount) and **Saldo** (balance) columns together, producing garbage like `290 198,93 kr-128,63 kr` instead of two separate values.

This parser uses **word-level coordinate extraction** via [pdfplumber](https://github.com/jsvine/pdfplumber) to read the exact x-position of each word on the page, cleanly separating the columns.

## Features

- Extracts all transactions with date, title, amount, and running balance
- Handles foreign currency transactions (USD, EUR, PLN, etc.)
- Handles multi-line transactions (wrapped balances, multi-line titles)
- Extracts account metadata (IBAN, account number, period, closing balance)
- Outputs JSON (with summary stats) or CSV

## Install

```bash
pip install pdfplumber
```

## Usage

```bash
# JSON to stdout
python3 lunar_parser.py statement.pdf

# CSV to stdout
python3 lunar_parser.py statement.pdf --csv

# Write to file
python3 lunar_parser.py statement.pdf -o transactions.json
python3 lunar_parser.py statement.pdf --csv -o transactions.csv
```

## JSON output

```json
{
  "account": {
    "company_name": "Company AB",
    "account_number": "97103345831",
    "iban": "SE07971000000971033458XX",
    "swift": "LUNADK2B",
    "period_from": "2026-01-01",
    "period_to": "2026-03-26",
    "closing_balance": 267511.43
  },
  "transactions": [
    {
      "date": "2026-03-25",
      "title": "746029210324",
      "amount": 15260.5,
      "balance": 267511.43,
      "foreign_amount": null,
      "foreign_currency": null
    },
    {
      "date": "2026-03-24",
      "title": "OPENROUTER, INC",
      "amount": -128.63,
      "balance": 290198.93,
      "foreign_amount": -13.56,
      "foreign_currency": "USD"
    }
  ],
  "summary": {
    "total_transactions": 489,
    "total_debits": -817753.93,
    "total_credits": 1044337.33,
    "unique_counterparties": 231
  }
}
```

## As a library

```python
from lunar_parser import extract_transactions

account_info, transactions = extract_transactions("statement.pdf")

for tx in transactions:
    print(f"{tx.date}  {tx.title:<30}  {tx.amount:>12.2f} SEK")
```

## How it works

Lunar PDF statements have 4 visual columns:

| Datum | Titel | Belopp | Saldo |
|-------|-------|--------|-------|

The parser:

1. Uses `pdfplumber.extract_words()` to get each word's x/y coordinates
2. Classifies words into columns based on x-position thresholds
3. Groups words into visual rows based on y-position proximity
4. Merges continuation rows (wrapped balances, foreign currency lines) into their parent transaction
5. Converts Swedish number formats (`15 260,50 kr`) to floats

## Supported formats

- Foreign currency transactions with original amount (USD, EUR, GBP, PLN, NOK, DKK, CHF, etc.)
- Multi-line transactions where balance or amount wraps to the next line
- Multi-line titles (e.g., "KLARNA BANK AB / Tretti")
- Statement periods of any length (tested with 1-month and 5-month statements, up to 20 pages)

## Note on dates

The PDF statement uses **Bokföringsdatum** (booking date) — the banking day when the transaction is registered. This can differ by 1 day from the transaction date shown in Lunar's CSV export or app. Both refer to the same transaction; the dates just represent different events.

## License

MIT
