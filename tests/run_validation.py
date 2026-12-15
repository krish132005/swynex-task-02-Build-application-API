import csv
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
APP_PATH = BASE_DIR / "src" / "app.py"
TEMPLATE_PATH = BASE_DIR / "inputs" / "validation-template.csv"
DELIVERABLES_DIR = BASE_DIR / "deliverables"
RESULTS_CSV_PATH = DELIVERABLES_DIR / "validation-results.csv"
WORKING_OUTPUT_PATH = DELIVERABLES_DIR / "working-output.json"

HOST = "127.0.0.1"
PORT = 8055
BASE_URL = f"http://{HOST}:{PORT}"


def http_request(method: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
    url = f"{BASE_URL}{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return resp.status, body
    except urllib.error.HTTPError as exc:
        body_raw = exc.read().decode("utf-8")
        try:
            body = json.loads(body_raw)
        except json.JSONDecodeError:
            body = {"raw": body_raw}
        return exc.code, body


def wait_for_server(timeout_sec: float = 8.0) -> bool:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        try:
            code, _ = http_request("GET", "/health")
            if code == 200:
                return True
        except Exception:
            time.sleep(0.15)
    return False


def run_tests() -> list[dict]:
    http_request("POST", "/applications/reset")
    results = []

    t01_create_code, _ = http_request(
        "POST",
        "/applications",
        {
            "application_id": "APPLICATION-0025",
            "role": "owner",
            "status": "pending",
            "submitted_date": "Submitted Date 1",
            "reviewer_role": "recruiter",
        },
    )
    t01_list_code, t01_list_body = http_request("GET", "/applications")
    t01_patch_code, t01_patch_body = http_request(
        "PATCH", "/applications/APPLICATION-0025/status", {"status": "open"}
    )

    t01_passed = (
        t01_create_code == 201
        and t01_list_code == 200
        and t01_list_body.get("count") == 25
        and t01_patch_code == 200
        and t01_patch_body.get("data", {}).get("status") == "open"
    )
    results.append(
        {
            "test_id": "T01",
            "test_case": "Normal input",
            "expected": "POST /applications returns 201, GET lists 25 records, PATCH status to open returns 200",
            "observed": f"POST={t01_create_code}, GET count={t01_list_body.get('count')}, PATCH={t01_patch_code} (status={t01_patch_body.get('data', {}).get('status')})",
            "pass_fail": "PASS" if t01_passed else "FAIL",
            "evidence": f"Created APPLICATION-0025 (201), total count={t01_list_body.get('count')}, updated status={t01_patch_body.get('data', {}).get('status')}",
        }
    )

    t02_code, t02_body = http_request(
        "POST",
        "/applications",
        {
            "application_id": "APPLICATION-0026",
            "role": "agent",
            "status": "",
            "submitted_date": "Submitted Date 2",
        },
    )
    t02_passed = t02_code == 400 and "details" in t02_body
    results.append(
        {
            "test_id": "T02",
            "test_case": "Missing or empty input",
            "expected": "HTTP 400 with explicit validation error details and no silent default replacement",
            "observed": f"HTTP {t02_code}: {t02_body.get('error')} - {t02_body.get('details')}",
            "pass_fail": "PASS" if t02_passed else "FAIL",
            "evidence": f"Rejected incomplete payload with status {t02_code}; details={t02_body.get('details')}",
        }
    )

    t03_code, t03_body = http_request(
        "POST",
        "/applications",
        {
            "application_id": "INVALID-ID-99",
            "role": "superadmin",
            "status": "pending",
            "submitted_date": "Submitted Date 3",
            "reviewer_role": "recruiter",
        },
    )
    t03_passed = t03_code == 400 and len(t03_body.get("details", [])) >= 2
    results.append(
        {
            "test_id": "T03",
            "test_case": "Constraint violation",
            "expected": "HTTP 400 rejecting invalid application_id pattern and disallowed role",
            "observed": f"HTTP {t03_code}: {t03_body.get('error')} - {t03_body.get('details')}",
            "pass_fail": "PASS" if t03_passed else "FAIL",
            "evidence": f"Rejected constraint violation with status {t03_code}; details={t03_body.get('details')}",
        }
    )

    http_request("POST", "/applications/reset")
    return results


def write_results(rows: list[dict]):
    DELIVERABLES_DIR.mkdir(parents=True, exist_ok=True)
    fieldnames = ["test_id", "test_case", "expected", "observed", "pass_fail", "evidence"]
    if TEMPLATE_PATH.exists():
        with TEMPLATE_PATH.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            if reader.fieldnames:
                fieldnames = list(reader.fieldnames)

    with RESULTS_CSV_PATH.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({col: row.get(col, "") for col in fieldnames})


def main():
    env = os.environ.copy()
    env["API_HOST"] = HOST
    env["API_PORT"] = str(PORT)
    proc = subprocess.Popen(
        [sys.executable, str(APP_PATH)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        if not wait_for_server():
            stderr_out = proc.stderr.read() if proc.stderr else ""
            print(f"ERROR: API server did not start in time.\n{stderr_out}", file=sys.stderr)
            sys.exit(1)
        rows = run_tests()
        write_results(rows)
        all_passed = all(r["pass_fail"] == "PASS" for r in rows)
        print(f"Ran {len(rows)} validation tests. All passed: {all_passed}")
        for r in rows:
            print(f"  [{r['pass_fail']}] {r['test_id']} ({r['test_case']}): {r['observed']}")
        if not WORKING_OUTPUT_PATH.exists():
            print("WARNING: working-output.json was not generated.", file=sys.stderr)
            sys.exit(1)
        sys.exit(0 if all_passed else 1)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    main()
