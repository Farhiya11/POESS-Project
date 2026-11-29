FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py dcr_integration.py dcr_runtime.py dcr_graph.py dcr_decision.py dcr_dashboard.html preparedness_state.py preparedness_episode_store.py ./

CMD ["python", "app.py"]
