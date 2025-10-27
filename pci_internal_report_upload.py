"""
pci_internal_report_upload.py

Simple demo script to:
 - list recent VM reports from the Qualys Reports API,
 - download up to N reports (PDF),
 - rename them to a stable, filesystem-friendly format,
 - upload them into a specified SharePoint folder using SharePoint REST.

Intended audience: someone learning Python who wants a working, easy-to-follow example
that demonstrates:
 - prompting for credentials safely (getpass),
 - making HTTP calls with requests,
 - parsing XML responses with ElementTree,
 - basic filename sanitization,
 - saving binary files and uploading to an HTTP endpoint,
 - simple error handling and a summary at the end.

Safety & notes:
 - This is a "rough" script meant for demonstration and may need adaptation for your environment.
 - Qualys and SharePoint APIs may require different parameters or authentication flows
   in your org (e.g. OAuth via MSAL, Microsoft Graph API). Update accordingly.
 - Keep secrets (passwords, tokens) out of committed code. Use environment variables or a secrets manager in production.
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
    """
    Return first non-empty child text for one of the given tag names.

    elem: an ElementTree element (e.g. one representing a REPORT).
    tags: list/tuple of candidate child tag names to try in order.

    Returns: str or None
    """
    for t in tags:
        ch = elem.find(t)
        if ch is not None and ch.text:
            return ch.text.strip()
    return None


def slugify_filename(text):
    """
    Convert an arbitrary string into a safe short filename fragment.

    Removes characters that are not alphanumeric, underscore or whitespace,
    normalizes runs of whitespace/dashes to a single underscore and truncates.

    Returns: str
    """
    # Remove non-word characters except spaces and hyphens
    text = re.sub(r"[^\w\s-]", "", text).strip()
    # Replace runs of spaces or hyphens with a single underscore
    text = re.sub(r"[-\s]+", "_", text)
    # Truncate to keep filenames manageable
    return text[:120]


# --- Main flow ---

def main():
    """
    Main interactive flow.

    Steps:
      1) Prompt for Qualys credentials and SharePoint info.
      2) Call Qualys Reports API to list recent reports.
      3) Parse the XML response to find report refs and metadata.
      4) Download up to max_reports as PDF.
      5) Upload each file to the provided SharePoint folder.
      6) Print a summary of uploaded and failed reports.

    This function is intentionally linear and commented to help learners follow
    each step.
    """
    print("Qualys -> SharePoint report uploader (rough demo)\n")

    # ---------- 1) Gather credentials & configuration ----------
    # Qualys API endpoint and credentials
    qualys_base = input("Qualys API base URL (default https://qualysapi.qualys.com): ").strip() or "https://qualysapi.qualys.com"
    q_user = input("Qualys username: ").strip()
    # Use getpass so the password/token is not echoed to the terminal
    q_pass = getpass.getpass("Qualys password (or API token): ").strip()

    # SharePoint site info (we use a bearer token for this demo)
    sp_site_url = input("\nSharePoint site URL (e.g. https://company.sharepoint.com/sites/MySite): ").strip()
    sp_user = input("SharePoint username (for record only): ").strip()
    sp_token = getpass.getpass("SharePoint Bearer token (OAuth): ").strip()
    print("\nSharePoint folder server-relative path example: /sites/MySite/Shared Documents/Reports")
    sp_folder = input("Enter SharePoint folder server-relative path: ").strip()

    # How many reports we will attempt to process
    max_reports = 5

    # ---------- 2) List reports from Qualys using the Reports API ----------
    # Qualys Reports API endpoint (v2-style path used by many deployments)
    list_url = f"{qualys_base.rstrip('/')}/api/2.0/fo/report/"

    print("\n1) Listing reports from Qualys (action=list)...")
    try:
        # The API expects POST with action=list to return recent reports (XML).
        r = requests.post(list_url, auth=(q_user, q_pass), data={"action": "list"}, timeout=60)
        r.raise_for_status()
    except Exception as e:
        # Fail early and give caller some contents to debug
        print("❌ Failed to list Qualys reports:", e)
        sys.exit(1)

    # ---------- 3) Parse Qualys XML response ----------
    try:
        root = ET.fromstring(r.text)
    except Exception as e:
        # If parsing fails, show the start of the response to aid debugging
        print("❌ Could not parse Qualys XML response:", e)
        print("Raw response (first 800 chars):", r.text[:800])
        sys.exit(1)

    # Find REPORT elements and try to extract useful fields.
    # Qualys XML can vary between accounts; we try multiple tag names for robustness.
    reports = []
    for rep in root.findall(".//REPORT"):
        report_ref = safe_tag_text(rep, ["REPORT_REF", "REF", "ID", "REPORT_ID"])
        title = safe_tag_text(rep, ["TITLE", "REPORT_TITLE", "name"])
        created = safe_tag_text(rep, ["RESPONSE_DATE", "CREATED_ON", "DATE"])
        # If no explicit child tag provided, try attributes on the element
        if not report_ref:
            report_ref = rep.get("id") or rep.get("ref")
        if report_ref:
            reports.append({
                "ref": report_ref,
                "title": title or "qualys_report",
                "created": created
            })

    if not reports:
        print("No reports found in Qualys response. Exiting.")
        sys.exit(0)

    # Limit to the requested number of reports
    reports = reports[:max_reports]
    print(f"Found {len(reports)} report(s), will attempt to download and upload up to {max_reports}.\n")

    # Local folder to store downloads (helps with debugging and retries)
    out_dir = Path.cwd() / "qualys_reports_downloads"
    out_dir.mkdir(parents=True, exist_ok=True)

    uploaded = []
    failures = []

    # ---------- 4) Download each report and upload to SharePoint ----------
    for info in reports:
        ref = info["ref"]
        title = info["title"]
        created = info.get("created") or datetime.utcnow().isoformat()

        # Create a friendly filename: <ref>_<slugified_title>_<YYYY-MM-DD>.pdf
        nice_title = slugify_filename(title)
        # Use only the date portion of created if present; otherwise today's date
        date_part = created.split("T")[0] if "T" in created else created.split(" ")[0]
        date_part = date_part or datetime.utcnow().strftime("%Y-%m-%d")
        filename = f"{ref}_{nice_title}_{date_part}.pdf"
        local_path = out_dir / filename

        # Fetch report content. Many Qualys deployments accept action=fetch with report_ref
        print(f"-> Fetching report {ref} ...")
        fetch_data = {"action": "fetch", "output_format": "pdf", "report_ref": ref}
        try:
            fetch_resp = requests.post(list_url, auth=(q_user, q_pass), data=fetch_data, timeout=120)
            fetch_resp.raise_for_status()
            # Save binary content to disk (PDF)
            with open(local_path, "wb") as fh:
                fh.write(fetch_resp.content)
            print(f"   Saved to {local_path}")
        except Exception as e:
            print(f"❌ Failed to fetch report {ref}:", e)
            failures.append({"ref": ref, "error": str(e)})
            # Skip upload for this report
            continue

        # ---------- 5) Upload file to SharePoint folder ----------
        # Build SharePoint upload endpoint using server-relative folder path.
        # Example:
        #   https://company.sharepoint.com/sites/MySite/_api/web/GetFolderByServerRelativeUrl('/sites/MySite/Shared Documents/Reports')/Files/add(overwrite=true, url='filename.pdf')
        upload_url = f"{sp_site_url.rstrip('/')}/_api/web/GetFolderByServerRelativeUrl('{sp_folder}')/Files/add(overwrite=true, url='{filename}')"

        headers = {
            # For this demo we assume a bearer token has been obtained externally.
            "Authorization": f"Bearer {sp_token}",
            "Accept": "application/json;odata=verbose",
            # Do not set Content-Type explicitly for streamed binary upload here; requests will handle it.
        }
        print(f"-> Uploading {filename} to SharePoint folder {sp_folder} ...")
        try:
            with open(local_path, "rb") as fh:
                # POST the raw bytes to the REST endpoint
                up_resp = requests.post(upload_url, headers=headers, data=fh.read(), timeout=120)
            # Successful uploads typically return 200 or 201.
            if up_resp.status_code in (200, 201):
                print(f"   ✅ Uploaded {filename}")
                uploaded.append({"ref": ref, "filename": filename})
            else:
                # On failure, include response text to help debug permissions/URL problems
                print(f"   ❌ Upload failed, status {up_resp.status_code}: {up_resp.text[:400]}")
                failures.append({"ref": ref, "error": f"upload failed {up_resp.status_code}", "resp": up_resp.text[:400]})
        except Exception as e:
            print(f"   ❌ Exception during upload: {e}")
            failures.append({"ref": ref, "error": str(e)})

    # ---------- 6) Summary ----------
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