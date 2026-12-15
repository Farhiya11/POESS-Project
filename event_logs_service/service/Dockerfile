FROM python:3.11-slim

WORKDIR /app

COPY service/requirements.txt /app/
RUN pip install --no-cache-dir -r requirements.txt

COPY service/*.py /app/
COPY __init__.py /app/event_logs_service/__init__.py
COPY conformance/__init__.py /app/event_logs_service/conformance/__init__.py
COPY conformance/engine.py /app/event_logs_service/conformance/engine.py
COPY conformance/dcr_adapter.py /app/event_logs_service/conformance/dcr_adapter.py
COPY conformance/routes.py /app/event_logs_service/conformance/routes.py
COPY conformance/templates /app/event_logs_service/conformance/templates/
COPY compliance /app/event_logs_service/compliance/

# Create the mounted event log and BPMN model roots
RUN mkdir -p /data /models/bpmn

CMD ["python", "app.py"]
