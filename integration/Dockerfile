FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY *.py ./
COPY preparedness ./preparedness
COPY dcr_dashboard.html ./

CMD ["python", "app.py"]
