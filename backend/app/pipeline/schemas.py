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
