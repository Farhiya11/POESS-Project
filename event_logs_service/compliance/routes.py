"""HTTP API for requirement-based compliance checks."""

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import uuid

from flask import Blueprint, jsonify, render_template, request, send_file, url_for

from event_logs_service.conformance.engine import (
    ConformanceInputError,
    available_xes_logs,
    load_xes_traces,
)

from .requirements import build_compliance_report


def _write_json(path: Path, value) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False),
        encoding="utf-8",
    )
    temporary.replace(path)


def register_compliance_routes(app, *, log_root: Path) -> None:
    routes = Blueprint("compliance", __name__, template_folder="templates")
    report_root = log_root / "reports" / "compliance"
    for engine_name in ("bpmn", "dcr"):
        (report_root / engine_name).mkdir(parents=True, exist_ok=True)

    def render_compliance_form(
        *, error=None, selected_log="", selected_case="", status=200
    ):
        return render_template(
            "compliance.html",
            logs=available_xes_logs(log_root),
            error=error,
            selected_log=selected_log,
            selected_case=selected_case,
        ), status

    def load_report(engine_name, report_id):
        if engine_name not in {"bpmn", "dcr"}:
            return None, (jsonify({"error": "Report not found."}), 404)
        if not re.fullmatch(r"\d{8}T\d{6}Z-[0-9a-f]{8}", report_id):
            return None, (jsonify({"error": "Report not found."}), 404)
        report_path = report_root / engine_name / report_id / "report.json"
        try:
            with report_path.open("r", encoding="utf-8") as handle:
                return json.load(handle), None
        except FileNotFoundError:
            return None, (jsonify({"error": "Report not found."}), 404)
        except json.JSONDecodeError:
            app.logger.exception("Unable to read compliance report %s", report_id)
            return None, (jsonify({"error": "Stored compliance report is invalid."}), 500)

    @routes.get("/compliance")
    def compliance_page():
        return render_template("compliance_landing.html")

    @routes.get("/compliance/bpmn")
    def bpmn_compliance_page():
        return render_compliance_form(
            selected_log=request.args.get("log_file", ""),
            selected_case=request.args.get("case_id", ""),
        )

    @routes.get("/compliance/dcr")
    def dcr_compliance_page():
        return render_template("compliance_dcr_coming_soon.html")

    @routes.get("/compliance/cases")
    def compliance_cases():
        log_file = request.args.get("log_file", "")
        if Path(log_file).name != log_file or not log_file.endswith(".xes"):
            return jsonify({"error": "Select a BPMN XES file."}), 400
        log_path = log_root / "bpmn" / "xes" / log_file
        if not log_path.is_file():
            return jsonify({"error": f"XES log {log_file!r} does not exist."}), 404
        try:
            traces = load_xes_traces(log_path)
        except ConformanceInputError as error:
            return jsonify({"error": str(error)}), 400
        return jsonify({
            "cases": [
                {
                    "case_id": trace["case_id"],
                    "events": [event["name"] for event in trace["events"]],
                    "state": trace["metadata"].get("trace:state", "unsealed"),
                    "outcome": trace["metadata"].get("trace:outcome"),
                }
                for trace in traces
            ]
        })

    @routes.post("/compliance/run")
    def run_requirement_compliance():
        wants_json = request.is_json
        payload = request.get_json(silent=True) if wants_json else request.form.to_dict()
        if not isinstance(payload, dict):
            error = "Provide a JSON object with log_file and optional case_id."
            return jsonify({"error": error}), 400
        log_file = payload.get("log_file", "")
        case_id = payload.get("case_id", "")
        if not isinstance(log_file, str) or Path(log_file).name != log_file or not log_file.endswith(".xes"):
            error = "Select a BPMN XES log file."
            if wants_json:
                return jsonify({"error": error}), 400
            return render_compliance_form(error=error, selected_case=case_id, status=400)
        if not isinstance(case_id, str):
            error = "case_id must be a string."
            if wants_json:
                return jsonify({"error": error}), 400
            return render_compliance_form(error=error, selected_log=log_file, status=400)
        case_id = case_id.strip()

        log_path = log_root / "bpmn" / "xes" / log_file
        if not log_path.is_file():
            error = f"XES log {log_file!r} does not exist."
            if wants_json:
                return jsonify({"error": error}), 404
            return render_compliance_form(error=error, selected_log=log_file, selected_case=case_id, status=404)
        try:
            all_traces = load_xes_traces(log_path)
        except ConformanceInputError as error:
            if wants_json:
                return jsonify({"error": str(error)}), 400
            return render_compliance_form(error=str(error), selected_log=log_file, selected_case=case_id, status=400)

        completed = [
            trace for trace in all_traces
            if trace["metadata"].get("trace:state") == "sealed"
            and trace["metadata"].get("trace:outcome") == "COMPLETED"
        ]
        if case_id:
            selected = next((trace for trace in all_traces if trace["case_id"] == case_id), None)
            if selected is None:
                error = f"Case {case_id!r} was not found in {log_file}."
                if wants_json:
                    return jsonify({"error": error}), 404
                return render_compliance_form(error=error, selected_log=log_file, selected_case=case_id, status=404)
            if selected not in completed:
                error = f"Case {case_id!r} is not a completed, sealed BPMN trace."
                if wants_json:
                    return jsonify({"error": error}), 400
                return render_compliance_form(error=error, selected_log=log_file, selected_case=case_id, status=400)
            selected_traces = [selected]
        else:
            selected_traces = completed
        if not selected_traces:
            error = "The selected log contains no completed, sealed BPMN traces."
            if wants_json:
                return jsonify({"error": error}), 400
            return render_compliance_form(error=error, selected_log=log_file, selected_case=case_id, status=400)

        report = build_compliance_report(selected_traces, log_file, case_id)
        report_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
        report["report_id"] = report_id
        report_dir = report_root / "bpmn" / report_id
        report_dir.mkdir(parents=True, exist_ok=False)
        _write_json(report_dir / "report.json", report)
        if wants_json:
            return jsonify(report), 200
        return render_template(
            "compliance_report.html",
            report=report,
            report_url=url_for(
                "compliance.compliance_report",
                engine_name="bpmn",
                report_id=report_id,
            ),
            report_engine="bpmn",
        )

    @routes.get("/compliance/reports/<engine_name>/<report_id>")
    def compliance_report(engine_name, report_id):
        report, error_response = load_report(engine_name, report_id)
        if error_response:
            return error_response
        return render_template(
            "compliance_report.html",
            report=report,
            report_url=url_for(
                "compliance.compliance_report",
                engine_name=engine_name,
                report_id=report_id,
            ),
            report_engine=engine_name,
        )

    @routes.get("/compliance/reports/<engine_name>/<report_id>/data")
    def compliance_report_data(engine_name, report_id):
        report, error_response = load_report(engine_name, report_id)
        if error_response:
            return error_response
        report_path = report_root / engine_name / report_id / "report.json"
        return send_file(
            report_path,
            mimetype="application/json",
            as_attachment=True,
            download_name=f"{report_id}.json",
        )

    def find_report(report_id):
        if not re.fullmatch(r"\d{8}T\d{6}Z-[0-9a-f]{8}", report_id):
            return None, None, (jsonify({"error": "Report not found."}), 404)
        for engine_name in ("bpmn", "dcr"):
            report, error_response = load_report(engine_name, report_id)
            if report is not None:
                return report, engine_name, None
            if error_response[1] != 404:
                return None, None, error_response

        legacy_path = report_root / report_id / "report.json"
        try:
            with legacy_path.open("r", encoding="utf-8") as handle:
                return json.load(handle), "bpmn", None
        except (FileNotFoundError, json.JSONDecodeError):
            return None, None, (jsonify({"error": "Report not found."}), 404)

    @routes.get("/compliance/reports/<report_id>")
    def legacy_compliance_report(report_id):
        report, engine_name, error_response = find_report(report_id)
        if error_response:
            return error_response
        return render_template(
            "compliance_report.html",
            report=report,
            report_url=url_for(
                "compliance.compliance_report",
                engine_name=engine_name,
                report_id=report_id,
            ),
            report_engine=engine_name,
        )

    @routes.get("/compliance/reports/<report_id>/data")
    def legacy_compliance_report_data(report_id):
        report, engine_name, error_response = find_report(report_id)
        if error_response:
            return error_response
        report_path = (
            report_root / engine_name / report_id / "report.json"
            if (report_root / engine_name / report_id / "report.json").is_file()
            else report_root / report_id / "report.json"
        )
        return send_file(
            report_path,
            mimetype="application/json",
            as_attachment=True,
            download_name=f"{report_id}.json",
        )

    app.register_blueprint(routes)
