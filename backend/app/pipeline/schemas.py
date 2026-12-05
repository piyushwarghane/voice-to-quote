"""Pydantic schemas used as Claude structured-output formats."""

from typing import Literal

from pydantic import BaseModel, Field


class Dimensions(BaseModel):
    length: float | None = Field(description="First dimension as spoken (width of a window, length of a wall...)")
    width: float | None = Field(description="Second dimension as spoken")
    height: float | None = Field(description="Third dimension if spoken (depth / height), else null")
    unit: Literal["mm", "cm", "m", "inch", "ft"] | None = Field(
        description="Unit the contractor used for the dimensions; null if not said"
    )


class ExtractedItem(BaseModel):
    raw_text: str = Field(description="The exact words from the note this item came from")
    description: str = Field(
        description="Short English item name. If it clearly is one of the rate-card items, use that exact name."
    )
    material: str | None = Field(description="Material / finish / brand if said, e.g. 'aluminium', 'BWP ply'")
    count: float | None = Field(description="Number of pieces / units (e.g. 3 windows -> 3). Null if not said")
    quantity: float | None = Field(
        description="Explicit total quantity if said in a unit (e.g. '120 square feet' -> 120, '10 kilowatt' -> 10)"
    )
    quantity_unit: str | None = Field(description="Unit of `quantity` as said: sqft, sqm, rft, rmt, kw, kg, nos, ...")
    dims: Dimensions | None = Field(description="Per-piece size if said, else null")
    rate_override: float | None = Field(
        description="Price per unit ONLY if the contractor explicitly said a price for this item. Never estimate."
    )
    notes: str | None = Field(description="Anything else said about this item")


class Extraction(BaseModel):
    customer_name: str | None
    customer_phone: str | None = Field(description="Digits only, if said")
    site_address: str | None
    site_state: str | None = Field(
        description="Indian state of the site if said or obvious from the city (e.g. 'Panaji' -> 'Goa'), else null"
    )
    items: list[ExtractedItem]
    ambiguities: list[str] = Field(
        description="Questions for the contractor about anything unclear or conflicting, in short Hinglish"
    )


class ReplyDecision(BaseModel):
    intent: Literal["confirm", "cancel", "edit", "new_quote", "other"] = Field(
        description="confirm = quote is correct; cancel = drop it; edit = change/answer something in this quote; "
        "new_quote = this message describes a different, new job; other = unrelated"
    )
    updated: Extraction | None = Field(
        description="When intent is 'edit': the FULL updated extraction with the change applied. Otherwise null."
    )
    reply_text: str | None = Field(description="Short Hinglish reply when intent is 'other', else null")


# ---------- Phase 3: paper bill / old quotation (photo or PDF) ----------
class BillLine(BaseModel):
    description: str = Field(description="Item / work description as written (translate to short English if not English)")
    hsn_sac: str | None = Field(description="HSN or SAC code if printed on this line, else null")
    quantity: float | None = Field(description="Quantity as written, else null")
    unit: str | None = Field(description="Unit as written: sqft, rft, nos, kg, kw, lumpsum, ... ; null if none")
    rate: float | None = Field(description="Rate per unit as written, else null. Never compute it yourself")
    amount: float | None = Field(description="Line amount as written, else null. Never compute it yourself")
    gst_rate: float | None = Field(
        description="GST % for this line if printed on the bill or said by the contractor, else null"
    )
    unclear: bool = Field(description="True if any number on this line was hard to read (smudged, handwriting)")


class PaperBill(BaseModel):
    customer_name: str | None = Field(description="Buyer / party name as written")
    customer_phone: str | None = Field(description="Buyer phone, digits only, if written")
    customer_gstin: str | None = Field(description="Buyer's GSTIN if written (15 characters), else null")
    site_address: str | None = Field(description="Buyer / site address as written")
    site_state: str | None = Field(description="Indian state of the buyer / site if written or obvious, else null")
    bill_date: str | None = Field(description="Date written on the paper, as written")
    lines: list[BillLine]
    written_items_total: float | None = Field(
        description="Total of the item amounts BEFORE any tax, as written on the paper (if the paper shows "
        "no tax, its total). Null if not written. Never add it up yourself"
    )
    prices_include_gst: bool | None = Field(
        description="True if the paper says the rates include GST/tax, False if GST is shown or said to be "
        "extra/separate, null if the paper does not say"
    )
    ambiguities: list[str] = Field(description="Short Hinglish questions about anything unreadable or unclear")


class BillReplyDecision(BaseModel):
    intent: Literal["confirm", "cancel", "edit", "new_quote", "other"] = Field(
        description="confirm = invoice is correct; cancel = drop it; edit = change/answer something in this "
        "invoice; new_quote = this message describes a different, new job; other = unrelated"
    )
    updated: PaperBill | None = Field(
        description="When intent is 'edit': the FULL updated bill with the change applied. Otherwise null."
    )
    reply_text: str | None = Field(description="Short Hinglish reply when intent is 'other', else null")


class PaymentProof(BaseModel):
    """What a UPI payment screenshot or bank SMS says. Also built by payments/upi_sms.py for forwarded SMS.
    Used only to suggest which due was paid: the contractor confirms with a tap."""

    is_payment_received: bool = Field(
        description="True if money came IN to the phone owner's account (received / credited). False if they "
                    "paid or sent money, or it is not a payment confirmation at all.")
    amount: str | None = Field(description="Amount in rupees exactly as shown, e.g. '12,347.00'. Null if unreadable.")
    payer_name: str | None = Field(description="Who paid (name or UPI ID), as shown. Null if not shown.")
    upi_ref: str | None = Field(description="The bank's UPI reference: UTR / UPI Ref No / RRN / 'UPI transaction ID', "
                                            "usually 12 digits, as shown. Null if not shown.")
    app_txn_id: str | None = Field(description="The app's own transaction ID, if shown separately (e.g. PhonePe "
                                               "'T2612050224139819638533', a Paytm order ID). Null if none.")
    note: str | None = Field(description="The payment's note or message (e.g. 'Quote Q/26-27/0007'), as shown.")


class SentPayment(BaseModel):
    """What a payment screenshot sent by the CUSTOMER (the payer) shows. Only used to show the contractor
    what the customer claims; the contractor checks their bank and confirms with a tap."""

    is_successful_payment: bool = Field(
        description="True if it confirms a completed payment made by the phone owner (paid / sent / debited / "
                    "successful). False for a failed, pending or cancelled payment, or anything that is not a "
                    "payment confirmation (a site photo, a document, a chat).")
    amount: str | None = Field(description="Amount in rupees exactly as shown, e.g. '12,347.00'. Null if unreadable.")
    payee_name: str | None = Field(description="Who was paid (name), as shown. Null if not shown.")
    payee_upi_id: str | None = Field(description="The paid UPI ID (e.g. 'sharma@okaxis'), as shown. Null if not shown.")
    upi_ref: str | None = Field(description="The bank's UPI reference: UTR / UPI Ref No / RRN / 'UPI transaction ID', "
                                            "usually 12 digits, as shown. Null if not shown.")
    app_txn_id: str | None = Field(description="The app's own transaction ID, if shown separately (e.g. PhonePe "
                                               "'T2612050224139819638533', a Paytm order ID). Null if none.")
    note: str | None = Field(description="The payment's note or message (e.g. 'Quote Q/26-27/0007'), as shown.")


# ---------- Rate card aliases (app/aliases.py) ----------
class ItemAliases(BaseModel):
    id: int = Field(description="The item's id, exactly as given")
    aliases: list[str] = Field(description="Other names people say for this item (may be empty)")


class AliasSuggestions(BaseModel):
    items: list[ItemAliases] = Field(description="One entry per item given, same ids")
