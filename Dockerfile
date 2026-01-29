# Gunakan Python 3.10 Slim (Ringan & Stabil)
FROM python:3.11-slim

# Set working directory
WORKDIR /app

# Install system dependencies (Dibutuhkan oleh OpenCV & Paddle)
RUN apt-get update && apt-get install -y \
    libgomp1 \
    libgl1-mesa-glx \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements dan install
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy seluruh kode aplikasi
COPY . .

# Expose port 8000
EXPOSE 8000

# Command untuk menjalankan server
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]