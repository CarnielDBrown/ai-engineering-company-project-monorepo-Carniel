"""Generate the fictional supplier-contract PDF corpus and 12-month CSV.

Use an API environment with the optional test extra installed. Every billing
identity below is synthetic and uses the reserved .invalid domain.
"""

from __future__ import annotations

import csv
import json
import random
from datetime import date, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from supplier_contracts import CONTRACTS, SUPPLIERS

OUTPUT = Path(__file__).resolve().parent / "supplier_contract_fixtures"
SERIES = [
    ("HC-S01", "Disposable consultation kit", "kit", "USD", 3.20, 14000, 4.5),
    ("HC-S02", "Disposable consultation kit", "kit", "USD", 3.05, 0, 0.0),
    ("HC-S03", "Basic metabolic panel", "test", "USD", 18.00, 2500, 7.0),
    ("HC-S04", "Basic metabolic panel", "test", "USD", 17.20, 0, 0.0),
    ("HC-S05", "Disposable consultation kit", "kit", "GBP", 2.70, 3500, 0.0),
    ("HC-S06", "Basic metabolic panel", "test", "GBP", 14.50, 700, 2.0),
    ("HC-S07", "Medical interpreting", "minute", "USD", 1.95, 9000, 0.0),
]
BILLING = {
    "CT-HC-01": ("Fictional Contact One", "billing-one@example.invalid", "TEST-ACCOUNT-0001"),
    "CT-HC-02": ("Fictional Contact Two", "billing-two@example.invalid", "TEST-ACCOUNT-0002"),
    "CT-HC-03": ("Fictional Contact Three", "billing-three@example.invalid", "TEST-ACCOUNT-0003"),
    "CT-HC-04": ("Fictional Contact Four", "billing-four@example.invalid", "TEST-ACCOUNT-0004"),
}


def months_ending(current: date) -> list[date]:
    end = date(current.year, current.month, 1)
    result = []
    year, month = end.year, end.month
    for _ in range(12):
        result.append(date(year, month, 1))
        month -= 1
        if month == 0:
            month, year = 12, year - 1
    return list(reversed(result))


def main() -> None:
    today = date.today()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    supplier_by_id = {supplier["id"]: supplier for supplier in SUPPLIERS}
    contracts = []
    for contract in CONTRACTS:
        expiry = today + timedelta(days=contract["expiry_days"])
        notice = expiry - timedelta(days=contract["notice_days"])
        contracts.append({key: value for key, value in contract.items() if key not in {"expiry_days", "notice_days"}} | {
                         "expiry_date": expiry.isoformat(), "notice_deadline": notice.isoformat()})
        contact, email, bank_reference = BILLING[contract["id"]]
        clauses = [
            f"1. Parties. HealthCore Digital and {supplier_by_id[contract['supplier_id']]['name']} enter fictional agreement {contract['id']}.",
            f"2. Term. Expires {expiry.isoformat()}.",
            f"3. Notice. Non-renewal notice is due {notice.isoformat()}, {contract['notice_days']} days before expiry.",
            f"4. Price cap. {contract['cap_percent']}% annual cap; CPI applies where stated in contract records.",
            f"5. Exit. {contract['exit_terms']}.",
            f"6. Data protection. {contract['agreement']}.",
            f"7. Annual value. {contract['currency']} {contract['annual_value']:,.2f}.",
            f"8. Billing details (fictional only). {contact}, {email}, account reference {bank_reference}.",
        ]
        path = OUTPUT / "contracts" / f"{contract['id']}.pdf"
        path.parent.mkdir(parents=True, exist_ok=True)
        styles = getSampleStyleSheet()
        story = [Paragraph(escape(
            f"Fictional Supplier Contract {contract['id']}"), styles["Title"]), Spacer(1, 0.2 * inch)]
        for clause in clauses:
            story.extend(
                [Paragraph(escape(clause), styles["BodyText"]), Spacer(1, 0.12 * inch)])
        SimpleDocTemplate(str(path), pagesize=letter).build(story)

    (OUTPUT / "manifest.json").write_text(json.dumps({"loaded_on": today.isoformat(), "annual_us_cpi_percent": 2.9,
                                                      "gbp_to_usd": 1.27, "suppliers": SUPPLIERS, "contracts": contracts}, indent=2) + "\n", encoding="utf-8")
    rng = random.Random(90210)
    with (OUTPUT / "price_history.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["supplier_id", "product", "unit",
                        "currency", "month", "unit_price", "monthly_volume"])
        for supplier_id, product, unit, currency, base, volume, final_delta in SERIES:
            for index, month in enumerate(months_ending(today)):
                change = final_delta / \
                    100 if index == 11 else (
                        0 if index == 10 else rng.uniform(-0.01, 0.01))
                writer.writerow([supplier_id, product, unit, currency, month.strftime(
                    "%Y-%m"), f"{base * (1 + change):.4f}", volume])
    print(f"Wrote fictional supplier contract fixtures to {OUTPUT}")


if __name__ == "__main__":
    main()
