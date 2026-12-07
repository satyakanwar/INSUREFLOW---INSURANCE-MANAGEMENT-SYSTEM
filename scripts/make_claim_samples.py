"""Create sample claim documents (text PDFs) for trying the AI claim assessment (ADR-019). No extra packages needed.

    python scripts/make_claim_samples.py --patient "Priya Sharma" --hospital "City Care Hospital, Pune" \
        --admit 2026-11-20 --discharge 2026-11-23 --amount 85000

Writes to var/claim-samples/:
  1-discharge-summary.pdf   2-final-bill.pdf   3-payment-receipt.pdf     (a complete hospitalisation claim)
  4-bill-wrong-total.pdf    (items do not add up to the total -> BILL_ARITHMETIC warning)
  5-other-patient-bill.pdf  (a different patient's name -> PATIENT_MATCH warning)
  6-ci-diagnosis-certificate.pdf, 7-ci-biopsy-report.pdf   (for a CRITICAL_ILLNESS claim)
Each run uses a new bill/receipt reference (--ref), so the files never count as duplicates of earlier uploads.
Sample data only: never upload real medical documents to a test system.
"""

import argparse
import secrets
from datetime import date
from pathlib import Path


def make_pdf(lines: list[str]) -> bytes:
    def esc(t: str) -> str:
        return t.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    ops = ["BT", "/F1 11 Tf", "15 TL", "50 800 Td", *(f"({esc(line)}) Tj T*" for line in lines), "ET"]
    stream = "\n".join(ops).encode("latin-1", "replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--patient", required=True, help="exactly as the insured member's name on the policy")
    p.add_argument("--hospital", default="City Care Hospital, Pune")
    p.add_argument("--admit", type=date.fromisoformat, required=True)
    p.add_argument("--discharge", type=date.fromisoformat, required=True)
    p.add_argument("--amount", type=int, default=85000, help="bill total in rupees (the claimed amount)")
    p.add_argument("--diagnosis", default="Acute appendicitis")
    p.add_argument("--out", default="var/claim-samples")
    p.add_argument("--ref", default=secrets.token_hex(3).upper(), help="bill/receipt reference; new each run so files are unique")
    a = p.parse_args()

    d = lambda x: x.strftime("%d/%m/%Y")  # noqa: E731
    room, surgeon = round(a.amount * 0.35), round(a.amount * 0.45)
    registration = 1000
    medicines = a.amount - room - surgeon - registration
    head = [a.hospital, ""]
    bill = [
        *head,
        "FINAL BILL",
        f"Bill No: CCH/2026/{a.ref}",
        f"Patient Name: {a.patient}",
        f"Date of Admission: {d(a.admit)}",
        f"Date of Discharge: {d(a.discharge)}",
        "",
        f"Room charges {room}.00",
        f"Surgeon fees {surgeon}.00",
        f"Medicines {medicines}.00",
        f"Registration charges {registration}.00",
        "",
        f"Grand Total: {a.amount}.00",
    ]
    other = "Sanjay Gupta" if a.patient != "Sanjay Gupta" else "Rahul Verma"  # a different patient for file 5
    files = {
        "1-discharge-summary.pdf": [
            *head,
            "DISCHARGE SUMMARY",
            f"Patient Name: {a.patient}",
            f"Date of Admission: {d(a.admit)}",
            f"Date of Discharge: {d(a.discharge)}",
            f"Diagnosis: {a.diagnosis}",
            "Procedure: laparoscopic surgery under general anaesthesia",
            "Condition at discharge: stable",
            "Dr. A. Kulkarni, MS (General Surgery)",
        ],
        "2-final-bill.pdf": bill,
        "3-payment-receipt.pdf": [
            *head,
            "PAYMENT RECEIPT",
            f"Receipt No: R-{a.ref}",
            f"Received with thanks from {a.patient}",
            f"Amount Received: {a.amount}.00",
            f"Date: {d(a.discharge)}",
        ],
        "4-bill-wrong-total.pdf": [
            line.replace(f"Bill No: CCH/2026/{a.ref}", f"Bill No: CCH/2026/{a.ref}W").replace(
                f"Grand Total: {a.amount}.00", f"Grand Total: {a.amount + 15000}.00"
            )
            for line in bill
        ],
        "6-ci-diagnosis-certificate.pdf": [
            *head,
            "MEDICAL CERTIFICATE",
            f"Ref: MC-{a.ref}",
            f"This is to certify that {a.patient} was examined by me on {d(a.admit)}.",
            f"Patient Name: {a.patient}",
            "Diagnosis: Carcinoma of the breast, stage II",
            f"Date of diagnosis: {d(a.admit)}",
            "Dr. S. Rao, MD (Oncology)",
        ],
        "7-ci-biopsy-report.pdf": [
            *head,
            "HISTOPATHOLOGY REPORT",
            f"Lab No: HP-{a.ref}",
            f"Patient Name: {a.patient}",
            "Specimen: core biopsy, left breast",
            "Diagnosis: Invasive ductal carcinoma, grade 2",
            f"Reported on: {d(a.admit)}",
            "Dr. M. Iyer, MD (Pathology)",
        ],
        "5-other-patient-bill.pdf": [line.replace(a.patient, other).replace(f"CCH/2026/{a.ref}", f"CCH/2026/{a.ref}P") for line in bill],
    }
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, lines in files.items():
        (out / name).write_bytes(make_pdf(lines))
    print(f"Wrote {len(files)} files to {out.resolve()}")
    print(f"Claim: {a.patient}, {a.hospital}, admitted {a.admit}, discharged {a.discharge}, claimed {a.amount}")
    print(f"Expected with files 1-3: PARTIAL, {a.amount - registration} (registration charges {registration} are non-payable)")


if __name__ == "__main__":
    main()
