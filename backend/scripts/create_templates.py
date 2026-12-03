"""Submit our WhatsApp message templates for approval (run once per WhatsApp Business Account).

    .venv/Scripts/python -m scripts.create_templates            # submit all
    .venv/Scripts/python -m scripts.create_templates --dry-run  # print the payloads only
    .venv/Scripts/python -m scripts.create_templates --status   # show approval status

Needs WA_ACCESS_TOKEN (system-user token with whatsapp_business_management), WA_WABA_ID, WA_APP_ID
and PUBLIC_BASE_URL in .env. The URL button in the templates is fixed to PUBLIC_BASE_URL at
approval time, so set the real https domain before submitting.
"""

import argparse
import json
import sys

import httpx
from fpdf import FPDF

from app.config import settings
from app.whatsapp.templates import definitions

GRAPH = f"https://graph.facebook.com/{settings.wa_api_version}"


def _sample_pdf() -> bytes:
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 10, "Sample Quotation", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 11)
    pdf.cell(0, 8, "Q/26-27/0001  |  Aluminium sliding window, 3 nos  |  Total Rs. 30,867")
    return bytes(pdf.output())


def upload_sample_handle(client: httpx.Client) -> str:
    """Meta's resumable upload API -> a header_handle usable as a DOCUMENT header example."""
    data = _sample_pdf()
    r = client.post(
        f"{GRAPH}/{settings.wa_app_id}/uploads",
        params={"file_name": "sample-quotation.pdf", "file_length": len(data), "file_type": "application/pdf",
                "access_token": settings.wa_access_token},
    )
    r.raise_for_status()
    session_id = r.json()["id"]
    r = client.post(
        f"{GRAPH}/{session_id}",
        headers={"Authorization": f"OAuth {settings.wa_access_token}", "file_offset": "0"},
        content=data,
    )
    r.raise_for_status()
    return r.json()["h"]


def main() -> int:
    # The templates contain ₹; a Windows console (cp1252) can't print it.
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args()

    if args.dry_run:
        print(json.dumps(definitions("<sample-pdf-handle>"), indent=2, ensure_ascii=False))
        return 0
    missing = [k for k in ("wa_access_token", "wa_waba_id", "wa_app_id") if not getattr(settings, k)]
    if missing:
        print("Missing in .env:", ", ".join(m.upper() for m in missing))
        return 1
    if settings.public_base_url.startswith("http://localhost"):
        print("PUBLIC_BASE_URL is localhost; set the real https domain first (it is baked into the template).")
        return 1

    headers = {"Authorization": f"Bearer {settings.wa_access_token}"}
    with httpx.Client(timeout=60) as client:
        if args.status:
            r = client.get(f"{GRAPH}/{settings.wa_waba_id}/message_templates", headers=headers,
                           params={"fields": "name,language,status,category,rejected_reason", "limit": 100})
            r.raise_for_status()
            for t in r.json().get("data", []):
                print(f"{t['name']:<20} {t['language']:<6} {t['category']:<10} {t['status']} {t.get('rejected_reason') or ''}")
            return 0

        handle = upload_sample_handle(client)
        failed = 0
        for t in definitions(handle):
            r = client.post(f"{GRAPH}/{settings.wa_waba_id}/message_templates", headers=headers, json=t)
            if r.status_code < 400:
                print(f"submitted {t['name']}: {r.json()}")
            else:
                failed += 1
                print(f"FAILED {t['name']}: {r.status_code} {r.text[:400]}", file=sys.stderr)
        return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
