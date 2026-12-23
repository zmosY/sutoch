FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY booking_app.py booking_demo.py reports.py ./
COPY tests/test_booking.py tests/
USER nobody
CMD ["python", "booking_app.py"]
