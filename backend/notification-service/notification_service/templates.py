"""Event -> notification content. Wording is plain and avoids sensitive details (no diagnoses, no amounts in SMS)."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

P = dict[str, Any]


@dataclass(frozen=True)
class Template:
    category: str
    title: Callable[[P], str]
    body: Callable[[P], str]
    link: Callable[[P], str | None]
    channels: tuple[str, ...]  # IN_APP, EMAIL, SMS
    recipient_key: str = "customer_id"


def inr(v: Any) -> str:
    try:
        return f"Rs {float(v):,.2f}"
    except (TypeError, ValueError):
        return str(v)


T: dict[str, Template] = {
    "CustomerRegistered": Template(
        "ACCOUNT",
        lambda p: "Welcome to InsureFlow",
        lambda p: f"Hi {p['full_name']}, your account is ready. Complete your profile and KYC to buy a policy.",
        lambda p: "/profile",
        ("IN_APP", "EMAIL"),
        "user_id",
    ),
    "EmailVerificationRequested": Template(
        "ACCOUNT",
        lambda p: "Verify your email address",
        lambda p: f"Hi {p['full_name']}, confirm your email by opening this link (valid 48 hours):\n{p['verification_url']}",
        lambda p: None,
        ("EMAIL",),
        "user_id",
    ),
    "PasswordResetRequested": Template(
        "SECURITY",
        lambda p: "Reset your InsureFlow password",
        lambda p: (
            f"Hi {p['full_name']}, use this link within 1 hour to set a new password:\n{p['reset_url']}\nIf you did not ask for this, ignore this email."
        ),
        lambda p: None,
        ("EMAIL",),
        "user_id",
    ),
    "PasswordChanged": Template(
        "SECURITY",
        lambda p: "Your password was changed",
        lambda p: "Your password was changed and other sessions were signed out. If this wasn't you, reset your password now.",
        lambda p: "/profile",
        ("IN_APP", "EMAIL"),
        "user_id",
    ),
    "StaffUserCreated": Template(
        "ACCOUNT",
        lambda p: "Your InsureFlow staff account",
        lambda p: (
            f"Hi {p['full_name']}, a staff account was created for you with roles {', '.join(p.get('roles', []))}. Sign in to the Admin Portal with the temporary password shared by your administrator and change it."
        ),
        lambda p: None,
        ("EMAIL",),
        "user_id",
    ),
    "KycSubmitted": Template(
        "KYC",
        lambda p: "KYC documents received",
        lambda p: "We have received your KYC documents and will review them shortly.",
        lambda p: "/profile",
        ("IN_APP",),
    ),
    "KycVerified": Template(
        "KYC",
        lambda p: "KYC verified",
        lambda p: "Your KYC is verified. Any paid policy waiting for KYC is now being activated.",
        lambda p: "/profile",
        ("IN_APP", "EMAIL"),
    ),
    "KycRejected": Template(
        "KYC",
        lambda p: "KYC needs attention",
        lambda p: f"Your KYC could not be verified: {p.get('reason') or 'please re-submit clear documents'}.",
        lambda p: "/profile",
        ("IN_APP", "EMAIL"),
    ),
    "KycResubmissionRequested": Template(
        "KYC",
        lambda p: "Please re-submit your KYC documents",
        lambda p: p.get("message") or "We could not complete your KYC check. Please upload a clear copy of your ID and submit again.",
        lambda p: "/profile",
        ("IN_APP", "EMAIL"),
    ),
    "ApplicationSubmitted": Template(
        "APPLICATION",
        lambda p: f"Application {p['application_no']} submitted",
        lambda p: f"Your application for {p['plan_name']} is with our underwriting team.",
        lambda p: f"/applications/{p['application_id']}",
        ("IN_APP", "EMAIL"),
    ),
    "AdditionalInformationRequested": Template(
        "APPLICATION",
        lambda p: f"More information needed for {p['application_no']}",
        lambda p: f"Our underwriter asked: {p['message']}",
        lambda p: f"/applications/{p['application_id']}",
        ("IN_APP", "EMAIL", "SMS"),
    ),
    "ApplicationApproved": Template(
        "APPLICATION",
        lambda p: f"Application {p['application_no']} approved",
        lambda p: f"Good news: your application is approved. Pay {inr(p['premium_total'])} to start your policy.",
        lambda p: f"/applications/{p['application_id']}",
        ("IN_APP", "EMAIL", "SMS"),
    ),
    "ApplicationRejected": Template(
        "APPLICATION",
        lambda p: f"Application {p['application_no']} update",
        lambda p: f"We are unable to offer cover on this application. Reason: {p.get('reason')}",
        lambda p: f"/applications/{p['application_id']}",
        ("IN_APP", "EMAIL"),
    ),
    "ApplicationAssigned": Template(
        "WORK",
        lambda p: "Application assigned to you",
        lambda p: "A new application is waiting for your review.",
        lambda p: f"/applications/{p['application_id']}",
        ("IN_APP",),
        "underwriter_id",
    ),
    "ApplicationInfoProvided": Template(
        "WORK",
        lambda p: "Applicant responded",
        lambda p: "The applicant answered your information request.",
        lambda p: f"/applications/{p['application_id']}",
        ("IN_APP",),
        "underwriter_id",
    ),
    "PaymentSucceeded": Template(
        "PAYMENT",
        lambda p: "Payment received",
        lambda p: f"We received {inr(p['amount'])} ({p['payment_no']}). Thank you.",
        lambda p: "/payments",
        ("IN_APP", "EMAIL", "SMS"),
    ),
    "PaymentFailed": Template(
        "PAYMENT",
        lambda p: "Payment unsuccessful",
        lambda p: "Your payment did not go through. No money was taken; you can try again.",
        lambda p: "/payments",
        ("IN_APP",),
    ),
    "RefundProcessed": Template(
        "PAYMENT",
        lambda p: "Refund processed",
        lambda p: f"A refund of {inr(p['refund_amount'])} has been issued ({p['refund_no']}).",
        lambda p: "/payments",
        ("IN_APP", "EMAIL"),
    ),
    "PolicyActivated": Template(
        "POLICY",
        lambda p: f"Policy {p['policy_no']} is active",
        lambda p: (
            f"Your {p['plan_name']} cover runs from {p['start_date']} to {p['end_date']}. Your policy document will be ready shortly."
        ),
        lambda p: f"/policies/{p['policy_id']}",
        ("IN_APP", "EMAIL", "SMS"),
    ),
    "PolicyActivationBlocked": Template(
        "POLICY",
        lambda p: f"Policy {p['policy_no']} awaiting KYC",
        lambda p: "Payment received. Your policy will activate as soon as your KYC is verified.",
        lambda p: "/profile",
        ("IN_APP", "EMAIL"),
    ),
    "PolicyDocumentGenerated": Template(
        "POLICY",
        lambda p: "Policy document ready",
        lambda p: f"The schedule for {p['policy_no']} is ready to download.",
        lambda p: f"/policies/{p['policy_id']}",
        ("IN_APP",),
    ),
    "PolicyRenewalDue": Template(
        "POLICY",
        lambda p: f"Renew {p['policy_no']} - {p['days_left']} days left",
        lambda p: f"Your {p['plan_name']} cover ends on {p['end_date']}. Renew now to keep continuous cover.",
        lambda p: f"/policies/{p['policy_id']}",
        ("IN_APP", "EMAIL", "SMS"),
    ),
    "PolicyRenewed": Template(
        "POLICY",
        lambda p: f"Policy {p['policy_no']} renewed",
        lambda p: f"Renewed until {p['end_date']}.",
        lambda p: f"/policies/{p['policy_id']}",
        ("IN_APP", "EMAIL"),
    ),
    "PolicyCancelled": Template(
        "POLICY",
        lambda p: f"Policy {p['policy_no']} cancelled",
        lambda p: f"Your policy is cancelled. Refund: {inr(p['refund_amount'])} ({p['refund_basis']}).",
        lambda p: f"/policies/{p['policy_id']}",
        ("IN_APP", "EMAIL"),
    ),
    "PolicyCancellationRejected": Template(
        "POLICY",
        lambda p: f"Cancellation request for {p['policy_no']}",
        lambda p: f"Your cancellation request was not approved. {p.get('note') or ''}".strip(),
        lambda p: f"/policies/{p['policy_id']}",
        ("IN_APP",),
    ),
    "PolicyExpired": Template(
        "POLICY",
        lambda p: f"Policy {p['policy_no']} expired",
        lambda p: "Your cover has ended. You can still renew within the grace period.",
        lambda p: f"/policies/{p['policy_id']}",
        ("IN_APP", "EMAIL"),
    ),
    "ClaimSubmitted": Template(
        "CLAIM",
        lambda p: f"Claim {p['claim_no']} received",
        lambda p: f"We have registered your claim for {p['member_name']}. A claims officer will review it.",
        lambda p: f"/claims/{p['claim_id']}",
        ("IN_APP", "EMAIL"),
    ),
    "ClaimInfoRequested": Template(
        "CLAIM",
        lambda p: f"Claim {p['claim_no']}: information needed",
        lambda p: f"Our claims officer asked: {p['message']}",
        lambda p: f"/claims/{p['claim_id']}",
        ("IN_APP", "EMAIL", "SMS"),
    ),
    "ClaimApproved": Template(
        "CLAIM",
        lambda p: f"Claim {p['claim_no']} approved",
        lambda p: f"Approved amount: {inr(p['approved_amount'])}. Settlement will follow.",
        lambda p: f"/claims/{p['claim_id']}",
        ("IN_APP", "EMAIL", "SMS"),
    ),
    "ClaimRejected": Template(
        "CLAIM",
        lambda p: f"Claim {p['claim_no']} decision",
        lambda p: f"Your claim was not approved. Reason: {p.get('reason')}",
        lambda p: f"/claims/{p['claim_id']}",
        ("IN_APP", "EMAIL"),
    ),
    "ClaimSettled": Template(
        "CLAIM",
        lambda p: f"Claim {p['claim_no']} settled",
        lambda p: f"{inr(p['settled_amount'])} settled (ref {p['reference_no']}).",
        lambda p: f"/claims/{p['claim_id']}",
        ("IN_APP", "EMAIL", "SMS"),
    ),
    "ClaimAssigned": Template(
        "WORK",
        lambda p: f"Claim {p['claim_no']} assigned to you",
        lambda p: "A claim is waiting for your review.",
        lambda p: f"/claims/{p['claim_id']}",
        ("IN_APP",),
        "officer_id",
    ),
    "ClaimInfoProvided": Template(
        "WORK",
        lambda p: f"Claimant responded on {p['claim_no']}",
        lambda p: "The claimant answered your information request.",
        lambda p: f"/claims/{p['claim_id']}",
        ("IN_APP",),
        "officer_id",
    ),
    "DocumentRejected": Template(
        "DOCUMENT",
        lambda p: "A document was rejected",
        lambda p: f"Please upload it again. Reason: {p.get('reason')}",
        lambda p: "/profile",
        ("IN_APP", "EMAIL"),
    ),
}
