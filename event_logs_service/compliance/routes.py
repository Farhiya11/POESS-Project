"""HTTP API for requirement-based compliance checks."""

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import uuid

from flask import Blueprint, jsonify, request

from event_logs_service.conformance.engine import ConformanceInputError, load_xes_traces

from .requirements import build_compliance_report


def _write_json(path: Path, value) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False),
        encoding="utf-8",
    )
    temporary.replace(path)


def register_compliance_routes(app, *, log_root: Path) -> None:
    routes = Blueprint("compliance", __name__)

    @routes.post("/compliance/run")
    def run_requirement_compliance():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "Provide a JSON object with log_file and optional case_id."}), 400
        log_file = payload.get("log_file", "")
        case_id = payload.get("case_id", "")
        if not isinstance(log_file, str) or Path(log_file).name != log_file or not log_file.endswith(".xes"):
            return jsonify({"error": "Select a BPMN XES log file."}), 400
        if not isinstance(case_id, str):
            return jsonify({"error": "case_id must be a string."}), 400
        case_id = case_id.strip()

        log_path = log_root / "bpmn" / "xes" / log_file
        if not log_path.is_file():
            return jsonify({"error": f"XES log {log_file!r} does not exist."}), 404
        try:
            all_traces = load_xes_traces(log_path)
        except ConformanceInputError as error:
            return jsonify({"error": str(error)}), 400

        completed = [
            trace for trace in all_traces
            if trace["metadata"].get("trace:state") == "sealed"
            and trace["metadata"].get("trace:outcome") == "COMPLETED"
        ]
        if case_id:
            selected = next((trace for trace in all_traces if trace["case_id"] == case_id), None)
            if selected is None:
                return jsonify({"error": f"Case {case_id!r} was not found in {log_file}."}), 404
            if selected not in completed:
                return jsonify({"error": f"Case {case_id!r} is not a completed, sealed BPMN trace."}), 400
            selected_traces = [selected]
        else:
            selected_traces = completed
        if not selected_traces:
            return jsonify({"error": "The selected log contains no completed, sealed BPMN traces."}), 400

        report = build_compliance_report(selected_traces, log_file, case_id)
        report_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
        report["report_id"] = report_id
        report_dir = log_root / "reports" / "compliance" / report_id
        report_dir.mkdir(parents=True, exist_ok=False)
        _write_json(report_dir / "report.json", report)
        return jsonify(report), 200

    @routes.get("/compliance/reports/<report_id>")
    def get_compliance_report(report_id):
        if not re.fullmatch(r"\d{8}T\d{6}Z-[0-9a-f]{8}", report_id):
            return jsonify({"error": "Report not found."}), 404
        report_path = log_root / "reports" / "compliance" / report_id / "report.json"
        try:
            with report_path.open("r", encoding="utf-8") as handle:
                report = json.load(handle)
        except FileNotFoundError:
            return jsonify({"error": "Report not found."}), 404
        except json.JSONDecodeError:
            app.logger.exception("Unable to read compliance report %s", report_id)
            return jsonify({"error": "Stored compliance report is invalid."}), 500
        return jsonify(report)

    app.register_blueprint(routes)
