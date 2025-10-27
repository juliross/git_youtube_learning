"""
Rough script: pull up to 5 VM reports from Qualys (REST API), rename them and upload to a SharePoint folder.

Notes for a learner:
 - This is a simple, "best-effort" script. Qualys and SharePoint APIs have many deployment-specific variations.
 - You will need valid Qualys credentials and a SharePoint OAuth token that allows uploading to the target site.
 - SharePoint upload here uses the classic SharePoint REST Files/add endpoint. If you prefer Microsoft Graph,
   change the upload logic to use Graph endpoints and site/drive IDs.
 - Adjust XML parsing if your Qualys account returns different element names.

Prompts performed:
 - Qualys API base URL, username, password
 - SharePoint site URL, server-relative folder path, username (display only), bearer token

Install dependencies:
 pip3 install requests

Run:
 python3 pci_internal_report_upload.py
"""
import getpass
import requests
import xml.etree.ElementTree as ET
from pathlib import Path
from datetime import datetime
import re
import sys

# --- Helper utilities ---


def safe_tag_text(elem, tags):
    """Return first non-empty child text for one of tags, or None."""
    for t in tags:
        ch = elem.find(t)
        if ch is not None and ch.text:
            return ch.text.strip()
    return None


def slugify_filename(text):
    """Make a filename-friendly short string from text."""
    text = re.sub(r"[^\w\s-]", "", text).strip()
    text = re.sub(r"[-\s]+", "_", text)
    return text[:120]


# --- Main flow ---


def main():
    print("Qualys -> SharePoint report uploader (rough demo)\n")

    # Qualys credentials & endpoint
    qualys_base = input("Qualys API base URL (default https://qualysapi.qualys.com): ").strip() or "https://qualysapi.qualys.com"
    q_user = input("Qualys username: ").strip()
    q_pass = getpass.getpass("Qualys password (or API token): ").strip()

    # SharePoint info
    sp_site_url = input("\nSharePoint site URL (e.g. https://company.sharepoint.com/sites/MySite): ").strip()
    sp_user = input("SharePoint username (for record only): ").strip()
    sp_token = getpass.getpass("SharePoint Bearer token (OAuth): ").strip()
    print("\nSharePoint folder server-relative path example: /sites/MySite/Shared Documents/Reports")
    sp_folder = input("Enter SharePoint folder server-relative path: ").strip()

    # how many reports to fetch
    max_reports = 5

    # 1) List recent reports from Qualys VM reports API
    print("\n1) Listing reports from Qualys (action=list)...")
    list_url = f"{qualys_base.rstrip('/')}/api/2.0/fo/report/"
    try:
        r = requests.post(list_url, auth=(q_user, q_pass), data={"action": "list"}, timeout=60)
        r.raise_for_status()
    except Exception as e:
        print("❌ Failed to list Qualys reports:", e)
        sys.exit(1)

    # parse XML response
    try:
        root = ET.fromstring(r.text)
    except Exception as e:
        print("❌ Could not parse Qualys XML response:", e)
        print("Raw response (first 800 chars):", r.text[:800])
        sys.exit(1)

    # Qualys XML varies; look for REPORT elements and try to extract id/ref and title/date
    reports = []
    for rep in root.findall(".//REPORT"):
        report_ref = safe_tag_text(rep, ["REPORT_REF", "REF", "ID", "REPORT_ID"])
        title = safe_tag_text(rep, ["TITLE", "REPORT_TITLE", "name"])
        created = safe_tag_text(rep, ["RESPONSE_DATE", "CREATED_ON", "DATE"])
        # fallback: some nodes may provide attributes instead
        if not report_ref:
            report_ref = rep.get("id") or rep.get("ref")
        if report_ref:
            reports.append({"ref": report_ref, "title": title or "qualys_report", "created": created})

    if not reports:
        print("No reports found in Qualys response. Exiting.")
        sys.exit(0)

    # take newest N (API may already be ordered); slice first max_reports
    reports = reports[:max_reports]
    print(f"Found {len(reports)} report(s), will attempt to download and upload up to {max_reports}.\n")

    out_dir = Path.cwd() / "qualys_reports_downloads"
    out_dir.mkdir(parents=True, exist_ok=True)

    uploaded = []
    failures = []

    # 2) For each report, fetch PDF (or default format) and upload to SharePoint
    for info in reports:
        ref = info["ref"]
        title = info["title"]
        created = info.get("created") or datetime.utcnow().isoformat()

        nice_title = slugify_filename(title)
        filename = f"{ref}_{nice_title}_{created.split('T')[0]}.pdf"
        local_path = out_dir / filename

        # Fetch report content (PDF) -- Qualys fetch endpoint
        print(f"-> Fetching report {ref} ...")
        fetch_data = {"action": "fetch", "output_format": "pdf"}
        # some Qualys installations expect "report_ref" param
        fetch_data["report_ref"] = ref
        try:
            fetch_resp = requests.post(list_url, auth=(q_user, q_pass), data=fetch_data, timeout=120)
            fetch_resp.raise_for_status()
            # Qualys returns binary PDF; save it
            with open(local_path, "wb") as fh:
                fh.write(fetch_resp.content)
            print(f"   Saved to {local_path}")
        except Exception as e:
            print(f"❌ Failed to fetch report {ref}:", e)
            failures.append({"ref": ref, "error": str(e)})
            continue

        # Upload to SharePoint using REST Files/add endpoint.
        # Build endpoint: {site_url}/_api/web/GetFolderByServerRelativeUrl('{serverRelativePath}')/Files/add(overwrite=true, url='{filename}')
        upload_url = f"{sp_site_url.rstrip('/')}/_api/web/GetFolderByServerRelativeUrl('{sp_folder}')/Files/add(overwrite=true, url='{filename}')"

        headers = {
            "Authorization": f"Bearer {sp_token}",
            "Accept": "application/json;odata=verbose",
            # content-type not set so requests will set default for bytes
        }
        print(f"-> Uploading {filename} to SharePoint folder {sp_folder} ...")
        try:
            with open(local_path, "rb") as fh:
                up_resp = requests.post(upload_url, headers=headers, data=fh.read(), timeout=120)
            if up_resp.status_code in (200, 201):
                print(f"   ✅ Uploaded {filename}")
                uploaded.append({"ref": ref, "filename": filename})
            else:
                print(f"   ❌ Upload failed, status {up_resp.status_code}: {up_resp.text[:400]}")
                failures.append({"ref": ref, "error": f"upload failed {up_resp.status_code}"})
        except Exception as e:
            print(f"   ❌ Exception during upload: {e}")
            failures.append({"ref": ref, "error": str(e)})

    # Summary
    print("\n=== Summary ===")
    print(f"Attempted: {len(reports)}  Uploaded: {len(uploaded)}  Failures: {len(failures)}")
    if uploaded:
        print("Uploaded files:")
        for u in uploaded:
            print(" ", u["filename"])
    if failures:
        print("Failures:")
        for f in failures:
            print(" ", f)

    print("\nDone. Local copies (if downloaded) are in:", out_dir)


if __name__ == "__main__":
    main()