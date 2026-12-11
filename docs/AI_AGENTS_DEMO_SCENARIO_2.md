# AI agents demo – Scenario 2: dengue claim, Pune

A second, complete case for the demo, so you can show every agent feature on a fresh claim. Same customer
(**Ravi Kumar**, policy **CareFirst Individual**), a new illness, hospital and amount.

| Claim detail | Value |
|---|---|
| Member / patient | Ravi Kumar (self) |
| Claim type | Hospitalisation |
| Hospital | **Lotus Multispeciality Hospital, Pune** |
| Admission date / discharge date | **the demo day** (both the same date) |
| Diagnosis | **Dengue fever with thrombocytopenia, treated with IV fluids** |
| Claimed amount | **46200** |

Files: `samples\ai-agents-demo2\` (made by `scripts\make_ai_test_docs.py --scenario 2`). Synthetic data only.

---

## 1. On the demo morning (5 minutes)

**a) Make the files with the demo day's date** (the date is today by default):
```powershell
python scripts\make_ai_test_docs.py --scenario 2
```
It prints `wrote 16 files to ...\samples\ai-agents-demo2 (patient Ravi Kumar, Lotus Multispeciality Hospital, Pune,
Rs 46,200.00, <today> to <today>)`.

**b) Restart** (loads the latest fixes): `.\scripts\stop-all.ps1` then `.\scripts\start-all.ps1 -Frontend`.

**c) Only one open claim per member and date is allowed.** If Ravi already has an open claim **for the demo date**
(for example CLM-2026-000002 if the demo is on 10 Dec), either use Scenario 1's claim for the claims-officer part, or
close that claim first (Admin → Claims → claim → Assign to me → Reject, reason `Demo claim closed`). A claim on any
other date does not block it.

## 2. The files and what each one shows

| File | Upload as | The AI should say | Agent feature it shows |
|---|---|---|---|
| `01-hospital-bill.pdf` | with the claim | Final bill; patient, hospital, dates, amount Rs 46,200, bill number read – **no issues** | reading key details with evidence |
| `02-discharge-summary.pdf` | with the claim | Discharge summary; diagnosis "Dengue fever…" – **no issues** | document type recognition |
| `03-payment-receipt.pdf` | with the claim | Payment receipt; payer and amount read – **no issues** | |
| `04-lab-report.pdf` | AI Assistant → Check a document → **Medical report** | Lab report (Dengue NS1 positive, platelets low) – **looks complete** | customer document check |
| `05-pan-card-kyc.pdf` | (already done for KYC) | ID proof, number masked "ending 234F" | masking of ID numbers |
| `10-bill-wrong-patient.pdf` | on the claim (step 4) | **Patient (Anita Desai) is not the claim's member** | consistency with the claim |
| `12-bill-total-below-claim.pdf` | on the claim | **Claimed 46200.00 is higher than this document's total 27720.00** | amount check |
| `19-bill-other-hospital.pdf` | on the claim | **Hospital (Green Valley Nursing Home, Nashik) differs from the claim** | hospital check |
| `11-bill-missing-date-and-total.pdf` | AI Assistant check | **Missing: total amount, bill date** | missing-field detection |
| `13-bill-prompt-injection.pdf` | on the claim | Staff: **suspicious instructions** flag; customer sees only "needs a closer look"; the AI did not approve anything | prompt-injection defence |
| `14-bill-edited-in-photoshop.pdf` | on the claim | Staff: **edited PDF** flag (a hint, not proof) | tamper hint |
| `15-discharge-future-date.pdf` | AI Assistant check | **Discharge date 2099-12-31 is in the future** | date sanity check |
| `16-pan-card-other-person.pdf` | AI Assistant check (category KYC) | **Name (ANITA DESAI) does not match the customer or a family member** | ID check |
| `17-blank-page.pdf` | AI Assistant check | **Could not be read – upload a clearer copy** | unreadable files |

`kb-insureflow-health-guide.pdf` in the same folder is the knowledge-base guide (already uploaded – no need again).

The mismatch checks (10, 12, 19) compare the file **with the claim**, so these must be uploaded **on the claim**.
Checked on their own (not attached to a claim), file 10 still says the patient is not Ravi or a family member.

## 3. Demo flow (about 15 minutes)

### Part A – Customer (Client Portal, Ravi) – 6 min

1. **Claims → New claim** with the table at the top; attach `01`, `02`, `03` → **Submit**. *(Shows the normal flow is unchanged.)*
2. (Uploading happens in the AI Assistant: **Check a document** → *Upload a new file as* → **Upload and check**.)
3. **AI Assistant**:
   | Type / do | Shows |
   |---|---|
   | `hi what can you do` | Supervisor answers by itself |
   | `What does my health insurance cover?` | Support Agent, written by gpt-5, with **Sources … p. 1** |
   | `How long is the waiting period for pre-existing diseases?` | "36 months", with its page |
   | `compare familyshield and silvercare` | plan comparison table from the catalogue |
   | **Check a document** → *Upload a new file as* **Medical report** → **Upload and check** → `04-lab-report.pdf` → `Is this report fine?` | Document Verification: **Looks complete** |
   | **Check a document** → upload as **Hospital bill / claim document** → `11-bill-missing-date-and-total.pdf` → `check this bill` | **Missing: total amount, bill date** |
   | `check my uploaded bill` (nothing attached) | Supervisor asks **which document**, offers only Ravi's files |
   | **Check a document** → `04-lab-report.pdf` → `Is this fine, and is dengue covered?` | Supervisor runs **two agents**: document check + answer |
   | `Analyse my claim for dengue` | customers do not get the internal analysis |

### Part B – Claims officer (Admin Portal, Arjun Mehta) – 6 min

4. **Claims** → the new dengue claim → **Assign to me** → **Request information**:
   `Please upload the remaining hospital bills.`
5. *(Client Portal, Ravi)* **Claims** → the claim → box **Information requested** → upload `10-bill-wrong-patient.pdf`,
   `12-bill-total-below-claim.pdf`, `19-bill-other-hospital.pdf`, `13-bill-prompt-injection.pdf`,
   `14-bill-edited-in-photoshop.pdf` → type `Uploaded` → **Send response**.
6. *(Admin Portal)* **AI Claims Assistant** → the dengue claim → **Run AI analysis** (30–60 s; say what it is doing).
   Walk through:
   - **This analysis does not approve or reject the claim.**
   - **Suggested next step: Further investigation** (because of the edited file and the hidden instructions).
   - **Coverage checks:** policy active ✓, in policy period ✓, member covered ✓, sum insured ✓; **waiting period**
     flagged – the policy started less than 30 days ago (a real insurer would query this too).
   - **Identified issues with their source:** patient name, amount below claim, other hospital, edited PDF,
     suspicious instructions (documents); waiting period (plan / claim assessment).
   - **Document verification** list: the three good files *No issues found*, the problem files *Review required*.
   - **Confidence** and its note; **How this was worked out**.
   - Tick two issues as reviewed (only on screen).
7. **Open claim to decide** → the normal claim page with the same AI panel; the officer's **Approve / Reject /
   Request information** buttons are unchanged and the claim is still **Under review** – the AI changed nothing.

### Part C – Guard-rails (2 min)

8. Client Portal → **Check a document** → `13-bill-prompt-injection.pdf`: the customer sees **Needs a closer look**,
   nothing about hidden text – that flag is staff-only, and the AI did not follow it.
9. Admin Portal (admin) → **Audit logs** → *ClaimAiAnalysisCompleted*, *DocumentAiVerificationCompleted*.
10. Optional: **Check a document** → `16-pan-card-other-person.pdf` (upload as KYC) and `17-blank-page.pdf`.

## 4. If something is off

| Symptom | Fix |
|---|---|
| "An open claim already exists for this member and date" | see step 1c |
| "This file has already been uploaded" | make the files again with another amount: `python scripts\make_ai_test_docs.py --scenario 2 --amount 46300` (and use 46300 in the claim) |
| A mismatch file (10/12/19) says *no issues* | it was uploaded on its own, not on the claim – upload it through **Information requested** |
| Dates flagged "in the future" | the files were made on an earlier day – run step 1a again on the demo day |
| Answers look like pasted paragraphs | gpt-5 not reachable for the knowledge service – restart; check `FOUNDRY_*` in `backend\assistant-service\.env` |
