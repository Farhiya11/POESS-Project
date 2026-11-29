import json
from pathlib import Path
import re

from flask import Blueprint, jsonify, render_template, request, send_file, url_for

from .engine import (
    ConformanceEngine,
    ConformanceInputError,
    available_xes_logs,
    discover_bpmn_scopes,
    load_xes_traces,
)


def register_conformance_routes(
    app,
    *,
    log_root: Path,
    bpmn_model_root: Path,
    engine: ConformanceEngine,
) -> None:
    routes = Blueprint("conformance", __name__, template_folder="templates")

    def render_conformance_form(
        *,
        error=None,
        selected_log="",
        selected_scope="",
        selected_case="",
        activity_mapping="{}",
        status=200,
    ):
        try:
            scopes = discover_bpmn_scopes(bpmn_model_root)
        except ConformanceInputError as model_error:
            scopes = []
            if not error:
                error = str(model_error)
            elif str(model_error) not in error:
                error = f"{error} {model_error}"
            status = 400
        return (
            render_template(
                "conformance.html",
                logs=available_xes_logs(log_root),
                scopes=scopes,
                error=error,
                selected_log=selected_log,
                selected_scope=selected_scope,
                selected_case=selected_case,
                activity_mapping=activity_mapping,
            ),
            status,
        )

    @routes.get("/conformance")
    def conformance_page():
        return render_conformance_form(
            selected_log=request.args.get("log_file", ""),
            selected_scope=request.args.get("model_scope", ""),
        )

    @routes.get("/conformance/cases")
    def conformance_cases():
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

        return jsonify(
            {
                "cases": [
                    {
                        "case_id": trace["case_id"],
                        "events": [event["name"] for event in trace["events"]],
                        "state": trace["metadata"].get("trace:state", "unsealed"),
                        "outcome": trace["metadata"].get("trace:outcome"),
                        "completed_at": trace["metadata"].get("trace:completed_at"),
                    }
                    for trace in traces
                ]
            }
        )

    @routes.post("/conformance/run")
    def run_bpmn_conformance():
        try:
            log_file = request.form.get("log_file", "").strip()
            scope_key = request.form.get("model_scope", "")
            try:
                scope_selection = json.loads(scope_key)
            except json.JSONDecodeError as error:
                raise ConformanceInputError(
                    "Select a BPMN process scope."
                ) from error
            if (
                not isinstance(scope_selection, list)
                or len(scope_selection) != 3
                or not all(
                    isinstance(value, str) and value for value in scope_selection
                )
            ):
                raise ConformanceInputError("Select a valid BPMN process scope.")

            model_file, process_id, scope_id = scope_selection
            available_scopes = discover_bpmn_scopes(bpmn_model_root)
            if not any(
                scope["model_file"] == model_file
                and scope["process_id"] == process_id
                and scope["scope_id"] == scope_id
                for scope in available_scopes
            ):
                raise ConformanceInputError(
                    "The selected BPMN process scope is not available."
                )

            case_id = request.form.get("case_id", "").strip()
            mapping_text = request.form.get("activity_mapping", "{}").strip() or "{}"
            try:
                activity_mapping = json.loads(mapping_text)
            except json.JSONDecodeError as error:
                raise ConformanceInputError(
                    "Activity mapping must be valid JSON."
                ) from error
            if not isinstance(activity_mapping, dict):
                raise ConformanceInputError(
                    "Activity mapping must be a JSON object."
                )

            report = engine.run(
                "bpmn",
                log_file=log_file,
                model_file=model_file,
                process_id=process_id,
                scope_id=scope_id,
                case_id=case_id,
                activity_mapping=activity_mapping,
            )
            report_url = url_for(
                "conformance.conformance_report",
                report_id=report["report_id"],
            )
            return render_template(
                "conformance_report.html",
                report=report,
                report_url=report_url,
            )
        except ConformanceInputError as error:
            return render_conformance_form(
                error=str(error),
                selected_log=request.form.get("log_file", ""),
                selected_scope=request.form.get("model_scope", ""),
                selected_case=request.form.get("case_id", ""),
                activity_mapping=request.form.get("activity_mapping", "{}"),
                status=400,
            )

    @routes.get("/conformance/reports/<report_id>")
    def conformance_report(report_id):
        if not re.fullmatch(r"\d{8}T\d{6}Z-[0-9a-f]{8}", report_id):
            return jsonify({"error": "Report not found."}), 404
        report_path = log_root / "reports" / "bpmn" / report_id / "report.json"
        try:
            with report_path.open("r", encoding="utf-8") as report_file:
                report = json.load(report_file)
        except FileNotFoundError:
            return jsonify({"error": "Report not found."}), 404
        except json.JSONDecodeError:
            app.logger.exception("Unable to read conformance report %s", report_id)
            return jsonify({"error": "Stored conformance report is invalid."}), 500
        return render_template(
            "conformance_report.html",
            report=report,
            report_url=url_for(
                "conformance.conformance_report",
                report_id=report_id,
            ),
        )

    @routes.get("/conformance/reports/<report_id>/data")
    def conformance_report_data(report_id):
        if not re.fullmatch(r"\d{8}T\d{6}Z-[0-9a-f]{8}", report_id):
            return jsonify({"error": "Report not found."}), 404
        report_path = log_root / "reports" / "bpmn" / report_id / "report.json"
        try:
            with report_path.open("r", encoding="utf-8") as report_file:
                json.load(report_file)
        except FileNotFoundError:
            return jsonify({"error": "Report not found."}), 404
        except json.JSONDecodeError:
            app.logger.exception("Unable to read conformance report %s", report_id)
            return jsonify({"error": "Stored conformance report is invalid."}), 500
        return send_file(
            report_path,
            mimetype="application/json",
            as_attachment=True,
            download_name=f"{report_id}.json",
        )

    app.register_blueprint(routes)
