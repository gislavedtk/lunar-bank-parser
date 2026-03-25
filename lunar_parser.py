#!/usr/bin/env python3
"""
Lunar Bank Statement Parser

Parses PDF bank statements (Kontoutdrag) from Lunar Bank A/S into structured data.
Works with any Lunar business or personal account.

Uses word-level coordinate extraction from pdfplumber to reliably separate
the Belopp (amount) and Saldo (balance) columns, which plain text extraction
merges together — making regex-based parsing unreliable.

Usage:
    python3 lunar_parser.py <pdf_path>                  # Print JSON to stdout
    python3 lunar_parser.py <pdf_path> --csv             # Print CSV to stdout
    python3 lunar_parser.py <pdf_path> --csv -o out.csv  # Write CSV to file
    python3 lunar_parser.py <pdf_path> -o out.json       # Write JSON to file
"""

import pdfplumber
import re
import json
import csv
import io
import argparse
from dataclasses import dataclass, asdict
from typing import Optional


# Column boundary: Belopp ends at x1≈471, Saldo starts at x0≈498
# Anything with x0 < 490 ending in "kr" is Belopp; x0 >= 490 is Saldo
SALDO_X_THRESHOLD = 490

# Foreign currency pattern: "-13.56 USD", "+393.37 USD", "-5293.88 PLN"
FOREIGN_RE = re.compile(r'^([+-]?[\d.,]+)\s*(USD|EUR|GBP|NOK|DKK|PLN|CHF|SEK|JPY|CNY|CAD|AUD|HUF|CZK|TRY|HRK|RON|BGN|ISK)$')


@dataclass
class AccountInfo:
    company_name: str
    address: list[str]
    vat_number: str
    account_name: str
    account_number: str
    iban: str
    swift: str
    period_from: str
    period_to: str
    print_date: str
    closing_balance: Optional[float] = None
    earned_interest: Optional[float] = None


@dataclass
class Transaction:
    date: str
    title: str
    amount: float
    balance: float
    foreign_amount: Optional[float] = None
    foreign_currency: Optional[str] = None


def parse_sek(text: str) -> float:
    """Parse Swedish-formatted amount like '+15 260,50 kr' -> 15260.5"""
    cleaned = text.strip()
    cleaned = re.sub(r'\s*kr\s*$', '', cleaned)
    cleaned = cleaned.replace(' ', '').replace('\xa0', '').replace('+', '').replace(',', '.')
    return round(float(cleaned), 2)


def parse_date(date_str: str) -> str:
    """Convert DD.MM.YYYY to ISO YYYY-MM-DD."""
    d, m, y = date_str.strip().split('.')
    return f"{y}-{m}-{d}"


def extract_account_info(full_text: str) -> AccountInfo:
    """Extract account metadata from the concatenated PDF text."""
    print_date_m = re.search(r'Utskriftsdatum:\s*(\d{2}\.\d{2}\.\d{4})', full_text)
    period_m = re.search(r'Transaktioner från\s+(\d{2}\.\d{2}\.\d{4})\s+till\s+(\d{2}\.\d{2}\.\d{4})', full_text)
    acct_m = re.search(r'Kontonummer:\s*(\d+)', full_text)
    iban_m = re.search(r'IBAN:\s*(\S+)', full_text)
    swift_m = re.search(r'SWIFT:\s*(\S+)', full_text)
    name_m = re.search(r'(Mitt konto|Sparkonto|Företagskonto)', full_text)
    vat_m = re.search(r'Momsregistreringsnummer:.*?\n(\d{10})', full_text)
    closing_m = re.search(r'Saldo\s+\d{2}\.\d{2}\.\d{4}\s+([\d\s]+,\d{2})\s*kr', full_text)
    interest_m = re.search(r'Totalt intjänad ränta:\s*([\d\s]+,\d{2})\s*kr', full_text)

    # Extract company name and address from the header block.
    # The header layout places company info on the left and bank info on the right,
    # but pdfplumber merges them into single lines. We extract what we can.
    company_name = ''
    address_lines = []
    header_lines = []
    for line in full_text.split('\n'):
        if 'Transaktioner från' in line:
            break
        header_lines.append(line)

    # Company name: look for "AB" pattern in the Information/Konto block
    for line in header_lines:
        # Match lines containing company names (typically "Firma AB" format)
        m = re.search(r'(\S[\w\s&åäöÅÄÖ]+\s+AB)\b', line)
        if m and not company_name:
            candidate = m.group(1).strip()
            # Skip "Lunar Bank A/S" or similar bank names
            if 'Lunar' not in candidate and 'Bank' not in candidate:
                company_name = candidate
                break

    # If no AB found, try extracting from the first content line after "Information"
    if not company_name:
        for line in header_lines:
            if 'Information' in line or 'Konto' in line:
                continue
            stripped = line.strip()
            # Skip known bank/header lines
            if any(kw in stripped for kw in ['Lunar Bank', 'Hack Kampmanns', 'DK-8000', 'CVR:', 'lunar.se', 'support@', '+46']):
                continue
            if stripped and not stripped.startswith('Kontonummer') and not stripped.startswith('IBAN'):
                company_name = stripped.split('Mitt konto')[0].split('Kontonummer')[0].strip()
                if company_name:
                    break

    # Address: extract street and postal code lines
    for line in header_lines:
        # Street lines (Swedish street patterns — suffixes like Långgatan, Storgatan)
        if re.search(r'(gatan|vägen|gränd|plan\b|torget|allén|stigen|gården|platsen)\s', line, re.IGNORECASE):
            clean = re.split(r'\s+(IBAN|Kontonummer)', line)[0].strip()
            if clean and clean not in address_lines:
                address_lines.append(clean)
        # Postal code + city (Swedish format: 5 digits + city)
        if re.match(r'\s*\d{3}\s?\d{2}\s+\S', line):
            clean = re.split(r'\s+(SWIFT|lunar|support)', line, flags=re.IGNORECASE)[0].strip()
            if clean and clean not in address_lines:
                address_lines.append(clean)

    return AccountInfo(
        company_name=company_name,
        address=address_lines,
        vat_number=vat_m.group(1) if vat_m else '',
        account_name=name_m.group(1) if name_m else '',
        account_number=acct_m.group(1) if acct_m else '',
        iban=iban_m.group(1) if iban_m else '',
        swift=swift_m.group(1) if swift_m else '',
        period_from=parse_date(period_m.group(1)) if period_m else '',
        period_to=parse_date(period_m.group(2)) if period_m else '',
        print_date=parse_date(print_date_m.group(1)) if print_date_m else '',
        closing_balance=parse_sek(closing_m.group(1) + ' kr') if closing_m else None,
        earned_interest=parse_sek(interest_m.group(1) + ' kr') if interest_m else None,
    )


def _extract_rows_from_page(page) -> list[dict]:
    """
    Extract structured rows from a single page using word coordinates.

    Returns list of dicts with keys: date, title, amount, balance, foreign.
    Each row corresponds to one visual row in the PDF.
    """
    words = page.extract_words(keep_blank_chars=True)
    if not words:
        return []

    # Find the header "Datum1" to know where transactions start
    header_y = None
    for w in words:
        if w['text'].startswith('Datum'):
            header_y = w['top']
            break
    if header_y is None:
        return []

    # Group words below the header by approximate y-position (within 3 units = same row)
    tx_words = [w for w in words if w['top'] > header_y + 5]
    if not tx_words:
        return []

    # Sort by top position
    tx_words.sort(key=lambda w: (w['top'], w['x0']))

    # Group into visual rows (words within 3 y-units of each other)
    rows = []
    current_row = [tx_words[0]]
    for w in tx_words[1:]:
        if abs(w['top'] - current_row[0]['top']) <= 3:
            current_row.append(w)
        else:
            rows.append(current_row)
            current_row = [w]
    rows.append(current_row)

    # Parse each row into structured data
    parsed_rows = []
    for row_words in rows:
        row_words.sort(key=lambda w: w['x0'])

        # Classify each word by column based on x-position
        date_parts = []
        title_parts = []
        amount_parts = []
        balance_parts = []
        foreign_parts = []

        for w in row_words:
            text = w['text'].strip()
            if not text:
                continue

            x0 = w['x0']

            # Date column: x0 < 110
            if x0 < 110:
                date_parts.append(text)
            # Saldo column: x0 >= threshold
            elif x0 >= SALDO_X_THRESHOLD:
                balance_parts.append(text)
            # Belopp column: ends in "kr" or is a foreign currency, and x0 > 400
            elif x0 > 400:
                # Check if foreign currency
                if FOREIGN_RE.match(text):
                    foreign_parts.append(text)
                else:
                    amount_parts.append(text)
            # Title column: everything else (x0 ~120-400)
            else:
                title_parts.append(text)

        parsed_rows.append({
            'date': ' '.join(date_parts),
            'title': ' '.join(title_parts),
            'amount': ' '.join(amount_parts),
            'balance': ' '.join(balance_parts),
            'foreign': ' '.join(foreign_parts),
        })

    return parsed_rows


def extract_transactions(pdf_path: str) -> tuple[AccountInfo, list[Transaction]]:
    """Extract all transactions from a Lunar bank statement PDF."""
    all_rows = []
    full_text_parts = []

    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            full_text_parts.append(page.extract_text() or '')
            all_rows.extend(_extract_rows_from_page(page))

    full_text = '\n'.join(full_text_parts)
    account_info = extract_account_info(full_text)

    # Filter out footer rows and non-transaction rows
    def is_footer(row):
        t = row['date'] + ' ' + row['title']
        return any(kw in t for kw in [
            'Bokföringsdatum', 'Räntedatum', 'Avgift:', 'Sida ',
            'Saldo ', 'Totalt intjänad', 'Räntan uppdaterades',
        ])

    all_rows = [r for r in all_rows if not is_footer(r)]

    # Group rows into transactions.
    # A transaction starts with a row that has a valid date (DD.MM.YYYY).
    # Subsequent rows without a date are continuations (balance or foreign currency).
    date_re = re.compile(r'^\d{2}\.\d{2}\.\d{4}$')
    transactions = []
    current_tx = None

    for row in all_rows:
        if date_re.match(row['date'].strip()):
            # Save previous transaction
            if current_tx is not None:
                transactions.append(current_tx)
            # Start new transaction
            current_tx = {
                'date': row['date'].strip(),
                'title': row['title'],
                'amount': row['amount'],
                'balance': row['balance'],
                'foreign': row['foreign'],
            }
        elif current_tx is not None:
            # Continuation row — merge missing fields
            if row['amount'] and not current_tx['amount']:
                current_tx['amount'] = row['amount']
            if row['balance'] and not current_tx['balance']:
                current_tx['balance'] = row['balance']
            if row['foreign']:
                current_tx['foreign'] = row['foreign']
            if row['title'] and not current_tx['title']:
                current_tx['title'] = row['title']

    # Don't forget the last transaction
    if current_tx is not None:
        transactions.append(current_tx)

    # Convert to Transaction objects
    result = []
    for tx in transactions:
        if not tx['amount'] or not tx['balance']:
            continue

        foreign_amount = None
        foreign_currency = None
        if tx['foreign']:
            fm = FOREIGN_RE.match(tx['foreign'].strip())
            if fm:
                foreign_amount = round(float(fm.group(1).replace(',', '.')), 2)
                foreign_currency = fm.group(2)

        result.append(Transaction(
            date=parse_date(tx['date']),
            title=tx['title'],
            amount=parse_sek(tx['amount']),
            balance=parse_sek(tx['balance']),
            foreign_amount=foreign_amount,
            foreign_currency=foreign_currency,
        ))

    return account_info, result


# --- Output ---

def to_json(account_info: AccountInfo, transactions: list[Transaction]) -> str:
    return json.dumps({
        'account': asdict(account_info),
        'transactions': [asdict(t) for t in transactions],
        'summary': {
            'total_transactions': len(transactions),
            'total_debits': round(sum(t.amount for t in transactions if t.amount < 0), 2),
            'total_credits': round(sum(t.amount for t in transactions if t.amount > 0), 2),
            'unique_counterparties': len(set(t.title for t in transactions if t.title != 'Avgift')),
        }
    }, ensure_ascii=False, indent=2)


def to_csv(transactions: list[Transaction]) -> str:
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['Date', 'Title', 'Amount (SEK)', 'Balance (SEK)', 'Foreign Amount', 'Foreign Currency'])
    for t in transactions:
        writer.writerow([t.date, t.title, t.amount, t.balance, t.foreign_amount or '', t.foreign_currency or ''])
    return output.getvalue()


# --- CLI ---

def main():
    parser = argparse.ArgumentParser(description='Parse Lunar Bank PDF statements (Kontoutdrag)')
    parser.add_argument('pdf_path', help='Path to the Lunar bank statement PDF')
    parser.add_argument('--csv', action='store_true', help='Output as CSV instead of JSON')
    parser.add_argument('-o', '--output', help='Output file path (default: stdout)')
    args = parser.parse_args()

    account_info, transactions = extract_transactions(args.pdf_path)

    if args.csv:
        result = to_csv(transactions)
    else:
        result = to_json(account_info, transactions)

    if args.output:
        with open(args.output, 'w', encoding='utf-8') as f:
            f.write(result)
        print(f"Wrote {len(transactions)} transactions to {args.output}")
    else:
        print(result)


if __name__ == '__main__':
    main()
