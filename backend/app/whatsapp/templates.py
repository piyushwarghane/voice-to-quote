"""WhatsApp message templates: the definitions we submit to Meta, and the send-time components.

Keep both in this one file so a template's variable order / button order can't drift from the code
that fills it. Wording is strictly transactional so Meta approves them as UTILITY (whatsapp-cloud-api
skill: promotional wording gets re-categorised as MARKETING, which costs more).

Submit with `python -m scripts.create_templates` (approval takes hours to days).
"""

import re

from app.config import settings

QUOTE_SENT = "quote_sent"  # to the customer: PDF + Accept / Question + pay link
# To the contractor when their 24 h window is closed. Fixed wording per event (no free-form variable),
# so Meta approves them; inside the window the contractor gets the full Hinglish text instead.
QUOTE_ACCEPTED = "quote_accepted"  # the customer tapped Accept
CUSTOMER_MESSAGE = "customer_message"  # the customer tapped Question or wrote to us
SEND_FAILED = "send_failed"  # the quote/invoice template could not be delivered to the customer
CONTRACTOR_UPDATES = (QUOTE_ACCEPTED, CUSTOMER_MESSAGE, SEND_FAILED)
QUOTE_REMINDER = "quote_reminder"  # to the customer: day-2 / day-5 nudge on an unanswered quote
PAYMENT_REMINDER = "payment_reminder"  # to the customer: +3 / +7 days on an unpaid invoice
INVOICE_SENT = "invoice_sent"  # to the customer: invoice PDF + pay link (paper bill or payment milestone)
LOGIN_OTP = "login_otp"  # to the contractor: dashboard login code, when their 24 h window is closed
PAYMENT_PROOF = "payment_proof"  # to the contractor: a customer sent payment proof; "See proof" opens the chat
# To the customer: the contractor confirmed their payment; what's left. Plain receipt wording: the first version
# ("payment_received", greeting + "Tap below for details") was approved as MARKETING on 2026-12-05.
PAYMENT_CONFIRMED = "payment_confirmed"

ACCEPT, ASK = "accept", "ask"  # quick-reply payload prefixes: "accept:{public_token}"
SEE_PROOF = "pv"  # payment_proof quick-reply payload: "pv:{customer_proof_id}"


def _pay_url_example() -> str:
    return f"{settings.public_base_url.rstrip('/')}/pay/"


def definitions(sample_pdf_handle: str) -> list[dict]:
    """Payloads for POST /{WABA_ID}/message_templates. `sample_pdf_handle` comes from Meta's resumable
    upload API; it is required as the example for DOCUMENT headers."""
    pay = _pay_url_example()
    lang = settings.wa_template_lang
    doc_header = {"type": "HEADER", "format": "DOCUMENT", "example": {"header_handle": [sample_pdf_handle]}}
    pay_button = {"type": "URL", "text": "Pay via UPI", "url": pay + "{{1}}", "example": [pay + "k3J9xQ2mN8pL"]}
    accept_ask = [{"type": "QUICK_REPLY", "text": "Accept"}, {"type": "QUICK_REPLY", "text": "Question"}]
    return [
        {
            "name": QUOTE_SENT, "language": lang, "category": "UTILITY",
            "components": [
                doc_header,
                {"type": "BODY",
                 "text": "Hello {{1}}, {{2}} has sent you quotation {{3}} for a total of ₹{{4}}. "
                         "The quotation PDF is attached above. Tap Accept to approve it, or Question to ask something.",
                 "example": {"body_text": [["Mr. Patil", "Sharma Interiors", "Q/26-27/0001", "1,25,000"]]}},
                {"type": "BUTTONS", "buttons": accept_ask + [pay_button]},
            ],
        },
        {
            "name": QUOTE_ACCEPTED, "language": lang, "category": "UTILITY",
            "components": [
                {"type": "BODY",
                 "text": "Your customer {{1}} has accepted quotation {{2}} for ₹{{3}}. "
                         "Reply hisaab to see the payments due.",
                 "example": {"body_text": [["Mr. Patil", "Q/26-27/0001", "1,25,000"]]}},
            ],
        },
        {
            "name": CUSTOMER_MESSAGE, "language": lang, "category": "UTILITY",
            "components": [
                {"type": "BODY",
                 "text": "Your customer {{1}} has a question about quotation {{2}}. "
                         "Their WhatsApp number is +{{3}}, please reply to them directly.",
                 "example": {"body_text": [["Mr. Patil", "Q/26-27/0001", "919876543210"]]}},
            ],
        },
        {
            "name": SEND_FAILED, "language": lang, "category": "UTILITY",
            "components": [
                {"type": "BODY",
                 "text": "Your {{1}} {{2}} could not be delivered to +{{3}}. "
                         "Please check the customer's WhatsApp number and reply here to send it again.",
                 "example": {"body_text": [["quotation", "Q/26-27/0001", "919876543210"]]}},
            ],
        },
        {
            "name": QUOTE_REMINDER, "language": lang, "category": "UTILITY",
            "components": [
                {"type": "BODY",
                 "text": "Hello {{1}}, this is a reminder about quotation {{2}} from {{3}} for ₹{{4}}. "
                         "Tap Accept to approve it, or Question to ask something.",
                 "example": {"body_text": [["Mr. Patil", "Q/26-27/0001", "Sharma Interiors", "1,25,000"]]}},
                {"type": "BUTTONS", "buttons": accept_ask},
            ],
        },
        {
            "name": PAYMENT_REMINDER, "language": lang, "category": "UTILITY",
            "components": [
                {"type": "BODY",
                 "text": "Hello {{1}}, a payment of ₹{{2}} is due to {{3}} for {{4}}. Tap below to pay via UPI.",
                 "example": {"body_text": [["Mr. Patil", "50,000", "Sharma Interiors", "invoice INV/26-27/0001"]]}},
                {"type": "BUTTONS", "buttons": [pay_button]},
            ],
        },
        {
            "name": INVOICE_SENT, "language": lang, "category": "UTILITY",
            "components": [
                doc_header,
                {"type": "BODY",
                 "text": "Hello {{1}}, {{2}} has sent you invoice {{3}} for ₹{{4}} ({{5}}). "
                         "The invoice PDF is attached above.",
                 "example": {"body_text": [["Mr. Patil", "Sharma Interiors", "INV/26-27/0001", "50,000",
                                            "tax invoice"]]}},
                {"type": "BUTTONS", "buttons": [pay_button]},
            ],
        },
        {
            "name": PAYMENT_PROOF, "language": lang, "category": "UTILITY",
            "components": [
                {"type": "BODY",
                 "text": "Your customer {{1}} has sent proof of a payment of ₹{{2}} for {{3}}. "
                         "Please check your bank account, then tap See proof to view it and mark it received.",
                 "example": {"body_text": [["Mr. Patil", "10,000", "quotation Q/26-27/0001"]]}},
                {"type": "BUTTONS", "buttons": [{"type": "QUICK_REPLY", "text": "See proof"}]},
            ],
        },
        {
            "name": PAYMENT_CONFIRMED, "language": lang, "category": "UTILITY",
            "components": [
                {"type": "BODY",
                 "text": "Payment received: ₹{{1}} for {{2}}, confirmed by {{3}}. Balance due: ₹{{4}}. "
                         "The receipt is available at the link below.",
                 "example": {"body_text": [["10,000", "quotation Q/26-27/0001", "Sharma Interiors", "40,000"]]}},
                {"type": "BUTTONS", "buttons": [{"type": "URL", "text": "View receipt", "url": pay + "{{1}}",
                                                 "example": [pay + "k3J9xQ2mN8pL"]}]},
            ],
        },
        {
            # AUTHENTICATION templates have Meta's fixed wording ("<code> is your verification code.");
            # only these options are ours. The copy-code button carries the code too.
            "name": LOGIN_OTP, "language": lang, "category": "AUTHENTICATION",
            "components": [
                {"type": "BODY", "add_security_recommendation": True},
                {"type": "FOOTER", "code_expiration_minutes": settings.login_code_minutes},
                {"type": "BUTTONS", "buttons": [{"type": "OTP", "otp_type": "COPY_CODE", "text": "Copy code"}]},
            ],
        },
    ]


def param(text: object, limit: int = 60) -> dict:
    """Template text parameter. Meta rejects newlines/tabs and >4 consecutive spaces in variables."""
    clean = re.sub(r"\s+", " ", str(text or "-")).strip() or "-"
    return {"type": "text", "text": clean[:limit]}


def quote_sent_components(
    media_id: str, filename: str, customer: str, business: str, number: str, total: str, token: str
) -> list[dict]:
    return [
        {"type": "header", "parameters": [{"type": "document", "document": {"id": media_id, "filename": filename}}]},
        {"type": "body", "parameters": [param(customer), param(business), param(number), param(total)]},
        {"type": "button", "sub_type": "quick_reply", "index": "0",
         "parameters": [{"type": "payload", "payload": f"{ACCEPT}:{token}"}]},
        {"type": "button", "sub_type": "quick_reply", "index": "1",
         "parameters": [{"type": "payload", "payload": f"{ASK}:{token}"}]},
        {"type": "button", "sub_type": "url", "index": "2", "parameters": [{"type": "text", "text": token}]},
    ]


def _body(*values: object) -> list[dict]:
    return [{"type": "body", "parameters": [param(v) for v in values]}]


def quote_accepted_components(customer: str, number: str, total: str) -> list[dict]:
    return _body(customer, number, total)


def customer_message_components(customer: str, number: str, phone: str) -> list[dict]:
    return _body(customer, number, phone)


def send_failed_components(doc: str, number: str, phone: str) -> list[dict]:
    """`doc` is "quotation" or "invoice"."""
    return _body(doc, number, phone)


def invoice_sent_components(
    media_id: str, filename: str, customer: str, business: str, number: str, total: str, detail: str, token: str
) -> list[dict]:
    """`detail` fills the bracket after the amount: "tax invoice", "bill of supply", or (Phase 4) "40% advance"."""
    return [
        {"type": "header", "parameters": [{"type": "document", "document": {"id": media_id, "filename": filename}}]},
        {"type": "body", "parameters": [param(customer), param(business), param(number), param(total), param(detail)]},
        {"type": "button", "sub_type": "url", "index": "0", "parameters": [{"type": "text", "text": token}]},
    ]


def quote_reminder_components(customer: str, number: str, business: str, total: str, token: str) -> list[dict]:
    return [
        {"type": "body", "parameters": [param(customer), param(number), param(business), param(total)]},
        {"type": "button", "sub_type": "quick_reply", "index": "0",
         "parameters": [{"type": "payload", "payload": f"{ACCEPT}:{token}"}]},
        {"type": "button", "sub_type": "quick_reply", "index": "1",
         "parameters": [{"type": "payload", "payload": f"{ASK}:{token}"}]},
    ]


def payment_reminder_components(customer: str, amount: str, business: str, what: str, token: str) -> list[dict]:
    """`what` fills "a payment of ₹X is due to Y for {{4}}", e.g. "invoice INV/26-27/0003"."""
    return [
        {"type": "body", "parameters": [param(customer), param(amount), param(business), param(what)]},
        {"type": "button", "sub_type": "url", "index": "0", "parameters": [{"type": "text", "text": token}]},
    ]


def payment_proof_components(customer: str, amount: str, what: str, proof_id: int) -> list[dict]:
    """`what` fills "a payment of ₹X for {{3}}", e.g. "quotation Q/26-27/0001"."""
    return [
        {"type": "body", "parameters": [param(customer), param(amount), param(what)]},
        {"type": "button", "sub_type": "quick_reply", "index": "0",
         "parameters": [{"type": "payload", "payload": f"{SEE_PROOF}:{proof_id}"}]},
    ]


def payment_confirmed_components(amount: str, what: str, business: str, still_due: str, token: str) -> list[dict]:
    return [
        {"type": "body", "parameters": [param(amount), param(what), param(business), param(still_due)]},
        {"type": "button", "sub_type": "url", "index": "0", "parameters": [{"type": "text", "text": token}]},
    ]


def login_otp_components(code: str) -> list[dict]:
    """The code goes in the body and again in the copy-code button (sent as a URL button parameter)."""
    return [
        {"type": "body", "parameters": [{"type": "text", "text": code}]},
        {"type": "button", "sub_type": "url", "index": "0", "parameters": [{"type": "text", "text": code}]},
    ]
