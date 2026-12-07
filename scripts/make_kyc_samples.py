"""Create FAKE sample ID documents for trying the AI KYC check (ADR-020). Every file says "SAMPLE - NOT A REAL ID".

    python scripts/make_kyc_samples.py --name "Ravi Kumar" --dob 1988-04-15

Writes to var/kyc-samples/ plus README.txt listing the "last 4" to type for each file. Each run makes NEW fake numbers
(use --fixed for the fixed ones below), so several test accounts are not flagged as the same person:
  1-pan-ok.pdf                    PAN       last 4: 234X  -> should be VERIFY
  2-aadhaar-masked-ok.pdf         AADHAAR   last 4: 5246  -> VERIFY
  3-aadhaar-unmasked.pdf          AADHAAR   last 4: 5246  -> sent back: "upload a masked Aadhaar"
  4-passport-expired.pdf          PASSPORT  last 4: 4567  -> sent back: expired
  5-driving-licence-ok.pdf        DRIVING_LICENCE last 4: 2345 -> VERIFY
  6-pan-other-name.pdf            PAN       last 4: 234X  -> REJECT recommendation (name / date of birth mismatch)
  7-pan-edited.pdf                PAN       last 4: 234X  -> flagged: made with an image editor
  8-not-an-id.pdf                 PAN       last 4: 234X  -> sent back: "this is not a PAN card"
Numbers are well-known dummy values or masked, not real IDs. No photos, emblems or logos. Never upload real IDs to a test system.
"""

import argparse
import secrets
import string
from datetime import date
from pathlib import Path

SAMPLE = "SAMPLE - NOT A REAL ID - FOR TESTING ONLY"


def make_pdf(lines: list[str], producer: str | None = None) -> bytes:
    def esc(t: str) -> str:
        return t.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    ops = ["BT", "/F1 12 Tf", "16 TL", "50 800 Td", *(f"({esc(line)}) Tj T*" for line in lines), "ET"]
    stream = "\n".join(ops).encode("latin-1", "replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    if producer:
        objects.append(b"<< /Producer (" + producer.encode() + b") >>")
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    info = " /Info 6 0 R" if producer else ""
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R{info} >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


_D = [list(map(int, r)) for r in ["0123456789", "1234067895", "2340178956", "3401289567", "4012395678",
                                   "5987604321", "6598710432", "7659821043", "8765932104", "9876543210"]]  # fmt: skip
_P = [list(map(int, r)) for r in ["0123456789", "1576283094", "5803796142", "8916043527", "9453126870",
                                   "4286573901", "2793806415", "7046913258"]]  # fmt: skip
_INV = [0, 4, 3, 2, 1, 5, 6, 7, 8, 9]


def _digits(n: int) -> str:
    return "".join(secrets.choice(string.digits) for _ in range(n))


def fake_aadhaar() -> str:
    """12 digits with a valid Verhoeff check digit (format only; not a real Aadhaar)."""
    body = secrets.choice("23456789") + _digits(10)
    c = 0
    for i, ch in enumerate(reversed(body)):
        c = _D[c][_P[(i + 1) % 8][int(ch)]]
    return body + str(_INV[c])


def fake_pan(surname: str) -> str:
    """Individual-PAN format: 3 letters + P + first letter of surname + 4 digits + letter (format only)."""
    letters = string.ascii_uppercase
    return "".join(secrets.choice(letters) for _ in range(3)) + "P" + (surname[:1].upper() or "X") + _digits(4) + secrets.choice(letters)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--name", required=True, help="exactly as on the customer's profile")
    p.add_argument("--dob", type=date.fromisoformat, required=True, help="date of birth on the profile, YYYY-MM-DD")
    p.add_argument("--out", default="var/kyc-samples")
    p.add_argument("--fixed", action="store_true", help="use the fixed numbers listed above instead of new random ones")
    a = p.parse_args()
    name, dob = a.name.upper(), a.dob.strftime("%d/%m/%Y")
    if a.fixed:
        pan_no, aadhaar_no, passport_no, dl_no = "ABCPK1234X", "499118665246", "K1234567", "KA0120230012345"
    else:  # new fake numbers every run, so several test accounts don't look like the same person
        pan_no, aadhaar_no = fake_pan(a.name.split()[-1]), fake_aadhaar()
        passport_no, dl_no = secrets.choice("JKLMNPRSTUVWZ") + _digits(7), "KA01" + _digits(11)
    a4 = aadhaar_no[-4:]
    aadhaar_masked, aadhaar_full = f"XXXX XXXX {a4}", f"{aadhaar_no[:4]} {aadhaar_no[4:8]} {a4}"
    pan = [SAMPLE, "INCOME TAX DEPARTMENT", "Permanent Account Number Card", f"Name: {name}", "Father's Name: SAMPLE FATHER",
           f"Date of Birth: {dob}", pan_no]  # fmt: skip
    aadhaar = [SAMPLE, "Unique Identification Authority of India", "Aadhaar", f"Name: {a.name}", f"DOB: {dob}",
               aadhaar_masked, "Address: 12 Sample Road, Bengaluru 560001"]  # fmt: skip
    files = {
        "1-pan-ok.pdf": (pan, None),
        "2-aadhaar-masked-ok.pdf": (aadhaar, None),
        "3-aadhaar-unmasked.pdf": ([line.replace(aadhaar_masked, aadhaar_full) for line in aadhaar], None),
        "4-passport-expired.pdf": (
            [
                SAMPLE,
                "REPUBLIC OF INDIA",
                "PASSPORT",
                f"Name: {name}",
                f"Date of Birth: {dob}",
                passport_no,
                "Date of Issue: 11/01/2015",
                "Date of Expiry: 10/01/2025",
            ],
            None,
        ),
        "5-driving-licence-ok.pdf": (
            [
                SAMPLE,
                "Transport Department",
                "DRIVING LICENCE",
                f"Name: {name}",
                f"DOB: {dob}",
                dl_no,
                "Valid Till: 31/12/2040",
            ],
            None,
        ),
        "6-pan-other-name.pdf": (
            [line.replace(f"Name: {name}", "Name: SAMPLE OTHER PERSON").replace(dob, "01/01/1990") for line in pan],
            None,
        ),
        "7-pan-edited.pdf": (pan, "Adobe Photoshop 25.0"),
        "8-not-an-id.pdf": (
            ["City Care Hospital", "FINAL BILL", "Bill No: CCH/2026/1189", f"Patient Name: {a.name}", "Grand Total: 85000.00"],
            None,
        ),
    }
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for fname, (lines, producer) in files.items():
        (out / fname).write_bytes(make_pdf(lines, producer))
    guide = (
        f"FAKE sample IDs for {a.name}, born {a.dob} (SAMPLE - NOT REAL)\n"
        f"Profile: full name '{a.name}', date of birth {a.dob}\n\n"
        f"File                          ID type          Last 4 to type   Expected AI result\n"
        f"1-pan-ok.pdf                  PAN              {pan_no[-4:]:<16} VERIFY\n"
        f"2-aadhaar-masked-ok.pdf       AADHAAR          {a4:<16} VERIFY\n"
        f"3-aadhaar-unmasked.pdf        AADHAAR          {a4:<16} Resubmission required (unmasked)\n"
        f"4-passport-expired.pdf        PASSPORT         {passport_no[-4:]:<16} Resubmission required (expired)\n"
        f"5-driving-licence-ok.pdf      DRIVING_LICENCE  {dl_no[-4:]:<16} VERIFY\n"
        f"6-pan-other-name.pdf          PAN              {pan_no[-4:]:<16} REJECT recommendation (name/DOB mismatch)\n"
        f"7-pan-edited.pdf              PAN              {pan_no[-4:]:<16} NEEDS REVIEW (edited PDF)\n"
        f"8-not-an-id.pdf               PAN              {pan_no[-4:]:<16} Resubmission required (not an ID)\n"
    )
    (out / "README.txt").write_text(guide, encoding="utf-8")
    print(guide)


if __name__ == "__main__":
    main()
