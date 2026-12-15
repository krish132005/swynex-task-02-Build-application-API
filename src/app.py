import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

BASE_DIR = Path(__file__).resolve().parent.parent
INPUTS_DIR = BASE_DIR / "inputs"
DELIVERABLES_DIR = BASE_DIR / "deliverables"
WORKING_OUTPUT_PATH = DELIVERABLES_DIR / "working-output.json"
MOCK_INPUT_PATH = INPUTS_DIR / "mock-input.json"

REQUIRED_FIELDS = [
    "application_id",
    "role",
    "status",
    "submitted_date",
    "reviewer_role",
]

ALLOWED_ROLES = {"owner", "agent", "requester"}
ALLOWED_STATUSES = {"pending", "open", "closed"}
ALLOWED_REVIEWER_ROLES = {"recruiter", "viewer"}
APP_ID_PATTERN = re.compile(r"^APPLICATION-[0-9]{4}$")

ALLOWED_TRANSITIONS = {
    "pending": {"pending", "open", "closed"},
    "open": {"open", "closed"},
    "closed": {"closed"},
}


def _is_missing_or_empty(value) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and value.strip() == "":
        return True
    return False


def validate_application_payload(payload: dict, require_all_fields: bool = True) -> list[str]:
    errors = []
    if not isinstance(payload, dict) or len(payload) == 0:
        return ["Request body must be a non-empty JSON object."]

    if require_all_fields:
        for field in REQUIRED_FIELDS:
            if field not in payload or _is_missing_or_empty(payload.get(field)):
                errors.append(f"Missing or empty required field: '{field}'.")

    if "application_id" in payload and not _is_missing_or_empty(payload.get("application_id")):
        app_id = str(payload["application_id"]).strip()
        if not APP_ID_PATTERN.match(app_id):
            errors.append(
                f"Invalid 'application_id' ({app_id!r}); must match ^APPLICATION-[0-9]{{4}}$."
            )

    if "role" in payload and not _is_missing_or_empty(payload.get("role")):
        role = str(payload["role"]).strip()
        if role not in ALLOWED_ROLES:
            errors.append(
                f"Invalid 'role' ({role!r}); allowed values: {sorted(ALLOWED_ROLES)}."
            )

    if "status" in payload and not _is_missing_or_empty(payload.get("status")):
        status = str(payload["status"]).strip()
        if status not in ALLOWED_STATUSES:
            errors.append(
                f"Invalid 'status' ({status!r}); allowed values: {sorted(ALLOWED_STATUSES)}."
            )

    if "submitted_date" in payload and not _is_missing_or_empty(payload.get("submitted_date")):
        if not isinstance(payload["submitted_date"], str):
            errors.append("'submitted_date' must be a string.")

    if "reviewer_role" in payload and not _is_missing_or_empty(payload.get("reviewer_role")):
        rev_role = str(payload["reviewer_role"]).strip()
        if rev_role not in ALLOWED_REVIEWER_ROLES:
            errors.append(
                f"Invalid 'reviewer_role' ({rev_role!r}); allowed values: {sorted(ALLOWED_REVIEWER_ROLES)}."
            )

    return errors


class ApplicationStore:
    def __init__(self):
        self.records: list[dict] = []
        self.reset_from_baseline()

    def reset_from_baseline(self):
        source = MOCK_INPUT_PATH
        if not source.exists():
            raise FileNotFoundError(f"Baseline input file not found: {source}")
        with source.open("r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            raise ValueError("Baseline mock-input.json must contain a JSON list.")
        self.records = [dict(item) for item in data]
        self.persist()

    def persist(self):
        DELIVERABLES_DIR.mkdir(parents=True, exist_ok=True)
        with WORKING_OUTPUT_PATH.open("w", encoding="utf-8") as f:
            json.dump(self.records, f, indent=2)

    def list_records(self, status_filter: str | None = None, role_filter: str | None = None) -> list[dict]:
        result = self.records
        if status_filter:
            result = [r for r in result if r.get("status") == status_filter]
        if role_filter:
            result = [r for r in result if r.get("role") == role_filter]
        return result

    def get_by_id(self, app_id: str) -> dict | None:
        for r in self.records:
            if r.get("application_id") == app_id:
                return r
        return None

    def create_record(self, payload: dict) -> tuple[int, dict]:
        errors = validate_application_payload(payload, require_all_fields=True)
        if errors:
            return 400, {"error": "Validation failed", "details": errors}

        app_id = str(payload["application_id"]).strip()
        if self.get_by_id(app_id) is not None:
            return 409, {"error": f"Duplicate application_id: '{app_id}' already exists."}

        record = {
            "application_id": app_id,
            "role": str(payload["role"]).strip(),
            "status": str(payload["status"]).strip(),
            "submitted_date": str(payload["submitted_date"]).strip(),
            "reviewer_role": str(payload["reviewer_role"]).strip(),
        }
        self.records.append(record)
        self.persist()
        return 201, {"message": "Application created", "data": record}

    def update_status(self, app_id: str, payload: dict) -> tuple[int, dict]:
        record = self.get_by_id(app_id)
        if record is None:
            return 404, {"error": f"Application '{app_id}' not found."}

        if not isinstance(payload, dict) or _is_missing_or_empty(payload.get("status")):
            return 400, {
                "error": "Validation failed",
                "details": ["Missing or empty required field: 'status'."],
            }

        new_status = str(payload["status"]).strip()
        if new_status not in ALLOWED_STATUSES:
            return 400, {
                "error": "Validation failed",
                "details": [
                    f"Invalid 'status' ({new_status!r}); allowed values: {sorted(ALLOWED_STATUSES)}."
                ],
            }

        current_status = record["status"]
        if new_status not in ALLOWED_TRANSITIONS.get(current_status, set()):
            return 422, {
                "error": "Invalid state transition",
                "details": [
                    f"Cannot transition status from '{current_status}' to '{new_status}'."
                ],
            }

        record["status"] = new_status
        if "reviewer_role" in payload and not _is_missing_or_empty(payload.get("reviewer_role")):
            rev = str(payload["reviewer_role"]).strip()
            if rev not in ALLOWED_REVIEWER_ROLES:
                return 400, {
                    "error": "Validation failed",
                    "details": [
                        f"Invalid 'reviewer_role' ({rev!r}); allowed values: {sorted(ALLOWED_REVIEWER_ROLES)}."
                    ],
                }
            record["reviewer_role"] = rev

        self.persist()
        return 200, {"message": "Status updated", "data": record}


STORE = ApplicationStore()


class ApplicationAPIHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send_json(self, status_code: int, body: dict):
        encoded = json.dumps(body, indent=2).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _read_json_body(self) -> tuple[bool, dict | list | None, str | None]:
        content_length_raw = self.headers.get("Content-Length")
        if content_length_raw is None:
            return False, None, "Missing Content-Length header or empty request body."
        try:
            length = int(content_length_raw)
        except ValueError:
            return False, None, "Invalid Content-Length header."
        if length <= 0:
            return False, None, "Request body cannot be empty."
        raw_bytes = self.rfile.read(length)
        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return False, None, f"Malformed JSON body: {exc}"
        return True, parsed, None

    def do_GET(self):
        parsed_url = urlparse(self.path)
        path = parsed_url.path.rstrip("/")
        query = parse_qs(parsed_url.query)

        if path == "/health":
            self._send_json(200, {"status": "ok", "records_loaded": len(STORE.records)})
            return

        if path == "/applications":
            status_q = query.get("status", [None])[0]
            role_q = query.get("role", [None])[0]
            items = STORE.list_records(status_filter=status_q, role_filter=role_q)
            self._send_json(200, {"count": len(items), "data": items})
            return

        if path.startswith("/applications/") and path.endswith("/status"):
            parts = path.split("/")
            if len(parts) == 4:
                app_id = parts[2]
                rec = STORE.get_by_id(app_id)
                if rec is None:
                    self._send_json(404, {"error": f"Application '{app_id}' not found."})
                else:
                    self._send_json(
                        200,
                        {
                            "application_id": rec["application_id"],
                            "status": rec["status"],
                            "reviewer_role": rec["reviewer_role"],
                        },
                    )
                return

        self._send_json(404, {"error": "Endpoint not found."})

    def do_POST(self):
        parsed_url = urlparse(self.path)
        path = parsed_url.path.rstrip("/")

        if path == "/applications/reset":
            STORE.reset_from_baseline()
            self._send_json(
                200, {"message": "Reset to baseline dataset.", "count": len(STORE.records)}
            )
            return

        if path == "/applications":
            ok, body, err = self._read_json_body()
            if not ok:
                self._send_json(400, {"error": "Validation failed", "details": [err]})
                return
            code, resp = STORE.create_record(body)
            self._send_json(code, resp)
            return

        self._send_json(404, {"error": "Endpoint not found."})

    def do_PATCH(self):
        parsed_url = urlparse(self.path)
        path = parsed_url.path.rstrip("/")

        if path.startswith("/applications/") and path.endswith("/status"):
            parts = path.split("/")
            if len(parts) == 4:
                app_id = parts[2]
                ok, body, err = self._read_json_body()
                if not ok:
                    self._send_json(400, {"error": "Validation failed", "details": [err]})
                    return
                code, resp = STORE.update_status(app_id, body)
                self._send_json(code, resp)
                return

        self._send_json(404, {"error": "Endpoint not found."})

    def log_message(self, format, *args):
        # Keep stdout clean for test logs and evidence
        return


def run_server(host: str = "127.0.0.1", port: int = 8000):
    server = ThreadingHTTPServer((host, port), ApplicationAPIHandler)
    print(f"Application API running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Application API.")
    finally:
        server.server_close()


if __name__ == "__main__":
    host = os.environ.get("API_HOST", "127.0.0.1")
    port = int(os.environ.get("API_PORT", "8000"))
    run_server(host=host, port=port)